"""The tool-use review's workflow actions and weekly report, over fakes.

What matters: a run reviews only on a local model, steps aside when the box is held, stores
every conversation's verdict (a failed read as an `error` row a later run retries), keeps a
firewalled conversation's words out of what it stores, cuts a long stretch so one job ends
well inside the queue's stale-lock reclaim, continues itself until the run is done, and the
job that ends the run writes last week's report into a new chat.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from jbrain import model_calls
from jbrain.db.session import SessionContext
from jbrain.toolreview import nightly
from jbrain.toolreview.judge import Finding, Judgment
from jbrain.toolreview.nightly import (
    QUIET,
    REPORT_ACTION,
    REVIEW_ACTION,
    RUN_BUDGET,
    SLICE,
    ToolDoc,
    ToolReviewRunner,
    conversation_context,
    cut_stretch,
    finding_dicts,
    is_sensitive,
    last_full_week,
    load_tool_docs,
    local_midnight,
    tool_review_handlers,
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
        self.calls.append({"task": task, "about": model_calls.current(), **kw})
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


def _runner(repo: _Repo, router: _Router, store: FakeSettingsStore | None = None):
    return ToolReviewRunner(
        maker=None,  # type: ignore[arg-type]
        router=router,  # type: ignore[arg-type]
        repo=repo,  # type: ignore[arg-type]
        settings_store=store or FakeSettingsStore(),  # type: ignore[arg-type]
        sessions=_Sessions(),  # type: ignore[arg-type]
        transcript=_Transcript(),  # type: ignore[arg-type]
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


async def test_the_review_is_listed_under_the_chat_it_reads_quoted() -> None:
    """Bare, a reviewed Coder chat's title ("Coder: <repo>") read on Box vitals as if the
    review were a Coder call (owner, 2026-12-16)."""
    router = _Router([_BAD])
    await _runner(_Repo(convs=[_conv(title="Coder: https://example.test/r")]), router).review_pass(
        _CTX, before=datetime(2026, 12, 10, tzinfo=UTC)
    )
    about = router.calls[0]["about"]
    assert about.kind == "Tool-use review"
    assert about.subject == "“Coder: https://example.test/r”"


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
    assert result.stopped == "box_hold" and repo.saved == []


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
        ("offbox", {}, None, "not_local"),
        ("local", {"jmolt_night_hold_name": ["gpt-oss"]}, None, "box_hold"),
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


async def test_a_route_that_leaves_the_box_mid_pass_spends_no_attempts() -> None:
    repo = _Repo(convs=[_conv(session_id="a"), _conv(session_id="b")])
    router = _Router([_BAD])
    real_complete = router.complete

    async def then_cloud(task: str, **kw: Any) -> Any:
        router.provider = "offbox"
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


async def test_build_report_writes_a_scrubbed_chat() -> None:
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


async def test_build_report_survives_a_failed_writer_and_skips_an_empty_or_written_week() -> None:
    repo = _Repo(week_rows=[_row(9)])
    runner = _runner(repo, _Router([RuntimeError("nope")]))
    report = await runner.build_report(_CTX, date(2026, 12, 7), "UTC", deliver=False)
    assert report is not None and report.session_id is None
    assert "## Headline" not in report.body_md and "### P1." in report.body_md
    assert await runner.build_report(_CTX, date(2026, 11, 2), "UTC", skip_empty=True) is None
    assert await runner.build_report(_CTX, date(2026, 12, 7), "UTC", skip_empty=True) is None


class _Queue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, dict[str, Any]]] = []

    async def __call__(self, kind: str, payload: dict[str, Any]) -> None:
        self.jobs.append((kind, payload))


async def test_a_run_reviews_up_to_the_quiet_line_then_writes_last_weeks_report() -> None:
    # The run writes the week before today's, so the reviews are placed relative to now.
    now = datetime.now(UTC)
    rows = [_row(1, activity_at=now - timedelta(days=d)) for d in range(1, 15)]
    repo = _Repo(convs=[_conv()], week_rows=rows)
    store = FakeSettingsStore(values={"owner_timezone": "America/New_York"})
    runner = _runner(repo, _Router(), store)
    queued, notes = _Queue(), []

    async def progress(note: str) -> None:
        notes.append(note)

    result = await runner.run_review({}, enqueue=queued, progress=progress, now=now)
    assert result.stopped == "done" and len(repo.saved) == 1
    assert repo.pending_calls[0]["before"] == now - QUIET
    assert queued.jobs == [] and notes == ["1 reviewed, 0 failed (done)"]
    week = last_full_week(now.astimezone(ZoneInfo("America/New_York")).date())[0]
    assert repo.stored[week].session_id


async def test_a_run_continues_itself_after_its_slice_with_the_same_deadline() -> None:
    repo = _Repo(convs=[_conv()])
    runner = _runner(repo, _Router())
    long_ago = datetime.now(UTC) - SLICE - timedelta(minutes=1)
    queued = _Queue()
    result = await runner.run_review({}, enqueue=queued, now=long_ago)
    assert result.stopped == "slice" and repo.saved == []
    ((kind, payload),) = queued.jobs
    assert kind == REVIEW_ACTION
    assert datetime.fromisoformat(payload["until"]) == long_ago + RUN_BUDGET
    assert repo.stored == {}  # the report waits for the chain's end


async def test_a_held_box_queues_the_rest_and_a_cloud_route_ends_the_run() -> None:
    held = FakeSettingsStore(values={"jmolt_night_hold_name": ["m"]})
    queued = _Queue()
    result = await _runner(_Repo(convs=[_conv()]), _Router(), held).run_review(
        {"until": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}, enqueue=queued
    )
    assert result.stopped == "box_hold" and [k for k, _ in queued.jobs] == [REVIEW_ACTION]
    cloud = _Queue()
    repo = _Repo(convs=[_conv()], week_rows=[_row(9)])
    result = await _runner(repo, _Router(provider="offbox")).run_review(
        {}, enqueue=cloud, now=datetime(2026, 12, 15, 6, tzinfo=UTC)
    )
    assert result.stopped == "not_local" and cloud.jobs == [] and repo.saved == []
    assert date(2026, 12, 7) in repo.stored  # the numbers ship without the local prose


async def test_a_carried_deadline_is_kept_but_never_extended() -> None:
    repo = _Repo(convs=[_conv()])
    now = datetime.now(UTC)
    past = await _runner(repo, _Router()).run_review(
        {"until": (now - timedelta(minutes=1)).isoformat()}, enqueue=_Queue(), now=now
    )
    assert past.stopped == "deadline" and repo.saved == []
    queued = _Queue()
    far = (now + timedelta(days=3)).isoformat()
    await _runner(_Repo(convs=[_conv()]), _Router()).run_review(
        {"until": far}, enqueue=queued, now=now - SLICE - timedelta(minutes=1)
    )
    ((_, payload),) = queued.jobs
    assert datetime.fromisoformat(payload["until"]) < now + RUN_BUDGET
    bad = await _runner(_Repo(convs=[_conv()]), _Router()).run_review(
        {"until": "soon"}, enqueue=_Queue()
    )
    assert bad.stopped == "done"


async def test_an_existing_report_is_not_rewritten_by_a_run() -> None:
    repo = _Repo(week_rows=[_row(9)])
    existing = Report(date(2026, 12, 7), date(2026, 12, 13), "old", {}, None, datetime.now(UTC))
    repo.stored[existing.week_start] = existing
    await _runner(repo, _Router()).run_review(
        {}, enqueue=_Queue(), now=datetime(2026, 12, 15, 18, tzinfo=UTC)
    )
    assert repo.stored[existing.week_start].body_md == "old"


async def test_the_report_action_rewrites_a_week_snapped_to_its_monday() -> None:
    repo = _Repo(week_rows=[_row(9)])
    existing = Report(date(2026, 12, 7), date(2026, 12, 13), "old", {}, None, datetime.now(UTC))
    repo.stored[existing.week_start] = existing
    runner = _runner(repo, _Router())
    await runner.run_report({"week": "2026-12-10", "deliver": False})
    assert repo.stored[date(2026, 12, 7)].body_md != "old"
    assert repo.stored[date(2026, 12, 7)].session_id is None
    await runner.run_report({"week": "garbage"}, now=datetime(2026, 12, 16, 18, tzinfo=UTC))
    assert repo.stored[date(2026, 12, 7)].session_id is not None


async def test_no_owner_means_no_work(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(maker: Any) -> None:
        return None

    monkeypatch.setattr(nightly, "owner_principal_id", none)
    repo = _Repo(convs=[_conv()], week_rows=[_row(9)])
    runner = _runner(repo, _Router())
    assert (await runner.run_review({}, enqueue=_Queue())).stopped == "no_owner"
    await runner.run_report({})
    assert repo.saved == [] and repo.stored == {}


async def test_the_handlers_run_the_actions_and_continue_through_the_run_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    continued: list[tuple[str, dict[str, Any]]] = []

    async def fake_continue(maker: Any, ctx: Any, kind: str, payload: dict[str, Any]) -> str:
        continued.append((kind, payload))
        return "job"

    switch: list[Any] = [True]

    class _Result:
        def scalar_one_or_none(self) -> Any:
            return switch[0]

    class _Session:
        async def execute(self, *a: Any, **k: Any) -> _Result:
            return _Result()

    @contextlib.asynccontextmanager
    async def fake_scoped(maker: Any, ctx: Any):  # type: ignore[no-untyped-def]
        yield _Session()

    monkeypatch.setattr(nightly, "enqueue_continuation", fake_continue)
    monkeypatch.setattr(nightly, "scoped_session", fake_scoped)
    held = FakeSettingsStore(values={"jmolt_night_hold_name": ["m"]})
    repo = _Repo(convs=[_conv()], week_rows=[_row(9)])
    handlers = tool_review_handlers(_runner(repo, _Router(), held))
    assert set(handlers) == {REVIEW_ACTION, REPORT_ACTION}

    async def progress(note: str) -> None:
        return None

    await handlers[REVIEW_ACTION]({}, progress=progress)
    assert [k for k, _ in continued] == [REVIEW_ACTION]
    # Switched off on Ops: the run ends at its next check, with no continuation and no report.
    held.values.clear()
    switch[0] = False
    await handlers[REVIEW_ACTION]({}, progress=progress)
    assert len(continued) == 1 and repo.saved == [] and repo.stored == {}
    switch[0] = None  # no seeded trigger (a box before 0318): not a reason to stop
    await handlers[REVIEW_ACTION]({}, progress=progress)
    assert len(repo.saved) == 1
    await handlers[REPORT_ACTION]({"deliver": False})
    assert repo.stored


def test_a_long_stretch_is_cut_at_a_whole_turn() -> None:
    step = {"name": "fetch", "ok": True, "summary": "r" * 400}
    rows: list[StoredTurn] = []
    for i in range(6):
        stamp = datetime(2026, 12, 9, i, tzinfo=UTC)
        rows.append(StoredTurn(10 + 2 * i, "user", "go", [], "", None, stamp))
        steps = [{**step, "args": {"u": "x" * 300}} for _ in range(30)]
        rows.append(StoredTurn(11 + 2 * i, "assistant", "done", steps, "", "end_turn", stamp))
    conv = _conv(from_seq=10, through_seq=21, turns=rows)
    cut = cut_stretch(conv, max_windows=1)
    assert cut.from_seq == 10 and 11 <= cut.through_seq < 21
    assert cut.turns[-1].role == "assistant" and cut.turns[-1].seq == cut.through_seq
    assert cut.activity_at == cut.turns[-1].created_at
    assert cut_stretch(conv, max_windows=0).through_seq == 11  # always at least one turn
    assert cut_stretch(_conv()) == _conv()


async def test_a_cut_stretch_is_saved_as_far_as_it_was_read() -> None:
    step = {"name": "fetch", "ok": True, "summary": "r" * 400}
    rows: list[StoredTurn] = []
    for i in range(12):
        rows.append(StoredTurn(10 + 2 * i, "user", "go", [], "", None))
        steps = [{**step, "args": {"u": "x" * 300}} for _ in range(30)]
        rows.append(StoredTurn(11 + 2 * i, "assistant", "done", steps, "", "end_turn"))
    repo = _Repo(convs=[_conv(from_seq=10, through_seq=33, turns=rows)])
    await _runner(repo, _Router()).review_pass(_CTX, before=datetime.now(UTC))
    (row,) = repo.saved
    assert row.from_seq == 10 and row.through_seq < 33 and row.turns < 12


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


def test_conversation_context_describes_used_and_offered_tools() -> None:
    conv = _conv(agent="archivist", parent_session_id=_SID, prior_summary="read mail twice")
    turns = build_turns(conv.turns)
    docs = {"search_notes": ToolDoc("Search the notes.", ())}
    text = conversation_context(conv, turns, docs)
    assert "Persona: archivist (a sub-agent)" in text
    assert "- search_notes: Search the notes." in text
    assert "Earlier in this conversation (already reviewed): read mail twice" in text
    assert "Other tools it was offered:" in text
    jerv = conversation_context(_conv(agent="curator"), turns, {})
    assert "every knowledge tool in its scope" in jerv
    assert "(no longer registered)" in jerv


def test_tool_docs_read_every_sidecar_with_its_handler_module(tmp_path: Path) -> None:
    docs = load_tool_docs()
    doc = docs["add_list_item"]
    assert doc.description.startswith("Add an item")
    assert doc.paths == (
        "backend/src/jbrain/agent/tools/add_list_item.tool",
        "backend/src/jbrain/agent/listtools.py",
    )
    assert tool_sources({"x": ToolDoc("d", ("a", "b"))}) == {"x": ["a", "b"]}
    # A sidecar that does not parse costs its own entry, not the review.
    (tmp_path / "agent").mkdir()
    (tmp_path / "agent" / "broken.tool").write_text("not a tool")
    assert load_tool_docs(tmp_path) == {}
