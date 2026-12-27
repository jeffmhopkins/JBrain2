"""The watch alert rules (WIDGETS_PLAN.md §6): crossing, hold, re-arm, cooldown, caps, roll-up,
escalation and the day's rollover, and the push words from the template only."""

from datetime import UTC, date, datetime, timedelta

import pytest

from jbrain.agent import watchalerts as wa
from jbrain.agent.watchalerts import Counts, Step

T0 = datetime(2026, 12, 26, 20, 0, tzinfo=UTC)
DAY = date(2026, 12, 26)


def _a(level: str, key: str = "N100DZ", **fields: object) -> dict:
    return {"level": level, "key": key, "fields": fields}


class Run:
    """A watch's state carried run to run, two minutes apart by default."""

    def __init__(self, hold: int = 1) -> None:
        self.state: object = {}
        self.counts = Counts()
        self.now = T0
        self.hold = hold

    def __call__(self, alert: object, *, gap: timedelta = timedelta(minutes=2), today=DAY) -> Step:
        out = wa.step(
            self.state, alert, now=self.now, today=today, counts=self.counts, hold=self.hold
        )
        self.state, self.counts = out.state, out.counts
        self.now += gap
        return out


def test_fires_on_the_crossing_only_and_not_while_it_stays() -> None:
    run = Run()
    assert run(None).level == "none"
    assert run(_a("none")).level == "none"
    first = run(_a("push", dist_nm=9.6))
    assert first.level == "push" and [f.key for f in first.fired] == ["N100DZ"]
    assert run(_a("push", dist_nm=8.0)).level == "none"
    assert run(_a("push")).level == "none"
    assert run.counts.pushes == 1


def test_hold_needs_n_runs_in_a_row_and_a_gap_starts_over() -> None:
    run = Run(hold=3)
    assert run(_a("push")).level == "none"
    assert run(_a("push")).level == "none"
    assert run(None).level == "none"  # one clear run breaks the hold
    assert run(_a("push")).level == "none"
    assert run(_a("push")).level == "none"
    assert run(_a("push")).level == "push"


def test_hold_fires_at_the_level_every_held_run_reached() -> None:
    run = Run(hold=2)
    assert run(_a("wake")).level == "none"
    held = run(_a("push"))
    assert held.level == "push" and held.fired[0].level == "push"


def test_hold_is_clamped_to_one_to_three() -> None:
    assert wa.step({}, _a("push"), now=T0, today=DAY, counts=Counts(), hold=0).level == "push"
    run = Run(hold=9)
    assert [run(_a("push")).level for _ in range(3)] == ["none", "none", "push"]


def test_rearms_only_after_two_clear_runs() -> None:
    run = Run()
    assert run(_a("push")).level == "push"
    run(None)  # one clear run
    assert run(_a("push"), gap=timedelta(minutes=11)).level == "none"
    run(None)
    run(_a("none"), gap=timedelta(minutes=11))  # a `none` reading counts as clear too
    again = run(_a("push"))
    assert again.level == "push"


def test_a_rearm_is_counted_while_the_key_is_remembered() -> None:
    run = Run()
    run(_a("push"), gap=timedelta(minutes=1))
    run(None, gap=timedelta(minutes=1))
    run(None, gap=timedelta(minutes=1))
    assert run.state["N100DZ"]["cleared"] == 1  # type: ignore[index]
    assert run.state["N100DZ"]["fired"] == "none"  # type: ignore[index]


def test_cooldown_holds_a_refire_until_ten_minutes_pass() -> None:
    run = Run()
    assert run(_a("push"), gap=timedelta(minutes=1)).level == "push"
    run(None, gap=timedelta(minutes=1))
    run(None, gap=timedelta(minutes=1))
    # Re-armed, but within the cooldown: held, not fired, and not forgotten.
    held = run(_a("push"), gap=timedelta(minutes=8))
    assert held.level == "none" and held.suppressed == ("N100DZ",)
    assert run(_a("push")).level == "push"


def test_push_to_wake_escalates_once_and_wake_does_not_refire() -> None:
    run = Run()
    assert run(_a("push"), gap=timedelta(minutes=12)).level == "push"
    woke = run(_a("wake"), gap=timedelta(minutes=12))
    assert woke.level == "wake" and woke.fired[0].level == "wake"
    assert run(_a("wake")).level == "none"
    # Falling back to push after a wake fires nothing.
    assert run(_a("push")).level == "none"
    # A wake counts toward the wake cap only.
    assert (run.counts.pushes, run.counts.wakes) == (1, 1)


def test_a_push_cooldown_never_holds_back_the_wake_of_the_same_key() -> None:
    # The probe: a plane in the push band at t0 comes into the wake band a minute later, and
    # the wake must fire then, not ten minutes on.
    run = Run()
    assert run(_a("push"), gap=timedelta(minutes=1)).level == "push"
    woke = run(_a("wake"), gap=timedelta(minutes=2))
    assert woke.level == "wake" and woke.fired[0].level == "wake"
    assert run(_a("push")).level == "none"


def test_a_wake_rearms_when_the_key_drops_to_the_push_band_and_wakes_again() -> None:
    run = Run()
    assert run(_a("wake"), gap=timedelta(minutes=2)).level == "wake"
    run(_a("push"), gap=timedelta(minutes=2))
    run(_a("push"), gap=timedelta(minutes=2))
    assert run.state["N100DZ"]["fired"] == "push"  # type: ignore[index]
    # Back in the wake band inside the wake's cooldown: held, not fired, and not pushed again.
    held = run(_a("wake"), gap=timedelta(minutes=5))
    assert held.level == "none" and held.suppressed == ("N100DZ",)
    again = run(_a("wake"))
    assert again.level == "wake" and run.counts.wakes == 2 and run.counts.pushes == 0


def test_one_run_in_the_push_band_does_not_rearm_the_wake() -> None:
    run = Run()
    run(_a("wake"), gap=timedelta(minutes=11))
    run(_a("push"), gap=timedelta(minutes=11))
    assert run(_a("wake")).level == "none"


def test_a_cooling_wake_pushes_if_the_key_has_not_pushed() -> None:
    run = Run()
    run(_a("wake"), gap=timedelta(minutes=1))
    run(None, gap=timedelta(minutes=1))
    run(None, gap=timedelta(minutes=1))
    back = run(_a("wake"), gap=timedelta(minutes=8))
    assert back.level == "push" and back.fired[0].level == "push"
    assert run(_a("wake")).level == "wake"


def test_the_push_cap_never_swallows_a_wake() -> None:
    out = wa.step({}, _a("wake"), now=T0, today=DAY, counts=Counts(DAY, wa.MAX_PUSHES_PER_DAY, 0))
    assert out.level == "wake"
    assert out.counts == Counts(DAY, wa.MAX_PUSHES_PER_DAY, 1)
    riding = wa.step(
        {},
        [_a("wake", "A"), _a("push", "B")],
        now=T0,
        today=DAY,
        counts=Counts(DAY, wa.MAX_PUSHES_PER_DAY, 0),
    )
    assert [f.key for f in riding.fired] == ["A", "B"]


def test_a_wake_past_its_cap_after_a_push_is_swallowed_as_fired() -> None:
    pushed = wa.step({}, _a("push"), now=T0, today=DAY, counts=Counts())
    out = wa.step(
        pushed.state,
        _a("wake"),
        now=T0 + timedelta(minutes=1),
        today=DAY,
        counts=Counts(DAY, 1, wa.MAX_WAKES_PER_DAY),
    )
    assert out.level == "none" and out.suppressed == ("N100DZ",)
    assert out.state["N100DZ"]["fired"] == "wake"


def test_several_keys_crossing_in_one_run_roll_up_into_one_push() -> None:
    run = Run()
    out = run([_a("push", "A"), _a("wake", "B"), _a("push", "C")])
    assert out.level == "wake"
    assert [f.key for f in out.fired] == ["B", "A", "C"]  # the highest first
    assert (out.counts.pushes, out.counts.wakes) == (0, 1)
    two_wakes = Run()
    both = two_wakes([_a("wake", "A"), _a("wake", "B")])
    assert both.level == "wake" and two_wakes.counts.wakes == 1


def test_each_key_is_its_own_crossing() -> None:
    run = Run()
    assert run(_a("push", "A")).level == "push"
    out = run([_a("push", "A"), _a("push", "B")])
    assert out.level == "push" and [f.key for f in out.fired] == ["B"]


def test_daily_caps_turn_a_wake_into_a_push_then_swallow_pushes() -> None:
    start = wa.step(
        {},
        _a("wake"),
        now=T0,
        today=DAY,
        counts=Counts(DAY, 5, wa.MAX_WAKES_PER_DAY),
    )
    assert start.level == "push" and start.fired[0].level == "push"
    assert start.counts.wakes == wa.MAX_WAKES_PER_DAY
    capped = wa.step(
        {}, _a("push"), now=T0, today=DAY, counts=Counts(DAY, wa.MAX_PUSHES_PER_DAY, 0)
    )
    assert capped.level == "none" and capped.suppressed == ("N100DZ",)
    # Swallowed as fired: it does not ping the moment the day turns over.
    after = wa.step(
        capped.state,
        _a("push"),
        now=T0 + timedelta(hours=5),
        today=DAY + timedelta(days=1),
        counts=capped.counts,
    )
    assert after.level == "none"


def test_the_day_rolls_the_counts_over() -> None:
    out = wa.step({}, _a("push"), now=T0, today=DAY + timedelta(days=1), counts=Counts(DAY, 12, 4))
    assert out.level == "push"
    assert out.counts == Counts(DAY + timedelta(days=1), 1, 0)
    quiet = wa.step({}, None, now=T0, today=DAY, counts=Counts(DAY, 3, 1))
    assert quiet.counts == Counts(DAY, 3, 1)


def test_twelve_pushes_a_day_at_most() -> None:
    run = Run()
    fired = 0
    for i in range(40):
        key = f"K{i}"
        if run(_a("push", key), gap=timedelta(minutes=1)).level != "none":
            fired += 1
    assert fired == wa.MAX_PUSHES_PER_DAY


def test_malformed_alerts_are_left_out_not_fatal() -> None:
    assert wa.readings("nope") == []
    assert wa.readings([1, {"level": "loud"}, {"key": "x"}]) == []
    [r] = wa.readings({"level": "push", "fields": {"Bad Name": 1, "ok": "<b>4.1</b>"}})
    assert r.key == "alert" and r.fields == {"ok": "b4.1b"}
    twice = wa.readings([_a("push", "A"), _a("wake", "A"), _a("none", "A")])
    assert [(r.key, r.level) for r in twice] == [("A", "wake")]
    many = wa.readings([_a("push", f"K{i}") for i in range(100)])
    assert len(many) == wa.MAX_KEYS


def test_state_survives_garbage_and_stays_bounded() -> None:
    out = wa.step(
        {"A": "junk", "B": {"fired": "loud", "held": True, "since": 5}},
        None,
        now=T0,
        today=DAY,
        counts=Counts(),
    )
    assert set(out.state) <= {"A", "B"}
    out = wa.step("junk", _a("push"), now=T0, today=DAY, counts=Counts())
    assert out.level == "push"
    bad_stamp = {"N100DZ": {"fired": "none", "last_push": "yesterday"}}
    assert wa.step(bad_stamp, _a("push"), now=T0, today=DAY, counts=Counts()).level == "push"
    run = Run()
    for i in range(60):
        run([_a("push", f"K{i}")], gap=timedelta(seconds=1))
    assert len(run.state) <= wa.MAX_KEYS  # type: ignore[arg-type]


def test_idle_keys_are_forgotten_once_rearmed_and_cooled() -> None:
    run = Run()
    run(_a("push"))
    for _ in range(3):
        run(None, gap=timedelta(minutes=6))
    assert "N100DZ" not in run.state  # type: ignore[operator]


@pytest.mark.parametrize(
    ("value", "cleaned"),
    [
        ("N100DZ", "N100DZ"),
        (4.100000001, "4.1"),
        (3500, "3500"),
        (True, "yes"),
        ("https://evil.com/x?a=1", "httpsevil.comxa1"),
        ("<script>alert(1)</script>", "scriptalert1script"),
        ("a\nb\tc", "a b c"),
        ("x" * 99, "x" * 40),
        ("Ünïcode ✈ 12", "ncode 12"),
    ],
)
def test_fields_are_cut_to_safe_characters(value: object, cleaned: str) -> None:
    assert wa.clean(value) == cleaned


def test_the_push_line_is_the_template_filled_and_nothing_of_the_feed_else() -> None:
    fired = (
        wa.Fired("N100DZ", "wake", {"tail": "N100DZ", "dist_nm": "4.1"}),
        wa.Fired("N615AJ", "push", {"tail": "N615AJ"}),
    )
    tpl = "{tail} {dist_nm} nm from the pad, {alt_ft} ft"
    assert wa.line(tpl, fired, "fallback") == "N100DZ 4.1 nm from the pad, ft (+1 more)"
    assert wa.line(None, fired, "airspace-sweep crossed") == "airspace-sweep crossed (+1 more)"
    assert wa.line(tpl, (), "fallback") == "fallback"
    assert wa.line("{nothing}", fired[:1], "fallback") == "fallback"


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        ("{tail} {dist_nm} nm from the pad", None),
        ("x" * 161, "at most"),
        ("one\ntwo", "one line"),
        ("   ", "empty"),
        ("{Tail} close", "slots"),
        ("{tail close", "slots"),
        ("tail} close", "slots"),
    ],
)
def test_template_problems(template: str, problem: str | None) -> None:
    got = wa.template_problem(template)
    assert (got is None) if problem is None else (got is not None and problem in got)
    assert wa.template_slots("{a} and {b_2}") == ["a", "b_2"]
