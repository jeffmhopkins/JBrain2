"""The box-wide views of widgets and watches against real Postgres (WIDGETS_PLAN.md §7, W4): the
Tasks page's *Watching* listing and the debug console's `/api/debug/widgets` and
`/api/debug/watches`. Both read under the owner's whole context, so a health chat's watch is
listed there and under no narrower context (the firewall CLAUDE.md rule 3 asks of every read),
an ended watch shows only within the window asked for, and the debug routes refuse any caller
without a live debug token.
"""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.watchalerts import Counts
from jbrain.agent.watches import RunOutcome, WatchRepo
from jbrain.agent.widgets import WidgetRepo
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_rls import (  # noqa: F401
    UNSCOPED,
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)
from tests.integration.test_turn_attachments_rls import maker  # noqa: F401
from tests.integration.test_widget_watches_pg import (
    _now,
    _owner,
    _set,
    _widget_in,
    sessions,  # noqa: F401
    watches,  # noqa: F401
    widgets,  # noqa: F401
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


async def test_the_box_listing_sees_every_domain_only_under_the_whole_owner_context(
    widgets: WidgetRepo,  # noqa: F811
    watches: WatchRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    sid, health, domain, w = await _widget_in(widgets, sessions, owner, ("health",))
    made = await _set(watches, health, sid, domain, w.id)
    now = _now()
    listed = await watches.listed(owner, now=now)
    mine = next(item for item in listed if item.watch.id == made.id)
    assert (mine.widget_name, mine.domain, mine.agent) == ("airspace-sweep", "health", "curator")
    assert mine.watch.state(now) == "watching"
    assert [wd.name for wd, _, dom in await widgets.listed(owner) if wd.id == w.id] == [
        "airspace-sweep"
    ]
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert made.id not in [i.watch.id for i in await watches.listed(other, now=now)]
        assert w.id not in [wd.id for wd, _, _ in await widgets.listed(other)]
    # The chat's own narrowed context sees its own.
    assert made.id in [i.watch.id for i in await watches.listed(health, now=now)]


async def test_an_ended_watch_is_listed_only_inside_the_window(
    widgets: WidgetRepo,  # noqa: F811
    watches: WatchRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    sid, scoped, domain, w = await _widget_in(widgets, sessions, owner, name="countdown")
    made = await _set(watches, scoped, sid, domain, w.id)
    now = _now()
    assert await watches.stop(scoped, sid, made.id, now=now) is not None
    assert made.id not in [i.watch.id for i in await watches.listed(owner, now=now)]
    recent = await watches.listed(owner, now=now, ended_since=now - timedelta(hours=1))
    assert made.id in [i.watch.id for i in recent]
    later = await watches.listed(owner, now=now, ended_since=now + timedelta(minutes=1))
    assert made.id not in [i.watch.id for i in later]


async def test_the_debug_console_reads_why_a_watch_did_or_didnt_fire(
    database_url: str,  # noqa: F811
    widgets: WidgetRepo,  # noqa: F811
    watches: WatchRepo,  # noqa: F811
    sessions: AgentSessionRepo,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Any,
) -> None:
    _, owner = await _owner(maker)
    sid, health, domain, w = await _widget_in(widgets, sessions, owner, ("health",), name="pulse")
    made = await _set(watches, health, sid, domain, w.id)
    now = _now()
    stamp = (now - timedelta(minutes=2)).isoformat()
    state = {"N100DZ": {"fired": "push", "last_push": stamp}}
    counts = Counts(now.date(), 3, 1)
    await watches.record(
        health,
        made.id,
        RunOutcome(error="source near.json answered 503", alert_state=state, counts=counts),
    )
    await widgets.record_run(health, w.id, now=now, error="x" * 400)
    debug_key, _ = await service.mint_capability(SqlAuthRepo(maker), "claude", ttl_hours=1)
    # No sandbox, so no watch lane: the watch is due now, and a lane started by the app would
    # rerun the widget against an unreachable sandbox and overwrite the errors set above.
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=database_url,
            debug_access_enabled=True,
            blob_dir=str(tmp_path),
            pysandbox_url="",
        )
    )
    dbg = {"Authorization": f"Bearer {debug_key}"}
    with TestClient(app) as client:
        for path in ("/api/debug/widgets", "/api/debug/watches"):
            assert client.get(path).status_code == 401
            assert client.get(path, headers={"Authorization": "Bearer nope"}).status_code == 401
        got = client.get("/api/debug/watches", headers=dbg)
        assert got.status_code == 200, got.text
        body = got.json()
        assert body["caps"]["on_box"]["open"] >= 1 and body["caps"]["on_box"]["max"] == 10
        assert body["caps"]["per_chat"]["open"][sid] == 1
        row = next(r for r in body["watches"] if r["id"] == made.id)
        assert (row["domain"], row["widget"]["name"], row["state"]) == (
            "health",
            "pulse",
            "watching",
        )
        assert row["last_error"] == "source near.json answered 503"
        assert row["failures_in_row"] == 1 and row["failing"] is False
        assert row["why"].startswith(("due now", "next run"))
        key = row["alert_keys"]["N100DZ"]
        assert key["fired"] == "push" and "push" in key["cooling_until"]
        assert "wake" not in key["cooling_until"]
        # The day's counts are the owner's calendar day; with no zone set that is UTC's.
        if row["today"]["day"] == now.date().isoformat():
            assert row["today"]["pushes_left"] == 9 and row["today"]["wakes_left"] == 3
        assert client.get("/api/debug/watches", headers=dbg, params={"limit": 0}).status_code == 422
        await watches.pause(health, sid, made.id, now=now)
        paused = client.get("/api/debug/watches", headers=dbg).json()
        assert next(r for r in paused["watches"] if r["id"] == made.id)["why"] == "paused"

        got = client.get("/api/debug/widgets", headers=dbg)
        assert got.status_code == 200, got.text
        wrow = next(r for r in got.json()["widgets"] if r["id"] == w.id)
        assert wrow["chat"]["id"] == sid and wrow["domain"] == "health"
        assert wrow["sources"] == [{"name": "near.json", "host": "api.adsb.lol"}]
        assert len(wrow["last_error"]) == 201
