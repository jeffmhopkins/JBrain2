"""The bot's standing routine (docs/plans/MINECRAFT_BOT_PLAN.md §B2b, step 3): mine from
home by day, walk home and put things away before dark, sleep, and again. Code decides
every step, never the model, so it costs no GPU and runs for hours. Each step is one
verb through the same wrapper and protected-points send as a goal's (`botbrain.run_verb`).

`decide` is the whole policy, a pure function of the last observation and the routine's
own small state. `Routine` runs it: one at a time with a goal, for a set number of hours,
and only while a real player is on unless the owner said it may work alone."""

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
# Dig sites: four mines (one each way) from each, the sites spiraling out from home by
# this much, so a new mine never runs down an old one's tunnel.
SITE_STEP = 9
MINE_LENGTH = 32
BRANCH_EVERY = 4
BRANCH_LEN = 4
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
    # The dig site (its ring of four mines) the bot last walked to: a walk ends near the
    # spot, never on it, so arriving counts as being there.
    at_site: int = -1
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


def phase(tick: int) -> str:
    t = tick % DAY_TICKS
    if NIGHT <= t < MORNING:
        return "night"
    if DUSK <= t < NIGHT:
        return "dusk"
    return "day"


def _dist(a: dict[str, Any], b: list[int]) -> float:
    return float(((a["x"] - b[0] - 0.5) ** 2 + (a["z"] - b[2] - 0.5) ** 2) ** 0.5)


def site(home: list[int], n: int) -> dict[str, int]:
    """Where mine `n` starts: home for the first four, then a spiral of sites around it."""
    ring = n // 4
    if ring == 0:
        return {"x": home[0] + 1, "z": home[2] + 1}
    k = ring - 1
    dx, dz = ((1, 0), (0, 1), (-1, 0), (0, -1))[k % 4]
    r = SITE_STEP * (k // 4 + 1)
    return {"x": home[0] + dx * r, "z": home[2] + dz * r}


def decide(obs: dict[str, Any], st: State, *, winding_down: bool = False) -> Step:
    """The next step from the last observation. `winding_down`: the timer ran out (or
    the switch went off with nobody on): home, put things away, then stop."""
    if obs.get("dead"):
        return Step("respawn")
    home = (obs.get("home") or {}).get("bed")
    if not isinstance(home, list) or len(home) != 3:
        return Step("stop", why="the bot has no home: place it a bed first")
    pos = obs.get("pos") or {}
    inv: dict[str, int] = obs.get("inv") or {}
    tick = int((obs.get("time") or {}).get("tick") or 0)
    now = phase(tick)
    at_home = _dist(pos, home) <= HOME_NEAR
    go_home = Step("go_to", {"x": home[0] + 0.5, "y": home[1], "z": home[2] + 0.5})
    if winding_down or now != "day" or st.full:
        if not at_home:
            return go_home
        if not st.stored_tonight and (obs.get("home") or {}).get("chests"):
            return Step("deposit", {"items": "all_but_kit"})
        if winding_down:
            return Step("stop", why="the time is up: home, things put away")
        if now == "night":
            return Step("sleep")
        if st.full:
            return Step("wait", why="put away; the next mine starts")
        return Step("wait", why="home for the night; waiting for it to fall")
    if not any(inv.get(p) for p in PICKAXES):
        if not at_home:
            return go_home
        if (obs.get("home") or {}).get("chests") and st.last_verb != "withdraw":
            return Step("withdraw", {"item": "stone_pickaxe", "count": 1})
        if inv.get("cobblestone", 0) >= 3 and inv.get("stick", 0) >= 2:
            return Step("craft", {"item": "stone_pickaxe", "count": 1})
        return Step("stop", why="no pickaxe, and nothing to make one with")
    if st.ores:
        ore = st.ores[0]
        return Step("mine_to", dict(ore["at"]))
    start = site(home, st.mines)
    ring = st.mines // 4
    if st.at_site != ring and _dist(pos, [start["x"], 0, start["z"]]) > HOME_NEAR:
        return Step("go_to", {"x": start["x"] + 0.5, "z": start["z"] + 0.5}, site=ring)
    down = max(0, min(STAIRS_MAX, int(pos["y"]) - MINE_Y))
    return Step(
        "strip_mine",
        {
            "dir": ("north", "east", "south", "west")[st.mines % 4],
            "down": down,
            "length": MINE_LENGTH,
            "branch_every": BRANCH_EVERY,
            "branch_len": BRANCH_LEN,
        },
    )


def learn(step: Step, answer: dict[str, Any], st: State) -> None:
    """What a verb's outcome changes in the routine's state."""
    status = answer.get("status")
    outcome = str(answer.get("outcome") or answer.get("why") or "")
    st.last_verb = step.verb
    st.fails = 0 if status == "done" else st.fails + 1
    if step.site is not None and status == "done":
        st.at_site = step.site
    if step.verb in ("strip_mine", "mine_to"):
        # A working day: tonight's putting away is still to come.
        st.stored_tonight = False
    if step.verb == "sleep" and status != "done":
        # Not a fault: a night with a mob about or players up is waited out.
        st.fails = 0
        st.pause = True
    elif step.verb == "respawn" and status == "done":
        st.deaths += 1
        st.full = True
    elif step.verb == "deposit":
        # A full chest still counts as stored: it never loops on putting away.
        st.stored_tonight = True
        st.full = False
    elif step.verb == "sleep" and status == "done":
        st.stored_tonight = False
    elif step.verb == "strip_mine":
        st.mines += 1
        st.blocks += int(answer.get("broken") or 0)
        if outcome == "inventory full":
            st.full = True
        ores = [o for o in answer.get("ores") or [] if o.get("block") in WANTED_ORES]
        st.ores = ores[:ORE_TRIPS]
    elif step.verb == "mine_to":
        if st.ores:
            st.ores.pop(0)
        st.blocks += int(answer.get("broken") or 0)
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

    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def start(self, hours: float, *, alone: bool) -> None:
        if self.running():
            raise RuntimeError("the routine is already running")
        if not 0 < hours <= HOURS_MAX:
            raise ValueError(f"hours is more than 0 and at most {HOURS_MAX}")
        self.state = State()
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
            "mines": st.mines,
            "blocks": st.blocks,
            "ores_dug": st.ores_dug,
            "deaths": st.deaths,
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
        while True:
            over = self._clock() >= (self.until or 0)
            if not self.alone and not await self._anyone_on() and not over:
                self.doing = "paused: nobody is on"
                await self._sleep(IDLE_S)
                continue
            obs = await self._observe()
            step = decide(obs, self.state, winding_down=over)
            if step.verb == "stop":
                return step.why
            if step.verb == "wait":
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
