"""The tool-use review's model read (parsing, windows, merge) and the weekly report.

The model's reply is never trusted as-is: a finding must name a known category and a call the
window holds. The report must quote nothing from a firewalled conversation and must pass
every quoted line through the scrubber.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from jbrain.toolreview import judge as judge_mod
from jbrain.toolreview import report
from jbrain.toolreview.judge import Judgment, judge, merge, parse_window
from jbrain.toolreview.repo import ReviewRow
from jbrain.toolreview.scrub import Scrubber


def _finding(**kw: Any) -> dict[str, Any]:
    base = {
        "call": 1,
        "turn": 1,
        "category": "bad_arguments",
        "severity": "high",
        "what_happened": "passed a phrase as a date",
        "should_have": "passed an ISO date",
    }
    return {**base, **kw}


def test_parse_window_keeps_only_well_formed_findings() -> None:
    parsed = {
        "findings": [
            _finding(),
            _finding(call=0, category="missed_call", severity="bogus"),
            _finding(call=7),  # not a call this window holds
            _finding(category="style"),  # not a category
            "junk",
            _finding(turn="1"),
        ],
        "dismissed": [2, "x"],
        "verdict": "minor",
        "summary": "  it   searched twice ",
    }
    out = parse_window(parsed, {1: "search_notes", 2: "read_note"})
    assert [(f.call, f.category, f.severity, f.tool) for f in out.findings] == [
        (1, "bad_arguments", "high", "search_notes"),
        (0, "missed_call", "low", ""),
    ]
    assert out.dismissed == {2}
    assert out.verdict == "minor"
    assert out.summary == "it searched twice"


def test_parse_window_infers_a_missing_verdict_and_refuses_non_objects() -> None:
    assert parse_window({"findings": [_finding()]}, {1: "t"}).verdict == "problems"
    assert parse_window({}, {}).verdict == "clean"
    with pytest.raises(ValueError):
        parse_window(None, {})


def test_merge_takes_every_finding_and_the_worst_verdict() -> None:
    a = parse_window({"findings": [_finding()], "verdict": "minor", "summary": "A"}, {1: "t"})
    b = parse_window({"findings": [], "verdict": "problems", "summary": "B"}, {})
    c = Judgment(verdict="clean", windows=1)
    out = merge([a, b, c])
    assert len(out.findings) == 1
    assert out.verdict == "problems"
    assert out.windows == 3
    assert out.summary == "A B"


class _Router:
    def __init__(self, replies: list[Any]) -> None:
        self.replies = replies
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})

        class _R:
            parsed = self.replies.pop(0)

        return _R()


async def test_judge_reads_windows_in_order_and_carries_the_summary() -> None:
    router = _Router(
        [
            {"findings": [_finding()], "verdict": "minor", "summary": "first part"},
            {"findings": [], "verdict": "clean", "summary": "second part"},
        ]
    )
    out = await judge(
        router,  # type: ignore[arg-type]
        context="Persona: jerv",
        windows=["W1", "W2"],
        call_tools={1: "search_notes"},
    )
    assert out.verdict == "minor" and out.windows == 2
    assert [c["task"] for c in router.calls] == [judge_mod.TASK, judge_mod.TASK]
    assert "part 2 of 2" in router.calls[1]["system"]
    assert "first part" in router.calls[1]["system"]
    assert "first part" not in router.calls[0]["system"]
    assert router.calls[0]["user_text"] == "CONVERSATION\nW1"
    assert router.calls[0]["json_schema"] == judge_mod.PROMPT.output_schema


async def test_judge_raises_on_an_unusable_reply() -> None:
    with pytest.raises(ValueError):
        await judge(_Router([None]), context="", windows=["W"], call_tools={})  # type: ignore[arg-type]


def _review(sid: str, *, findings: list[dict[str, Any]], sensitive: bool = False, **kw: Any):
    base: dict[str, Any] = {
        "session_id": sid,
        "agent": "jerv",
        "title": "Chat with Quorra about 742 Evergreen Terrace",
        "from_seq": 1,
        "through_seq": 2,
        "activity_at": datetime(2026, 12, 9, tzinfo=UTC),
        "turns": 2,
        "calls": 10,
        "failed_calls": 2,
        "flags": [
            {"code": "failed", "turn": 1, "call": 1, "detail": "x"},
            {"code": "duplicate", "turn": 1, "call": 2, "detail": "x"},
            {"code": "turn_limit", "turn": 1, "call": None, "detail": "max_steps"},
        ],
        "findings": findings,
        "dismissed": [2],
        "verdict": "problems" if findings else "clean",
        "summary": "",
        "sensitive": sensitive,
    }
    return ReviewRow(**{**base, **kw})


def _found(**kw: Any) -> dict[str, Any]:
    return {**_finding(tool="search_notes", args='{"q": "call 321-555-0142"}'), **kw}


def test_patterns_group_rank_and_withhold_firewalled_examples() -> None:
    rows = [
        _review("s1", findings=[_found(), _found(severity="low")]),
        _review("s2", findings=[_found()], sensitive=True),
        _review("s3", findings=[_found(category="loop", tool="fetch", severity="low")]),
        _review("s4", findings=[], parent_session_id="s1"),
    ]
    ranked = report.patterns(rows)
    assert [(p.id, p.category, p.tool) for p in ranked] == [
        ("P1", "bad_arguments", "search_notes"),
        ("P2", "loop", "fetch"),
    ]
    top = ranked[0]
    assert top.count == 3 and top.high == 2 and len(top.sessions) == 2
    assert top.withheld == 1 and len(top.examples) == 2
    assert all(e["session_id"] == "s1" for e in top.examples)
    stats = report.week_stats(rows)
    assert stats.conversations == 4 and stats.calls == 40 and stats.failed_calls == 8
    assert stats.findings == 4 and stats.problems == 3
    assert stats.dismissed_flags["duplicate"] == 4
    assert stats.limits["max_steps"] == 4
    assert report.persona_label(rows[3]) == "jerv (sub-agent)"


def test_the_report_renders_scrubbed_with_numbers_and_code_pointers() -> None:
    rows = [
        _review("s1", findings=[_found()]),
        _review("s2", findings=[_found()], sensitive=True),
        _review("s3", findings=[], verdict="error"),
    ]
    last = [_review("old", findings=[], calls=5, failed_calls=0)]
    ranked = report.patterns(rows)
    scrub = Scrubber(["Quorra"])
    prose = {
        "headline": "Quorra's searches kept failing.",
        "patterns": [
            {"id": "P1", "likely_cause": "The date arg is unspecified. Call 321-555-0142"}
        ],
    }
    body = report.render(
        week_start=date(2026, 12, 7),
        week_end=date(2026, 12, 13),
        rows=rows,
        last_rows=last,
        ranked=ranked,
        prose=prose,
        sources={"search_notes": ["backend/src/jbrain/agent/tools/search_notes.tool"]},
        model="qwen4",
        scrub=scrub,
    )
    assert body.startswith("# Agent tool-use review: Dec 7 – Dec 13, 2026")
    assert "[person]'s searches kept failing." in body
    assert "### P1. bad arguments: `search_notes`" in body
    assert "`backend/src/jbrain/agent/tools/search_notes.tool`" in body
    assert "1 more in conversations that touched health, finance or location" in body
    assert "| Reviews that failed | 1 | 0 |" in body
    assert "| Tool calls | 30 | 5 |" in body
    assert "(health, finance or location)" in body
    for leak in ("Quorra", "555-0142", "Evergreen"):
        assert leak not in body, leak
    assert "`s2`" in body  # a firewalled conversation is still listed by id
    assert "max_steps 3" in body


def test_an_empty_week_says_so_and_the_writer_input_is_scrubbed() -> None:
    body = report.render(
        week_start=date(2026, 12, 7),
        week_end=date(2026, 12, 13),
        rows=[],
        last_rows=None,
        ranked=[],
        prose=None,
        sources={},
        model="",
    )
    assert "No tool-use mistakes were found this week." in body
    assert "## Headline" not in body
    ranked = report.patterns([_review("s1", findings=[_found()])])
    text = report.writer_input(report.week_stats([]), None, ranked, Scrubber())
    assert "555-0142" not in text and '"id": "P1"' in text


async def test_router_writer_returns_the_parsed_reply_or_none() -> None:
    router = _Router([{"headline": "h", "patterns": []}, "not a dict"])
    write = report.router_writer(router)  # type: ignore[arg-type]
    assert await write("x") == {"headline": "h", "patterns": []}
    assert await write("x") is None
    assert router.calls[0]["json_schema"] == report.WRITER_PROMPT.output_schema
