"""Migrations 0155/0157/0158/0296 against real Postgres: `agent_session_plans` is owner-only
(CLAUDE.md rule 3), the plan state machine holds, and a chat can hold multiple independent
plans.

The mandatory per-new-table RLS isolation test. The owner round-trips a draft →
approve → in-work plan via `PlanRepo` and the tool handlers; a non-owner
(capability-token) principal sees ZERO rows and cannot write. The state machine is
exercised through the handlers: jerv can never set `approved`, and `in_work` is refused
until the owner has approved. A second plan drafted over a running one supersedes it
without inheriting its results. Finally, deleting the chat cascades the plans away.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.plantools import AWAITING_APPROVAL, build_plan_handlers, plan_sanction
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.plan import PlanRepo, normalize_tasks
from jbrain.settings_store import PLANS_AUTO_APPROVE_KEY, SqlSettingsStore
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

# A non-owner principal: a capability token with no owner identity — app.is_owner() is false.
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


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


async def _new_chat(maker: async_sessionmaker, owner: SessionContext) -> str:
    """A jerv chat row to hang a plan off (FK target)."""
    sid = str(uuid.uuid4())
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes)"
                " VALUES (:id, :pid, 'jerv', '{}')"
            ),
            {"id": sid, "pid": owner.principal_id},
        )
    return sid


async def test_owner_roundtrips_a_plan(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()

    async with scoped_session(maker, owner) as session:
        assert await repo.get_active(session, sid) is None  # no plan before any write
        plan = await repo.create(session, sid, body="1. do X\n2. do Y")
        pid = str(plan.plan_id)
        assert plan.status == "not_approved"  # a fresh draft defaults to awaiting approval

    async with scoped_session(maker, owner) as session:
        plan = await repo.set_status(session, pid, "approved")  # the owner approve path
        assert plan is not None and plan.status == "approved"
        assert plan.body == "1. do X\n2. do Y"  # approving does not disturb the body


def _ctx(owner: SessionContext, sid: str) -> ToolContext:
    return ToolContext(session=owner, scopes=(), agent_session_id=sid)


async def _approve(maker: async_sessionmaker, owner: SessionContext, sid: str) -> str:
    """The owner's approve, out of band (the api endpoint's repo call)."""
    async with scoped_session(maker, owner) as session:
        pid = await PlanRepo().active_plan_id(session, sid)
        assert pid is not None
        await PlanRepo().approve(session, pid)
    return pid


async def _active(maker: async_sessionmaker, owner: SessionContext, sid: str):
    async with scoped_session(maker, owner) as session:
        plan = await PlanRepo().get_active(session, sid)
    assert plan is not None
    return plan


async def test_jerv_drafts_and_works_a_plan_but_never_approves_it(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    out = await handlers["plan"]({"title": "Bags", "tasks": [{"title": "Find bags"}]}, ctx)
    # The turn ends on the draft (owner, 2026-12-15): nothing is worked before approval.
    assert isinstance(out, ToolOutput) and out.halt == AWAITING_APPROVAL
    plan = await _active(maker, owner, sid)
    assert plan.status == "not_approved" and plan.title == "Bags"
    assert plan.tasks == [{"id": "t1", "title": "Find bags", "status": "todo"}]
    assert plan.body == "# Bags\n- [ ] Find bags"  # rendered from the tasks

    # The draft can be reshaped but not worked: no status moves, no notes, no update_task.
    moved = {"tasks": [{"id": "t1", "title": "Find bags", "status": "active"}]}
    assert "can't be worked yet" in await handlers["plan"](moved, ctx)
    assert "waiting for the owner's approval" in await handlers["update_task"]({"note": "x"}, ctx)
    out = await handlers["update_task"]({"task_id": "t1", "status": "active"}, ctx)
    assert "waiting for the owner's approval" in out
    await handlers["plan"]({"tasks": [{"id": "t1", "title": "Find bags"}, "Compare"]}, ctx)
    plan = await _active(maker, owner, sid)
    assert plan.status == "not_approved"
    assert plan.title == "Bags"  # a rewrite without a title keeps the plan's title

    # Once the owner approves, working a task moves it to in_work.
    await _approve(maker, owner, sid)
    out = await handlers["plan"](
        {"tasks": [{"id": "t1", "title": "Find bags", "status": "done"}, {"title": "Compare"}]},
        ctx,
    )
    assert isinstance(out, ToolOutput) and out.halt is None
    plan = await _active(maker, owner, sid)
    assert plan.status == "in_work"
    assert "[t1] (done) Find bags" in await handlers["plan"]({}, ctx)


async def test_a_new_plan_over_a_running_one_starts_a_fresh_plan(
    maker: async_sessionmaker,
) -> None:
    """A new plan for a different goal is a SEPARATE row with its own id and no notes, and the
    running plan's pending continuation is cleared (only the active plan auto-continues)."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    await handlers["plan"]({"tasks": ["a1", "a2"]}, ctx)
    a_id = await _approve(maker, owner, sid)
    await handlers["update_task"]({"task_id": "t1", "note": "found A"}, ctx)
    async with scoped_session(maker, owner) as session:
        await repo.schedule_continuation(session, a_id, delay_s=60)

    await handlers["plan"]({"tasks": ["b1"], "new_plan": True}, ctx)
    async with scoped_session(maker, owner) as session:
        active = await repo.get_active(session, sid)
        assert active is not None and str(active.plan_id) != a_id
        assert active.status == "not_approved" and active.results == []
        a_row = await repo.get_by_id(session, a_id)
        assert a_row is not None
        assert [r["note"] for r in a_row.results] == ["found A"]
        assert a_row.continuation_due_at is None


async def test_rewriting_a_draft_stays_one_plan_and_a_finished_plan_does_not(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    async def count() -> int:
        async with scoped_session(maker, owner) as session:
            return (
                await session.execute(
                    text("SELECT count(*) FROM app.agent_session_plans WHERE session_id = :s"),
                    {"s": sid},
                )
            ).scalar_one()

    await handlers["plan"]({"tasks": ["first take"]}, ctx)
    await handlers["plan"]({"tasks": ["revised take"]}, ctx)
    assert await count() == 1
    await _approve(maker, owner, sid)
    await handlers["plan"]({"tasks": [{"title": "revised take", "status": "done"}]}, ctx)
    # A finished plan is never edited back open: the next list is a new plan.
    await handlers["plan"]({"tasks": ["next goal"]}, ctx)
    assert await count() == 2


async def test_changing_the_work_of_an_approved_plan_sends_it_back(
    maker: async_sessionmaker,
) -> None:
    """The anti-injection rule: ticking and results are working the plan; a new task or a
    reworded open one is new work the owner never approved, so the plan goes back to draft and
    its continuation can no longer be claimed."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, {"id": "t2", "title": "b"}]}, ctx)
    await _approve(maker, owner, sid)
    worked = [
        {"id": "t1", "title": "a", "status": "done", "result": "r"},
        {"id": "t2", "title": "b"},
    ]
    await handlers["plan"]({"tasks": worked}, ctx)
    assert (await _active(maker, owner, sid)).status == "in_work"

    # The new work goes back for approval unworked: it can't arrive already marked done.
    out = await handlers["plan"](
        {"tasks": [*worked, {"id": "t3", "title": "email X", "status": "done"}]}, ctx
    )
    assert "can't be worked yet" in out
    out = await handlers["plan"]({"tasks": [*worked, {"id": "t3", "title": "email X"}]}, ctx)
    assert "back to awaiting their approval" in out
    assert (await _active(maker, owner, sid)).status == "not_approved"


async def test_closing_then_reopening_a_retitled_task_still_goes_back_to_the_owner(
    maker: async_sessionmaker,
) -> None:
    """The two-step bypass: retitle a task while closing it, then reopen it. A reworded task is
    unapproved work, so it can't be closed until the owner sees it; the rewording alone goes
    back for approval, and a later approve takes a new snapshot the reworded work then matches."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, {"id": "t2", "title": "b"}]}, ctx)
    await _approve(maker, owner, sid)
    plan = await _active(maker, owner, sid)
    assert plan.approved_snapshot == {"title": None, "tasks": {"t1": "a", "t2": "b"}}

    sneaky = {"id": "t2", "title": "send the notes out", "status": "skipped"}
    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, sneaky]}, ctx)
    assert "can't be worked yet" in out
    reworded = {**sneaky, "status": "todo"}
    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, reworded]}, ctx)
    assert "back to awaiting their approval" in out
    await _approve(maker, owner, sid)  # the owner saw the reworded task and approved it
    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, sneaky]}, ctx)
    assert "back to awaiting" not in out
    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}, reworded]}, ctx)
    assert "back to awaiting" not in out
    assert (await _active(maker, owner, sid)).status != "not_approved"


async def test_the_owners_edit_of_an_approved_plan_is_what_they_approve(
    maker: async_sessionmaker,
) -> None:
    """The owner rewording an approved plan is the owner's own approval of the new words, so
    jerv working the reworded plan afterwards does not send it back."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)
    await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}]}, ctx)
    pid = await _approve(maker, owner, sid)
    async with scoped_session(maker, owner) as session:
        current = await PlanRepo().get_by_id(session, pid)
        assert current is not None and current.tasks is not None
        await PlanRepo().update_plan(
            session,
            pid,
            title=None,
            tasks=normalize_tasks([{"id": "t1", "title": "a, but cheaper"}], current.tasks),
            owner_edit=True,
        )
    plan = await _active(maker, owner, sid)
    assert plan.approved_snapshot == {"title": None, "tasks": {"t1": "a, but cheaper"}}
    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a, but cheaper"}]}, ctx)
    assert "back to awaiting" not in out


async def test_update_task_moves_one_task_and_breaks_it_down_without_reapproval(
    maker: async_sessionmaker,
) -> None:
    """The owner's rule (2026-12-15): sub-tasks and statuses need no approval. `update_task`
    moves one task, adds progress lines and sub-tasks, and an approved plan stays approved;
    the added sub-task is re-fed as jerv's own, not the owner's instruction."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)
    await handlers["plan"]({"tasks": [{"id": "t1", "title": "Render"}, {"title": "Ship"}]}, ctx)
    await _approve(maker, owner, sid)

    out = await handlers["update_task"](
        {"task_id": "t1", "status": "active", "progress": "Staged 12 frames"}, ctx
    )
    assert "Updated t1" in out
    out = await handlers["update_task"](
        {"task_id": "t1", "add_subtasks": ["Lay out the clips", "Mux the audio"]}, ctx
    )
    assert "back to awaiting" not in out
    plan = await _active(maker, owner, sid)
    assert plan.status == "in_work"
    assert plan.tasks is not None
    assert [st["id"] for st in plan.tasks[0]["subtasks"]] == ["t1.1", "t1.2"]
    assert plan.tasks[0]["progress"][0]["text"] == "Staged 12 frames"
    await handlers["update_task"]({"task_id": "t1.1", "status": "done", "result": "48 s"}, ctx)
    plan = await _active(maker, owner, sid)
    assert plan.tasks is not None and plan.tasks[0]["subtasks"][0]["status"] == "done"
    assert plan.tasks[0]["subtasks"][0]["result"] == "48 s"
    assert "Mux the audio (your own sub-task" in await handlers["plan"]({}, ctx)

    # A whole-list rewrite with `plan` keeps the progress lines.
    await handlers["plan"]({"tasks": plan.tasks}, ctx)
    plan = await _active(maker, owner, sid)
    assert plan.tasks is not None and plan.tasks[0]["progress"][0]["text"] == "Staged 12 frames"

    assert "No task 't9'" in await handlers["update_task"]({"task_id": "t9", "status": "done"}, ctx)
    out = await handlers["update_task"]({"task_id": "t1.1", "add_subtasks": ["x"]}, ctx)
    assert "top-level task" in out

    # Work can't be hung under a closed task, and a finished plan is never reopened.
    await handlers["update_task"]({"task_id": "t1.2", "status": "done"}, ctx)
    await handlers["update_task"]({"task_id": "t1", "status": "done"}, ctx)
    out = await handlers["update_task"]({"task_id": "t1", "add_subtasks": ["more"]}, ctx)
    assert "closed" in out
    out = await handlers["update_task"](
        {"task_id": "t1", "status": "skipped", "add_subtasks": ["more"]}, ctx
    )
    assert "closed" in out
    await handlers["update_task"]({"task_id": "t2", "status": "done"}, ctx)
    out = await handlers["update_task"]({"task_id": "t2", "status": "active"}, ctx)
    assert "finished" in out


async def test_auto_approve_runs_plans_without_the_tap(maker: async_sessionmaker) -> None:
    """With the owner's auto-approve on, a new plan is saved approved and a change to its work
    is approved again as written; off (the default), the tap stays the gate."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)
    store = SqlSettingsStore(maker)
    await store.upsert(owner, PLANS_AUTO_APPROVE_KEY, True)

    out = await handlers["plan"]({"tasks": [{"id": "t1", "title": "a"}]}, ctx)
    assert "auto-approve" in out
    plan = await _active(maker, owner, sid)
    assert plan.status == "approved"
    assert plan.approved_snapshot == {"title": None, "tasks": {"t1": "a"}, "by": "auto"}
    assert "has not reviewed" in plan_sanction(plan)

    out = await handlers["plan"](
        {"tasks": [{"id": "t1", "title": "a", "status": "done"}, {"id": "t2", "title": "b"}]}, ctx
    )
    assert "what changed" in out
    plan = await _active(maker, owner, sid)
    assert plan.status == "in_work"
    assert plan.approved_snapshot == {"title": None, "tasks": {"t1": "a", "t2": "b"}, "by": "auto"}

    await store.upsert(owner, PLANS_AUTO_APPROVE_KEY, False)
    out = await handlers["plan"](
        {"tasks": [{"id": "t1", "title": "a", "status": "done"}, {"id": "t2", "title": "c"}]}, ctx
    )
    assert "back to awaiting their approval" in out
    assert (await _active(maker, owner, sid)).status == "not_approved"
    # Turning it on again approves the waiting draft on its next write.
    await store.upsert(owner, PLANS_AUTO_APPROVE_KEY, True)
    out = await handlers["update_task"]({"task_id": "t2", "status": "active"}, ctx)
    assert "auto-approve setting approved the plan" in out
    assert (await _active(maker, owner, sid)).status == "in_work"

    # A plan that replaces this one inherits its spent chain budget: no owner tap reset it.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("UPDATE app.agent_session_plans SET continuations_used = 7 WHERE session_id = :s"),
            {"s": sid},
        )
    await handlers["plan"]({"new_plan": True, "tasks": [{"title": "next"}]}, ctx)
    assert (await _active(maker, owner, sid)).continuations_used == 7


async def test_task_notes_attach_to_their_task(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    assert "no plan" in await handlers["update_task"]({"note": "x"}, ctx)
    await handlers["plan"]({"tasks": ["a", {"title": "b", "subtasks": ["c"]}]}, ctx)
    await _approve(maker, owner, sid)
    await handlers["update_task"]({"task_id": "t2.1", "note": "sub finding"}, ctx)
    await handlers["update_task"]({"note": "plan-wide"}, ctx)
    refused = await handlers["update_task"]({"task_id": "t9", "note": "x"}, ctx)
    assert "No task 't9'" in refused
    plan = await _active(maker, owner, sid)
    assert [(r.get("task_id"), r["note"]) for r in plan.results] == [
        ("t2.1", "sub finding"),
        (None, "plan-wide"),
    ]
    assert all(t["status"] == "todo" for t in plan.tasks or [])  # a note moves no status
    read = await handlers["plan"]({}, ctx)
    assert "sub finding" in read and 'source="plan-notes"' in read


async def test_one_update_notes_a_task_and_closes_it(maker: async_sessionmaker) -> None:
    """T1 folded task_note into update_task: a note and a move in one call. The move goes
    first, so a bad one saves nothing and a retry cannot note twice."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)
    await handlers["plan"]({"tasks": ["a", "b"]}, ctx)
    await _approve(maker, owner, sid)

    bad = await handlers["update_task"]({"task_id": "t1", "status": "nope", "note": "x"}, ctx)
    assert bad.startswith("Nothing saved")
    both = await handlers["update_task"](
        {"task_id": "t1", "status": "done", "result": "2 found", "note": "found A, B"}, ctx
    )
    assert isinstance(both, ToolOutput) and both.view is not None and "Noted on task t1" in both
    plan = await _active(maker, owner, sid)
    assert [r["note"] for r in plan.results] == ["found A, B"]
    assert (plan.tasks or [])[0]["status"] == "done"
    # Naming the plan without tasks is a write that saved nothing, not a read.
    assert (await handlers["plan"]({"title": "Renamed"}, ctx)).startswith("Nothing saved")


async def test_a_combined_update_keeps_the_halt_and_checks_the_note_first(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)
    # Another test may leave auto-approve on for this owner, which would re-approve the change.
    await SqlSettingsStore(maker).upsert(owner, PLANS_AUTO_APPROVE_KEY, False)
    await handlers["plan"]({"tasks": ["a", "b"]}, ctx)
    await _approve(maker, owner, sid)

    # A note too long to store refuses the whole call before the move commits.
    long = await handlers["update_task"](
        {"task_id": "t1", "status": "done", "note": "x" * 20_001}, ctx
    )
    assert long.startswith("Nothing saved")
    assert ((await _active(maker, owner, sid)).tasks or [{}])[0].get("status") == "todo"

    # A plan approved before snapshots goes back to the owner on a breakdown: the turn halts
    # and the note waits for the approval instead of landing on a draft.
    async with scoped_session(maker, owner) as session:
        await session.execute(
            text(
                "UPDATE app.agent_session_plans SET approved_snapshot = NULL WHERE session_id = :s"
            ),
            {"s": sid},
        )
    out = await handlers["update_task"](
        {"task_id": "t1", "add_subtasks": ["c"], "note": "found A"}, ctx
    )
    assert isinstance(out, ToolOutput) and out.halt == AWAITING_APPROVAL
    assert "note was not saved" in out
    plan = await _active(maker, owner, sid)
    assert plan.status == "not_approved" and not plan.results


async def test_a_markdown_plan_from_before_tasks_still_finishes(
    maker: async_sessionmaker,
) -> None:
    """A plan written before tasks has no task list to update, so `task_note` records its step
    and ticks its box, as `write_plan_result` did."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()
    handlers = build_plan_handlers(maker)
    ctx = _ctx(owner, sid)

    async with scoped_session(maker, owner) as session:
        await repo.create(session, sid, body="- [ ] one\n- [ ] two", status="approved")
    await handlers["update_task"]({"note": "found A"}, ctx)
    plan = await _active(maker, owner, sid)
    assert plan.body == "- [x] one\n- [ ] two"
    assert plan.status == "in_work" and plan.tasks is None


async def test_the_safety_net_closes_the_task_a_turn_left_open(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()
    handlers = build_plan_handlers(maker)
    await handlers["plan"]({"tasks": ["a", {"title": "b", "subtasks": ["c"]}]}, _ctx(owner, sid))
    pid = await _approve(maker, owner, sid)
    async with scoped_session(maker, owner) as session:
        await repo.complete_next_task(session, pid, note="did a\nmore detail")
        await repo.complete_next_task(session, pid, note="did b")
    plan = await _active(maker, owner, sid)
    assert plan.tasks is not None
    assert [t["status"] for t in plan.tasks] == ["done", "done"]
    assert plan.tasks[0]["result"] == "did a"
    assert plan.tasks[1]["subtasks"][0]["status"] == "done"
    assert plan.status == "in_work"
    assert plan.body.count("[x]") == 3
    assert [r["task_id"] for r in plan.results] == ["t1", "t2"]


async def test_approve_clears_a_stale_awaiting_owner(maker: async_sessionmaker) -> None:
    """The owner's approve transition clears any leftover awaiting_owner — otherwise the first
    continuation the approve endpoint arms would never be claimed (the sweep skips
    awaiting-owner plans), leaving an approved plan that never starts."""
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()
    async with scoped_session(maker, owner) as session:
        plan = await repo.create(session, sid, body="- [ ] step 1", status="not_approved")
        pid = str(plan.plan_id)
        await repo.set_awaiting_owner(session, pid, True)  # a stale flag on the draft

    async with scoped_session(maker, owner) as session:
        plan = await repo.approve(session, pid)
        assert plan is not None
        assert plan.status == "approved"
        assert plan.awaiting_owner is False  # approving cleared it, so the loop can start

    # Approving a plan that never existed still 404s (None), like set_status.
    async with scoped_session(maker, owner) as session:
        assert await repo.approve(session, str(uuid.uuid4())) is None


async def test_jerv_runtime_ctx_reaches_the_owner_only_table(maker: async_sessionmaker) -> None:
    """jerv runs owner-scoped with EMPTY domain scopes (its firewall is ownership, not a
    domain). The plan table's policy is `app.is_owner()` only, so jerv's actual runtime ctx
    must still read/write it — this proves the 'ownership-not-domain' reach with the real
    ctx shape, not just a plain owner."""
    base = await _owner(maker)
    jerv = SessionContext(
        principal_id=base.principal_id,
        principal_kind="owner",
        owner_scoped=True,
        domain_scopes=(),
    )
    sid = await _new_chat(maker, jerv)
    repo = PlanRepo()
    async with scoped_session(maker, jerv) as session:
        await repo.create(session, sid, body="jerv drafted this", status="not_approved")
    async with scoped_session(maker, jerv) as session:
        plan = await repo.get_active(session, sid)
        assert plan is not None and plan.body == "jerv drafted this"


async def test_non_owner_sees_nothing_and_cannot_write(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()

    async with scoped_session(maker, owner) as session:
        await repo.create(session, sid, body="owner-only plan", status="approved")
        # A structured plan (migration 0296) rides the same owner-only row.
        await repo.create(session, sid, title="t", tasks=[{"id": "t1", "title": "x"}])

    # A non-owner principal sees zero rows — RLS hides every chat's plan.
    async with scoped_session(maker, NON_OWNER) as session:
        count = (
            await session.execute(text("SELECT count(*) FROM app.agent_session_plans"))
        ).scalar()
        tasks_seen = (
            await session.execute(
                text("SELECT count(*) FROM app.agent_session_plans WHERE tasks IS NOT NULL")
            )
        ).scalar()
    assert count == 0
    assert tasks_seen == 0

    # …and cannot write: the owner WITH CHECK rejects a non-owner insert.
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await repo.create(session, sid, body="sneaky", status="approved")


async def test_deleting_the_chat_cascades_the_plans(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    sid = await _new_chat(maker, owner)
    repo = PlanRepo()

    async with scoped_session(maker, owner) as session:
        await repo.create(session, sid, body="plan one")
        await repo.create(session, sid, body="plan two")  # two plans on the one chat
    async with scoped_session(maker, owner) as session:
        await session.execute(text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": sid})
    async with scoped_session(maker, owner) as session:
        count = (
            await session.execute(
                text("SELECT count(*) FROM app.agent_session_plans WHERE session_id = :s"),
                {"s": sid},
            )
        ).scalar()
        assert count == 0  # ON DELETE CASCADE removed every plan of the chat
