"""Library copies carry their widget's research against real Postgres (WIDGET_HELPERS_PLAN.md
§3.6, W3b): a save copies the approved block and newest result; each run of the source widget
keeps every copy current while it carries the same block, and only within its own domain (RLS);
a copy saved before a block change keeps its last result; the library page's Refresh (which the
phone and share pages run) hands the code that result; a deleted source marks it stopped; and a
chat's copy reads its item's research without booking a helper.
"""

import json
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import read_context
from jbrain.agent.widgettools import WidgetRunner
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import maker  # noqa: F401
from tests.integration.test_widget_library_pg import (
    NOW,
    Box,
    Drawing,
    _save,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

BLOCK: dict[str, Any] = {
    "name": "outlook.json",
    "mode": "agent",
    "queries": ["ISS news today"],
    "brief": "Today's news about the space station",
    "fields": [{"key": "headline", "type": "string", "max": 100}],
    "rows": 3,
    "max_age_h": 24,
}


def _snap(headline: str) -> dict[str, Any]:
    return {
        "items": [{"headline": headline, "source": "nasa.gov"}],
        "hosts": ["nasa.gov"],
        "produced_at": NOW.isoformat(),
    }


@pytest.fixture
def box(maker: async_sessionmaker, tmp_path: Path) -> Box:  # noqa: F811
    return Box(maker, tmp_path)


async def _helped(box: Box, scoped: SessionContext, session_id: str, domain: str, widget, block):  # type: ignore[no-untyped-def]
    saved = await box.widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name=widget.name,
        # No sources: the Refresh below runs with no fetcher, and research needs none.
        sources=(),
        code="print(1)",
        pad=False,
        width=widget.width,
        theme=widget.theme,
        outright=True,
        now=NOW,
        controls=widget.controls,
        files=widget.files,
        title=widget.title,
        research=block,
    )
    return saved.widget


def _runner(box: Box, drawing: Drawing) -> WidgetRunner:
    return WidgetRunner(
        box.widgets,
        None,
        drawing,  # type: ignore[arg-type]
        drawing,  # type: ignore[arg-type]
        box.maker,
        box.blobs,
        box.images,
    )


async def test_a_copy_carries_the_result_its_widgets_runs_keep_current(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    plain = await box.widget(owner, session_id, scoped, domain, with_file=False)
    widget = await _helped(box, scoped, session_id, domain, plain, BLOCK)
    assert await box.widgets.record_research(scoped, widget.id, _snap("first"))
    widget = await box.widgets.get(scoped, session_id, widget.id)
    assert widget is not None
    item = await _save(box, owner, widget)
    assert item.research == BLOCK and item.research_snapshot == _snap("first")

    # A run of the widget updates the copy, under the chat's own context, without the fill's
    # reasoning or the run's error, which are the helper chat's to show.
    thought = {**_snap("second"), "fill_reasoning": "I think", "error": "e"}
    assert await box.widgets.record_research(scoped, widget.id, thought)
    got = await box.repo.get(owner, item.id)
    assert got is not None and got.research_snapshot == _snap("second")

    # The library page's Refresh (the phone's and share pages' redraw) hands the code that file.
    drawing = Drawing()
    _, error = await box.library.refresh(owner, item.id, _runner(box, drawing))
    assert error is None
    [call] = drawing.calls
    assert json.loads(call["artifacts"]["outlook.json"])["items"][0]["headline"] == "second"
    meta = json.loads(call["artifacts"]["meta.json"])
    assert meta["research_missing"] is False and meta["research_stopped"] is False

    # A chat's copy of the item reads its research, and books no helper of its own.
    other_sid, other, other_domain = await box.chat(owner, ())
    copy = await box.library.add(
        owner, got, other_sid, other, other_domain, approved_by="owner_turn", now=NOW
    )
    assert copy.research is None and copy.library_id == item.id
    carried = await box.widgets.library_research(other, item.id)
    assert carried is not None and carried[0] == BLOCK
    assert carried[1] == _snap("second")
    helpers = await box.widgets.helpers(owner)

    # A changed block stops feeding a copy saved before it (no result of another shape), and
    # the copy says its helper stopped.
    changed = dict(BLOCK, rows=5)
    widget = await _helped(box, scoped, session_id, domain, widget, changed)
    assert await box.widgets.record_research(scoped, widget.id, _snap("third"))
    kept = await box.repo.get(owner, item.id)
    assert kept is not None
    assert kept.research_snapshot == {**_snap("second"), "stopped": True}
    # Its block back, the next run feeds it again, live.
    widget = await _helped(box, scoped, session_id, domain, widget, BLOCK)
    assert await box.widgets.record_research(scoped, widget.id, _snap("again"))
    back = await box.repo.get(owner, item.id)
    assert back is not None and back.research_snapshot == _snap("again")
    assert await box.widgets.helpers(owner) == helpers

    # Once its widget is gone, the copy says its helper stopped.
    assert await box.widgets.delete(scoped, session_id, widget.name)
    gone = await box.repo.get(owner, item.id)
    assert gone is not None and gone.research_snapshot == {**_snap("again"), "stopped": True}
    carried = await box.widgets.library_research(other, item.id)
    assert carried is not None and carried[1] == {**_snap("again"), "stopped": True}


async def test_a_copys_research_stays_behind_its_domains_firewall(box: Box) -> None:
    pid, owner = await box.owner()
    health_sid, health, health_domain = await box.chat(owner, ("health",))
    plain = await box.widget(owner, health_sid, health, health_domain, with_file=False)
    fixed = dict(BLOCK, mode="fixed")
    widget = await _helped(box, health, health_sid, health_domain, plain, fixed)
    assert await box.widgets.record_research(health, widget.id, _snap("walled"))
    widget = await box.widgets.get(health, health_sid, widget.id)
    assert widget is not None
    item = await _save(box, owner, widget)
    assert item.domain_code == "health" and item.research_snapshot == _snap("walled")
    # No other domain's context reads the copy's research, or writes it through a run.
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert await box.widgets.library_research(other, item.id) is None
        assert not await box.widgets.record_research(other, widget.id, _snap("tampered"))
        async with scoped_session(box.maker, other) as session:
            await session.execute(
                text("UPDATE app.widget_library SET research_snapshot = '{}' WHERE id = :id"),
                {"id": item.id},
            )
    still = await box.repo.get(owner, item.id)
    assert still is not None and still.research_snapshot == _snap("walled")
    for bad in (
        "UPDATE app.widget_library SET research = '[1]' WHERE id = :id",
        "UPDATE app.widget_library SET research_snapshot = jsonb_build_object('r',"
        " repeat('a', 140000)) WHERE id = :id",
    ):
        with pytest.raises(IntegrityError):
            async with scoped_session(box.maker, health) as session:
                await session.execute(text(bad), {"id": item.id})
