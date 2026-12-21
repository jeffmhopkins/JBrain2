"""The model's read of one conversation: every window through the local model, findings merged.

The model gets the conversation as text with the rule flags printed in place, plus the
descriptions of the tools it used and the names of the tools it could have used, so "wrong
tool" is a judgment it can actually make. A window's summary rides into the next window's
prompt, so a mistake that only shows across a window boundary (re-reading what an earlier
window already fetched) can still be seen.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import structlog

from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.toolreview.render import trim

log = structlog.get_logger()

TASK: Final = "agent.tool_review"
PROMPT = load_prompt(Path(__file__).parent / "prompts" / "tool_review_judge.prompt")
# A reasoning model's trace plus a findings list for a bad window; a clean one needs little.
# Qwen4's default (high) thinking averages ~7.7k tokens on hard judgments, so 8k could leave
# the findings no room.
MAX_TOKENS: Final = 16_000
# About 180k tokens of one conversation is read; the rest of a stretch that long (a Coder
# session of a thousand calls) is skipped and said so, so one conversation cannot hold the
# scheduled slot all night.
MAX_WINDOWS: Final = 12
CATEGORIES: Final = frozenset(
    PROMPT.output_schema["properties"]["findings"]["items"]["properties"]["category"]["enum"]
    if PROMPT.output_schema
    else ()
)
SEVERITIES: Final = ("low", "medium", "high")
VERDICTS: Final = ("clean", "minor", "problems")
_TEXT_CHARS: Final = 600
# The summary rides into the next window's prompt, so it keeps its own, tighter cap.
_SUMMARY_CHARS: Final = 600


@dataclass(frozen=True)
class Finding:
    call: int
    turn: int
    category: str
    severity: str
    what_happened: str
    should_have: str
    tool: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "call": self.call,
            "turn": self.turn,
            "category": self.category,
            "severity": self.severity,
            "what_happened": self.what_happened,
            "should_have": self.should_have,
            "tool": self.tool,
        }


@dataclass
class Judgment:
    findings: list[Finding] = field(default_factory=list)
    dismissed: set[int] = field(default_factory=set)
    verdict: str = "clean"
    summary: str = ""
    windows: int = 0
    skipped_windows: int = 0


class Stopped(Exception):
    """The night ended or jmolt took the box between two windows: the stretch is left for
    another night, and the attempt does not count."""


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text(value: Any) -> str:
    return trim(str(value or ""), _TEXT_CHARS)


def parse_window(parsed: Any, call_tools: dict[int, str]) -> Judgment:
    """One window's JSON reply as a `Judgment`, dropping anything malformed rather than
    trusting it: a finding must name a known category, and a call number the window holds
    (or 0, a call never made)."""
    out = Judgment(windows=1)
    if not isinstance(parsed, dict):
        raise ValueError("the reply was not a JSON object")
    for raw in _list(parsed.get("findings")):
        if not isinstance(raw, dict):
            continue
        category = raw.get("category")
        call = _int(raw.get("call"))
        turn = _int(raw.get("turn"))
        if category not in CATEGORIES or call is None or turn is None:
            continue
        if call != 0 and call not in call_tools:
            continue
        severity = raw.get("severity") if raw.get("severity") in SEVERITIES else "low"
        out.findings.append(
            Finding(
                call=call,
                turn=turn,
                category=str(category),
                severity=str(severity),
                what_happened=_text(raw.get("what_happened")),
                should_have=_text(raw.get("should_have")),
                tool=call_tools.get(call, ""),
            )
        )
    out.dismissed = {
        n for n in map(_int, _list(parsed.get("dismissed"))) if n is not None and n in call_tools
    }
    verdict = parsed.get("verdict")
    # The findings are what the report counts, so a verdict that contradicts them loses.
    if out.findings and verdict not in ("minor", "problems"):
        verdict = "problems"
    elif not out.findings:
        verdict = "clean"
    out.verdict = str(verdict)
    out.summary = _text(parsed.get("summary"))
    return out


def merge(parts: Sequence[Judgment]) -> Judgment:
    """The windows of one conversation as one judgment: every finding, the worst verdict."""
    merged = Judgment()
    for part in parts:
        merged.findings.extend(part.findings)
        merged.dismissed |= part.dismissed
        merged.windows += part.windows
        if VERDICTS.index(part.verdict) > VERDICTS.index(merged.verdict):
            merged.verdict = part.verdict
    merged.summary = " ".join(p.summary for p in parts if p.summary)[:_SUMMARY_CHARS]
    return merged


def _carry(window: int, total: int, skipped: int) -> str:
    if total <= 1:
        return ""
    carry = f"This is part {window} of {total} of a long conversation."
    if skipped:
        carry += f" A further {skipped} parts are not reviewed."
    return carry


def _user_text(context: str, summary: str, window: str) -> str:
    # The title and the earlier summary came from model output over untrusted content, so
    # they ride in the data, never in the instructions.
    text = f"ABOUT THIS CONVERSATION\n{context}"
    if summary:
        text += f"\nEarlier parts, as the previous reviewer summarized them: {summary}"
    return f"{text}\n\nCONVERSATION\n{window}"


async def judge(
    router: LlmRouter,
    *,
    context: str,
    windows: Sequence[str],
    call_tools: dict[int, str],
    should_stop: Callable[[], Awaitable[bool]] | None = None,
) -> Judgment:
    """Review a conversation's windows in order, at most `MAX_WINDOWS`. Raises `Stopped` when
    `should_stop` says so before a window, and any other error when a window gets no usable
    reply, so the caller records the conversation as failed and retries it another night
    instead of storing a partial review as a clean one. Every call is local-only: the router
    refuses, rather than sends, if the route has left the box since the caller checked it."""
    read = list(windows[:MAX_WINDOWS])
    skipped = len(windows) - len(read)
    parts: list[Judgment] = []
    summary = ""
    for i, window in enumerate(read, start=1):
        if should_stop is not None and await should_stop():
            raise Stopped
        result = await router.complete(
            TASK,
            system=PROMPT.render(carry=_carry(i, len(read), skipped)),
            user_text=_user_text(context, summary, window),
            json_schema=PROMPT.output_schema,
            max_tokens=MAX_TOKENS,
            local_only=True,
        )
        part = parse_window(result.parsed, call_tools)
        parts.append(part)
        summary = part.summary or summary
    merged = merge(parts)
    merged.skipped_windows = skipped
    return merged
