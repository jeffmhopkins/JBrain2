"""A widget's Undo against real Postgres (WIDGET_HELPERS_PLAN.md §4.2, W4a): a code-only save
keeps the code it replaced; Undo puts it back once; a later code change or new sources leave no
Undo; and the column is written only under the widget's own firewall.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.widgets import Source, WidgetRefused, WidgetRepo, undo_time
from jbrain.db.session import scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_widgets_pg import (  # noqa: F401
    NOW,
    _chat,
    _owner,
    _save,
    repo,
    sessions,
)
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_a_code_only_save_can_be_undone_once(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, code="print(1)")).widget
    assert made.previous is None
    fixed = (await _save(repo, ctx, session_id, domain, code="print(2)")).widget
    assert undo_time(fixed) == NOW.isoformat()
    back = await repo.undo(ctx, session_id, made.id, now=NOW)
    assert back is not None and back.code == "print(1)" and back.previous is None
    # The owner's own turn wrote print(1), and the Undo says so still.
    assert back.code_by_owner is True
    with pytest.raises(WidgetRefused, match="nothing to undo"):
        await repo.undo(ctx, session_id, made.id, now=NOW)

    # A code change after the save leaves the Undo stale, and new sources leave none.
    await _save(repo, ctx, session_id, domain, code="print(3)")
    async with scoped_session(maker, ctx) as session:
        await session.execute(
            text("UPDATE app.chat_widgets SET code = 'print(4)' WHERE id = :id"), {"id": made.id}
        )
    with pytest.raises(WidgetRefused, match="changed again"):
        await repo.undo(ctx, session_id, made.id, now=NOW)
    other = (Source("far.json", "https://api.adsb.lol/v2/point/1/2/40"),)
    moved = (await _save(repo, ctx, session_id, domain, code="print(5)", sources=other)).widget
    assert moved.previous is None and undo_time(moved) is None


async def test_undo_stays_behind_its_widgets_firewall(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain, code="print(1)")).widget
    await _save(repo, health, session_id, domain, code="print(2)")
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert await repo.undo(other, session_id, made.id, now=NOW) is None
    kept = await repo.get(health, session_id, made.id)
    assert kept is not None and kept.code == "print(2)" and undo_time(kept) is not None
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, health) as session:
            await session.execute(
                text("UPDATE app.chat_widgets SET previous = '[1]' WHERE id = :id"),
                {"id": made.id},
            )
