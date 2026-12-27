"""Persisting a session's conversation transcript so reopening Full Brain replays
the same exchange (docs/reference/ASSISTANT.md "Sessions").

Owner-only, one `agent_turns` row per turn. A completed turn writes the user message then
the assistant answer (with the tool sources it surfaced) in one transaction; `load` returns
them in order for the PWA to seed the surface. Recording is best-effort at the call site — a
write failure never breaks a turn. Append-only but for one thing: the owner editing their
latest message replaces that exchange when the rerun is recorded (`record_exchange`), so it
continues the chat from just before it.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from jbrain.agent.attachments import AttachmentInfo, TurnAttachmentRepo
from jbrain.agent.outside_text import steps_read_outside
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm.local_catalog import VISION_MAX_IMAGE_TOKENS
from jbrain.models.agent import AgentSession as AgentSessionRow
from jbrain.models.agent import AgentTurn, Run

log = structlog.get_logger()

# Every earlier image in a chat stays in view (owner, 2026-12-13: "keep it all in, no
# timeout"). Each carried image is ANCHORED at its own turn, so dropping one rewrites every
# token after it and the whole conversation is read again: a 15-minute window measured from
# now did that on nearly every turn of a fast photo-editing chat (a 92k-token "Reading your
# prompt"). The only drop left is the image cap below, taken in chunks.
# The cap is what fits a quarter of the turn model's context at the worst-case image size,
# so the rest stays for the conversation and compaction never has to fight the pictures.
CARRY_CONTEXT_SHARE = 4
_CARRY_IMAGES_MIN = 4
# When the window is unknown: the per-turn attachment ceiling.
_CARRY_IMAGES_DEFAULT = 20
# A ceiling on the user turns scanned, so a pathological session can't unbounded-scan. High,
# because a chat past it loses an image off the old end on every turn.
_CARRY_SCAN_LIMIT = 1000

# Past this, `created_at - started_at` is not a turn's wall time but a mismatch (a reused or
# reaped run row, clock skew) — the hard per-turn ceiling is ~2h, so 6h is unambiguous.
_MAX_TURN_ELAPSED = timedelta(hours=6)


def turn_elapsed_ms(created_at: datetime | None, started_at: datetime | None) -> int | None:
    """An assistant turn's wall time — run start (the owner's POST) to the exchange being
    recorded at settle, so any wait inside the turn (a queued browse) counts. None when the
    turn has no run, or the span is negative or absurd, rather than a misleading figure."""
    if created_at is None or started_at is None:
        return None
    span = created_at - started_at
    if span < timedelta(0) or span > _MAX_TURN_ELAPSED:
        return None
    return int(span.total_seconds() * 1000)


def carry_image_cap(context_window: int | None) -> int:
    """How many earlier images a turn with this context window keeps in view."""
    if not context_window:
        return _CARRY_IMAGES_DEFAULT
    fits = context_window // CARRY_CONTEXT_SHARE // VISION_MAX_IMAGE_TOKENS
    return max(_CARRY_IMAGES_MIN, fits)


def chunked_cut(weights: Sequence[int], cap: int, *, chunks: int = 4) -> int:
    """How many of the oldest-first `weights` to drop so the rest fit `cap`. Past the cap the
    oldest go in chunks of 1/`chunks` of the cap, so as a chat grows the oldest kept item stays
    put between cuts and the full re-read a cut costs comes once per chunk, not every turn."""
    over = sum(weights) - cap
    if over <= 0:
        return 0
    step = max(1, cap // chunks)
    to_drop = -(-over // step) * step
    cut = 0
    while cut < len(weights) and to_drop > 0:
        to_drop -= weights[cut]
        cut += 1
    return cut


def trim_carried(
    turns: Sequence[tuple[str, Sequence[AttachmentInfo]]], cap: int
) -> list[tuple[str, list[AttachmentInfo]]]:
    """The oldest-first carried turns cut, whole turns at a time, to at most `cap` images."""
    cut = chunked_cut([len(infos) for _, infos in turns], cap)
    return [(content, list(infos)) for content, infos in turns[cut:]]


@dataclass(frozen=True)
class TurnRecord:
    role: str  # user | assistant
    content: str
    tools: list[dict[str, Any]] = field(default_factory=list)
    reasoning: str = ""  # the assistant turn's thinking trace (gpt-oss/GLM); "" otherwise
    # The chat files bound to a USER turn (Stage-2 Wave 2), replayed as attachment
    # chips; always empty for an assistant turn.
    attachments: list[AttachmentInfo] = field(default_factory=list)
    # The assistant turn's total wall time (ms) for the bubble's "Thought for …" label on
    # reopen; None for user turns and turns with no (sane) run span.
    elapsed_ms: int | None = None
    # The turn's position in the transcript — what the tool-result replay boundary counts in.
    seq: int = 0
    # The assistant turn as the model was sent it (`TranscriptAccumulator.wire`); None when
    # unrecorded. Server-side only — the replay reads it, the PWA never does.
    wire: dict[str, Any] | None = None
    # A Coder turn's latest plan, replayed on reopen; None for every other turn.
    plan: list[dict[str, Any]] | None = None
    # Why the assistant turn's run ended (`app.runs.stop_reason`), so a reopened turn that
    # failed (a loop, a budget) still says so; None for user turns and run-less turns.
    stop_reason: str | None = None
    # A plan auto-continuation turn's `{"step": n, "of": m}`; None for every other turn.
    continuation: dict[str, Any] | None = None
    # An owner turn's message-menu marks (quotes, a correction, edited); None otherwise.
    meta: dict[str, Any] | None = None
    # When the turn was written, ISO 8601; what a quote of it names it by.
    at: str | None = None


@dataclass(frozen=True)
class Rewound:
    """The exchange an edit takes back: the owner's old words and the tool calls its answers
    made, whose effects stand, so the rerun is told of them. `seq` is the old message's place:
    the rerun replays the chat from before it, and its record replaces it and everything after
    (`record_exchange(replaces=...)`). `meta` is what the old message quoted, carried over."""

    old_text: str
    calls: list[dict[str, Any]]
    seq: int = 0
    meta: dict[str, Any] | None = None


async def _mark_outside(session: AsyncSession, session_id: uuid.UUID) -> None:
    """The chat has read outside text (agent/outside_text.py), recorded with the turn that read
    it; the column keeps its first time and is never cleared (migration 0360)."""
    await session.execute(
        text(
            "UPDATE app.agent_sessions SET outside_text_at = now()"
            " WHERE id = :id AND outside_text_at IS NULL"
        ),
        {"id": session_id},
    )


class AgentTranscript:
    """Reads/writes the per-session transcript on owner-scoped sessions."""

    def __init__(
        self,
        maker: async_sessionmaker[AsyncSession],
        attachments: TurnAttachmentRepo | None = None,
    ):
        self._maker = maker
        # Optional so existing callers/tests that predate chat attachments still
        # construct the transcript; when absent, `load` simply returns no attachments.
        self._attachments = attachments

    async def record_exchange(
        self,
        ctx: SessionContext,
        *,
        session_id: str,
        run_id: str | None,
        user_text: str,
        assistant_text: str,
        tools: Sequence[dict[str, Any]],
        reasoning: str = "",
        wire: dict[str, Any] | None = None,
        outside: bool = False,
        user_marker: dict[str, Any] | None = None,
        user_meta: dict[str, Any] | None = None,
        replaces: int | None = None,
    ) -> str:
        """Append the user turn then the assistant turn for one completed exchange.
        Returns the new USER turn's id so the caller can bind the turn's pre-uploaded
        attachments to it (the attachment row is owner-scoped on its own firewall, so
        binding runs separately under the session's narrowed context).

        `replaces`: an edit's rerun. The owner's message at that seq and every turn after it
        come off the chat in the same transaction the answer is written in, so an edit whose
        rerun never finished leaves the old exchange standing."""
        sid = uuid.UUID(session_id)
        rid = uuid.UUID(run_id) if run_id is not None else None
        async with scoped_session(self._maker, ctx) as session:
            if replaces is not None:
                await self._take_back(session, sid, replaces)
            # `user_marker`: the divider above the owner's turn (a watch talk's start).
            user_turn = AgentTurn(
                session_id=sid,
                run_id=rid,
                role="user",
                content=user_text,
                tools=[],
                continuation=user_marker,
                meta=user_meta,
            )
            session.add(user_turn)
            session.add(
                AgentTurn(
                    session_id=sid,
                    run_id=rid,
                    role="assistant",
                    content=assistant_text,
                    tools=list(tools),
                    reasoning=reasoning,
                    wire=wire,
                )
            )
            await session.flush()
            if outside or steps_read_outside(tools):
                await _mark_outside(session, sid)
            return str(user_turn.id)

    async def record_user(
        self, ctx: SessionContext, *, session_id: str, run_id: str | None, user_text: str
    ) -> str:
        """Append ONLY the owner's turn, ahead of its answer: a Coder turn (C3) can outlive
        the api process that started it, and the process that finishes it never saw the
        question, so the question is written when the turn starts and the answer when it
        ends (`record_answer`)."""
        async with scoped_session(self._maker, ctx) as session:
            turn = AgentTurn(
                session_id=uuid.UUID(session_id),
                run_id=uuid.UUID(run_id) if run_id is not None else None,
                role="user",
                content=user_text,
                tools=[],
            )
            session.add(turn)
            await session.flush()
            return str(turn.id)

    async def record_answer(
        self,
        ctx: SessionContext,
        *,
        session_id: str,
        run_id: str | None,
        assistant_text: str,
        tools: Sequence[dict[str, Any]],
        reasoning: str = "",
        wire: dict[str, Any] | None = None,
        plan: list[dict[str, Any]] | None = None,
        continuation: dict[str, Any] | None = None,
        outside: bool = False,
    ) -> None:
        """Append ONLY an assistant turn — no user turn — for a completion the owner didn't
        type. The deferred-analysis auto-resume is driven by a server-authored system notice,
        not owner input, so persisting it as a user turn would replay a pseudo-owner bubble on
        reopen; the answer stands on its own after the analysis card."""
        async with scoped_session(self._maker, ctx) as session:
            session.add(
                AgentTurn(
                    session_id=uuid.UUID(session_id),
                    run_id=uuid.UUID(run_id) if run_id is not None else None,
                    role="assistant",
                    content=assistant_text,
                    tools=list(tools),
                    reasoning=reasoning,
                    wire=wire,
                    plan=plan,
                    continuation=continuation,
                )
            )
            if outside or steps_read_outside(tools):
                await _mark_outside(session, uuid.UUID(session_id))

    async def record_shown(
        self,
        ctx: SessionContext,
        *,
        session_id: str,
        steps: Sequence[dict[str, Any]],
        continuation: dict[str, Any],
    ) -> None:
        """Append a card the box posted in the chat with no turn behind it (a widget the owner
        added from the library): an assistant row holding only `shown_only` steps and its
        marker, which no replay hands the model (`history_replay.box_card`). Its steps read
        nothing from outside, so it doesn't mark the chat."""
        async with scoped_session(self._maker, ctx) as session:
            session.add(
                AgentTurn(
                    session_id=uuid.UUID(session_id),
                    run_id=None,
                    role="assistant",
                    content="",
                    tools=[{**s, "shown_only": True} for s in steps],
                    reasoning="",
                    continuation=continuation,
                )
            )

    async def recent_image_turns(
        self, ctx: SessionContext, session_id: str
    ) -> list[tuple[str, list[AttachmentInfo]]]:
        """`(turn content, image attachments)` for the session's user turns that carried an
        image: what a vision-capable follow-up turn should still see (the caller caps them with
        `trim_carried`). The content is the key the caller uses to ANCHOR each image at its own
        turn in the client-supplied history, at a byte-stable position the gateway's KV prefix
        cache holds through (llama-server matches a media chunk by content hash + position).
        Oldest-first; turns without an image are dropped; images only (a re-injected PDF's
        pages would be heavy). Empty with no attachment repo or no image."""
        return await self._recent_media_turns(ctx, session_id, prefix="image/")

    async def recent_video_turns(
        self, ctx: SessionContext, session_id: str
    ) -> list[tuple[str, list[AttachmentInfo]]]:
        """`recent_image_turns` for video attachments: the recent turns whose clip a
        video-capable follow-up keeps in view, anchored at its own turn the same way."""
        return await self._recent_media_turns(ctx, session_id, prefix="video/")

    async def _recent_media_turns(
        self, ctx: SessionContext, session_id: str, *, prefix: str
    ) -> list[tuple[str, list[AttachmentInfo]]]:
        if self._attachments is None:
            return []
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(AgentTurn.id, AgentTurn.content)
                    .where(
                        AgentTurn.session_id == uuid.UUID(session_id),
                        AgentTurn.role == "user",
                    )
                    .order_by(AgentTurn.seq.desc())
                    .limit(_CARRY_SCAN_LIMIT)
                )
            ).all()
        turn_ids = [str(r[0]) for r in reversed(rows)]
        if not turn_ids:
            return []
        content_by_id = {str(r[0]): r[1] for r in rows}
        by_turn = await self._attachments.list_for_turns(ctx, turn_ids)
        out: list[tuple[str, list[AttachmentInfo]]] = []
        for tid in turn_ids:  # oldest-first, so the media read chronologically
            # A shelved file was never in the conversation, so it is never carried into it.
            media = [
                i for i in by_turn.get(tid, []) if i.media_type.startswith(prefix) and not i.shelved
            ]
            if media:
                out.append((content_by_id.get(tid, ""), media))
        return out

    async def tool_names(self, ctx: SessionContext, session_id: str) -> set[str]:
        """Every tool name any assistant turn of this session ran — the disk prompt cache's
        privacy check (a conversation in which a location or mail tool ran never reaches disk).
        One RLS-scoped read of the `tools` column only."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    select(AgentTurn.tools).where(
                        AgentTurn.session_id == uuid.UUID(session_id), AgentTurn.role == "assistant"
                    )
                )
            ).scalars()
            names: set[str] = set()
            for tools in rows:
                for step in tools or ():
                    name = step.get("name") if isinstance(step, dict) else None
                    if isinstance(name, str):
                        names.add(name)
        return names

    async def load(
        self, ctx: SessionContext, session_id: str, *, with_wire: bool = False
    ) -> list[TurnRecord]:
        """The session's turns in order. `with_wire` also reads each turn's replay record —
        only the history replay wants it, and every reopen of a chat would otherwise read it."""
        query = (
            # One outer join to the turn's run for its start — no per-turn round-trip; a
            # turn whose run aged out (SET NULL) or never had one just reads no span.
            select(AgentTurn, Run.started_at, Run.stop_reason)
            .outerjoin(Run, Run.id == AgentTurn.run_id)
            .where(AgentTurn.session_id == uuid.UUID(session_id))
            .order_by(AgentTurn.seq)
        )
        if not with_wire:
            query = query.options(defer(AgentTurn.wire, raiseload=True))
        async with scoped_session(self._maker, ctx) as session:
            rows = (await session.execute(query)).all()
        # One RLS-scoped round-trip for every user turn's attachments, so a reopened
        # session replays the files on the turn that carried them.
        by_turn: dict[str, list[AttachmentInfo]] = {}
        if self._attachments is not None:
            user_turn_ids = [str(r.id) for r, _, _ in rows if r.role == "user"]
            by_turn = await self._attachments.list_for_turns(ctx, user_turn_ids)
        return [
            TurnRecord(
                role=r.role,
                content=r.content,
                tools=list(r.tools),
                reasoning=r.reasoning,
                attachments=by_turn.get(str(r.id), []),
                elapsed_ms=(
                    turn_elapsed_ms(r.created_at, started_at) if r.role == "assistant" else None
                ),
                seq=r.seq,
                wire=r.wire if with_wire else None,
                plan=r.plan,
                stop_reason=stop_reason if r.role == "assistant" else None,
                continuation=r.continuation,
                meta=r.meta,
                at=r.created_at.isoformat() if r.created_at is not None else None,
            )
            for r, started_at, stop_reason in rows
        ]

    async def peek_last_exchange(
        self, ctx: SessionContext, session_id: str, *, expect_text: str
    ) -> Rewound | None:
        """What an edit of the owner's latest message would take back, touching nothing. None
        unless that message's words are `expect_text`: a stale client would otherwise rerun a
        message it never showed."""
        sid = uuid.UUID(session_id)
        async with scoped_session(self._maker, ctx) as session:
            last_user = await self._last_user(session, sid)
            if last_user is None or last_user.content.strip() != expect_text.strip():
                return None
            after = await self._turns_from(session, sid, last_user.seq + 1)
            calls = [
                {"name": step.get("name"), "args": step.get("args") or {}}
                for turn in after
                for step in turn.tools
                if isinstance(step, dict) and step.get("name")
            ]
            return Rewound(
                old_text=last_user.content, calls=calls, seq=last_user.seq, meta=last_user.meta
            )

    @staticmethod
    async def _last_user(session: AsyncSession, sid: uuid.UUID) -> AgentTurn | None:
        return (
            await session.execute(
                select(AgentTurn)
                .where(AgentTurn.session_id == sid, AgentTurn.role == "user")
                .order_by(AgentTurn.seq.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

    @staticmethod
    async def _turns_from(session: AsyncSession, sid: uuid.UUID, seq: int) -> list[AgentTurn]:
        return list(
            (
                await session.execute(
                    select(AgentTurn)
                    .where(AgentTurn.session_id == sid, AgentTurn.seq >= seq)
                    .order_by(AgentTurn.seq)
                )
            )
            .scalars()
            .all()
        )

    async def _take_back(self, session: AsyncSession, sid: uuid.UUID, seq: int) -> None:
        """Delete the owner's message at `seq` and every turn after it, if it is still the
        chat's latest. The chat's own row is locked first, so two records cannot both decide
        it is. Moved on (another turn landed meanwhile): nothing is deleted and the rerun is
        simply appended, since deleting turns the owner has not seen would lose them.

        The rows are deleted, not hidden: every reader of the transcript (the replay, search,
        shares, the shelf) would otherwise need to learn to skip them. What they made outlives
        them: a turn's attachments and tool artifacts drop their turn link (SET NULL) and stay
        the chat's."""
        await session.execute(
            select(AgentSessionRow.id).where(AgentSessionRow.id == sid).with_for_update()
        )
        last_user = await self._last_user(session, sid)
        if last_user is None or last_user.seq != seq:
            log.warning("transcript.edit_moved_on", session_id=str(sid), seq=seq)
            return
        for row in await self._turns_from(session, sid, seq):
            await session.delete(row)
        await session.flush()
