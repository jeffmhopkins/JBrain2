"""ACP `session/update`s into chat events (CODER_SESSIONS_PLAN §7, §5 C3): a security path at
100%. C1's recorded ACP frames are not in the repository, so the fixtures are written from
the ACP schema OpenCode speaks (`session/update` kinds, tool call content blocks)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
from pathlib import Path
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
from jbrain.coder import diff_worker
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


def _exec(call_id: str) -> dict[str, Any]:
    return {"sessionUpdate": "tool_call", "toolCallId": call_id, "kind": "execute"}


async def _said(t: Translator, text: str) -> str:
    (event,) = await t.feed(_text("agent_message_chunk", text))
    assert isinstance(event, TextDelta)
    return event.text


async def test_prose_after_a_tool_call_starts_a_new_paragraph() -> None:
    t = Translator()
    # A call before any prose adds nothing: there is no paragraph to leave.
    await t.feed(_exec("c0"))
    assert await _said(t, "- a list item") == "- a list item"
    assert await _said(t, " goes on") == " goes on"
    await t.feed(_exec("c1"))
    await t.feed(_exec("c2"))
    assert await _said(t, "Next.") == "\n\nNext."
    # Only the first chunk after the call is broken, and only as far as it needs.
    assert await _said(t, " More") == " More"
    assert await _said(t, "\n") == "\n"
    await t.feed(_exec("c3"))
    assert await _said(t, "Then.") == "\nThen."
    assert await _said(t, "\n\n") == "\n\n"
    await t.feed(_exec("c4"))
    assert await _said(t, "Last.") == "Last."
    # A repeated tool_call for a known id is an update, not a new call.
    await t.feed(_exec("c4"))
    assert await _said(t, " end") == " end"


async def test_each_model_step_starts_a_new_paragraph() -> None:
    t = Translator()
    # The turn's first step has no paragraph to leave.
    assert t.step(compaction=False) == []
    assert await _said(t, "Looking.") == "Looking."
    assert t.step(compaction=False) == []
    assert await _said(t, "Found it.") == "\n\nFound it."


async def test_a_compaction_is_one_row_with_the_summary_as_its_result() -> None:
    t = Translator()
    t.step(compaction=False)
    assert await _said(t, "Working.") == "Working."
    (call,) = t.step(compaction=True)
    assert call == ToolCallEvent(id="jbrain-compaction-1", name="coder.compact", arguments={})
    # A second compaction step while one is open opens nothing more.
    assert t.step(compaction=True) == []
    assert await t.feed(_text("agent_thought_chunk", "summarizing")) == []
    assert await t.feed(_text("agent_message_chunk", "## Objective\n- fix it")) == []
    assert await t.feed(_text("agent_message_chunk", "\n")) == []
    (result,) = t.step(compaction=False)
    assert result == ToolResultEvent(
        tool_call_id="jbrain-compaction-1", ok=True, summary="## Objective\n- fix it"
    )
    # The reply after the summary is prose again, in a paragraph of its own.
    assert await _said(t, "Continuing.") == "\n\nContinuing."
    assert t.interrupted() == []
    (again,) = t.step(compaction=True)
    assert isinstance(again, ToolCallEvent) and again.id == "jbrain-compaction-2"


async def test_a_turn_ending_mid_compaction() -> None:
    t = Translator()
    assert t.finish() == []
    t.step(compaction=True)
    await t.feed(_text("agent_message_chunk", "x" * (tr.OUTPUT_TAIL + 10)))
    (result,) = t.finish()
    assert isinstance(result, ToolResultEvent) and result.ok
    assert result.summary == "…" + "x" * tr.OUTPUT_TAIL
    assert t.interrupted() == []
    # Cut instead (a stop, a crash), the row is closed as interrupted like any call.
    t.step(compaction=True)
    (cut,) = t.interrupted()
    assert cut == ToolResultEvent(
        tool_call_id="jbrain-compaction-2", ok=False, summary="(interrupted)"
    )


async def test_a_compaction_past_the_call_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tr, "MAX_CALLS_PER_TURN", 0)
    with pytest.raises(TurnCapExceeded):
        Translator().step(compaction=True)


@pytest.mark.parametrize(
    ("raw", "ok", "summary"),
    [
        ({"output": "hi\n", "metadata": {"output": "hi\n", "exit": 3}}, False, "hi\n\n(exit 3)"),
        ({"metadata": {"exit": 0}}, True, "hi\n"),
        ({"metadata": {"exit": True}}, True, "hi\n"),
        ({"metadata": {"exit": "3"}}, True, "hi\n"),
        ({"metadata": "x"}, True, "hi\n"),
        ("x", True, "hi\n"),
    ],
)
async def test_a_command_that_exits_non_zero_is_not_ok(raw: Any, ok: bool, summary: str) -> None:
    t = Translator()
    await t.feed(_exec("c1"))
    done = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "c1",
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": "hi\n"}}],
        "rawOutput": raw,
    }
    assert await t.feed(done) == [ToolResultEvent(tool_call_id="c1", ok=ok, summary=summary)]


async def test_a_call_flood_truncates_the_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tr, "MAX_CALLS_PER_TURN", 2)
    t = Translator()
    await t.feed(_exec("c1"))
    await t.feed(_exec("c2"))
    # A repeated id is an update, not a new call.
    await t.feed(_exec("c2"))
    with pytest.raises(TurnCapExceeded):
        await t.feed(_exec("c3"))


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
    out = diff_worker.unified("f", old, new)
    assert out["truncated"] is True and len(out["diff"]) == tr.DIFF_CAP


def test_the_worker_reads_a_request_and_writes_its_hunks() -> None:
    out = io.BytesIO()
    request = json.dumps({"path": "p", "old": "a\n", "new": "b\n"}).encode()
    diff_worker.main(io.BytesIO(request), out)
    answer = json.loads(out.getvalue())
    assert answer["added"] == 1 and answer["removed"] == 1 and "+b" in answer["diff"]


async def test_a_side_over_a_mib_is_too_large_to_show_and_not_counted() -> None:
    big = "a\n" * (tr.DIFF_SIDE_CAP // 2 + 1)
    out = await tr.diff_payload("big", big, big + "b\n")
    assert out == {"path": "big", "too_large": True, "note": "too large to show"}


def _worker(tmp_path: Path, body: str) -> str:
    script = tmp_path / "worker.py"
    script.write_text(body)
    return str(script)


async def test_a_diff_past_its_budget_is_killed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A thread could only be abandoned; the child is killed, and nothing of it is left.
    pid_file = tmp_path / "pid"
    monkeypatch.setattr(
        tr,
        "WORKER",
        _worker(
            tmp_path,
            f"import os, time\nopen({str(pid_file)!r}, 'w').write(str(os.getpid()))\n"
            "time.sleep(60)\n",
        ),
    )
    started = time.monotonic()
    out = await tr.diff_payload("p", "a\nb\n", "a\nc\n", budget_s=1.0)
    assert time.monotonic() - started < 5
    assert out["too_large"] is True and out["note"] == "2 lines changed, too large to show"
    pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert tr._Procs.running == 0


@pytest.mark.parametrize(
    "body",
    [
        "import sys\nsys.exit(3)\n",
        "print('not json')\n",
        "import json\nprint(json.dumps({'diff': 'x' * (300 * 1024), 'added': 1, "
        "'removed': 0, 'truncated': False}))\n",
        "import json\nprint(json.dumps({'diff': '', 'added': '1', 'removed': 0, "
        "'truncated': False}))\n",
    ],
)
async def test_a_worker_that_fails_or_answers_badly_is_too_large(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, body: str
) -> None:
    monkeypatch.setattr(tr, "WORKER", _worker(tmp_path, body))
    out = await tr.diff_payload("p", "a\n", "b\n")
    assert out == {"path": "p", "too_large": True, "note": "2 lines changed, too large to show"}


async def test_a_worker_that_cannot_start_is_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_exec(*_a: object, **_k: object) -> None:
        raise OSError("no fork")

    monkeypatch.setattr(tr.asyncio, "create_subprocess_exec", no_exec)
    out = await tr.diff_payload("p", "a\n", "b\n")
    assert out["too_large"] is True and tr._Procs.running == 0


async def test_no_diff_starts_past_the_api_wide_process_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def never(*_a: object, **_k: object) -> None:
        raise AssertionError("spawned past the cap")

    monkeypatch.setattr(tr.asyncio, "create_subprocess_exec", never)
    monkeypatch.setattr(tr._Procs, "running", tr.DIFF_PROCS)
    out = await tr.diff_payload("p", "a\n", "b\n")
    assert out["too_large"] is True


async def test_diffs_are_capped_per_update_and_per_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    async def fake(path: str, *_a: object) -> dict[str, Any]:
        ran.append(path)
        return {"path": path, "diff": "", "added": 0, "removed": 0, "truncated": False}

    monkeypatch.setattr(tr, "_run_worker", fake)
    t = Translator()
    blocks = [
        {"type": "diff", "path": f"f{i}", "oldText": "a\n", "newText": "b\n"}
        for i in range(tr.DIFFS_PER_UPDATE + 2)
    ]
    events = await t.feed({"sessionUpdate": "tool_call", "toolCallId": "d1", "content": blocks})
    views = [e.view.data for e in events if isinstance(e, ToolViewEvent)]
    assert len(ran) == tr.DIFFS_PER_UPDATE
    assert [v.get("too_large", False) for v in views][-2:] == [True, True]
    t.diffs = tr.DIFFS_PER_TURN
    events = await t.feed({"sessionUpdate": "tool_call", "toolCallId": "d2", "content": blocks[:1]})
    assert len(ran) == tr.DIFFS_PER_UPDATE
    assert [e.view.data["too_large"] for e in events if isinstance(e, ToolViewEvent)] == [True]


async def test_a_crafted_diff_is_killed_and_never_uses_a_thread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Swapped neighbouring lines make difflib's matcher quadratic: these ~100 KB sides take
    # tens of seconds. In a thread that time would be spent whatever the budget said, so no
    # thread may be used at all, and the child running it is gone by the answer.
    def no_thread(*_a: object, **_k: object) -> None:
        raise AssertionError("a diff ran in a thread")

    monkeypatch.setattr(asyncio, "to_thread", no_thread)
    monkeypatch.setattr(asyncio.get_running_loop(), "run_in_executor", no_thread)
    old = "".join(f"{i}\n" for i in range(16_000))
    new = "".join(f"{i ^ 1}\n" for i in range(16_000))
    started = time.monotonic()
    out = await tr.diff_payload("p", old, new, budget_s=0.5)
    assert time.monotonic() - started < 3
    assert out["too_large"] is True and out["note"] == "too large to show"
    assert tr._Procs.running == 0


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


def test_a_large_undiffed_edit_is_not_counted_inline() -> None:
    old = "".join(f"{i}\n" for i in range(20_000))
    out = tr.too_large("p", old, old + "x\n")
    assert out == {"path": "p", "too_large": True, "note": "too large to show"}


def test_changed_lines_counts_a_multiset() -> None:
    assert tr.changed_lines("a\nb\nb\n", "a\nb\nc\n") == 2


async def test_malformed_locations_are_none() -> None:
    t = Translator()
    events = await t.feed({"sessionUpdate": "tool_call", "toolCallId": "c1", "locations": "x"})
    assert events[0].arguments["locations"] == []  # type: ignore[union-attr]


# --- what OpenCode's ACP leaves out: the to-do list as a plan, a whole-file write's diff ----


def _call(call_id: str, title: str, **fields: Any) -> dict[str, Any]:
    return {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title, **fields}


def _done(call_id: str, text: str = "", **fields: Any) -> dict[str, Any]:
    return {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": "completed",
        "content": [{"type": "content", "content": {"type": "text", "text": text}}],
        **fields,
    }


async def test_a_todowrite_becomes_the_plan_from_its_input() -> None:
    t = Translator()
    await t.feed(_call("t1", "todowrite", kind="other", rawInput={}))
    todos = [{"content": "fix it", "status": "in_progress", "priority": "high"}]
    running = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "t1",
        "status": "in_progress",
        "rawInput": {"todos": todos},
    }
    await t.feed(running)
    out = await t.feed(_done("t1", "not json", title="1 todos"))
    plans = [e for e in out if isinstance(e, PlanEvent)]
    assert [(p.content, p.status, p.priority) for p in plans[0].entries] == [
        ("fix it", "in_progress", "high")
    ]
    assert isinstance(out[-1], ToolResultEvent)
    assert t.inputs == {}


async def test_a_todowrite_without_input_is_read_from_its_answer() -> None:
    t = Translator()
    await t.feed(_call("t1", "todowrite"))
    out = await t.feed(_done("t1", json.dumps([{"content": "a", "status": "completed"}])))
    assert [e.entries[0].status for e in out if isinstance(e, PlanEvent)] == ["completed"]
    # An answer that is not a list, or not JSON, gives no plan.
    for text in ("{}", "nope"):
        t = Translator()
        await t.feed(_call("t2", "todowrite", rawInput="junk"))
        assert not [e for e in await t.feed(_done("t2", text)) if isinstance(e, PlanEvent)]
    # A failed one gives none either.
    t = Translator()
    await t.feed(_call("t3", "todowrite", rawInput={"todos": [{"content": "a"}]}))
    failed = {"sessionUpdate": "tool_call_update", "toolCallId": "t3", "status": "failed"}
    assert not [e for e in await t.feed(failed) if isinstance(e, PlanEvent)]


async def test_a_whole_file_write_shows_the_file_it_wrote() -> None:
    t = Translator()
    raw = {"filePath": "/home/coder/work/notes.txt", "content": "hi\nthere\n"}
    await t.feed(_call("w1", "write", kind="edit", rawInput=raw))
    out = await t.feed(_done("w1", "Wrote file successfully."))
    view = out[0]
    assert isinstance(view, ToolViewEvent) and view.view.view == "diff"
    assert view.view.data["path"] == "/home/coder/work/notes.txt"
    assert view.view.data["added"] == 2 and view.view.data["removed"] == 0
    assert isinstance(out[1], ToolResultEvent) and t.diffs == 1


async def test_a_write_past_the_caps_is_too_large_and_one_without_input_shows_nothing() -> None:
    t = Translator()
    big = "x" * tr.DIFF_SIDE_CAP
    await t.feed(_call("w1", "write", rawInput={"filePath": "big.txt", "content": big}))
    assert t.inputs["w1"]["whole"] is False and len(t.inputs["w1"]["content"]) == len(big)
    out = await t.feed(_done("w1"))
    assert isinstance(out[0], ToolViewEvent) and out[0].view.data["too_large"] is True
    t = Translator()
    t.diffs = tr.DIFFS_PER_TURN
    await t.feed(_call("w2", "write", rawInput={"filePath": "a", "content": "a\n"}))
    out = await t.feed(_done("w2"))
    assert isinstance(out[0], ToolViewEvent) and out[0].view.data["too_large"] is True
    t = Translator()
    await t.feed(_call("w3", "write", rawInput={"filePath": "a"}))
    assert [type(e) for e in await t.feed(_done("w3"))] == [ToolResultEvent]


async def test_a_write_that_carried_its_own_diff_is_not_shown_twice() -> None:
    t = Translator()
    await t.feed(_call("w1", "write", rawInput={"filePath": "a", "content": "new\n"}))
    diff = {"type": "diff", "path": "a", "oldText": "old\n", "newText": "new\n"}
    done = _done("w1")
    done["content"].append(diff)
    out = await t.feed(done)
    assert [type(e) for e in out] == [ToolViewEvent, ToolResultEvent]


async def test_a_nesting_bomb_in_a_todo_answer_is_skipped_not_raised() -> None:
    t = Translator()
    await t.feed(_call("t1", "todowrite"))
    out = await t.feed(_done("t1", "[" * 5000))
    assert [type(e) for e in out] == [ToolResultEvent]
    assert t.skipped["plan"] == 1


async def test_kept_inputs_are_bounded_checked_and_dropped_on_a_cut() -> None:
    t = Translator()
    huge = [{"content": "y" * 10_000, "extra": list(range(100))}] * 500
    await t.feed(_call("t1", "todowrite", rawInput={"todos": huge}))
    plan = t.inputs["t1"]["plan"][0]
    assert isinstance(plan, PlanEvent) and len(plan.entries) == tr.MAX_PLAN_ENTRIES
    assert len(plan.entries[0].content) == tr.MAX_PLAN_TEXT
    for i in range(tr.MAX_KEPT_INPUTS + 3):
        await t.feed(_call(f"w{i}", "write", rawInput={"filePath": "a", "content": "a"}))
    assert len(t.inputs) == tr.MAX_KEPT_INPUTS and t.skipped["kept_inputs"] == 4
    t.interrupted()
    assert t.inputs == {}


async def test_a_write_whose_diff_came_earlier_is_not_shown_again() -> None:
    t = Translator()
    await t.feed(_call("w1", "write", rawInput={"filePath": "a", "content": "new\n"}))
    early = {
        "sessionUpdate": "tool_call_update",
        "toolCallId": "w1",
        "status": "in_progress",
        "content": [{"type": "diff", "path": "a", "oldText": "old\n", "newText": "new\n"}],
    }
    assert [type(e) for e in await t.feed(early)] == [ToolViewEvent]
    assert [type(e) for e in await t.feed(_done("w1"))] == [ToolResultEvent]


# --- the agent's question for the owner (jbrain_ask) -------------------------------------

ASK = {
    "question": "Which  storage?",
    "options": [{"label": "SQLite", "description": "One file."}, {"label": "Postgres"}],
    "recommended": 1,
}


async def test_an_answered_ask_becomes_its_card() -> None:
    t = Translator()
    await t.feed(_call("q1", "jbrain_ask", kind="other", rawInput={}))
    await t.feed(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "q1",
            "status": "in_progress",
            "rawInput": ASK,
        }
    )
    out = await t.feed(_done("q1", "Your question is on the owner's screen."))
    views = [e for e in out if isinstance(e, ToolViewEvent)]
    assert views[0].view.view == "coder_ask"
    assert views[0].view.data == {
        "question": "Which storage?",
        "options": [
            {"label": "SQLite", "description": "One file."},
            {"label": "Postgres", "description": ""},
        ],
        "recommended": 1,
    }
    assert t.skipped["ask"] == 0 and t.inputs == {}


async def test_a_malformed_or_refused_ask_shows_no_card() -> None:
    t = Translator()
    await t.feed(_call("q1", "jbrain_ask", rawInput={"question": "x", "options": []}))
    bad = {"question": "x", "options": []}
    await t.feed(
        {
            "sessionUpdate": "tool_call_update",
            "toolCallId": "q1",
            "status": "in_progress",
            "rawInput": bad,
        }
    )
    assert not [e for e in await t.feed(_done("q1", rawInput=bad)) if isinstance(e, ToolViewEvent)]
    assert t.skipped["ask"] == 1
    t = Translator()
    await t.feed(_call("q2", "jbrain_ask", rawInput=ASK))
    failed = {"sessionUpdate": "tool_call_update", "toolCallId": "q2", "status": "failed"}
    assert not [e for e in await t.feed(failed) if isinstance(e, ToolViewEvent)]


async def test_an_ask_gets_its_card_with_every_input_slot_taken() -> None:
    t = Translator()
    for n in range(tr.MAX_KEPT_INPUTS):
        await t.feed(_call(f"w{n}", "write", rawInput={"filePath": "a", "content": "x"}))
    await t.feed(_call("q1", "jbrain_ask", rawInput=ASK))
    out = await t.feed(_done("q1"))
    assert [e.view.view for e in out if isinstance(e, ToolViewEvent)] == ["coder_ask"]


async def test_a_sandbox_cannot_take_the_compaction_row_s_id() -> None:
    t = Translator()
    forged = {"sessionUpdate": "tool_call", "toolCallId": "jbrain-compaction-1", "kind": "read"}
    assert await t.feed(forged) == []
    assert t.skipped["tool_call_id"] == 1


async def test_folded_text_counts_toward_the_turn_cap() -> None:
    t = Translator(cap=500)
    t.step(compaction=True)
    with pytest.raises(TurnCapExceeded):
        await t.feed(_text("agent_message_chunk", "x" * 501))
    t = Translator(cap=500)
    t.step(compaction=True)
    with pytest.raises(TurnCapExceeded):
        await t.feed(_text("agent_thought_chunk", "x" * 501))


async def test_a_summary_at_the_cap_still_closes_its_row() -> None:
    t = Translator(cap=500)
    t.step(compaction=True)
    await t.feed(_text("agent_message_chunk", "x" * (500 - t.size)))
    (result,) = t.finish()
    assert isinstance(result, ToolResultEvent) and result.ok
    t = Translator(cap=500)
    t.step(compaction=True)
    await t.feed(_text("agent_message_chunk", "x" * (500 - t.size)))
    (closed,) = t.step(compaction=False)
    assert isinstance(closed, ToolResultEvent)
