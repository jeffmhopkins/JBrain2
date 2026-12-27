"""Widget watches against real Postgres (WIDGETS_PLAN.md §6, W3): a watch row rides
`chat_reminders`'s domain firewall (the RLS isolation CLAUDE.md rule 3 asks of a table's new
rows), the caps (3 a chat, 10 on the box counted across domains, one per widget), the ask and
its Allow bound to the card, the claim that runs a due watch once, pause, stop, expiry and its
told/untold split, the cascade from the widget, every reminder and future-task path skipping a
watch row, the `widget` run kind, and the render-when-viewed columns.
"""

import importlib.util
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.future_task_board import FutureTaskBoard
from jbrain.agent.futuretasktools import FutureTaskLaneRepo, FutureTaskRepo
from jbrain.agent.remindertools import ReminderRepo
from jbrain.agent.runlog import AgentRunLog
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.watchalerts import Counts
from jbrain.agent.watches import (
    MAX_ON_BOX,
    MAX_PER_CHAT,
    RunOutcome,
    StaleWatch,
    WatchRefused,
    WatchRepo,
)
from jbrain.agent.widgets import Source, StaleProposal, WidgetRepo
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_chat_widgets_pg import _chat, _owner, _save
from tests.integration.test_rls import (  # noqa: F401
    UNSCOPED,
    _admin_url,
    _Cluster,
    _pg_cluster,
    database_url,
)
from tests.integration.test_turn_attachments_rls import maker  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NEAR = (Source("near.json", "https://api.adsb.lol/v2/point/34.6/-120.6/30"),)


def _now() -> datetime:
    # The repo's open-watch reads compare `expires_at` with the caller's clock, and RLS'd rows
    # are written with the database's: a test clock near the real one keeps them agreeing.
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def widgets(maker: async_sessionmaker, sessions: AgentSessionRepo) -> WidgetRepo:  # noqa: F811
    return WidgetRepo(maker, sessions)


@pytest.fixture
async def watches(maker: async_sessionmaker) -> AsyncIterator[WatchRepo]:  # noqa: F811
    yield WatchRepo(maker)
    # The database is the module's: end every watch so the next test's box count starts clean.
    _, owner = await _owner(maker)
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "UPDATE app.chat_reminders SET canceled_at = now()"
                " WHERE kind = 'watch' AND fired_at IS NULL AND canceled_at IS NULL"
            )
        )


async def _widget_in(
    widgets: WidgetRepo,
    sessions: AgentSessionRepo,
    owner: SessionContext,
    scopes: tuple[str, ...] = ("general",),
    *,
    name: str = "airspace-sweep",
    outright: bool = True,
):  # type: ignore[no-untyped-def]
    session_id, scoped, domain = await _chat(widgets, sessions, owner, scopes)
    w = (await _save(widgets, scoped, session_id, domain, name=name, outright=outright)).widget
    return session_id, scoped, domain, w


async def _set(
    watches: WatchRepo,
    scoped: SessionContext,
    session_id: str,
    domain: str,
    widget_id: str,
    *,
    propose: bool = False,
    now: datetime | None = None,
    hours: float = 2,
    every: int = 120,
):  # type: ignore[no-untyped-def]
    now = now or _now()
    return await watches.set(
        scoped,
        session_id,
        domain_code=domain,
        widget_id=widget_id,
        every_seconds=every,
        expires_at=now + timedelta(hours=hours),
        push_when="a plane inside 10 nm",
        wake_when="a plane inside 5 nm",
        propose=propose,
        set_by="turn" if propose else "owner_turn",
        now=now,
    )


async def test_a_health_chats_watch_stays_behind_the_health_firewall(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain, w = await _widget_in(widgets, sessions, owner, ("health",))
    made = await _set(watches, health, session_id, domain, w.id)
    now = _now()
    assert (await watches.get(health, made.id)) is not None
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await watches.get(other, made.id) is None
        assert await watches.for_widget(other, w.id) is None
        assert await watches.chat(other, session_id) == []
        assert await watches.pause(other, session_id, made.id, now=now) is None
        assert await watches.stop(other, session_id, made.id, now=now) is None
        assert await watches.claim_due(other, now=now, limit=5) == []
        await watches.record(
            other, made.id, RunOutcome(error="tampered", alert_state={}, counts=Counts())
        )
        async with scoped_session(maker, other) as session:
            seen = await session.execute(
                text("SELECT push_when FROM app.chat_reminders WHERE id = :id"), {"id": made.id}
            )
            assert seen.first() is None
    after = await watches.get(health, made.id)
    assert after is not None and after.last_error is None and after.state(now) == "watching"


async def test_a_scoped_principal_cannot_stamp_a_watch_out_of_scope(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, _, _, w = await _widget_in(widgets, sessions, owner)
    with pytest.raises(ProgrammingError):
        await _set(watches, read_context(pid, ("general",)), session_id, "health", w.id)


async def test_caps_one_per_widget_three_a_chat_ten_on_the_box(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain = await _chat(widgets, sessions, owner, ("general",))
    made = []
    for i in range(MAX_PER_CHAT + 1):
        w = (await _save(widgets, scoped, session_id, domain, name=f"w{i}")).widget
        made.append(w)
    first = await _set(watches, scoped, session_id, domain, made[0].id)
    # The same widget again changes its watch in place rather than adding one.
    again = await _set(watches, scoped, session_id, domain, made[0].id, every=300)
    assert again.id == first.id and again.every_seconds == 300
    # A running watch is changed only by the owner: an ask beside it would be a second watch.
    with pytest.raises(WatchRefused, match="already watched"):
        await _set(watches, scoped, session_id, domain, made[0].id, propose=True)
    for w in made[1:MAX_PER_CHAT]:
        await _set(watches, scoped, session_id, domain, w.id)
    with pytest.raises(WatchRefused, match="3 watches"):
        await _set(watches, scoped, session_id, domain, made[MAX_PER_CHAT].id)
    # The box: a health chat's watches count against a general chat's place.
    filled = MAX_PER_CHAT
    while filled < MAX_ON_BOX:
        sid, chat_ctx, dom = await _chat(widgets, sessions, owner, ("health",))
        for i in range(min(MAX_PER_CHAT, MAX_ON_BOX - filled)):
            w = (await _save(widgets, chat_ctx, sid, dom, name=f"h{i}")).widget
            await _set(watches, chat_ctx, sid, dom, w.id)
            filled += 1
    other_sid, other, other_dom = await _chat(widgets, sessions, owner, ("general",))
    lone = (await _save(widgets, other, other_sid, other_dom, name="lone")).widget
    with pytest.raises(WatchRefused, match="10 watches"):
        await _set(watches, other, other_sid, other_dom, lone.id)
    assert await watches.counts(other, other_sid, now=_now()) == (0, MAX_ON_BOX)
    # Stopping one frees a place.
    await watches.stop(scoped, session_id, first.id, now=_now())
    await _set(watches, other, other_sid, other_dom, lone.id)


async def test_the_partial_index_holds_one_open_watch_per_widget(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    await _set(watches, scoped, session_id, domain, w.id)
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, scoped) as session:
            await session.execute(
                text(
                    "INSERT INTO app.chat_reminders (session_id, domain_code, message, fire_at,"
                    " kind, widget_id, every_seconds, expires_at)"
                    " VALUES (:sid, :dom, '', now(), 'watch', :wid, 120, now() + interval '1 hour')"
                ),
                {"sid": session_id, "dom": domain, "wid": w.id},
            )
    # A watch row needs its widget, cadence and end; no other kind carries a widget.
    for sql in (
        "INSERT INTO app.chat_reminders (session_id, domain_code, message, fire_at, kind)"
        " VALUES (:sid, :dom, '', now(), 'watch')",
        "INSERT INTO app.chat_reminders (session_id, domain_code, message, fire_at, widget_id)"
        " VALUES (:sid, :dom, 'x', now(), :wid)",
        "INSERT INTO app.chat_reminders (session_id, domain_code, message, fire_at, kind,"
        " widget_id, every_seconds, expires_at)"
        " VALUES (:sid, :dom, '', now(), 'watch', :wid, 30, now())",
    ):
        with pytest.raises(IntegrityError):
            async with scoped_session(maker, scoped) as session:
                await session.execute(text(sql), {"sid": session_id, "dom": domain, "wid": w.id})


async def test_an_ask_runs_only_once_allowed_as_the_card_showed(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    asked = await _set(watches, scoped, session_id, domain, w.id, propose=True)
    now = _now()
    assert asked.state(now) == "asking" and asked.set_by == "turn"
    assert await watches.claim_due(owner, now=now + timedelta(minutes=1), limit=5) == []
    with pytest.raises(StaleWatch):
        await watches.approve(scoped, session_id, asked.id, digest="0" * 64, now=now)
    # A changed ask (same widget, new cadence) makes the old card stale.
    changed = await _set(watches, scoped, session_id, domain, w.id, propose=True, every=300)
    assert changed.id == asked.id
    with pytest.raises(StaleWatch):
        await watches.approve(scoped, session_id, asked.id, digest=asked.digest, now=now)
    done = await watches.approve(scoped, session_id, asked.id, digest=changed.digest, now=now)
    assert done is not None and done.state(now) == "watching"
    assert (
        await watches.approve(scoped, session_id, asked.id, digest=changed.digest, now=now) is None
    )
    [claimed] = await watches.claim_due(owner, now=now + timedelta(seconds=1), limit=5)
    assert claimed.id == asked.id


async def test_a_code_resave_after_a_watch_ask_stales_its_card_and_the_card_says_so(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    asked = await _set(watches, scoped, session_id, domain, w.id, propose=True)
    assert not asked.code_changed and asked.code_key
    # The tainted path: with nothing running, a turn's code-only re-save goes through, and
    # the ask's old card no longer answers.
    await watches.stop(scoped, session_id, asked.id, now=_now())
    asked = await _set(watches, scoped, session_id, domain, w.id, propose=True)
    await watches.stop(scoped, session_id, asked.id, now=_now())
    saved = await _save(widgets, scoped, session_id, domain, code="print('x')", outright=False)
    assert saved.outcome == "saved" and not saved.widget.code_by_owner
    again = await _set(watches, scoped, session_id, domain, w.id, propose=True)
    assert again.code_changed and again.digest != asked.digest
    # While the ask waits, a turn's re-save only asks (the widget is watched) ...
    held = await _save(widgets, scoped, session_id, domain, code="print('y')", outright=False)
    assert held.outcome == "asked"
    assert (await watches.get(scoped, again.id)).digest == again.digest  # type: ignore[union-attr]
    # ... and any code that does land after the ask stales its card: Allow and Don't refused.
    await _save(widgets, scoped, session_id, domain, code="print('z')", outright=True)
    with pytest.raises(StaleWatch):
        await watches.approve(scoped, session_id, again.id, digest=again.digest, now=_now())
    with pytest.raises(StaleWatch):
        await watches.decline(scoped, session_id, again.id, digest=again.digest, now=_now())
    # The owner's own clean turn set it: the flag clears.
    mine = await watches.get(scoped, again.id)
    assert mine is not None and not mine.code_changed
    done = await watches.approve(scoped, session_id, again.id, digest=mine.digest, now=_now())
    assert done is not None and done.state(_now()) == "watching"


async def test_an_ask_whose_end_passed_or_whose_widget_waits_is_refused_and_dont_ends_it(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    asked = await _set(watches, scoped, session_id, domain, w.id, propose=True, hours=0.5)
    with pytest.raises(WatchRefused, match="end passed"):
        await watches.approve(
            scoped, session_id, asked.id, digest=asked.digest, now=_now() + timedelta(hours=1)
        )
    with pytest.raises(StaleWatch):
        await watches.decline(scoped, session_id, asked.id, digest="0" * 64, now=_now())
    assert await watches.decline(scoped, session_id, asked.id, digest=asked.digest, now=_now())
    assert not await watches.decline(scoped, session_id, asked.id, digest=asked.digest, now=_now())
    gone = await watches.get(scoped, asked.id)
    assert gone is not None and gone.state(_now()) == "ended" and gone.outcome == "skipped"
    # A widget that never got its OK can't start a watch, even one the owner allows.
    sid2, scoped2, dom2, waiting = await _widget_in(
        widgets, sessions, owner, name="waiting", outright=False
    )
    ask2 = await _set(watches, scoped2, sid2, dom2, waiting.id, propose=True)
    with pytest.raises(WatchRefused, match="waits for your OK"):
        await watches.approve(scoped2, sid2, ask2.id, digest=ask2.digest, now=_now())


async def test_the_claim_runs_a_due_watch_once_and_skips_paused_expired_and_busy(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    now = _now()
    made = await _set(watches, scoped, session_id, domain, w.id, now=now)
    [claimed] = await watches.claim_due(owner, now=now, limit=5)
    assert claimed.id == made.id and claimed.fire_at == now + timedelta(seconds=120)
    assert claimed.last_watch_run_at == now
    # Claimed: its next run moved on, so an overlapping tick gets none.
    assert await watches.claim_due(owner, now=now, limit=5) == []
    later = now + timedelta(seconds=121)
    assert await watches.claim_due(owner, now=later, limit=5, skip=frozenset({w.id})) == []
    assert await watches.claim_due(owner, now=later, limit=0) == []
    await watches.pause(scoped, session_id, made.id, now=later)
    assert await watches.claim_due(owner, now=later, limit=5) == []
    resumed = await watches.resume(scoped, session_id, made.id, now=later)
    assert resumed is not None and resumed.paused_at is None
    assert len(await watches.claim_due(owner, now=later, limit=5)) == 1
    assert await watches.claim_due(owner, now=now + timedelta(hours=3), limit=5) == []


async def test_a_failing_watch_waits_the_dead_man_pace_and_a_good_run_resets_it(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    now = _now()
    made = await _set(watches, scoped, session_id, domain, w.id, now=now, every=60)
    for i in range(3):
        await watches.record(
            owner,
            made.id,
            RunOutcome(
                error="the code failed",
                alert_state={},
                counts=Counts(),
                dead_told=i == 2,
                next_at=now + timedelta(minutes=5) if i == 2 else None,
            ),
        )
    dead = await watches.get(scoped, made.id)
    assert dead is not None and dead.failures_in_row == 3 and dead.dead
    assert dead.dead_told_at is not None and dead.fire_at == now + timedelta(minutes=5)
    [claimed] = await watches.claim_due(owner, now=now + timedelta(minutes=5), limit=1)
    # The dead-man pace, not the watch's own minute.
    assert claimed.fire_at == now + timedelta(minutes=10)
    day = now.date()
    await watches.record(
        owner,
        made.id,
        RunOutcome(error=None, alert_state={"A": {"fired": "push"}}, counts=Counts(day, 1, 0)),
    )
    fine = await watches.get(scoped, made.id)
    assert fine is not None and fine.failures_in_row == 0 and fine.dead_told_at is None
    assert fine.alert_state == {"A": {"fired": "push"}} and fine.counts == Counts(day, 1, 0)


async def test_expiry_ends_watches_and_tells_only_a_late_or_failing_end(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    now = _now()
    sid, scoped, dom = await _chat(widgets, sessions, owner, ("general",))
    sid2, scoped2, dom2 = await _chat(widgets, sessions, owner, ("general",))
    ids = {}
    for name in ("on-time", "late", "failing", "asked"):
        if name == "asked":
            sid, scoped, dom = sid2, scoped2, dom2
        w = (await _save(widgets, scoped, sid, dom, name=name)).widget
        ids[name] = (
            await _set(watches, scoped, sid, dom, w.id, now=now, hours=1, propose=name == "asked")
        ).id
    for _ in range(3):
        await watches.record(
            owner, ids["failing"], RunOutcome(error="x", alert_state={}, counts=Counts())
        )
    late = timedelta(minutes=3)
    # Only the on-time one is closed exactly at its end; the rest wait for a later sweep.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.chat_reminders SET expires_at = :at WHERE id = :id"),
            {"at": now - timedelta(minutes=30), "id": ids["late"]},
        )
    ended = await watches.end_expired(owner, now=now + timedelta(hours=1), late=late)
    told = {e.watch.id: e.told for e in ended}
    assert told == {ids["on-time"]: False, ids["late"]: True, ids["failing"]: True}
    outcomes = {i: (await watches.get(scoped, i)).outcome for i in ids.values()}  # type: ignore[union-attr]
    assert outcomes[ids["failing"]] == "failed" and outcomes[ids["on-time"]] == "done"
    assert outcomes[ids["asked"]] == "missed"
    assert await watches.end_expired(owner, now=now + timedelta(hours=1), late=late) == []
    # An ended watch holds no place and lets its widget be watched again.
    assert await watches.counts(scoped, sid, now=now + timedelta(hours=1)) == (0, 0)


async def test_a_watch_past_its_end_gives_way_to_a_new_one(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    old = await _set(watches, scoped, session_id, domain, w.id, now=_now() - timedelta(hours=3))
    new = await _set(watches, scoped, session_id, domain, w.id)
    assert new.id != old.id
    assert (await watches.get(scoped, old.id)).outcome == "done"  # type: ignore[union-attr]


async def test_deleting_the_widget_ends_its_watch_and_the_chat_takes_both(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    made = await _set(watches, scoped, session_id, domain, w.id)
    assert await widgets.delete(scoped, session_id, w.name)
    assert await watches.get(scoped, made.id) is None
    sid2, scoped2, dom2, w2 = await _widget_in(widgets, sessions, owner, name="two")
    made2 = await _set(watches, scoped2, sid2, dom2, w2.id)
    await sessions.delete(owner, sid2)
    assert await watches.get(owner, made2.id) is None


async def test_every_reminder_and_future_task_path_skips_a_watch(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    now = _now()
    made = await _set(watches, scoped, session_id, domain, w.id, now=now)
    later = now + timedelta(minutes=5)
    reminders = ReminderRepo(maker, sessions)
    assert await reminders.pending(scoped, session_id) == []
    assert await reminders.pending(scoped, session_id, kind="task") == []
    assert session_id not in await reminders.summary(owner)
    assert await reminders.claim_notify(owner, now=later) == []
    assert await reminders.due_turns(owner, now=later) == []
    assert not await reminders.claim_turn(owner, made.id, now=later)
    assert not await reminders.cancel(scoped, session_id, made.id)
    assert await reminders.turns_since(scoped, session_id, now - timedelta(days=1)) == 0
    assert await reminders.open_series(scoped, session_id) == 0
    tasks = FutureTaskRepo(maker, sessions)
    counts = await tasks.counts(scoped, session_id, now=later)
    assert (counts.chat, counts.box) == (0, 0)
    lane = FutureTaskLaneRepo(maker)
    assert await lane.due(owner, now=later) == []
    assert await lane.miss_late(owner, now=later + timedelta(days=3)) == []
    assert await lane.expire_asks(owner, now=later + timedelta(days=3)) == 0
    board = FutureTaskBoard(maker, sessions)
    assert await board.find(owner, made.id) is None
    assert not await board.remove(owner, made.id, now=later)
    still = await watches.get(scoped, made.id)
    assert still is not None and still.open and still.fired_at is None


async def test_the_widget_run_kind_is_logged_without_a_prompt_version(
    widgets: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, _, _, _ = await _widget_in(widgets, sessions, owner)
    runlog = AgentRunLog(maker)
    run_id = await runlog.widget_run(
        owner,
        session_id=session_id,
        widget_name="airspace-sweep",
        started_at=_now(),
        ok=False,
        stop_reason="failed",
    )
    async with scoped_session(maker, owner) as session:
        row = (
            await session.execute(
                text("SELECT kind, status, pipeline, prompt_version FROM app.runs WHERE id = :id"),
                {"id": run_id},
            )
        ).one()
    assert tuple(row) == ("widget", "error", "widget:airspace-sweep", None)
    # The agent invariant still holds for agent runs.
    with pytest.raises(IntegrityError):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text("INSERT INTO app.runs (kind, session_id) VALUES ('agent', :sid)"),
                {"sid": session_id},
            )


async def test_a_watch_runs_picture_waits_on_the_row_until_viewed(
    widgets: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, _, w = await _widget_in(widgets, sessions, owner)
    now = _now()
    await widgets.record_run(scoped, w.id, now=now, error=None, result={}, pending_html="<b>a</b>")
    waiting = await widgets.get(scoped, session_id, w.id)
    assert waiting is not None and waiting.pending and waiting.last_image_id is None
    assert await widgets.pending_html(scoped, w.id) == "<b>a</b>"
    await widgets.mark_viewed(scoped, w.id, now=now)
    image = "6f1c1f9e-0000-4000-8000-0000000000ee"
    # A newer run's HTML is not overwritten by an older render.
    await widgets.record_render(scoped, w.id, image_id=image, html_sha="k", html="<b>old</b>")
    assert (await widgets.get(scoped, session_id, w.id)).pending  # type: ignore[union-attr]
    await widgets.record_render(scoped, w.id, image_id=image, html_sha="k", html="<b>a</b>")
    drawn = await widgets.get(scoped, session_id, w.id)
    assert drawn is not None and not drawn.pending and drawn.last_image_id == image
    assert drawn.viewed_at == now and drawn.last_html_sha == "k"
    # A run that draws clears anything waiting.
    await widgets.record_run(scoped, w.id, now=now, error=None, result={}, pending_html="<b>b</b>")
    await widgets.record_run(scoped, w.id, now=now, error=None, result={}, image_id=image)
    assert not (await widgets.get(scoped, session_id, w.id)).pending  # type: ignore[union-attr]


async def test_the_alert_words_wait_with_an_ask_and_change_the_digest(
    widgets: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain = await _chat(widgets, sessions, owner, ("general",))

    async def save(template: str | None, outright: bool):  # type: ignore[no-untyped-def]
        return await widgets.save(
            scoped,
            session_id,
            domain_code=domain,
            name="airspace-sweep",
            sources=NEAR,
            code="print(1)",
            pad=False,
            width=720,
            theme="dark",
            outright=outright,
            now=_now(),
            alert_template=template,
            alert_hold=2,
        )

    first = await save("{tail} close", True)
    assert first.widget.alert_template == "{tail} close" and first.widget.alert_hold == 2
    asked = await save("{tail} very close", False)
    assert asked.outcome == "asked"
    w = asked.widget
    assert w.alert_template == "{tail} close" and w.asked_alert_template == "{tail} very close"
    before = w.digest
    approved = await widgets.approve(scoped, session_id, w.id, digest=before, now=_now())
    assert approved is not None and approved.alert_template == "{tail} very close"
    again = await save(None, False)
    assert again.outcome == "asked"
    assert await widgets.decline(scoped, session_id, w.id, digest=again.widget.digest) == "kept"
    kept = await widgets.get(scoped, session_id, w.id)
    assert kept is not None and kept.alert_template == "{tail} very close"
    assert kept.proposed_alert_template is None
    # The owner's own clean turn sets new words outright.
    assert (await save("{tail}", True)).widget.alert_template == "{tail}"


async def test_a_watched_widgets_code_or_hold_changes_only_from_the_owners_turn(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain = await _chat(widgets, sessions, owner, ("general",))

    async def save(code: str, hold: int, outright: bool):  # type: ignore[no-untyped-def]
        return await widgets.save(
            scoped,
            session_id,
            domain_code=domain,
            name="airspace-sweep",
            sources=NEAR,
            code=code,
            pad=False,
            width=720,
            theme="dark",
            outright=outright,
            now=_now(),
            alert_hold=hold,
        )

    w = (await save("print(1)", 1, True)).widget
    # Unwatched, a code change from any turn saves: it can't change what leaves the box.
    assert (await save("print(2)", 1, False)).outcome == "saved"
    made = await _set(watches, scoped, session_id, domain, w.id)
    # Watched, the code decides when the phone is woken: from any other turn it is an ask.
    asked = await save("print('wake')", 1, False)
    assert asked.outcome == "asked" and asked.widget.code == "print(2)"
    assert asked.widget.asked_code == "print('wake')"
    held = await save("print(2)", 3, False)
    assert held.outcome == "asked" and held.widget.alert_hold == 1
    assert held.widget.asked_alert_hold == 3
    # The answer is bound to the hold too: the code-only card's digest no longer answers.
    with pytest.raises(StaleProposal):
        await widgets.approve(scoped, session_id, w.id, digest=asked.widget.digest, now=_now())
    done = await widgets.approve(scoped, session_id, w.id, digest=held.widget.digest, now=_now())
    assert done is not None and done.alert_hold == 3 and done.proposed_alert_hold is None
    # The same code and hold again is no change, and no ask.
    assert (await save("print(2)", 3, False)).outcome == "saved"
    # The owner's own clean turn changes both outright.
    mine = await save("print(3)", 2, True)
    assert mine.outcome == "saved" and mine.widget.code == "print(3)"
    assert mine.widget.alert_hold == 2
    # Once the watch is stopped, code saves again from any turn.
    await watches.stop(scoped, session_id, made.id, now=_now())
    assert (await save("print(4)", 2, False)).outcome == "saved"
    # A decline drops a waiting hold with the rest.
    await _set(watches, scoped, session_id, domain, w.id)
    asked = await save("print(4)", 1, False)
    assert await widgets.decline(scoped, session_id, w.id, digest=asked.widget.digest) == "kept"
    kept = await widgets.get(scoped, session_id, w.id)
    assert kept is not None and kept.alert_hold == 2 and kept.proposed_alert_hold is None


async def test_a_run_with_no_html_clears_a_picture_left_undrawn(
    widgets: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, _, w = await _widget_in(widgets, sessions, owner)
    now = _now()
    await widgets.record_run(scoped, w.id, now=now, error=None, result={}, pending_html="<b>a</b>")
    # A failed run keeps it: the last good run's picture still waits.
    await widgets.record_run(scoped, w.id, now=now, error="boom")
    assert (await widgets.get(scoped, session_id, w.id)).pending  # type: ignore[union-attr]
    await widgets.record_run(scoped, w.id, now=now, error=None, result={})
    assert not (await widgets.get(scoped, session_id, w.id)).pending  # type: ignore[union-attr]


_MIGRATION = Path(__file__).parents[2] / "migrations" / "versions" / "0392_widget_watches.py"


async def test_the_downgrade_drops_watch_rows_before_their_kind(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    """Left behind without its kind, a watch row would read as a reminder and be pinged."""
    _, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner)
    await _set(watches, scoped, session_id, domain, w.id)
    spec = importlib.util.spec_from_file_location("migration_0392_pg", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            module.downgrade()
            left = conn.execute(
                text("SELECT count(*) FROM app.chat_reminders WHERE session_id = :sid"),
                {"sid": session_id},
            )
            assert left.scalar() == 0
            module.upgrade()
    finally:
        engine.dispose()


async def test_a_push_is_kept_on_its_row_and_the_box_list_names_the_widget_by_its_title(
    widgets: WidgetRepo,
    watches: WatchRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, scoped, domain, w = await _widget_in(widgets, sessions, owner, ("health",))
    await widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name=w.name,
        sources=NEAR,
        code="print(1)",
        pad=False,
        width=720,
        theme="dark",
        outright=True,
        now=_now(),
        title="Where's the ISS",
    )
    made = await _set(watches, scoped, session_id, domain, w.id)
    at = _now()
    await watches.record(
        owner,
        made.id,
        RunOutcome(
            error=None,
            alert_state={},
            counts=Counts(at.date(), 1, 0),
            pushed="N100DZ 4.1 nm from the pad " + "x" * 400,
            pushed_at=at,
        ),
    )
    got = await watches.get(scoped, made.id)
    assert got is not None and got.last_push_at == at
    assert got.last_push_line is not None and len(got.last_push_line) == 300
    # A quiet run after it leaves the push in place.
    await watches.record(owner, made.id, RunOutcome(error=None, alert_state={}, counts=Counts()))
    again = await watches.get(scoped, made.id)
    assert again is not None and again.last_push_at == at
    [item] = [i for i in await watches.listed(owner, now=_now()) if i.watch.id == made.id]
    assert item.widget_title == "Where's the ISS" and item.image_id is None
    # Behind the health firewall the push and the title stay with the row.
    assert [i for i in await watches.listed(read_context(pid, ("general",)), now=_now())] == []


_MIGRATION_0402 = (
    Path(__file__).parents[2] / "migrations" / "versions" / "0402_widget_title_watch_push.py"
)


def test_the_title_and_push_columns_go_and_come_back_with_their_migration(
    database_url: str,  # noqa: F811
    _pg_cluster: _Cluster,  # noqa: F811
) -> None:
    spec = importlib.util.spec_from_file_location("migration_0402_pg", _MIGRATION_0402)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    dbname = database_url.rsplit("/", 1)[-1]
    engine = sqlalchemy.create_engine(_admin_url(_pg_cluster, dbname, driver="psycopg"))
    columns = text(
        "SELECT table_name || '.' || column_name FROM information_schema.columns"
        " WHERE table_schema = 'app' AND column_name IN"
        " ('title', 'last_push_at', 'last_push_line')"
        " AND table_name IN ('chat_widgets', 'chat_reminders')"
    )
    both = {"chat_widgets.title", "chat_reminders.last_push_at", "chat_reminders.last_push_line"}
    try:
        with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
            assert both <= set(conn.execute(columns).scalars())
            module.downgrade()
            gone = set(conn.execute(columns).scalars())
            # chat_reminders keeps its own, older `title` column; these three go.
            assert not (both & gone)
            module.upgrade()
            assert both <= set(conn.execute(columns).scalars())
    finally:
        engine.dispose()
