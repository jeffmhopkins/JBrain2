"""A chat's widgets, for the approval card and the widget card in that chat (WIDGETS_PLAN.md
§4.3, §5, §5b; W1-W2).

Owner-only. Every route reads and writes under the chat's own narrowed context, as its turn does,
so a health chat's widget is answered under health's scope and no wider. An answer is bound to the
exact addresses its card showed (`digest`): a later save that changed them makes the old card's
Allow a 409, never an approval of addresses the owner did not see.

The widget card's routes (`cards`, under `/agent/widgets/{id}`) are its refresh and its controls:
a run with no LLM turn, one at a time, and the owner's values for the inputs. They are the only
writer of those values, so a turn never sets what fills a URL slot. The card's `viewed` ping tells
the watch lane someone is looking (a watch run then draws its picture) and draws one a watch run
left undrawn.

The watch receipt's routes (`watches`, under `/agent/watches/{id}`, W3) are its Pause, Resume and
Stop, and Allow or Don't on an ask, bound to the cadence, end and rules the card showed.

The card's `schedule` routes (WIDGET_HELPERS_PLAN.md §2) set and clear its standing schedule in
the owner's display zone.

The chat panel's Tasks tab (W4, §7) reads the chat's watches and widgets in one go each
(`/sessions/{id}/watches`, `/sessions/{id}/widgets`) under the chat's narrowed context, and acts
through the receipt's and the card's own routes. The Tasks page's *Watching* chip reads every
chat's open watches (`GET /agent/watches`) under the owner's whole context; the floating watch
button reads the same list, and the chats list's watch pill (`watch_pills`) is folded from it.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any, Final, Literal, cast
from zoneinfo import ZoneInfo

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from jbrain.agent import widgetresearch, widgetschedule
from jbrain.agent.loop import ToolContext
from jbrain.agent.watches import (
    MAX_ON_BOX,
    Listed,
    StaleWatch,
    Watch,
    WatchRefused,
    WatchRepo,
)
from jbrain.agent.watchlane import error_words, owner_today, owner_tz, owner_zone
from jbrain.agent.widgetcontrols import ask_of, fill_message
from jbrain.agent.widgethelper import KEEP_RUNS, is_researching, live_chat
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    StaleProposal,
    Widget,
    WidgetBusy,
    WidgetRefused,
    WidgetRepo,
    is_running,
    undo_time,
)
from jbrain.agent.widgettools import WidgetRun, WidgetRunner
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.notes import ctx_for
from jbrain.db.session import SessionContext

log = structlog.get_logger()

router = APIRouter(prefix="/sessions", dependencies=[Depends(owner_only)])
cards = APIRouter(prefix="/agent/widgets", dependencies=[Depends(owner_only)])
watches = APIRouter(prefix="/agent/watches", dependencies=[Depends(owner_only)])
# The Tasks page's *Widgets* view: schedules and helpers box-wide, and Pause all helpers.
standing = APIRouter(prefix="/agent/widget-tasks", dependencies=[Depends(owner_only)])


def _repo(request: Request) -> WidgetRepo:
    return cast(WidgetRepo, request.app.state.widgets)


def _watches(request: Request) -> WatchRepo | None:
    return cast(WatchRepo | None, getattr(request.app.state, "watches", None))


def _key(value: str, what: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=f"no such {what}") from exc


async def _scoped(request: Request, principal: Any, session_id: str) -> Any:
    resolved = await _repo(request).chat(ctx_for(principal), _key(session_id, "chat"))
    if resolved is None:
        raise HTTPException(status_code=404, detail="no such chat")
    return resolved[0]


class SourceOut(BaseModel):
    name: str
    url: str


class WidgetOut(BaseModel):
    """Where a widget stands, for its card: whether it runs, whether an ask waits, and the
    addresses that ask (or, with none open, the widget itself) fetches."""

    id: str
    name: str
    # The name the owner reads: the widget's title, else its slug prettified.
    title: str = ""
    approved: bool
    waiting: bool
    sources: list[SourceOut]
    controls: list[dict[str, Any]] = Field(default_factory=list)
    digest: str

    @classmethod
    def of(cls, w: Widget) -> "WidgetOut":
        shown = w.asked_sources
        return cls(
            id=w.id,
            name=w.name,
            title=w.shown_title,
            approved=w.approved,
            waiting=w.waiting,
            sources=[SourceOut(name=s.name, url=s.url) for s in shown],
            controls=list(w.asked_controls),
            digest=w.digest,
        )


class Answer(BaseModel):
    # The digest the card was drawn with, so the answer is about those addresses (and the code
    # and pad flag beside them) only.
    digest: str = Field(min_length=64, max_length=64)


class DeclineOut(BaseModel):
    # declined: the new widget is gone. kept: the approved widget keeps its own sources.
    state: Literal["declined", "kept"]


@router.get("/{session_id}/widgets/{widget_id}")
async def get_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str
) -> WidgetOut:
    scoped = await _scoped(request, principal, session_id)
    widget = await _repo(request).get(scoped, session_id, _key(widget_id, "widget"))
    if widget is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return WidgetOut.of(widget)


@router.post("/{session_id}/widgets/{widget_id}/approve")
async def approve_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str, body: Answer
) -> WidgetOut:
    """The card's Allow: the addresses it listed become the ones the widget fetches."""
    scoped = await _scoped(request, principal, session_id)
    try:
        done = await _repo(request).approve(
            scoped, session_id, _key(widget_id, "widget"), digest=body.digest, now=datetime.now(UTC)
        )
    except StaleProposal as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no widget waiting for you")
    return WidgetOut.of(done)


@router.post("/{session_id}/widgets/{widget_id}/decline")
async def decline_widget(
    request: Request, principal: PrincipalDep, session_id: str, widget_id: str, body: Answer
) -> DeclineOut:
    """The card's Don't: a new widget is removed; an approved one keeps its own sources."""
    scoped = await _scoped(request, principal, session_id)
    try:
        state = await _repo(request).decline(
            scoped, session_id, _key(widget_id, "widget"), digest=body.digest
        )
    except StaleProposal as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if state is None:
        raise HTTPException(status_code=404, detail="no widget waiting for you")
    return DeclineOut(state=cast(Literal["declined", "kept"], state))


# --- the widget card: refresh and controls ---------------------------------------------------


class WatchLine(BaseModel):
    """The widget's watch, for the card sheet's "Watching every 2 min until 6:15 PM" line."""

    id: str
    state: str
    every_seconds: int
    expires_at: str
    pushes_today: int
    wakes_today: int

    @classmethod
    def of(cls, w: Watch, today: date | None = None) -> "WatchLine":
        """`today` is the owner's calendar day, the one the lane counts the caps on: a count
        from yesterday in his zone reads 0, even where it is still that day in UTC."""
        now = datetime.now(UTC)
        counted = w.alert_day == (today or now.date())
        return cls(
            id=w.id,
            state=w.state(now),
            every_seconds=w.every_seconds,
            expires_at=w.expires_at.isoformat(),
            pushes_today=w.pushes_today if counted else 0,
            wakes_today=w.wakes_today if counted else 0,
        )


class ScheduleLine(BaseModel):
    """A widget's standing schedule as its card and Tasks row show it: the box's own words
    ("weekdays at 7:00 AM"), the parts the app's editor fills, and the next run."""

    words: str
    freq: str
    times: list[str]
    days: list[int]
    every: int = 0
    until: str | None = None
    ended: bool = False
    tz: str
    next_run_at: str | None = None
    failures: int = 0

    @classmethod
    def of(cls, w: Widget) -> "ScheduleLine | None":
        spec = widgetschedule.stored(w.schedule)
        if spec is None:
            return None
        return cls(
            words=spec.words(),
            freq=spec.freq,
            times=list(spec.times),
            days=list(spec.days),
            every=spec.every,
            until=spec.until,
            ended=spec.ended(datetime.now(UTC)),
            tz=spec.tz,
            next_run_at=w.next_run_at.isoformat() if w.next_run_at else None,
            failures=w.schedule_failures,
        )


class HelperLine(BaseModel):
    """A widget's research helper as its chip and Helper tab show it: what it looks for, its
    newest result's time and cited hosts (the box's facts, never the model's), whether that is
    past its age, the last error in the box's words, and the helper's chat, where each run can
    be watched live and read after."""

    brief: str
    name: str
    produced_at: str | None = None
    tried_at: str | None = None
    stale: bool = True
    hosts: list[str] = Field(default_factory=list)
    error: str | None = None
    session_id: str | None = None
    running: bool = False
    # What each row holds, in the box's words ("headline: text, 100 characters at most; ..."),
    # and the block's other limits, for the Helper tab.
    shape: str = ""
    # `fixed`: the box searches only `queries`, word for word; `agent`: a sub-agent searches.
    mode: str = "agent"
    queries: list[str] = Field(default_factory=list)
    rows: int = 0
    max_age_h: int = 0
    items: int = 0

    @classmethod
    def of(cls, w: Widget, running: bool | None = None) -> "HelperLine | None":
        spec = widgetresearch.stored(w.research)
        if spec is None:
            return None
        snap = w.research_snapshot or {}
        facts = widgetresearch.meta_facts(spec, snap, datetime.now(UTC))
        tried = widgetresearch.tried_at(snap)
        return cls(
            brief=spec.brief,
            name=spec.name,
            produced_at=facts["research_at"],
            tried_at=tried.isoformat() if tried else None,
            stale=facts["stale"],
            hosts=[str(h) for h in snap.get("hosts") or []],
            error=snap.get("error"),
            session_id=live_chat(w.id) or w.research_session_id,
            running=is_researching(w.id) if running is None else running,
            shape=widgetresearch.shape_words(spec),
            mode=spec.mode,
            queries=list(spec.queries),
            rows=spec.rows,
            max_age_h=spec.max_age_h,
            items=len(snap.get("items") or []),
        )


class CardOut(BaseModel):
    """The widget card's newest state: the picture, the times its chip shows, the last run's
    error, the approved controls with the owner's values, the ask button's message filled
    with them (shown word for word before it posts), and its watch, if any."""

    id: str
    session_id: str
    name: str
    title: str = ""
    approved: bool
    running: bool
    image_id: str | None
    as_of: str | None
    fetched_at: str | None
    ran_at: str | None
    ok_at: str | None
    error: str | None
    controls: list[dict[str, Any]]
    values: dict[str, Any]
    ask: str | None
    watch: WatchLine | None = None
    schedule: ScheduleLine | None = None
    helper: HelperLine | None = None
    # When a code-only save replaced the code, for the card's "Dave changed the code · Undo".
    undo_at: str | None = None
    # The newest canvas figure shown for the widget, for the card's "Open the big view".
    big_view_id: str | None = None

    @classmethod
    def of(
        cls,
        w: Widget,
        ran: WidgetRun | None = None,
        watch: Watch | None = None,
        today: date | None = None,
    ) -> "CardOut":
        last = w.last_result or {}
        result = ran.result if ran is not None else None
        ask = ask_of(w.controls)
        values = w.values
        # The row's own stamps, which the run just wrote: every card of it shows the same time.
        stamp, ok = w.last_run_at, w.last_ok_at
        return cls(
            id=w.id,
            session_id=w.session_id,
            name=w.name,
            title=w.shown_title,
            approved=w.approved,
            running=is_running(w.id),
            image_id=(ran.image_id if ran is not None else None) or w.last_image_id,
            as_of=result.as_of if result is not None else last.get("as_of"),
            fetched_at=(ran.fetched_at if ran is not None else None) or last.get("fetched_at"),
            ran_at=stamp.isoformat() if stamp else None,
            ok_at=ok.isoformat() if ok else None,
            error=ran.error if ran is not None else w.last_error,
            controls=list(w.controls),
            values=values,
            ask=fill_message(ask["message"], values) if ask is not None else None,
            watch=WatchLine.of(watch, today) if watch is not None and watch.open else None,
            schedule=ScheduleLine.of(w),
            helper=HelperLine.of(w),
            undo_at=undo_time(w) if w.approved else None,
            big_view_id=w.big_view_id,
        )


class RunIn(BaseModel):
    # The button pressed, or none for the picture's refresh chip.
    action: str | None = Field(default=None, max_length=24)


class ValuesIn(BaseModel):
    values: dict[str, Any] = Field(max_length=6)


async def _card(request: Request, principal: Any, widget_id: str) -> tuple[SessionContext, Widget]:
    """The widget and its chat's narrowed context. Found under the owner's context, then read
    again under the chat's, so a route never reaches past the scopes its chat runs with."""
    key = _key(widget_id, "widget")
    repo = _repo(request)
    session_id = await repo.locate(ctx_for(principal), key)
    if session_id is None:
        raise HTTPException(status_code=404, detail="no such widget")
    scoped = await _scoped(request, principal, session_id)
    widget = await repo.get(scoped, session_id, key)
    if widget is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return scoped, widget


async def _watch_of(request: Request, scoped: SessionContext, widget: Widget) -> Watch | None:
    repo = _watches(request)
    return await repo.for_widget(scoped, widget.id) if repo is not None else None


async def _today(request: Request, ctx: SessionContext) -> date:
    """The owner's calendar day, in the zone the watch lane counts its caps in."""
    return (await _day(request, ctx))[0]


async def _day(request: Request, ctx: SessionContext) -> tuple[date, ZoneInfo]:
    """The owner's calendar day and its zone: what "pushed today" is read in."""
    store = getattr(request.app.state, "settings_store", None)
    tz_name = await owner_zone(store, ctx)
    return owner_today(datetime.now(UTC), tz_name), owner_tz(tz_name)


def pushed_on(last_push_at: datetime | None, today: date, tz: ZoneInfo) -> bool:
    """Whether a watch pushed on the owner's day `today`: the one rule the pill, the Tasks rows,
    the floating button and the receipt color amber by (an older push is news, not a warning)."""
    return last_push_at is not None and last_push_at.astimezone(tz).date() == today


def _run_ctx(scoped: SessionContext, widget: Widget) -> ToolContext:
    # The run's own context: the chat's narrowed scope, and the pad as the chat's root turn
    # holds it, since a pad widget reads and writes the same pad its turns do.
    return ToolContext(
        session=scoped,
        scopes=tuple(scoped.domain_scopes),
        agent_session_id=widget.session_id,
        agent_tools=frozenset({"pad_read"}),
    )


@cards.get("/{widget_id}")
async def widget_card(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    scoped, widget = await _card(request, principal, widget_id)
    return CardOut.of(
        widget, watch=await _watch_of(request, scoped, widget), today=await _today(request, scoped)
    )


@cards.post("/{widget_id}/viewed")
async def widget_viewed(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    """The card is on the owner's screen: for the next 10 minutes a watch run draws its picture
    (§5), and a picture a watch run left undrawn is drawn now."""
    scoped, widget = await _card(request, principal, widget_id)
    repo = _repo(request)
    await repo.mark_viewed(scoped, widget.id, now=datetime.now(UTC))
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    if runner is not None and widget.pending:
        await runner.render_pending(_run_ctx(scoped, widget), scoped, widget)
        widget = await repo.get(scoped, widget.session_id, widget.id) or widget
    return CardOut.of(
        widget, watch=await _watch_of(request, scoped, widget), today=await _today(request, scoped)
    )


@cards.post("/{widget_id}/run")
async def run_widget(
    request: Request, principal: PrincipalDep, widget_id: str, body: RunIn | None = None
) -> CardOut:
    """The card's refresh chip or one of its buttons: one run with the owner's values and no
    LLM turn. 409 while the widget runs (Dave's run or another tap) or waits for its OK."""
    runner = cast(WidgetRunner | None, getattr(request.app.state, "widget_runner", None))
    if runner is None:
        raise HTTPException(status_code=503, detail="This box has no Python sandbox to run it.")
    scoped, widget = await _card(request, principal, widget_id)
    ctx = _run_ctx(scoped, widget)
    action = body.action if body is not None else None
    try:
        ran = await runner.run(ctx, scoped, widget, action=action)
    except WidgetBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WidgetRefused as exc:
        status = 422 if action is not None and widget.approved else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    fresh = await _repo(request).get(scoped, widget.session_id, widget.id)
    return CardOut.of(
        fresh or widget,
        ran,
        await _watch_of(request, scoped, widget),
        await _today(request, scoped),
    )


@cards.put("/{widget_id}/controls")
async def set_controls(
    request: Request, principal: PrincipalDep, widget_id: str, body: ValuesIn
) -> CardOut:
    """The owner's values for the card's inputs, each checked against its declared type,
    range or list. The only way any value is ever set."""
    scoped, widget = await _card(request, principal, widget_id)
    try:
        done = await _repo(request).set_values(
            scoped, widget.session_id, widget.id, body.values, now=datetime.now(UTC)
        )
    except WidgetRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)


class ScheduleIn(BaseModel):
    freq: str = Field(max_length=16)
    times: list[Annotated[str, Field(max_length=8)]] = Field(
        min_length=1, max_length=widgetschedule.MAX_TIMES
    )
    days: list[int] = Field(default_factory=list, max_length=7)
    # For freq "hours": how many hours apart. Any freq may end on `until`, a local YYYY-MM-DD.
    every: int = 0
    until: str | None = Field(default=None, max_length=10)


@cards.put("/{widget_id}/schedule")
async def set_schedule(
    request: Request, principal: PrincipalDep, widget_id: str, body: ScheduleIn
) -> CardOut:
    """The owner's own schedule for the widget, in his display zone (WIDGET_HELPERS_PLAN.md
    §2): the app's way to set what a clean turn of his can also set."""
    scoped, widget = await _card(request, principal, widget_id)
    store = getattr(request.app.state, "settings_store", None)
    try:
        spec = widgetschedule.parse(
            body.model_dump(), await owner_zone(store, scoped), now=datetime.now(UTC)
        )
        done = await _repo(request).set_schedule(
            scoped, widget.session_id, widget.id, spec, now=datetime.now(UTC)
        )
    except (widgetschedule.ScheduleError, WidgetRefused) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)


@cards.delete("/{widget_id}/schedule")
async def clear_schedule(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    scoped, widget = await _card(request, principal, widget_id)
    done = await _repo(request).set_schedule(
        scoped, widget.session_id, widget.id, None, now=datetime.now(UTC)
    )
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)


@cards.post("/{widget_id}/undo")
async def undo_code(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    """The card's Undo after Dave changed the code: the code before, back in one tap. 409 when
    the code changed again since. The app runs it again after."""
    scoped, widget = await _card(request, principal, widget_id)
    try:
        done = await _repo(request).undo(
            scoped, widget.session_id, widget.id, now=datetime.now(UTC)
        )
    except WidgetRefused as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)


@cards.post("/{widget_id}/research", status_code=202)
async def update_research(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    """The helper chip's Update now: the helper researches and the widget runs, in the box's
    background, at most every 15 minutes and only when a model run may start (WIDGET_HELPERS_PLAN.md
    §3.4). 409 with the box's reason when it can't."""
    scoped, widget = await _card(request, principal, widget_id)
    lane = getattr(request.app.state, "watch_lane", None)
    if lane is None:
        raise HTTPException(status_code=503, detail="this box has no research helper")
    why = await lane.update_now(ctx_for(principal), widget)
    if why is not None:
        raise HTTPException(status_code=409, detail=why)
    out = CardOut.of(widget)
    if out.helper is not None:
        out.helper.running = True
    return out


@cards.delete("/{widget_id}/research")
async def remove_research(request: Request, principal: PrincipalDep, widget_id: str) -> CardOut:
    """The Helper tab's Remove helper: the owner's own route, so it goes at once."""
    scoped, widget = await _card(request, principal, widget_id)
    done = await _repo(request).drop_research(
        scoped, widget.session_id, widget.id, now=datetime.now(UTC)
    )
    if done is None:
        raise HTTPException(status_code=404, detail="no such widget")
    return CardOut.of(done)


class HelperRun(BaseModel):
    """One of a helper's past runs, as the Helper tab lists it: a tap opens its chat, where the
    run's steps and thinking are kept."""

    run_id: str
    started_at: str
    ended_at: str | None
    status: str
    stop_reason: str | None
    steps: int


@cards.get("/{widget_id}/research/runs")
async def research_runs(
    request: Request, principal: PrincipalDep, widget_id: str
) -> list[HelperRun]:
    scoped, widget = await _card(request, principal, widget_id)
    runlog = getattr(request.app.state, "agent_runlog", None)
    if widget.research_session_id is None or runlog is None:
        return []
    runs = await runlog.session_runs(scoped, widget.research_session_id, limit=KEEP_RUNS)
    return [
        HelperRun(
            run_id=str(r.id),
            started_at=r.started_at.isoformat(),
            ended_at=r.ended_at.isoformat() if r.ended_at else None,
            status=r.status,
            stop_reason=r.stop_reason,
            steps=r.step_count or 0,
        )
        for r in runs
    ]


# --- the watch receipt: pause, resume, stop, and an ask's answer ----------------------------


class WatchOut(BaseModel):
    """Where a watch stands, for its receipt card."""

    id: str
    session_id: str
    widget_id: str
    name: str
    state: str
    every_seconds: int
    expires_at: str
    push_when: str
    wake_when: str
    hold: int
    digest: str
    code_changed: bool
    pushes_today: int
    wakes_today: int
    failing: bool
    last_error: str | None
    last_run_at: str | None
    # When it started counting toward its end (the Allow, else the set), for the Tasks tab's
    # bar, and its next run while it runs.
    started_at: str | None = None
    next_run_at: str | None = None
    # The widget's title as the owner reads it, and the watch's newest push and its words, for
    # the Tasks tab's "Pushed 9:12 AM: ..." line.
    title: str = ""
    last_push_at: str | None = None
    last_push_line: str | None = None
    # When it was paused, and the widget's last good run, for "Paused at ..." and a failing
    # watch's "last good 8:40 AM".
    paused_at: str | None = None
    last_ok_at: str | None = None
    # Whether its newest push was on the owner's day (`pushed_on`).
    pushed_today: bool = False

    @classmethod
    def of(
        cls,
        w: Watch,
        widget: Widget | None,
        today: date | None = None,
        tz: ZoneInfo | None = None,
    ) -> "WatchOut":
        now = datetime.now(UTC)
        line = WatchLine.of(w, today)
        state = w.state(now)
        return cls(
            id=w.id,
            session_id=w.session_id,
            widget_id=w.widget_id,
            name=widget.name if widget is not None else "",
            state=state,
            every_seconds=w.every_seconds,
            expires_at=w.expires_at.isoformat(),
            push_when=w.push_when,
            wake_when=w.wake_when,
            hold=widget.alert_hold if widget is not None else 1,
            digest=w.digest,
            code_changed=w.code_changed,
            pushes_today=line.pushes_today,
            wakes_today=line.wakes_today,
            failing=w.dead,
            last_error=w.last_error,
            last_run_at=w.last_watch_run_at.isoformat() if w.last_watch_run_at else None,
            started_at=(w.approved_at or w.created_at).isoformat(),
            next_run_at=w.fire_at.isoformat() if state == "watching" else None,
            title=widget.shown_title if widget is not None else "",
            last_push_at=w.last_push_at.isoformat() if w.last_push_at else None,
            last_push_line=w.last_push_line,
            paused_at=w.paused_at.isoformat() if w.paused_at else None,
            last_ok_at=(
                widget.last_ok_at.isoformat()
                if widget is not None and widget.last_ok_at is not None
                else None
            ),
            pushed_today=pushed_on(w.last_push_at, today or now.date(), tz or ZoneInfo("UTC")),
        )


def _watch_repo(request: Request) -> WatchRepo:
    repo = _watches(request)
    if repo is None:
        raise HTTPException(status_code=503, detail="Watches aren't available on this box.")
    return repo


async def _watch(
    request: Request, principal: Any, watch_id: str
) -> tuple[SessionContext, Watch, Widget | None]:
    """The watch and its chat's narrowed context: found under the owner's context, then read
    again under the chat's, as a widget card's routes do."""
    key = _key(watch_id, "watch")
    repo = _watch_repo(request)
    found = await repo.get(ctx_for(principal), key)
    if found is None:
        raise HTTPException(status_code=404, detail="no such watch")
    scoped = await _scoped(request, principal, found.session_id)
    watch = await repo.get(scoped, key)
    if watch is None:
        raise HTTPException(status_code=404, detail="no such watch")
    widget = await _repo(request).get(scoped, watch.session_id, watch.widget_id)
    return scoped, watch, widget


@watches.get("/{watch_id}")
async def get_watch(request: Request, principal: PrincipalDep, watch_id: str) -> WatchOut:
    scoped, watch, widget = await _watch(request, principal, watch_id)
    return WatchOut.of(watch, widget, *await _day(request, scoped))


@watches.post("/{watch_id}/{verb}")
async def change_watch(
    request: Request,
    principal: PrincipalDep,
    watch_id: str,
    verb: Literal["pause", "resume", "stop"],
) -> WatchOut:
    """The receipt's Pause, Resume and Stop. 409 when the watch isn't in a state the verb
    applies to (already ended, or still an ask)."""
    scoped, watch, widget = await _watch(request, principal, watch_id)
    repo = _watch_repo(request)
    now = datetime.now(UTC)
    if verb == "stop":
        done = await repo.stop(scoped, watch.session_id, watch.id, now=now)
    elif verb == "pause":
        done = await repo.pause(scoped, watch.session_id, watch.id, now=now)
    else:
        done = await repo.resume(scoped, watch.session_id, watch.id, now=now)
    if done is None:
        raise HTTPException(status_code=409, detail="This watch has ended or isn't running.")
    return WatchOut.of(done, widget, *await _day(request, scoped))


@watches.post("/{watch_id}/answer/{verb}")
async def answer_watch(
    request: Request,
    principal: PrincipalDep,
    watch_id: str,
    verb: Literal["approve", "decline"],
    body: Answer,
) -> WatchOut:
    """The receipt's Allow or Don't on a watch Dave asked for, bound to what the card showed."""
    scoped, watch, widget = await _watch(request, principal, watch_id)
    repo = _watch_repo(request)
    now = datetime.now(UTC)
    try:
        if verb == "approve":
            done = await repo.approve(
                scoped, watch.session_id, watch.id, digest=body.digest, now=now
            )
        else:
            declined = await repo.decline(
                scoped, watch.session_id, watch.id, digest=body.digest, now=now
            )
            done = await repo.get(scoped, watch.id) if declined else None
    except StaleWatch as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except WatchRefused as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if done is None:
        raise HTTPException(status_code=404, detail="no watch waiting for you")
    return WatchOut.of(done, widget, *await _day(request, scoped))


# --- the chat panel's Tasks tab and the Tasks page's Watching chip (W4) ----------------------


def _open_watches(rows: list[Watch], now: datetime) -> list[Watch]:
    # One past its end that the lane hasn't swept yet holds no place: it isn't listed.
    return [w for w in rows if w.state(now) != "ended"]


@router.get("/{session_id}/watches")
async def chat_watches(
    request: Request, principal: PrincipalDep, session_id: str
) -> list[WatchOut]:
    """The chat's open watches (asking, running or paused), oldest first, for its Tasks tab."""
    scoped = await _scoped(request, principal, session_id)
    repo = _watches(request)
    if repo is None:
        return []
    rows = _open_watches(await repo.chat(scoped, session_id), datetime.now(UTC))
    widgets = {w.id: w for w in await _repo(request).list(scoped, session_id)}
    today, tz = await _day(request, scoped)
    return [WatchOut.of(w, widgets.get(w.widget_id), today, tz) for w in rows]


class ChatWidgetsOut(BaseModel):
    widgets: list[CardOut]
    # The per-chat cap, so the tab's "2 of 5" is the box's number, not the page's.
    max: int


@router.get("/{session_id}/widgets")
async def chat_widgets(
    request: Request, principal: PrincipalDep, session_id: str
) -> ChatWidgetsOut:
    """The chat's widgets as their cards show them, each with its watch line, for its Tasks
    tab: the tab's Run and controls go through the card's own routes."""
    scoped = await _scoped(request, principal, session_id)
    repo = _watches(request)
    rows = await repo.chat(scoped, session_id) if repo else []
    watched = {w.widget_id: w for w in _open_watches(rows, datetime.now(UTC))}
    today = await _today(request, scoped)
    return ChatWidgetsOut(
        widgets=[
            CardOut.of(w, watch=watched.get(w.id), today=today)
            for w in await _repo(request).list(scoped, session_id)
        ],
        max=MAX_WIDGETS_PER_CHAT,
    )


class BoxWatchOut(BaseModel):
    """One open watch on the Tasks page's *Watching* view and the floating watch button: its
    name, its widget's newest picture, where it stands and its newest news, and its chat. Its
    id is the jump target too: the app opens the chat at the receipt card that names it."""

    id: str
    session_id: str
    chat_title: str
    agent: str
    name: str
    state: str
    every_seconds: int
    expires_at: str
    failing: bool
    widget_id: str = ""
    title: str = ""
    image_id: str | None = None
    push_when: str = ""
    started_at: str | None = None
    last_run_at: str | None = None
    last_error: str | None = None
    last_push_at: str | None = None
    last_push_line: str | None = None
    paused_at: str | None = None
    last_ok_at: str | None = None
    pushed_today: bool = False

    @classmethod
    def of(
        cls, item: Listed, now: datetime, today: date | None = None, tz: ZoneInfo | None = None
    ) -> "BoxWatchOut":
        w = item.watch
        return cls(
            id=w.id,
            session_id=w.session_id,
            chat_title=item.chat_title,
            agent=item.agent,
            name=item.widget_name,
            state=w.state(now),
            every_seconds=w.every_seconds,
            expires_at=w.expires_at.isoformat(),
            failing=w.dead,
            widget_id=w.widget_id,
            title=item.widget_title,
            image_id=item.image_id,
            push_when=w.push_when,
            started_at=(w.approved_at or w.created_at).isoformat(),
            last_run_at=w.last_watch_run_at.isoformat() if w.last_watch_run_at else None,
            # The box-wide list names the cause in the box's words, as the push did: the raw
            # error can carry a feed's text or an address.
            last_error=error_words(w.last_error) if w.last_error else None,
            last_push_at=w.last_push_at.isoformat() if w.last_push_at else None,
            last_push_line=w.last_push_line,
            paused_at=w.paused_at.isoformat() if w.paused_at else None,
            last_ok_at=item.last_ok_at.isoformat() if item.last_ok_at else None,
            pushed_today=pushed_on(w.last_push_at, today or now.date(), tz or ZoneInfo("UTC")),
        )


class BoxWatchesOut(BaseModel):
    watches: list[BoxWatchOut]
    # The box-wide cap, for the Tasks page's "3 of 10".
    max: int


@watches.get("")
async def box_watches(request: Request, principal: PrincipalDep) -> BoxWatchesOut:
    """Every chat's open watches, for the Tasks page's *Watching* chip. One past its end that
    the lane hasn't swept yet is left out: it holds no place."""
    repo = _watches(request)
    if repo is None:
        return BoxWatchesOut(watches=[], max=MAX_ON_BOX)
    now = datetime.now(UTC)
    ctx = ctx_for(principal)
    today, tz = await _day(request, ctx)
    rows = [BoxWatchOut.of(item, now, today, tz) for item in await repo.listed(ctx, now=now)]
    return BoxWatchesOut(watches=[r for r in rows if r.state != "ended"], max=MAX_ON_BOX)


# --- the chats list's watch pill ------------------------------------------------------------


class WatchPill(BaseModel):
    """What a Chats row's watch pill shows: how many open watches the chat holds, the one word
    that matters most of them (failing, then pushed today, then watching, then paused or
    asking), and the time the soonest-ending running one has left, as its start and end."""

    count: int
    state: Literal["failing", "pushed", "watching", "paused", "asking"]
    started_at: str
    expires_at: str


_PILL_RANK: Final = ("failing", "pushed", "watching", "paused", "asking")


def _pill_state(w: Watch, now: datetime, today: date, tz: ZoneInfo) -> str:
    state = w.state(now)
    if state in ("paused", "asking"):
        return state
    if w.dead:
        return "failing"
    if pushed_on(w.last_push_at, today, tz):
        return "pushed"
    return "watching"


async def watch_pills(
    request: Request, ctx: SessionContext, *, now: datetime | None = None
) -> dict[str, WatchPill]:
    """Each chat's watch pill, by chat id, for the chats list. Read under the context the
    list itself is read with, so a chat the list can't show lends no pill. A failed read lends
    none: the pill never keeps the chats list from loading."""
    repo = _watches(request)
    if repo is None:
        return {}
    now = now or datetime.now(UTC)
    try:
        listed = await repo.listed(ctx, now=now)
    except Exception:  # noqa: BLE001
        log.warning("widgets.watch_pills_failed", exc_info=True)
        return {}
    tz_name = await owner_zone(getattr(request.app.state, "settings_store", None), ctx)
    tz = owner_tz(tz_name)
    today = owner_today(now, tz_name)
    by_chat: dict[str, list[Watch]] = {}
    for item in listed:
        if item.watch.state(now) != "ended":
            by_chat.setdefault(item.watch.session_id, []).append(item.watch)
    out: dict[str, WatchPill] = {}
    for chat, rows in by_chat.items():
        states = [_pill_state(w, now, today, tz) for w in rows]
        top = min(states, key=_PILL_RANK.index)
        # The ring counts down the running one that ends first; with none running, the first.
        running = [w for w in rows if w.state(now) == "watching"] or rows
        soonest = min(running, key=lambda w: w.expires_at)
        out[chat] = WatchPill(
            count=len(rows),
            state=cast(Any, top),
            started_at=(soonest.approved_at or soonest.created_at).isoformat(),
            expires_at=soonest.expires_at.isoformat(),
        )
    return out


# --- the Tasks page's Widgets view: schedules and helpers, box-wide -------------------------


class StandingWidgetOut(BaseModel):
    """One widget with a schedule or a helper, under its chat: its newest picture, when it runs
    and what its helper looks for, in the same lines its card shows."""

    id: str
    session_id: str
    chat_title: str
    agent: str
    name: str
    title: str
    image_id: str | None = None
    approved: bool
    schedule: ScheduleLine | None = None
    helper: HelperLine | None = None


class StandingOut(BaseModel):
    widgets: list[StandingWidgetOut]
    # The helpers set on the box and its cap, for "3 of 8 helpers".
    helpers: int
    max_helpers: int
    # Pause all helpers: the widgets keep running on their last result, and no helper starts.
    paused: bool


async def _standing(request: Request, ctx: SessionContext) -> StandingOut:
    repo = _repo(request)
    rows = await repo.standing(ctx)
    store = getattr(request.app.state, "settings_store", None)
    paused = bool(store is not None and await store.widget_helpers_paused(ctx))
    return StandingOut(
        widgets=[
            StandingWidgetOut(
                id=w.id,
                session_id=w.session_id,
                chat_title=title,
                agent=agent,
                name=w.name,
                title=w.shown_title,
                image_id=w.last_image_id,
                approved=w.approved,
                schedule=ScheduleLine.of(w),
                helper=HelperLine.of(w),
            )
            for w, title, agent in rows
        ],
        helpers=await repo.helpers(ctx),
        max_helpers=widgetresearch.MAX_HELPERS,
        paused=paused,
    )


@standing.get("")
async def widget_tasks(request: Request, principal: PrincipalDep) -> StandingOut:
    """Every chat's scheduled widgets and widgets with helpers, for the Tasks page."""
    return await _standing(request, ctx_for(principal))


@standing.post("/helpers/{verb}")
async def pause_helpers(
    request: Request, principal: PrincipalDep, verb: Literal["pause", "resume"]
) -> StandingOut:
    """Pause or resume every helper at once. A run already going finishes; none starts while
    paused, on a schedule or from Update now."""
    store = getattr(request.app.state, "settings_store", None)
    if store is None:
        raise HTTPException(status_code=503, detail="this box has no settings store")
    ctx = ctx_for(principal)
    await store.set_widget_helpers_paused(ctx, verb == "pause")
    log.info("widget.helpers_paused", paused=verb == "pause")
    return await _standing(request, ctx)
