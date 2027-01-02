"""A widget's research helper at work: one sub-agent run in the widget's own helper chat, the
fill into its declared shape, and the snapshot its code reads (WIDGET_HELPERS_PLAN.md §3)."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.agent import widgethelper
from jbrain.agent.briefs import FEED_TAG
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.widgethelper import HELPER_TOOLS, ResearchRunner, helper_profile
from jbrain.agent.widgets import Widget
from jbrain.db.session import SessionContext
from tests.unit.test_widgettools import _widget

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
OWNER = SessionContext(principal_id="owner-pid", principal_kind="owner")
BLOCK = {
    "name": "outlook.json",
    "mode": "agent",
    "queries": ["NVDA stock news today"],
    "brief": "Today's top stories about NVDA",
    "fields": [
        {"key": "headline", "type": "string", "max": 100},
        {"key": "stance", "type": "enum", "values": ["up", "down", "mixed"]},
    ],
    "rows": 2,
    "max_age_h": 24,
}
STEPS = [
    {"name": "web_search", "web_sources": [{"url": "https://www.reuters.com/a", "title": "A"}]},
    {"name": "web_fetch", "web_sources": [{"url": "https://cnbc.com/b", "title": "B"}]},
]
GOOD = {"items": [{"headline": "Chips rally", "stance": "up", "src": 1}], "note": None}


class Executor:
    def __init__(self, *, tools: list[dict[str, Any]] | None = None, fail: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.tools = STEPS if tools is None else tools
        self.fail = fail
        self.seen_live: list[bool] = []
        self.live: dict[str, object] | None = None

    async def run_turn(self, **kw: Any):  # type: ignore[no-untyped-def]
        self.calls.append(kw)
        if self.live is not None:
            self.seen_live.append(any(isinstance(v, _LiveTurn) for v in self.live.values()))
        if self.fail:
            raise RuntimeError("engine down")
        result = SimpleNamespace(
            text="Reuters says chips rallied.", stop_reason="end_turn", steps=3, cost_tokens=9
        )
        return SimpleNamespace(result=result, tools=self.tools, reasoning="thinking")


class Router:
    def __init__(self, *answers: object) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any):  # type: ignore[no-untyped-def]
        self.calls.append({"task": task, **kw})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(parsed=answer, text=json.dumps(answer), reasoning="fill thought")


class Sessions:
    def __init__(self) -> None:
        self.made: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.rows: dict[str, Any] = {
            "chat-1": SimpleNamespace(id="chat-1", agent="jerv", domain_scopes=("general",))
        }

    async def get(self, ctx, sid):  # type: ignore[no-untyped-def]
        return self.rows.get(sid)

    async def delete(self, ctx, sid):  # type: ignore[no-untyped-def]
        self.deleted.append(sid)

    async def create(self, ctx, **kw):  # type: ignore[no-untyped-def]
        self.made.append(kw)
        made = SimpleNamespace(id=f"helper-{len(self.made)}", **kw)
        self.rows[made.id] = made
        return made


class Widgets:
    def __init__(self) -> None:
        self.recorded: list[tuple[str, dict[str, Any], str | None]] = []
        self.blocks: list[Any] = []
        self.current: Widget | None = None
        self.gone = False

    async def record_research(  # type: ignore[no-untyped-def]
        self, ctx, widget_id, snapshot, *, helper_session_id=None, block=None
    ):
        if self.gone:
            return False
        self.recorded.append((widget_id, snapshot, helper_session_id))
        self.blocks.append(block)
        return True

    async def get(self, ctx, session_id, widget_id):  # type: ignore[no-untyped-def]
        return None if self.gone else self.current


class RunLog:
    def __init__(self) -> None:
        self.started: list[dict[str, Any]] = []
        self.finished: list[dict[str, Any]] = []

    async def start(self, ctx, **kw):  # type: ignore[no-untyped-def]
        self.started.append(kw)
        return f"run-{len(self.started)}"

    def bound(self, ctx, run_id):  # type: ignore[no-untyped-def]
        return object()

    async def finish(self, ctx, run_id, **kw):  # type: ignore[no-untyped-def]
        self.finished.append(kw)


class Transcript:
    def __init__(self) -> None:
        self.users: list[dict[str, Any]] = []
        self.answers: list[dict[str, Any]] = []

    async def record_user(self, ctx, **kw):  # type: ignore[no-untyped-def]
        self.users.append(kw)
        return "t"

    async def record_answer(self, ctx, **kw):  # type: ignore[no-untyped-def]
        self.answers.append(kw)

    async def keep_last_runs(self, ctx, session_id, keep):  # type: ignore[no-untyped-def]
        self.kept = (session_id, keep)
        return 0


class Store:
    def __init__(self, held: bool = False, paused: bool = False) -> None:
        self.held = held
        self.paused = paused

    async def widget_helpers_paused(self, ctx):  # type: ignore[no-untyped-def]
        return self.paused

    async def night_hold_names(self, ctx):  # type: ignore[no-untyped-def]
        return ["jmolt"] if self.held else []


def _helped(**kw: Any) -> Widget:
    return replace(_widget(session_id="chat-1", research=BLOCK), **kw)


def _runner(**kw: Any) -> tuple[ResearchRunner, SimpleNamespace]:
    parts = SimpleNamespace(
        executor=kw.pop("executor", Executor()),
        router=kw.pop("router", Router(GOOD)),
        sessions=Sessions(),
        widgets=Widgets(),
        runlog=RunLog(),
        transcript=Transcript(),
        live=kw.pop("live_turns", {}),
    )
    parts.executor.live = parts.live
    runner = ResearchRunner(
        widgets=parts.widgets,  # type: ignore[arg-type]
        sessions=parts.sessions,  # type: ignore[arg-type]
        executor=parts.executor,  # type: ignore[arg-type]
        runlog=parts.runlog,  # type: ignore[arg-type]
        transcript=parts.transcript,  # type: ignore[arg-type]
        router=parts.router,  # type: ignore[arg-type]
        live_turns=parts.live,
        clock=lambda: NOW,
        **kw,
    )
    return runner, parts


def test_the_helper_is_the_research_persona_narrowed_to_the_web() -> None:
    profile = helper_profile()
    assert profile.name == "research" and profile.tools == HELPER_TOOLS
    assert profile.extra_tools == frozenset() and profile.budget_multiplier == 1
    assert {"web_search", "web_fetch", "news", "current_time"} == HELPER_TOOLS


async def test_a_run_researches_in_its_own_chat_fills_and_keeps_the_snapshot() -> None:
    runner, p = _runner()
    assert await runner.research(OWNER, OWNER, _helped()) == "done"
    # The helper's own chat, a child of the widget's, with no memory: never the widget's chat.
    [made] = p.sessions.made
    assert made["parent_session_id"] == "chat-1" and made["agent"] == "research"
    assert made["no_memory"] is True and made["domain_scopes"] == ("general",)
    assert made["title"] == "Airspace sweep's helper"
    [call] = p.executor.calls
    assert call["agent_session_id"] == "helper-1" and call["profile"].tools == HELPER_TOOLS
    # Its only input is the approved block, framed.
    [message] = call["conversation"]
    assert (
        "Today's top stories about NVDA" in message.text and "NVDA stock news today" in message.text
    )
    assert "headline: text, 100 characters at most; stance: one of up, down, mixed" in message.text
    # It streamed live while it ran, and its live turn is gone once it ended.
    assert p.executor.seen_live == [True] and p.live == {}
    assert p.transcript.users[0]["session_id"] == "helper-1"
    assert p.transcript.answers[0]["reasoning"] == "thinking"
    assert p.runlog.finished[0]["status"] == "done"
    # The fill reads the findings and the numbered pages, both fenced as data.
    [fill] = p.router.calls
    assert fill["task"] == "widget.research_fill"
    assert f"<{FEED_TAG}" in fill["user_text"] and "[1] A (reuters.com)" in fill["user_text"]
    assert fill["json_schema"]["required"] == ["items", "note"]
    [(wid, snap, helper)] = p.widgets.recorded
    assert helper == "helper-1" and snap["error"] is None
    assert snap["items"] == [{"headline": "Chips rally", "stance": "up", "source": "reuters.com"}]
    assert snap["hosts"] == ["reuters.com"] and snap["run_id"] == "run-1"
    assert snap["fill_reasoning"] == "fill thought"
    # Its chat keeps a window of runs, each readable after it ended.
    assert p.transcript.kept == ("helper-1", 14)


async def test_the_next_run_reuses_the_helpers_chat() -> None:
    runner, p = _runner(router=Router(GOOD, GOOD))
    await runner.research(OWNER, OWNER, _helped())
    assert await runner.research(OWNER, OWNER, _helped(research_session_id="helper-1")) == "done"
    assert len(p.sessions.made) == 1
    assert [c["agent_session_id"] for c in p.executor.calls] == ["helper-1", "helper-1"]


async def test_a_refused_fill_gets_one_repair_naming_the_problem() -> None:
    bad = {"items": [{"headline": "h", "stance": "up", "src": 9}], "note": None}
    runner, p = _runner(router=Router(bad, GOOD))
    assert await runner.research(OWNER, OWNER, _helped()) == "done"
    assert "cites a page this run didn't read" in p.router.calls[1]["user_text"]


async def test_two_refused_fills_keep_the_old_snapshot() -> None:
    bad = {"items": [{"headline": 5, "stance": "up", "src": 1}], "note": None}
    before = {"items": [{"headline": "old"}], "produced_at": NOW.isoformat(), "hosts": ["a.com"]}
    runner, p = _runner(router=Router(bad, bad))
    widget = _helped(research_snapshot=before)
    assert await runner.research(OWNER, OWNER, widget) == "failed"
    [(_, snap, _)] = p.widgets.recorded
    assert snap["items"] == [{"headline": "old"}] and snap["produced_at"] == NOW.isoformat()
    assert snap["error"].startswith("the fill was refused twice")


@pytest.mark.parametrize(
    ("runner_kw", "error"),
    [
        ({"executor": Executor(fail=True)}, "the helper's run failed"),
        ({"executor": Executor(tools=[])}, "the helper read no pages"),
        ({"router": Router(RuntimeError("down"))}, "the fill call failed"),
    ],
)
async def test_a_failed_run_says_why_in_the_box_words_and_closes_its_run(
    runner_kw: dict[str, Any], error: str
) -> None:
    runner, p = _runner(**runner_kw)
    assert await runner.research(OWNER, OWNER, _helped()) == "failed"
    [(_, snap, _)] = p.widgets.recorded
    assert snap["error"] == error and p.live == {} and p.runlog.finished
    assert not runner.running


async def test_a_run_past_its_time_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(widgethelper.widgetresearch, "WALL_SECONDS", 0.01)

    class Slow(Executor):
        async def run_turn(self, **kw: Any):  # type: ignore[no-untyped-def]
            await asyncio.sleep(1)

    runner, p = _runner(executor=Slow())
    assert await runner.research(OWNER, OWNER, _helped()) == "failed"
    assert p.widgets.recorded[0][1]["error"] == "the helper ran past its time"


async def test_it_waits_its_turn() -> None:
    widget = _helped()
    tasks, _ = _runner(tasks_running=lambda: True)
    assert await tasks.why_not(OWNER) == "a future task is running"
    assert await tasks.research(OWNER, OWNER, widget) == "deferred"
    held, _ = _runner(settings_store=Store(held=True))
    assert await held.why_not(OWNER) == "the night hold is on"
    # Pause all helpers on the Tasks page holds every one, scheduled or Update now.
    paused, _ = _runner(settings_store=Store(paused=True))
    assert await paused.why_not(OWNER) == "helpers are paused"
    assert await paused.research(OWNER, OWNER, widget) == "deferred"
    full = {f"t{i}": _LiveTurn(session_id=f"s{i}") for i in range(3)}
    crowded, p = _runner(live_turns=full, max_concurrent=4)
    assert await crowded.why_not(OWNER) == "the box is busy with chats"
    assert await crowded.research(OWNER, OWNER, widget) == "deferred"
    assert p.executor.calls == [] and p.widgets.recorded == []
    free, _ = _runner(settings_store=Store())
    assert await free.why_not(OWNER) is None


async def test_one_helper_at_a_time() -> None:
    gate = asyncio.Event()

    class Held(Executor):
        async def run_turn(self, **kw: Any):  # type: ignore[no-untyped-def]
            await gate.wait()
            return await super().run_turn(**kw)

    runner, _ = _runner(executor=Held())
    first = asyncio.create_task(runner.research(OWNER, OWNER, _helped()))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert runner.running
    assert await runner.why_not(OWNER) == "another widget's helper is running"
    assert await runner.research(OWNER, OWNER, _helped(id="other")) == "deferred"
    gate.set()
    assert await first == "done" and not runner.running


async def test_a_widget_without_a_block_does_nothing() -> None:
    runner, p = _runner()
    assert await runner.research(OWNER, OWNER, _helped(research=None)) == "none"
    assert p.executor.calls == []


def test_the_helpers_step_and_token_limits_are_pinned() -> None:
    profile = helper_profile()
    assert profile.turn_steps == widgethelper.widgetresearch.MAX_STEPS
    assert profile.turn_cost_tokens == widgethelper.widgetresearch.MAX_COST_TOKENS


async def test_no_helper_runs_before_allow_or_once_its_chat_left_the_general_domain() -> None:
    runner, p = _runner()
    assert await runner.research(OWNER, OWNER, _helped(approved_at=None)) == "refused"
    p.sessions.rows["chat-1"].domain_scopes = ("health",)
    assert await runner.research(OWNER, OWNER, _helped()) == "refused"
    assert p.executor.calls == [] and p.sessions.made == []


async def test_the_owner_can_stop_a_running_helper_and_the_cap_frees_first() -> None:
    gate = asyncio.Event()

    class Held(Executor):
        async def run_turn(self, **kw: Any):  # type: ignore[no-untyped-def]
            await gate.wait()
            return await super().run_turn(**kw)

    class Watching(Transcript):
        async def record_answer(self, ctx, **kw):  # type: ignore[no-untyped-def]
            # The live turn is off the cap before the answer is written.
            self.live_then = dict(parts.live)
            await super().record_answer(ctx, **kw)

    runner, parts = _runner(executor=Held())
    parts.transcript = Watching()
    runner.transcript = parts.transcript  # type: ignore[assignment]
    run = asyncio.create_task(runner.research(OWNER, OWNER, _helped()))
    for _ in range(5):
        await asyncio.sleep(0)
    [live] = parts.live.values()
    assert isinstance(live, _LiveTurn) and "NVDA" in live.question
    assert live.task is not None
    live.task.cancel()
    assert await run == "failed"
    [(_, snap, _)] = parts.widgets.recorded
    assert snap["error"] == "the owner stopped the helper"
    assert (
        parts.transcript.live_then == {} and parts.runlog.finished[0]["stop_reason"] == "cancelled"
    )
    assert not runner.running


def test_a_snapshot_is_cut_to_fit_its_column() -> None:
    big = {
        "items": [{"headline": "x" * 300} for _ in range(10)],
        "fill_reasoning": "r" * 200_000,
    }
    fitted = widgethelper.widgetresearch.fits(big)
    assert fitted["fill_reasoning"] == "" and len(fitted["items"]) == 10
    assert len(json.dumps(fitted).encode()) <= widgethelper.widgetresearch.SNAPSHOT_BYTES


async def test_a_run_keeps_its_result_only_for_the_block_it_ran_for() -> None:
    runner, p = _runner()
    assert await runner.research(OWNER, OWNER, _helped()) == "done"
    assert p.widgets.blocks == [BLOCK]


async def test_a_run_that_kept_nothing_leaves_no_helper_chat_behind() -> None:
    runner, p = _runner()
    p.widgets.gone = True  # The block changed or the widget went mid-run.
    await runner.research(OWNER, OWNER, _helped())
    assert p.sessions.deleted == ["helper-1"]


async def test_a_widget_deleted_mid_run_takes_its_new_helper_chat_with_it() -> None:
    runner, p = _runner()
    p.widgets.gone = True
    assert await runner.research(OWNER, OWNER, _helped()) == "done"
    assert p.sessions.deleted == ["helper-1"]


async def test_a_stop_pressed_before_the_turn_starts_still_stops_it() -> None:
    class Early(Transcript):
        async def record_user(self, ctx, **kw):  # type: ignore[no-untyped-def]
            [live] = parts.live.values()
            live.cancel()  # type: ignore[attr-defined]
            await asyncio.sleep(0)
            return "t"

    runner, parts = _runner()
    runner.transcript = Early()  # type: ignore[assignment]
    assert await runner.research(OWNER, OWNER, _helped()) == "failed"
    assert parts.executor.calls == []
    assert parts.widgets.recorded[0][1]["error"] == "the owner stopped the helper"


async def test_a_card_shows_a_helper_running_whoever_started_it() -> None:
    gate = asyncio.Event()

    class Held(Executor):
        async def run_turn(self, **kw: Any):  # type: ignore[no-untyped-def]
            await gate.wait()
            return await super().run_turn(**kw)

    runner, _ = _runner(executor=Held())
    widget = _helped()
    run = asyncio.create_task(runner.research(OWNER, OWNER, widget))
    await asyncio.sleep(0)
    assert widgethelper.is_researching(widget.id)
    # The chat it streams into is known while it runs, before the row is told (a first run).
    for _ in range(20):
        if widgethelper.live_chat(widget.id):
            break
        await asyncio.sleep(0)
    assert widgethelper.live_chat(widget.id)
    gate.set()
    await run
    assert not widgethelper.is_researching(widget.id)
    assert widgethelper.live_chat(widget.id) is None


class _Searcher:
    async def search_news(self, query, *, time_range="day", limit=6):  # type: ignore[no-untyped-def]
        return [SimpleNamespace(title="Flu up", url="https://health.example.org/flu")]

    async def search(self, query, limit):  # type: ignore[no-untyped-def]
        return SimpleNamespace(hits=[])


class _Fetcher:
    async def fetch(self, url):  # type: ignore[no-untyped-def]
        return SimpleNamespace(
            title="Flu up", text="Cases rose this week.", gated=False, js_shell=False
        )


FIXED = {**BLOCK, "mode": "fixed"}
FIXED_FILL = {"items": [{"headline": "Flu up", "stance": "up", "src": 1}], "note": None}


async def test_a_health_widgets_fixed_helper_runs_no_model_search_and_fills_on_the_box() -> None:
    runner, p = _runner(router=Router(FIXED_FILL), searcher=_Searcher(), fetcher=_Fetcher())
    p.sessions.rows["chat-1"].domain_scopes = ("health",)
    assert await runner.research(OWNER, OWNER, _helped(research=FIXED)) == "done"
    # No sub-agent turn: the box searched the approved query itself.
    assert p.executor.calls == []
    [fill] = p.router.calls
    assert fill["local_only"] is True and "Cases rose this week." in fill["user_text"]
    [(_, snap, _)] = p.widgets.recorded
    assert snap["items"][0]["source"] == "health.example.org"
    assert p.transcript.answers[0]["tools"][0]["name"] == "web_fetch"
    assert p.sessions.made[0]["domain_scopes"] == ("health",)


async def test_an_everyday_fixed_helper_fills_on_the_usual_route() -> None:
    runner, p = _runner(router=Router(FIXED_FILL), searcher=_Searcher(), fetcher=_Fetcher())
    assert await runner.research(OWNER, OWNER, _helped(research=FIXED)) == "done"
    assert p.router.calls[0]["local_only"] is False


async def test_a_firewalled_widget_never_gets_a_searching_model_or_runs_without_a_searcher() -> (
    None
):
    runner, p = _runner(searcher=_Searcher(), fetcher=_Fetcher())
    p.sessions.rows["chat-1"].domain_scopes = ("finance",)
    assert await runner.research(OWNER, OWNER, _helped()) == "refused"
    bare, q = _runner()
    q.sessions.rows["chat-1"].domain_scopes = ("finance",)
    assert await bare.research(OWNER, OWNER, _helped(research=FIXED)) == "refused"
    assert p.executor.calls == [] and q.executor.calls == []


async def test_a_rescoped_widget_gets_a_helper_chat_stamped_as_it_is_now() -> None:
    runner, p = _runner(router=Router(FIXED_FILL), searcher=_Searcher(), fetcher=_Fetcher())
    p.sessions.rows["old-helper"] = SimpleNamespace(id="old-helper", domain_scopes=("general",))
    p.sessions.rows["chat-1"].domain_scopes = ("health",)
    widget = _helped(research=FIXED, research_session_id="old-helper")
    assert await runner.research(OWNER, OWNER, widget) == "done"
    assert p.sessions.deleted == ["old-helper"]
    assert p.sessions.made[0]["domain_scopes"] == ("health",)
