"""A Coder `task` call's child session in the chat (the relay's `_jbrain/subagent`
notifications into the sub-agent fan), and its model calls kept off the session agent's
slot. The translator half is a security path at 100%: everything here came out of the
sandbox."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.agent import transcript_accumulator as ta
from jbrain.agent.contracts import (
    SubagentDeltaEvent,
    SubagentDoneEvent,
    SubagentProgressEvent,
    SubagentSpawnedEvent,
    SubagentToolEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from jbrain.coder import acp_translate as tr
from jbrain.coder.acp_translate import Translator, TurnCapExceeded
from jbrain.coder.llm_route import SUBAGENT_SLOTS, slot_key, subagent_child
from jbrain.coder.registry import CoderSession

CALL = "call_task"
CHILD = "ses_child1"


def _sub(update: Any, *, call: Any = CALL, child: Any = CHILD) -> dict[str, Any]:
    return {"sessionId": "ses_root", "toolCallId": call, "child": child, "update": update}


def _started(**extra: Any) -> dict[str, Any]:
    return {
        "sessionUpdate": "subagent_started",
        "agent": "explore",
        "title": "Find the slot map",
        "depth": 1,
        **extra,
    }


def _chunk(kind: str, text: Any) -> dict[str, Any]:
    return {"sessionUpdate": kind, "content": {"type": "text", "text": text}}


async def _with_task() -> Translator:
    t = Translator()
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": CALL, "kind": "think"})
    return t


async def test_a_child_streams_into_the_fan_and_settles_with_its_call() -> None:
    t = await _with_task()
    assert t.feed_subagent(_sub(_started())) == [
        SubagentSpawnedEvent(
            tool_call_id=CALL, child_id=CHILD, persona="explore", label="Find the slot map", depth=1
        ),
        SubagentProgressEvent(tool_call_id=CALL, child_id=CHILD, phase="working"),
    ]
    # A repeat (a replay after a reconnect) is not a second row.
    assert t.feed_subagent(_sub(_started())) == []
    assert t.feed_subagent(_sub(_chunk("agent_thought_chunk", "hmm"))) == [
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="hmm")
    ]
    step = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "c1",
        "kind": "execute",
        "title": "ls",
        "status": "failed",
    }
    assert t.feed_subagent(_sub(step)) == [
        SubagentToolEvent(tool_call_id=CALL, child_id=CHILD, name="run", arg="ls", ok=False),
        SubagentProgressEvent(tool_call_id=CALL, child_id=CHILD, phase="working", step=1),
    ]
    odd = {**step, "kind": 7, "status": "completed"}
    tool, progress = t.feed_subagent(_sub(odd))
    assert isinstance(tool, SubagentToolEvent) and tool.name == "tool" and tool.ok
    assert isinstance(progress, SubagentProgressEvent) and progress.step == 2
    assert t.feed_subagent(_sub(_chunk("agent_message_chunk", "found "))) == [
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="answer", text="found ")
    ]
    t.feed_subagent(_sub(_chunk("agent_message_chunk", "it")))
    assert t.feed_subagent(_sub(_chunk("agent_message_chunk", ""))) == []
    done = await t.feed(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": CALL,
            "status": "completed",
            "content": [{"type": "content", "content": {"type": "text", "text": "out"}}],
        }
    )
    assert done == [
        SubagentDoneEvent(
            tool_call_id=CALL, child_id=CHILD, ok=True, stop_reason="done", summary="found it"
        ),
        ToolResultEvent(tool_call_id=CALL, ok=True, summary="out"),
    ]
    # Settled: nothing more lands on its row, and the settled call starts no child.
    assert t.feed_subagent(_sub(_chunk("agent_message_chunk", "late"))) == []
    assert t.feed_subagent(_sub(_started(), child="ses_late")) == []
    assert t.skipped["subagent"] == 1


@pytest.mark.parametrize(
    "params",
    [
        "nope",
        _sub(_started(), call="never_announced"),
        _sub(_started(), call=None),
        _sub(_started(), child=""),
        _sub(_started(), child="x" * (tr.MAX_ID + 1)),
        _sub("not an update"),
    ],
)
async def test_a_notification_for_no_known_call_is_skipped(params: Any) -> None:
    t = await _with_task()
    assert t.feed_subagent(params) == []
    assert t.skipped["subagent"] == 1


async def test_steps_of_a_child_never_started_or_of_an_unknown_kind_are_skipped() -> None:
    t = await _with_task()
    assert t.feed_subagent(_sub(_chunk("agent_message_chunk", "hi"))) == []
    t.feed_subagent(_sub(_started()))
    assert t.feed_subagent(_sub({"sessionUpdate": "tool_call_update", "status": "pending"})) == []
    assert t.feed_subagent(_sub({"sessionUpdate": "plan"})) == []
    assert t.skipped["subagent"] == 3


async def test_a_started_child_is_bounded_and_its_fields_cut() -> None:
    t = await _with_task()
    (spawned, _) = t.feed_subagent(
        _sub({"sessionUpdate": "subagent_started", "agent": "a" * 100, "depth": 99})
    )
    assert isinstance(spawned, SubagentSpawnedEvent)
    assert spawned.persona == "a" * tr.MAX_PERSONA
    assert spawned.label == spawned.persona
    assert spawned.depth == tr.MAX_SUBAGENT_DEPTH
    (bare, _) = t.feed_subagent(
        _sub({"sessionUpdate": "subagent_started", "depth": True}, child="ses_b")
    )
    assert isinstance(bare, SubagentSpawnedEvent)
    assert (bare.persona, bare.label, bare.depth) == ("subagent", "subagent", 1)
    for i in range(tr.MAX_SUBAGENTS - 2):
        t.feed_subagent(_sub(_started(), child=f"ses_n{i}"))
    assert t.feed_subagent(_sub(_started(), child="ses_over")) == []
    assert t.skipped["subagents"] == 1


async def test_a_child_answer_keeps_only_its_tail() -> None:
    t = await _with_task()
    t.feed_subagent(_sub(_started()))
    t.feed_subagent(_sub(_chunk("agent_message_chunk", "x" * tr.SUBAGENT_ANSWER_TAIL)))
    t.feed_subagent(_sub(_chunk("agent_message_chunk", "end")))
    assert len(t.child_answers[CHILD]) == tr.SUBAGENT_ANSWER_TAIL
    assert t.child_answers[CHILD].endswith("end")


async def test_an_interrupted_turn_fails_its_open_children() -> None:
    t = await _with_task()
    t.feed_subagent(_sub(_started()))
    assert t.interrupted() == [
        SubagentDoneEvent(tool_call_id=CALL, child_id=CHILD, ok=False, stop_reason="failed"),
        ToolResultEvent(tool_call_id=CALL, ok=False, summary="(interrupted)"),
    ]


async def test_child_events_count_toward_the_turn_cap() -> None:
    t = Translator(cap=600)
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": CALL, "kind": "think"})
    t.feed_subagent(_sub(_started()))
    with pytest.raises(TurnCapExceeded):
        t.feed_subagent(_sub(_chunk("agent_thought_chunk", "z" * 1000)))


class _Req:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


@pytest.mark.parametrize(
    ("headers", "child"),
    [
        ({}, None),
        ({"x-opencode-session-id": "ses_abc"}, None),
        ({"x-opencode-session-id": "ses_abc", "x-opencode-parent-session-id": "ses_p"}, "ses_abc"),
        ({"x-opencode-session-id": "ses_p", "x-opencode-parent-session-id": "ses_p"}, None),
        ({"x-opencode-session-id": "bad id", "x-opencode-parent-session-id": "ses_p"}, None),
        ({"x-opencode-session-id": "ses_" + "a" * 65, "x-opencode-parent-session-id": "s"}, None),
    ],
)
def test_the_subagent_child_is_read_from_opencode_headers(
    headers: dict[str, str], child: str | None
) -> None:
    assert subagent_child(_Req(headers)) == child  # type: ignore[arg-type]


def test_slot_keys_keep_the_agent_its_own_slot_and_bound_the_children() -> None:
    session = CoderSession(sid="s1", model="m")
    assert slot_key(session, small=False, child=None) == "coder:s1"
    assert slot_key(session, small=True, child="ses_a") == "coder:s1:small"
    assert slot_key(session, small=False, child="ses_a") == "coder:s1:sub0"
    assert slot_key(session, small=False, child="ses_b") == "coder:s1:sub1"
    assert slot_key(session, small=False, child="ses_a") == "coder:s1:sub0"
    # A third child takes the least recently used child's key: never a new one.
    assert slot_key(session, small=False, child="ses_c") == "coder:s1:sub1"
    assert slot_key(session, small=False, child="ses_b") == "coder:s1:sub0"
    assert len(session.sub_keys) == SUBAGENT_SLOTS


async def test_a_call_settles_only_its_own_children() -> None:
    t = await _with_task()
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": "other", "kind": "think"})
    t.feed_subagent(_sub(_started()))
    t.feed_subagent(_sub(_started(), call="other", child="ses_o"))
    (done, _) = await t.feed(
        {"sessionUpdate": "tool_call_update", "toolCallId": "other", "status": "failed"}
    )
    assert isinstance(done, SubagentDoneEvent) and done.child_id == "ses_o" and not done.ok
    (mine, result) = t.interrupted()
    assert isinstance(mine, SubagentDoneEvent) and mine.child_id == CHILD
    assert isinstance(result, ToolResultEvent) and result.tool_call_id == CALL


async def test_only_a_task_call_starts_a_child() -> None:
    t = await _with_task()
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": "ex", "kind": "execute"})
    assert t.feed_subagent(_sub(_started(), call="ex")) == []
    assert t.skipped["subagent"] == 1


async def test_a_resumed_task_starts_its_child_over_under_the_new_call() -> None:
    t = await _with_task()
    t.feed_subagent(_sub(_started()))
    t.feed_subagent(_sub(_chunk("agent_message_chunk", "first")))
    await t.feed({"sessionUpdate": "tool_call_update", "toolCallId": CALL, "status": "completed"})
    await t.feed({"sessionUpdate": "tool_call", "toolCallId": "again", "kind": "think"})
    (spawned, _) = t.feed_subagent(_sub(_started(), call="again"))
    assert isinstance(spawned, SubagentSpawnedEvent) and spawned.tool_call_id == "again"
    t.feed_subagent(_sub(_chunk("agent_message_chunk", "second"), call="again"))
    (done, _) = await t.feed(
        {"sessionUpdate": "tool_call_update", "toolCallId": "again", "status": "completed"}
    )
    assert isinstance(done, SubagentDoneEvent) and done.summary == "second"


def test_a_coder_task_s_children_are_stored_on_its_step() -> None:
    acc = ta.TranscriptAccumulator()
    acc.feed(ToolCallEvent(id=CALL, name="coder.think", arguments={}))
    acc.feed(ToolCallEvent(id="jerv", name="spawn_subagent", arguments={}))
    for event in (
        SubagentSpawnedEvent(
            tool_call_id=CALL, child_id=CHILD, persona="explore", label="Look", depth=1
        ),
        SubagentProgressEvent(tool_call_id=CALL, child_id=CHILD, phase="working", step=1),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="a"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="b"),
        SubagentToolEvent(tool_call_id=CALL, child_id=CHILD, name="read", arg="x.py"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="answer", text="ans"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id="ses_late", channel="answer", text="z"),
        SubagentDoneEvent(tool_call_id=CALL, child_id=CHILD, ok=True),
        # jerv's children are sessions of their own: their events stay live only.
        SubagentSpawnedEvent(tool_call_id="jerv", child_id="c", persona="p", label="l", depth=1),
        SubagentSpawnedEvent(tool_call_id="nowhere", child_id="c", persona="p", label="l", depth=1),
    ):
        acc.feed(event)
    coder, jerv = acc.tool_steps()
    assert "fan" not in jerv
    first, late = coder["fan"]["children"]
    assert first["persona"] == "explore" and first["status"] == "done"
    assert first["summary"] == "ans" and first["step"] == 1
    assert first["trace"] == [
        {"kind": "reasoning", "text": "ab"},
        {"kind": "tool", "name": "read", "arg": "x.py", "ok": True},
    ]
    # The answer became the summary, kept once.
    assert "answer" not in first
    # The call never returned, so the child it left working is stored stopped.
    assert late["status"] == "failed" and late["answer"] == "z"


def test_a_stored_child_s_trace_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ta, "STORED_TRACE", 2)
    monkeypatch.setattr(ta, "STORED_THOUGHT", 4)
    acc = ta.TranscriptAccumulator()
    acc.feed(ToolCallEvent(id=CALL, name="coder.think", arguments={}))
    for event in (
        SubagentToolEvent(tool_call_id=CALL, child_id=CHILD, name="read"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="abc"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="de"),
        SubagentToolEvent(tool_call_id=CALL, child_id=CHILD, name="run"),
        SubagentDeltaEvent(tool_call_id=CALL, child_id=CHILD, channel="reasoning", text="f"),
        SubagentDoneEvent(tool_call_id=CALL, child_id=CHILD, ok=False, summary="why"),
    ):
        acc.feed(event)
    (child,) = acc.tool_steps()[0]["fan"]["children"]
    assert child["trace"] == [
        {"kind": "tool", "name": "read", "arg": "", "ok": True},
        # "de" would pass the thinking cap and is left out; "f" still fits. The second
        # tool is past the item cap, so "f" joins the last run of thinking.
        {"kind": "reasoning", "text": "abcf"},
    ]
    assert (child["status"], child["summary"]) == ("failed", "why")


def test_a_cut_call_s_children_are_stored_stopped_and_a_snapshot_left_live() -> None:
    acc = ta.TranscriptAccumulator()
    acc.feed(ToolCallEvent(id=CALL, name="coder.think", arguments={}))
    acc.feed(SubagentProgressEvent(tool_call_id=CALL, child_id=CHILD, phase="working"))
    snap = acc.render_snapshot()
    acc.feed(SubagentToolEvent(tool_call_id=CALL, child_id=CHILD, name="read"))
    (live,) = snap["tools"][0]["fan"]["children"]
    # A snapshot is a copy: the child's later steps do not reach one already served.
    assert live["status"] == "running" and live["trace"] == []
    (stored,) = acc.tool_steps()[0]["fan"]["children"]
    assert stored["status"] == "failed"


def test_stored_children_are_capped_per_step_and_per_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ta, "STORED_CHILDREN_PER_STEP", 2)
    monkeypatch.setattr(ta, "STORED_CHILDREN", 3)
    acc = ta.TranscriptAccumulator()
    for call in ("a", "b"):
        acc.feed(ToolCallEvent(id=call, name="coder.think", arguments={}))
        for i in range(3):
            acc.feed(SubagentProgressEvent(tool_call_id=call, child_id=f"c{i}", phase="w"))
    first, second = acc.tool_steps()
    assert len(first["fan"]["children"]) == 2
    assert len(second["fan"]["children"]) == 1
