"""Migration 0317 against real Postgres: the tool-use review's queue, verdicts and reports.

The mandatory RLS isolation test for `tool_reviews` and `tool_review_reports` (CLAUDE.md
rule 3): both are owner-only. Also the queue's semantics, which only SQL can prove: a
conversation's answered turns are pending until a review covers them, a failed review is
retried until its attempts run out, later turns become a new stretch, and the report's own
chat is never queued.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.db.session import SessionContext, scoped_session
from jbrain.toolreview.repo import MAX_ATTEMPTS, REPORT_ORIGIN, Report, ReviewRow, ToolReviewRepo
from tests.conftest import docker_available
from tests.integration.test_growbot_rls import NON_OWNERS
from tests.integration.test_rls import OWNER, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import _owner_principal, maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_STEP = {"name": "search_notes", "ok": False, "summary": "bad date", "args": {"since": "June"}}


async def _owner(maker: async_sessionmaker) -> SessionContext:  # noqa: F811
    return SessionContext(principal_id=await _owner_principal(maker), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker,  # noqa: F811
    owner: SessionContext,
    *,
    origin: str | None = None,
    exchanges: int = 1,
) -> str:
    session = await AgentSessionRepo(maker).create(
        owner, domain_scopes=[], title="Find it", agent="jerv", origin=origin
    )
    transcript = AgentTranscript(maker)
    for i in range(exchanges):
        await transcript.record_exchange(
            owner,
            session_id=session.id,
            run_id=None,
            user_text=f"find it {i}",
            assistant_text="here",
            tools=[_STEP],
        )
    return session.id


async def _db_now(maker: async_sessionmaker) -> datetime:  # noqa: F811
    # The database's clock, which stamps the turns, so no skew lets an earlier test's in.
    async with scoped_session(maker, OWNER) as session:
        return (await session.execute(text("SELECT clock_timestamp()"))).scalar_one()


def _window(since: datetime) -> tuple[datetime, datetime]:
    """(before, since) for one test: the module shares a database, so each test reads only the
    turns it wrote after `since`, never an earlier test's."""
    return datetime.now(UTC) + timedelta(minutes=1), since


def _row(sid: str, from_seq: int, through_seq: int, **kw: object) -> ReviewRow:
    base: dict[str, object] = {
        "session_id": sid,
        "agent": "jerv",
        "title": "Find it",
        "from_seq": from_seq,
        "through_seq": through_seq,
        "activity_at": datetime.now(UTC),
        "turns": 1,
        "calls": 1,
        "failed_calls": 1,
        "flags": [{"code": "failed", "turn": 1, "call": 1, "detail": "bad date"}],
        "findings": [{"call": 1, "category": "bad_arguments", "tool": "search_notes"}],
        "dismissed": [],
        "verdict": "problems",
        "summary": "s",
        "sensitive": False,
        "model": "qwen4",
        "prompt_version": "v1",
    }
    return ReviewRow(**{**base, **kw})  # type: ignore[arg-type]


async def test_the_queue_covers_each_stretch_once(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = ToolReviewRepo(maker)
    mark = await _db_now(maker)
    sid = await _chat(maker, owner)
    await _chat(maker, owner, origin=REPORT_ORIGIN)
    before, since = _window(mark)

    (pending,) = await repo.pending(owner, before=before, since=since)
    assert pending.session_id == sid and pending.through_seq > pending.from_seq
    assert await repo.pending_count(owner, before=before, since=since) == 1
    assert await repo.pending(owner, before=since, since=since - timedelta(days=1)) == []

    conv = await repo.load(owner, pending)
    assert conv is not None
    assert [t.role for t in conv.turns] == ["user", "assistant"]
    assert conv.turns[1].tools[0]["name"] == "search_notes"
    assert conv.first_call == 1 and conv.attempts == 0 and conv.prior_summary == ""

    await repo.save(owner, _row(sid, pending.from_seq, pending.through_seq))
    assert await repo.pending(owner, before=before, since=since) == []

    # A later exchange is a new stretch, numbered after the calls already reviewed.
    await AgentTranscript(maker).record_exchange(
        owner, session_id=sid, run_id=None, user_text="again", assistant_text="ok", tools=[_STEP]
    )
    (later,) = await repo.pending(
        owner, before=datetime.now(UTC) + timedelta(minutes=1), since=since
    )
    assert later.from_seq > pending.through_seq
    conv = await repo.load(owner, later)
    assert conv is not None and conv.first_call == 2 and conv.prior_summary == "s"


async def test_a_failed_review_is_retried_until_its_attempts_run_out(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = ToolReviewRepo(maker)
    mark = await _db_now(maker)
    sid = await _chat(maker, owner)
    before, since = _window(mark)
    (pending,) = await repo.pending(owner, before=before, since=since)
    for attempt in range(1, MAX_ATTEMPTS):
        await repo.save(
            owner,
            _row(sid, pending.from_seq, pending.through_seq, verdict="error", attempts=attempt),
        )
        # A failed read rests for 12 hours, so a broken model doesn't spend every attempt in
        # one night; backdating the row stands in for that wait.
        assert await repo.pending(owner, before=before, since=since) == []
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text(
                    "UPDATE app.tool_reviews SET reviewed_at = now() - interval '13 hours'"
                    " WHERE session_id = :s"
                ),
                {"s": uuid.UUID(sid)},
            )
        assert [p.session_id for p in await repo.pending(owner, before=before, since=since)] == [
            sid
        ]
        conv = await repo.load(owner, pending)
        assert conv is not None and conv.attempts == attempt
    await repo.save(
        owner,
        _row(sid, pending.from_seq, pending.through_seq, verdict="error", attempts=MAX_ATTEMPTS),
    )
    assert await repo.pending(owner, before=before, since=since) == []
    async with scoped_session(maker, owner) as session:
        count = (
            await session.execute(
                text("SELECT count(*) FROM app.tool_reviews WHERE session_id = :s"),
                {"s": uuid.UUID(sid)},
            )
        ).scalar_one()
    assert count == 1  # every retry replaced its own row


async def test_reviews_and_reports_round_trip(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = ToolReviewRepo(maker)
    mark = await _db_now(maker)
    sid = await _chat(maker, owner)
    before, since = _window(mark)
    (pending,) = await repo.pending(owner, before=before, since=since)
    row = _row(sid, pending.from_seq, pending.through_seq, parent_session_id=sid)
    await repo.save(owner, row)
    (got,) = await repo.reviews_between(owner, since, before)
    assert got.findings == row.findings and got.flags == row.flags
    assert got.parent_session_id == sid and got.verdict == "problems"
    assert await repo.reviews_between(owner, before, before + timedelta(days=1)) == []

    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.tool_review_reports"))
    for week in (date(2026, 11, 30), date(2026, 12, 7)):
        await repo.save_report(
            owner,
            Report(
                week, week + timedelta(days=6), f"# {week}", {"calls": 1}, sid, datetime.now(UTC)
            ),
        )
    await repo.save_report(
        owner,
        Report(date(2026, 12, 7), date(2026, 12, 13), "# again", {}, None, datetime.now(UTC)),
    )
    latest = await repo.latest_report(owner)
    assert latest is not None and latest.body_md == "# again" and latest.session_id is None
    older = await repo.report(owner, date(2026, 11, 30))
    assert older is not None and older.stats == {"calls": 1} and older.session_id == sid
    assert [r.week_start for r in await repo.reports(owner)] == [
        date(2026, 12, 7),
        date(2026, 11, 30),
    ]
    # Only a delivered report waits to be announced, and only until it is.
    (waiting,) = await repo.unannounced(owner)
    assert waiting.week_start == date(2026, 11, 30)
    await repo.mark_announced(owner, waiting)
    assert await repo.unannounced(owner) == []
    # Delivered again into the same chat: already announced. Into a new chat: announced again.
    await repo.save_report(owner, waiting)
    assert await repo.unannounced(owner) == []
    other = await _chat(maker, owner)
    await repo.save_report(owner, replace(waiting, session_id=other))
    assert [r.session_id for r in await repo.unannounced(owner)] == [other]


async def test_person_names_come_from_subjects(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.subjects (id, display_name, kind) VALUES"
                " (gen_random_uuid(), 'Quorra', 'person'),"
                " (gen_random_uuid(), 'Doorbell', 'device')"
            )
        )
    names = await ToolReviewRepo(maker).person_names(owner)
    assert "Quorra" in names and "Doorbell" not in names


async def test_both_tables_are_owner_only(maker: async_sessionmaker) -> None:  # noqa: F811
    owner = await _owner(maker)
    repo = ToolReviewRepo(maker)
    mark = await _db_now(maker)
    sid = await _chat(maker, owner)
    before, since = _window(mark)
    (pending,) = await repo.pending(owner, before=before, since=since)
    await repo.save(owner, _row(sid, pending.from_seq, pending.through_seq))
    report = Report(date(2026, 12, 7), date(2026, 12, 13), "# r", {}, None, datetime.now(UTC))
    await repo.save_report(owner, report)
    for ctx in NON_OWNERS:
        assert await repo.reviews_between(ctx, since, before) == [], ctx
        assert await repo.latest_report(ctx) is None, ctx
        assert await repo.reports(ctx) == [], ctx
        with pytest.raises(DBAPIError):
            await repo.save(ctx, _row(sid, pending.through_seq + 100, pending.through_seq + 101))
        with pytest.raises(DBAPIError):
            await repo.save_report(ctx, report)
        async with scoped_session(maker, ctx) as session:
            for table in ("tool_reviews", "tool_review_reports"):
                gone = await session.execute(text(f"DELETE FROM app.{table}"))
                assert gone.rowcount == 0, (table, ctx)  # type: ignore[attr-defined]
    assert len(await repo.reviews_between(owner, since, before)) == 1
    assert await repo.latest_report(owner) is not None


async def test_a_sub_agents_firewalled_reads_reach_its_parents_review(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    owner = await _owner(maker)
    repo = ToolReviewRepo(maker)
    mark = await _db_now(maker)
    parent = await _chat(maker, owner)
    sessions = AgentSessionRepo(maker)
    child = await sessions.create(
        owner, domain_scopes=["health"], agent="jerv", parent_session_id=parent, depth=1
    )
    grandchild = await sessions.create(
        owner, domain_scopes=[], agent="jerv", parent_session_id=child.id, depth=2
    )
    labs = {"name": "read_labs", "ok": True, "sources": [{"domain": "health"}]}
    await AgentTranscript(maker).record_exchange(
        owner,
        session_id=grandchild.id,
        run_id=None,
        user_text="read the labs",
        assistant_text="done",
        tools=[labs],
    )
    before, since = _window(mark)
    pending = {p.session_id: p for p in await repo.pending(owner, before=before, since=since)}
    up = await repo.load(owner, pending[parent])
    assert up is not None and up.linked_scopes == ["health"]
    assert [labs] in up.earlier_tools
    down = await repo.load(owner, pending[grandchild.id])
    assert down is not None and "health" in down.linked_scopes
    assert [_STEP] in down.earlier_tools
