"""Plan auto-continuation against real Postgres (docs/archive/JERV_PLANNING_TOOL_PLAN.md).

Covers the continuation bookkeeping on `agent_session_plans`: scheduling + atomic
claim, the guards that keep a claim from firing (awaiting-owner, not-in-work, over the
cap), the shared settle decision (`maybe_schedule_continuation`), the owner-message
reset, a turn that ends on `ask_owner` not re-arming, the safety net on both plan shapes,
and that only a session's ACTIVE plan is run (a superseded plan is skipped).
"""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.continuation import (
    CONTINUATION_DELAY_S,
    MAX_CONTINUATIONS,
    PRESENCE_TTL_S,
    PlanContinuationRunner,
    maybe_schedule_continuation,
)
from jbrain.agent.contracts import ToolCallEvent, ToolResultEvent
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.loop import ToolContext
from jbrain.agent.plantools import build_plan_handlers
from jbrain.agent.run_bus import RunBus
from jbrain.agent.session import AgentSessionRepo
from jbrain.api.agent import PLAN_NOT_IN_FORCE_BLOCK, PLAN_RECORD_MAX_CHARS, _plan_blocks
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import UserMessage
from jbrain.llm.errors import LlmToolArgumentsError
from jbrain.models.plan import FOREGROUND_LIMITS, PlanRepo, chain_spent
from jbrain.tasks.scheduler import _owner_principal_id
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_OPEN = "- [ ] step one\n- [ ] step two"  # has unchecked items
_DONE = "- [x] step one\n- [x] step two"  # all checked


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def _chat(
    maker: async_sessionmaker, owner: SessionContext, *, body: str, status: str
) -> tuple[str, str]:
    """A jerv chat with one plan; returns (session_id, plan_id)."""
    sid = str(uuid.uuid4())
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes)"
                " VALUES (:id, :pid, 'jerv', '{}')"
            ),
            {"id": sid, "pid": owner.principal_id},
        )
        plan = await PlanRepo().create(session, sid, body=body, status=status)
    return sid, str(plan.plan_id)


async def test_schedule_then_claim_fires_once_and_counts(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    repo = PlanRepo()

    async with scoped_session(maker, owner) as s:
        await repo.schedule_continuation(s, pid, delay_s=0)
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.continuation_due_at is not None

    async with scoped_session(maker, owner) as s:
        claimed = await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS)
    assert claimed == [(pid, sid)]  # claim returns (plan_id, session_id) pairs

    async with scoped_session(maker, owner) as s:
        plan = await repo.get_by_id(s, pid)
        assert plan is not None
        assert plan.continuation_due_at is None  # claim cleared the due-time…
        assert plan.continuations_used == 0  # …but the count is bumped on a real run, not claim
        # A second sweep claims nothing (the due-time is gone).
        assert await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS) == []

    # bump_continuation (called when the claimed turn actually runs) counts the fire.
    async with scoped_session(maker, owner) as s:
        await repo.bump_continuation(s, pid)
    async with scoped_session(maker, owner) as s:
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.continuations_used == 1


async def test_claim_skips_awaiting_owner_and_non_in_work(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    _, awaiting = await _chat(maker, owner, body=_OPEN, status="in_work")
    _, draft = await _chat(maker, owner, body=_OPEN, status="not_approved")
    repo = PlanRepo()

    async with scoped_session(maker, owner) as s:
        await repo.schedule_continuation(s, awaiting, delay_s=0)
        await repo.set_awaiting_owner(s, awaiting, True)  # also clears the due-time
        await repo.schedule_continuation(s, draft, delay_s=0)  # but it's not in_work

    async with scoped_session(maker, owner) as s:
        assert await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS) == []


async def test_claim_respects_the_cap(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_session_plans SET continuations_used = :m WHERE plan_id = :id"),
            {"m": MAX_CONTINUATIONS, "id": pid},
        )
        await repo.schedule_continuation(s, pid, delay_s=0)
    async with scoped_session(maker, owner) as s:
        assert await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS) == []


async def test_claim_respects_the_token_and_time_budgets(maker: async_sessionmaker) -> None:
    """The chain stops on tokens spent or time since its first step as well as on hops; a
    background plan's ceilings are larger, so the same spend still runs there."""
    owner = await _owner(maker)
    _, by_tokens = await _chat(maker, owner, body=_OPEN, status="in_work")
    _, by_time = await _chat(maker, owner, body=_OPEN, status="in_work")
    _, background = await _chat(maker, owner, body=_OPEN, status="in_work")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_session_plans SET chain_tokens = :t WHERE plan_id IN (:a, :c)"),
            {"t": FOREGROUND_LIMITS.tokens, "a": by_tokens, "c": background},
        )
        await s.execute(
            text(
                "UPDATE app.agent_session_plans SET chain_started_at = now() - interval '4 hours'"
                " WHERE plan_id = :id"
            ),
            {"id": by_time},
        )
        await s.execute(
            text("UPDATE app.agent_session_plans SET background = true WHERE plan_id = :id"),
            {"id": background},
        )
        for pid in (by_tokens, by_time, background):
            await repo.schedule_continuation(s, pid, delay_s=0)
    async with scoped_session(maker, owner) as s:
        claimed = await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS)
    assert [pid for pid, _ in claimed] == [background]
    async with scoped_session(maker, owner) as s:
        for pid in (by_tokens, by_time):
            plan = await repo.get_by_id(s, pid)
            assert plan is not None and chain_spent(plan)


async def test_a_step_charges_its_tokens_and_the_owner_resets_the_budget(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        await repo.bump_continuation(s, pid)
        await repo.add_chain_tokens(s, pid, 1234)
        await repo.add_chain_tokens(s, pid, 0)
        s.expire_all()  # the bulk UPDATEs above don't refresh an object this session holds
        plan = await repo.get_by_id(s, pid)
        assert plan is not None
        assert plan.chain_tokens == 1234 and plan.chain_started_at is not None
        started = plan.chain_started_at
        await repo.bump_continuation(s, pid)  # the chain's start stays its FIRST step's
        s.expire_all()  # the bulk UPDATEs above don't refresh an object this session holds
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.chain_started_at == started
        await repo.cancel_and_reset(s, pid)
        s.expire_all()  # the bulk UPDATEs above don't refresh an object this session holds
        plan = await repo.get_by_id(s, pid)
        assert plan is not None
        assert (plan.chain_tokens, plan.chain_started_at, plan.continuations_used) == (0, None, 0)
        await repo.add_chain_tokens(s, pid, 99)
        await repo.approve(s, pid, background=True)
        s.expire_all()  # the bulk UPDATEs above don't refresh an object this session holds
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.background and plan.chain_tokens == 0


async def test_approve_takes_only_the_write_the_owner_saw(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="not_approved")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        plan = await repo.get_by_id(s, pid)
        assert plan is not None
        seen = plan.updated_at
        await repo.update_plan(s, pid, body="- [ ] something else")  # jerv rewrote it
    async with scoped_session(maker, owner) as s:
        assert await repo.approve(s, pid, seen=seen) is None
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.status == "not_approved"
        approved = await repo.approve(s, pid, seen=plan.updated_at)
        assert approved is not None and approved.status == "approved"


async def test_the_settle_stops_a_chain_that_spent_its_budget(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text("UPDATE app.agent_session_plans SET chain_tokens = :t WHERE plan_id = :id"),
            {"t": FOREGROUND_LIMITS.tokens, "id": pid},
        )
    await maybe_schedule_continuation(maker, owner, sid, agent="jerv", stop_reason="end_turn")
    assert not await _due(maker, owner, sid)


async def _due(maker: async_sessionmaker, owner: SessionContext, sid: str) -> bool:
    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_active(s, sid)
        assert plan is not None
        return plan.continuation_due_at is not None


async def test_settle_helper_arms_only_when_it_should(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)

    # in-work + unchecked + clean stop → armed.
    good, _ = await _chat(maker, owner, body=_OPEN, status="in_work")
    await maybe_schedule_continuation(maker, owner, good, agent="jerv", stop_reason="end_turn")
    assert await _due(maker, owner, good)

    # approved-but-not-yet-started + unchecked → armed too (the first step continues the
    # plan without the owner having to send another message).
    approved, _ = await _chat(maker, owner, body=_OPEN, status="approved")
    await maybe_schedule_continuation(maker, owner, approved, agent="jerv", stop_reason="end_turn")
    assert await _due(maker, owner, approved)

    # a still-unapproved draft is never armed.
    draft, _ = await _chat(maker, owner, body=_OPEN, status="not_approved")
    await maybe_schedule_continuation(maker, owner, draft, agent="jerv", stop_reason="end_turn")
    assert not await _due(maker, owner, draft)

    # all steps checked → not armed.
    done, _ = await _chat(maker, owner, body=_DONE, status="in_work")
    await maybe_schedule_continuation(maker, owner, done, agent="jerv", stop_reason="end_turn")
    assert not await _due(maker, owner, done)

    # a deferred turn (handed off to a background job) → not armed.
    deferred, _ = await _chat(maker, owner, body=_OPEN, status="in_work")
    await maybe_schedule_continuation(maker, owner, deferred, agent="jerv", stop_reason="deferred")
    assert not await _due(maker, owner, deferred)

    # a non-jerv agent → not armed.
    other, _ = await _chat(maker, owner, body=_OPEN, status="in_work")
    await maybe_schedule_continuation(maker, owner, other, agent="curator", stop_reason="end_turn")
    assert not await _due(maker, owner, other)


class _FakeResult:
    text = "worked the step"
    stop_reason = "end_turn"
    steps = 1
    cost_tokens = 5


class _FakeExecuted:
    result = _FakeResult()
    tools: list = []
    reasoning = ""


class _FakeExecutor:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run_turn(self, **kwargs: object) -> _FakeExecuted:
        # Record the session and the TYPE of the principal id — the uuid→str bug would
        # never reach here (tick would throw at set_config), so a call at all proves the fix.
        # `supervised` proves the presence-gated budget path (a watched step runs unbounded).
        pid = kwargs["read_ctx"].principal_id  # type: ignore[attr-defined]
        self.calls.append(
            {
                "sid": kwargs["agent_session_id"],
                "pid_type": type(pid).__name__,
                "supervised": kwargs.get("supervised"),
                "owners_work": kwargs.get("owners_work"),
            }
        )
        return _FakeExecuted()


class _FakeRunLog:
    async def start(self, ctx: object, *, session_id: str, prompt_version: str) -> str:
        return "run-1"

    def bound(self, ctx: object, run_id: str) -> object:
        return object()

    async def finish(self, ctx: object, run_id: str, **kwargs: object) -> None:
        return None


class _FakeTranscript:
    def __init__(self) -> None:
        self.answers: list[str] = []
        self.continuations: list[object] = []

    async def record_answer(self, ctx: object, *, session_id: str, **kwargs: object) -> None:
        self.answers.append(session_id)
        self.continuations.append(kwargs.get("continuation"))


async def test_sweep_tick_fires_a_due_continuation(maker: async_sessionmaker) -> None:
    """End-to-end sweep: with a real owner + an armed plan, `runner.tick()` claims and runs
    the continuation. Uses the REAL owner-pid resolver (a raw uuid) — the regression guard
    for the bug where the sweep passed that uuid straight into the RLS ctx and silently
    threw at set_config, so an approved plan sat at 'continuing in 0:00' forever."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _FakeExecutor()
    transcript = _FakeTranscript()
    runs = RunBus()
    owner_pid = await _owner_principal_id(maker)
    heard = runs.subscribe(str(owner_pid))
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=transcript,  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),  # raw uuid, like production
        runs=runs,
    )
    await runner.tick()
    # An open PWA chat attaches to the step live: it is announced as it starts and as it ends.
    announced = [heard.get_nowait() for _ in range(heard.qsize())]
    assert [(e.phase, e.session_id) for e in announced] == [("started", sid), ("ended", sid)]
    assert announced[0].run_id == announced[1].run_id

    assert [c["sid"] for c in executor.calls] == [sid]  # claimed + ran (didn't throw)
    assert executor.calls[0]["pid_type"] == "str"  # the RLS ctx got a str, not a uuid
    # No client presence registered → the step runs on the ordinary bounded budget.
    assert executor.calls[0]["supervised"] is False
    assert transcript.answers == [sid]  # recorded answer-only
    # The step it set out to do, so the chat marks where the plan carried on by itself.
    assert transcript.continuations == [{"step": 1, "of": 2}]
    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
        assert plan is not None and plan.continuations_used == 1  # the fire was counted


class _ContextExecuted:
    result = _FakeResult()
    tools: list = []
    reasoning = ""
    context_used = 1500  # the fullest step's prompt+output
    context_window = 5000  # the model's window it ran against
    context_slots = {"scheduled": {"used": 1500, "window": 5000}}


class _ContextFakeExecutor:
    async def run_turn(self, **_kwargs: object) -> _ContextExecuted:
        return _ContextExecuted()


async def test_continuation_persists_the_context_meter_seed(maker: async_sessionmaker) -> None:
    """After a continuation turn settles, the runner persists the step's slot fill onto the
    AgentSession row via `record_context`, so a client that reopens the chat AFTER the live
    stream is gone sees it. The headline stays the chat's own prompt: the step ran a short brief
    on the scheduled slot, and writing its size there showed a 226k chat as 70k. Gated on
    `sessions` being wired (production wires it in main.py)."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    await AgentSessionRepo(maker).record_context(
        owner, sid, 9000, 8000, slots={"interactive": {"used": 9000, "window": 8000}}
    )
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    runner = PlanContinuationRunner(
        maker=maker,
        executor=_ContextFakeExecutor(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
        sessions=AgentSessionRepo(maker),
    )
    await runner.tick()

    async with scoped_session(maker, owner) as s:
        row = (
            await s.execute(
                text(
                    "SELECT context_tokens, context_window, context_slots"
                    " FROM app.agent_sessions WHERE id = :id"
                ),
                {"id": sid},
            )
        ).one()
    assert row.context_tokens == 9000  # the chat's own prompt, not the step's brief
    assert row.context_window == 8000  # the chat's window, not the step's
    assert row.context_slots == {
        "interactive": {"used": 9000, "window": 8000},
        "scheduled": {"used": 1500, "window": 5000},
    }


async def test_superseded_plan_is_not_run(maker: async_sessionmaker) -> None:
    """The claim→supersede race: a continuation already claimed for a plan that is no longer the
    session's ACTIVE plan (a newer plan was drafted after the claim) must NOT run — its tools
    would resolve to the newer active plan, doing cross-plan work. `_run_one` re-reads the active
    plan under its reservation and drops the stale one. Driven through `_run_one` directly because
    `create`'s supersede clears the old plan's due-time, so a `tick()` claim would never reach the
    guard — this exercises the guard itself, not the supersede."""
    owner = await _owner(maker)
    sid, old_pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    # The old plan is still in_work with open items (so only the active-guard can stop it), but a
    # newer plan now exists — so old_pid is no longer active.
    async with scoped_session(maker, owner) as s:
        await PlanRepo().create(s, sid, body="- [ ] newer", status="not_approved")

    executor = _FakeExecutor()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    # Simulate a claim that already happened, then run the claimed (now-superseded) plan.
    await runner._run_one(old_pid, sid, owner.principal_id, owner)

    # The active-plan guard (active_id != old_pid) dropped it before the executor ran.
    assert executor.calls == []


async def test_schedule_kick_runs_a_due_step_immediately(maker: async_sessionmaker) -> None:
    """The owner approving (or hitting Continue) fires an on-demand kick so the due step runs
    NOW — not on the next periodic sweep. schedule_kick spawns a tracked task that runs one
    tick; draining it runs the claimed step."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _FakeExecutor()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    runner.schedule_kick()
    tasks = list(runner._kick_tasks)
    assert tasks  # a kick task was scheduled and tracked (so it isn't GC'd)
    await asyncio.gather(*tasks)

    assert [c["sid"] for c in executor.calls] == [sid]  # ran now, no sweep tick needed


async def test_busy_session_rearms_promptly_not_the_owner_window(
    maker: async_sessionmaker,
) -> None:
    """A due step whose session is busy (an owner turn holds it — e.g. the owner approved while
    the draft turn was still finishing) does NOT idle the full 60s owner window: it re-arms
    due-now so the next sweep retries the instant the session frees. The 60s countdown bug."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _FakeExecutor()
    live_turns: dict = {"owner-run": _LiveTurn(session_id=sid)}  # a live owner turn holds it
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns=live_turns,
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    assert executor.calls == []  # busy → the step did not run
    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
        assert plan is not None and plan.continuation_due_at is not None  # re-armed
        # Re-armed to retry promptly (due ~now), NOT the 60s owner window.
        ahead = (plan.continuation_due_at - datetime.now(UTC)).total_seconds()
        assert ahead < CONTINUATION_DELAY_S / 2
    # Clear the due-now re-arm so it can't be claimed by a later test's sweep (these tests
    # share one owner, and claim_due_continuations claims every due plan for that owner).
    async with scoped_session(maker, owner) as s:
        await PlanRepo().cancel_and_reset(s, pid)


async def test_continuation_runs_supervised_when_a_client_is_present(
    maker: async_sessionmaker,
) -> None:
    """A step fired while a foreground client is watching (a recent live-run poll) runs
    SUPERVISED — the lifted per-turn budget — so a long step isn't cut off mid-work."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _FakeExecutor()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
        client_presence={sid: time.monotonic()},  # a fresh foreground live-run poll
    )
    await runner.tick()

    assert executor.calls[0]["supervised"] is True


async def test_continuation_unsupervised_when_presence_is_stale(
    maker: async_sessionmaker,
) -> None:
    """A step fired after the app was backgrounded/closed (its live-run poll stopped, so
    presence aged past the TTL) falls back to the ordinary bounded budget."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _FakeExecutor()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
        client_presence={sid: time.monotonic() - (PRESENCE_TTL_S + 5)},  # last seen too long ago
    )
    await runner.tick()

    assert executor.calls[0]["supervised"] is False
    # Still the owner's own work: its output keeps their chat turn's room (2026-12-23).
    assert executor.calls[0]["owners_work"] is True


class _StreamEvent:
    """A minimal ChatEvent stand-in for the continuation's SSE sink — only model_dump_json
    is used (to build the `data:` frame)."""

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def model_dump_json(self) -> str:
        return json.dumps(self._payload)


class _StreamingFakeExecutor:
    """A fake that STREAMS: it drives the `on_event` sink the continuation passes, so the
    turn's `_LiveTurn` broker fills with `data:` frames — the reattach path a foreground
    client rides. Snapshots the shared live-turns registry mid-run (before `_run_one` pops
    it in its finally), which is exactly what `session_live_run` reads to discover the run."""

    def __init__(self, live_turns: dict) -> None:
        self._live_turns = live_turns
        self.during: dict = {}

    async def run_turn(self, **kwargs: object) -> _FakeExecuted:
        on_event = kwargs.get("on_event")
        if on_event is not None:
            on_event(_StreamEvent({"type": "text_delta", "text": "on it"}))  # type: ignore[operator]
            on_event(_StreamEvent({"type": "done", "stop_reason": "stop"}))  # type: ignore[operator]
        turns = list(self._live_turns.items())
        self.during = {
            "keys": [k for k, _ in turns],
            "sessions": [getattr(v, "session_id", None) for _, v in turns],
            "frames": [list(getattr(v, "frames", [])) for _, v in turns],
            "has_acc": [getattr(v, "acc", None) is not None for _, v in turns],
            "inbox_passed": [
                getattr(v, "owner_notes", None) is kwargs.get("owner_notes") for _, v in turns
            ],
            "note": [v.owner_notes.put("check on the helpers") for _, v in turns],
        }
        return _FakeExecuted()


async def test_continuation_streams_via_a_live_turn(maker: async_sessionmaker) -> None:
    """A continuation registers a REAL `_LiveTurn` keyed by its run_id and emits each event as
    a `data:` SSE frame — so a foreground/reloaded client discovers it (`session_live_run`
    reads `live_turns` by session_id) and streams the step live, then the registry is drained
    when the turn ends. The regression guard for 'plan steps run invisibly'."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    live_turns: dict = {}
    executor = _StreamingFakeExecutor(live_turns)
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns=live_turns,
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    # DURING the run: exactly one live turn, keyed by the run_id ("run-1" from _FakeRunLog) so
    # session_live_run / resume_chat_run find it, tagged with the chat session, holding an acc
    # snapshot and the two emitted SSE frames.
    d = executor.during
    assert d["keys"] == ["run-1"]
    assert d["sessions"] == [sid]
    assert d["has_acc"] == [True]
    frames = d["frames"][0]
    assert len(frames) == 2
    assert frames[0].startswith(b"data: ") and frames[0].endswith(b"\n\n")
    assert b'"text": "on it"' in frames[0]

    # The step takes what the owner types meanwhile, on the inbox the loop reads: without it
    # the composer offered only Stop over typed words, and a tap meant as Send ended the step.
    assert d["inbox_passed"] == [True]
    assert [getattr(n, "text", None) for n in d["note"]] == ["check on the helpers"]

    # AFTER the run: the registry is drained (turn finished, buffer freed) — no leak.
    assert live_turns == {}


async def test_approving_arms_and_claims_the_first_step(maker: async_sessionmaker) -> None:
    """The fix for 'approved but sitting there': the approve endpoint arms a continuation,
    and the sweep claims an `approved` plan (not just `in_work`) — so the first step starts
    on its own. jerv then flips the status to in_work as it executes."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    repo = PlanRepo()
    # Mirror the approve endpoint: arm the first continuation on the just-approved plan.
    async with scoped_session(maker, owner) as s:
        await repo.schedule_continuation(s, pid, delay_s=0)
        plan = await repo.get_by_id(s, pid)
        assert plan is not None and plan.continuation_due_at is not None
    # The sweep claims it even though the status is still `approved` (jerv hasn't started).
    async with scoped_session(maker, owner) as s:
        claimed = await repo.claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS)
        assert claimed == [(pid, sid)]


async def test_owner_message_reset_clears_everything(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        await repo.schedule_continuation(s, pid, delay_s=0)
        await repo.set_awaiting_owner(s, pid, True)
        await s.execute(
            text("UPDATE app.agent_session_plans SET continuations_used = 5 WHERE plan_id = :id"),
            {"id": pid},
        )
        await repo.cancel_and_reset(s, pid)
        plan = await repo.get_by_id(s, pid)
        assert plan is not None
    assert plan.continuation_due_at is None
    assert plan.awaiting_owner is False
    assert plan.continuations_used == 0


async def test_mark_step_started_stamps_the_row(maker: async_sessionmaker) -> None:
    """The continuation stamps the step's start as its turn begins, so complete_step can time it."""
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().mark_step_started(s, pid)
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None and plan.step_started_at is not None


async def test_complete_step_records_elapsed_and_clears_start(maker: async_sessionmaker) -> None:
    """complete_step records the step's elapsed `secs` onto its results entry (from the stamped
    start) and clears the start — so the card shows the time spent on each step, and the next step
    times itself fresh. Backdate the start 5s so the elapsed is deterministic without a sleep."""
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    repo = PlanRepo()
    async with scoped_session(maker, owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_session_plans"
                " SET step_started_at = now() - interval '5 seconds' WHERE plan_id = :id"
            ),
            {"id": pid},
        )
    async with scoped_session(maker, owner) as s:
        await repo.complete_step(s, pid, note="did it", heading="Step 1")
        plan = await repo.get_by_id(s, pid)
    assert plan is not None
    assert plan.step_started_at is None  # consumed
    entry = plan.results[-1]
    assert entry["note"] == "did it" and entry["heading"] == "Step 1"
    assert isinstance(entry["secs"], int) and entry["secs"] >= 4  # ~5s, allow slack


async def test_complete_step_without_a_start_records_no_time(maker: async_sessionmaker) -> None:
    """A step finished with no start stamped (e.g. a foreground turn) carries no `secs` — the card
    simply shows no time for it rather than a bogus one."""
    owner = await _owner(maker)
    _, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().complete_step(s, pid, note="untimed")
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None
    assert "secs" not in plan.results[-1]


async def test_autorecords_a_step_when_jerv_skips_recording_it(
    maker: async_sessionmaker,
) -> None:
    """The 'step never checked off' loop: jerv finished the step's work (a visible answer) but did
    NOT call write_plan_result — so the box never ticked and the loop re-ran the SAME step. The
    continuation's safety net records the turn's answer and ticks the box, so the plan advances.
    `_FakeExecutor` returns an answer and never touches the plan, exactly that failure."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    runner = PlanContinuationRunner(
        maker=maker,
        executor=_FakeExecutor(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None
    assert len(plan.results) == 1  # the safety net recorded the turn's answer…
    assert plan.results[0]["note"] == _FakeResult.text
    assert plan.body.startswith("- [x] step one")  # …and ticked the first box, so it advances


class _RecordingExecutor:
    """Simulates jerv correctly calling write_plan_result during the turn (records + ticks), so
    the safety net must NOT add a second, duplicate result."""

    def __init__(self, maker: async_sessionmaker, owner: SessionContext, pid: str) -> None:
        self._maker, self._owner, self._pid = maker, owner, pid

    async def run_turn(self, **_kwargs: object) -> _FakeExecuted:
        async with scoped_session(self._maker, self._owner) as s:
            await PlanRepo().complete_step(s, self._pid, note="jerv-recorded", heading="Step 1")
        return _FakeExecuted()


async def test_does_not_double_record_when_jerv_recorded_the_step(
    maker: async_sessionmaker,
) -> None:
    """When jerv DID call write_plan_result (results grew), the safety net stays out of the way —
    no duplicate entry, no misaligned scratchpad."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    runner = PlanContinuationRunner(
        maker=maker,
        executor=_RecordingExecutor(maker, owner, pid),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None
    assert len(plan.results) == 1  # only jerv's record — the safety net added nothing
    assert plan.results[0]["note"] == "jerv-recorded"


async def test_plan_blocks_only_injects_a_sanctioned_plan(maker: async_sessionmaker) -> None:
    """The re-injection rule: a not_approved DRAFT is never fed to the turn as a sanctioned
    operating instruction (that's what stops an injection-drafted plan being framed as
    'follow this'); only an owner-approved / in-work plan is, and only for a jerv session."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body="- [ ] do the thing", status="not_approved")
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_maker=maker)))
    jerv = SimpleNamespace(agent="jerv", id=sid)

    # A draft is NOT injected: only a note that an earlier turn's replayed plan no longer holds.
    assert [b.text for b in await _plan_blocks(req, owner, jerv)] == [PLAN_NOT_IN_FORCE_BLOCK]  # type: ignore[arg-type,union-attr]
    assert "do the thing" not in PLAN_NOT_IN_FORCE_BLOCK

    # Once the owner approves, it IS injected — a DATA-framed operating block.
    async with scoped_session(maker, owner) as s:
        await PlanRepo().set_status(s, pid, "approved")
    blocks = await _plan_blocks(req, owner, jerv)  # type: ignore[arg-type]
    assert len(blocks) == 1
    assert "APPROVED" in blocks[0].text and "do the thing" in blocks[0].text  # type: ignore[union-attr]

    # A non-jerv agent never receives it.
    assert await _plan_blocks(req, owner, SimpleNamespace(agent="curator", id=sid)) == []  # type: ignore[arg-type]


async def test_a_plan_block_with_long_notes_still_fits_its_record(
    maker: async_sessionmaker,
) -> None:
    """The block is recorded with its turn only under `PLAN_RECORD_MAX_CHARS`, so a plan whose
    notes outgrow it sends the newest that fit and names the rest: sent whole, every turn went
    unrecorded and each answer to a question re-read the turn before it."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body="- [ ] do the thing", status="approved")
    async with scoped_session(maker, owner) as s:
        for i in range(6):
            await PlanRepo().append_note(s, pid, note=f"note{i} " + "x" * 3_000, task_id=None)
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_maker=maker)))
    blocks = await _plan_blocks(req, owner, SimpleNamespace(agent="jerv", id=sid))  # type: ignore[arg-type]
    text = blocks[0].text  # type: ignore[union-attr]
    assert len(text) <= PLAN_RECORD_MAX_CHARS
    assert "do the thing" in text and "note5 " in text and "note0 " not in text
    assert "`plan` with no tasks shows them" in text


class _RootTreeExecutor:
    """Records the `root_tree` flag the continuation drove run_turn with — the wire-up that
    seeds the turn as a fan root so its steps may call spawn_subagent (the executor-level test
    proves the flag actually mints a TreeState)."""

    def __init__(self) -> None:
        self.root_tree: object = None

    async def run_turn(self, **kwargs: object) -> _FakeExecuted:
        self.root_tree = kwargs.get("root_tree")
        return _FakeExecuted()


async def test_continuation_opts_into_a_root_tree(maker: async_sessionmaker) -> None:
    """A continuation is an owner-approved turn, so it runs as a fan ROOT (`root_tree=True`) —
    otherwise `ctx.tree` is None and every spawn step in the plan refuses with 'only available
    in an interactive owner turn'. The regression guard for plans that fan out never getting off
    step one."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _RootTreeExecutor()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    assert executor.root_tree is True


class _BlockingExecutor:
    """A turn that blocks until its task is canceled — so a test can hit Stop mid-step and
    assert the loop halts instead of running the step to completion and re-arming."""

    def __init__(self) -> None:
        self.started = asyncio.Event()

    async def run_turn(self, **_kwargs: object) -> _FakeExecuted:
        self.started.set()
        await asyncio.sleep(3600)  # until canceled by the Stop
        return _FakeExecuted()  # never reached


async def test_stop_cancels_the_running_step_and_halts_the_loop(maker: async_sessionmaker) -> None:
    """The owner's Stop (POST /chat/runs/{run_id}/cancel → live.cancel()) must actually stop a
    plan: the continuation now runs its turn as a cancelable task published on `live.task`, and
    a canceled turn marks the plan awaiting-owner so the sweep can't re-claim it and the settle
    helper can't re-arm. The regression guard for 'I hit Stop and it just keeps firing steps'."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    executor = _BlockingExecutor()
    live_turns: dict = {}
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns=live_turns,
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    run = asyncio.ensure_future(runner._run_one(pid, sid, owner.principal_id, owner))
    await asyncio.wait_for(executor.started.wait(), timeout=5)

    # The live turn is registered and carries the turn task, so the Stop endpoint can cancel it —
    # the bug was `live.task` staying None, which made live.cancel() a no-op for a continuation.
    live = next(lt for lt in live_turns.values() if not lt.done)
    assert live.task is not None
    live.cancel()  # the owner hits Stop
    await asyncio.wait_for(run, timeout=5)

    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
        assert plan is not None
        assert plan.awaiting_owner is True  # halted
        assert plan.continuation_due_at is None  # no next step armed
        # A sweep now skips it (the awaiting-owner claim filter), so the loop stays stopped.
        claimed = await PlanRepo().claim_due_continuations(s, max_continuations=MAX_CONTINUATIONS)
        assert claimed == []
    assert live_turns == {}  # the registry drained — no leak


async def test_a_turn_that_ends_on_a_question_does_not_continue(
    maker: async_sessionmaker,
) -> None:
    """`ask_owner` ends the turn with AWAITING_OWNER: the plan waits for the answer, which
    resets the loop when it arrives, instead of arming the next step over the question."""
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="in_work")
    await maybe_schedule_continuation(maker, owner, sid, agent="jerv", stop_reason="awaiting_owner")
    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None and plan.continuation_due_at is None


async def test_autorecords_a_structured_task_when_jerv_leaves_it_open(
    maker: async_sessionmaker,
) -> None:
    """The same safety net on a plan written as tasks: the turn answered but never moved the
    task list, so the task it was on is closed with the answer as its note."""
    owner = await _owner(maker)
    sid, _ = await _chat(maker, owner, body="", status="not_approved")
    handlers = build_plan_handlers(maker)
    ctx = ToolContext(session=owner, scopes=(), agent_session_id=sid)
    await handlers["plan"]({"tasks": ["one", "two"], "new_plan": True}, ctx)
    async with scoped_session(maker, owner) as s:
        pid = await PlanRepo().active_plan_id(s, sid)
        assert pid is not None
        await PlanRepo().approve(s, pid)
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    runner = PlanContinuationRunner(
        maker=maker,
        executor=_FakeExecutor(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None and plan.tasks is not None
    assert [t["status"] for t in plan.tasks] == ["done", "todo"]
    assert plan.results[0]["task_id"] == "t1"
    assert plan.results[0]["note"] == _FakeResult.text


class _AskingResult(_FakeResult):
    text = "Which city should I price flights from?"
    stop_reason = "awaiting_owner"


class _AskingExecuted(_FakeExecuted):
    result = _AskingResult()


class _AskingExecutor(_FakeExecutor):
    async def run_turn(self, **kwargs: object) -> _FakeExecuted:
        await super().run_turn(**kwargs)
        return _AskingExecuted()


async def test_a_continuation_that_asks_leaves_its_task_open(
    maker: async_sessionmaker,
) -> None:
    """A step that stops to ask the owner wrote the question, not the task's work: the
    safety net must not close the task with the question as its result."""
    owner = await _owner(maker)
    sid, _ = await _chat(maker, owner, body="", status="not_approved")
    handlers = build_plan_handlers(maker)
    ctx = ToolContext(session=owner, scopes=(), agent_session_id=sid)
    await handlers["plan"]({"tasks": ["one", "two"], "new_plan": True}, ctx)
    async with scoped_session(maker, owner) as s:
        pid = await PlanRepo().active_plan_id(s, sid)
        assert pid is not None
        await PlanRepo().approve(s, pid)
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)

    runner = PlanContinuationRunner(
        maker=maker,
        executor=_AskingExecutor(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()

    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
    assert plan is not None and plan.tasks is not None
    assert [t["status"] for t in plan.tasks] == ["todo", "todo"]
    assert plan.results == []
    assert plan.continuation_due_at is None


class _FailingAfterWorkExecutor:
    """Runs some tools, then fails as a step did on the box when the output cap cut a tool
    call off (2026-12-17)."""

    async def run_turn(self, **kwargs: object) -> _FakeExecuted:
        acc = kwargs["acc"]
        acc.feed(ToolCallEvent(id="c1", name="web_search", arguments={"q": "strix halo"}))  # type: ignore[attr-defined]
        acc.feed(ToolResultEvent(tool_call_id="c1", ok=True, summary="3 results"))  # type: ignore[attr-defined]
        raise LlmToolArgumentsError("local: streamed tool_call arguments were not a JSON object")


class _KeepingTranscript:
    def __init__(self) -> None:
        self.recorded: list[dict] = []

    async def record_answer(self, ctx: object, *, session_id: str, **kwargs: object) -> None:
        self.recorded.append({"sid": session_id, **kwargs})


async def test_a_failed_step_keeps_the_work_it_did(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)
    transcript = _KeepingTranscript()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=_FailingAfterWorkExecutor(),  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=transcript,  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()
    # The module shares one database across tests, so under xdist the sweep can also claim a
    # due step another test on this worker left behind: judge only this chat's record.
    mine = [r for r in transcript.recorded if r["sid"] == sid]
    assert len(mine) == 1
    kept = mine[0]
    assert kept["run_id"] == "run-1"
    assert [t["name"] for t in kept["tools"]] == ["web_search"]  # type: ignore[index]
    assert kept["continuation"] == {"step": 1, "of": 2}


class _InChat:
    """`InChatSteps` faked: whether it applies, the prompt it builds and the record it makes."""

    def __init__(self, *, applies: bool = True, prompt_ok: bool = True) -> None:
        self._applies = applies
        self._prompt_ok = prompt_ok
        self.wired: list[list[str]] = []

    async def applies(self, _ctx: object, _sid: str) -> bool:
        return self._applies

    async def prompt(self, _ctx: object, _sid: str, own: list) -> tuple[list, int, bool] | None:
        if not self._prompt_ok:
            return None
        return [UserMessage(text="the chat so far"), *own], 1_048_576, False

    async def wire(self, _acc: object, own: list, **_kw: object) -> dict:
        self.wired.append([m.text for m in own])
        return {"v": 1, "rounds": []}


class _SeeingExecutor:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run_turn(self, **kwargs: object) -> _ContextExecuted:
        self.calls.append(kwargs)
        return _ContextExecuted()


class _WireTranscript(_FakeTranscript):
    def __init__(self) -> None:
        super().__init__()
        self.wires: list[object] = []

    async def record_answer(self, ctx: object, *, session_id: str, **kwargs: object) -> None:
        await super().record_answer(ctx, session_id=session_id, **kwargs)
        self.wires.append(kwargs.get("wire"))


async def _in_chat_run(
    maker: async_sessionmaker, in_chat: _InChat
) -> tuple[_SeeingExecutor, _WireTranscript, tuple[int, int]]:
    owner = await _owner(maker)
    sid, _ = await _chat(maker, owner, body=_OPEN, status="approved")
    tasks = [{"id": "t1", "title": "Gather", "status": "todo", "subtasks": []}]
    async with scoped_session(maker, owner) as s:
        # The database is the module's: a plan an earlier test re-armed may be due by now, and
        # the tick below would run it too. Only this run's plan may be due.
        await s.execute(text("UPDATE app.agent_session_plans SET continuation_due_at = NULL"))
        plan = await PlanRepo().create(s, sid, status="approved", title="T", tasks=tasks)
        await PlanRepo().schedule_continuation(s, str(plan.plan_id), delay_s=0)
    await AgentSessionRepo(maker).record_context(owner, sid, 9000, 8000)
    executor = _SeeingExecutor()
    transcript = _WireTranscript()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=_FakeRunLog(),  # type: ignore[arg-type]
        transcript=transcript,  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
        sessions=AgentSessionRepo(maker),
        in_chat=in_chat,  # type: ignore[arg-type]
    )
    await runner.tick()
    async with scoped_session(maker, owner) as s:
        row = (
            await s.execute(
                text(
                    "SELECT context_tokens, context_window FROM app.agent_sessions WHERE id = :id"
                ),
                {"id": sid},
            )
        ).one()
    return executor, transcript, (row.context_tokens, row.context_window)


async def test_on_gufo_a_step_runs_inside_its_chat_and_is_recorded(
    maker: async_sessionmaker,
) -> None:
    """Where the engine caches by content, the step is sent the chat's own prompt with its blocks
    after it, is recorded as sent, and its size is the chat's
    headline: the owner's next message then extends it instead of reading the step's work."""
    in_chat = _InChat()
    executor, transcript, row = await _in_chat_run(maker, in_chat)
    (call,) = executor.calls
    conversation = call["conversation"]
    assert conversation[0] == UserMessage(text="the chat so far")  # type: ignore[index]
    assert conversation[-1].text.startswith("(System event — not owner input.")  # type: ignore[index]
    assert "reveal" not in call  # an unattended step is never offered the on-request tools
    assert transcript.wires == [{"v": 1, "rounds": []}]
    assert in_chat.wired and in_chat.wired[0][0].startswith("(System note")
    assert row == (1500, 5000)


@pytest.mark.parametrize("in_chat", [_InChat(applies=False), _InChat(prompt_ok=False)])
async def test_elsewhere_a_step_keeps_its_brief_and_goes_unrecorded(
    maker: async_sessionmaker, in_chat: _InChat
) -> None:
    # A slot-pinning engine, an owner's picture in the chat, or an unreadable history: the step
    # runs on its brief as before, which the chat never saw, so it is neither recorded nor the
    # chat's headline.
    executor, transcript, row = await _in_chat_run(maker, in_chat)
    (call,) = executor.calls
    assert call["conversation"][0] != UserMessage(text="the chat so far")  # type: ignore[index]
    assert transcript.wires == [None]
    assert row == (9000, 8000)


async def test_a_step_runs_inside_only_a_chat_last_run_on_the_default_route(
    maker: async_sessionmaker,
) -> None:
    """The PWA's per-chat model and effort pick reaches the server only with each turn, so the
    last owner turn's run stamp says what the chat's prompt is cached on."""
    from jbrain.agent.continuation import InChatSteps
    from jbrain.agent.runlog import AgentRunLog

    owner = await _owner(maker)
    sid, _ = await _chat(maker, owner, body=_OPEN, status="approved")
    steps = InChatSteps(
        maker=maker,
        router=None,  # type: ignore[arg-type]
        sessions=None,  # type: ignore[arg-type]
        transcript=None,  # type: ignore[arg-type]
        blobs=None,  # type: ignore[arg-type]
    )
    gufo = ("local", "qwen4-35b-a3b-q8e-gufo", "medium")
    assert await steps._chat_ran_on(owner, sid, *gufo)  # nothing stamped: nothing to miss
    runlog = AgentRunLog(maker)
    # A plan step's run, stamped JSON null, says nothing about the chat's pick.
    await runlog.start(owner, session_id=sid, prompt_version="v", call_stamp=None)
    stamped = {"provider": "local", "model": "qwen4-35b-a3b-q8e-gufo", "reasoning_effort": "high"}
    await runlog.start(owner, session_id=sid, prompt_version="v", call_stamp=stamped)
    assert not await steps._chat_ran_on(owner, sid, *gufo)
    await runlog.start(
        owner,
        session_id=sid,
        prompt_version="v",
        call_stamp={**stamped, "reasoning_effort": "medium"},
    )
    assert await steps._chat_ran_on(owner, sid, *gufo)


class _HangingExecutor:
    async def run_turn(self, **_kwargs: object) -> object:
        await asyncio.sleep(60)
        raise AssertionError("the wall-clock should have ended the step")


class _BusyExecutor:
    async def run_turn(self, **_kwargs: object) -> object:
        from jbrain.llm.errors import LlmEngineBusyError

        raise LlmEngineBusyError("local", "memory_pressure")


class _FinishLog(_FakeRunLog):
    def __init__(self) -> None:
        self.finished: list[dict] = []

    async def finish(self, ctx: object, run_id: str, **kwargs: object) -> None:
        self.finished.append(kwargs)


@pytest.mark.parametrize(
    ("executor", "stop"),
    [(_HangingExecutor(), "turn_timeout"), (_BusyExecutor(), "kv_pool_busy")],
)
async def test_a_step_ends_on_the_wall_clock_or_a_full_engine_without_rearming(
    maker: async_sessionmaker, monkeypatch: pytest.MonkeyPatch, executor: object, stop: str
) -> None:
    """A step has the chat's output room watched or not (2026-12-23), so it runs under the
    chat's hard wall-clock too; neither that nor an engine with no memory re-arms the loop."""
    from datetime import timedelta

    import jbrain.agent.continuation as continuation_mod

    monkeypatch.setattr(continuation_mod, "TURN_WALL_CLOCK", timedelta(seconds=0.2))
    owner = await _owner(maker)
    sid, pid = await _chat(maker, owner, body=_OPEN, status="approved")
    async with scoped_session(maker, owner) as s:
        await PlanRepo().schedule_continuation(s, pid, delay_s=0)
    runlog = _FinishLog()
    runner = PlanContinuationRunner(
        maker=maker,
        executor=executor,  # type: ignore[arg-type]
        runlog=runlog,  # type: ignore[arg-type]
        transcript=_FakeTranscript(),  # type: ignore[arg-type]
        live_turns={},
        owner_principal_id=lambda: _owner_principal_id(maker),
    )
    await runner.tick()
    assert stop in [f["stop_reason"] for f in runlog.finished]
    async with scoped_session(maker, owner) as s:
        plan = await PlanRepo().get_by_id(s, pid)
        assert plan is not None and plan.continuation_due_at is None
