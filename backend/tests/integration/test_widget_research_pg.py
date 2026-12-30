"""Widget research helpers against real Postgres (WIDGET_HELPERS_PLAN.md §3, W2b): the block is
asked and allowed like a source, under the same digest (round-tripped through jsonb); the
snapshot is written under the widget's own firewall; the box-wide count of helpers; and the
helper's chat goes with its widget.
"""

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.widgets import WidgetRepo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_widgets_pg import (  # noqa: F401
    NEAR,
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

BLOCK: dict[str, Any] = {
    "name": "outlook.json",
    "mode": "agent",
    "queries": ["NVDA stock news today"],
    "brief": "Today's top stories about NVDA",
    "fields": [
        {"key": "headline", "type": "string", "max": 100},
        {"key": "stance", "type": "enum", "values": ["up", "down", "mixed"]},
    ],
    "rows": 3,
    "max_age_h": 24,
}


async def _save_helped(
    repo: WidgetRepo,  # noqa: F811
    ctx: SessionContext,
    session_id: str,
    domain: str,
    *,
    research: dict[str, Any] | None,
    outright: bool,
    name: str = "stocks",
    pad: bool = False,
):  # type: ignore[no-untyped-def]
    return await repo.save(
        ctx,
        session_id,
        domain_code=domain,
        name=name,
        sources=NEAR,
        code="print(1)",
        pad=pad,
        width=720,
        theme="dark",
        outright=outright,
        now=NOW,
        research=research,
    )


async def test_a_helper_is_asked_and_allowed_under_the_cards_digest(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, name="stocks")).widget
    asked = await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=False)
    assert asked.outcome == "asked"
    # Read back through jsonb, whose key order differs from the save's: the same digest.
    waiting = await repo.get(ctx, session_id, made.id)
    assert waiting is not None and waiting.research is None
    assert waiting.asked_research == BLOCK and waiting.digest == asked.widget.digest
    done = await repo.approve(ctx, session_id, made.id, digest=waiting.digest, now=NOW)
    assert done is not None and done.research == BLOCK and not done.waiting
    # Removing it is asked too, and "none" is a value the ask carries.
    await _save_helped(repo, ctx, session_id, domain, research=None, outright=False)
    removing = await repo.get(ctx, session_id, made.id)
    assert removing is not None and removing.asked_research is None
    assert removing.research == BLOCK
    assert await repo.decline(ctx, session_id, made.id, digest=removing.digest) == "kept"
    kept = await repo.get(ctx, session_id, made.id)
    assert kept is not None and kept.research == BLOCK and kept.proposed_research is None


async def test_the_snapshot_is_written_only_under_its_widgets_firewall(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    # A health chat's widget: no other domain's context writes its snapshot.
    health_sid, health, health_domain = await _chat(repo, sessions, owner, ("health",))
    walled = (await _save(repo, health, health_sid, health_domain, name="walled")).widget
    for other in (read_context(pid, ("general",)), UNSCOPED):
        await repo.record_research(other, walled.id, {"items": ["tampered"]})
        assert await repo.helpers(other) == await repo.helpers(other, besides=walled.id)
    after = await repo.get(health, health_sid, walled.id)
    assert after is not None and after.research_snapshot is None
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (
        await _save_helped(
            repo, ctx, session_id, domain, research=BLOCK, outright=True, name="firewalled"
        )
    ).widget
    snap = {"items": [{"headline": "h", "source": "a.com"}], "hosts": ["a.com"]}
    await repo.record_research(ctx, made.id, snap)
    got = await repo.get(ctx, session_id, made.id)
    assert got is not None and got.research_snapshot == snap
    for bad in (
        "UPDATE app.chat_widgets SET research_snapshot = '[1]' WHERE id = :id",
        "UPDATE app.chat_widgets SET research = '\"x\"' WHERE id = :id",
        "UPDATE app.chat_widgets SET proposed_research = jsonb_build_object('r', repeat('a', 9000))"
        " WHERE id = :id",
    ):
        with pytest.raises(IntegrityError):
            async with scoped_session(maker, ctx) as session:
                await session.execute(text(bad), {"id": made.id})


async def test_helpers_are_counted_and_the_helpers_chat_goes_with_its_widget(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    before = await repo.helpers(ctx)
    one = (
        await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=True, name="h1")
    ).widget
    await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=False, name="h2")
    assert await repo.helpers(ctx) == before + 2
    assert await repo.helpers(ctx, besides=one.id) == before + 1
    helper = await sessions.create(
        owner,
        domain_scopes=(),
        title="h1's helper",
        agent="research",
        parent_session_id=session_id,
        depth=1,
        no_memory=True,
    )
    await repo.record_research(ctx, one.id, {"items": []}, helper_session_id=helper.id)
    linked = await repo.get(ctx, session_id, one.id)
    assert linked is not None and linked.research_session_id == helper.id
    assert await repo.delete(ctx, session_id, "h1")
    assert await sessions.get(owner, helper.id) is None
    assert await repo.helpers(ctx) == before + 1


async def test_an_ask_without_a_block_counts_no_helper_and_a_new_block_drops_the_old_rows(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    before = await repo.helpers(ctx)
    plain = (await _save(repo, ctx, session_id, domain, name="plain")).widget
    # An ask that changes only the pad still carries `{"research": null}`: not a helper.
    await _save_helped(
        repo, ctx, session_id, domain, research=None, outright=False, name="plain", pad=True
    )
    asked = await repo.get(ctx, session_id, plain.id)
    assert asked is not None and asked.proposed_research == {"research": None}
    assert await repo.helpers(ctx) == before
    made = (
        await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=True, name="s")
    ).widget
    await repo.record_research(ctx, made.id, {"items": [{"headline": "old"}]})
    # The same block keeps its rows; another block's rows would read as current, so they go.
    await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=True, name="s")
    same = await repo.get(ctx, session_id, made.id)
    assert same is not None and same.research_snapshot == {"items": [{"headline": "old"}]}
    other = {**BLOCK, "brief": "Today's analyst view on NVDA"}
    await _save_helped(repo, ctx, session_id, domain, research=other, outright=True, name="s")
    changed = await repo.get(ctx, session_id, made.id)
    assert changed is not None and changed.research == other
    assert changed.research_snapshot is None


async def test_a_run_that_outlived_its_block_keeps_nothing(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (
        await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=True, name="r")
    ).widget
    assert await repo.record_research(ctx, made.id, {"items": [1]}, block=BLOCK)
    other = {**BLOCK, "brief": "Today's analyst view on NVDA"}
    await _save_helped(repo, ctx, session_id, domain, research=other, outright=True, name="r")
    # A run started under the old block lands after the change: it keeps nothing.
    assert not await repo.record_research(ctx, made.id, {"items": [2]}, block=BLOCK)
    got = await repo.get(ctx, session_id, made.id)
    assert got is not None and got.research_snapshot is None


async def test_a_helpers_chat_keeps_its_newest_runs_and_remove_takes_it_all(
    repo: WidgetRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    from jbrain.agent.runlog import AgentRunLog
    from jbrain.agent.transcript_store import AgentTranscript

    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (
        await _save_helped(repo, ctx, session_id, domain, research=BLOCK, outright=True, name="k")
    ).widget
    helper = await sessions.create(
        owner,
        domain_scopes=(),
        title="k's helper",
        agent="research",
        parent_session_id=session_id,
        depth=1,
        no_memory=True,
    )
    runlog, transcript = AgentRunLog(maker), AgentTranscript(maker)
    runs = []
    for i in range(4):
        run = await runlog.start(owner, session_id=helper.id, prompt_version="v")
        await transcript.record_user(owner, session_id=helper.id, run_id=run, user_text=f"q{i}")
        runs.append(run)
    assert await transcript.keep_last_runs(owner, helper.id, 2) == 2
    left = await transcript.load(owner, helper.id)
    assert [t.content for t in left] == ["q2", "q3"]
    listed = await runlog.session_runs(owner, helper.id, limit=14)
    assert len(listed) == 4
    await repo.record_research(ctx, made.id, {"items": []}, helper_session_id=helper.id)
    # An open ask only about the block has nothing left to ask once the helper is removed.
    other = {**BLOCK, "brief": "Today's analyst view on NVDA"}
    await _save_helped(repo, ctx, session_id, domain, research=other, outright=False, name="k")
    gone = await repo.drop_research(ctx, session_id, made.id, now=NOW)
    assert gone is not None and gone.proposed_research is None and not gone.waiting
    assert gone is not None and gone.research is None and gone.research_snapshot is None
    assert gone.research_session_id is None
    assert await sessions.get(owner, helper.id) is None
