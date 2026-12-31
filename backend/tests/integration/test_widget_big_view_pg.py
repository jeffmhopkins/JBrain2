"""A widget's big view against real Postgres (WIDGET_HELPERS_PLAN.md §4.3, W4c): a shown canvas
figure that names its widget becomes the card's big view, the newest one wins, and the column is
written only under the widget's own firewall.
"""

import uuid

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.widgets import WidgetRepo
from tests.conftest import docker_available
from tests.integration.test_chat_widgets_pg import (  # noqa: F401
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


async def test_the_newest_shown_figure_is_the_big_view(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, code="print(1)")).widget
    assert made.big_view_id is None
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    assert await repo.set_big_view(ctx, session_id, made.name, first)
    assert await repo.set_big_view(ctx, session_id, made.name, second)
    kept = await repo.get(ctx, session_id, made.id)
    assert kept is not None and kept.big_view_id == second
    assert not await repo.set_big_view(ctx, session_id, "no-such-widget", first)


async def test_the_big_view_stays_behind_its_widgets_firewall(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain, code="print(1)")).widget
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert not await repo.set_big_view(other, session_id, made.name, str(uuid.uuid4()))
    kept = await repo.get(health, session_id, made.id)
    assert kept is not None and kept.big_view_id is None
