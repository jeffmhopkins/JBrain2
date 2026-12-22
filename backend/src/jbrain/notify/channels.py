"""Where each notification lands on the phone and what a tap opens.

The phone keeps one Android channel per entry in `CHANNELS`, so the owner tunes each one's
sound under App info → Notifications (docs/plans/OWNER_NOTIFICATIONS_PLAN.md, "Channels").
A subsystem may name its channel and tap target on the `Notification`; when it doesn't, the
kind's default here decides, so the older publishers need no change.
"""

import re
import uuid
from dataclasses import replace
from typing import Final

from jbrain.notify.bus import Notification

#: Loudest first. `alarms` is the phone's own alarm system (N3); the box never rings it.
CHANNELS: Final = (
    "alarms",
    "needs_you",
    "camera",
    "replies",
    "reminders",
    "results",
    "health",
)

_BY_KIND: Final[dict[str, str]] = {
    "reply": "replies",
    "needs_you": "needs_you",
    "reminder": "reminders",
    "camera_motion": "camera",
    "jmolt_alert": "needs_you",
    "jmolt_status": "health",
    "jmolt_night": "health",
    "jmolt_digest": "health",
    "tavily_health": "health",
    "growbot_policies": "health",
}

# A health notice that only says the latest state replaces the one before it.
_COLLAPSE_BY_KIND: Final = frozenset({"tavily_health", "growbot_policies", "jmolt_status"})

_SCREEN_BY_KIND: Final[dict[str, str]] = {
    "camera_motion": "screen:cameras",
    "jmolt_alert": "screen:jmolt",
    "jmolt_status": "screen:jmolt",
    "jmolt_night": "screen:jmolt",
    "jmolt_digest": "screen:jmolt",
    "tavily_health": "screen:ops",
    "growbot_policies": "screen:growbot",
}

#: `<screen>` or `<screen>:<id>`: what the phone hands the PWA's open hook, never a URL.
_OPEN = re.compile(r"^[a-z_]{1,24}(:[A-Za-z0-9_.:-]{1,128})?$")


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def open_for(note: Notification) -> str:
    """The tap target. A bare session id in `ref` (what the chat-bound kinds carry) opens that
    chat; `task:<id>` opens the task; otherwise the kind's screen, else the front page ("")."""
    if note.open:
        return note.open if _OPEN.match(note.open) else ""
    if _is_uuid(note.ref):
        return f"chat:{note.ref}"
    if note.ref.startswith("task:") and _OPEN.match(note.ref):
        return note.ref
    return _SCREEN_BY_KIND.get(note.kind, "")


def routed(note: Notification) -> Notification:
    """`note` with its channel, tap target and collapse key filled from the kind's defaults."""
    channel = note.channel if note.channel in CHANNELS else _BY_KIND.get(note.kind, "results")
    collapse = note.collapse or (note.kind if note.kind in _COLLAPSE_BY_KIND else "")
    return replace(note, channel=channel, open=open_for(note), collapse=collapse)
