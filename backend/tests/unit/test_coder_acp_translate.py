"""ACP `session/update`s into chat events (CODER_SESSIONS_PLAN §7, §5 C3): a security path at
100%. C1's recorded ACP frames are not in the repository, so the fixtures are written from
the ACP schema OpenCode speaks (`session/update` kinds, tool call content blocks)."""

from __future__ import annotations

import time
from typing import Any

import pytest

from jbrain.agent.contracts import (
    PlanEvent,
    ReasoningDelta,
    TextDelta,
    ToolCallEvent,
    ToolCallPatchEvent,
    ToolResultEvent,
    ToolViewEvent,
)
from jbrain.coder import acp_translate as tr
from jbrain.coder.acp_translate import Translator, TurnCapExceeded


def _text(kind: str, text: Any) -> dict[str, Any]:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


async def test_message_and_thought_chunks() -> None:
    t = Translator()
    assert await t.feed(_text("agent_message_chunk", "hi")) == [TextDelta(text="hi")]
    assert await t.feed(_text("agent_thought_chunk", "hmm")) == [ReasoningDelta(text="hmm")]
    assert await t.feed(_text("agent_message_chunk", "")) == []
    assert await t.feed(_text("agent_thought_chunk", 5)) == []
    image = {"sessionUpdate": "agent_message_chunk", "content": {"type": "image", "data": "x"}}
    assert await t.feed(image) == []


async def test_a_tool_call_and_its_result() -> None:
    t = Translator()
    call = {
        "sessionUpdate": "tool_call",
        "toolCallId": "c1",
        "title": "Read src/app.py",
        "kind": "read",
        "status": "pending",
        "locations": [{"path": "src/app.py"}, {"line": 3}, "junk"],
    }
    assert await t.feed(call) == [
        ToolCallEvent(
            id="c1",
            name="coder.read",
            arguments={"title": "Read src/app.py", "locations": ["src/app.py"]},
        )
    ]
    done = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "c1",
        "status": "completed",
        "content": [
            {"type": "content", "content": {"type": "text", "text": "line one"}},
            {"type": "terminal", "terminalId": "t1"},
            "junk",
        ],
    }
    assert await t.feed(done) == [
        ToolResultEvent(tool_call_id="c1", ok=True, summary="line one\n(terminal output)")
    ]
    # A result is given once.
    assert await t.feed(done) == []
    assert t.interrupted() == []


async def test_an_unknown_kind_is_other_and_a_failed_status_is_not_ok() -> None:
    t = Translator()
    events = await t.feed(
        {"sessionUpdate": "tool_call", "toolCallId": "c2", "kind": "hack", "status": "failed"}
    )
    assert events[0] == ToolCallEvent(
        id="c2", name="coder.other", arguments={"title": "", "locations": []}
    )
    assert events[1] == ToolResultEvent(tool_call_id="c2", ok=False, summary="")


async def test_updates_patch_the_label_in_place() -> None:
    t = Translator()
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "bash"})
    patch = await t.feed(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "c1",
            "kind": "execute",
            "title": "npm test",
        }
    )
    assert patch == [
        ToolCallPatchEvent(
            id="c1", name="coder.execute", arguments={"title": "npm test", "locations": []}
        )
    ]
    # A kind change alone patches the name, not the arguments.
    only_kind = await t.feed(
        {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "search"}
    )
    assert only_kind == [ToolCallPatchEvent(id="c1", name="coder.search", arguments=None)]
    # An unknown kind keeps the name and patches only what changed.
    retitled = await t.feed(
        {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "kind": "x", "title": "t2"}
    )
    assert retitled == [
        ToolCallPatchEvent(id="c1", name=None, arguments={"title": "t2", "locations": []})
    ]
    # Nothing changed: nothing sent.
    same = {"sessionUpdate": "tool_call_update", "toolCallId": "c1", "title": "t2"}
    assert await t.feed(same) == []
    # A repeated `tool_call` for a known id is an update.
    again = await t.feed(
        {"sessionUpdate": "tool_call", "toolCallId": "c1", "title": "t3", "status": "completed"}
    )
    assert isinstance(again[0], ToolCallPatchEvent) and isinstance(again[1], ToolResultEvent)


async def test_an_update_for_an_unannounced_call_announces_it() -> None:
    t = Translator()
    events = await t.feed(
        {"sessionUpdate": "tool_call_update", "toolCallId": "c9", "status": "in_progress"}
    )
    assert events == [
        ToolCallEvent(id="c9", name="coder.other", arguments={"title": "", "locations": []})
    ]
    assert t.interrupted() == [
        ToolResultEvent(tool_call_id="c9", ok=False, summary="(interrupted)")
    ]


@pytest.mark.parametrize("bad", [None, "", "x" * 201, "a\nb", 7])
async def test_bad_tool_call_ids_are_skipped(bad: Any) -> None:
    t = Translator()
    assert await t.feed({"sessionUpdate": "tool_call", "toolCallId": bad}) == []
    assert await t.feed({"sessionUpdate": "tool_call_update", "toolCallId": bad}) == []
    assert t.skipped["tool_call_id"] == 2


async def test_an_unknown_status_is_counted() -> None:
    t = Translator()
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": "c1", "status": "weird"})
    assert t.skipped["status"] == 1


async def test_a_diff_is_cut_to_its_hunks() -> None:
    t = Translator()
    old = "".join(f"line {i}\n" for i in range(100))
    new = old.replace("line 50\n", "line fifty\n")
    events = await t.feed(
        {
            "sessionUpdate": "tool_call",
            "toolCallId": "e1",
            "kind": "edit",
            "content": [
                {"type": "diff", "path": "a.txt", "oldText": old, "newText": new},
                {"type": "diff", "path": "new.txt", "oldText": None, "newText": "hello\n"},
                {"type": "diff", "path": "bad.txt", "oldText": 5, "newText": "x"},
                {"type": "diff", "path": "bad.txt", "newText": None},
            ],
        }
    )
    views = [e for e in events if isinstance(e, ToolViewEvent)]
    assert len(views) == 2 and t.skipped["diff"] == 2
    first = views[0].view
    assert first.view == "diff" and first.data["added"] == 1 and first.data["removed"] == 1
    assert "-line 50" in first.data["diff"] and "line 10\n" not in first.data["diff"]
    assert first.data["truncated"] is False
    assert views[1].view.data["added"] == 1


def test_a_long_diff_is_capped() -> None:
    old = "".join(f"{i}\n" for i in range(60_000))
    new = "".join(f"{i}x\n" for i in range(60_000))
    out = tr.unified("f", old, new)
    assert out["truncated"] is True and len(out["diff"]) == tr.DIFF_CAP


async def test_a_side_over_a_mib_is_too_large_to_show() -> None:
    big = "a\n" * (tr.DIFF_SIDE_CAP // 2 + 1)
    out = await tr.diff_payload("big", big, big + "b\n")
    assert out == {"path": "big", "too_large": True, "note": "1 lines changed, too large to show"}


async def test_a_slow_diff_is_cut_at_its_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*_a: object) -> dict[str, Any]:
        time.sleep(0.5)
        return {}

    monkeypatch.setattr(tr, "unified", slow)
    started = time.monotonic()
    out = await tr.diff_payload("p", "a\nb\n", "a\nc\n", budget_s=0.05)
    assert time.monotonic() - started < 0.4
    assert out["too_large"] is True and out["note"] == "2 lines changed, too large to show"


def test_output_is_cut_to_its_tail() -> None:
    assert tr.tail("abc", 5) == "abc"
    assert tr.tail("abcdef", 3) == "…def"


async def test_a_plan() -> None:
    t = Translator()
    events = await t.feed(
        {
            "sessionUpdate": "plan",
            "entries": [
                {"content": "write tests", "status": "in_progress", "priority": "high"},
                {"content": "x" * 3000, "status": "bogus", "priority": "bogus"},
                {"status": "pending"},
                "junk",
            ],
        }
    )
    assert len(events) == 1 and isinstance(events[0], PlanEvent)
    entries = events[0].entries
    assert [(e.status, e.priority) for e in entries] == [
        ("in_progress", "high"),
        ("pending", "medium"),
    ]
    assert len(entries[1].content) == tr.MAX_PLAN_TEXT
    assert await t.feed({"sessionUpdate": "plan", "entries": "x"}) == []
    assert t.skipped["plan"] == 1


async def test_consumed_unknown_and_malformed_updates_are_dropped() -> None:
    t = Translator()
    assert await t.feed({"sessionUpdate": "available_commands_update"}) == []
    assert await t.feed({"sessionUpdate": "user_message_chunk"}) == []
    assert await t.feed({"sessionUpdate": "brand_new_kind", "payload": "<script>"}) == []
    assert await t.feed({"sessionUpdate": 5}) == []
    assert await t.feed("junk") == []
    assert t.skipped == {"brand_new_kind": 1, "malformed": 2}


async def test_the_turn_s_translated_size_is_capped() -> None:
    t = Translator(cap=100)
    await t.feed(_text("agent_message_chunk", "x" * 10))
    with pytest.raises(TurnCapExceeded):
        await t.feed(_text("agent_message_chunk", "x" * 200))


def test_changed_lines_counts_a_multiset() -> None:
    assert tr.changed_lines("a\nb\nb\n", "a\nb\nc\n") == 2


async def test_malformed_locations_are_none() -> None:
    t = Translator()
    events = await t.feed({"sessionUpdate": "tool_call", "toolCallId": "c1", "locations": "x"})
    assert events[0].arguments["locations"] == []  # type: ignore[union-attr]
