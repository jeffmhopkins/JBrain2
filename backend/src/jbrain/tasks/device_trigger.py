"""Tasks fired by a watched home-network device going offline or coming back online
(`schedule_kind == "on_device"`, docs/plans/LAN_DEVICES_PLAN.md L2b).

The LAN watch (lanwatch/watch.py) already decides when a device really left (no answer for
its own wait) or came back, and keeps each stretch online in `app.lan_device_spans`. The
tasks tick reads those here: each device task's newest change since its cursor runs it once.
Because the cursor is over the stored history, a change made while the api was restarting is
still read after; the watch also wakes the tick when it records one, so a run starts within
seconds rather than at the next minute.

A change still runs a task only when:
- the box noticed it recently (`FRESH_S`): a tick that was down for an hour must not run
  "Jeff's phone left" for a departure long over;
- for "offline", the box decided it on time (`LATE_S` past the device's own wait): a box
  back from an outage closes a stretch the moment it looks, so a fresh `noticed_at` can sit
  on a departure hours old;
- the task may follow the owner's location (`place_trigger.follows_location`): whether the
  household's phones are home is location data, as a place crossing is.

There is no cooldown, unlike a place task: the cursor reads each change once, and the
device's own wait before offline is what rides out a phone on the edge of the Wi-Fi. The
owner's test is the Wi-Fi off and on a few times in a row, and every change should run.
"""

from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import structlog

from jbrain.db.session import SessionContext
from jbrain.tasks.place_trigger import follows_location
from jbrain.tasks.repo import DeviceChange, TaskRepo

log = structlog.get_logger()

FRESH_S = 15 * 60
# A few checks' worth past the wait: an online device that misses is swept for at once, so
# on a box that kept running the decision lands within a check or two of the wait.
LATE_S = 3 * 60
TRIGGER = "device"


def _clock(at: datetime, zone: ZoneInfo) -> str:
    return at.astimezone(zone).strftime("%-I:%M:%S %p")


def why(change: DeviceChange) -> str:
    """The line the run reads before its prompt: which device, which way, and when, locally."""
    task = change.task
    try:
        zone = ZoneInfo(task.timezone)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        zone = ZoneInfo("UTC")
    # The owner names the device, but a name is still capped and quoted before a model reads it.
    name = " ".join(change.device_name.split())[:60] or "a device"
    noticed = _clock(change.noticed_at, zone)
    seen = _clock(change.last_seen_at, zone)
    if task.device_transition == "online":
        did = f"came back online on the home Wi-Fi. The box noticed at {noticed}"
    else:
        did = f"went offline from the home Wi-Fi. The box noticed at {noticed}"
    return (
        f'This run started because the watched device "{name}" {did}; it was last seen at'
        f" {seen}. That is what set it off; do what the task below asks."
    )


def fires(change: DeviceChange, *, now: datetime) -> bool:
    task = change.task
    if not follows_location(task):
        log.info("task.device_not_allowed", task_id=task.id)
        return False
    if (now - change.noticed_at).total_seconds() > FRESH_S:
        log.info("task.device_stale", task_id=task.id)
        return False
    if task.device_transition == "offline":
        lag = (change.noticed_at - change.last_seen_at).total_seconds()
        if lag > change.offline_after_s + LATE_S:
            log.info("task.device_decided_late", task_id=task.id, lag_s=int(lag))
            return False
    return True


async def due_changes(
    repo: TaskRepo, owner_ctx: SessionContext, *, now: datetime
) -> list[DeviceChange]:
    """The device changes that run a task this tick. A read change is spent either way;
    `fires` logs each it lets go."""
    return [c for c in await repo.claim_device_changes(owner_ctx) if fires(c, now=now)]
