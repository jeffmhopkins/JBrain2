"""Tasks fired by arriving at or leaving a saved place (`schedule_kind == "on_place"`).

The owner, 2026-12-27: "a push notification that says Jeff arrived home … every time it
recognized that I am the home location", and "when I arrive home have a agent cast to a
television saying 'Dad's home'". The fix ingest already decides when a phone really crossed a
fence (locations/geofence.py: two confirming fixes in, clear of a 50 m buffer out) and records
each crossing as a `location.geofence_transition` event. The tasks tick reads those here: each
place task's newest crossing since its cursor, by one of the owner's OWN devices, runs it once.

A crossing still runs a task only when:
- the fix behind it is fresh (`FRESH_S`): a phone that uploads a backlog, or a box back from
  an outage, must not announce "Dad's home" for an arrival hours ago;
- the task did not just run (`COOLDOWN_S`): two of the owner's devices crossing together, or a
  quick in-out-in at the door, fire it once;
- the task may follow the owner's location at all: a Jerv task with its "My location history"
  group on (tasks/allowances.py LOCATION_GROUP, the owner's standing approval), or a Brain task
  whose scopes hold `location`. Anything else reads the crossing and lets it go.
"""

from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from jbrain.db.session import SessionContext
from jbrain.tasks.allowances import LOCATION_GROUP
from jbrain.tasks.repo import Crossing, TaskInfo, TaskRepo

log = structlog.get_logger()

FRESH_S = 15 * 60
COOLDOWN_S = 10 * 60
TRIGGER = "place"

OwnerSubjects = Callable[[SessionContext], Awaitable[Sequence[str]]]


def follows_location(task: TaskInfo) -> bool:
    if task.agent == "jerv":
        return LOCATION_GROUP in task.allowances.tools_on
    return "location" in task.domain_scopes


def why(crossing: Crossing) -> str:
    """The line the run reads before its prompt: what happened, where, and when, locally."""
    task = crossing.task
    try:
        zone = ZoneInfo(task.timezone)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        zone = ZoneInfo("UTC")
    at = crossing.at.astimezone(zone).strftime("%-I:%M %p")
    did = "arrived at" if task.place_transition == "enter" else "left"
    who = "the owner" if crossing.tile_name is None else f'the owner\'s Tile "{crossing.tile_name}"'
    return (
        f"This run started because {who} {did} {crossing.place_name} at {at}. That is"
        " what set it off; do what the task below asks."
    )


def fires(crossing: Crossing, *, now: datetime) -> bool:
    task = crossing.task
    if not follows_location(task):
        log.info("task.place_not_allowed", task_id=task.id)
        return False
    if (now - crossing.at).total_seconds() > FRESH_S:
        log.info("task.place_stale", task_id=task.id)
        return False
    last = task.last_run_at
    return last is None or (now - last).total_seconds() > COOLDOWN_S


async def due_crossings(
    repo: TaskRepo, owner_ctx: SessionContext, subjects: OwnerSubjects, *, now: datetime
) -> list[Crossing]:
    """The crossings that run a task this tick. The owner's devices are read once a tick; a
    failure to read them reads no phone crossing, so those cursors stay where they were. A
    task about a Tile needs no device and is read either way."""
    try:
        mine = list(await subjects(owner_ctx))
    except Exception as exc:  # noqa: BLE001 - a lookup blip only delays a place task a tick
        log.warning("task.place_subjects_failed", error=repr(exc))
        mine = []
    return [c for c in await repo.claim_crossings(owner_ctx, subjects=mine) if fires(c, now=now)]
