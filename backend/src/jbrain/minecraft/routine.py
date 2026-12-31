"""The bot's standing routine (docs/plans/MINECRAFT_BOT_PLAN.md §B2b, step 3): mine from
home by day, walk home and put things away before dark, sleep, and again. Code decides
every step, never the model, so it costs no GPU and runs for hours. Each step is one
verb through the same wrapper and protected-points send as a goal's (`botbrain.run_verb`).

The policy lives in the bot's pack (`jbrain-bot/scripts/routine.js`), so a pack push
changes it with no update (owner, 2026-12-31): `Routine` asks the pack's `plan` op for
each step and runs it, one at a time with a goal, for a set number of hours, and only
while a real player is on unless the owner said it may work alone. `decide` and `learn`
here are the same policy for a pack that has no `plan` op (one from before it), until
every box runs one that does."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# The game's clock: a day is 24,000 ticks; the routine heads home from DUSK and sleeps
# from NIGHT (a bed works from 12,542) until the morning.
DAY_TICKS = 24_000
DUSK = 11_000
NIGHT = 12_542
MORNING = 23_460
# Home is where the bed is: within this, the bot is home.
HOME_NEAR = 3.0
# Within this of its chest on every axis, the pack can open it (its reach is 4, and a walk
# ends within 2 of the spot asked for, so the chest is the walk's target).
CHEST_NEAR = 3.0
# Each mine its own site, in parallel lanes running north and south away from home: a
# stair spiraled down beside another's digs out its floors, and a tunnel across another's
# runs into its stair. Lanes are a branch's reach either side apart, with room between,
# and start this far out so the home's bed and chests are never dug near.
LANE_STEP = 11
SITE_OUT = 6
MINE_LENGTH = 32
BRANCH_EVERY = 4
BRANCH_LEN = 4
# A mine's moves (a stair step, a tunnel or branch block) take about this long, stair and
# walk back up included: trial 7 (2026-12-30) took 7 minutes for ~146. A mine that can't
# be back by dusk is shortened, and one under MINE_LENGTH_MIN long isn't started: that
# trial's second mine began at noon and was still out at night, where a creeper got it.
MINE_MOVE_TICKS = 60
MINE_LENGTH_MIN = 8
# Mines aim for this height (iron is common around it), never more than strip_mine's 48
# stairs down from where they start.
MINE_Y = 16
STAIRS_MAX = 48
# Buried ores a mine reported, dug to afterward: the ones worth a trip, a few a mine.
WANTED_ORES = (
    "iron_ore",
    "deepslate_iron_ore",
    "coal_ore",
    "deepslate_coal_ore",
    "gold_ore",
    "deepslate_gold_ore",
    "diamond_ore",
    "deepslate_diamond_ore",
)
ORE_TRIPS = 3
# A walk back to a mine's start for its ore trips, after a flee.
BACK_TO_MINE = "back to the mine"
# Interruptions in a row (nothing done between) that stop the routine.
INTERRUPTS_MAX = 10
# Deaths in one run that stop it: a place where mobs keep killing it (the third box
# trial, 2026-12-30, died three times in two minutes) is no place to work.
DEATHS_MAX = 4
# The most walks in a row: a day's longest run is a few (to the site, home, the chest).
WALKS_MAX = 12
# A bed this far from the one the run began with is another home, not the same one put
# back: an older bed of the bot's, found once a blast took the newest (the box,
# 2026-12-30: it walked 200 blocks to one at night and died on the way, four times).
HOME_MOVED = 16
# A deposit's failures that every night would repeat (bot.js depositTask).
CHEST_LASTING = ("needs a chest it placed", "its chest is joined", "the chest's container")
# The pack's reach for `mine_to` (bot_rules.js MINE_TO_*): an ore past it is refused, so
# it is never a trip.
MINE_TO_SIDE = 24
MINE_TO_DOWN = 48
MINE_TO_UP = 8
# A verb that failed this many times in a row stops the routine, rather than loop on it.
FAILS_MAX = 3
# How long the runner waits between checks when there's nothing to do (paused, waiting
# on the night, nobody on).
IDLE_S = 20.0
HOURS_MAX = 24
PICKAXES = ("diamond_pickaxe", "iron_pickaxe", "stone_pickaxe", "wooden_pickaxe")


@dataclass
class State:
    """What the routine remembers between steps."""

    mines: int = 0
    stored_tonight: bool = False
    # Set when a mine came back full: home to put things away before the next one.
    full: bool = False
    ores: list[dict[str, Any]] = field(default_factory=list)
    fails: int = 0
    last_verb: str = ""
    # Set when a step can't be done yet (no sleeping with a mob near, players still up):
    # the runner waits a while before deciding again.
    pause: bool = False
    # The mine whose site the bot last walked to: a walk ends near the spot, never on
    # it, so arriving counts as being there.
    at_site: int = -1
    # Set by a putting away, cleared once a dig breaks something: a pack still full
    # with nothing broken since can't be emptied (all of it kit).
    emptied: bool = False
    # Pickaxes asked of the chest since the bot last had one: each is tried once.
    withdrawn: list[str] = field(default_factory=list)
    # Where the mine whose ores are pending started: their trips go from there.
    ores_from: dict[str, Any] | None = None
    # Reflexes that cut a verb short since the last one done: one that fires every verb
    # (eating that fails, a creeper that follows) would otherwise loop for hours.
    interrupts: int = 0
    # Walks in a row with nothing else between: a policy that sends it back and forth
    # never fails a step, so this is what stops it.
    walks: int = 0
    # Set when a dig cut short underground kept its stair out: the bot retraces it with
    # leave_mine before any walk, which can't climb a stair (the box, 2026-12-30).
    leave: bool = False
    # Set when a night's sleep failed (a mob near, players up): the rest of the night is
    # spent in a covered hole, as a home in the open is where trial 6 died four times.
    hole_next: bool = False
    # The bot is down its hole: it stays until the pack climbs out at sunup.
    in_hole: bool = False
    # A respawn saw its own things lying where it died: it goes back for them once, by
    # day (trial 8 lost two pickaxes and its whole kit and stopped for want of one).
    recover: bool = False
    # The bed the run began with: a bed put back near it is taken as the home.
    home: list[int] | None = None
    # Set to why when the routine can't go on (the chests are full): it stops.
    halt: str = ""
    # The progress the status route shows.
    blocks: int = 0
    ores_dug: int = 0
    deaths: int = 0


@dataclass(frozen=True)
class Step:
    """One verb to send, or `wait` (nothing to do yet), or `stop` with why."""

    verb: str
    args: dict[str, Any] = field(default_factory=dict)
    why: str = ""
    # For a walk to a dig site: which mine's.
    site: int | None = None
    # For a strip mine: where it starts, which its ores' trips are measured from.
    start: dict[str, Any] | None = None


def phase(tick: int) -> str:
    t = tick % DAY_TICKS
    if NIGHT <= t < MORNING:
        return "night"
    if DUSK <= t < NIGHT:
        return "dusk"
    return "day"


def _dist(a: dict[str, Any], b: list[int]) -> float:
    return float(((a["x"] - b[0] - 0.5) ** 2 + (a["z"] - b[2] - 0.5) ** 2) ** 0.5)


def mine_dir(n: int) -> str:
    return ("north", "south")[n % 2]


def stairs(down: int, n: int, lane: int) -> int:
    """How far mine `n` stairs down: `down` or up to 3 less, so the stair's open square
    lies on the far side of the bot's start from home. The pack turns the spiral by
    `down % 4` (bot_rules.js stripPlan); one between the start and home is a pit on the
    straight walk home, which the bot falls into and can't climb out of (seen on the box,
    2026-12-30). A north mine's square is east of the start at 1 and west at 2; a south
    mine's the other way about. `lane` is the start's x less home's: 0 (the bed's own
    column) is safe either way, as the walk home never leaves it."""
    east = lane > 0
    want = (2 if east else 1) if n % 2 else (1 if lane >= 0 else 2)
    if down < want:
        return 0
    return down - (down - want) % 4


def _to_chest(obs: dict[str, Any], pos: dict[str, Any]) -> Step | None:
    """A walk to the home's chest when the bot is out of its reach, or None. The pack
    opens a chest within TABLE_REACH (4, on every axis) of the bot."""
    chest = (obs.get("home") or {}).get("chest")
    if not isinstance(chest, list) or len(chest) != 3 or not pos:
        return None
    far = max(abs(pos["x"] - chest[0] - 0.5), abs(pos["z"] - chest[2] - 0.5))
    if far <= CHEST_NEAR and abs(pos["y"] - chest[1]) <= CHEST_NEAR:
        return None
    return Step("go_to", {"x": chest[0] + 0.5, "y": chest[1], "z": chest[2] + 0.5})


def site(home: list[int], n: int) -> dict[str, int]:
    """Where mine `n` starts: a lane north then south of home, the lanes alternating
    east and west of it, further out each pair."""
    k = n // 2
    lane = LANE_STEP * ((k + 1) // 2) * (1 if k % 2 else -1)
    return {"x": home[0] + lane, "z": home[2] + (-SITE_OUT if n % 2 == 0 else SITE_OUT)}


def decide(obs: dict[str, Any], st: State, *, winding_down: bool = False) -> Step:
    """The next step from the last observation. `winding_down`: the timer ran out: home,
    put things away, then stop."""
    if st.halt:
        return Step("stop", why=st.halt)
    if obs.get("dead"):
        return Step("respawn")
    if st.leave:
        return Step("leave_mine")
    if st.in_hole:
        return Step("hole_up")
    if obs.get("running"):
        # A reflex has the body (a flee, a fight), or a verb a lost answer left running:
        # where it ends up is unknown till done, and a step judged from here (a chest in
        # reach) would fail there.
        return Step("wait", why=f"the bot is busy ({obs['running']})")
    home = (obs.get("home") or {}).get("bed")
    if not isinstance(home, list) or len(home) != 3:
        return Step("stop", why="the bot has no home: place it a bed first")
    if (
        st.home is not None
        and _dist({"x": home[0], "y": home[1], "z": home[2]}, st.home) > HOME_MOVED
    ):
        return Step("stop", why=f"its bed at {st.home} is gone: place it a new one there")
    st.home = home
    pos = obs.get("pos") or {}
    inv: dict[str, int] = obs.get("inv") or {}
    tick = int((obs.get("time") or {}).get("tick") or 0)
    now = phase(tick)
    at_home = _dist(pos, home) <= HOME_NEAR
    go_home = Step("go_to", {"x": home[0] + 0.5, "y": home[1], "z": home[2] + 0.5})
    if st.recover:
        if winding_down or now != "day":
            # Not out in the dark to where it just died: its things are left.
            st.recover = False
        else:
            return Step("recover")
    chests = (obs.get("home") or {}).get("chests")
    to_chest = _to_chest(obs, pos)
    if winding_down or now != "day" or st.full:
        # A full pack is put away even when tonight's putting away is done: a mine has
        # filled it since.
        if chests and (st.full or not st.stored_tonight):
            if to_chest:
                return to_chest
            if not at_home and not (obs.get("home") or {}).get("chest"):
                return go_home
            return Step("deposit", {"items": "all_but_kit"})
        if not at_home:
            return go_home
        if st.full:
            return Step("stop", why="the pack is full and the home has no chest")
        if winding_down:
            return Step("stop", why="the time is up: home, things put away")
        if now == "night":
            return Step("hole_up") if st.hole_next else Step("sleep")
        return Step("wait", why="home for the night; waiting for it to fall")
    if not any(inv.get(p) for p in PICKAXES):
        left = [p for p in PICKAXES if p not in st.withdrawn]
        if chests and left and to_chest:
            return to_chest
        if not at_home and not (chests and left and (obs.get("home") or {}).get("chest")):
            return go_home
        if chests and left:
            return Step("withdraw", {"item": left[0], "count": 1})
        if inv.get("cobblestone", 0) >= 3 and inv.get("stick", 0) >= 2:
            return Step("craft", {"item": "stone_pickaxe", "count": 1})
        return Step("stop", why="no pickaxe, and nothing to make one with")
    if st.ores:
        back = st.ores_from
        ore = st.ores[0]
        if not _trip_fits(tick, back, ore.get("at")):
            # Out and back by dusk or not at all, judged before the walk to the mine: a
            # walk there then home again was a loop all afternoon (trial 8, 2026-12-30).
            # Kept for the morning, whose first step walks back to this mine's start.
            if not at_home:
                return go_home
            return Step("wait", why="too late in the day for an ore trip")
        if back is not None and _dist(pos, [back["x"], 0, back["z"]]) > HOME_NEAR:
            # Run off (a flee): the ores' reach was judged from the mine's start.
            return Step(
                "go_to",
                {"x": back["x"] + 0.5, "y": back["y"], "z": back["z"] + 0.5},
                why=BACK_TO_MINE,
            )
        return Step("mine_to", dict(ore["at"]))
    if mine_length(tick, max(0, min(STAIRS_MAX, int(pos["y"]) - MINE_Y))) < MINE_LENGTH_MIN:
        # Judged before the walk to the site: a mine too late to start is no reason to go.
        if not at_home:
            return go_home
        return Step("wait", why="too late in the day for another mine")
    start = site(home, st.mines)
    if st.at_site != st.mines and _dist(pos, [start["x"], 0, start["z"]]) > HOME_NEAR:
        return Step("go_to", {"x": start["x"] + 0.5, "z": start["z"] + 0.5}, site=st.mines)
    here = {"x": int(pos["x"] // 1), "y": int(pos["y"] // 1), "z": int(pos["z"] // 1)}
    # The side from where the bot stands, as the pack anchors the stair: a walk ends up
    # to HOME_NEAR from the site, so the first lanes' bot is often east or west of home.
    down = stairs(max(0, min(STAIRS_MAX, int(pos["y"]) - MINE_Y)), st.mines, here["x"] - home[0])
    # The stair as planned may be up to 3 shorter than judged above: never below the least.
    length = max(MINE_LENGTH_MIN, mine_length(tick, down))
    return Step(
        "strip_mine",
        {
            "dir": mine_dir(st.mines),
            "down": down,
            "length": length,
            "branch_every": BRANCH_EVERY,
            "branch_len": BRANCH_LEN,
        },
        start=here,
    )


def mine_length(tick: int, down: int) -> int:
    """The tunnel's length for a mine started at `tick` with a stair `down` deep: the
    longest, to MINE_LENGTH, whose moves (each tunnel block with its share of branches,
    out and back) fit before dusk."""
    per_block = 1 + 2 * BRANCH_LEN / BRANCH_EVERY
    left = _before_dusk(tick) / MINE_MOVE_TICKS - down
    return max(0, min(MINE_LENGTH, int(left / per_block)))


def _before_dusk(tick: int) -> int:
    """Ticks to the coming dusk. The day phase starts before midnight's wrap (dawn), so
    a time past dusk is the morning before it."""
    t = tick % DAY_TICKS
    if t >= DUSK:
        t -= DAY_TICKS
    return DUSK - t


def _trip_fits(tick: int, start: dict[str, Any] | None, at: Any) -> bool:
    """Whether a mine_to from `start` to `at` (its stair down and tunnel across, then the
    same way back) is done by dusk."""
    if start is None or not isinstance(at, dict):
        return True
    down = max(0, int(start["y"]) - int(at.get("y", start["y"])))
    across = abs(int(at.get("x", start["x"])) - int(start["x"])) + abs(
        int(at.get("z", start["z"])) - int(start["z"])
    )
    return 2 * (down + across) * MINE_MOVE_TICKS <= _before_dusk(tick)


def _reachable(start: dict[str, Any] | None, at: Any) -> bool:
    """Whether the pack would plan a `mine_to` to `at` from `start` (its refusals)."""
    if start is None or not isinstance(at, dict):
        return False
    try:
        dx, dy, dz = (int(at[k]) - start[k] for k in ("x", "y", "z"))
    except (KeyError, TypeError, ValueError):
        return False
    if abs(dx) > MINE_TO_SIDE or abs(dz) > MINE_TO_SIDE or -dy > MINE_TO_DOWN:
        return False
    if dy > MINE_TO_UP or dy > abs(dx) + abs(dz):
        return False
    return not (dx == 0 and dz == 0 and -2 <= dy <= 1)


def learn(step: Step, answer: dict[str, Any], st: State) -> None:
    """What a verb's outcome changes in the routine's state."""
    status = answer.get("status")
    outcome = str(answer.get("outcome") or answer.get("why") or "")
    st.last_verb = step.verb
    st.walks = st.walks + 1 if step.verb == "go_to" else 0
    if st.walks >= WALKS_MAX:
        st.halt = (
            f"it walked {st.walks} times in a row and did nothing else: {step.why or step.args}"
        )
    if step.verb == "hole_up":
        if outcome.startswith("busy with"):
            # A reflex still running: the hole is as it was, and it's sent again.
            st.pause = True
            return
        # Its word on where the body is, a cut short night or not. An answer without it
        # (a sidecar blip) is no word: the bot may well still be sealed in.
        if "hole" in answer:
            st.in_hole = bool(answer.get("hole"))
    if outcome.startswith("interrupted:"):
        # A reflex took the body (fleeing a creeper, eating, fighting back): no fault,
        # and it may have run off. Wait, walk back to the site, and dig to the same ore
        # again; a mine cut short is left, as its stair is dug (seen on the box,
        # 2026-12-30: three flees from one creeper stopped the routine).
        st.pause = True
        st.at_site = -1
        st.interrupts += 1
        if st.interrupts >= INTERRUPTS_MAX:
            st.halt = f"reflexes keep cutting in: {outcome}"
        if step.verb in ("strip_mine", "mine_to"):
            # It dug before the cut: tonight's putting away is still to come.
            st.stored_tonight = False
            st.withdrawn.clear()
            st.blocks += int(answer.get("broken") or 0)
            st.emptied = st.emptied and not answer.get("broken")
            st.leave = bool(answer.get("way_out"))
        if step.verb == "strip_mine":
            st.mines += 1
        if step.verb == "recover":
            # Cut short inside the mine it went back into: out its way, then back again.
            st.leave = bool(answer.get("way_out"))
        return
    if step.verb == "recover":
        if outcome.startswith("busy with"):
            st.pause = True
            return
        # Once only, got or not: a walk it can't make is no fault, and things left lying
        # aren't worth a second death. Ended down a mine, it climbs out its way first.
        st.recover = False
        st.leave = bool(answer.get("way_out"))
        if status == "done":
            st.interrupts = 0
        return
    if step.verb == "leave_mine":
        if outcome.startswith("busy with"):
            # A reflex still running (the creeper followed): it never started, so the
            # way out is tried again after the wait, not lost to a walk that can't climb.
            st.pause = True
            return
        # Out, or stuck on its own stair: either way the next step is a walk, and one
        # stuck the same way counts its fails there.
        st.leave = False
        if status != "done":
            st.fails += 1
        return
    if status == "done" and step.verb != "go_to":
        # Walks don't count: a cut dig, a walk back and the dig cut again is the loop.
        st.interrupts = 0
    if step.why == BACK_TO_MINE and status != "done":
        # Stuck in the mine's tunnel or on the way: those ores are left, not a fault.
        st.ores.clear()
        st.ores_from = None
        return
    if status == "done":
        # A walk is no progress in itself: mines that keep failing, each at its own site,
        # or a craft that fails between walks to the chest and the bed, still add up.
        if step.verb != "go_to":
            st.fails = 0
    elif not (step.verb == "mine_to" and status == "refused") and step.verb != "withdraw":
        # An ore the pack won't plan a way to is skipped, and a pickaxe the chest hasn't
        # is the next kind asked for: neither is a fault.
        st.fails += 1
    if step.verb == "withdraw":
        st.withdrawn.append(str(step.args.get("item")))
    elif step.verb in ("strip_mine", "mine_to", "craft"):
        st.withdrawn.clear()
    if step.verb == "go_to" and status == "done":
        # Any other walk (home, mostly) leaves the site: the next mine walks back to it.
        st.at_site = step.site if step.site is not None else -1
    if step.verb in ("strip_mine", "mine_to"):
        # A working day: tonight's putting away is still to come.
        st.stored_tonight = False
    if step.verb == "sleep" and status != "done":
        # A night with a mob about or players up is waited out, not a fault; a bed that
        # won't work is one, so it stops in time rather than try all night.
        if any(w in outcome for w in ("mob", "players", "woken")):
            st.fails = 0
        st.hole_next = True
        st.pause = True
    elif step.verb == "respawn" and status == "done":
        # Back at the bed, its kit restored: any site walk is to start again.
        st.deaths += 1
        st.at_site = -1
        st.leave = False
        st.in_hole = False
        st.hole_next = False
        st.recover = bool(answer.get("drops"))
        if st.deaths >= DEATHS_MAX:
            st.halt = f"it died {st.deaths} times: somewhere safer, or armor and torches first"
    elif step.verb == "deposit":
        if outcome == "the chest is full":
            st.halt = "the chests are full: give the home another chest"
        elif outcome.startswith(CHEST_LASTING):
            # Its chest out of reach from where the walk home ended, joined to another:
            # each night would fail the same way.
            st.halt = f"it can't put things away: {outcome}"
        elif status != "done" and outcome != "nothing to put away":
            # A sidecar blip: tried again, and the fail count stops it if it lasts.
            return
        st.emptied = True
        st.stored_tonight = True
        st.full = False
    elif step.verb == "sleep" and status == "done":
        st.stored_tonight = False
    elif step.verb == "hole_up":
        # Out at sunup is a night done; a hole it couldn't dig or leave is a fault, and
        # the next night starts with the bed again.
        st.hole_next = False
        if status == "done":
            st.stored_tonight = False
        else:
            st.pause = True
    elif step.verb == "strip_mine":
        st.mines += 1
        st.blocks += int(answer.get("broken") or 0)
        st.emptied = st.emptied and not answer.get("broken")
        if outcome == "inventory full":
            if not answer.get("broken") and st.emptied:
                st.halt = "the pack is full and putting away didn't empty it"
            st.full = True
        ores = [
            o
            for o in answer.get("ores") or []
            if o.get("block") in WANTED_ORES
            and _reachable(step.start, o.get("at"))
            # One no whole day could fit would have it wait at home every afternoon.
            and _trip_fits(0, step.start, o.get("at"))
        ]
        st.ores = ores[:ORE_TRIPS]
        st.ores_from = step.start
    elif step.verb == "mine_to":
        if st.ores:
            st.ores.pop(0)
        st.blocks += int(answer.get("broken") or 0)
        st.emptied = st.emptied and not answer.get("broken")
        if answer.get("reached"):
            st.ores_dug += 1
        if outcome == "inventory full":
            st.full = True
            st.ores.clear()


Send = Callable[[str, dict[str, Any]], Awaitable[dict[str, Any]]]


class Routine:
    """Runs `decide` for up to `hours`, one verb at a time. `send` runs one verb to its
    outcome; `observe` reads the bot; `anyone_on` says whether a real player is online."""

    def __init__(
        self,
        send: Send,
        observe: Callable[[], Awaitable[dict[str, Any]]],
        anyone_on: Callable[[], Awaitable[bool]],
        *,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._send = send
        self._observe = observe
        self._anyone_on = anyone_on
        self._clock = clock
        self._sleep = sleep
        self.task: asyncio.Task[None] | None = None
        self.state = State()
        self.until: float | None = None
        self.alone = False
        self.stopped_why = ""
        self.doing = ""
        # The pack's progress, from its last plan.
        self.tally: dict[str, Any] = {}

    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, hours: float, *, alone: bool) -> None:
        if self.running():
            raise RuntimeError("the routine is already running")
        if not 0 < hours <= HOURS_MAX:
            raise ValueError(f"hours is more than 0 and at most {HOURS_MAX}")
        self.state = State()
        self.tally = {}
        self.until = self._clock() + hours * 3600
        self.alone = alone
        self.stopped_why = ""
        self.task = asyncio.create_task(self._run())

    def cancel(self) -> None:
        if self.task is not None:
            self.task.cancel()

    async def wait(self) -> None:
        if self.task is not None:
            with contextlib.suppress(asyncio.CancelledError):
                await self.task

    def status(self) -> dict[str, Any]:
        st = self.state
        left = max(0.0, (self.until or 0) - self._clock()) if self.running() else 0.0
        return {
            "running": self.running(),
            "alone": self.alone,
            "left_s": round(left),
            "doing": self.doing,
            "stopped": self.stopped_why,
            "mines": int(self.tally.get("mines", st.mines)),
            "blocks": int(self.tally.get("blocks", st.blocks)),
            "ores_dug": int(self.tally.get("ores_dug", st.ores_dug)),
            "deaths": int(self.tally.get("deaths", st.deaths)),
        }

    async def _run(self) -> None:
        try:
            self.stopped_why = await self._loop()
        except asyncio.CancelledError:
            self.stopped_why = "stopped"
            raise
        except Exception as exc:  # A bug must end the routine, not loop it.
            log.exception("minecraft.routine_failed")
            self.stopped_why = f"failed: {exc!r}"[:200]
        finally:
            self.doing = ""

    async def _loop(self) -> str:
        unseen = 0
        fresh = True
        blip = ""
        refused = False
        while True:
            over = self._clock() >= (self.until or 0)
            if not self.alone and not await self._anyone_on() and not over:
                self.doing = "paused: nobody is on"
                await self._sleep(IDLE_S)
                continue
            asked = {"winding_down": over, "fresh": fresh, "blip": blip, "refused": refused}
            got = await self._send("plan", asked)
            # Said once: a retry after a lost answer must not teach the next step this one's.
            blip, refused = "", False
            why = str(got.get("why") or "")
            if "unknown op" in why or "unknown verb: plan" in why:
                # A pack from before the plan op: the same policy, run here.
                return await self._local_loop()
            step = got.get("step")
            if got.get("status") != "done" or not isinstance(step, dict):
                # The sidecar didn't answer (restarting, another world loaded): try again
                # a little, then stop with its reason.
                unseen += 1
                if unseen >= FAILS_MAX:
                    return f"plan failed {FAILS_MAX} times: {why or got.get('status')}"
                await self._sleep(IDLE_S)
                continue
            unseen = 0
            fresh = False
            if isinstance(got.get("tally"), dict):
                self.tally = got["tally"]
            verb = str(step.get("verb"))
            if verb == "stop":
                return str(step.get("why") or "stopped")
            if verb == "wait":
                self.doing = str(step.get("why") or "waiting")
                await self._sleep(IDLE_S)
                continue
            self.doing = verb
            answer = await self._send(verb, step.get("args") or {})
            # The pack learns from its own answer when it gave one; this is for when the
            # step failed short of it (the wrapper refused it, the sidecar didn't answer).
            if answer.get("status") != "done":
                blip = str(answer.get("why") or answer.get("status") or "no answer")[:160]
                refused = answer.get("status") == "refused"

    async def _local_loop(self) -> str:
        self.tally = {}
        unseen = 0
        while True:
            over = self._clock() >= (self.until or 0)
            if not self.alone and not await self._anyone_on() and not over:
                self.doing = "paused: nobody is on"
                await self._sleep(IDLE_S)
                continue
            obs = await self._observe()
            if "unseen" in obs:
                # The sidecar didn't answer (restarting, another world loaded): try again
                # a little, then stop with its reason.
                unseen += 1
                if unseen >= FAILS_MAX:
                    return f"observe failed {FAILS_MAX} times: {obs['unseen']}"
                await self._sleep(IDLE_S)
                continue
            unseen = 0
            step = decide(obs, self.state, winding_down=over)
            if step.verb == "stop":
                return step.why
            if step.verb == "wait":
                # A wait is the routine choosing to stay: walks around it (home after a
                # flee) aren't a back-and-forth.
                self.state.walks = 0
                self.doing = step.why
                await self._sleep(IDLE_S)
                continue
            self.doing = step.verb
            answer = await self._send(step.verb, step.args)
            learn(step, answer, self.state)
            if self.state.pause:
                self.state.pause = False
                await self._sleep(IDLE_S)
            if self.state.fails >= FAILS_MAX:
                why = answer.get("outcome") or answer.get("why") or answer.get("status")
                return f"{step.verb} failed {FAILS_MAX} times: {why}"
