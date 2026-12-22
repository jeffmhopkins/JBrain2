"""One turn on Box vitals, read like the conversation it was (owner, 2026-12-22: "as if I'm
peering into that conversation session").

A turn's model calls carry its run (`model_calls.turn`), and the transcript keeps what each of
its rounds thought, said and called (`agent_turns.wire`, the replay record), so the peek lays
the two side by side: what was asked, then each round's thinking and tool calls with that
round's call numbers, then the answer. A turn still running is read off its live accumulator
instead, and the call writing now adds its newest words.

Rounds and calls are paired by order. A turn's other calls (looking at an image, naming the
chat) and a round the engine re-asked make that pairing approximate, so the page puts the
numbers beside a round and every call in a list of its own, never one in place of the other.
"""

from __future__ import annotations

import json
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from jbrain import model_calls
from jbrain.db.session import SessionContext, scoped_session

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.transcript_accumulator import TranscriptAccumulator

# What one peek carries of each part: a sheet on a phone, not the transcript.
_ASKED_MAX = 2000
_THOUGHT_MAX = 4000
_SAID_MAX = 4000
_RESULT_MAX = 300
_ARG_MAX = 120


def _clip(value: str, limit: int) -> str:
    value = value.strip()
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _arg(args: Any) -> str:
    """The one argument that says what a call was about: its first short string."""
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            return _clip(args, _ARG_MAX)
    if isinstance(args, dict):
        for value in args.values():
            if isinstance(value, str) and value.strip():
                return _clip(value, _ARG_MAX)
    return ""


def _tool(call: dict[str, Any], step: dict[str, Any] | None) -> dict[str, Any]:
    step = step or {}
    result = step.get("result_brief") or step.get("summary") or ""
    return {
        "name": str(step.get("name") or call.get("name") or ""),
        "arg": _arg(step.get("args", call.get("arguments"))),
        "result": _clip(str(result), _RESULT_MAX),
        "ok": step.get("ok"),
        "ms": step.get("duration_ms"),
    }


def _said(record: dict[str, Any]) -> dict[str, str]:
    return {
        "reasoning": _clip(str(record.get("reasoning") or ""), _THOUGHT_MAX),
        "text": _clip(str(record.get("text") or ""), _SAID_MAX),
    }


def _from_rounds(
    rounds: list[dict[str, Any]], final: dict[str, Any] | None, steps: dict[str, dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    out = [
        {**_said(r), "tools": [_tool(c, steps.get(str(c.get("id")))) for c in r.get("calls", ())]}
        for r in rounds
    ]
    return out, _said(final) if final is not None else None


def _from_prose(
    reasoning: str, content: str, tools: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """A turn stored without its replay record: one block of thinking and every step, then
    the answer. The rounds are unknown, so none is invented."""
    rounds = []
    if reasoning.strip() or tools:
        rounds.append(
            {
                "reasoning": _clip(reasoning, _THOUGHT_MAX),
                "text": "",
                "tools": [_tool({}, step) for step in tools],
            }
        )
    return rounds, {"reasoning": "", "text": _clip(content, _SAID_MAX)} if content else None


def from_live(acc: TranscriptAccumulator) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    rounds, final = acc.rounds_so_far()
    return _from_rounds(rounds, final, acc.steps_by_id())


def from_stored(rows: list[Any]) -> tuple[str, list[dict[str, Any]], dict[str, str] | None]:
    """A settled turn from its transcript rows (role, content, reasoning, tools, wire): what
    was asked, its rounds from the replay record (or its prose, without one), the answer."""
    asked = ""
    rounds: list[dict[str, Any]] = []
    answer: dict[str, str] | None = None
    for row in rows:
        if row.role == "user" and not asked:
            asked = row.content or ""
        elif row.role == "assistant":
            steps = {str(s.get("id")): s for s in row.tools or () if isinstance(s, dict)}
            wire = row.wire if isinstance(row.wire, dict) else None
            if wire is not None and isinstance(wire.get("rounds"), list):
                rounds, answer = _from_rounds(wire["rounds"], wire.get("final"), steps)
                if answer is None and row.content:
                    answer = {"reasoning": "", "text": _clip(row.content, _SAID_MAX)}
            else:
                rounds, answer = _from_prose(row.reasoning or "", row.content or "", row.tools)
    return asked, rounds, answer


async def peek(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    turn: str,
    *,
    live_acc: TranscriptAccumulator | None = None,
    live_question: str = "",
) -> dict[str, Any] | None:
    """The turn `turn` names, or None when no call of it is on record."""
    async with scoped_session(maker, ctx) as session:
        calls = (
            await session.execute(
                text(
                    f"""
                    {model_calls.ROW_SELECT}
                    FROM app.model_calls m
                    LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
                    WHERE m.turn = :turn
                    ORDER BY m.started_at
                    """  # noqa: S608 - a fixed SQL fragment, every value is bound
                ),
                {"turn": turn},
            )
        ).all()
        stored: list[Any] = []
        try:
            run_id = uuid.UUID(turn)
        except ValueError:
            run_id = None
        if run_id is not None and live_acc is None:
            stored = list(
                (
                    await session.execute(
                        text(
                            "SELECT role, content, reasoning, tools, wire FROM app.agent_turns"
                            " WHERE run_id = :run ORDER BY seq"
                        ),
                        {"run": run_id},
                    )
                ).all()
            )
    if not calls:
        return None
    rows = [model_calls.call_out(r) for r in calls]
    first = rows[0]
    running = any(r["ended_ms"] is None for r in rows)
    asked = live_question
    rounds: list[dict[str, Any]] = []
    answer: dict[str, str] | None = None
    source = "calls"
    if live_acc is not None:
        rounds, answer = from_live(live_acc)
        source = "live"
    elif stored:
        said, rounds, answer = from_stored(stored)
        asked = asked or said
        source = "saved"
    writing = next((r["live_text"] for r in reversed(rows) if r["live_text"]), None)
    return {
        "turn": turn,
        "running": running,
        "activity": first["activity"],
        "kind": first["kind"],
        "subject": first["subject"],
        "ref": first["ref"],
        "via": first["via"],
        "label": first["label"],
        "asked": _clip(asked or first["preview"], _ASKED_MAX),
        "rounds": rounds,
        "answer": answer,
        "writing": writing,
        "source": source,
        "calls": rows,
    }
