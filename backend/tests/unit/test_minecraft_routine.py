"""The bot's standing routine (docs/plans/MINECRAFT_BOT_PLAN.md §B2b step 3): the policy as
a pure function of an observation, what each outcome teaches it, and the runner's pause,
timer, wind-down and stops, against a fake body."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from jbrain.minecraft import routine as r

HOME = {"bed": [100, 64, 200], "chests": 1}
DAY = {"tick": 1000}
DUSK = {"tick": 11_500}
NIGHT = {"tick": 15_000}


def obs(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "pos": {"x": 101.5, "y": 64, "z": 201.5},
        "inv": {"stone_pickaxe": 1},
        "time": DAY,
        "home": HOME,
    }
    return {**base, **kw}


def test_the_clock_reads_as_day_dusk_and_night() -> None:
    assert [r.phase(t) for t in (0, 10_999, 11_000, 12_542, 23_459, 23_460, 24_000 + 13_000)] == [
        "day",
        "day",
        "dusk",
        "night",
        "night",
        "day",
        "night",
    ]


def test_dead_respawns_and_no_home_stops() -> None:
    assert r.decide({"dead": True}, r.State()).verb == "respawn"
    step = r.decide(obs(home=None), r.State())
    assert (step.verb, step.why) == ("stop", "the bot has no home: place it a bed first")


def test_by_day_each_mine_walks_to_its_own_lane_and_mines_away_from_home() -> None:
    st = r.State()
    step = r.decide(obs(), st)
    # The first lane starts north of the bed, out of the home's way.
    assert (step.verb, step.args, step.site) == ("go_to", {"x": 100.5, "z": 194.5}, 0)
    r.learn(step, {"status": "done", "outcome": "arrived"}, st)
    step = r.decide(obs(), st)
    assert step.verb == "strip_mine"
    assert step.args == {
        "dir": "north",
        # 48 to the aim, 45 to turn the stair's square away from home.
        "down": 45,
        "length": r.MINE_LENGTH,
        "branch_every": r.BRANCH_EVERY,
        "branch_len": r.BRANCH_LEN,
    }
    # Each mine its own site: the next walks to its lane first.
    r.learn(step, {"status": "done", "outcome": "finished"}, st)
    step = r.decide(obs(), st)
    assert (step.verb, step.args, step.site) == ("go_to", {"x": 100.5, "z": 206.5}, 1)
    r.learn(step, {"status": "done", "outcome": "arrived"}, st)
    assert r.decide(obs(), st).args["dir"] == "south"
    # Lanes alternate east and west of home, further out each pair, never sharing a line.
    starts = [r.site([0, 64, 0], n) for n in range(10)]
    assert [s["x"] for s in starts] == [0, 0, 11, 11, -11, -11, 22, 22, -22, -22]
    assert [s["z"] for s in starts] == [-6, 6] * 5
    assert [r.mine_dir(n) for n in range(4)] == ["north", "south", "north", "south"]
    # Deep down already: no stairs past 48, and none below the aim.
    at = r.State(at_site=0)
    assert r.decide(obs(pos={"x": 101.5, "y": 100, "z": 201.5}), at).args["down"] == 45
    assert r.decide(obs(pos={"x": 101.5, "y": 10, "z": 201.5}), at).args["down"] == 0


def test_ores_a_mine_saw_are_dug_to_before_the_next_mine() -> None:
    st = r.State()
    step = r.Step("strip_mine", start={"x": 1, "y": 30, "z": 20})
    ores = [
        {"block": "iron_ore", "at": {"x": 1, "y": 20, "z": 2}},
        {"block": "copper_ore", "at": {"x": 2, "y": 20, "z": 2}},
        {"block": "coal_ore", "at": {"x": 3, "y": 20, "z": 2}},
        # Past the pack's reach from the mine's start: across, down, up, steep, beneath.
        {"block": "iron_ore", "at": {"x": 26, "y": 20, "z": 20}},
        {"block": "iron_ore", "at": {"x": 1, "y": -19, "z": 22}},
        {"block": "iron_ore", "at": {"x": 1, "y": 39, "z": 2}},
        {"block": "iron_ore", "at": {"x": 2, "y": 33, "z": 21}},
        {"block": "iron_ore", "at": {"x": 1, "y": 28, "z": 20}},
        {"block": "gold_ore", "at": "nowhere"},
    ]
    r.learn(step, {"status": "done", "outcome": "finished", "broken": 90, "ores": ores}, st)
    assert (st.mines, st.blocks) == (1, 90)
    assert [o["block"] for o in st.ores] == ["iron_ore", "coal_ore"]
    # From the mine's start, where its walk back ends.
    nxt = r.decide(obs(pos={"x": 1.5, "y": 30, "z": 20.5}), st)
    assert (nxt.verb, nxt.args) == ("mine_to", {"x": 1, "y": 20, "z": 2})
    r.learn(nxt, {"status": "done", "reached": True, "broken": 12}, st)
    assert (st.ores_dug, st.blocks, len(st.ores)) == (1, 102, 1)
    # One the pack still won't plan is skipped, never a fault.
    r.learn(nxt, {"status": "refused", "why": "protected"}, st)
    assert (st.fails, len(st.ores)) == (0, 0)
    st.ores = [ores[2]]
    r.learn(nxt, {"status": "done", "outcome": "inventory full", "broken": 3}, st)
    assert st.full and st.ores == []


def test_dusk_sends_it_home_to_put_things_away_and_night_to_bed() -> None:
    st = r.State()
    away = {"x": 140.0, "y": 64, "z": 200.0}
    step = r.decide(obs(time=DUSK, pos=away), st)
    assert (step.verb, step.args) == ("go_to", {"x": 100.5, "y": 64, "z": 200.5})
    step = r.decide(obs(time=DUSK), st)
    assert (step.verb, step.args) == ("deposit", {"items": "all_but_kit"})
    r.learn(step, {"status": "done", "moved": {"cobblestone": 40}}, st)
    assert r.decide(obs(time=DUSK), st).verb == "wait"
    step = r.decide(obs(time=NIGHT), st)
    assert step.verb == "sleep"
    # A mob about: waited out, never counted as a failure.
    r.learn(step, {"status": "refused", "why": "a hostile mob is within 8 blocks"}, st)
    assert (st.fails, st.pause) == (0, True)
    r.learn(step, {"status": "failed", "why": "the night goes on: players still up"}, st)
    assert (st.fails, st.pause) == (0, True)
    # A bed that won't work is a fault: it stops in time, never tries all night.
    st.pause = False
    r.learn(step, {"status": "failed", "why": "the game didn't let it sleep"}, st)
    assert (st.fails, st.pause) == (1, True)
    r.learn(step, {"status": "done", "outcome": "slept", "skipped": True}, st)
    assert not st.stored_tonight
    # No chest at home: straight to bed.
    assert r.decide(obs(time=NIGHT, home={"bed": [100, 64, 200], "chests": 0}), r.State()).verb == (
        "sleep"
    )


def test_a_full_inventory_goes_home_to_put_away_then_mines_again() -> None:
    st = r.State(stored_tonight=True)
    r.learn(r.Step("strip_mine"), {"status": "done", "outcome": "inventory full", "broken": 9}, st)
    assert st.full and not st.halt
    assert r.decide(obs(pos={"x": 150.0, "y": 30, "z": 150.0}), st).verb == "go_to"
    # Full is a putting away, whatever was put away tonight.
    st.stored_tonight = True
    step = r.decide(obs(), st)
    assert step.verb == "deposit"
    r.learn(step, {"status": "done"}, st)
    assert not st.full
    assert r.decide(obs(), st).verb == "go_to"


def test_full_chests_or_no_chest_stop_it_rather_than_loop() -> None:
    st = r.State(full=True)
    r.learn(r.Step("deposit"), {"status": "failed", "why": "the chest is full"}, st)
    assert r.decide(obs(), st) == r.Step(
        "stop", why="the chests are full: give the home another chest"
    )
    st = r.State(full=True)
    r.learn(r.Step("deposit"), {"status": "failed", "why": "needs a chest it placed within 4"}, st)
    assert r.decide(obs(), st) == r.Step(
        "stop", why="it can't put things away: needs a chest it placed within 4"
    )
    # A sidecar blip is tried again; its fail count stops it if it lasts.
    st = r.State(full=True)
    r.learn(r.Step("deposit"), {"status": "failed", "why": "the sidecar didn't answer"}, st)
    assert (st.halt, st.stored_tonight, st.fails) == ("", False, 1)
    assert r.decide(obs(), st).verb == "deposit"
    # Nothing to put away is no fault.
    st = r.State(full=True)
    r.learn(r.Step("deposit"), {"status": "failed", "why": "nothing to put away"}, st)
    assert not st.halt
    # Still full right after putting away: stopped. Full at the start: home first.
    full = {"status": "done", "outcome": "inventory full", "broken": 0}
    st = r.State(full=True)
    r.learn(r.Step("deposit"), {"status": "failed", "why": "nothing to put away"}, st)
    walk = r.decide(obs(), st)
    r.learn(walk, {"status": "done"}, st)
    r.learn(r.Step("strip_mine"), full, st)
    assert r.decide(obs(), st) == r.Step(
        "stop", why="the pack is full and putting away didn't empty it"
    )
    # A dig that broke something since: the next full pack is put away as usual.
    st = r.State(emptied=True)
    r.learn(r.Step("strip_mine"), {"status": "done", "broken": 40}, st)
    r.learn(r.Step("strip_mine"), full, st)
    assert not st.halt
    st = r.State()
    r.learn(r.Step("strip_mine"), full, st)
    assert not st.halt and r.decide(obs(), st).verb == "deposit"
    st = r.State(full=True)
    assert r.decide(obs(home={"bed": [100, 64, 200], "chests": 0}), st) == r.Step(
        "stop", why="the pack is full and the home has no chest"
    )


def test_a_death_respawns_and_a_walk_home_leaves_the_site() -> None:
    st = r.State(mines=5, at_site=1)
    r.learn(r.Step("respawn"), {"status": "done"}, st)
    assert (st.deaths, st.full, st.at_site) == (1, False, -1)
    # Its pickaxe gone anyway: the chest's best first.
    assert r.decide(obs(inv={}), st).verb == "withdraw"
    st = r.State(mines=5, at_site=1)
    r.learn(r.Step("go_to", {"x": 100.5, "z": 200.5}), {"status": "done"}, st)
    assert st.at_site == -1
    step = r.decide(obs(), st)
    assert (step.verb, step.site) == ("go_to", 5)


def test_without_a_pickaxe_it_takes_one_from_its_chest_or_makes_one() -> None:
    st = r.State()
    bare = obs(inv={})
    away = obs(inv={}, pos={"x": 150.0, "y": 64, "z": 150.0})
    assert r.decide(away, st).verb == "go_to"
    # Each kind asked of the chest once, the best first, and none of it a fault.
    for kind in r.PICKAXES:
        step = r.decide(bare, st)
        assert (step.verb, step.args) == ("withdraw", {"item": kind, "count": 1})
        r.learn(step, {"status": "failed", "why": f"no {kind} in its chest"}, st)
    assert st.fails == 0
    assert r.decide(bare, st).verb == "stop"
    makings = obs(inv={"cobblestone": 3, "stick": 2})
    assert r.decide(makings, st).args == {"item": "stone_pickaxe", "count": 1}


def test_winding_down_goes_home_puts_away_and_stops() -> None:
    st = r.State()
    away = obs(pos={"x": 150.0, "y": 64, "z": 150.0})
    assert r.decide(away, st, winding_down=True).verb == "go_to"
    assert r.decide(obs(), st, winding_down=True).verb == "deposit"
    st.stored_tonight = True
    step = r.decide(obs(), st, winding_down=True)
    assert (step.verb, step.why) == ("stop", "the time is up: home, things put away")


class Body:
    """A fake bot: each observe is the next of `seen`, and each verb answers done."""

    def __init__(self, seen: list[dict[str, Any]]) -> None:
        self.seen = seen
        self.sent: list[str] = []
        self.answers: dict[str, dict[str, Any]] = {}
        self.players = True
        self.slept: list[float] = []
        self.now = 0.0

    async def send(self, verb: str, args: dict[str, Any]) -> dict[str, Any]:
        if verb == "plan":
            # A pack from before the plan op: the runner decides here (`_local_loop`).
            return {"status": "refused", "why": "unknown op"}
        self.sent.append(verb)
        self.now += 60
        return self.answers.get(verb, {"status": "done"})

    async def observe(self) -> dict[str, Any]:
        return self.seen.pop(0) if len(self.seen) > 1 else self.seen[0]

    async def anyone_on(self) -> bool:
        return self.players

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        self.now += s
        await asyncio.sleep(0)

    def routine(self) -> r.Routine:
        return r.Routine(
            self.send, self.observe, self.anyone_on, clock=lambda: self.now, sleep=self.sleep
        )


async def test_the_runner_mines_until_the_time_is_up_then_winds_down_home() -> None:
    body = Body([obs()])
    run = body.routine()
    run.start(0.5, alone=False)
    await run.wait()
    # 30 minutes at a minute a verb: a walk to each mine's own site, then the mine.
    assert body.sent[:4] == ["go_to", "strip_mine"] * 2
    assert body.sent.count("go_to") <= body.sent.count("strip_mine") + 2
    assert body.sent[-1] == "deposit"
    assert run.stopped_why == "the time is up: home, things put away"
    assert run.status()["mines"] == body.sent.count("strip_mine")
    assert not run.running()


async def test_with_nobody_on_it_pauses_unless_it_may_work_alone() -> None:
    body = Body([obs()])
    body.players = False
    run = body.routine()
    run.start(0.1, alone=False)
    await run.wait()
    # Paused the whole time, then the timer's wind-down runs anyway: home, put away, stop.
    assert body.sent == ["deposit"]
    assert r.IDLE_S in body.slept
    body2 = Body([obs()])
    body2.players = False
    run2 = body2.routine()
    run2.start(0.1, alone=True)
    await run2.wait()
    assert "strip_mine" in body2.sent


async def test_a_verb_failing_again_and_again_stops_it_with_why() -> None:
    body = Body([obs()])
    body.answers["strip_mine"] = {"status": "refused", "why": "stand on solid ground"}
    run = body.routine()
    run.start(1, alone=True)
    await run.wait()
    assert run.stopped_why == "strip_mine failed 3 times: stand on solid ground"
    # Each at its own site: the walks between never reset the count.
    assert body.sent == ["go_to", "strip_mine"] * 3


async def test_start_refuses_twice_and_bad_hours_and_cancel_says_stopped() -> None:
    body = Body([obs(time=DUSK)])
    run = body.routine()
    with pytest.raises(ValueError):
        run.start(0, alone=True)
    with pytest.raises(ValueError):
        run.start(25, alone=True)
    run.start(2, alone=True)
    with pytest.raises(RuntimeError):
        run.start(2, alone=True)
    await asyncio.sleep(0)
    run.cancel()
    await run.wait()
    assert run.stopped_why == "stopped"
    assert run.status()["running"] is False


async def test_a_bug_in_a_step_ends_the_routine_and_says_so() -> None:
    body = Body([obs()])

    async def broken(_verb: str, _args: dict[str, Any]) -> dict[str, Any]:
        raise KeyError("x")

    run = r.Routine(broken, body.observe, body.anyone_on, clock=lambda: 0.0, sleep=body.sleep)
    run.start(1, alone=True)
    await run.wait()
    assert run.stopped_why.startswith("failed: KeyError")


async def test_a_sidecar_that_wont_answer_stops_it_with_the_reason_not_no_home() -> None:
    body = Body([{"unseen": "the minecraft service is restarting"}])
    run = body.routine()
    run.start(1, alone=True)
    await run.wait()
    assert run.stopped_why == "observe failed 3 times: the minecraft service is restarting"
    assert body.sent == [] and body.slept == [r.IDLE_S, r.IDLE_S]


class Pack:
    """A fake pack with the plan op: each plan answers the next of `steps`, and every
    verb answers done."""

    def __init__(self, steps: list[dict[str, Any]]) -> None:
        self.steps = steps
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, dict[str, Any]] = {}
        self.slept: list[float] = []

    async def send(self, verb: str, args: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((verb, args))
        if verb == "plan":
            return self.steps.pop(0)
        return self.answers.get(verb, {"status": "done"})

    async def sleep(self, s: float) -> None:
        self.slept.append(s)
        await asyncio.sleep(0)

    def routine(self) -> r.Routine:
        async def nobody_asked() -> dict[str, Any]:
            raise AssertionError("the pack observes for itself")

        async def on() -> bool:
            return True

        return r.Routine(self.send, nobody_asked, on, clock=lambda: 0.0, sleep=self.sleep)


def plan(verb: str, args: dict[str, Any] | None = None, why: str = "") -> dict[str, Any]:
    tally = {"mines": 2, "blocks": 90, "ores_dug": 1, "deaths": 0}
    return {
        "status": "done",
        "step": {"verb": verb, "args": args or {}, "why": why},
        "tally": tally,
    }


async def test_with_a_pack_that_plans_the_runner_runs_its_steps_and_its_stop() -> None:
    pack = Pack(
        [
            plan("go_to", {"x": 1.5, "z": 2.5}),
            plan("wait", why="the bot is busy (flee)"),
            plan("strip_mine", {"dir": "north", "down": 9, "length": 8}),
            plan("stop", why="the time is up: home, things put away"),
        ]
    )
    pack.answers["strip_mine"] = {
        "status": "failed",
        "why": "the sidecar didn't answer",
        "blip": True,
    }
    run = pack.routine()
    run.start(1, alone=True)
    await run.wait()
    assert run.stopped_why == "the time is up: home, things put away"
    assert [v for v, _ in pack.calls] == ["plan", "go_to", "plan", "plan", "strip_mine", "plan"]
    plans = [a for v, a in pack.calls if v == "plan"]
    # The first starts the pack's state over; one after a step it never answered says why.
    assert plans[0]["fresh"] is True and plans[1]["fresh"] is False
    assert plans[1]["blip"] == "" and plans[3]["blip"] == "the sidecar didn't answer"
    assert plans[3]["refused"] is False
    assert pack.slept == [r.IDLE_S]
    assert run.status()["mines"] == 2 and run.status()["blocks"] == 90


async def test_a_plan_that_wont_answer_stops_it_with_the_reason() -> None:
    down = {"status": "failed", "why": "the minecraft service is restarting"}
    pack = Pack([down, down, down])
    run = pack.routine()
    run.start(1, alone=True)
    await run.wait()
    assert run.stopped_why == "plan failed 3 times: the minecraft service is restarting"
    assert all(a["fresh"] for _, a in pack.calls)


# The pack's first three stair steps from a start at 0,0 (bot_rules.js stripPlan), by
# direction and `down % 4`: the open square beside the start.
_SQUARES = {
    ("north", 0): [(1, 0), (1, 1), (0, 1)],
    ("north", 1): [(0, -1), (1, -1), (1, 0)],
    ("north", 2): [(-1, 0), (-1, -1), (0, -1)],
    ("north", 3): [(0, 1), (-1, 1), (-1, 0)],
    ("south", 0): [(-1, 0), (-1, -1), (0, -1)],
    ("south", 1): [(0, 1), (-1, 1), (-1, 0)],
    ("south", 2): [(1, 0), (1, 1), (0, 1)],
    ("south", 3): [(0, -1), (1, -1), (1, 0)],
}


def test_every_mines_stair_opens_on_the_far_side_from_home() -> None:
    home = [0, 64, 0]
    for n in range(12):
        start = r.site(home, n)
        lane = start["x"] - home[0]
        for down in range(3, 49):
            got = r.stairs(down, n, lane)
            assert down - 3 <= got <= down
            for x, z in _SQUARES[(r.mine_dir(n), got % 4)]:
                # Never toward home on either axis: the straight walk home misses it.
                assert x * (home[0] - start["x"]) <= 0
                assert z * (home[2] - start["z"]) <= 0
    # From where the bot stands, not the site: the first lanes' bot is often beside home.
    for n in (0, 1):
        for off in (-2, -1, 1, 2):
            st = r.State(mines=n, at_site=n)
            start = r.site([100, 64, 200], n)
            pos = {"x": start["x"] + off + 0.5, "y": 64, "z": start["z"] + 0.5}
            got = r.decide(obs(pos=pos), st).args["down"]
            for x, _z in _SQUARES[(r.mine_dir(n), got % 4)]:
                assert x * -off <= 0
    assert r.stairs(0, 0, 0) == 0
    assert r.stairs(1, 0, 0) == 1
    assert r.stairs(1, 2, -11) == 0


def test_a_reflex_interrupting_a_verb_is_waited_out_not_a_fault() -> None:
    ore = {"block": "iron_ore", "at": {"x": 105, "y": 20, "z": 202}}
    st = r.State(mines=3, at_site=3, ores=[ore])
    cut = {"status": "failed", "why": "interrupted: a creeper is close, getting away"}
    for _ in range(5):
        r.learn(r.Step("mine_to", dict(ore["at"])), cut, st)
    assert (st.fails, st.pause, st.at_site, st.ores) == (0, True, -1, [ore])
    # Run off: back to the mine's start before the ore's trip.
    st.ores_from = {"x": 101, "y": 64, "z": 201}
    fled = obs(pos={"x": 120.5, "y": 64, "z": 210.5})
    back = r.decide(fled, st)
    assert back == r.Step("go_to", {"x": 101.5, "y": 64, "z": 201.5}, why=r.BACK_TO_MINE)
    assert r.decide(obs(), st).verb == "mine_to"
    # A walk back that fails leaves those ores, never counted as a fault.
    r.learn(back, {"status": "failed", "outcome": "stuck"}, st)
    assert (st.ores, st.ores_from, st.fails) == ([], None, 0)
    r.learn(r.Step("strip_mine"), cut, st)
    assert (st.fails, st.mines) == (0, 4)


def test_a_reflex_that_cuts_in_every_verb_stops_it_in_time() -> None:
    st = r.State(stored_tonight=True, withdrawn=["iron_pickaxe"])
    cut = {"status": "failed", "why": "interrupted: couldn't eat"}
    for _ in range(r.INTERRUPTS_MAX - 1):
        r.learn(r.Step("strip_mine"), cut, st)
    assert not st.halt
    # A cut dig still dug: tonight's putting away and the chest's pickaxes are open again.
    assert (st.stored_tonight, st.withdrawn) == (False, [])
    r.learn(r.Step("go_to", {"x": 1, "z": 1}), {"status": "done"}, st)
    assert st.interrupts == r.INTERRUPTS_MAX - 1
    r.learn(r.Step("deposit"), {"status": "done"}, st)
    assert st.interrupts == 0
    for _ in range(r.INTERRUPTS_MAX):
        r.learn(r.Step("mine_to"), cut, st)
    assert r.decide(obs(), st) == r.Step(
        "stop", why="reflexes keep cutting in: interrupted: couldn't eat"
    )


def test_a_dig_cut_short_underground_climbs_its_own_stair_out_first() -> None:
    st = r.State(mines=2, blocks=10)
    cut = {
        "status": "failed",
        "why": "interrupted: a creeper is close, getting away",
        "broken": 7,
        "way_out": True,
    }
    r.learn(r.Step("strip_mine"), cut, st)
    # What it dug before the cut counts, and nothing walks before the stair is climbed.
    assert (st.blocks, st.mines, st.leave, st.fails) == (17, 3, True, 0)
    night = obs(time={"tick": 18_000})
    assert r.decide(obs(), st) == r.decide(night, st) == r.Step("leave_mine")
    # Still fleeing when it's sent: waited out and tried again.
    r.learn(r.Step("leave_mine"), {"status": "failed", "why": "busy with flee"}, st)
    assert (st.leave, st.fails, st.pause) == (True, 0, True)
    r.learn(r.Step("leave_mine"), {"status": "done", "outcome": "out"}, st)
    assert (st.leave, st.fails) == (False, 0)
    assert r.decide(obs(), st).verb != "leave_mine"
    # Stuck on its stair: a fault, and the walks take over.
    r.learn(r.Step("mine_to"), cut, st)
    r.learn(r.Step("leave_mine"), {"status": "failed", "outcome": "stuck on the way out"}, st)
    assert (st.leave, st.fails) == (False, 1)
    # Cut again on its way out: it climbs from where it is now.
    r.learn(r.Step("mine_to"), cut, st)
    r.learn(r.Step("leave_mine"), {"status": "failed", "why": "interrupted: hungry, eating"}, st)
    assert st.leave
    # Dead, it's back at its bed: no stair to climb.
    r.learn(r.Step("respawn"), {"status": "done"}, st)
    assert not st.leave
    # A cut with no way out kept (on the stair's first block) leaves nothing to climb.
    r.learn(r.Step("strip_mine"), {**cut, "way_out": None}, st)
    assert not st.leave


def test_a_mine_records_where_its_ore_trips_start() -> None:
    st = r.State()
    start = {"x": 5, "y": 64, "z": 6}
    ore = {"block": "coal_ore", "at": {"x": 7, "y": 60, "z": 2}}
    r.learn(r.Step("strip_mine", start=start), {"status": "done", "ores": [ore]}, st)
    assert (st.ores, st.ores_from) == ([ore], start)


def test_a_home_lost_to_a_blast_stops_it_rather_than_walk_to_an_older_one() -> None:
    st = r.State()
    assert r.decide(obs(), st).verb != "stop"
    assert st.home == HOME["bed"]
    # The bed put back beside the old spot is the same home.
    near = {**HOME, "bed": [HOME["bed"][0] + 3, HOME["bed"][1], HOME["bed"][2]]}
    assert r.decide(obs(home=near), st).verb != "stop"
    assert st.home == near["bed"]
    # Blown up: the newest bed left is an old one far away.
    old = {"bed": [-42, 71, -9], "chests": 1, "chest": [-43, 71, -6]}
    step = r.decide(obs(home=old), st)
    assert step.verb == "stop" and "is gone" in step.why
    # A death is still answered first: the body is respawned, then it stops.
    assert r.decide(obs(home=old, dead=True), st).verb == "respawn"


def test_a_night_it_can_not_sleep_is_spent_in_a_hole() -> None:
    night = obs(time={"tick": 18_000})
    st = r.State(stored_tonight=True)
    assert r.decide(night, st) == r.Step("sleep")
    r.learn(r.Step("sleep"), {"status": "failed", "why": "a hostile mob is within 8 blocks"}, st)
    assert (st.hole_next, st.fails, st.pause) == (True, 0, True)
    assert r.decide(night, st) == r.Step("hole_up")
    # Cut short down the hole: it stays down, by day too, until the pack climbs out.
    cut = {"status": "failed", "why": "interrupted: hungry, eating", "hole": True}
    r.learn(r.Step("hole_up"), cut, st)
    assert st.in_hole
    r.learn(r.Step("hole_up"), {"status": "failed", "why": "busy with eat"}, st)
    assert st.in_hole
    assert r.decide(obs(), st) == r.Step("hole_up")
    # A sidecar blip says nothing of the hole: still down it.
    r.learn(r.Step("hole_up"), {"status": "failed", "why": "the sidecar didn't answer"}, st)
    assert st.in_hole
    r.learn(r.Step("hole_up"), {"status": "done", "outcome": "out", "hole": False}, st)
    assert (st.in_hole, st.hole_next, st.stored_tonight) == (False, False, False)
    assert r.decide(obs(), st).verb != "hole_up"
    # A hole it can't dig is a fault, and the next try is the bed again.
    st.hole_next = True
    r.learn(r.Step("hole_up"), {"status": "refused", "why": "a cave is beside the hole"}, st)
    assert (st.hole_next, st.in_hole, st.fails) == (False, False, 1)
    # Dead in its hole (a blast): back at the bed, nothing to climb out of.
    st.in_hole = st.hole_next = True
    r.learn(r.Step("respawn"), {"status": "done"}, st)
    assert not (st.in_hole or st.hole_next)


def test_a_mine_is_cut_to_be_back_by_dusk_and_none_starts_too_late() -> None:
    assert r.mine_length(1000, 40) == r.MINE_LENGTH
    # Noon with a deep stair: a shorter tunnel.
    assert r.MINE_LENGTH_MIN <= r.mine_length(6000, 40) < r.MINE_LENGTH
    assert r.mine_length(9000, 40) == 0
    # The clock counts days: the second day's noon is noon.
    assert r.mine_length(24_000 + 6000, 40) == r.mine_length(6000, 40)
    late = {"tick": 9000}
    st = r.State(at_site=0)
    assert r.decide(obs(time=late, pos={"x": 140.5, "y": 64, "z": 201.5}), st).verb == "go_to"
    assert r.decide(obs(time=late), r.State()) == r.Step(
        "wait", why="too late in the day for another mine"
    )
    there = r.site(HOME["bed"], 0)
    at_site = {"x": there["x"] + 0.5, "y": 64, "z": there["z"] + 0.5}
    step = r.decide(obs(time={"tick": 6000}, pos=at_site), r.State(at_site=0))
    assert step.verb == "strip_mine"
    assert r.MINE_LENGTH_MIN <= step.args["length"] < r.MINE_LENGTH


def test_nothing_is_decided_while_a_reflex_has_the_body() -> None:
    step = r.decide(obs(running="flee"), r.State())
    assert step == r.Step("wait", why="the bot is busy (flee)")


def test_an_ore_trip_that_wont_be_back_by_dusk_waits_for_the_morning() -> None:
    start = {"x": 101, "y": 64, "z": 201}
    ore = {"block": "iron_ore", "at": {"x": 111, "y": 20, "z": 205}}
    st = r.State(ores=[ore], ores_from=start)
    assert r.decide(obs(), st).verb == "mine_to"
    late = obs(time={"tick": 7000})
    assert r.decide(late, st) == r.Step("wait", why="too late in the day for an ore trip")
    assert st.ores == [ore]
    # Dawn, just before the clock wraps, is the start of a whole day.
    assert r.decide(obs(time={"tick": 23_500}), st).verb == "mine_to"
    assert r.mine_length(23_500, 40) == r.MINE_LENGTH


def test_an_ore_trip_too_late_goes_home_without_walking_to_the_mine_first() -> None:
    start = {"x": 130, "y": 64, "z": 201}
    ore = {"block": "coal_ore", "at": {"x": 131, "y": 20, "z": 206}}
    st = r.State(ores=[ore], ores_from=start)
    # At the mine's start, late: home. At home: wait, never a walk back out.
    late = {"tick": 8000}
    at_mine = obs(time=late, pos={"x": 130.5, "y": 64, "z": 201.5})
    home = r.decide(at_mine, st)
    assert home.verb == "go_to" and home.why != r.BACK_TO_MINE
    assert r.decide(obs(time=late), st) == r.Step("wait", why="too late in the day for an ore trip")


def test_an_ore_no_whole_day_could_reach_and_back_is_never_kept() -> None:
    st = r.State()
    start = {"x": 130, "y": 64, "z": 201}
    near = {"block": "iron_ore", "at": {"x": 131, "y": 20, "z": 205}}
    far = {"block": "iron_ore", "at": {"x": 150, "y": 16, "z": 225}}
    r.learn(r.Step("strip_mine", start=start), {"status": "done", "ores": [far, near]}, st)
    assert st.ores == [near]


def test_a_death_with_its_things_left_lying_goes_back_for_them_once_by_day() -> None:
    st = r.State()
    r.learn(r.Step("respawn"), {"status": "done", "restored": 0, "drops": 5}, st)
    assert r.decide(obs(), st) == r.Step("recover")
    r.learn(r.Step("recover"), {"status": "failed", "why": "busy with eat"}, st)
    assert st.recover and st.pause
    cut = {"status": "failed", "why": "interrupted: a zombie hit it", "way_out": True}
    r.learn(r.Step("recover"), cut, st)
    assert st.recover and st.leave
    assert r.decide(obs(), st) == r.Step("leave_mine")
    r.learn(r.Step("leave_mine"), {"status": "done", "outcome": "out"}, st)
    assert r.decide(obs(), st) == r.Step("recover")
    r.learn(r.Step("recover"), {"status": "done", "recovered": 5, "lying": 0, "way_out": True}, st)
    assert not st.recover and st.leave and st.fails == 0
    r.learn(r.Step("leave_mine"), {"status": "done", "outcome": "out"}, st)
    assert r.decide(obs(), st).verb != "recover"


def test_its_things_are_left_after_a_death_by_night_or_with_none_lying() -> None:
    st = r.State()
    r.learn(r.Step("respawn"), {"status": "done", "restored": 0, "drops": 0}, st)
    assert not st.recover
    r.learn(r.Step("respawn"), {"status": "done", "restored": 0, "drops": 3}, st)
    assert r.decide(obs(time={"tick": 15000}), st).verb != "recover"
    assert not st.recover
    r.learn(r.Step("respawn"), {"status": "done", "drops": 3}, st)
    r.learn(r.Step("recover"), {"status": "failed", "outcome": "stuck on the way back"}, st)
    assert not st.recover and not st.leave and st.fails == 0


def test_walking_back_and_forth_with_nothing_else_stops_it() -> None:
    st = r.State()
    walk = r.Step("go_to", {"x": 1, "z": 1}, why=r.BACK_TO_MINE)
    for _ in range(r.WALKS_MAX - 1):
        r.learn(walk, {"status": "done"}, st)
    assert not st.halt
    r.learn(r.Step("deposit"), {"status": "done"}, st)
    assert st.walks == 0
    for _ in range(r.WALKS_MAX):
        r.learn(walk, {"status": "done"}, st)
    assert st.halt.startswith(f"it walked {r.WALKS_MAX} times in a row")


def test_dying_again_and_again_stops_it() -> None:
    st = r.State()
    for _ in range(r.DEATHS_MAX - 1):
        r.learn(r.Step("respawn"), {"status": "done"}, st)
    assert not st.halt
    r.learn(r.Step("respawn"), {"status": "done"}, st)
    assert r.decide(obs(), st).verb == "stop" and st.halt.startswith("it died 4 times")


def test_it_walks_to_its_chest_to_put_away_or_take_a_pickaxe() -> None:
    # The chest 4 from the bed, the bot 3 the other way: out of the pack's reach.
    home = {"bed": [100, 64, 200], "chests": 1, "chest": [100, 64, 204]}
    far = {"x": 100.5, "y": 64, "z": 197.5}
    st = r.State()
    step = r.decide(obs(time=DUSK, home=home, pos=far), st)
    assert step == r.Step("go_to", {"x": 100.5, "y": 64, "z": 204.5})
    by_chest = {"x": 100.5, "y": 64, "z": 202.5}
    assert r.decide(obs(time=DUSK, home=home, pos=by_chest), st).verb == "deposit"
    r.learn(r.Step("deposit"), {"status": "done"}, st)
    # Put away: back to the bed for the night.
    assert r.decide(obs(time=NIGHT, home=home, pos=by_chest), st).verb == "sleep"
    assert r.decide(obs(time=NIGHT, home=home, pos={"x": 100.5, "y": 64, "z": 208.5}), st).args == {
        "x": 100.5,
        "y": 64,
        "z": 200.5,
    }
    # No pickaxe: to the chest, then take one there.
    assert r.decide(obs(inv={}, home=home, pos=far), r.State()).args["z"] == 204.5
    step = r.decide(obs(inv={}, home=home, pos=by_chest), r.State())
    assert step.verb == "withdraw"
    # At the chest but out of the bed's: put away there, then back to the bed.
    beyond = {"x": 100.5, "y": 64, "z": 205.5}
    st = r.State()
    assert r.decide(obs(time=DUSK, home=home, pos=beyond), st).verb == "deposit"
    r.learn(r.Step("deposit"), {"status": "done"}, st)
    assert r.decide(obs(time=DUSK, home=home, pos=beyond), st).args["z"] == 200.5
    # No pickaxe, none in the chest, and a craft that keeps failing between the walks:
    # the walks never reset the count, so it stops rather than go back and forth.
    st = r.State()
    makings = {"cobblestone": 3, "stick": 2}
    at = beyond
    for _ in range(40):
        step = r.decide(obs(inv=makings, home=home, pos=at), st)
        if step.verb == "stop":
            break
        if step.verb == "go_to":
            # A walk ends a step past the chest, or beside the bed.
            at = beyond if step.args["z"] == 204.5 else {"x": 100.5, "y": 64, "z": 200.5}
        r.learn(step, {"status": "done" if step.verb == "go_to" else "failed"}, st)
        if st.fails >= r.FAILS_MAX:  # where the runner stops it
            break
    assert step.verb == "craft" and st.fails == r.FAILS_MAX
