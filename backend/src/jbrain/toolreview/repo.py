"""The review's storage: which conversations still need a read, their stored turns, the verdicts
and the weekly reports (`app.tool_reviews`, `app.tool_review_reports`, both owner-only).

A conversation is reviewed in stretches: each row covers the turns from `from_seq` to
`through_seq`, so a chat that goes on for a week gets its later turns read on later nights
without anything read twice. A stretch whose review failed is retried on later nights, up
to `MAX_ATTEMPTS`, and then counted as reviewed so one conversation the model cannot read
never holds up the rest.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.toolreview.render import StoredTurn

MAX_ATTEMPTS: Final = 3
# A turn's message and reasoning are clipped far shorter for the model anyway; reading a
# few megabytes of pasted text into the web process to clip it there is the waste avoided.
_TEXT_CAP: Final = 20_000
# The origin stamped on the sessions the weekly report is delivered into, so the review
# never reviews its own report.
REPORT_ORIGIN: Final = "tool_review"

# The turns already covered: rows that succeeded, or that failed for the last time.
_DONE = f"""
    SELECT session_id, max(through_seq) AS through_seq, sum(calls) AS calls
    FROM app.tool_reviews
    WHERE verdict <> 'error' OR attempts >= {MAX_ATTEMPTS}
    GROUP BY session_id
"""


# Answered turns written in [:since, :before) that no review covers, per conversation, oldest
# first. `LIMIT NULL` is no limit, so the status count reuses the same query.
_PENDING = f"""
    WITH done AS ({_DONE})
    SELECT t.session_id::text AS session_id,
           min(t.seq) AS from_seq,
           max(t.seq) FILTER (WHERE t.role = 'assistant') AS through_seq
    FROM app.agent_turns t
    JOIN app.agent_sessions s ON s.id = t.session_id
    LEFT JOIN done d ON d.session_id = t.session_id
    WHERE t.seq > coalesce(d.through_seq, 0)
      AND t.created_at < :before
      AND t.created_at >= :since
      AND coalesce(s.origin, '') <> :origin
      -- A read that failed in the last twelve hours waits for another night: retrying it on
      -- every tick of the same night would spend its attempts on one outage.
      AND NOT EXISTS (
          SELECT 1 FROM app.tool_reviews e
          WHERE e.session_id = t.session_id AND e.verdict = 'error'
            AND e.attempts < {MAX_ATTEMPTS} AND e.reviewed_at > now() - interval '12 hours'
      )
    GROUP BY t.session_id
    HAVING bool_or(t.role = 'assistant')
    ORDER BY min(t.created_at)
    LIMIT :limit
"""


# A sub-agent runs in its own session and hands back only prose, so data it read from a
# firewalled source shows up in the parent's spawn step without the domain tag that marks it
# (and a parent's firewalled context reaches the child through its brief). Sensitivity is
# therefore judged over the whole spawn family: every ancestor and descendant session.
_FAMILY: Final = """
    WITH RECURSIVE up(id) AS (
        SELECT parent_session_id FROM app.agent_sessions WHERE id = :sid
        UNION
        SELECT s.parent_session_id FROM app.agent_sessions s JOIN up ON s.id = up.id
    ), down(id) AS (
        SELECT id FROM app.agent_sessions WHERE parent_session_id = :sid
        UNION
        SELECT s.id FROM app.agent_sessions s JOIN down ON s.parent_session_id = down.id
    ), family AS (
        SELECT id FROM up WHERE id IS NOT NULL
        UNION
        SELECT id FROM down
    )
"""
_EARLIER_TOOLS: Final = f"""
    {_FAMILY}
    SELECT t.tools FROM app.agent_turns t
    WHERE t.role = 'assistant'
      AND ((t.session_id = :sid AND t.seq < :lo) OR t.session_id IN (SELECT id FROM family))
"""
_LINKED_SCOPES: Final = f"""
    {_FAMILY}
    SELECT DISTINCT unnest(s.domain_scopes) FROM app.agent_sessions s
    WHERE s.id IN (SELECT id FROM family)
"""


@dataclass(frozen=True)
class Pending:
    """A conversation with turns no review covers yet."""

    session_id: str
    from_seq: int
    through_seq: int


@dataclass(frozen=True)
class Conversation:
    """One pending stretch of a conversation, loaded for review."""

    session_id: str
    agent: str
    title: str
    origin: str | None
    parent_session_id: str | None
    domain_scopes: list[str]
    note_domain: str | None
    from_seq: int
    through_seq: int
    activity_at: datetime
    first_call: int
    prior_summary: str
    attempts: int
    turns: list[StoredTurn] = field(default_factory=list)
    # The stored steps of every earlier turn (and of its spawn family's turns), and whether an
    # earlier review already found the conversation firewalled: a chat that read health data
    # on Monday is still a health chat on Tuesday, whatever Tuesday's turns touch.
    earlier_tools: list[Any] = field(default_factory=list)
    prior_sensitive: bool = False
    # Scopes of the sessions in its spawn family (see _FAMILY); their steps are in
    # earlier_tools.
    linked_scopes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ReviewRow:
    """One stored review of a conversation stretch."""

    session_id: str
    agent: str
    title: str
    from_seq: int
    through_seq: int
    activity_at: datetime
    turns: int
    calls: int
    failed_calls: int
    flags: list[dict[str, Any]]
    findings: list[dict[str, Any]]
    dismissed: list[int]
    verdict: str
    summary: str
    sensitive: bool
    parent_session_id: str | None = None
    model: str = ""
    prompt_version: str = ""
    error: str = ""
    attempts: int = 1


@dataclass(frozen=True)
class Report:
    week_start: date
    week_end: date
    body_md: str
    stats: dict[str, Any]
    session_id: str | None
    created_at: datetime


class ToolReviewRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def pending(
        self, ctx: SessionContext, *, before: datetime, since: datetime, limit: int = 500
    ) -> list[Pending]:
        """Conversations with answered turns written in [since, before) that no review covers,
        oldest first. A trailing message still waiting on its answer is left for later."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(_PENDING),
                    {"before": before, "since": since, "origin": REPORT_ORIGIN, "limit": limit},
                )
            ).mappings()
            return [
                Pending(r["session_id"], int(r["from_seq"]), int(r["through_seq"])) for r in rows
            ]

    async def pending_count(self, ctx: SessionContext, *, before: datetime, since: datetime) -> int:
        """How many conversations `pending` would list with no limit, for the status read."""
        async with scoped_session(self._maker, ctx) as session:
            count = (
                await session.execute(
                    text(f"SELECT count(*) FROM ({_PENDING}) p"),
                    {"before": before, "since": since, "origin": REPORT_ORIGIN, "limit": None},
                )
            ).scalar_one()
        return int(count)

    async def load(self, ctx: SessionContext, pending: Pending) -> Conversation | None:
        """The stretch's turns plus what the review needs to know about its conversation;
        None when the conversation was deleted since it was listed."""
        async with scoped_session(self._maker, ctx) as session:
            meta = (
                (
                    await session.execute(
                        text(
                            f"""
                            WITH done AS ({_DONE})
                            SELECT s.agent, s.title, s.origin,
                                   s.parent_session_id::text AS parent_session_id,
                                   s.domain_scopes,
                                   (SELECT n.domain_code FROM app.note_conversations nc
                                      JOIN app.notes n ON n.id = nc.note_id
                                     WHERE nc.session_id = s.id LIMIT 1) AS note_domain,
                                   coalesce(d.calls, 0) AS prior_calls,
                                   (SELECT r.summary FROM app.tool_reviews r
                                     WHERE r.session_id = s.id AND r.verdict <> 'error'
                                     ORDER BY r.through_seq DESC LIMIT 1) AS prior_summary,
                                   (SELECT r.attempts FROM app.tool_reviews r
                                     WHERE r.session_id = s.id AND r.from_seq = :from_seq)
                                     AS attempts,
                                   coalesce((SELECT bool_or(r.sensitive) FROM app.tool_reviews r
                                     WHERE r.session_id = s.id AND r.from_seq < :from_seq),
                                     false) AS prior_sensitive
                            FROM app.agent_sessions s
                            LEFT JOIN done d ON d.session_id = s.id
                            WHERE s.id = :sid
                            """
                        ),
                        {"sid": uuid.UUID(pending.session_id), "from_seq": pending.from_seq},
                    )
                )
                .mappings()
                .first()
            )
            if meta is None:
                return None
            earlier = (
                (
                    await session.execute(
                        text(_EARLIER_TOOLS),
                        {"sid": uuid.UUID(pending.session_id), "lo": pending.from_seq},
                    )
                )
                .scalars()
                .all()
            )
            linked_scopes = (
                (
                    await session.execute(
                        text(_LINKED_SCOPES), {"sid": uuid.UUID(pending.session_id)}
                    )
                )
                .scalars()
                .all()
            )
            rows = (
                (
                    await session.execute(
                        text(
                            """
                        SELECT t.seq, t.role, left(t.content, :cap) AS content, t.tools,
                               left(t.reasoning, :cap) AS reasoning, t.created_at,
                               r.stop_reason
                        FROM app.agent_turns t
                        LEFT JOIN app.runs r ON r.id = t.run_id
                        WHERE t.session_id = :sid AND t.seq BETWEEN :lo AND :hi
                        ORDER BY t.seq
                        """
                        ),
                        {
                            "sid": uuid.UUID(pending.session_id),
                            "lo": pending.from_seq,
                            "hi": pending.through_seq,
                            "cap": _TEXT_CAP,
                        },
                    )
                )
                .mappings()
                .all()
            )
        if not rows:
            return None
        return Conversation(
            session_id=pending.session_id,
            agent=meta["agent"],
            title=meta["title"] or "",
            origin=meta["origin"],
            parent_session_id=meta["parent_session_id"],
            domain_scopes=list(meta["domain_scopes"] or ()),
            linked_scopes=list(linked_scopes),
            note_domain=meta["note_domain"],
            from_seq=pending.from_seq,
            through_seq=pending.through_seq,
            activity_at=max(r["created_at"] for r in rows),
            first_call=int(meta["prior_calls"]) + 1,
            prior_summary=meta["prior_summary"] or "",
            attempts=int(meta["attempts"] or 0),
            earlier_tools=[t for t in earlier if t],
            prior_sensitive=bool(meta["prior_sensitive"]),
            turns=[
                StoredTurn(
                    seq=int(r["seq"]),
                    role=r["role"],
                    content=r["content"] or "",
                    tools=list(r["tools"] or ()),
                    reasoning=r["reasoning"] or "",
                    stop_reason=r["stop_reason"],
                    created_at=r["created_at"],
                )
                for r in rows
            ],
        )

    async def save(self, ctx: SessionContext, row: ReviewRow) -> None:
        """Store a stretch's review, replacing an earlier failed attempt at the same stretch."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    """
                    INSERT INTO app.tool_reviews (
                        id, session_id, agent, title, parent_session_id, from_seq, through_seq,
                        activity_at, turns, calls, failed_calls, flags, findings, dismissed,
                        verdict, summary, sensitive, model, prompt_version, error, attempts
                    ) VALUES (
                        :id, :sid, :agent, :title, :parent, :from_seq, :through_seq,
                        :activity_at, :turns, :calls, :failed_calls, cast(:flags AS jsonb),
                        cast(:findings AS jsonb), cast(:dismissed AS jsonb), :verdict, :summary,
                        :sensitive, :model, :prompt_version, :error, :attempts
                    )
                    ON CONFLICT (session_id, from_seq) DO UPDATE SET
                        through_seq = excluded.through_seq, activity_at = excluded.activity_at,
                        turns = excluded.turns, calls = excluded.calls,
                        failed_calls = excluded.failed_calls, flags = excluded.flags,
                        findings = excluded.findings, dismissed = excluded.dismissed,
                        verdict = excluded.verdict, summary = excluded.summary,
                        sensitive = excluded.sensitive, model = excluded.model,
                        prompt_version = excluded.prompt_version, error = excluded.error,
                        attempts = excluded.attempts, reviewed_at = now()
                    """
                ),
                {
                    "id": uuid.uuid4(),
                    "sid": uuid.UUID(row.session_id),
                    "agent": row.agent,
                    "title": row.title,
                    "parent": uuid.UUID(row.parent_session_id) if row.parent_session_id else None,
                    "from_seq": row.from_seq,
                    "through_seq": row.through_seq,
                    "activity_at": row.activity_at,
                    "turns": row.turns,
                    "calls": row.calls,
                    "failed_calls": row.failed_calls,
                    "flags": json.dumps(row.flags),
                    "findings": json.dumps(row.findings),
                    "dismissed": json.dumps(row.dismissed),
                    "verdict": row.verdict,
                    "summary": row.summary,
                    "sensitive": row.sensitive,
                    "model": row.model,
                    "prompt_version": row.prompt_version,
                    "error": row.error,
                    "attempts": row.attempts,
                },
            )

    async def reviews_between(
        self, ctx: SessionContext, start: datetime, end: datetime
    ) -> list[ReviewRow]:
        """Every stored review whose stretch's last turn falls in [start, end)."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        """
                        SELECT session_id::text AS session_id, agent, title,
                               parent_session_id::text AS parent_session_id, from_seq,
                               through_seq, activity_at, turns, calls, failed_calls, flags,
                               findings, dismissed, verdict, summary, sensitive, model,
                               prompt_version, error, attempts
                        FROM app.tool_reviews
                        WHERE activity_at >= :start AND activity_at < :end
                        ORDER BY activity_at
                        """
                    ),
                    {"start": start, "end": end},
                )
            ).mappings()
            return [
                ReviewRow(
                    session_id=r["session_id"],
                    agent=r["agent"],
                    title=r["title"],
                    parent_session_id=r["parent_session_id"],
                    from_seq=int(r["from_seq"]),
                    through_seq=int(r["through_seq"]),
                    activity_at=r["activity_at"],
                    turns=int(r["turns"]),
                    calls=int(r["calls"]),
                    failed_calls=int(r["failed_calls"]),
                    flags=list(r["flags"] or ()),
                    findings=list(r["findings"] or ()),
                    dismissed=list(r["dismissed"] or ()),
                    verdict=r["verdict"],
                    summary=r["summary"],
                    sensitive=bool(r["sensitive"]),
                    model=r["model"],
                    prompt_version=r["prompt_version"],
                    error=r["error"],
                    attempts=int(r["attempts"]),
                )
                for r in rows
            ]

    async def person_names(self, ctx: SessionContext) -> list[str]:
        """Every name the box knows a person by: Person entities' names and aliases, and the
        person subjects. The report's scrubber masks each of them."""
        async with scoped_session(self._maker, ctx) as session:
            rows = await session.execute(
                text(
                    """
                    SELECT e.canonical_name AS name FROM app.entities e
                     WHERE e.kind = 'Person' AND e.merged_into_id IS NULL
                    UNION
                    SELECT a.alias FROM app.entity_aliases a
                      JOIN app.entities e ON e.id = a.entity_id
                     WHERE e.kind = 'Person'
                    UNION
                    SELECT s.display_name FROM app.subjects s WHERE s.kind = 'person'
                    """
                )
            )
            return [str(r[0]) for r in rows if r[0]]

    async def save_report(self, ctx: SessionContext, report: Report) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    """
                    INSERT INTO app.tool_review_reports
                        (week_start, week_end, body_md, stats, session_id)
                    VALUES (:start, :end, :body, cast(:stats AS jsonb), :sid)
                    ON CONFLICT (week_start) DO UPDATE SET
                        week_end = excluded.week_end, body_md = excluded.body_md,
                        stats = excluded.stats, session_id = excluded.session_id,
                        created_at = now(),
                        -- A report delivered into a new chat is announced again.
                        announced_at = CASE
                            WHEN excluded.session_id IS DISTINCT FROM
                                 app.tool_review_reports.session_id
                            THEN NULL ELSE app.tool_review_reports.announced_at END
                    """
                ),
                {
                    "start": report.week_start,
                    "end": report.week_end,
                    "body": report.body_md,
                    "stats": json.dumps(report.stats),
                    "sid": uuid.UUID(report.session_id) if report.session_id else None,
                },
            )

    async def unannounced(self, ctx: SessionContext) -> list[Report]:
        """Delivered reports the owner has not been notified of yet: the worker writes them
        and only the web process holds the owner's notification feed."""
        return await self._reports(
            ctx, "WHERE session_id IS NOT NULL AND announced_at IS NULL", None, limit=10
        )

    async def mark_announced(self, ctx: SessionContext, report: Report) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.tool_review_reports SET announced_at = now()"
                    " WHERE week_start = :start AND session_id = :sid"
                ),
                {"start": report.week_start, "sid": uuid.UUID(report.session_id or "")},
            )

    async def report(self, ctx: SessionContext, week_start: date) -> Report | None:
        return next(iter(await self._reports(ctx, "WHERE week_start = :start", week_start)), None)

    async def latest_report(self, ctx: SessionContext) -> Report | None:
        return next(iter(await self._reports(ctx, "", None)), None)

    async def reports(self, ctx: SessionContext, limit: int = 52) -> list[Report]:
        """The stored reports, newest week first."""
        return await self._reports(ctx, "", None, limit)

    async def _reports(
        self, ctx: SessionContext, where: str, start: date | None, limit: int = 1
    ) -> list[Report]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT week_start, week_end, body_md, stats,"
                        " session_id::text AS session_id, created_at"
                        f" FROM app.tool_review_reports {where}"
                        " ORDER BY week_start DESC LIMIT :limit"
                    ),
                    {"start": start, "limit": limit} if start is not None else {"limit": limit},
                )
            ).mappings()
            return [
                Report(
                    week_start=r["week_start"],
                    week_end=r["week_end"],
                    body_md=r["body_md"],
                    stats=dict(r["stats"] or {}),
                    session_id=r["session_id"],
                    created_at=r["created_at"],
                )
                for r in rows
            ]
