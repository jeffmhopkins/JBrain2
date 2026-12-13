"""The carry-forward window (transcript_store._carry_forward_turn_ids): which earlier user
turns' images a vision-capable follow-up re-sees. The DB-backed recent_image_turns is
covered against real Postgres in tests/integration/test_turn_attachments_rls.py."""

from datetime import UTC, datetime, timedelta

from jbrain.agent.transcript_store import (
    CARRY_DROP_STEP,
    CARRY_MAX_TURNS,
    _carry_forward_turn_ids,
    turn_elapsed_ms,
)

_NOW = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)


def _rows(*ages_min: float) -> list[tuple[str, datetime]]:
    """User turns NEWEST-first, each labeled t0, t1, … and aged `ages_min` minutes before now.
    The defaults (last 4 turns / 15 min) match production, so the tests read the real window."""
    return [(f"t{i}", _NOW - timedelta(minutes=age)) for i, age in enumerate(ages_min)]


def test_active_run_plus_the_four_turns_before_it() -> None:
    # 6 turns 5 min apart all form one active run (no gap over 15 min), so all six carry,
    # returned oldest-first.
    ids = _carry_forward_turn_ids(_rows(0, 5, 10, 15, 20, 25), now=_NOW)
    assert ids == ["t5", "t4", "t3", "t2", "t1", "t0"]


def test_a_pause_ends_the_run_and_keeps_four_before_it() -> None:
    # t0..t1 are the active run; the 30-min gap to t2 ends it, so t2..t5 (the four before the
    # run) carry and t6 drops.
    ids = _carry_forward_turn_ids(_rows(0, 5, 35, 40, 45, 50, 55), now=_NOW)
    assert ids == ["t5", "t4", "t3", "t2", "t1", "t0"]


def test_last_four_turns_carry_even_when_stale() -> None:
    # Turns an hour apart and the newest an hour old: no active run, so the last four carry.
    ids = _carry_forward_turn_ids(_rows(60, 120, 180, 240, 300), now=_NOW)
    assert ids == ["t3", "t2", "t1", "t0"]


def test_gap_boundary_is_inclusive_at_exactly_the_window() -> None:
    edge = _carry_forward_turn_ids(_rows(0, 1, 2, 3, 4, 19, 34, 49, 64, 79), now=_NOW)
    assert edge[0] == "t9"  # every gap is exactly 15 min or less: one run
    past = _carry_forward_turn_ids(_rows(0, 1, 2, 3, 4, 19 + 1 / 60, 34, 49, 64, 79), now=_NOW)
    assert past[0] == "t8"  # the run ends at t4, and t5..t8 are the four before it


def _window_over_a_fast_chat(turns: int, ages_step: float) -> list[list[str]]:
    """The carried ids at each turn of a chat that never pauses, newest turn labeled by its
    absolute index so windows from different renders compare."""
    out = []
    for n in range(1, turns + 1):
        rows = [(f"u{n - 1 - i}", _NOW - timedelta(minutes=ages_step * (i + 1))) for i in range(n)]
        out.append(_carry_forward_turn_ids(rows, now=_NOW))
    return out


def test_an_active_chat_never_drops_an_image_mid_run() -> None:
    # The owner's 2026-12-13 chat: a photo every ~2 min for 20+ min. The old now-relative window
    # dropped the oldest photo each turn past 15 min, forcing a full re-read every turn.
    windows = _window_over_a_fast_chat(16, 2)
    for before, after in zip(windows, windows[1:], strict=False):
        assert after[: len(before)] == before  # only ever appended to


def test_a_long_run_drops_in_chunks() -> None:
    windows = _window_over_a_fast_chat(40, 1)
    assert max(len(w) for w in windows) == CARRY_MAX_TURNS
    cuts = sum(1 for b, a in zip(windows, windows[1:], strict=False) if a[0] != b[0])
    # 40 turns past a 16 cap in steps of 8: the oldest kept turn moves only three times.
    assert cuts == 3
    assert min(len(w) for w in windows[CARRY_MAX_TURNS:]) == CARRY_MAX_TURNS - CARRY_DROP_STEP + 1


def test_empty_history_carries_nothing() -> None:
    assert _carry_forward_turn_ids([], now=_NOW) == []


def test_turn_elapsed_ms_is_run_start_to_recorded_at() -> None:
    assert turn_elapsed_ms(_NOW + timedelta(minutes=1, seconds=52), _NOW) == 112_000
    assert turn_elapsed_ms(_NOW + timedelta(milliseconds=1500), _NOW) == 1500


def test_turn_elapsed_ms_is_none_without_a_run_or_for_a_nonsense_span() -> None:
    assert turn_elapsed_ms(_NOW, None) is None
    assert turn_elapsed_ms(None, _NOW) is None
    # Negative (skew) and absurd (> 6h, a mismatched run row) read as no figure at all.
    assert turn_elapsed_ms(_NOW - timedelta(seconds=1), _NOW) is None
    assert turn_elapsed_ms(_NOW + timedelta(hours=6, seconds=1), _NOW) is None
    assert turn_elapsed_ms(_NOW + timedelta(hours=6), _NOW) == 6 * 3600 * 1000
