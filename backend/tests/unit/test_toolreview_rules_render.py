"""The tool-use review's rule pass, transcript rendering, windowing and PII scrubbing.

The rule pass is the part of the review that must be exact: a flag is a fact about the
record, and the model reads the conversation with those facts printed beside the calls.
"""

from __future__ import annotations

from typing import Any

from jbrain.toolreview.render import (
    CONTINUATION,
    DEFERRED_NOTE,
    StoredTurn,
    build_turns,
    clip,
    turn_blocks,
    windows,
)
from jbrain.toolreview.rules import BURST_CALLS, SLOW_MS, Call, Turn, rule_flags
from jbrain.toolreview.scrub import Scrubber


def _call(n: int, name: str = "search_notes", args: Any = None, ok: bool = True, **kw: Any) -> Call:
    return Call(
        n=n,
        turn=1,
        name=name,
        args=args if args is not None else {"q": "x"},
        ok=ok,
        summary=kw.get("summary", "fine"),
        duration_ms=kw.get("duration_ms"),
    )


def _turn(*calls: Call, answer: str = "done", stop: str | None = "end_turn") -> Turn:
    return Turn(
        index=1, seq=1, user="hi", answer=answer, reasoning="", calls=calls, stop_reason=stop
    )


def _codes(turn: Turn) -> list[tuple[str, int | None]]:
    return [(f.code, f.call) for f in rule_flags([turn])]


def test_a_clean_turn_raises_nothing() -> None:
    assert _codes(_turn(_call(1), _call(2, args={"q": "y"}))) == []


def test_a_failed_call_retried_unchanged_is_a_blind_retry() -> None:
    turn = _turn(_call(1, ok=False, summary="bad date"), _call(2, ok=True))
    assert _codes(turn) == [("failed", 1), ("retry_unchanged", 2)]


def test_an_exact_repeat_of_a_good_call_is_a_duplicate() -> None:
    assert _codes(_turn(_call(1), _call(2))) == [("duplicate", 2)]


def test_argument_order_does_not_hide_a_duplicate() -> None:
    turn = _turn(_call(1, args={"a": 1, "b": 2}), _call(2, args={"b": 2, "a": 1}))
    assert _codes(turn) == [("duplicate", 2)]


def test_a_refused_tool_is_named_as_one() -> None:
    turn = _turn(_call(1, name="fetch", ok=False, summary="tool not available: fetch"))
    assert _codes(turn) == [("refused_tool", 1)]


def test_three_failures_in_a_row_is_a_streak() -> None:
    calls = [_call(i, args={"q": i}, ok=False, summary="err") for i in range(1, 4)]
    assert ("error_streak", 3) in _codes(_turn(*calls))


def test_burst_slow_limit_and_no_answer() -> None:
    calls = [_call(i, args={"q": i}) for i in range(1, BURST_CALLS + 1)]
    calls.append(_call(99, name="read_note", duration_ms=SLOW_MS))
    codes = _codes(_turn(*calls, answer=" ", stop="max_steps"))
    assert ("slow", 99) in codes
    assert ("burst", None) in codes
    assert ("turn_limit", None) in codes
    assert ("no_answer", None) in codes


def _row(seq: int, role: str, content: str = "", tools: Any = (), stop: str | None = None):
    return StoredTurn(
        seq=seq, role=role, content=content, tools=list(tools), reasoning="", stop_reason=stop
    )


def test_build_turns_pairs_messages_and_numbers_calls_across_turns() -> None:
    rows = [
        _row(1, "user", "find it"),
        _row(2, "assistant", "found", [{"name": "a", "ok": True, "summary": "r", "args": {}}]),
        _row(3, "user", "again"),
        _row(
            4,
            "assistant",
            "ok",
            [
                {"name": "b", "ok": False, "summary": "boom", "duration_ms": 5},
                {"not": "a step"},
                {"name": "c", "ok": None, "result_brief": "brief"},
            ],
            stop="max_steps",
        ),
    ]
    turns = build_turns(rows, first_call=10)
    assert [t.user for t in turns] == ["find it", "again"]
    assert [c.n for t in turns for c in t.calls] == [10, 11, 12]
    second = turns[1]
    assert second.stop_reason == "max_steps"
    assert [c.ok for c in second.calls] == [False, False]
    assert second.calls[0].duration_ms == 5
    assert second.calls[1].summary == "brief"


def test_clip_keeps_head_and_tail() -> None:
    text = "a" * 500 + "TAIL"
    out = clip(text, 100)
    assert len(out) <= 120
    assert out.startswith("aaa") and out.endswith("TAIL")
    assert clip("  short  ", 100) == "short"


def test_blocks_print_rule_flags_beside_their_calls() -> None:
    turn = _turn(_call(1, ok=False, summary="bad"), _call(2), answer="", stop="budget")
    blocks = turn_blocks([turn], rule_flags([turn]))
    text = "\n".join(blocks)
    assert "#1 search_notes" in text and "FAILED" in text
    assert "[rule: retried a failed call with the same arguments; same as failed call #1]" in text
    assert "[rule: turn stopped on a guardrail; budget]" in text
    assert "ANSWER: (empty)" in text


def test_windows_pack_in_order_and_split_when_full() -> None:
    blocks = ["x" * 40, "y" * 40, "z" * 40]
    assert windows(blocks, limit=100) == ["x" * 40 + "\n" + "y" * 40, "z" * 40]
    assert windows(blocks, limit=1000) == ["\n".join(blocks)]
    (only,) = windows(["w" * 500], limit=100)
    assert len(only) <= 120


def test_scrubber_masks_contact_details_and_numbers() -> None:
    scrub = Scrubber()
    text = (
        "mail jane.doe@example.com or call (321) 555-0142, ssn 123-45-6789, card "
        "4111 1111 1111 1111, acct 123456789012, at 742 Evergreen Terrace, "
        "pos 28.392012, -80.604511 from 10.0.0.12"
    )
    out = scrub(text)
    for secret in ("jane.doe", "555-0142", "6789", "4111", "123456789012", "Evergreen", "28.39"):
        assert secret not in out, secret
    for placeholder in ("[email]", "[phone]", "[ssn]", "[number]", "[address]", "[coordinates]"):
        assert placeholder in out, placeholder
    assert "[ip]" in out
    assert scrub("") == ""


def test_scrubber_masks_split_coordinates_and_bearer_tokens() -> None:
    scrub = Scrubber()
    assert scrub('{"lat": 37.774929, "lon": -122.419416}') == (
        '{"lat": [coordinate], "lon": [coordinate]}'
    )
    assert scrub("37.7749295,-122.4194155") == "[coordinates]"
    assert scrub("Authorization: Bearer abcdef123456") == "Authorization=[secret]"
    assert scrub("took 1.5 s") == "took 1.5 s"


def test_scrubber_masks_known_people_whole_and_by_part() -> None:
    scrub = Scrubber(["Quorra Smith", "Tamsin", "Al", ""])
    out = scrub("Quorra Smith asked; later quorra and TAMSIN, but Alan and Al stay.")
    assert out == "[person] asked; later [person] and [person], but Alan and Al stay."
    assert Scrubber()("Quorra") == "Quorra"


def test_a_deferred_hand_off_and_its_continuation_read_as_by_design() -> None:
    task = {"name": "analyze_stream", "ok": True, "summary": "Analyzing that video now"}
    rows = [
        _row(1, "user", "analyze the newest upload"),
        _row(2, "assistant", "", [task], stop="deferred"),
        # The finished result is handed back by the server, not stored as a user row.
        _row(3, "assistant", "It covered the static fires."),
    ]
    first, second = build_turns(rows)
    assert first.user == "analyze the newest upload" and second.user == CONTINUATION
    assert ("no_answer", None) not in _codes(first)
    text = "\n".join(turn_blocks([first, second], []))
    assert DEFERRED_NOTE in text and CONTINUATION in text
    # The same empty answer without the hand-off is still a turn that gave no answer.
    assert ("no_answer", None) in _codes(_turn(_call(1), answer="", stop="end_turn"))
