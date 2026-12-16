"""The model's read of one conversation: every window through the local model, findings merged.

The model gets the conversation as text with the rule flags printed in place, plus the
descriptions of the tools it used and the names of the tools it could have used, so "wrong
tool" is a judgment it can actually make. A window's summary rides into the next window's
prompt, so a mistake that only shows across a window boundary (re-reading what an earlier
window already fetched) can still be seen.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import structlog

from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

TASK: Final = "agent.tool_review"
PROMPT = load_prompt(Path(__file__).parent / "prompts" / "tool_review_judge.prompt")
# A reasoning model's trace plus a findings list for a bad window; a clean one needs little.
MAX_TOKENS: Final = 8_000
CATEGORIES: Final = frozenset(
    PROMPT.output_schema["properties"]["findings"]["items"]["properties"]["category"]["enum"]
    if PROMPT.output_schema
    else ()
)
SEVERITIES: Final = ("low", "medium", "high")
VERDICTS: Final = ("clean", "minor", "problems")
_TEXT_CHARS: Final = 300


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


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())[:_TEXT_CHARS]


def parse_window(parsed: Any, call_tools: dict[int, str]) -> Judgment:
    """One window's JSON reply as a `Judgment`, dropping anything malformed rather than
    trusting it: a finding must name a known category, and a call number the window holds
    (or 0, a call never made)."""
    out = Judgment(windows=1)
    if not isinstance(parsed, dict):
        raise ValueError("the reply was not a JSON object")
    for raw in parsed.get("findings") or ():
        if not isinstance(raw, dict):
            continue
        category = raw.get("category")
        call = raw.get("call")
        turn = raw.get("turn")
        if category not in CATEGORIES or not isinstance(call, int) or not isinstance(turn, int):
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
    out.dismissed = {n for n in parsed.get("dismissed") or () if isinstance(n, int)}
    verdict = parsed.get("verdict")
    out.verdict = verdict if verdict in VERDICTS else ("problems" if out.findings else "clean")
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
    merged.summary = " ".join(p.summary for p in parts if p.summary)[: _TEXT_CHARS * 2]
    return merged


def _carry(context: str, summary: str, window: int, total: int) -> str:
    carry = f"ABOUT THIS CONVERSATION\n{context}"
    if total > 1:
        carry += f"\n\nThis is part {window} of {total} of a long conversation."
    if summary:
        carry += f"\nEarlier parts, as the previous reviewer summarized them: {summary}"
    return carry


async def judge(
    router: LlmRouter,
    *,
    context: str,
    windows: Sequence[str],
    call_tools: dict[int, str],
) -> Judgment:
    """Review a conversation's windows in order. Raises when a window gets no usable reply,
    so the caller records the conversation as failed and retries it another night instead of
    storing a partial review as a clean one."""
    parts: list[Judgment] = []
    summary = ""
    for i, window in enumerate(windows, start=1):
        result = await router.complete(
            TASK,
            system=PROMPT.render(carry=_carry(context, summary, i, len(windows))),
            user_text=f"CONVERSATION\n{window}",
            json_schema=PROMPT.output_schema,
            max_tokens=MAX_TOKENS,
        )
        part = parse_window(result.parsed, call_tools)
        parts.append(part)
        summary = part.summary or summary
    return merge(parts)
