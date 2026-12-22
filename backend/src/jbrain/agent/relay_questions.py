"""Questions back: the chat reading a message asks the owner about it (CROSS_CHAT_MESSAGES_PLAN.md
§6, X4).

The question shows in the chat that sent the message, where the owner answers it; his answer
starts the asked chat's next turn on the same message, which stays `read` until a turn ends
without asking. Who may ask, when, how many, and every move a question makes are the database's
rule (`app.chat_relay_question_check`, migration 0347): this store writes, and a refusal there is
its answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

import structlog
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.chat_relays import Refused, _uuid
from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

QuestionState = Literal["waiting", "answered", "delivered", "failed"]

MAX_QUESTION = 500
MAX_ANSWER = 2000
MAX_OPTIONS = 4
MAX_OPTION = 100

# The card a question shows as, on the asked chat's `ask_back` step.
QUESTION_VIEW = "chat_question"
# How long a question waits on the owner before it goes on without him: until then the asked
# chat can't message another, and neither chat can get a public link.
WAIT_DAYS = 2

# The words a pass reads as in the asked chat's brief.
PASSED = "The owner passed on this question: go on without it, as best you can."


@dataclass(frozen=True)
class Question:
    id: str
    relay_id: str
    question: str
    options: tuple[str, ...]
    state: QuestionState
    answer: str | None
    passed: bool
    created_at: datetime | None = None
    answered_at: datetime | None = None

    @property
    def said(self) -> str:
        """The owner's answer as the asked chat reads it."""
        return PASSED if self.passed else (self.answer or "")


@dataclass(frozen=True)
class Shown:
    """A question waiting to show in the chat that sent its message."""

    question: Question
    chat: str  # the chat that sent the message, where the owner answers
    asked_by: str  # the chat that asks
    asked_title: str


_COLUMNS = (
    "q.id::text AS id, q.relay_id::text AS relay_id, q.question, q.options, q.state, q.answer,"
    " q.passed, q.created_at, q.answered_at"
)


def _question(row: Any) -> Question:
    return Question(
        id=row.id,
        relay_id=row.relay_id,
        question=row.question,
        options=tuple(row.options or ()),
        state=row.state,
        answer=row.answer,
        passed=row.passed,
        created_at=row.created_at,
        answered_at=row.answered_at,
    )


def _refused(exc: DBAPIError) -> Refused | None:
    orig = exc.orig
    if (getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)) != "42501":
        return None
    said = str(exc.orig)
    if "already asked" in said:
        return Refused("that chat already asked what it may about this message")
    if "answered once" in said:
        return Refused("this question was already answered")
    if "reading a message" in said:
        return Refused("only the turn reading a message can ask about it")
    if "no longer being read" in said:
        return Refused("that message is no longer being read")
    return Refused("these chats can't message each other now")


def clean_options(raw: object) -> tuple[str, ...]:
    """The choices jerv offers with a question: a few short distinct lines, the rest dropped."""
    if not isinstance(raw, list):
        return ()
    out: list[str] = []
    for o in raw:
        line = " ".join(str(o).split())[:MAX_OPTION]
        if line and line not in out:
            out.append(line)
        if len(out) == MAX_OPTIONS:
            break
    return tuple(out)


class _Taken(Exception):
    pass


class RelayQuestions:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def ask(
        self,
        ctx: SessionContext,
        relay_id: str,
        run_id: str,
        question: str,
        options: tuple[str, ...] = (),
    ) -> Question:
        """Ask the owner, from the run reading `relay_id`. Refused past the rule."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                row = (
                    await s.execute(
                        text(
                            "INSERT INTO app.chat_relay_questions"
                            " (relay_id, question, options, asked_run_id)"
                            " VALUES (CAST(:r AS uuid), :q, CAST(:o AS text[]), CAST(:run AS uuid))"
                            " RETURNING id::text AS id, relay_id::text AS relay_id, question,"
                            " options, state, answer, passed, created_at, answered_at"
                        ),
                        {"r": relay_id, "q": question, "o": list(options), "run": run_id},
                    )
                ).one()
        except DBAPIError as exc:
            refused = _refused(exc)
            if refused is None:
                raise
            raise refused from None
        log.info("chat_relay.question_asked", relay_id=relay_id, question_id=row.id)
        return _question(row)

    async def for_relay(self, ctx: SessionContext, relay_id: str) -> list[Question]:
        """A message's questions, oldest first."""
        if _uuid(relay_id) is None:
            return []
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.chat_relay_questions q"
                    " WHERE q.relay_id = CAST(:r AS uuid) ORDER BY q.created_at"
                ),
                {"r": relay_id},
            )
            return [_question(r) for r in rows]

    async def answer(
        self, ctx: SessionContext, relay_id: str, question_id: str, answer: str | None
    ) -> Question | None:
        """The owner's answer, or his pass (`answer` None). None for an unknown question; the
        same answer again is a no-op, a different one is refused."""
        if _uuid(relay_id) is None or _uuid(question_id) is None:
            return None
        words = None if answer is None else answer.strip()
        if words is not None and not 1 <= len(words) <= MAX_ANSWER:
            raise Refused(f"an answer is 1 to {MAX_ANSWER} characters")
        try:
            async with scoped_session(self._maker, ctx) as s:
                row = (
                    await s.execute(
                        text(
                            f"SELECT {_COLUMNS} FROM app.chat_relay_questions q"
                            " WHERE q.id = CAST(:id AS uuid) AND q.relay_id = CAST(:r AS uuid)"
                            " FOR UPDATE"
                        ),
                        {"id": question_id, "r": relay_id},
                    )
                ).first()
                if row is None:
                    return None
                got = _question(row)
                if got.state != "waiting":
                    if (got.answer, got.passed) == (words, words is None):
                        return got
                    raise Refused("this question was already answered")
                done = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_relay_questions q SET state = 'answered',"
                            "  answer = :a, passed = :p, answered_at = now()"
                            " WHERE q.id = CAST(:id AS uuid)"
                            f" RETURNING {_COLUMNS}"
                        ),
                        {"id": question_id, "a": words, "p": words is None},
                    )
                ).one()
        except DBAPIError as exc:
            refused = _refused(exc)
            if refused is None:
                raise
            raise refused from None
        return _question(done)

    async def due(self, ctx: SessionContext, *, limit: int = 20) -> list[Question]:
        """Answered questions whose message is still being read, oldest answer first."""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS} FROM app.chat_relay_questions q"
                    " JOIN app.chat_relays r ON r.id = q.relay_id"
                    " WHERE q.state = 'answered' AND r.state = 'read'"
                    " ORDER BY q.answered_at LIMIT :n"
                ),
                {"n": limit},
            )
            return [_question(r) for r in rows]

    async def claim(
        self, ctx: SessionContext, relay_id: str, question_id: str, run_id: str
    ) -> bool:
        """Take an answered question for the turn `run_id`, which reads its message again: the
        message names that run, and the question is delivered, in one write. False when it was
        taken, or the two chats no longer pass the rule (the question then fails)."""
        try:
            async with scoped_session(self._maker, ctx) as s:
                moved = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_relays SET read_run_id = CAST(:run AS uuid)"
                            " WHERE id = CAST(:r AS uuid) AND state = 'read' AND EXISTS ("
                            "  SELECT 1 FROM app.chat_relay_questions q"
                            "  WHERE q.id = CAST(:q AS uuid) AND q.relay_id = CAST(:r AS uuid)"
                            "   AND q.state = 'answered')"
                            " RETURNING id"
                        ),
                        {"r": relay_id, "q": question_id, "run": run_id},
                    )
                ).first()
                if moved is None:
                    return False
                # The message's row lock holds here, so of two claims only one finds it answered.
                delivered = (
                    await s.execute(
                        text(
                            "UPDATE app.chat_relay_questions SET state = 'delivered'"
                            " WHERE id = CAST(:q AS uuid) AND state = 'answered' RETURNING id"
                        ),
                        {"q": question_id},
                    )
                ).first()
                if delivered is None:
                    raise _Taken
                return True
        except _Taken:
            return False  # Another claim delivered it; this write, the message's too, is undone.
        except DBAPIError as exc:
            if _refused(exc) is None:
                raise
        await self.fail(ctx, question_id)
        return False

    async def fail(self, ctx: SessionContext, question_id: str) -> None:
        """A question that can't go on: its message then closes as a reply would."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relay_questions SET state = 'failed'"
                    " WHERE id = CAST(:q AS uuid) AND state IN ('waiting', 'answered')"
                ),
                {"q": question_id},
            )

    async def to_show(self, ctx: SessionContext, *, limit: int = 20) -> list[Shown]:
        """Waiting questions not yet shown in the chat that sent their message."""
        async with scoped_session(self._maker, ctx) as s:
            rows = await s.execute(
                text(
                    f"SELECT {_COLUMNS}, r.from_session_id::text AS chat,"
                    " r.to_session_id::text AS asked_by, coalesce(t.title, '') AS asked_title"
                    " FROM app.chat_relay_questions q"
                    " JOIN app.chat_relays r ON r.id = q.relay_id"
                    " JOIN app.agent_sessions t ON t.id = r.to_session_id"
                    " WHERE q.state = 'waiting' AND q.shown_at IS NULL AND r.state = 'read'"
                    # Shown is the step that puts the asked chat's words into the other: only
                    # while the two still pass, as at asking and answering.
                    "  AND app.chat_relay_pair_ok(r.from_session_id, r.to_session_id)"
                    " ORDER BY q.created_at LIMIT :n"
                ),
                {"n": limit},
            )
            return [
                Shown(_question(r), chat=r.chat, asked_by=r.asked_by, asked_title=r.asked_title)
                for r in rows
            ]

    async def mark_shown(self, ctx: SessionContext, question_id: str) -> bool:
        """Once only: False when another tick showed it first."""
        async with scoped_session(self._maker, ctx) as s:
            row = (
                await s.execute(
                    text(
                        "UPDATE app.chat_relay_questions SET shown_at = now()"
                        " WHERE id = CAST(:q AS uuid) AND shown_at IS NULL RETURNING id"
                    ),
                    {"q": question_id},
                )
            ).first()
            return row is not None

    async def sweep(self, ctx: SessionContext, *, wait_days: int = WAIT_DAYS) -> None:
        """Questions that can't go on fail, so nothing reads them as open: their message closed,
        or the two chats stopped passing. One the owner left past `wait_days` goes on without
        him, as his pass would, so neither chat stays held."""
        async with scoped_session(self._maker, ctx) as s:
            await s.execute(
                text(
                    "UPDATE app.chat_relay_questions q SET state = 'failed'"
                    " FROM app.chat_relays r WHERE r.id = q.relay_id"
                    "  AND q.state IN ('waiting', 'answered')"
                    "  AND (r.state <> 'read'"
                    "   OR NOT app.chat_relay_pair_ok(r.from_session_id, r.to_session_id))"
                )
            )
            await s.execute(
                text(
                    "UPDATE app.chat_relay_questions q SET state = 'answered', passed = true,"
                    "  answered_at = now()"
                    " FROM app.chat_relays r WHERE r.id = q.relay_id AND q.state = 'waiting'"
                    "  AND r.state = 'read' AND q.created_at < now() - make_interval(days => :d)"
                    "  AND app.chat_relay_pair_ok(r.from_session_id, r.to_session_id)"
                ),
                {"d": wait_days},
            )
