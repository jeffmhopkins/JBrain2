"""ACP `session/update`s into the chat events the PWA renders (CODER_SESSIONS_PLAN §7): a
security path, held to 100% coverage.

Everything here came out of the sandbox, so it is data: each update is checked field by
field before anything is built from it, strings are cut to bounded lengths, unknown update
kinds are logged and skipped (never forwarded raw), and a diff or terminal output is cut
down in translation rather than refused: a diff to its changed hunks (at most 256 KiB),
computed only when each side is under 1 MiB, in a child process (`diff_worker`) that is
killed at its budget (a thread could not be: `difflib` has crafted inputs that run for
minutes), at most `DIFF_PROCS` at once across the api, `DIFFS_PER_UPDATE` per update and
`DIFFS_PER_TURN` per turn. Any other edit, and one whose diff is refused or runs out of
time, says how many lines changed (counted inline, and only when both sides together are under
32 KiB) and that it is too large to show; terminal and text output to its last 64 KiB.
The translated size of a turn is counted here, and past its cap (8 MiB) the turn is cut
(`TurnCapExceeded`).

The relay's `_jbrain/subagent` notifications (a `task` call's child session, which OpenCode's
ACP never forwards) become the sub-agent fan's events (`feed_subagent`): only under a call
this turn announced, for at most `MAX_SUBAGENTS` children, and settled with that call.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections import Counter
from typing import Any, Final, Literal

from jbrain.agent.contracts import (
    ChatEvent,
    PlanEntry,
    PlanEvent,
    ReasoningDelta,
    SubagentDeltaEvent,
    SubagentDoneEvent,
    SubagentProgressEvent,
    SubagentSpawnedEvent,
    SubagentToolEvent,
    TextDelta,
    ToolCallEvent,
    ToolCallPatchEvent,
    ToolResultEvent,
    ToolViewEvent,
    ViewPayload,
)
from jbrain.coder import diff_worker
from jbrain.coder.ask import VIEW as ASK_VIEW
from jbrain.coder.ask import AskError, parse_ask
from jbrain.coder.diff_worker import DIFF_CAP

log = logging.getLogger(__name__)

KINDS: Final = frozenset(
    {
        "read",
        "edit",
        "delete",
        "move",
        "search",
        "execute",
        "think",
        "fetch",
        "switch_mode",
        "other",
    }
)
# Updates that carry nothing to show: consumed and logged at debug.
CONSUMED: Final = frozenset(
    {
        "user_message_chunk",
        "available_commands_update",
        "current_mode_update",
        "config_option_update",
        "session_info_update",
        "usage_update",
    }
)
# The child's script: a path, run with `-I`, so nothing on PYTHONPATH or in the working
# directory is imported in its place.
WORKER: Final = diff_worker.__file__
DIFF_SIDE_CAP: Final = 1024 * 1024
DIFF_BUDGET_S: Final = 2.0
DIFF_PROCS: Final = 4
DIFFS_PER_UPDATE: Final = 8
DIFFS_PER_TURN: Final = 200
OUTPUT_TAIL: Final = 64 * 1024
# Each streamed token is its own event, envelope and all: room for an hour's turn.
TRANSLATED_CAP: Final = 32 * 1024 * 1024
# The byte caps bound a token flood, not a call flood: every call costs the api and the
# owner's chat far more than its bytes (a step held all turn, a row in the Worked list).
MAX_CALLS_PER_TURN: Final = 5_000
MAX_TITLE: Final = 300
MAX_PATH: Final = 1024
MAX_LOCATIONS: Final = 20
MAX_ID: Final = 200
MAX_PLAN_ENTRIES: Final = 50
MAX_PLAN_TEXT: Final = 2000
_STATUSES: Final = frozenset({"pending", "in_progress", "completed", "failed"})
_PLAN_STATUSES: Final = frozenset({"pending", "in_progress", "completed"})
_PRIORITIES: Final = frozenset({"high", "medium", "low"})
# OpenCode's own tool names, as the first title of a call (before its input names a file):
# its ACP sends no `plan` update and no diff for a whole-file `write`, so the translator reads
# both from those tools' own input instead.
TODO_TOOL: Final = "todowrite"
WRITE_TOOL: Final = "write"
# The jbrain MCP server's question for the owner, as OpenCode names an MCP tool
# (`<server>_<tool>`): its checked input becomes the ask card once the call completes.
ASK_TOOL: Final = "jbrain_ask"
# OpenCode's context compaction, shown as one row (the frontend's `coder.compact` label)
# whose result is the summary, rather than as the reply it would otherwise stream as. Its id
# prefix is refused on an ACP call (`_tool_id`), so a sandbox's own call cannot take it.
COMPACT_TOOL: Final = "coder.compact"
COMPACT_ID: Final = "jbrain-compaction-"
# How many open calls' inputs are kept at once (a write's up to the 1 MiB side cap each).
MAX_KEPT_INPUTS: Final = 8
# A `task` call's child sessions, as the relay's subagent tap forwards them: at most this
# many a turn, nested at most this deep, each keeping the tail of its answer for the row it
# settles into.
MAX_SUBAGENTS: Final = 64
MAX_SUBAGENT_DEPTH: Final = 4
MAX_PERSONA: Final = 40
SUBAGENT_ANSWER_TAIL: Final = 16 * 1024
SUBAGENT_PERSONA: Final = "subagent"
# OpenCode's ACP names a `task` call's kind `think`. Its `tool_call` is sent as the call's
# input starts, well before the child session exists, so a child's start always finds it.
TASK_CALL: Final = "coder.think"
# A child step's row word, by its ACP kind (the fan shows the kind, then what it touched).
SUBAGENT_STEP: Final = {
    "read": "read",
    "edit": "edit",
    "delete": "delete",
    "move": "move",
    "search": "search",
    "execute": "run",
    "think": "task",
    "fetch": "fetch",
    "switch_mode": "mode",
    "other": "tool",
}


class TurnCapExceeded(Exception):
    """The turn's translated output passed its cap; the runner cancels and truncates."""


def _text(value: object, cap: int) -> str:
    return value[:cap] if isinstance(value, str) else ""


def tail(text: str, cap: int = OUTPUT_TAIL) -> str:
    """The last `cap` characters, marked as cut when anything was dropped."""
    return text if len(text) <= cap else "…" + text[-cap:]


def _content_text(block: object) -> str:
    """The text of an ACP content block (`{type: text, text}`), else ""."""
    if isinstance(block, dict) and block.get("type") == "text":
        return _text(block.get("text"), TRANSLATED_CAP)
    return ""


def _locations(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    paths = []
    for loc in value[:MAX_LOCATIONS]:
        path = loc.get("path") if isinstance(loc, dict) else None
        if isinstance(path, str) and path:
            paths.append(path[:MAX_PATH])
    return paths


def _tool_id(value: object) -> str | None:
    if (
        isinstance(value, str)
        and 0 < len(value) <= MAX_ID
        and value.isprintable()
        and not value.startswith(COMPACT_ID)
    ):
        return value
    return None


def _exit_code(update: dict[str, Any]) -> int | None:
    """A command's exit status, from OpenCode's `rawOutput.metadata.exit`. ACP says only that
    the call ran (`completed`), so a command that failed would otherwise read as ok."""
    raw = update.get("rawOutput")
    meta = raw.get("metadata") if isinstance(raw, dict) else None
    code = meta.get("exit") if isinstance(meta, dict) else None
    return code if isinstance(code, int) and not isinstance(code, bool) else None


def changed_lines(old: str, new: str) -> int:
    """How many lines differ, counted as multisets: cheap, and right for the note a
    too-large diff gets."""
    a, b = Counter(old.splitlines()), Counter(new.splitlines())
    return sum(((a - b) + (b - a)).values())


class _Procs:
    """Diff processes running now, across the api: past `DIFF_PROCS` an edit is not diffed."""

    running = 0


# Counted on the event loop, so only for small edits: a frame full of blocks under this
# costs well under a second in all, where 1 MB sides took ~0.6 s each (review, C3).
COUNT_INLINE_CAP: Final = 32 * 1024


def too_large(path: str, old: str, new: str) -> dict[str, Any]:
    """The note for an edit not diffed: its changed-line count when both sides together are
    small enough to count inline, else only that it is too large."""
    if len(old) + len(new) <= COUNT_INLINE_CAP:
        note = f"{changed_lines(old, new)} lines changed, too large to show"
    else:
        note = "too large to show"
    return {"path": path, "too_large": True, "note": note}


def _diff_shape(data: object) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("diff"), str)
        and len(data["diff"]) <= DIFF_CAP
        and all(isinstance(data.get(k), int) for k in ("added", "removed"))
        and isinstance(data.get("truncated"), bool)
    )


async def _run_worker(path: str, old: str, new: str, budget_s: float) -> dict[str, Any] | None:
    """The hunks from a child process, or None when it failed or ran out of time (and was
    killed)."""
    request = json.dumps({"path": path, "old": old, "new": new}).encode()
    _Procs.running += 1
    try:
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            WORKER,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(request), budget_s)
        except TimeoutError:
            log.warning("coder.diff_over_budget path=%s", path[:200])
            return None
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    except OSError:
        log.warning("coder.diff_worker_failed path=%s", path[:200], exc_info=True)
        return None
    finally:
        _Procs.running -= 1
    try:
        data = json.loads(out)
    except ValueError:
        data = None
    if proc.returncode != 0 or not isinstance(data, dict) or not _diff_shape(data):
        log.warning("coder.diff_worker_bad_answer path=%s rc=%s", path[:200], proc.returncode)
        return None
    data["path"] = path
    return data


async def diff_payload(path: str, old: str, new: str, budget_s: float = DIFF_BUDGET_S) -> dict:
    """A diff view's data: the hunks when both sides are small enough, a process is free and
    the diff comes back inside its budget, else the too-large note."""
    if len(old) < DIFF_SIDE_CAP and len(new) < DIFF_SIDE_CAP and _Procs.running < DIFF_PROCS:
        data = await _run_worker(path, old, new, budget_s)
        if data is not None:
            return data
    return too_large(path, old, new)


class Translator:
    """One turn's translation state: the tool calls seen, those already resulted, and the
    translated byte count."""

    def __init__(self, *, cap: int = TRANSLATED_CAP, diff_budget_s: float = DIFF_BUDGET_S):
        self.cap = cap
        self.diff_budget_s = diff_budget_s
        self.size = 0
        self.calls: dict[str, tuple[str, dict[str, Any]]] = {}
        self.resulted: set[str] = set()
        self.skipped: Counter[str] = Counter()
        self.diffs = 0
        # A call's OpenCode tool, when it is one read here (`TODO_TOOL`, `WRITE_TOOL`, `ASK_TOOL`).
        self.tools: dict[str, str] = {}
        # What a call's latest `rawInput` said, of the fields read here, until it settles.
        self.inputs: dict[str, dict[str, Any]] = {}
        # Ask calls whose written input failed the check, so each counts once.
        self.bad_asks: set[str] = set()
        # Calls that already showed a diff, in any update.
        self.diffed: set[str] = set()
        # The answer so far ends how (its last two characters), and whether a tool was
        # called since: see `_text_delta`.
        self.text_end = ""
        self.tool_since_text = False
        # The open compaction row, and the summary streamed into it so far (its tail).
        self.compact_id: str | None = None
        self.summary = ""
        self.compactions = 0
        # A subagent child -> the task call it answers; its steps so far, its answer's
        # tail, and the children already settled.
        self.children: dict[str, str] = {}
        self.child_steps: Counter[str] = Counter()
        self.child_answers: dict[str, str] = {}
        self.children_done: set[str] = set()

    def _charge(self, events: list[ChatEvent]) -> list[ChatEvent]:
        self.size += sum(len(e.model_dump_json()) for e in events)
        if self.size > self.cap:
            raise TurnCapExceeded
        return events

    def _swallow(self, text: str) -> None:
        """Folded text still counts toward the turn's cap: a sandbox that fakes a
        compaction and streams on must be cut as one that streams prose is."""
        self.size += len(text)
        if self.size > self.cap:
            raise TurnCapExceeded

    async def feed(self, update: object) -> list[ChatEvent]:
        """The chat events for one `session/update`'s `update` object."""
        if not isinstance(update, dict):
            self.skipped["malformed"] += 1
            return []
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            text = _content_text(update.get("content"))
            if self.compact_id is not None:
                self._swallow(text)
                # One past the cap, so `end_compaction`'s `tail` still sees a cut.
                self.summary = (self.summary + text)[-(OUTPUT_TAIL + 1) :]
                return []
            return self._charge([self._text_delta(text)]) if text else []
        if kind == "agent_thought_chunk":
            text = _content_text(update.get("content"))
            if self.compact_id is not None:
                self._swallow(text)
                return []
            return self._charge([ReasoningDelta(text=text)]) if text else []
        if kind == "tool_call":
            return self._charge(await self._tool_call(update))
        if kind == "tool_call_update":
            return self._charge(await self._tool_update(update))
        if kind == "plan":
            return self._charge(self._plan(update))
        if isinstance(kind, str) and kind in CONSUMED:
            log.debug("coder.acp_consumed kind=%s", kind)
            return []
        label = kind[:40] if isinstance(kind, str) else "malformed"
        self.skipped[label] += 1
        log.info("coder.acp_unknown_update kind=%s", label)
        return []

    def step(self, *, compaction: bool) -> list[ChatEvent]:
        """The session's model began answering another of its main completions (the
        runner's `count_completion`). Its prose starts a new paragraph, as after a tool:
        each step's narration otherwise ran on into the last one's. A compaction step opens
        the summary row; the next step of any other kind closes it."""
        self.tool_since_text = True
        if self.compact_id is not None and not compaction:
            return [self.end_compaction()]
        if not compaction or self.compact_id is not None:
            return []
        if len(self.calls) >= MAX_CALLS_PER_TURN:
            raise TurnCapExceeded
        self.compactions += 1
        call_id = f"{COMPACT_ID}{self.compactions}"
        opened = self._charge([ToolCallEvent(id=call_id, name=COMPACT_TOOL, arguments={})])
        self.compact_id, self.summary = call_id, ""
        self.calls[call_id] = (COMPACT_TOOL, {"title": "", "locations": []})
        return opened

    def end_compaction(self) -> ToolResultEvent:
        assert self.compact_id is not None
        call_id, self.compact_id = self.compact_id, None
        self.resulted.add(call_id)
        summary, self.summary = tail(self.summary.strip()), ""
        return ToolResultEvent(tool_call_id=call_id, ok=True, summary=summary)

    def finish(self) -> list[ChatEvent]:
        """A turn that ended cleanly while compacting: its summary row is done."""
        # Uncharged, like the close in `step`: the text in it was charged as it came, and a
        # raise here would leave the turn's close half done.
        return [self.end_compaction()] if self.compact_id is not None else []

    def feed_subagent(self, params: object) -> list[ChatEvent]:
        """The fan events for one `_jbrain/subagent` notification: a step of a `task`
        call's child session, which OpenCode's ACP never forwards. The relay builds these
        from the agent's event stream, so they are checked like any update: the call must
        be one this turn announced, and the child one it started."""
        if not isinstance(params, dict):
            self.skipped["subagent"] += 1
            return []
        call = _tool_id(params.get("toolCallId"))
        child = _tool_id(params.get("child"))
        update = params.get("update")
        if call is None or child is None or call not in self.calls or not isinstance(update, dict):
            self.skipped["subagent"] += 1
            return []
        kind = update.get("sessionUpdate")
        if kind == "subagent_started":
            return self._charge(self._subagent_started(call, child, update))
        if self.children.get(child) != call or child in self.children_done:
            self.skipped["subagent"] += 1
            return []
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            text = _content_text(update.get("content"))
            if not text:
                return []
            channel: Literal["answer", "reasoning"] = "reasoning"
            if kind == "agent_message_chunk":
                channel = "answer"
                answer = self.child_answers.get(child, "") + text
                self.child_answers[child] = answer[-SUBAGENT_ANSWER_TAIL:]
            event = SubagentDeltaEvent(
                tool_call_id=call, child_id=child, channel=channel, text=text
            )
            return self._charge([event])
        if kind == "tool_call_update" and update.get("status") in ("completed", "failed"):
            step = update.get("kind")
            name = SUBAGENT_STEP.get(step, "tool") if isinstance(step, str) else "tool"
            self.child_steps[child] += 1
            return self._charge(
                [
                    SubagentToolEvent(
                        tool_call_id=call,
                        child_id=child,
                        name=name,
                        arg=_text(update.get("title"), MAX_TITLE),
                        ok=update["status"] == "completed",
                    ),
                    SubagentProgressEvent(
                        tool_call_id=call,
                        child_id=child,
                        phase="working",
                        step=self.child_steps[child],
                    ),
                ]
            )
        self.skipped["subagent"] += 1
        return []

    def _subagent_started(self, call: str, child: str, update: dict[str, Any]) -> list[ChatEvent]:
        if self.children.get(child) == call or call in self.resulted:
            return []
        if self.calls[call][0] != TASK_CALL:
            # Only a `task` call starts a child: a fan never hangs off a command or a read.
            self.skipped["subagent"] += 1
            return []
        if child not in self.children and len(self.children) >= MAX_SUBAGENTS:
            self.skipped["subagents"] += 1
            return []
        depth = update.get("depth")
        if not isinstance(depth, int) or isinstance(depth, bool):
            depth = 1
        # A known child under a new call is a resumed task (`task_id`): OpenCode reuses the
        # child session, and its row starts over under the call that resumed it.
        self.children[child] = call
        self.children_done.discard(child)
        self.child_steps.pop(child, None)
        self.child_answers.pop(child, None)
        persona = _text(update.get("agent"), MAX_PERSONA) or SUBAGENT_PERSONA
        label = _text(update.get("title"), MAX_TITLE) or persona
        return [
            SubagentSpawnedEvent(
                tool_call_id=call,
                child_id=child,
                persona=persona,
                label=label,
                depth=min(max(depth, 1), MAX_SUBAGENT_DEPTH),
            ),
            SubagentProgressEvent(tool_call_id=call, child_id=child, phase="working"),
        ]

    def _children_done(self, call_id: str, ok: bool) -> list[ChatEvent]:
        """Every child of a call that just settled, settled with it: OpenCode's task call
        returns only once its child is done, so the call's end is the child's."""
        events: list[ChatEvent] = []
        for child, call in self.children.items():
            if call != call_id or child in self.children_done:
                continue
            self.children_done.add(child)
            events.append(
                SubagentDoneEvent(
                    tool_call_id=call,
                    child_id=child,
                    ok=ok,
                    stop_reason="done" if ok else "failed",
                    summary=self.child_answers.pop(child, ""),
                )
            )
        return events

    def _text_delta(self, text: str) -> TextDelta:
        """OpenCode streams each stretch of prose between tool calls with no break of its
        own, so the next stretch would run on in the last one's paragraph (or list item),
        and the chat's inline tool marks, which sit at a block's end, would all pile up
        after it. A stretch that follows a tool call starts a new paragraph."""
        if self.tool_since_text and self.text_end:
            trailing = len(self.text_end) - len(self.text_end.rstrip("\n"))
            text = "\n" * (2 - trailing) + text
        self.tool_since_text = False
        self.text_end = (self.text_end + text)[-2:]
        return TextDelta(text=text)

    @staticmethod
    def _label(update: dict[str, Any], fallback: tuple[str, dict[str, Any]] | None):
        kind = update.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            kind = None
        title = update.get("title")
        name = f"coder.{kind}" if kind else (fallback[0] if fallback else "coder.other")
        args = dict(fallback[1]) if fallback else {"title": "", "locations": []}
        if isinstance(title, str):
            args["title"] = title[:MAX_TITLE]
        if "locations" in update:
            args["locations"] = _locations(update.get("locations"))
        return name, args, kind is not None

    async def _tool_call(self, update: dict[str, Any]) -> list[ChatEvent]:
        call_id = _tool_id(update.get("toolCallId"))
        if call_id is None:
            self.skipped["tool_call_id"] += 1
            return []
        if call_id in self.calls:
            # A repeated `tool_call` for an id already shown is an update to it.
            return await self._tool_update(update)
        if len(self.calls) >= MAX_CALLS_PER_TURN:
            raise TurnCapExceeded
        name, args, _ = self._label(update, None)
        self.calls[call_id] = (name, args)
        self.tool_since_text = True
        if update.get("title") in (TODO_TOOL, WRITE_TOOL, ASK_TOOL):
            self.tools[call_id] = update["title"]
        events: list[ChatEvent] = [ToolCallEvent(id=call_id, name=name, arguments=args)]
        return events + await self._settle(call_id, update)

    async def _tool_update(self, update: dict[str, Any]) -> list[ChatEvent]:
        call_id = _tool_id(update.get("toolCallId"))
        if call_id is None:
            self.skipped["tool_call_id"] += 1
            return []
        events: list[ChatEvent] = []
        known = self.calls.get(call_id)
        if known is None:
            # An update for a call never announced: announce it first.
            name, args, _ = self._label(update, None)
            self.calls[call_id] = (name, args)
            events.append(ToolCallEvent(id=call_id, name=name, arguments=args))
        elif any(k in update for k in ("title", "kind", "locations")):
            name, args, kind_known = self._label(update, known)
            if (name, args) != known:
                self.calls[call_id] = (name, args)
                events.append(
                    ToolCallPatchEvent(
                        id=call_id,
                        name=name if kind_known else None,
                        arguments=args if args != known[1] else None,
                    )
                )
        return events + await self._settle(call_id, update)

    def _keep_input(self, call_id: str, update: dict[str, Any]) -> None:
        """The fields of a read-here tool's `rawInput` (model-written: checked, and a write's
        content kept only up to the diff side cap)."""
        tool = self.tools.get(call_id)
        raw = update.get("rawInput")
        if tool is None or not isinstance(raw, dict):
            return
        # An ask is a few KB at most and the agent was told it reached the owner: it always
        # gets its slot.
        if tool != ASK_TOOL and call_id not in self.inputs and len(self.inputs) >= MAX_KEPT_INPUTS:
            self.skipped["kept_inputs"] += 1
            return
        if tool == TODO_TOOL and isinstance(raw.get("todos"), list):
            # Checked and cut now, so what is kept is the plan's own bounded shape.
            self.inputs[call_id] = {"plan": self._plan({"entries": raw["todos"]})}
        elif tool == ASK_TOOL:
            try:
                self.inputs[call_id] = {"ask": parse_ask(raw)}
            except AskError:
                # The first update may carry no input yet; a written one counts once a call.
                if raw and call_id not in self.bad_asks:
                    self.bad_asks.add(call_id)
                    self.skipped["ask"] += 1
        elif tool == WRITE_TOOL and isinstance(raw.get("content"), str):
            body = raw["content"]
            self.inputs[call_id] = {
                "path": _text(raw.get("filePath"), MAX_PATH),
                "content": body[:DIFF_SIDE_CAP],
                "whole": len(body) < DIFF_SIDE_CAP,
            }

    def _todo_plan(self, call_id: str, texts: list[str]) -> list[ChatEvent]:
        """A finished `todowrite` as the plan card: its input's list, else the list it
        answered with (OpenCode echoes it as JSON)."""
        kept = self.inputs.get(call_id, {}).get("plan")
        if kept is not None:
            return kept
        try:
            todos = json.loads("".join(texts)[:OUTPUT_TAIL])
        except (ValueError, RecursionError):
            # A nesting bomb raises RecursionError, not ValueError.
            self.skipped["plan"] += 1
            return []
        if not isinstance(todos, list):
            return []
        return self._plan({"entries": todos})

    async def _write_view(self, call_id: str) -> list[ChatEvent]:
        """A whole-file write as the file it wrote: OpenCode sends no old text for one."""
        kept = self.inputs.get(call_id)
        if kept is None:
            return []
        path, body = kept["path"], kept["content"]
        if kept["whole"] and self.diffs < DIFFS_PER_TURN:
            self.diffs += 1
            data = await diff_payload(path, "", body, self.diff_budget_s)
        else:
            data = too_large(path, "", body)
        return [ToolViewEvent(tool_call_id=call_id, view=ViewPayload(view="diff", data=data))]

    async def _settle(self, call_id: str, update: dict[str, Any]) -> list[ChatEvent]:
        """The diff views and the result an update carries."""
        events: list[ChatEvent] = []
        texts: list[str] = []
        diffed = 0
        self._keep_input(call_id, update)
        content = update.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "diff":
                path = _text(block.get("path"), MAX_PATH)
                old = block.get("oldText")
                new = block.get("newText")
                if not isinstance(new, str) or not (old is None or isinstance(old, str)):
                    self.skipped["diff"] += 1
                    continue
                if diffed < DIFFS_PER_UPDATE and self.diffs < DIFFS_PER_TURN:
                    diffed += 1
                    self.diffs += 1
                    data = await diff_payload(path, old or "", new, self.diff_budget_s)
                else:
                    data = too_large(path, old or "", new)
                self.diffed.add(call_id)
                events.append(
                    ToolViewEvent(tool_call_id=call_id, view=ViewPayload(view="diff", data=data))
                )
            elif block.get("type") == "content":
                texts.append(_content_text(block.get("content")))
            elif block.get("type") == "terminal":
                texts.append("(terminal output)")
        status = update.get("status")
        if status == "completed" and call_id not in self.resulted:
            tool = self.tools.get(call_id)
            if tool == TODO_TOOL:
                events.extend(self._todo_plan(call_id, texts))
            elif tool == WRITE_TOOL and call_id not in self.diffed:
                events.extend(await self._write_view(call_id))
            elif tool == ASK_TOOL and "ask" in self.inputs.get(call_id, {}):
                ask = self.inputs[call_id]["ask"]
                events.append(
                    ToolViewEvent(tool_call_id=call_id, view=ViewPayload(view=ASK_VIEW, data=ask))
                )
        if status in ("completed", "failed") and call_id not in self.resulted:
            self.resulted.add(call_id)
            self.inputs.pop(call_id, None)
            exit_code = _exit_code(update)
            if exit_code:
                texts.append(f"(exit {exit_code})")
            summary = tail("\n".join(t for t in texts if t))
            ok = status == "completed" and not exit_code
            events.extend(self._children_done(call_id, ok))
            events.append(ToolResultEvent(tool_call_id=call_id, ok=ok, summary=summary))
        elif status is not None and status not in _STATUSES:
            self.skipped["status"] += 1
        return events

    def _plan(self, update: dict[str, Any]) -> list[ChatEvent]:
        raw = update.get("entries")
        if not isinstance(raw, list):
            self.skipped["plan"] += 1
            return []
        entries = []
        for item in raw[:MAX_PLAN_ENTRIES]:
            if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                continue
            status = item.get("status")
            priority = item.get("priority")
            entries.append(
                PlanEntry(
                    content=item["content"][:MAX_PLAN_TEXT],
                    status=status if status in _PLAN_STATUSES else "pending",
                    priority=priority if priority in _PRIORITIES else "medium",
                )
            )
        return [PlanEvent(entries=entries)]

    def interrupted(self) -> list[ChatEvent]:
        """Results for every call left open when a turn is cut, so no row spins forever."""
        open_ids = [c for c in self.calls if c not in self.resulted]
        self.resulted.update(open_ids)
        self.inputs.clear()
        events: list[ChatEvent] = []
        for c in open_ids:
            events.extend(self._children_done(c, False))
            events.append(ToolResultEvent(tool_call_id=c, ok=False, summary="(interrupted)"))
        return events
