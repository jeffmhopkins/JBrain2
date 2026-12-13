"""The continuation-turn seed (docs/plans/JERV_PLANS_AND_TASKS_PLAN.md P1). A pure function, so
it needs no DB. Regression guard for the observed failure where every continuation turn wrote a
transition line and the final step asked "shall I write the guide?" instead of writing it, so a
plan reached "complete" with no deliverable. The seed must re-feed the notes (reuse, don't
re-gather) as untrusted data, and direct jerv to produce real output, writing the FINAL
deliverable in full rather than asking permission."""

from jbrain.agent.briefs import FEED_TAG
from jbrain.agent.continuation import _continuation_conversation, _progress
from jbrain.agent.plantools import format_plan_results
from jbrain.models.plan import AgentSessionPlan, normalize_tasks


def _plan(**fields: object) -> AgentSessionPlan:
    defaults: dict[str, object] = {"body": "", "results": [], "tasks": None, "title": None}
    return AgentSessionPlan(**{**defaults, **fields})


def test_seed_reinjects_the_notes_as_data_and_directs_the_deliverable() -> None:
    plan = _plan(
        title="Carry-ons",
        tasks=normalize_tasks([{"id": "t1", "title": "Find bags", "status": "done"}, "Compare"]),
        results=[{"task_id": "t1", "note": "found A and B"}],
    )
    text = "\n".join(m.text for m in _continuation_conversation(plan))
    assert "found A and B" in text
    assert f'<{FEED_TAG} source="plan-notes">' in text
    assert "reuse them" in text
    # Each task is recorded and closed through the tools, one task per turn.
    assert "task_note" in text and "`plan`" in text
    assert "ONE short sentence" in text
    assert "deliverable IN FULL" in text
    assert "do NOT ask the owner for permission" in text


def test_seed_without_notes_has_no_notes_block() -> None:
    plan = _plan(tasks=normalize_tasks(["one"]))
    text = "\n".join(m.text for m in _continuation_conversation(plan))
    assert FEED_TAG not in text
    assert format_plan_results(None) == ""


def test_an_older_markdown_plan_keeps_its_own_seed() -> None:
    plan = _plan(body="- [ ] one\n- [x] two", results=[{"heading": "Step 2", "note": "found"}])
    text = "\n".join(m.text for m in _continuation_conversation(plan))
    assert "found" in text
    assert "checks the step off" in text


def test_progress_moves_with_the_tasks_or_the_notes() -> None:
    plan = _plan(tasks=normalize_tasks(["one"]))
    before = _progress(plan)
    plan.results = [{"task_id": "t1", "note": "x"}]
    assert _progress(plan) != before
