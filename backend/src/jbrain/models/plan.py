"""jerv's per-conversation plan ORM + repo (migrations 0155, 0157, 0158, 0296).

`agent_session_plans` holds MANY owner-only plans per chat, each keyed by its own
`plan_id`: the plan `body` jerv authors and rewrites, a `status` lifecycle
(`not_approved | approved | in_work`), and an append-only `results` scratchpad. A
conversation can run several plans over its life; the "active" plan is the latest-created
one, and that is what the tools, the re-injection, the continuation loop, and the omnibox
all operate on. An older plan's row stays intact — its inline card keeps its own history —
but only the active plan ever carries a pending continuation (creating a new plan clears
the previous one's), so the session-scoped loop and the active plan never disagree.

`PlanRepo` takes the caller's already-RLS-scoped `AsyncSession` directly (the handler
owns the session/transaction), so the owner-only firewall is Postgres', not these
methods'. A plan is conversation-local, NOT knowledge-base data — hence no domain, and
jerv (empty-scoped) can still reach it because the firewall is `app.is_owner()`.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Text,
    case,
    func,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from jbrain.models.core import Base

# The lifecycle statuses, in draft→approved→in-work order. `not_approved` is the
# default a fresh draft starts at; only the owner endpoint sets `approved`.
PLAN_STATUSES = ("not_approved", "approved", "in_work")

# An unchecked Markdown task line — `- [ ]` / `* [ ]` / `+ [ ]`. Its presence means the
# plan has work left, which is what gates a continuation (a fully `- [x]` plan is done).
_UNCHECKED = re.compile(r"^\s*[-*+]\s+\[ \]", re.MULTILINE)
# The first UNchecked checkbox, captured so `tick_next_step` can flip exactly it to `[x]`.
_FIRST_UNCHECKED = re.compile(r"^(\s*[-*+]\s+\[)( )(\])", re.MULTILINE)
# A list item that is NOT already a checkbox: a bullet with content but no `[ ]`/`[x]`.
# `normalize_plan_body` turns each of these into a top-level `- [ ]` step, so a plan is
# always a flat checklist the card can render and the loop can tick.
_BULLET = re.compile(r"^(\s*)[-*+]\s+(?!\[[ xX]\])(.+?)\s*$")
# An already-checkbox line (any indent / bullet char) → re-emit at top level, `[ ]`/`[x]`.
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.*?)\s*$")
# A heading/label line that introduces explanatory PROSE, not steps — "Notes", "Caveats",
# etc., as a markdown heading (`## Notes`), a bold label (`**Notes:**`), or a bare `Notes:`.
# Once a plan body hits one, the bullets under it are notes jerv added (caveats, reminders),
# NOT checklist steps — so `normalize_plan_body` leaves them as prose instead of flattening
# them into `- [ ]` steps, which had inflated the step count and fed non-actions ("Await your
# approval before starting") into the continuation loop. Matches a line that is ESSENTIALLY
# just the label (only `#`/`*`/`_`/`:` decoration around one notes-word), so a real step
# ("- [ ] Note the deadline") never trips it.
_PROSE_HEADING = re.compile(
    r"^\s*[#*_\s]*"
    r"(?:notes?|caveats?|context|background|assumptions?|references?|tips?|reminders?|fyi"
    r"|disclaimers?)"
    r"[\s:*_]*$",
    re.IGNORECASE,
)


def has_open_checklist_item(body: str) -> bool:
    """Whether the plan body still has an unchecked `- [ ]` step — the signal that the
    auto-continuation loop has more to do."""
    return bool(_UNCHECKED.search(body or ""))


def tick_next_step(body: str) -> str:
    """Flip the FIRST unchecked `- [ ]` to `- [x]` — the deterministic step check-off that
    an `update_task` note does when jerv records a step on a pre-task Markdown plan, so
    progress never depends on jerv remembering to rewrite the body. No-op if nothing is
    unchecked."""
    return _FIRST_UNCHECKED.sub(r"\1x\3", body or "", count=1)


def normalize_plan_body(body: str) -> str:
    """Normalize a plan into a FLAT `- [ ]` checklist so the card renders it cleanly and the
    loop can tick each step (the Step-4-as-a-heading-with-nested-subitems render bug). Every
    list item — a bare bullet, an indented sub-bullet, or an existing checkbox at any indent —
    becomes a top-level `- [ ]` / `- [x]` step; a bullet that was already a checkbox keeps its
    checked state. Headings (`#…`), blank lines, and non-bullet prose pass through untouched,
    so the title and any framing survive. Idempotent.

    EXCEPTION — a trailing notes section (`**Notes**`, `## Caveats`, …): once a `_PROSE_HEADING`
    line is seen, the rest of the body is jerv's explanatory prose (caveats, reminders), NOT
    steps, so its bullets pass through UNCONVERTED. Otherwise those note bullets became checklist
    steps — inflating the count and feeding non-actions like "Await your approval before starting"
    into the continuation loop. The frontend's `parsePlanBody` already renders non-checkbox lines
    as prose, so this makes the notes show as notes, not steps."""
    if not body:
        return body
    out: list[str] = []
    in_prose = False
    for line in body.split("\n"):
        if _PROSE_HEADING.match(line):
            in_prose = True
            out.append(line)
            continue
        # In a notes section, leave every line verbatim — a bullet there is a note, not a step.
        if in_prose:
            out.append(line)
            continue
        cb = _CHECKBOX.match(line)
        if cb:
            mark = "x" if cb.group(1).lower() == "x" else " "
            out.append(f"- [{mark}] {cb.group(2)}")
            continue
        bullet = _BULLET.match(line)
        if bullet:
            out.append(f"- [ ] {bullet.group(2)}")
            continue
        out.append(line)
    return "\n".join(out)


# --- structured tasks (migration 0296, JERV_PLANS_AND_TASKS_PLAN.md P1) -------------------

TASK_STATUSES = ("todo", "active", "done", "blocked", "skipped")
# Closed: the task needs no more work. Everything else keeps the plan open, and a closed task
# renders `[x]` in the derived body so the continuation gate reads the same answer.
_CLOSED = frozenset({"done", "skipped"})
MAX_TASKS = 30
MAX_SUBTASKS = 15
MAX_TASK_TITLE = 300
MAX_TASK_RESULT = 300
MAX_PLAN_TITLE = 200
# A template task's brief: the template's angle and its method rules, re-fed for the task the
# plan is on. Set only from a checked-in template, never by the model.
MAX_TASK_BRIEF = 16_000
# One note: a task's distilled findings or draft, not a raw dump.
MAX_NOTE_CHARS = 20_000
# Notes per plan. Past it the plan is a dumping ground.
MAX_NOTES = 200
# A task's progress bullets: one short line each, "what just happened" on the card while the
# task runs. Only the latest are kept, so a long task never grows its row without bound.
MAX_PROGRESS = 12
MAX_PROGRESS_CHARS = 200


class ChainLimits(NamedTuple):
    """How far one approved plan's auto-continuation chain may run before it stops for the
    owner: turns, tokens spent across them, and wall-clock time since its first turn. The
    owner approving or writing anything starts a fresh budget."""

    hops: int
    tokens: int
    seconds: int


# A plan worked while the owner is around, and one they approved to run in the background
# (larger, because no one is waiting on it and it never takes the interactive slot).
FOREGROUND_LIMITS = ChainLimits(hops=20, tokens=3_000_000, seconds=3 * 3600)
BACKGROUND_LIMITS = ChainLimits(hops=60, tokens=12_000_000, seconds=24 * 3600)


def chain_limits(background: bool) -> ChainLimits:
    return BACKGROUND_LIMITS if background else FOREGROUND_LIMITS


def chain_spent(plan: AgentSessionPlan, now: datetime | None = None) -> bool:
    """Whether the plan's chain has used up any of its budget."""
    lim = chain_limits(bool(plan.background))
    if (plan.continuations_used or 0) >= lim.hops or (plan.chain_tokens or 0) >= lim.tokens:
        return True
    started = plan.chain_started_at
    if started is None:
        return False
    return ((now or datetime.now(UTC)) - started).total_seconds() >= lim.seconds


class TaskError(ValueError):
    """A task list the handler refuses, with a reason the model can act on."""


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _clip(value: object, cap: int) -> str:
    return " ".join(str(value or "").split())[:cap]


def _stamp(task: dict[str, Any], prior: Mapping[str, Any] | None) -> None:
    """Carry a task's times across rewrites and move them on status changes. Times come from
    the server, never the model: a task's time in the card is what it actually took."""
    status = task["status"]
    started = prior.get("started_at") if prior else None
    finished = prior.get("finished_at") if prior else None
    if status in ("active", *_CLOSED) and not started:
        started = _now_iso()
    finished = (finished or _now_iso()) if status in _CLOSED else None
    if status == "todo":
        started = None
    if started:
        task["started_at"] = started
    if finished:
        task["finished_at"] = finished


def _one_task(
    raw: object, default_id: str, prior: Mapping[str, Mapping[str, Any]], seen: set[str]
) -> dict[str, Any]:
    fields: Mapping[str, object] = raw if isinstance(raw, Mapping) else {"title": raw}
    title = _clip(fields.get("title"), MAX_TASK_TITLE)
    if not title:
        raise TaskError("every task needs a `title` — a short, concrete action.")
    tid = _clip(fields.get("id"), 20) or default_id
    if tid in seen:
        raise TaskError(f"task id {tid!r} is used twice; give every task its own id.")
    seen.add(tid)
    status = str(fields.get("status") or "todo").strip().lower()
    if status not in TASK_STATUSES:
        raise TaskError(
            f"task {tid!r} has status {status!r}; use one of " + ", ".join(TASK_STATUSES) + "."
        )
    task: dict[str, Any] = {"id": tid, "title": title, "status": status}
    result = _clip(fields.get("result"), MAX_TASK_RESULT)
    if result:
        task["result"] = result
    _stamp(task, prior.get(tid))
    # A brief comes only from a template and rides its id across rewrites. The model's own
    # `brief` field is ignored, so it cannot rewrite the instructions an approval covered.
    # It stays only while the title is the one it was written for: a retitled task is new work.
    before = prior.get(tid) or {}
    brief = before.get("brief")
    if isinstance(brief, str) and brief and before.get("title") == title:
        task["brief"] = brief[:MAX_TASK_BRIEF]
    # Progress bullets are appended by `update_task` only and ride the id, so a whole-list
    # rewrite with `plan` neither loses them nor lets the model rewrite them.
    progress = before.get("progress")
    if isinstance(progress, list) and progress:
        task["progress"] = list(progress)[-MAX_PROGRESS:]
    return task


def _index(tasks: list | None) -> dict[str, Mapping[str, Any]]:
    out: dict[str, Mapping[str, Any]] = {}
    for t in tasks or []:
        if isinstance(t, Mapping) and t.get("id"):
            out[str(t["id"])] = t
            for st in t.get("subtasks") or []:
                if isinstance(st, Mapping) and st.get("id"):
                    out[str(st["id"])] = st
    return out


def normalize_tasks(raw: object, prior: list | None = None) -> list[dict[str, Any]]:
    """Validate and clean a model-written task list: ids (minted `t1`, `t1.2` when absent),
    titles, statuses, one-line results and one level of sub-tasks, with times carried over
    from `prior` by id. Raises `TaskError` with a reason the model can fix."""
    if not isinstance(raw, list) or not raw:
        raise TaskError("`tasks` must be a non-empty list of tasks.")
    if len(raw) > MAX_TASKS:
        raise TaskError(f"a plan holds at most {MAX_TASKS} tasks; merge some.")
    before = _index(prior)
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for i, item in enumerate(raw, start=1):
        task = _one_task(item, f"t{i}", before, seen)
        subs = item.get("subtasks") if isinstance(item, Mapping) else None
        if subs:
            if not isinstance(subs, list):
                raise TaskError(f"task {task['id']!r}: `subtasks` must be a list.")
            if len(subs) > MAX_SUBTASKS:
                raise TaskError(f"task {task['id']!r} has more than {MAX_SUBTASKS} sub-tasks.")
            task["subtasks"] = [
                _one_task(st, f"{task['id']}.{j}", before, seen) for j, st in enumerate(subs, 1)
            ]
        out.append(task)
    return out


def find_task(tasks: list, task_id: str) -> dict[str, Any] | None:
    """The task or sub-task with this id, as the live dict inside `tasks`."""
    for t in tasks:
        if t.get("id") == task_id:
            return t
        for st in t.get("subtasks") or []:
            if st.get("id") == task_id:
                return st
    return None


def add_progress(task: dict[str, Any], text: str) -> None:
    """Append one progress bullet to a task, keeping only the latest `MAX_PROGRESS`."""
    line = _clip(text, MAX_PROGRESS_CHARS)
    if line:
        entry = {"text": line, "at": _now_iso()}
        task["progress"] = [*(task.get("progress") or []), entry][-MAX_PROGRESS:]


def tasks_open(tasks: list | None) -> bool:
    """Whether any task or sub-task still needs work."""
    return any(
        t.get("status") not in _CLOSED
        or any(st.get("status") not in _CLOSED for st in t.get("subtasks") or [])
        for t in tasks or []
    )


def render_tasks_body(title: str | None, tasks: list) -> str:
    """The Markdown body derived from a task list: the title as a heading, a top-level checkbox
    per task and an indented one per sub-task, each with its one-line result. Every older
    reader of `body` (the continuation gate, an old card's poll) keeps reading a checklist."""
    lines = [f"# {title}"] if title else []
    for t in tasks:
        mark = "x" if t.get("status") in _CLOSED else " "
        res = f" — {t['result']}" if t.get("result") else ""
        lines.append(f"- [{mark}] {t['title']}{res}")
        for st in t.get("subtasks") or []:
            smark = "x" if st.get("status") in _CLOSED else " "
            sres = f" — {st['result']}" if st.get("result") else ""
            lines.append(f"  - [{smark}] {st['title']}{sres}")
    return "\n".join(lines)


def tasks_from_body(body: str) -> list[dict[str, Any]]:
    """An older Markdown plan read as tasks (one per checkbox line), for display only."""
    out: list[dict[str, Any]] = []
    for line in (body or "").split("\n"):
        cb = _CHECKBOX.match(line)
        if cb:
            status = "done" if cb.group(1).lower() == "x" else "todo"
            out.append({"id": f"t{len(out) + 1}", "title": cb.group(2), "status": status})
    return out


def tasks_from_markdown(body: str, prior: list | None) -> list[dict[str, Any]]:
    """The owner's edited checklist read back as a task list: a top-level checkbox per task,
    an indented one per sub-task, " — " before a one-line result. A line that matches a prior
    task (its whole `title — result`, else its title) keeps that task's id, notes and times;
    a new line, or a second line claiming the same task, gets a new id. Raises `TaskError`
    when nothing in it is a task."""
    known = list(_index(prior).values())
    by_line: dict[str, list[Mapping[str, Any]]] = {}
    by_title: dict[str, list[Mapping[str, Any]]] = {}
    for t in known:
        by_title.setdefault(str(t.get("title")), []).append(t)
        res = f" — {t['result']}" if t.get("result") else ""
        by_line.setdefault(f"{t.get('title')}{res}", []).append(t)
    used = {str(t.get("id")) for t in known}
    claimed: set[str] = set()

    def unclaimed(candidates: list[Mapping[str, Any]] | None) -> Mapping[str, Any] | None:
        return next((c for c in candidates or [] if str(c["id"]) not in claimed), None)

    out: list[dict[str, Any]] = []
    for line in (body or "").split("\n"):
        cb = re.match(r"^(\s*)[-*+]\s+\[([ xX])\]\s+(.*?)\s*$", line)
        if not cb:
            continue
        text = cb.group(3)
        old = unclaimed(by_line.get(text))
        if old is not None:
            title, result = str(old["title"]), str(old.get("result") or "")
        else:
            title, _, result = (part.strip() for part in text.partition(" — "))
            old = unclaimed(by_title.get(title))
        status = "done" if cb.group(2).lower() == "x" else "todo"
        if old is not None:
            kept = old.get("status")
            if (status == "todo" and kept in ("active", "blocked")) or (
                status == "done" and kept == "skipped"
            ):
                status = str(kept)
        item: dict[str, Any] = {"title": title, "status": status}
        if old is not None:
            item["id"] = old["id"]
            claimed.add(str(old["id"]))
        if result:
            item["result"] = result
        if cb.group(1) and out:
            out[-1].setdefault("subtasks", []).append(item)
        else:
            out.append(item)
    n = 0
    for t in out:
        for item in [t, *t.get("subtasks", [])]:
            if "id" not in item:
                while f"t{n + 1}" in used:
                    n += 1
                n += 1
                item["id"] = f"t{n}"
                used.add(item["id"])
    return normalize_tasks(out, prior)


def added_after_approval(approved: Mapping[str, Any] | None, task_id: str) -> bool:
    """Whether jerv added this sub-task after the owner approved (not in the snapshot)."""
    return approved is not None and task_id not in (approved.get("tasks") or {})


def owner_approved(plan: AgentSessionPlan) -> bool:
    """Whether the owner signed off this plan's tasks themselves, rather than their
    auto-approve setting letting jerv's own list run unreviewed."""
    snap = plan.approved_snapshot
    return not (isinstance(snap, Mapping) and snap.get("by") == "auto")


def auto_snapshot(title: str | None, tasks: list) -> dict[str, Any]:
    """The snapshot the owner's auto-approve setting takes: the same check base, marked so the
    re-fed plan never calls an unreviewed list the owner's instruction."""
    return {**approval_snapshot(title, tasks), "by": "auto"}


def approval_snapshot(title: str | None, tasks: list) -> dict[str, Any]:
    """What the owner signed off when they tapped Approve: the plan's title and every task's
    and sub-task's id and title. Later rewrites are checked against this, not the previous
    write, so no sequence of small edits can walk the work away from what was approved."""
    return {
        "title": title,
        "tasks": {tid: str(t.get("title")) for tid, t in _index(tasks).items()},
    }


def needs_reapproval(
    approved: Mapping[str, Any] | None,
    prior: list | None,
    old_title: str | None,
    new_title: str | None,
    new: list,
) -> bool:
    """Whether a rewrite of an APPROVED plan changes the work the owner signed off: a task
    they did not approve, any approved task or sub-task retitled (open or closed), or the plan
    retitled. Ticking statuses, writing results and progress, and breaking an approved task
    into sub-tasks of its own do not count (owner, 2026-12-15: "subtasks and status would not
    have to be approved by me"); a sub-task added that way is marked as jerv's own when the
    plan is re-fed (`format_tasks`), so it never reads as the owner's instruction. Open work
    hung under a task already closed does count, so a breakdown can never keep a finished
    plan's loop going, and a plan approved before snapshots gets no such allowance. An
    approved plan is a sanctioned instruction, so new or reworded work a web page talked jerv
    into must go back past the owner before it runs on its own. A plan approved before
    snapshots existed is checked against its previous write instead, where reopening a closed
    task also counts, since a closed task's title could have been changed unseen while it was
    closed."""
    if approved is not None:
        base = dict(approved.get("tasks") or {})
        base_title = approved.get("title")
    else:
        base = {tid: str(t.get("title")) for tid, t in _index(prior).items()}
        base_title = old_title
    if new_title is not None and new_title != base_title:
        return True
    before = _index(prior)
    for t in new:
        for item in [t, *(t.get("subtasks") or [])]:
            if (
                approved is not None
                and item is not t
                and item["id"] not in base
                and t["id"] in base
                and (t.get("status") not in _CLOSED or item.get("status") in _CLOSED)
            ):
                continue
            if base.get(item["id"]) != item["title"]:
                return True
            was = before.get(item["id"])
            if (
                approved is None
                and was is not None
                and was.get("status") in _CLOSED
                and item.get("status") not in _CLOSED
            ):
                return True
    return False


_WORKABLE = frozenset({"todo", "active"})


def tasks_workable(tasks: list | None) -> bool:
    """Whether any task or sub-task is one jerv can work now (todo or active). A blocked task
    is open but waits on something outside the plan, so it never arms a continuation."""
    return any(
        t.get("status") in _WORKABLE
        or any(st.get("status") in _WORKABLE for st in t.get("subtasks") or [])
        for t in tasks or []
    )


def plan_has_work(plan: AgentSessionPlan) -> bool:
    """The continuation gate: workable tasks on a structured plan, else an unchecked box."""
    return (
        tasks_workable(plan.tasks) if plan.tasks is not None else has_open_checklist_item(plan.body)
    )


_ANY_BOX = re.compile(r"^\s*[-*+]\s+\[[ xX]\]", re.MULTILINE)


def step_position(plan: AgentSessionPlan) -> tuple[int, int] | None:
    """Which step the plan is on and how many it has, counted the way the card counts them
    (top-level tasks, else the body's checkboxes) — what the chat's "Continuing plan · step
    N of M" divider reads. None when there is no step left to be on."""
    if plan.tasks is not None:
        tasks = [t for t in plan.tasks if isinstance(t, Mapping)]
        current = first_open_task(tasks)
        if current is None:
            return None
        return next(i for i, t in enumerate(tasks) if t is current) + 1, len(tasks)
    boxes = [m.group(0) for m in _ANY_BOX.finditer(plan.body or "")]
    current = next((i for i, box in enumerate(boxes) if box.rstrip().endswith("[ ]")), None)
    if current is None:
        return None
    return current + 1, len(boxes)


def public_tasks(tasks: list | None) -> list | None:
    """The tasks as the PWA gets them: a template brief is prompt text, not card content."""
    if tasks is None:
        return None
    out: list = []
    for t in tasks:
        if not isinstance(t, Mapping):
            out.append(t)
            continue
        task = {k: v for k, v in t.items() if k != "brief"}
        if isinstance(t.get("subtasks"), list):
            task["subtasks"] = [
                {k: v for k, v in st.items() if k != "brief"} if isinstance(st, Mapping) else st
                for st in t["subtasks"]
            ]
        out.append(task)
    return out


def first_open_task(tasks: list) -> dict[str, Any] | None:
    """The task the plan is on: the first active one, else the first todo, else the first
    whose sub-tasks still have workable items. Blocked tasks are passed over."""
    for t in tasks:
        if t.get("status") == "active":
            return t
    for t in tasks:
        if t.get("status") == "todo":
            return t
    for t in tasks:
        if any(st.get("status") in _WORKABLE for st in t.get("subtasks") or []):
            return t
    return None


class AgentSessionPlan(Base):
    """One plan of a conversation — the active (latest) one is re-injected each jerv turn as
    the operating plan, rewritten by jerv, approved by the owner. Many rows may share a
    `session_id`; `plan_id` is the per-plan identity a card binds to."""

    __tablename__ = "agent_session_plans"
    __table_args__ = {"schema": "app"}

    plan_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=func.gen_random_uuid()
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("app.agent_sessions.id", ondelete="CASCADE"),
        nullable=False,
        # Session-scoped lookups are served by migration 0158's composite
        # `(session_id, created_at DESC)` index — no separate single-column index.
    )
    body: Mapped[str] = mapped_column(Text, default="")
    # The structured plan (migration 0296). When `tasks` is set it is the truth and `body` is
    # rendered from it (`render_tasks_body`); NULL is an older Markdown-only plan.
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    tasks: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    # What the owner approved (`approval_snapshot`), set by `approve`; a rewrite that strays
    # from it goes back for approval.
    approved_snapshot: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    status: Mapped[str] = mapped_column(Text, default="not_approved")
    # The append-only step-results scratchpad (migration 0157): a JSONB array of
    # `{heading?, note}` entries, one per recorded step, in append order (a structured
    # plan's entries carry `task_id`, `append_note`). A later step can add an entry but
    # never overwrite an earlier one, so no turn erases prior results; `plan`'s read and the
    # per-turn re-injection return the whole array.
    results: Mapped[list] = mapped_column(JSONB, default=list)
    # Auto-continuation bookkeeping (see the migration). due_at NULL = no continuation
    # pending; awaiting_owner suppresses it; continuations_used caps the chain.
    continuation_due_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    awaiting_owner: Mapped[bool] = mapped_column(default=False)
    continuations_used: Mapped[int] = mapped_column(default=0)
    # The chain's other budgets (migration 0298, `chain_spent`): tokens its turns spent and
    # when its first turn began, both reset with `continuations_used`. `background` is the
    # owner's choice at Approve, which raises the ceilings.
    chain_tokens: Mapped[int] = mapped_column(BigInteger, default=0)
    chain_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    background: Mapped[bool] = mapped_column(default=False)
    # When the current step's turn began (migration 0159). Set by `mark_step_started` as a
    # continuation starts a step, read by `complete_step` to record that step's elapsed `secs`
    # onto its results entry, then cleared. NULL when no step is in flight.
    step_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PlanRepo:
    """Reads/writes plans for one chat on a caller-supplied RLS-scoped session. Mutations key
    on a specific `plan_id`; the session-scoped paths (the tools, the loop, the re-injection)
    resolve the ACTIVE (latest-created) plan first with `get_active`/`active_plan_id`."""

    # --- reads -----------------------------------------------------------------

    async def get_by_id(self, session: AsyncSession, plan_id: str) -> AgentSessionPlan | None:
        """Fetch one specific plan by its `plan_id` — what an inline card polls so it keeps
        showing ITS plan's own body/status/results, not the session's current one."""
        return await session.get(AgentSessionPlan, uuid.UUID(plan_id))

    def _active_select(self, session_id: str):
        return (
            select(AgentSessionPlan)
            .where(AgentSessionPlan.session_id == uuid.UUID(session_id))
            # Latest-created is active; plan_id breaks a same-instant tie deterministically.
            .order_by(AgentSessionPlan.created_at.desc(), AgentSessionPlan.plan_id.desc())
            .limit(1)
        )

    async def get_active(self, session: AsyncSession, session_id: str) -> AgentSessionPlan | None:
        """The session's ACTIVE plan — the latest-created one — or None if it has no plan yet.
        This is 'the plan' for every session-scoped path (tools, re-injection, the loop)."""
        return (await session.execute(self._active_select(session_id))).scalars().first()

    async def active_plan_id(self, session: AsyncSession, session_id: str) -> str | None:
        """The active plan's id (or None) — for session-scoped callers that then mutate by id."""
        stmt = self._active_select(session_id).with_only_columns(AgentSessionPlan.plan_id)
        row = (await session.execute(stmt)).scalar_one_or_none()
        return str(row) if row is not None else None

    # --- writes ----------------------------------------------------------------

    async def create(
        self,
        session: AsyncSession,
        session_id: str,
        *,
        body: str = "",
        status: str = "not_approved",
        title: str | None = None,
        tasks: list | None = None,
        approved_snapshot: dict | None = None,
        chain_from: AgentSessionPlan | None = None,
    ) -> AgentSessionPlan:
        """Start a NEW plan for the conversation (its own plan_id, empty results). Creating it
        SUPERSEDES the prior plan: any pending continuation on the session's other plans is
        cleared, so only this new (now active) plan can auto-continue — the session-scoped loop
        never fires an older plan while a newer one is active. `chain_from` carries that plan's
        spent chain budget over, for a plan that starts running with no owner tap to reset it."""
        stmt = (
            pg_insert(AgentSessionPlan)
            .values(
                session_id=uuid.UUID(session_id),
                body=render_tasks_body(title, tasks) if tasks is not None else body,
                status=status,
                title=title,
                tasks=tasks,
                approved_snapshot=approved_snapshot,
                **(
                    {
                        "continuations_used": chain_from.continuations_used or 0,
                        "chain_tokens": chain_from.chain_tokens or 0,
                        "chain_started_at": chain_from.chain_started_at,
                        "background": bool(chain_from.background),
                    }
                    if chain_from is not None
                    else {}
                ),
            )
            .returning(AgentSessionPlan)
        )
        plan = (await session.execute(stmt)).scalar_one()
        await session.execute(
            update(AgentSessionPlan)
            .where(
                AgentSessionPlan.session_id == uuid.UUID(session_id),
                AgentSessionPlan.plan_id != plan.plan_id,
                AgentSessionPlan.continuation_due_at.isnot(None),
            )
            .values(continuation_due_at=None, updated_at=func.now())
        )
        return plan

    async def update_plan(
        self,
        session: AsyncSession,
        plan_id: str,
        *,
        body: str | None = None,
        status: str | None = None,
        title: str | None = None,
        tasks: list | None = None,
        owner_edit: bool = False,
        approved_snapshot: dict | None = None,
    ) -> AgentSessionPlan | None:
        """Update an EXISTING plan by id, changing only the fields provided (the tools editing
        the active plan in place, and the owner's edit-before-approve). Writing `tasks`
        re-renders `body` from them. `owner_edit` marks the owner's own rewrite: on a plan
        already approved, what they wrote is what they approve, so it becomes the snapshot.
        `approved_snapshot` replaces the snapshot outright: the owner's auto-approve setting
        approving a rewrite. Returns None if the plan is gone."""
        values: dict[str, object] = {"updated_at": func.now()}
        if body is not None:
            values["body"] = body
        if tasks is not None:
            values["tasks"] = tasks
            values["title"] = title
            values["body"] = render_tasks_body(title, tasks)
            if owner_edit:
                values["approved_snapshot"] = case(
                    (
                        AgentSessionPlan.status.in_(("approved", "in_work")),
                        literal(approval_snapshot(title, tasks), JSONB),
                    ),
                    else_=AgentSessionPlan.approved_snapshot,
                )
        if approved_snapshot is not None:
            values["approved_snapshot"] = approved_snapshot
        if status is not None:
            values["status"] = status
        stmt = (
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(**values)
            .returning(AgentSessionPlan)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def set_status(
        self, session: AsyncSession, plan_id: str, status: str
    ) -> AgentSessionPlan | None:
        """Set a plan's status by id (jerv's in-work flip). Returns None if the plan is gone."""
        return await self.update_plan(session, plan_id, status=status)

    async def approve(
        self,
        session: AsyncSession,
        plan_id: str,
        *,
        background: bool = False,
        seen: datetime | None = None,
    ) -> AgentSessionPlan | None:
        """The owner's approve transition on a specific plan: move it to `approved` AND clear any
        stale `awaiting_owner`. jerv may have paused the draft (a not_approved plan is already
        waiting for approval), and a leftover await-owner flag would block the very first
        continuation the approve endpoint arms next — `claim_due_continuations` skips
        awaiting-owner plans — leaving an approved plan that never starts. Returns None if the
        plan is gone (the owner can't approve a plan that was never drafted). Snapshots the
        work approved, which later rewrites are checked against (`needs_reapproval`)."""
        plan = await self.get_by_id(session, plan_id)
        if plan is None:
            return None
        tasks = plan.tasks if plan.tasks is not None else tasks_from_body(plan.body)
        # With `seen`, only the write the owner looked at is approved: a rewrite that landed
        # since (even between this read and the UPDATE) matches no row, and returns None.
        stmt = (
            update(AgentSessionPlan)
            .where(
                AgentSessionPlan.plan_id == uuid.UUID(plan_id),
                AgentSessionPlan.updated_at == (seen or plan.updated_at),
            )
            .values(
                status="approved",
                awaiting_owner=False,
                approved_snapshot=approval_snapshot(plan.title, tasks),
                background=background,
                # A fresh approval is a fresh budget for the chain.
                continuations_used=0,
                chain_tokens=0,
                chain_started_at=None,
                updated_at=func.now(),
            )
            .returning(AgentSessionPlan)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def complete_step(
        self, session: AsyncSession, plan_id: str, *, note: str, heading: str | None = None
    ) -> AgentSessionPlan | None:
        """Record a finished step on a specific plan: APPEND `{heading?, note}` to the results
        scratchpad (never rewriting an earlier entry, so nothing is erased), AND deterministically
        advance the plan — tick the first unchecked `- [ ]` to `- [x]` and flip `approved` →
        `in_work`. This is the "I finished a step" signal, so progress no longer depends on jerv
        separately remembering to check the box or set the status. Read-modify-write is safe
        because turns are serialized per plan (the single-turn guard + the sweep's atomic claim).
        Records the step's elapsed `secs` on the entry when `step_started_at` was stamped (the
        continuation marks it as the step's turn began), then clears it — so the card can show the
        time spent on each step. Returns None if the plan is gone."""
        plan = await self.get_by_id(session, plan_id)
        if plan is None:
            return None
        entry: dict[str, str | int] = {"note": note[:MAX_NOTE_CHARS]}
        if heading:
            entry["heading"] = heading
        # The step's elapsed wall-clock: from when its turn began (`step_started_at`, stamped by
        # `mark_step_started`) to now. Absent when no start was stamped (e.g. a step finished in a
        # foreground turn that didn't go through the continuation) — then the entry carries no time.
        if plan.step_started_at is not None:
            secs = round((datetime.now(UTC) - plan.step_started_at).total_seconds())
            if secs >= 0:
                entry["secs"] = secs
        results = list(plan.results or [])
        if len(results) < MAX_NOTES:
            results.append(entry)
        stmt = (
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(
                results=results,
                body=tick_next_step(plan.body),
                status="in_work" if plan.status == "approved" else plan.status,
                # Consume the start stamp — the next step stamps its own, so a step that records
                # no result (or a foreground turn) never inherits a stale start.
                step_started_at=None,
                updated_at=func.now(),
            )
            .returning(AgentSessionPlan)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def append_note(
        self, session: AsyncSession, plan_id: str, *, note: str, task_id: str | None
    ) -> AgentSessionPlan | None:
        """Append a note to the plan's append-only `results`, tied to one task (`task_id`) or,
        with None, to the plan as a whole. Unlike `complete_step` it changes no status: in a
        structured plan, statuses move only through the task list. Returns None if gone."""
        plan = await self.get_by_id(session, plan_id)
        if plan is None:
            return None
        entry: dict[str, str] = {"note": note, "at": datetime.now(UTC).isoformat()}
        if task_id:
            entry["task_id"] = task_id
        stmt = (
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(results=[*(plan.results or []), entry], updated_at=func.now())
            .returning(AgentSessionPlan)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def complete_next_task(
        self, session: AsyncSession, plan_id: str, *, note: str
    ) -> AgentSessionPlan | None:
        """The structured plan's "step never checked off" safety net: close the task the plan
        is on, with the turn's answer as its note and first line as its result, so a turn that
        did the work but never updated the list cannot make the loop re-run it forever."""
        plan = await self.get_by_id(session, plan_id)
        if plan is None or not plan.tasks:
            return plan
        tasks = [dict(t) for t in plan.tasks]
        current = first_open_task(tasks)
        if current is None:
            return plan
        for st in current.get("subtasks") or []:
            if st.get("status") in _WORKABLE:
                st["status"] = "done"
                _stamp(st, st)
        if current.get("status") in _WORKABLE:
            current["status"] = "done"
            current.setdefault("result", _clip(note.strip().split("\n", 1)[0], MAX_TASK_RESULT))
            _stamp(current, current)
        results = list(plan.results or [])
        if len(results) < MAX_NOTES:
            entry = {
                "note": note[:MAX_NOTE_CHARS],
                "task_id": current["id"],
                "at": datetime.now(UTC).isoformat(),
            }
            results.append(entry)
        stmt = (
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(
                tasks=tasks,
                body=render_tasks_body(plan.title, tasks),
                results=results,
                status="in_work" if plan.status == "approved" else plan.status,
                updated_at=func.now(),
            )
            .returning(AgentSessionPlan)
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def mark_step_started(self, session: AsyncSession, plan_id: str) -> None:
        """Stamp the current step's start (DB clock) as its turn begins — the continuation calls
        this right after counting the fire, so `complete_step` can record the step's elapsed time.
        A plain overwrite: each step re-stamps, so the value always reflects the step in flight."""
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(step_started_at=func.now(), updated_at=func.now())
        )

    # --- auto-continuation bookkeeping -----------------------------------------

    async def schedule_continuation(
        self, session: AsyncSession, plan_id: str, *, delay_s: int
    ) -> None:
        """Arm a continuation on a specific plan `delay_s` from now (the owner-interruptible
        window). The due-time is computed against the DB clock so it survives a restart — the
        sweep claims it whenever it next comes due."""
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(
                continuation_due_at=func.now() + timedelta(seconds=delay_s),
                updated_at=func.now(),
            )
        )

    async def claim_due_continuations(
        self, session: AsyncSession, *, max_continuations: int = FOREGROUND_LIMITS.hops
    ) -> list[tuple[str, str]]:
        """Atomically claim every plan whose continuation is due — clearing the due-time in
        one UPDATE, so a concurrent sweep (or a `/continue` POST) can't fire the same one
        twice. Only in-work/approved, not-awaiting-owner, under-cap plans are claimed. Returns
        `(plan_id, session_id)` pairs. The used counter is bumped by `bump_continuation` when the
        turn actually runs, NOT here — so a claim that is then skipped (session busy, plan
        changed) never burns a continuation against the cap."""
        stmt = (
            update(AgentSessionPlan)
            .where(
                AgentSessionPlan.continuation_due_at.isnot(None),
                AgentSessionPlan.continuation_due_at <= func.now(),
                # `approved` (the first step, kicked off by the approve endpoint) or
                # `in_work` (jerv already executing) — not a `not_approved` draft.
                AgentSessionPlan.status.in_(("approved", "in_work")),
                AgentSessionPlan.awaiting_owner.is_(False),
                AgentSessionPlan.continuations_used
                < case(
                    (AgentSessionPlan.background, BACKGROUND_LIMITS.hops), else_=max_continuations
                ),
                AgentSessionPlan.chain_tokens
                < case(
                    (AgentSessionPlan.background, BACKGROUND_LIMITS.tokens),
                    else_=FOREGROUND_LIMITS.tokens,
                ),
                or_(
                    AgentSessionPlan.chain_started_at.is_(None),
                    AgentSessionPlan.chain_started_at
                    > func.now()
                    - case(
                        (
                            AgentSessionPlan.background,
                            literal(timedelta(seconds=BACKGROUND_LIMITS.seconds)),
                        ),
                        else_=literal(timedelta(seconds=FOREGROUND_LIMITS.seconds)),
                    ),
                ),
            )
            .values(continuation_due_at=None, updated_at=func.now())
            .returning(AgentSessionPlan.plan_id, AgentSessionPlan.session_id)
        )
        rows = (await session.execute(stmt)).all()
        return [(str(r[0]), str(r[1])) for r in rows]

    async def bump_continuation(self, session: AsyncSession, plan_id: str) -> None:
        """Count one continuation fire — called when a claimed continuation actually runs a
        turn (not at claim time), so the cap counts real runs, not skipped claims."""
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(
                continuations_used=AgentSessionPlan.continuations_used + 1,
                chain_started_at=func.coalesce(AgentSessionPlan.chain_started_at, func.now()),
                updated_at=func.now(),
            )
        )

    async def add_chain_tokens(self, session: AsyncSession, plan_id: str, tokens: int) -> None:
        """Charge a finished continuation turn's tokens to the chain's budget."""
        if tokens <= 0:
            return
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(chain_tokens=AgentSessionPlan.chain_tokens + tokens)
        )

    async def cancel_and_reset(self, session: AsyncSession, plan_id: str) -> None:
        """The owner-message reset (human-anchored): drop any pending continuation, clear
        the await-owner flag, and zero the cap counter — so the owner sending anything
        both cancels the timer and gives the loop a fresh budget."""
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(
                continuation_due_at=None,
                awaiting_owner=False,
                continuations_used=0,
                chain_tokens=0,
                chain_started_at=None,
                updated_at=func.now(),
            )
        )

    async def set_awaiting_owner(
        self, session: AsyncSession, plan_id: str, value: bool = True
    ) -> None:
        """jerv's explicit opt-out: mark the plan as awaiting the owner (suppressing the
        auto-loop) and clear any pending continuation. Clearing it (value=False) lets the
        loop resume without touching the due-time."""
        values: dict[str, object] = {"awaiting_owner": value, "updated_at": func.now()}
        if value:
            values["continuation_due_at"] = None
        await session.execute(
            update(AgentSessionPlan)
            .where(AgentSessionPlan.plan_id == uuid.UUID(plan_id))
            .values(**values)
        )
