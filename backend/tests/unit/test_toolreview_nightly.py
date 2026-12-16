"""The nightly tool-use review pass and its weekly report, over fakes.

What matters: the pass runs only on a local model and only in the owner's small hours, steps
aside for jmolt and for the off switch, stores every conversation's verdict (a failed read as
an `error` row that a later night retries), keeps a firewalled conversation's words out of
what it stores, and writes Monday's report into a new chat once the week is read.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.db.session import SessionContext
from jbrain.toolreview import nightly
from jbrain.toolreview.judge import Finding, Judgment
from jbrain.toolreview.nightly import (
    ENABLED_KEY,
    ToolReviewRunner,
    conversation_context,
    finding_dicts,
    is_sensitive,
    last_full_week,
    local_midnight,
    tool_sources,
)
from jbrain.toolreview.render import StoredTurn, build_turns
from jbrain.toolreview.repo import REPORT_ORIGIN, Conversation, Pending, Report, ReviewRow
from jbrain.toolreview.rules import Call
from tests.unit.fakes import FakeSettingsStore

_CTX = SessionContext(principal_id="owner-1", principal_kind="owner")
_SID = "11111111-1111-1111-1111-111111111111"
_STEP = {"name": "search_notes", "ok": False, "summary": "bad date", "args": {"since": "June"}}


def _conv(**kw: Any) -> Conversation:
    base: dict[str, Any] = {
        "session_id": _SID,
        "agent": "jerv",
        "title": "Find the receipt",
        "origin": None,
        "parent_session_id": None,
        "domain_scopes": [],
        "note_domain": None,
        "from_seq": 10,
        "through_seq": 11,
        "activity_at": datetime(2026, 12, 9, 15, tzinfo=UTC),
        "first_call": 1,
        "prior_summary": "",
        "attempts": 0,
        "turns": [
            StoredTurn(10, "user", "find it", [], "", None),
            StoredTurn(11, "assistant", "here", [_STEP, {**_STEP, "ok": True}], "", "end_turn"),
        ],
    }
    return Conversation(**{**base, **kw})


@dataclass
class _Repo:
    convs: list[Conversation] = field(default_factory=list)
    saved: list[ReviewRow] = field(default_factory=list)
    stored: dict[date, Report] = field(default_factory=dict)
    week_rows: list[ReviewRow] = field(default_factory=list)
    names: list[str] = field(default_factory=lambda: ["Quorra"])
    pending_calls: list[dict[str, Any]] = field(default_factory=list)

    async def pending(self, ctx: Any, *, before: datetime, since: datetime, limit: int = 500):
        self.pending_calls.append({"before": before, "since": since})
        return [Pending(c.session_id, c.from_seq, c.through_seq) for c in self.convs]

    async def pending_count(self, ctx: Any, *, before: datetime, since: datetime) -> int:
        return len(self.convs)

    async def load(self, ctx: Any, pending: Pending) -> Conversation | None:
        return next((c for c in self.convs if c.from_seq == pending.from_seq), None)

    async def save(self, ctx: Any, row: ReviewRow) -> None:
        self.saved.append(row)

    async def reviews_between(self, ctx: Any, start: datetime, end: datetime):
        return [r for r in self.week_rows if start <= r.activity_at < end]

    async def report(self, ctx: Any, week_start: date) -> Report | None:
        return self.stored.get(week_start)

    async def latest_report(self, ctx: Any) -> Report | None:
        return self.stored[max(self.stored)] if self.stored else None

    async def reports(self, ctx: Any, limit: int = 52) -> list[Report]:
        return [self.stored[k] for k in sorted(self.stored, reverse=True)][:limit]

    async def save_report(self, ctx: Any, report: Report) -> None:
        self.stored[report.week_start] = report

    async def person_names(self, ctx: Any) -> list[str]:
        return self.names


class _Router:
    def __init__(self, replies: list[Any] | None = None, provider: str = "local") -> None:
        self.replies = replies or []
        self.provider = provider
        self.calls: list[dict[str, Any]] = []

    async def effective_spec(self, task: str) -> tuple[str, str]:
        return (self.provider, "qwen4")

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        reply = self.replies.pop(0) if self.replies else {"findings": [], "verdict": "clean"}
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(parsed=reply)


@dataclass
class _Sessions:
    created: list[dict[str, Any]] = field(default_factory=list)

    async def create(self, ctx: Any, **kw: Any) -> Any:
        self.created.append(kw)
        return SimpleNamespace(id="22222222-2222-2222-2222-222222222222")


@dataclass
class _Transcript:
    exchanges: list[dict[str, Any]] = field(default_factory=list)

    async def record_exchange(self, ctx: Any, **kw: Any) -> str:
        self.exchanges.append(kw)
        return "turn"


class _Bus:
    def __init__(self) -> None:
        self.notes: list[Any] = []

    def publish(self, note: Any) -> None:
        self.notes.append(note)


def _runner(repo: _Repo, router: _Router, store: FakeSettingsStore | None = None):
    return ToolReviewRunner(
        maker=None,  # type: ignore[arg-type]
        router=router,  # type: ignore[arg-type]
        repo=repo,  # type: ignore[arg-type]
        settings_store=store or FakeSettingsStore(),  # type: ignore[arg-type]
        sessions=_Sessions(),  # type: ignore[arg-type]
        transcript=_Transcript(),  # type: ignore[arg-type]
        notify=_Bus(),  # type: ignore[arg-type]
    )


@pytest.fixture(autouse=True)
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(nightly, "owner_principal_id", owner)


_BAD = {
    "findings": [
        {
            "call": 2,
            "turn": 1,
            "category": "blind_retry",
            "severity": "medium",
            "what_happened": "retried with Quorra's date",
            "should_have": "fixed the date",
        }
    ],
    "dismissed": [],
    "verdict": "problems",
    "summary": "retried blindly",
}


async def test_a_pass_reviews_every_pending_conversation_with_flags_and_findings() -> None:
    repo = _Repo(convs=[_conv()])
    router = _Router([_BAD])
    result = await _runner(repo, router).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert (result.reviewed, result.failed, result.stopped) == (1, 0, "done")
    assert repo.pending_calls[0]["since"] == datetime(2026, 12, 2, tzinfo=UTC)
    (row,) = repo.saved
    assert row.verdict == "problems" and row.calls == 2 and row.failed_calls == 1
    assert [f["code"] for f in row.flags] == ["failed", "retry_unchanged"]
    (finding,) = row.findings
    assert finding["tool"] == "search_notes"
    assert finding["args"] == '{"since": "June"}'
    assert row.model == "qwen4" and row.attempts == 1 and row.summary == "retried blindly"
    assert router.calls[0]["task"] == "agent.tool_review"
    assert "#1 search_notes" in router.calls[0]["user_text"]


async def test_a_firewalled_conversation_keeps_no_words() -> None:
    repo = _Repo(convs=[_conv(note_domain="health")])
    await _runner(repo, _Router([_BAD])).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    (row,) = repo.saved
    assert row.sensitive and row.title == "" and row.summary == ""
    (finding,) = row.findings
    assert finding["what_happened"] == finding["should_have"] == ""
    assert "args" not in finding and finding["category"] == "blind_retry"


async def test_a_chat_that_read_firewalled_data_earlier_stays_firewalled() -> None:
    tagged = [{"name": "read_labs", "ok": True, "sources": [{"domain": "health"}]}]
    for conv in (_conv(earlier_tools=[tagged]), _conv(prior_sensitive=True)):
        repo = _Repo(convs=[conv])
        await _runner(repo, _Router([_BAD])).review_pass(
            _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
        )
        (row,) = repo.saved
        assert row.sensitive and row.title == ""
        assert all(f["detail"] == "" for f in row.flags if f["code"] != "turn_limit")
        assert "args" not in row.findings[0]


async def test_a_pass_stops_between_windows_and_stores_nothing() -> None:
    store = FakeSettingsStore()
    # Enough calls that the read takes more than one window.
    step = {"name": "fetch", "ok": True, "summary": "r" * 500}
    steps = [{**step, "args": {"u": f"{i:04d}" * 100}} for i in range(200)]
    many = [
        StoredTurn(10, "user", "go", [], "", None),
        StoredTurn(11, "assistant", "done", steps, "", "end_turn"),
    ]
    repo = _Repo(convs=[_conv(turns=many)])

    class _HoldAfterFirst(_Router):
        async def complete(self, task: str, **kw: Any) -> Any:
            store.values["jmolt_night_hold_name"] = ["gpt-oss"]
            return await super().complete(task, **kw)

    result = await _runner(repo, _HoldAfterFirst(), store).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert result.stopped == "night_hold" and repo.saved == []


async def test_a_failed_read_is_stored_as_an_error_to_retry() -> None:
    repo = _Repo(convs=[_conv(attempts=1)])
    result = await _runner(repo, _Router([RuntimeError("engine down")])).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert (result.reviewed, result.failed) == (0, 1)
    (row,) = repo.saved
    assert row.verdict == "error" and "engine down" in row.error and row.attempts == 2


@pytest.mark.parametrize(
    ("provider", "values", "deadline", "stopped"),
    [
        ("xai", {}, None, "not_local"),
        ("local", {"jmolt_night_hold_name": ["gpt-oss"]}, None, "night_hold"),
        ("local", {ENABLED_KEY: False}, None, "disabled"),
        ("local", {}, datetime(2000, 1, 1, tzinfo=UTC), "deadline"),
    ],
)
async def test_a_pass_stops_before_reading(
    provider: str, values: dict[str, Any], deadline: datetime | None, stopped: str
) -> None:
    repo = _Repo(convs=[_conv()])
    router = _Router(provider=provider)
    runner = _runner(repo, router, FakeSettingsStore(values=dict(values)))
    result = await runner.review_pass(_CTX, before=datetime.now(UTC), deadline=deadline)
    assert result.stopped == stopped
    assert repo.saved == [] and router.calls == []
    if stopped == "not_local":
        assert "local model" in runner.status.skipped_reason


async def test_a_route_that_leaves_the_box_mid_pass_spends_no_attempts() -> None:
    repo = _Repo(convs=[_conv(session_id="a"), _conv(session_id="b")])
    router = _Router([_BAD])
    real_complete = router.complete

    async def then_cloud(task: str, **kw: Any) -> Any:
        router.provider = "xai"
        return await real_complete(task, **kw)

    router.complete = then_cloud  # type: ignore[method-assign]
    result = await _runner(repo, router).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    assert result.stopped == "not_local"
    assert [r.session_id for r in repo.saved] == ["a"]


async def test_a_conversation_deleted_mid_pass_is_skipped() -> None:
    repo = _Repo(convs=[_conv()])
    repo.load = lambda ctx, pending: asyncio.sleep(0, None)  # type: ignore[method-assign]
    result = await _runner(repo, _Router()).review_pass(_CTX, before=datetime.now(UTC))
    assert result.reviewed == 0 and repo.saved == []


def _row(day: int, **kw: Any) -> ReviewRow:
    base: dict[str, Any] = {
        "session_id": _SID,
        "agent": "jerv",
        "title": "Quorra's homework",
        "from_seq": 1,
        "through_seq": 2,
        "activity_at": datetime(2026, 12, day, 15, tzinfo=UTC),
        "turns": 1,
        "calls": 4,
        "failed_calls": 1,
        "flags": [],
        "findings": [
            {
                "call": 1,
                "turn": 1,
                "category": "bad_arguments",
                "severity": "high",
                "what_happened": "asked Quorra",
                "should_have": "x",
                "tool": "search_notes",
            }
        ],
        "dismissed": [],
        "verdict": "problems",
        "summary": "",
        "sensitive": False,
    }
    return ReviewRow(**{**base, **kw})


async def test_build_report_writes_a_scrubbed_chat_and_notifies() -> None:
    repo = _Repo(week_rows=[_row(9), _row(2, calls=7)])
    router = _Router(
        [{"headline": "Quorra again.", "patterns": [{"id": "P1", "likely_cause": "c"}]}]
    )
    runner = _runner(repo, router)
    report = await runner.build_report(_CTX, date(2026, 12, 7), "UTC")
    assert report is not None and report.session_id is not None
    assert "Quorra" not in report.body_md and "[person] again." in report.body_md
    assert "| Tool calls | 4 | 7 |" in report.body_md
    assert repo.stored[date(2026, 12, 7)] is report
    assert report.stats["patterns"] == 1
    (created,) = runner.sessions.created  # type: ignore[attr-defined]
    assert created["origin"] == REPORT_ORIGIN and created["title"].startswith("Tool-use review")
    assert created["agent"] == nightly.REPORT_AGENT
    (exchange,) = runner.transcript.exchanges  # type: ignore[attr-defined]
    assert exchange["assistant_text"] == report.body_md
    (note,) = runner.notify.notes  # type: ignore[attr-defined, union-attr]
    assert note.kind == "task_run" and note.ref == report.session_id
    assert runner.status.last_report_week == "2026-12-07"


async def test_build_report_survives_a_failed_writer_and_skips_an_empty_week() -> None:
    repo = _Repo(week_rows=[_row(9)])
    runner = _runner(repo, _Router([RuntimeError("nope")]))
    report = await runner.build_report(_CTX, date(2026, 12, 7), "UTC", deliver=False)
    assert report is not None and report.session_id is None
    assert "## Headline" not in report.body_md and "### P1." in report.body_md
    assert await runner.build_report(_CTX, date(2026, 11, 2), "UTC", skip_empty=True) is None


async def test_tick_runs_only_in_the_window_and_reports_on_monday() -> None:
    repo = _Repo(convs=[_conv()], week_rows=[_row(9)])
    store = FakeSettingsStore(values={"owner_timezone": "America/New_York"})
    runner = _runner(repo, _Router(), store)
    monday_noon = datetime(2026, 12, 14, 17, tzinfo=UTC)  # 12:00 in New York
    assert await runner.tick(monday_noon) is False
    # Past the night's end with the week unreported: written from what was read.
    assert date(2026, 12, 7) in repo.stored
    night = datetime(2026, 12, 15, 7, tzinfo=UTC)  # 02:00 in New York
    assert await runner.tick(night) is True
    assert await runner.tick(night) is False  # one pass at a time
    await runner._task  # type: ignore[misc]
    assert len(repo.saved) == 1
    assert runner.status.last_outcome == "done" and runner.status.running is False


async def test_tick_holds_off_when_disabled_held_or_idle() -> None:
    night = datetime(2026, 12, 15, 3, tzinfo=UTC)
    disabled = _runner(
        _Repo(convs=[_conv()]), _Router(), FakeSettingsStore(values={ENABLED_KEY: False})
    )
    assert await disabled.tick(night) is False
    held = _runner(
        _Repo(convs=[_conv()]),
        _Router(),
        FakeSettingsStore(values={"jmolt_night_hold_name": ["m"]}),
    )
    assert await held.tick(night) is False
    idle_repo = _Repo(week_rows=[_row(9)])
    idle = _runner(idle_repo, _Router())
    assert await idle.tick(night) is False
    assert date(2026, 12, 7) in idle_repo.stored  # nothing left to read: report now


async def test_one_report_per_week_however_many_ask_at_once() -> None:
    repo = _Repo(week_rows=[_row(9)])
    runner = _runner(repo, _Router())
    got = await asyncio.gather(
        *(runner.build_report(_CTX, date(2026, 12, 7), "UTC", skip_empty=True) for _ in range(3))
    )
    assert sum(r is not None for r in got) == 1
    assert len(runner.sessions.created) == 1  # type: ignore[attr-defined]


async def test_an_empty_week_is_asked_about_once() -> None:
    repo = _Repo()
    runner = _runner(repo, _Router())
    calls: list[datetime] = []
    original = repo.reviews_between

    async def counted(ctx: Any, start: datetime, end: datetime) -> list[ReviewRow]:
        calls.append(start)
        return await original(ctx, start, end)

    repo.reviews_between = counted  # type: ignore[method-assign]
    afternoon = datetime(2026, 12, 15, 18, tzinfo=UTC)
    await runner.tick(afternoon)
    await runner.tick(afternoon)
    assert len(calls) == 1 and repo.stored == {}
    # A pass that stores reviews makes the week worth asking about again.
    repo.convs = [_conv()]
    await runner.review_pass(_CTX, before=afternoon)
    await runner.tick(afternoon)
    assert len(calls) == 2


async def test_report_now_records_its_outcome() -> None:
    repo = _Repo(week_rows=[_row(9)])
    runner = _runner(repo, _Router())
    assert await runner.report_now(date(2026, 12, 7), deliver=False) is True
    await runner._task  # type: ignore[misc]
    assert runner.status.last_outcome == "report" and date(2026, 12, 7) in repo.stored

    async def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("no db")

    repo.reviews_between = boom  # type: ignore[method-assign]
    assert await runner.report_now(date(2026, 11, 30), deliver=True) is True
    await runner._task  # type: ignore[misc]
    assert "no db" in runner.status.last_error


async def test_an_existing_report_is_not_rewritten() -> None:
    repo = _Repo(week_rows=[_row(9)])
    existing = Report(date(2026, 12, 7), date(2026, 12, 13), "old", {}, None, datetime.now(UTC))
    repo.stored[existing.week_start] = existing
    runner = _runner(repo, _Router())
    await runner.tick(datetime(2026, 12, 15, 18, tzinfo=UTC))
    assert repo.stored[existing.week_start].body_md == "old"


async def test_run_now_reviews_today_and_refuses_a_second_pass() -> None:
    repo = _Repo(convs=[_conv()])
    runner = _runner(repo, _Router())
    assert await runner.run_now() is True
    assert await runner.run_now() is False
    await runner._task  # type: ignore[misc]
    assert len(repo.saved) == 1 and runner.status.running is False
    await runner.stop()


async def test_run_now_records_a_failure_on_the_status() -> None:
    repo = _Repo(convs=[_conv()])

    async def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("db gone")

    repo.pending = boom  # type: ignore[method-assign]
    runner = _runner(repo, _Router())
    assert await runner.run_now() is True
    await runner._task  # type: ignore[misc]
    assert "db gone" in runner.status.last_error


async def test_no_owner_means_no_work(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(maker: Any) -> None:
        return None

    monkeypatch.setattr(nightly, "owner_principal_id", none)
    runner = _runner(_Repo(convs=[_conv()]), _Router())
    assert await runner.tick() is False
    assert await runner.run_now() is False


def test_last_full_week_and_local_midnight() -> None:
    assert last_full_week(date(2026, 12, 16)) == (date(2026, 12, 7), date(2026, 12, 13))
    assert last_full_week(date(2026, 12, 14)) == (date(2026, 12, 7), date(2026, 12, 13))
    assert local_midnight("America/New_York", date(2026, 12, 14)) == datetime(
        2026, 12, 14, 5, tzinfo=UTC
    )


def test_sensitivity_reads_scopes_steps_and_the_note() -> None:
    assert not is_sensitive(_conv())
    assert is_sensitive(_conv(domain_scopes=["finance"]))
    assert is_sensitive(_conv(note_domain="location"))
    tagged = [{"name": "read_note", "ok": True, "sources": [{"domain": "health"}]}]
    turns = [StoredTurn(1, "assistant", "x", tagged, "", None)]
    assert is_sensitive(_conv(turns=turns))
    # A sub-agent's scopes (its steps arrive through earlier_tools) mark the parent.
    assert is_sensitive(_conv(linked_scopes=["health"]))


def test_finding_dicts_attach_the_call_only_when_safe() -> None:
    judgment = Judgment(
        findings=[
            Finding(1, 1, "loop", "low", "w", "s", "t"),
            Finding(0, 1, "missed_call", "low", "w", "s"),
        ]
    )
    calls = {1: Call(1, 1, "t", {"a": 1}, True, "res", None)}
    open_rows = finding_dicts(judgment, calls, sensitive=False)
    assert open_rows[0]["args"] == '{"a": 1}' and open_rows[0]["result"] == "res"
    assert "args" not in open_rows[1]
    closed = finding_dicts(judgment, calls, sensitive=True)
    assert all("args" not in r and r["what_happened"] == "" for r in closed)


class _Tool:
    def __init__(self, description: str) -> None:
        self.toolfile = SimpleNamespace(description=description)

        async def handler(args: Any, ctx: Any) -> str:
            return ""

        self.handler = handler


class _Registry:
    def __init__(self, tools: dict[str, _Tool]) -> None:
        self.tools = tools

    def __contains__(self, name: object) -> bool:
        return name in self.tools

    def names(self) -> frozenset[str]:
        return frozenset(self.tools)

    def get(self, name: str) -> _Tool:
        return self.tools[name]


def test_conversation_context_describes_used_and_offered_tools() -> None:
    conv = _conv(agent="archivist", parent_session_id=_SID, prior_summary="read mail twice")
    turns = build_turns(conv.turns)
    registry = _Registry({"search_notes": _Tool("\n  Search the notes.\nMore.")})
    text = conversation_context(conv, turns, registry)  # type: ignore[arg-type]
    assert "Persona: archivist (a sub-agent)" in text
    assert "- search_notes: Search the notes." in text
    assert "Earlier in this conversation (already reviewed): read mail twice" in text
    assert "Other tools it was offered:" in text
    jerv = conversation_context(_conv(agent="curator"), turns, None)
    assert "every knowledge tool in its scope" in jerv
    assert "(no longer registered)" in jerv


def test_tool_sources_point_at_the_sidecar_and_handler() -> None:
    assert tool_sources(None) == {}
    # A handler outside the package names no module; the sidecar is found by its name.
    sources = tool_sources(_Registry({"add_list_item": _Tool("x")}))  # type: ignore[arg-type]
    assert sources == {"add_list_item": ["backend/src/jbrain/agent/tools/add_list_item.tool"]}


def test_status_reads_as_a_dict() -> None:
    assert nightly.Status(reviewed=3).as_dict()["reviewed"] == 3
