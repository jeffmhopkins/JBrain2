"""ACP `session/update`s into the chat events the PWA renders (CODER_SESSIONS_PLAN §7): a
security path, held to 100% coverage.

Everything here came out of the sandbox, so it is data: each update is checked field by
field before anything is built from it, strings are cut to bounded lengths, unknown update
kinds are logged and skipped (never forwarded raw), and a diff or terminal output is cut
down in translation rather than refused: a diff to its changed hunks (at most 256 KiB),
computed off the event loop under a time budget and only when each side is under 1 MiB
(a larger edit says how many lines changed and that it is too large to show); terminal and
text output to its last 64 KiB. The translated size of a turn is counted here, and past its
cap (8 MiB) the turn is cut (`TurnCapExceeded`).
"""

from __future__ import annotations

import asyncio
import difflib
import logging
from collections import Counter
from typing import Any, Final

from jbrain.agent.contracts import (
    ChatEvent,
    PlanEntry,
    PlanEvent,
    ReasoningDelta,
    TextDelta,
    ToolCallEvent,
    ToolCallPatchEvent,
    ToolResultEvent,
    ToolViewEvent,
    ViewPayload,
)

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
DIFF_CAP: Final = 256 * 1024
DIFF_SIDE_CAP: Final = 1024 * 1024
DIFF_BUDGET_S: Final = 2.0
OUTPUT_TAIL: Final = 64 * 1024
TRANSLATED_CAP: Final = 8 * 1024 * 1024
MAX_TITLE: Final = 300
MAX_PATH: Final = 1024
MAX_LOCATIONS: Final = 20
MAX_ID: Final = 200
MAX_PLAN_ENTRIES: Final = 50
MAX_PLAN_TEXT: Final = 2000
_STATUSES: Final = frozenset({"pending", "in_progress", "completed", "failed"})
_PLAN_STATUSES: Final = frozenset({"pending", "in_progress", "completed"})
_PRIORITIES: Final = frozenset({"high", "medium", "low"})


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
    if isinstance(value, str) and 0 < len(value) <= MAX_ID and value.isprintable():
        return value
    return None


def changed_lines(old: str, new: str) -> int:
    """How many lines differ, counted as multisets: cheap, and right for the note a
    too-large diff gets."""
    a, b = Counter(old.splitlines()), Counter(new.splitlines())
    return sum(((a - b) + (b - a)).values())


def unified(path: str, old: str, new: str) -> dict[str, Any]:
    """The changed hunks of one edit, capped; runs in a worker thread."""
    lines = list(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=path,
            tofile=path,
            n=3,
        )
    )
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    text = "".join(lines)
    truncated = len(text) > DIFF_CAP
    return {
        "path": path,
        "diff": text[:DIFF_CAP],
        "added": added,
        "removed": removed,
        "truncated": truncated,
    }


async def diff_payload(path: str, old: str, new: str, budget_s: float = DIFF_BUDGET_S) -> dict:
    """A diff view's data: the hunks when both sides are small enough and the diff comes
    back inside its budget, else how many lines changed and that it is too large."""
    if len(old) < DIFF_SIDE_CAP and len(new) < DIFF_SIDE_CAP:
        try:
            return await asyncio.wait_for(asyncio.to_thread(unified, path, old, new), budget_s)
        except TimeoutError:
            pass
    n = await asyncio.to_thread(changed_lines, old, new)
    return {"path": path, "too_large": True, "note": f"{n} lines changed, too large to show"}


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

    def _charge(self, events: list[ChatEvent]) -> list[ChatEvent]:
        self.size += sum(len(e.model_dump_json()) for e in events)
        if self.size > self.cap:
            raise TurnCapExceeded
        return events

    async def feed(self, update: object) -> list[ChatEvent]:
        """The chat events for one `session/update`'s `update` object."""
        if not isinstance(update, dict):
            self.skipped["malformed"] += 1
            return []
        kind = update.get("sessionUpdate")
        if kind == "agent_message_chunk":
            text = _content_text(update.get("content"))
            return self._charge([TextDelta(text=text)]) if text else []
        if kind == "agent_thought_chunk":
            text = _content_text(update.get("content"))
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
        name, args, _ = self._label(update, None)
        self.calls[call_id] = (name, args)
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

    async def _settle(self, call_id: str, update: dict[str, Any]) -> list[ChatEvent]:
        """The diff views and the result an update carries."""
        events: list[ChatEvent] = []
        texts: list[str] = []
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
                data = await diff_payload(path, old or "", new, self.diff_budget_s)
                events.append(
                    ToolViewEvent(tool_call_id=call_id, view=ViewPayload(view="diff", data=data))
                )
            elif block.get("type") == "content":
                texts.append(_content_text(block.get("content")))
            elif block.get("type") == "terminal":
                texts.append("(terminal output)")
        status = update.get("status")
        if status in ("completed", "failed") and call_id not in self.resulted:
            self.resulted.add(call_id)
            summary = tail("\n".join(t for t in texts if t))
            events.append(
                ToolResultEvent(tool_call_id=call_id, ok=status == "completed", summary=summary)
            )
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
        return [
            ToolResultEvent(tool_call_id=c, ok=False, summary="(interrupted)") for c in open_ids
        ]
