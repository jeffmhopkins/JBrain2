"""Folding a turn's ChatEvent stream into the persisted transcript shape.

Both the live /chat turn (api/agent.py) and the headless task turn (tasks/runner.py)
persist the SAME assistant-turn record — the streamed answer, the reasoning trace,
and the tool "Worked" steps with their surfaced sources / proposals / entities /
views — so a session reopened from either path replays identically. This is the one
place that folds the event stream into that shape, so the two callers cannot drift
(a scheduled task once recorded no tools and no reasoning because it shaped its own,
emptier record — see tasks/runner.py).
"""

import base64
import copy
import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from jbrain.agent.contracts import ChatEvent, ToolProgressEvent, UsageEvent
from jbrain.agent.slot_usage import SlotUsageTally
from jbrain.llm import LlmImage, LlmTurn, LlmVideo, ToolCall

# A Coder `task` call's children, as the stored turn keeps them (`_subagent`).
CODER_PREFIX = "coder."
SUBAGENT_EVENTS = frozenset(
    {"subagent_spawned", "subagent_progress", "subagent_delta", "subagent_tool", "subagent_done"}
)
# What a call cut before its result shows, on the card and in the replay.
INTERRUPTED = "(interrupted)"
STORED_TRACE = 400
STORED_THOUGHT = 32 * 1024
STORED_ANSWER = 16 * 1024
# How much of a running tool's thinking a live turn's snapshot carries (`_progress_render`).
SNAPSHOT_THOUGHT = 16 * 1024
STORED_CHILDREN_PER_STEP = 64
STORED_CHILDREN = 128


@dataclass(frozen=True)
class RoundRecord:
    """One model round exactly as the next round was sent it (`loop._step_message`): its text,
    thinking and the served model that thought it, the calls it made, and anything appended to
    a result for the model only (the `[=n]` citation line). No calls: the turn's answer.

    The agent loop reports these (`run_stream(on_round=…)`) instead of riding the PWA's event
    stream, which already carried the text and thinking once."""

    text: str
    reasoning: str
    model: str
    calls: Sequence[ToolCall] = ()
    suffixes: Mapping[str, str] = field(default_factory=dict)
    # The call's own counts as the engine reported them: the prompt it read and what it wrote.
    input_tokens: int = 0
    output_tokens: int = 0
    # The pictures and clips each call's result showed the model, by call id.
    images: Mapping[str, Sequence[LlmImage]] = field(default_factory=dict)
    videos: Mapping[str, Sequence[LlmVideo]] = field(default_factory=dict)

    @classmethod
    def of(
        cls,
        turn: LlmTurn,
        suffixes: Mapping[str, str] | None = None,
        images: Mapping[str, Sequence[LlmImage]] | None = None,
        videos: Mapping[str, Sequence[LlmVideo]] | None = None,
    ) -> "RoundRecord":
        return cls(
            turn.text,
            turn.reasoning,
            turn.model,
            tuple(turn.tool_calls),
            # Kept by reference, empty or not: a round still running has them filled in later.
            {} if suffixes is None else suffixes,
            turn.usage.input_tokens,
            turn.usage.output_tokens,
            {} if images is None else images,
            {} if videos is None else videos,
        )

    @classmethod
    def answer(cls, turn: LlmTurn) -> "RoundRecord":
        """The turn's answer: no calls, even from a round cut mid-call, whose were never run."""
        return cls(
            turn.text,
            turn.reasoning,
            turn.model,
            input_tokens=turn.usage.input_tokens,
            output_tokens=turn.usage.output_tokens,
        )


@dataclass
class TranscriptAccumulator:
    """Accumulates the durable parts of one turn from its ChatEvent stream.

    Answer and reasoning are kept as parts (not joined) so a caller that already
    threads a `list[str]` of answer chunks — the /chat recorders do — keeps its
    shape. Display-only events (progress, usage, verdict, general-knowledge) are
    deliberately not persisted. A running tool's progress is still folded, for
    `render_snapshot` alone: a writer streams its draft as deltas (DEVELOPMENT.md rule
    4), so a client that reattaches mid-write needs what streamed before its offset."""

    answer: list[str] = field(default_factory=list)
    reasoning: list[str] = field(default_factory=list)
    stop_reason: str = "error"
    done: bool = False
    _steps: dict[str, dict[str, Any]] = field(default_factory=dict)
    _order: list[str] = field(default_factory=list)
    # The turn's model rounds exactly as they were sent back to the model (`wire`).
    _rounds: list[dict[str, Any]] = field(default_factory=list)
    _suffixes: dict[str, str] = field(default_factory=dict)
    # Each result's pictures as {media_type, sha} by call id, its clips the same with their
    # `seconds`, and the bytes of both by digest until the caller stores them
    # (`tool_media_blobs`): the wire keeps digests, never bytes.
    _images: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    _videos: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    _media_blobs: dict[str, bytes] = field(default_factory=dict)
    # The round whose calls are running: what a Stop cuts (`open_round`).
    _open: RoundRecord | None = None
    _final: dict[str, str] | None = None
    # How much of the answer and the thinking the rounds recorded so far cover: what streamed
    # past it is the round the model is writing now, which no record holds until it ends.
    _said_mark: tuple[int, int] = (0, 0)
    # The last recorded call's real (input, output) tokens, when the engine reported them.
    _usage: tuple[int, int] | None = None
    _recording: bool = False
    _resulted: set[str] = field(default_factory=set)
    # A Coder turn's latest plan (§7's `plan` event), replayed with the snapshot.
    plan: list[dict[str, Any]] | None = None
    # Running lengths of `answer` and `reasoning` for each tool call's offsets: joining the
    # whole text per call is quadratic, and a hostile Coder sandbox picks the call count.
    _lens: dict[str, tuple[int, int, int]] = field(default_factory=dict)
    # Thinking kept per stored Coder child, by (call, child), and children stored this turn.
    _thought: dict[tuple[str, str], int] = field(default_factory=dict)
    _stored_children: int = 0
    # The live context meter as the stream last set it, for a client that attaches mid-turn:
    # the frames before its resume offset are never replayed, so without this its meter sat
    # at 0 until the next step ended (a new chat's first turn, minutes into a slow fetch).
    _meter: dict[str, Any] | None = None
    _meter_slots: SlotUsageTally = field(default_factory=SlotUsageTally)
    # Each running tool's progress as the PWA folds it, by call id, until its result lands.
    _progress: dict[str, dict[str, Any]] = field(default_factory=dict)

    def _length(self, key: str, parts: list[str]) -> int:
        """`len("".join(parts))`, counting only the parts appended since the last ask. A
        list replaced since (`reasoning_reclassify`) is counted afresh."""
        ident, seen, total = self._lens.get(key, (0, 0, 0))
        if ident != id(parts) or len(parts) < seen:
            seen, total = 0, 0
        total += sum(len(p) for p in parts[seen:])
        self._lens[key] = (id(parts), len(parts), total)
        return total

    def feed(self, event: ChatEvent) -> None:
        self._meter_slots.feed(event)
        if isinstance(event, UsageEvent):
            # The turn's first figure is its carried floor, as the PWA's own fold takes it.
            base = event.input_tokens if self._meter is None else self._meter["base"]
            self._meter = {
                "used": event.input_tokens + event.output_tokens,
                "base": base,
                "window": event.context_window,
                **({"slot": event.slot} if event.slot else {}),
            }
            return
        if event.type == "text_delta":
            self.answer.append(event.text)
        elif event.type == "reasoning_delta":
            self.reasoning.append(event.text)
        elif event.type == "reasoning_reclassify":
            # A local (harmony) tool-call round's content streamed live into the answer but was
            # leaked analysis, not the reply — move it from the answer tail into the reasoning
            # trace so the persisted transcript matches the pre-streaming buffered classification
            # (and the grounding corpus never sees it). The event carries this round's exact
            # streamed text, so strip it from the answer's tail and append it to the reasoning.
            joined = "".join(self.answer)
            if joined.endswith(event.text):
                remaining = joined[: len(joined) - len(event.text)]
                self.answer = [remaining] if remaining else []
                self._lens.pop("answer", None)
            self.reasoning.append(event.text)
        elif event.type == "tool_call":
            self._steps[event.id] = {
                "id": event.id,
                "name": event.name,
                "ok": None,
                "sources": [],
                # The length of the answer text streamed BEFORE this call — the point
                # the turn's prose splits around the tool. The PWA uses it to render an
                # image turn as preamble → image → reply, and persisting it replays the
                # same split on reopen.
                "text_offset": self._length("answer", self.answer),
                # The length of the reasoning trace streamed BEFORE this call — the point
                # the tool falls inside the thinking. The PWA interleaves tool calls into
                # the "Thinking" disclosure where they happened (like a sub-agent's trace);
                # persisting it replays the same interleave on reopen.
                "reasoning_offset": self._length("reasoning", self.reasoning),
                # The call's arguments, so an expanded step replays what it ran on
                # reopen — the web tools' url/query especially, which carry no
                # NoteSource to stand in for them. Empty args stay omitted (noise).
                **({"args": event.arguments} if event.arguments else {}),
            }
            self._order.append(event.id)
        elif event.type == "tool_progress":
            self._fold_progress(event)
        elif event.type == "tool_result":
            self._progress.pop(event.tool_call_id, None)
            self._resulted.add(event.tool_call_id)
            step = self._steps.get(event.tool_call_id)
            if step is not None:
                step["ok"] = event.ok
                # How long the handler took. Persisted alongside the result so "which call
                # was the slow one" is answerable from a stored turn, not only from the run
                # total — which is the sum of everything, tools and model time together.
                step["duration_ms"] = event.duration_ms
                # The verbatim result text, so a step's result rung replays on reopen —
                # for a sourceless tool (the web tools) it is the only content shown.
                step["summary"] = event.summary
                step["sources"] = [s.model_dump() for s in event.sources]
                # Staged-proposal and resolved-entity chips, so the bubble replays in
                # full on reopen (not just sources).
                if event.proposal is not None:
                    step["proposal"] = event.proposal.model_dump()
                if event.entities:
                    step["entities"] = [e.model_dump() for e in event.entities]
                # The rows a write tool wrote. Persisted like the chips above so the
                # D3 chip replays on reopen — and read back by the note conversation's
                # ledger, which is where constraint 6's `touched` set comes from.
                if event.facts:
                    step["facts"] = [f.model_dump() for f in event.facts]
                # D3's `truncated`: the call took only a prefix of its batch. Persisted
                # beside the writes because the rung's wording turns on it — a clamped
                # batch shown as a whole one is the same false report on reopen as live.
                if event.truncated:
                    step["truncated"] = True
                # The row's one-line answer. Persisted so a reopened turn's Worked strip
                # still says what came back — a ledger that only exists live is a ledger
                # you cannot go back and check, which is the whole point of having one.
                if event.result_brief:
                    step["result_brief"] = event.result_brief
                if event.failed:
                    step["failed"] = True
                # Web citation sources (jerv) — persisted so the favicon chips and
                # their [^n] targets replay on reopen.
                if event.web_sources:
                    step["web_sources"] = [s.model_dump() for s in event.web_sources]
                # The arguments the TOOL recorded, replacing the ones the model sent.
                # `ask_owner` mints its question ids server-side and keeps them on the
                # ledger; the step is what the PWA's question block is built from, so
                # without this the block offers positional ids the ledger never held and
                # `clarify._pair` drops every answer posted against them. Set only by a
                # tool that mints something — every other step keeps the model's own args.
                if event.args:
                    step["args"] = event.args
        elif event.type == "tool_call_patch":
            # A Coder tool row relabeled in place (§7): the stored step takes the new label.
            step = self._steps.get(event.id)
            if step is not None:
                if event.name is not None:
                    step["name"] = event.name
                if event.arguments:
                    step["args"] = event.arguments
        elif event.type == "plan":
            self.plan = [e.model_dump() for e in event.entries]
        elif event.type == "tool_view":
            # The rich view (e.g. a list_card) rides its tool step so the bubble's
            # tool-result views replay on reopen.
            step = self._steps.get(event.tool_call_id)
            if step is not None:
                view = event.view.model_dump()
                if view.get("view") == "diff":
                    # A Coder edit can change several files, one diff each: keep them all,
                    # a later diff of a path replacing the earlier (the live reducer's shape).
                    path = view["data"].get("path")
                    kept = [d for d in step.get("diffs", []) if d["data"].get("path") != path]
                    step["diffs"] = [*kept, view]
                else:
                    step["view"] = view
        elif event.type == "owner_note_read":
            # The owner's mid-turn messages stay on the step whose result jerv read them on,
            # so a reopened chat shows each where it landed.
            step = self._steps.get(event.tool_call_id)
            if step is not None:
                step.setdefault("owner_notes", []).extend(
                    n.model_dump(exclude_none=True) for n in event.notes
                )
        elif event.type in SUBAGENT_EVENTS:
            self._subagent(event)
        elif event.type == "done":
            self.stop_reason = event.stop_reason
            self.done = True

    def _subagent(self, event: ChatEvent) -> None:
        """A Coder `task` call's child, kept on the call's step: jerv's children are sessions
        of their own (their events stay live only), but a Coder child is an OpenCode session
        inside the sandbox, and the stored turn is the only place its work can be read
        again. Bounded per child: its trace's items and thinking, and its answer's tail."""
        tool_call_id = getattr(event, "tool_call_id", "")
        step = self._steps.get(tool_call_id)
        if step is None or not str(step.get("name", "")).startswith(CODER_PREFIX):
            return
        children: list[dict[str, Any]] = step.setdefault("fan", {"children": []})["children"]
        child_id = getattr(event, "child_id", "")
        child = next((c for c in children if c["child_id"] == child_id), None)
        if child is None:
            # The translator already caps children, but the stored turn holds its own bound.
            if len(children) >= STORED_CHILDREN_PER_STEP or (
                self._stored_children >= STORED_CHILDREN
            ):
                return
            self._stored_children += 1
            child = {
                "child_id": child_id,
                "persona": "subagent",
                "label": "subagent",
                "depth": 1,
                "status": "running",
                "step": 0,
                "trace": [],
            }
            children.append(child)
        if event.type == "subagent_spawned":
            child.update(persona=event.persona, label=event.label, depth=event.depth)
        elif event.type == "subagent_progress":
            child["step"] = event.step
        elif event.type == "subagent_delta":
            if event.channel == "answer":
                child["answer"] = (child.get("answer", "") + event.text)[-STORED_ANSWER:]
            else:
                trace = child["trace"]
                key = (tool_call_id, child_id)
                thought = self._thought.get(key, 0) + len(event.text)
                if thought > STORED_THOUGHT:
                    return
                self._thought[key] = thought
                if trace and trace[-1]["kind"] == "reasoning":
                    trace[-1]["text"] += event.text
                elif len(trace) < STORED_TRACE:
                    trace.append({"kind": "reasoning", "text": event.text})
        elif event.type == "subagent_tool":
            if len(child["trace"]) < STORED_TRACE:
                child["trace"].append(
                    {"kind": "tool", "name": event.name, "arg": event.arg, "ok": event.ok}
                )
        elif event.type == "subagent_done":
            child["status"] = "done" if event.ok else "failed"
            # The answer so far stands in for a summary the call never sent, once.
            answer = child.pop("answer", "")
            child["summary"] = event.summary or answer

    @property
    def answer_text(self) -> str:
        return "".join(self.answer)

    @property
    def reasoning_text(self) -> str:
        return "".join(self.reasoning)

    def tool_steps(self) -> list[dict[str, Any]]:
        """The assistant turn's ordered "Worked" steps, ready for the transcript.

        A step still unsettled (`ok is None`) means the turn was cut before the tool
        returned — a Stop, a dropped connection, or a wall-clock timeout interrupted it
        (a clean turn pairs every tool_call with its result, so none are left null).
        Record it as a failed/interrupted step rather than a null the PWA would replay as
        a perpetual in-flight spinner on reopen (e.g. a canceled spawn_subagent fan whose
        result never landed). Idempotent."""
        steps = [self._steps[i] for i in self._order]
        for s in steps:
            if s.get("ok") is None:
                s["ok"] = False
                s.setdefault("summary", INTERRUPTED)
                # A cut call's children were cut with it.
                for child in s.get("fan", {}).get("children", []):
                    if child["status"] == "running":
                        child["status"] = "failed"
        return steps

    def open_round(self, record: RoundRecord) -> None:
        """The loop's `on_calls` sink: the round's calls are about to run. The engine already holds
        them, so a turn cut before `record_round` must still replay every one, or the next
        prompt stops matching what the engine read and the whole chat is read again. The loop
        fills the record's suffixes, pictures and clips in as each call returns."""
        self._count(record)
        self._open = record
        self._said_mark = (len(self.answer_text), len(self.reasoning_text))

    def _count(self, record: RoundRecord) -> None:
        self._recording = True
        if record.input_tokens > 0:
            self._usage = (record.input_tokens, record.output_tokens)

    @staticmethod
    def _round(record: RoundRecord) -> dict[str, Any]:
        said = {"text": record.text, "reasoning": record.reasoning, "model": record.model}
        if not record.calls:
            return said
        # The arguments as the adapter serializes them, kept as a STRING: a JSONB object
        # reorders its keys, and a reordered call is a different prompt.
        calls = [
            {"id": c.id, "name": c.name, "arguments": json.dumps(c.arguments)} for c in record.calls
        ]
        return {**said, "calls": calls}

    def _keep(self, shown: Sequence[LlmImage] | Sequence[LlmVideo]) -> list[dict[str, Any]]:
        """One result's pictures or clips as the wire names them, their bytes set aside. Empty
        when any is text the replay could not re-encode byte for byte: no record, so the next
        turn diverges there once."""
        refs: list[dict[str, Any]] = []
        for item in shown:
            try:
                data = base64.b64decode(item.data, validate=True)
            except ValueError:
                data = b""
            if not data or base64.b64encode(data).decode() != item.data:
                return []
            sha = hashlib.sha256(data).hexdigest()
            self._media_blobs[sha] = data
            ref: dict[str, Any] = {"media_type": item.media_type, "sha": sha}
            if isinstance(item, LlmVideo):
                ref["seconds"] = item.seconds
            refs.append(ref)
        return refs

    def record_round(self, record: RoundRecord) -> None:
        """The loop's `on_round` sink: keep the round as the model was sent it."""
        self._count(record)
        self._open = None
        self._said_mark = (len(self.answer_text), len(self.reasoning_text))
        if not record.calls:
            self._final = self._round(record)
            return
        self._absorb(record)

    def final_text(self) -> str | None:
        """The last round's own words, when it called no tool: the rest of the answer was said
        before an earlier round's calls."""
        return self._final["text"] if self._final is not None else None

    def refill(self, text: str, *, final: str) -> None:
        """The answer rewritten once the turn is over (jerv light's reply fields), and the final
        round's own words with it, so the next turn replays what was filed and said rather than
        the tags, and no earlier round's words twice."""
        self.answer[:] = [text]
        self._lens.pop("answer", None)
        if self._final is not None:
            self._final = {**self._final, "text": final}

    def add_shown_step(
        self, name: str, args: dict[str, Any], *, ok: bool, summary: str, text_offset: int
    ) -> None:
        """A step the chat shows for work the box did on the model's behalf (jerv light's
        reply tags): marked `shown_only`, so no replay hands the model a call it never made."""
        step_id = f"shown_{uuid.uuid4().hex[:12]}"
        self._steps[step_id] = {
            "id": step_id,
            "name": name,
            "ok": ok,
            "sources": [],
            "text_offset": text_offset,
            "reasoning_offset": self._length("reasoning", self.reasoning),
            "summary": summary,
            "shown_only": True,
            **({"args": args} if args else {}),
        }
        self._order.append(step_id)

    def _absorb(self, record: RoundRecord) -> None:
        self._rounds.append(self._round(record))
        self._suffixes.update({k: v for k, v in record.suffixes.items() if v})
        for kept, shown in ((self._images, record.images), (self._videos, record.videos)):
            for call_id, items in shown.items():
                refs = self._keep(items)
                if refs:
                    kept[call_id] = refs

    def tool_media_blobs(self) -> dict[str, bytes]:
        """The bytes of every picture and clip the wire names, by digest, for the blob store."""
        return dict(self._media_blobs)

    @property
    def last_context_used(self) -> int | None:
        """The last recorded round's prompt plus output, as the engine counted them: how full
        the turn got, for a turn that ended without a result to report it."""
        return None if self._usage is None else self._usage[0] + self._usage[1]

    def wire(self, turn_input: dict[str, list[str]] | None = None) -> dict[str, Any] | None:
        """The turn as the model was sent it, for an exact replay on later turns
        (`agent/history_replay.py`): each round's text, thinking, model and calls (arguments
        as serialized), the model-only suffix of any result, the final round, and
        `turn_input` — the turn's own user-side messages (`head` before an image anchor,
        `tail` after it) — and `images` and `videos`, the digests of the pictures and clips each
        result showed the model, stored by the caller from `tool_media_blobs`. A round a Stop
        cut mid-dispatch is the last one, with `cut` naming its calls that never started: they
        have no step, and replay as interrupted. None when a round went unrecorded (a producer
        that reports none): the replay then rebuilds the turn from its prose, as for a turn
        stored before this existed."""
        if self._open is not None:
            self._absorb(self._open)
            self._open = None
        rounds = self._rounds
        recorded = {c["id"] for r in rounds for c in r["calls"]}
        if not self._recording or not self._resulted <= recorded:
            return None
        record: dict[str, Any] = {"v": 1, "rounds": [dict(r) for r in rounds]}
        cut = [c["id"] for c in rounds[-1]["calls"] if c["id"] not in self._steps] if rounds else []
        if cut:
            record["cut"] = cut
        if self._suffixes:
            record["suffixes"] = dict(self._suffixes)
        if self._images:
            record["images"] = {k: [dict(r) for r in v] for k, v in self._images.items()}
        if self._videos:
            record["videos"] = {k: [dict(r) for r in v] for k, v in self._videos.items()}
        if self._final is not None:
            record["final"] = dict(self._final)
        if self._usage is not None:
            # The real size of the turn's last call, which the replay sizes the next prompt by
            # (`history_replay.advance_floor`) instead of a character estimate.
            record["usage"] = {"input": self._usage[0], "output": self._usage[1]}
        if turn_input is not None:
            record["input"] = turn_input
        return record

    def rounds_so_far(self) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """The rounds recorded so far, the one whose calls are running or the one still being
        written included, and the final round once there is one: the wire's shape, read while
        the turn runs (Box vitals' peek).
        Non-mutating, unlike `wire`, which folds the open round in for good."""
        rounds = [dict(r) for r in self._rounds]
        if self._open is not None:
            rounds.append(self._round(self._open))
        elif self._final is None:
            # The round still streaming: no record holds it until its calls are known, so it
            # is what the answer and the thinking hold past the last record.
            text = self.answer_text[self._said_mark[0] :]
            reasoning = self.reasoning_text[self._said_mark[1] :]
            if text or reasoning:
                rounds.append({"text": text, "reasoning": reasoning, "model": ""})
        return rounds, dict(self._final) if self._final is not None else None

    def steps_by_id(self) -> dict[str, dict[str, Any]]:
        """Each tool step as it stands, by call id, shallow-copied for a reader off the loop."""
        return {k: dict(v) for k, v in self._steps.items()}

    def meter_snapshot(self) -> dict[str, Any] | None:
        """The context meter's figure so far in the PWA's `ContextUsage` shape, with every slot
        the turn filled; None before the turn's first usage event."""
        if self._meter is None:
            return None
        return {**self._meter, "slots": {k: dict(v) for k, v in self._meter_slots.slots.items()}}

    def _fold_progress(self, event: ToolProgressEvent) -> None:
        """The same fold as the PWA's (`transcript.ts`): deltas add to what this step has
        shown, and a new step or a restart clears it. Kept as parts, joined only for a
        snapshot, since a long think arrives as tens of thousands of deltas."""
        prev = self._progress.get(event.tool_call_id)
        kept = prev is not None and prev["step"] == event.step and not event.restart
        preview: list[str] = prev["preview"] if kept and prev is not None else []
        reasoning: list[str] = prev["reasoning"] if kept and prev is not None else []
        if event.preview:
            preview = [event.preview]
        elif event.preview_delta:
            preview.append(event.preview_delta)
        if event.reasoning_delta:
            reasoning.append(event.reasoning_delta)
        self._progress[event.tool_call_id] = {
            "step": event.step,
            "total": event.total,
            "label": event.label,
            "phases": list(event.phases) if event.phases else None,
            "preview": preview,
            "reasoning": reasoning,
        }

    def _progress_render(self, call_id: str) -> dict[str, Any] | None:
        kept = self._progress.get(call_id)
        if kept is None:
            return None
        preview = "".join(kept["preview"])
        # The thinking box shows only its stream's end, so the snapshot carries that end: a
        # briefing's whole think can run to megabytes, re-sent on every reattach read.
        reasoning = "".join(kept["reasoning"])[-SNAPSHOT_THOUGHT:]
        return {
            "step": kept["step"],
            "total": kept["total"],
            **({"preview": preview} if preview else {}),
            **({"label": kept["label"]} if kept["label"] else {}),
            **({"phases": kept["phases"]} if kept["phases"] else {}),
            **({"reasoning": reasoning} if reasoning else {}),
        }

    def render_snapshot(self) -> dict[str, Any]:
        """The in-flight assistant turn's render SO FAR, in the transcript's own shape, so a
        reattaching PWA can SEED its bubble from this instead of replaying the whole live
        frame buffer (which evicts a long deep-research fan's early frames — the reason a
        fresh reload landed on a blank chat while the turn ran on).

        Non-mutating, unlike the settle-path `tool_steps`: an unsettled step keeps `ok=None`
        so it replays as a LIVE in-flight step (a running fan, a spinning tool), not a failed
        one — the turn is still going. The step dicts are shallow-copied so serializing the
        snapshot can't disturb the live accumulator the driving task keeps feeding."""
        tools = [
            {**step, "fan": copy.deepcopy(step["fan"])} if "fan" in step else dict(step)
            for step in (self._steps[i] for i in self._order)
        ]
        for step in tools:
            if (progress := self._progress_render(step.get("id", ""))) is not None:
                step["progress"] = progress
        snapshot: dict[str, Any] = {
            "role": "assistant",
            "content": self.answer_text,
            # A Coder fan's lists grow in place as its children work: copied whole.
            "tools": tools,
            "reasoning": self.reasoning_text,
        }
        if self.plan is not None:
            snapshot["plan"] = list(self.plan)
        return snapshot
