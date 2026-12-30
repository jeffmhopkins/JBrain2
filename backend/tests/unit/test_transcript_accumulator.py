"""The transcript accumulator folds a turn's ChatEvent stream into the persisted
shape. These pin the per-tool offsets it records — the answer-text split point
(text_offset) and the reasoning-trace split point (reasoning_offset) — so a reopened
session replays the same prose split and the same in-thinking tool interleave."""

from jbrain.agent.contracts import (
    DoneEvent,
    PlanEntry,
    PlanEvent,
    ReasoningDelta,
    ReasoningReclassify,
    SubagentUsageEvent,
    TextDelta,
    ToolCallEvent,
    ToolProgressEvent,
    ToolResultEvent,
    ToolViewEvent,
    UsageEvent,
    ViewPayload,
)
from jbrain.agent.transcript_accumulator import RoundRecord, TranscriptAccumulator
from jbrain.llm import LlmImage, LlmVideo, ToolCall


def test_records_text_and_reasoning_offsets_at_the_tool_call() -> None:
    # A ReAct step reasons, calls a tool, then the next step answers. The step records
    # how much answer text AND how much reasoning had streamed before the call, so the
    # PWA can split the prose around the tool and place the tool inside the thinking.
    acc = TranscriptAccumulator()
    acc.feed(TextDelta(text="working"))
    acc.feed(ReasoningDelta(text="let me think"))
    acc.feed(ToolCallEvent(id="c1", name="search", arguments={"q": "x"}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="found"))
    acc.feed(TextDelta(text=" — done"))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    step = acc.tool_steps()[0]
    assert step["text_offset"] == len("working")
    assert step["reasoning_offset"] == len("let me think")


def test_a_shown_failed_step_is_stored_as_failed() -> None:
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="save_file", arguments={"url": "u"}))
    acc.feed(ToolCallEvent(id="c2", name="search", arguments={"q": "x"}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=False, summary="429", failed=True))
    acc.feed(ToolResultEvent(tool_call_id="c2", ok=True, summary="found"))
    acc.feed(DoneEvent(stop_reason="end_turn"))
    saved, searched = acc.tool_steps()
    assert saved["ok"] is False and saved["failed"] is True
    assert "failed" not in searched


def test_offsets_stay_right_across_many_calls_and_a_reclassify() -> None:
    # The offsets are running counts, not a join per call: they must still match the text.
    acc = TranscriptAccumulator()
    for i in range(3):
        acc.feed(TextDelta(text="ab"))
        acc.feed(ToolCallEvent(id=f"c{i}", name="search", arguments={}))
    acc.feed(TextDelta(text="tail"))
    acc.feed(ReasoningReclassify(text="tail"))
    acc.feed(ToolCallEvent(id="c3", name="search", arguments={}))
    # A caller that replaces the list wholesale is counted afresh too.
    acc.answer = ["x"]
    acc.feed(ToolCallEvent(id="c4", name="search", arguments={}))
    assert [s["text_offset"] for s in acc.tool_steps()] == [2, 4, 6, 6, 1]


def test_reclassify_moves_the_leaked_answer_tail_into_reasoning() -> None:
    # On the local (harmony) route a tool-call round's leaked analysis streams live into the
    # answer, then a ReasoningReclassify names it for relocation. The accumulator must move it
    # out of the answer and into the reasoning trace so the persisted transcript matches the
    # pre-streaming buffered classification — and the subsequent tool's text_offset is 0
    # (the answer is empty again), while its reasoning_offset covers the reclassified analysis.
    acc = TranscriptAccumulator()
    acc.feed(TextDelta(text="analysis: now call search."))
    acc.feed(ReasoningReclassify(text="analysis: now call search."))
    acc.feed(ToolCallEvent(id="c1", name="search", arguments={"q": "x"}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="found"))
    acc.feed(TextDelta(text="the real answer"))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    assert acc.answer_text == "the real answer"
    assert acc.reasoning_text == "analysis: now call search."
    step = acc.tool_steps()[0]
    assert step["text_offset"] == 0
    assert step["reasoning_offset"] == len("analysis: now call search.")


def test_reclassify_only_strips_a_matching_tail() -> None:
    # Defensive: if the reclassify text isn't the answer's tail (an out-of-order replay), the
    # answer is left intact and the text is still recorded as reasoning — never a bad slice.
    acc = TranscriptAccumulator()
    acc.feed(TextDelta(text="kept answer"))
    acc.feed(ReasoningReclassify(text="unrelated"))

    assert acc.answer_text == "kept answer"
    assert acc.reasoning_text == "unrelated"


def test_unsettled_tool_persists_as_interrupted_not_null() -> None:
    # A turn cut before a tool returned (a Stop / disconnect / timeout mid-spawn) leaves
    # the step's `ok` null. Persisting it that way replays as a perpetual in-flight
    # spinner on reopen, so it settles to a failed/interrupted step instead.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="spawn_subagent", arguments={"tasks": []}))
    # No tool_result arrives — the turn is cut here.
    acc.feed(DoneEvent(stop_reason="disconnected"))

    step = acc.tool_steps()[0]
    assert step["ok"] is False
    assert step["summary"] == "(interrupted)"


def test_settled_tool_keeps_its_real_result() -> None:
    # A tool that DID return is untouched — the interrupted coercion only fires on a null.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="search", arguments={}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="found 3"))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    step = acc.tool_steps()[0]
    assert step["ok"] is True
    assert step["summary"] == "found 3"


def test_reasoning_offset_tracks_interleaved_steps() -> None:
    # Reasoning accumulates across ReAct steps; each tool's reasoning_offset is the
    # reasoning length at its own call, so two tools split the trace where each ran.
    acc = TranscriptAccumulator()
    acc.feed(ReasoningDelta(text="first"))
    acc.feed(ToolCallEvent(id="c1", name="search", arguments={}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary=""))
    acc.feed(ReasoningDelta(text=" then more"))
    acc.feed(ToolCallEvent(id="c2", name="read_note", arguments={}))
    acc.feed(ToolResultEvent(tool_call_id="c2", ok=True, summary=""))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    steps = acc.tool_steps()
    assert steps[0]["reasoning_offset"] == len("first")
    assert steps[1]["reasoning_offset"] == len("first then more")


def test_render_snapshot_is_the_live_render_without_the_interrupted_coercion() -> None:
    # The reattach snapshot (a reloaded PWA seeding its bubble from the turn's render so far)
    # must NOT mark an in-flight tool as failed the way `tool_steps` does at settle: the turn
    # is still running, so the step stays `ok=None` and replays as a live spinner, not an
    # error. It carries the answer/reasoning accumulated so far in the transcript's shape.
    acc = TranscriptAccumulator()
    acc.feed(ReasoningDelta(text="planning the fan"))
    acc.feed(TextDelta(text="partial answer"))
    acc.feed(ToolCallEvent(id="c1", name="deep_research", arguments={"breadth": 5}))
    # No tool_result yet — the fan is still running when the owner reloads.

    snap = acc.render_snapshot()
    assert snap["role"] == "assistant"
    assert snap["content"] == "partial answer"
    assert snap["reasoning"] == "planning the fan"
    assert snap["tools"][0]["name"] == "deep_research"
    assert snap["tools"][0]["ok"] is None


def test_render_snapshot_carries_a_writers_streamed_progress_until_its_result() -> None:
    # The briefing writer streams its draft and thinking as deltas, so a reloaded PWA that
    # resumes past them needs what streamed before its offset: the snapshot carries the fold.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="deep_research", arguments={}))

    def tick(**kw: object) -> None:
        acc.feed(ToolProgressEvent(tool_call_id="c1", step=3, total=0, **kw))  # type: ignore[arg-type]

    tick(label="Writing", phases=["Gather", "Read", "Write"], reasoning_delta="Let me ")
    tick(reasoning_delta="think.", preview_delta="## Top")
    tick(preview_delta=" stories")
    progress = acc.render_snapshot()["tools"][0]["progress"]
    assert progress == {
        "step": 3,
        "total": 0,
        "preview": "## Top stories",
        "reasoning": "Let me think.",
    }
    tick(restart=True, preview_delta="## Again")
    assert acc.render_snapshot()["tools"][0]["progress"]["preview"] == "## Again"
    # Progress is never persisted, and the result ends it.
    assert "progress" not in acc._steps["c1"]
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="done"))
    assert "progress" not in acc.render_snapshot()["tools"][0]


def test_render_snapshot_does_not_mutate_the_live_accumulator() -> None:
    # The snapshot is read off a LIVE accumulator the driving task keeps feeding, so it must
    # be non-mutating: serializing it can't flip an unsettled step to failed (which would then
    # persist wrongly at the real settle) — the step dict is copied.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="deep_research", arguments={}))

    acc.render_snapshot()
    # The live step is untouched — still unsettled — so when the tool DOES return, the settle
    # path records its real result rather than a stuck "(interrupted)".
    assert acc._steps["c1"]["ok"] is None
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="done"))
    assert acc.tool_steps()[0]["ok"] is True
    assert acc.tool_steps()[0]["summary"] == "done"


def test_a_tools_recorded_args_replace_the_ones_the_model_sent() -> None:
    # R3f's third review, finding 1. `ask_owner` mints its question ids server-side and
    # keeps them on the ledger; the PERSISTED step is what the PWA's question block is
    # built from, and it held only `call.arguments` — which carry no ids, because the tool
    # declares no `id` property. The block then posted positional ids the open set had
    # never held and `clarify._pair` dropped every tapped answer. The result event carries
    # what the tool recorded, and the step takes it.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="ask_owner", arguments={"questions": [{"question": "Q"}]}))
    acc.feed(
        ToolResultEvent(
            tool_call_id="c1",
            ok=True,
            summary="Recorded, one question.",
            args={
                "questions": [{"id": "q8f21ab03", "question": "Q", "blocks": "", "candidates": ""}]
            },
        )
    )
    acc.feed(DoneEvent(stop_reason="awaiting_owner"))

    (step,) = acc.tool_steps()
    assert step["args"]["questions"][0]["id"] == "q8f21ab03"


def test_a_step_keeps_the_models_args_when_the_tool_records_none_of_its_own() -> None:
    # The narrowness of the seam above: every tool that mints nothing is untouched by it.
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="search", arguments={"q": "sarah"}))
    acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="3 hits"))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    (step,) = acc.tool_steps()
    assert step["args"] == {"q": "sarah"}


# ---- the wire record: each round as the model was sent it (docs/reference/PROMPT_CACHE.md)


def _call(i: str, args: dict | None = None) -> ToolCall:
    return ToolCall(id=i, name="search", arguments=args or {})


def _resulted(acc: TranscriptAccumulator, *ids: str) -> None:
    for i in ids:
        acc.feed(ToolCallEvent(id=i, name="search", arguments={}))
        acc.feed(ToolResultEvent(tool_call_id=i, ok=True, summary=f"r{i}"))


def test_the_wire_record_keeps_each_round_its_arguments_and_the_final_answer() -> None:
    acc = TranscriptAccumulator()
    _resulted(acc, "c1", "c2")
    first = (_call("c1", {"q": "x", "a": 1}), _call("c2"))
    acc.record_round(RoundRecord("", "think a", "m", first, {"c1": "\n[=1]", "c2": ""}))
    _resulted(acc, "c3")
    acc.record_round(RoundRecord("More.", "think b", "m", (_call("c3", {"q": "y"}),)))
    acc.record_round(RoundRecord("Done.", "think c", "m"))
    acc.feed(DoneEvent(stop_reason="end_turn"))

    wire = acc.wire({"head": [], "tail": ["now", "q"]})
    assert wire is not None
    assert [[c["id"] for c in r["calls"]] for r in wire["rounds"]] == [["c1", "c2"], ["c3"]]
    # Serialized as the adapter serializes it, so a JSONB round trip cannot reorder it.
    assert wire["rounds"][0]["calls"][0]["arguments"] == '{"q": "x", "a": 1}'
    assert wire["rounds"][1]["text"] == "More." and wire["rounds"][1]["reasoning"] == "think b"
    assert wire["suffixes"] == {"c1": "\n[=1]"}
    assert wire["final"] == {"text": "Done.", "reasoning": "think c", "model": "m"}
    assert wire["input"] == {"head": [], "tail": ["now", "q"]}


def test_no_rounds_reported_means_no_wire_record() -> None:
    # A producer that reports no rounds (the buffered path, a headless task): prose replay.
    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    acc.feed(DoneEvent(stop_reason="end_turn"))
    assert acc.wire() is None


def test_a_result_no_recorded_round_accounts_for_means_no_wire_record() -> None:
    # A round cut mid-dispatch after one of its results landed: the record would drop a call
    # the owner saw, so the turn replays from its prose instead.
    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    acc.record_round(RoundRecord("", "t", "m", (_call("c1"),)))
    _resulted(acc, "c2")
    assert acc.wire() is None


def test_a_round_that_never_reached_a_later_prompt_is_simply_absent() -> None:
    # Stopped mid-tool: no result, no round — and nothing a later prompt held is missing.
    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    acc.record_round(RoundRecord("", "t", "m", (_call("c1"),)))
    acc.feed(ToolCallEvent(id="c2", name="search", arguments={}))
    wire = acc.wire()
    assert wire is not None and [r["calls"][0]["id"] for r in wire["rounds"]] == ["c1"]


def test_the_wire_record_keeps_the_last_calls_real_counts() -> None:
    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    acc.record_round(RoundRecord("", "t", "m", (_call("c1"),), input_tokens=900, output_tokens=40))
    acc.record_round(RoundRecord("Done.", "t", "m", input_tokens=1_000, output_tokens=25))
    wire = acc.wire()
    assert wire is not None and wire["usage"] == {"input": 1_000, "output": 25}
    # A provider that reports nothing leaves no count rather than a zero one.
    bare = TranscriptAccumulator()
    bare.record_round(RoundRecord("Done.", "t", "m"))
    assert "usage" not in (bare.wire() or {})


def _diff(path: str, added: int) -> ToolViewEvent:
    return ToolViewEvent(
        tool_call_id="e1",
        view=ViewPayload(view="diff", data={"path": path, "added": added, "removed": 0}),
    )


def test_a_coder_edit_keeps_every_files_diff_a_later_one_replacing_its_path() -> None:
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="e1", name="coder.edit", arguments={}))
    acc.feed(_diff("a.py", 1))
    acc.feed(_diff("b.py", 2))
    acc.feed(_diff("a.py", 3))
    step = acc.tool_steps()[0]
    assert [(d["data"]["path"], d["data"]["added"]) for d in step["diffs"]] == [
        ("b.py", 2),
        ("a.py", 3),
    ]
    assert "view" not in step


def test_the_latest_plan_is_kept_for_the_stored_turn() -> None:
    acc = TranscriptAccumulator()
    acc.feed(PlanEvent(entries=[PlanEntry(content="read")]))
    acc.feed(PlanEvent(entries=[PlanEntry(content="read", status="completed")]))
    assert acc.plan == [{"content": "read", "status": "completed", "priority": "medium"}]


def test_the_snapshot_carries_the_diffs_and_plan_as_stored() -> None:
    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="e1", name="coder.edit", arguments={}))
    acc.feed(_diff("a.py", 1))
    acc.feed(PlanEvent(entries=[PlanEntry(content="read")]))
    snap = acc.render_snapshot()
    acc.feed(_diff("b.py", 2))
    assert [d["data"]["path"] for d in snap["tools"][0]["diffs"]] == ["a.py"]
    assert snap["plan"] == acc.plan


def test_the_wire_record_names_each_results_pictures_by_digest() -> None:
    import base64
    import hashlib

    acc = TranscriptAccumulator()
    _resulted(acc, "c1", "c2")
    still = LlmImage("image/jpeg", base64.b64encode(b"a still").decode())
    odd = LlmImage("image/png", "YSBzdGlsbA")  # unpadded: re-encoding it would differ
    calls = (_call("c1"), _call("c2"))
    acc.record_round(RoundRecord("", "t", "m", calls, images={"c1": (still,), "c2": (odd,)}))
    wire = acc.wire()
    assert wire is not None
    sha = hashlib.sha256(b"a still").hexdigest()
    # Digests only in the record; the bytes go to the blob store.
    assert wire["images"] == {"c1": [{"media_type": "image/jpeg", "sha": sha}]}
    assert acc.tool_media_blobs() == {sha: b"a still"}


def test_a_turn_with_no_pictures_records_none() -> None:
    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    acc.record_round(RoundRecord("", "t", "m", (_call("c1"),)))
    wire = acc.wire()
    assert wire is not None and "images" not in wire
    assert acc.tool_media_blobs() == {}


def test_a_round_cut_mid_dispatch_is_the_records_last_one() -> None:
    # Stopped with one result in, one call running and one never started: the engine holds all
    # three calls, so the record must too.
    acc = TranscriptAccumulator()
    acc.open_round(
        RoundRecord("On it.", "t", "m", tuple(_call(c) for c in ("c1", "c2", "c3")), input_tokens=9)
    )
    _resulted(acc, "c1")
    acc.feed(ToolCallEvent(id="c2", name="search", arguments={}))
    wire = acc.wire()
    assert wire is not None
    assert [c["id"] for c in wire["rounds"][0]["calls"]] == ["c1", "c2", "c3"]
    assert wire["cut"] == ["c3"] and "final" not in wire
    assert wire["usage"] == {"input": 9, "output": 0}
    # Asked again, the cut round is not recorded twice.
    assert acc.wire() == wire


def test_a_finished_round_is_recorded_once() -> None:
    acc = TranscriptAccumulator()
    record = RoundRecord("", "t", "m", (_call("c1"),))
    acc.open_round(record)
    _resulted(acc, "c1")
    acc.record_round(record)
    wire = acc.wire()
    assert wire is not None and len(wire["rounds"]) == 1 and "cut" not in wire


def test_the_wire_record_names_each_results_clips_with_their_length() -> None:
    import base64
    import hashlib

    acc = TranscriptAccumulator()
    _resulted(acc, "c1")
    clip = LlmVideo("video/mp4", base64.b64encode(b"a clip").decode(), 20.0)
    acc.record_round(RoundRecord("", "t", "m", (_call("c1"),), videos={"c1": (clip,)}))
    wire = acc.wire()
    sha = hashlib.sha256(b"a clip").hexdigest()
    assert wire is not None and "images" not in wire
    assert wire["videos"] == {"c1": [{"media_type": "video/mp4", "sha": sha, "seconds": 20.0}]}
    assert acc.tool_media_blobs() == {sha: b"a clip"}


def test_meter_snapshot_keeps_the_turn_base_and_each_slot() -> None:
    # The first figure is the turn's carried floor; the research slot keeps its fullest child.
    acc = TranscriptAccumulator()
    assert acc.meter_snapshot() is None
    acc.feed(UsageEvent(input_tokens=40_000, output_tokens=0, context_window=262_144))
    acc.feed(
        SubagentUsageEvent(tool_call_id="c1", child_id="k1", used=90_000, context_window=524_288)
    )
    acc.feed(
        SubagentUsageEvent(tool_call_id="c1", child_id="k2", used=30_000, context_window=524_288)
    )
    acc.feed(
        UsageEvent(
            input_tokens=45_000, output_tokens=500, context_window=262_144, slot="interactive"
        )
    )
    assert acc.meter_snapshot() == {
        "used": 45_500,
        "base": 40_000,
        "window": 262_144,
        "slot": "interactive",
        "slots": {
            "research": {"used": 90_000, "window": 524_288},
            "interactive": {"used": 45_500, "window": 262_144},
        },
    }
    # The meter is display only: it never lands in the stored turn.
    assert "usage" not in acc.render_snapshot()


def test_render_snapshot_carries_only_the_end_of_a_long_think() -> None:
    from jbrain.agent.transcript_accumulator import SNAPSHOT_THOUGHT

    acc = TranscriptAccumulator()
    acc.feed(ToolCallEvent(id="c1", name="deep_research", arguments={}))
    for i in range(3 * SNAPSHOT_THOUGHT // 1024):
        acc.feed(
            ToolProgressEvent(
                tool_call_id="c1", step=3, total=0, reasoning_delta=f"{i:04d}" + "x" * 1020
            )
        )
    shown = acc.render_snapshot()["tools"][0]["progress"]["reasoning"]
    assert len(shown) == SNAPSHOT_THOUGHT
    assert shown.endswith("x" * 1020)
