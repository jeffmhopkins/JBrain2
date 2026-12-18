"""The rule pass: what the stored tool steps alone show went wrong, before any model reads them.

Every flag here is a fact about the record (this call failed, this call repeated that one
exactly), never a judgment, so the pass is exact and free. The model then reads the
conversation with these flags printed beside the calls they name, and confirms or dismisses
them while it looks for what no rule can see: a call that worked but was the wrong tool.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final

# A run that ended on one of these stopped on a guardrail, not on an answer.
LIMIT_STOPS: Final = frozenset({"max_steps", "too_many_errors", "budget"})
# Three failures in a row is a model pushing on a closed door, not one bad call.
ERROR_STREAK: Final = 3
# One tool this many times in a single turn is a loop or a sweep worth a look.
BURST_CALLS: Final = 8
# A call this slow cost the owner minutes, whatever it returned.
SLOW_MS: Final = 120_000
# The loop's own refusal of a tool the model was never offered (agent/loop.py `_dispatch`).
REFUSED_PREFIX: Final = "tool not available:"

RULE_LABELS: Final[dict[str, str]] = {
    "failed": "call failed",
    "refused_tool": "called a tool it was not offered",
    "retry_unchanged": "retried a failed call with the same arguments",
    "duplicate": "repeated an earlier call exactly",
    "error_streak": f"{ERROR_STREAK}+ failed calls in a row",
    "burst": f"one tool called {BURST_CALLS}+ times in a turn",
    "slow": "call took over two minutes",
    "turn_limit": "turn stopped on a guardrail",
    "no_answer": "turn ended with no answer after its calls",
}


@dataclass(frozen=True)
class Call:
    """One stored tool step, numbered across the whole conversation (`n`, from 1)."""

    n: int
    turn: int
    name: str
    args: Any
    ok: bool
    summary: str
    duration_ms: int | None


@dataclass(frozen=True)
class Turn:
    """One owner (or caller) message and the assistant turn that answered it."""

    index: int
    seq: int
    user: str
    answer: str
    reasoning: str
    calls: tuple[Call, ...]
    stop_reason: str | None


@dataclass(frozen=True)
class Flag:
    """One rule hit. `call` is the conversation-wide call number, or None for a turn-level flag."""

    code: str
    turn: int
    call: int | None
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def args_key(name: str, args: Any) -> str:
    """A call's identity for "the same call again": its tool plus canonical arguments."""
    return name + "\x00" + json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)


def _turn_flags(turn: Turn) -> list[Flag]:
    flags: list[Flag] = []
    seen: dict[str, int] = {}
    failed: dict[str, int] = {}
    streak = 0
    for call in turn.calls:
        key = args_key(call.name, call.args)
        if not call.ok:
            if call.summary.startswith(REFUSED_PREFIX):
                flags.append(Flag("refused_tool", turn.index, call.n, call.name))
            else:
                flags.append(Flag("failed", turn.index, call.n, call.summary[:160]))
        if key in failed:
            flags.append(
                Flag("retry_unchanged", turn.index, call.n, f"same as failed call #{failed[key]}")
            )
        elif key in seen:
            flags.append(Flag("duplicate", turn.index, call.n, f"same as call #{seen[key]}"))
        seen.setdefault(key, call.n)
        if not call.ok:
            failed.setdefault(key, call.n)
            streak += 1
            if streak == ERROR_STREAK:
                flags.append(Flag("error_streak", turn.index, call.n, f"{streak} failures"))
        else:
            streak = 0
        if call.duration_ms is not None and call.duration_ms >= SLOW_MS:
            flags.append(Flag("slow", turn.index, call.n, f"{call.duration_ms // 1000}s"))
    for name, count in Counter(c.name for c in turn.calls).items():
        if count >= BURST_CALLS:
            flags.append(Flag("burst", turn.index, None, f"{name} x{count}"))
    if turn.stop_reason in LIMIT_STOPS:
        flags.append(Flag("turn_limit", turn.index, None, turn.stop_reason or ""))
    # A deferred turn ends on its hand-off to a background job by design.
    if turn.calls and not turn.answer.strip() and turn.stop_reason != "deferred":
        flags.append(Flag("no_answer", turn.index, None, f"{len(turn.calls)} calls"))
    return flags


def rule_flags(turns: Sequence[Turn]) -> list[Flag]:
    """Every rule hit across a conversation, in turn and call order."""
    return [flag for turn in turns for flag in _turn_flags(turn)]
