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
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import text

from jbrain import model_calls
from jbrain.agent.reflexion import SENSITIVE_SCOPES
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
        "id": str(call.get("id") or step.get("id") or ""),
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


# A live turn's rounds and answer so far, as `from_live` reads them.
LiveSaid = tuple[list[dict[str, Any]], dict[str, str] | None]


def _tail(value: str, limit: int) -> str:
    """The end of a text still growing: the sheet appends what streams next, so a cut must
    drop the start, not the end the next words join."""
    return value if len(value) <= limit else "…" + value[-(limit - 1) :].lstrip()


def from_live(acc: TranscriptAccumulator) -> LiveSaid:
    rounds, final = acc.rounds_so_far()
    out, answer = _from_rounds(rounds, final, acc.steps_by_id())
    if final is None and rounds and not rounds[-1].get("calls"):
        writing = rounds[-1]
        out[-1] = {
            "reasoning": _tail(str(writing.get("reasoning") or ""), _THOUGHT_MAX),
            "text": _tail(str(writing.get("text") or ""), _SAID_MAX),
            "tools": [],
        }
    return out, answer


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
    live_said: LiveSaid | None = None,
    live_frames: int | None = None,
    live_question: str = "",
    live_running: bool = False,
    live_session: str = "",
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """The turn `turn` names, or None when no call of it is on record.

    `live_running` is the live handle's word that the turn is not done: between rounds no
    call is open while its tools run, and the open-call check alone would end the sheet's
    polling there for good.
    """
    async with scoped_session(maker, ctx) as session:
        calls = (
            await session.execute(
                text(
                    f"""
                    {model_calls.ROW_SELECT}, m.walled
                    FROM app.model_calls m
                    LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
                    WHERE m.turn = :turn
                    ORDER BY m.started_at
                    """  # noqa: S608 - a fixed SQL fragment, every value is bound
                ),
                {"turn": turn},
            )
        ).all()
        if not calls:
            return None
        rows = [model_calls.call_out(r) for r in calls]
        first = rows[0]
        try:
            run_id = uuid.UUID(turn)
        except ValueError:
            run_id = None
        # Every chat the turn could have spoken for: its live handle's, its calls' ref, and
        # the session its transcript is filed under (a task's ref names the task, not it).
        chats = {str(c) for c in (live_session, _chat_of(first["ref"])) if c}
        if run_id is not None:
            chats.update(await _chats_of_run(session, run_id))
        # A call made in a firewalled scope says so on its row (a chat with health access, a
        # task granted location, any worker job): the scope, not just the chat, walls it.
        walled = any(r.walled for r in calls) or await _firewalled(session, chats)
        stored: list[Any] = []
        if run_id is not None and live_said is None and not walled:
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
    # A row left open past the stale window was cut off by a restart, as window() reads it.
    stale_ms = _ms_at((now or datetime.now(UTC)) - model_calls.STALE_AFTER)
    running = live_running or any(
        r["ended_ms"] is None and r["started_ms"] >= stale_ms for r in rows
    )
    if walled:
        # Host telemetry holds no domain data (the preview's rule, api/agent.py): a chat that
        # reads a firewalled domain shows its calls' numbers and nothing it said or read.
        # Each call's own words go too: a running call's newest output, its preview, and a
        # render's prompt.
        bare = [{**r, "live_text": None, "preview": "", "prompt": ""} for r in rows]
        return _peek_out(turn, bare[0], bare, running, "", [], None, None, "calls")
    asked = live_question
    rounds: list[dict[str, Any]] = []
    answer: dict[str, str] | None = None
    source = "calls"
    if live_said is not None:
        rounds, answer = live_said
        source = "live"
    elif stored:
        said, rounds, answer = from_stored(stored)
        asked = asked or said
        source = "saved"
    writing = next((r["live_text"] for r in reversed(rows) if r["live_text"]), None)
    out = _peek_out(turn, first, rows, running, asked, rounds, answer, writing, source)
    # Where the turn's live stream stands at the moment `live_said` was read, so the sheet
    # picks it up word by word from there (GET /chat/runs/{run}/stream?after=).
    out["frames"] = live_frames if source == "live" else None
    return out


async def _chats_of_run(session: AsyncSession, run_id: uuid.UUID) -> set[str]:
    """The chats a run is filed under: its run row names one from the start, its transcript
    only once it ends."""
    filed = (
        (
            await session.execute(
                text(
                    "SELECT session_id FROM app.runs WHERE id = :run"
                    " UNION SELECT session_id FROM app.agent_turns WHERE run_id = :run"
                ),
                {"run": run_id},
            )
        )
        .scalars()
        .all()
    )
    return {str(f) for f in filed if f is not None}


def _chat_of(ref: str) -> str:
    """The chat session a call's `ref` names (`chat:<id>`), or "" for anything else."""
    kind, _, rest = ref.partition(":")
    return rest if kind == "chat" else ""


async def _firewalled(session: AsyncSession, chats: set[str]) -> bool:
    """Whether any of `chats`, or a chat above it, reads a firewalled domain.

    Every chat reads `general`, so only the firewalled scopes count, a chat with health
    statistics or location access on, and a chat an earlier walled turn spoke in. A helper's
    own session reads nothing firewalled, but its brief was written by its parent, which may
    have, so the parents up to the root count too. Fails closed: a chat named but not found here (a
    bad id, a row gone) is walled.
    """
    if not chats:
        return False
    try:
        ids = [uuid.UUID(c) for c in chats]
    except ValueError:
        return True
    found = (
        await session.execute(
            text(
                """
                WITH RECURSIVE chain AS (
                    SELECT id, parent_session_id, domain_scopes, health_stats, location_access
                    FROM app.agent_sessions WHERE id = ANY(:ids)
                    UNION
                    SELECT s.id, s.parent_session_id, s.domain_scopes, s.health_stats,
                        s.location_access
                    FROM app.agent_sessions s JOIN chain c ON s.id = c.parent_session_id
                )
                SELECT id, domain_scopes, health_stats, location_access FROM chain
                """
            ),
            {"ids": ids},
        )
    ).all()
    if not set(ids) <= {r.id for r in found}:
        return True
    # A chat an earlier walled turn spoke in stays walled: what that turn read (a "just once"
    # pass, a switch since turned off) is still in the chat's context.
    spoke_walled = (
        await session.execute(
            text("SELECT EXISTS (SELECT 1 FROM app.model_calls WHERE walled AND ref = ANY(:refs))"),
            {"refs": [f"chat:{r.id}" for r in found]},
        )
    ).scalar()
    if spoke_walled:
        return True
    # A chat with health statistics or location on reads those domains through its tools,
    # whatever its scopes say.
    return any(
        not SENSITIVE_SCOPES.isdisjoint(r.domain_scopes or ())
        or r.health_stats
        or r.location_access
        for r in found
    )


def _ms_at(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _peek_out(
    turn: str,
    first: dict[str, Any],
    rows: list[dict[str, Any]],
    running: bool,
    asked: str,
    rounds: list[dict[str, Any]],
    answer: dict[str, str] | None,
    writing: str | None,
    source: str,
) -> dict[str, Any]:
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
        "frames": None,
    }


# Refs whose work can read any domain with nothing on the row to say which: a worker job (an
# ingest, an EMR import, an attachment's transcript) and an intake. Their calls are walled
# where they run (`worker.about_job`, `api/intake.py`); this holds for one that is not.
_UNSAID_DOMAIN = frozenset({"job", "intake", "intake-submission"})


async def call_shown(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, call: str
) -> bool:
    """Whether a call's live words may reach Box vitals for the caller: its row is one the
    caller's own scope reads, its work is not one that can read any domain unsaid (a job, an
    intake, a background call with no ref), and neither the chat it names, the chat its turn
    runs in, nor any chat above them reads a firewalled domain. The words came over NOTIFY,
    beneath RLS, so this is the check; a call written inside a firewalled chat sends none
    (`model_calls.About.walled`), and this holds for one that slipped through. Fails closed: a
    row not found is hidden."""
    try:
        call_id = uuid.UUID(call)
    except ValueError:
        return False
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text("SELECT ref, turn, activity, walled FROM app.model_calls WHERE id = :id"),
                {"id": call_id},
            )
        ).one_or_none()
        if row is None or row.walled:
            return False
        ref = row.ref or ""
        kind = ref.partition(":")[0]
        if kind in _UNSAID_DOMAIN or (not ref and row.activity == model_calls.JOBS):
            return False
        chats = {c for c in (_chat_of(ref),) if c}
        try:
            run_id = uuid.UUID(row.turn) if row.turn else None
        except ValueError:
            run_id = None
        if run_id is not None:
            chats.update(await _chats_of_run(session, run_id))
        return not await _firewalled(session, chats)
