"""C3's turn bookkeeping against real Postgres (CODER_SESSIONS_PLAN §5 C3).

`coder_sandboxes` gained no table and no column in C3 (0280 already carries `acp_session_id`,
`turn_start_seq` and `turn_open_until`); what is new is how the runner writes them, so this
checks those writes round-trip for the owner and stay invisible and unwritable to anyone
else (CLAUDE.md rule 3): a Coder chat found by its session, a turn opened only on a running
row, its window moved and closed, the ACP session id kept. And the run log's two Coder
reads: a `coder` run is listed by `open_runs` while running and is never touched by the
stranded-run reaper, whose kinds are jerv's; the owner's question is stored ahead of its
answer (`record_user`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.transcript_store import AgentTranscript
from jbrain.coder.registry import new_sid
from jbrain.coder.secrets import new_token
from jbrain.coder.sessions import SandboxRepo, owner_ctx
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_coder_sandboxes_rls import _create, _owner_id
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_a_turn_opens_moves_and_closes_on_a_running_row(maker: async_sessionmaker) -> None:
    SID = new_sid()  # the tests share one database: each needs its own row
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    await _create(repo, owner, SID, new_token())
    row = await repo.get(ctx, SID)
    assert row is not None and row.session_id is not None
    until = datetime.now(UTC) + timedelta(minutes=30)

    # Only a running row takes a turn.
    assert await repo.open_turn(ctx, SID, start_seq=41, until=until) == 0
    assert await repo.mark_running(ctx, SID, "10.230.0.40") == 1
    assert await repo.open_turn(ctx, SID, start_seq=41, until=until) == 1
    found = await repo.by_session(ctx, row.session_id)
    assert found is not None and found.sid == SID
    assert found.turn_start_seq == 41 and found.turn_open_until is not None

    later = until + timedelta(minutes=5)
    await repo.set_turn_open_until(ctx, SID, later)
    await repo.set_acp_session(ctx, SID, "ses_abc")
    moved = await repo.get(ctx, SID)
    assert moved is not None and moved.turn_open_until == later
    assert moved.acp_session_id == "ses_abc"

    grace = datetime.now(UTC) + timedelta(minutes=2)
    await repo.close_turn(ctx, SID, grace)
    closed = await repo.get(ctx, SID)
    assert closed is not None and closed.turn_start_seq is None
    assert closed.turn_open_until == grace

    # A stop clears the turn with the rest of the session's secrets.
    await repo.open_turn(ctx, SID, start_seq=50, until=until)
    await repo.revoke(ctx, SID, state="stopped", reason="owner")
    stopped = await repo.get(ctx, SID)
    assert stopped is not None and stopped.turn_start_seq is None
    assert stopped.turn_open_until is None
    assert await repo.open_turn(ctx, SID, start_seq=51, until=until) == 0


async def test_a_non_owner_cannot_see_or_move_a_turn(maker: async_sessionmaker) -> None:
    SID = new_sid()  # the tests share one database: each needs its own row
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    await _create(repo, owner, SID, new_token())
    await repo.mark_running(ctx, SID, "10.230.0.40")
    row = await repo.get(ctx, SID)
    assert row is not None and row.session_id is not None
    until = datetime.now(UTC) + timedelta(minutes=30)

    assert await repo.by_session(NON_OWNER, row.session_id) is None
    assert await repo.open_turn(NON_OWNER, SID, start_seq=9, until=until) == 0
    await repo.set_turn_open_until(NON_OWNER, SID, until)
    await repo.set_acp_session(NON_OWNER, SID, "ses_evil")
    await repo.close_turn(NON_OWNER, SID, until)
    untouched = await repo.get(ctx, SID)
    assert untouched is not None and untouched.acp_session_id is None
    assert untouched.turn_start_seq is None
    assert untouched.turn_open_until is not None and untouched.turn_open_until < until


async def test_coder_runs_are_listed_and_never_reaped(maker: async_sessionmaker) -> None:
    SID = new_sid()  # the tests share one database: each needs its own row
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    await _create(repo, owner, SID, new_token())
    row = await repo.get(ctx, SID)
    assert row is not None and row.session_id is not None
    log = AgentRunLog(maker)
    run_id = await log.start(ctx, session_id=row.session_id, prompt_version="coder-1", kind="coder")
    assert await log.open_runs(ctx, kind="coder") == [(run_id, row.session_id)]
    assert await log.open_runs(ctx, kind="agent") == []
    assert await log.open_runs(NON_OWNER, kind="coder") == []

    # Age the run past any reaper threshold: the reaper's kinds are jerv's, never `coder`.
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text("UPDATE app.runs SET started_at = now() - interval '2 days' WHERE id = :id"),
            {"id": run_id},
        )
    await log.reap_stranded(ctx, older_than_seconds=60)
    assert await log.open_runs(ctx, kind="coder") == [(run_id, row.session_id)]

    await log.finish(
        ctx, run_id, status="done", stop_reason="end_turn", step_count=0, cost_tokens=0
    )
    assert await log.open_runs(ctx, kind="coder") == []


async def test_the_question_is_stored_ahead_of_its_answer(maker: async_sessionmaker) -> None:
    SID = new_sid()  # the tests share one database: each needs its own row
    owner = await _owner_id(maker)
    ctx = owner_ctx(owner)
    repo = SandboxRepo(maker)
    await _create(repo, owner, SID, new_token())
    row = await repo.get(ctx, SID)
    assert row is not None and row.session_id is not None
    log = AgentRunLog(maker)
    run_id = await log.start(ctx, session_id=row.session_id, prompt_version="coder-1", kind="coder")
    transcript = AgentTranscript(maker)
    await transcript.record_user(
        ctx, session_id=row.session_id, run_id=run_id, user_text="fix the bug"
    )
    await transcript.record_answer(
        ctx,
        session_id=row.session_id,
        run_id=run_id,
        assistant_text="done",
        tools=[],
        reasoning="",
    )
    turns = await transcript.load(ctx, row.session_id)
    assert [(t.role, t.content) for t in turns] == [("user", "fix the bug"), ("assistant", "done")]
