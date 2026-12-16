"""Turning a stored conversation into the text the reviewing model reads, in windows that fit.

A turn's stored steps carry each call's verbatim result, and a web page or a mailbox read
can run to tens of thousands of characters, so everything is clipped: the model needs to
see what a call asked for and whether it got something usable, not the page itself. A
conversation still too long for one read (a Coder session, a long jmolt night) is cut on
call boundaries into windows the caller reviews one at a time, carrying a summary forward.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from jbrain.toolreview.rules import RULE_LABELS, Call, Flag, Turn

USER_CHARS: Final = 1_200
ANSWER_CHARS: Final = 800
REASONING_CHARS: Final = 1_200
ARGS_CHARS: Final = 400
RESULT_CHARS: Final = 500
# About 15k tokens of conversation per read: big enough that most conversations are one
# read, small enough that a local prefill stays in seconds and the reply keeps its focus.
WINDOW_CHARS: Final = 60_000


@dataclass(frozen=True)
class StoredTurn:
    """An `app.agent_turns` row, reduced to what the review reads."""

    seq: int
    role: str
    content: str
    tools: Sequence[Mapping[str, Any]]
    reasoning: str
    stop_reason: str | None
    created_at: datetime | None = None


def trim(text: str, limit: int) -> str:
    """Model prose within `limit` characters, cut at a sentence end (else a word) and marked,
    so a long reply still reads as whole sentences rather than stopping mid-word."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    ends = [head.rfind(mark) for mark in (". ", "! ", "? ")]
    cut = max(ends)
    if cut >= limit // 2:
        return head[: cut + 1] + " …"
    space = head.rfind(" ")
    return (head[:space] if space > 0 else head).rstrip(",;:") + " …"


def clip(text: str, limit: int) -> str:
    """Head and tail of `text` within `limit` characters: a failure's cause is often at the end."""
    text = text.strip()
    if len(text) <= limit:
        return text
    head = limit * 2 // 3
    tail = limit - head - 20
    return f"{text[:head]} …[{len(text) - head - tail} chars]… {text[-tail:]}"


def _duration(step: Mapping[str, Any]) -> int | None:
    value = step.get("duration_ms")
    return value if isinstance(value, int) else None


# What a turn with no incoming message is: the server started it (a background job's finished
# result handed back, a plan's next step), and that hand-back is not stored in the transcript.
CONTINUATION: Final = (
    "(no owner message: a server-started continuation, such as a background job's finished "
    "result handed back or a plan's next step; that input is not in this log)"
)
DEFERRED_NOTE: Final = (
    "ENDED: handed off to a background job on purpose (deferred); the job's result comes back "
    "as a later turn, so an empty answer here is expected"
)


def build_turns(rows: Sequence[StoredTurn], first_call: int = 1) -> list[Turn]:
    """Pair each assistant row with the user row before it. Calls are numbered from
    `first_call` so a review of a conversation's later turns keeps its numbering distinct."""
    turns: list[Turn] = []
    pending_user: str | None = None
    n = first_call
    for row in rows:
        if row.role != "assistant":
            pending_user = row.content
            continue
        calls: list[Call] = []
        for step in row.tools:
            if not isinstance(step, Mapping) or not isinstance(step.get("name"), str):
                continue
            calls.append(
                Call(
                    n=n,
                    turn=len(turns) + 1,
                    name=step["name"],
                    args=step.get("args") or {},
                    ok=step.get("ok") is True,
                    summary=str(step.get("summary") or step.get("result_brief") or ""),
                    duration_ms=_duration(step),
                )
            )
            n += 1
        turns.append(
            Turn(
                index=len(turns) + 1,
                seq=row.seq,
                # An assistant row with no user row before it was started by the server.
                user=CONTINUATION if pending_user is None else pending_user,
                answer=row.content,
                reasoning=row.reasoning,
                calls=tuple(calls),
                stop_reason=row.stop_reason,
            )
        )
        pending_user = None
    return turns


def _call_line(call: Call, flags: Sequence[Flag]) -> str:
    args = json.dumps(call.args, ensure_ascii=False, default=str)
    status = "ok" if call.ok else "FAILED"
    took = f", {call.duration_ms / 1000:.1f}s" if call.duration_ms is not None else ""
    line = (
        f"  #{call.n} {call.name}({clip(args, ARGS_CHARS)}) -> {status}{took}: "
        f"{clip(call.summary, RESULT_CHARS) or '(no result text)'}"
    )
    for flag in flags:
        line += f"\n      [rule: {RULE_LABELS.get(flag.code, flag.code)}; {flag.detail}]"
    return line


def turn_blocks(turns: Sequence[Turn], flags: Sequence[Flag]) -> list[str]:
    """One text block per turn header, per call, and per answer, so a window can break
    inside a turn of hundreds of calls rather than only between turns."""
    by_call: dict[int, list[Flag]] = {}
    by_turn: dict[int, list[Flag]] = {}
    for flag in flags:
        if flag.call is not None:
            by_call.setdefault(flag.call, []).append(flag)
        else:
            by_turn.setdefault(flag.turn, []).append(flag)
    blocks: list[str] = []
    for turn in turns:
        head = f"=== Turn {turn.index}\nMESSAGE: {clip(turn.user, USER_CHARS) or '(none)'}"
        if turn.reasoning.strip():
            head += f"\nREASONING (clipped): {clip(turn.reasoning, REASONING_CHARS)}"
        blocks.append(head)
        blocks.extend(_call_line(call, by_call.get(call.n, ())) for call in turn.calls)
        tail = f"ANSWER: {clip(turn.answer, ANSWER_CHARS) or '(empty)'}"
        if turn.stop_reason == "deferred":
            tail += f"\n{DEFERRED_NOTE}"
        for flag in by_turn.get(turn.index, ()):
            tail += f"\n  [rule: {RULE_LABELS.get(flag.code, flag.code)}; {flag.detail}]"
        blocks.append(tail)
    return blocks


def windows(blocks: Sequence[str], limit: int = WINDOW_CHARS) -> list[str]:
    """Pack blocks into windows of at most `limit` characters (a lone oversized block is
    clipped to fit), in order."""
    out: list[str] = []
    current: list[str] = []
    size = 0
    for block in blocks:
        block = block if len(block) <= limit else clip(block, limit)
        if current and size + len(block) + 1 > limit:
            out.append("\n".join(current))
            current, size = [], 0
        current.append(block)
        size += len(block) + 1
    if current:
        out.append("\n".join(current))
    return out
