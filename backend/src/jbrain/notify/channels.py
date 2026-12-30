"""Where each notification lands on the phone and what a tap opens.

The phone keeps one Android channel per entry in `CHANNELS`, so the owner tunes each one's
sound under App info → Notifications (docs/archive/OWNER_NOTIFICATIONS_PLAN.md, "Channels").
A subsystem may name its channel and tap target on the `Notification`; when it doesn't, the
kind's default here decides, so the older publishers need no change.
"""

import re
import uuid
from dataclasses import replace
from typing import Final

from jbrain.notify.bus import Notification

#: Loudest first.
CHANNELS: Final = (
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
    # A widget watch's push (a wake names `needs_you` on the note itself) and its dead-man word.
    "widget_alert": "reminders",
    "widget_watch": "health",
    # A widget's scheduled runs failing in a row (agent/watchlane.py `run_scheduled`).
    "widget_schedule": "health",
    "camera_motion": "camera",
    "jmolt_alert": "needs_you",
    "jmolt_status": "health",
    "jmolt_night": "health",
    "jmolt_digest": "health",
    "tavily_health": "health",
    "growbot_policies": "health",
    # A watched device leaving or coming back to the home Wi-Fi (jbrain.lanwatch.watch).
    "lan_device": "reminders",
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

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
#: The PWA screens a tap may open by name.
SCREENS: Final = frozenset({"cameras", "jmolt", "ops", "growbot"})
#: Every tap target the phone may hand the PWA's open hook. A closed list, never a URL, so no
#: stored row can carry the phone to a page.
_OPEN = re.compile(
    rf"chat:{_UUID}|task:[A-Za-z0-9-]{{1,64}}|camera:[0-9a-f]{{12}}(:{_UUID})?"
    rf"|screen:(?:{'|'.join(sorted(SCREENS))})"
)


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
        return note.open if _OPEN.fullmatch(note.open) else ""
    if _is_uuid(note.ref):
        return f"chat:{uuid.UUID(note.ref)}"
    if note.ref.startswith("task:") and _OPEN.fullmatch(note.ref):
        return note.ref
    return _SCREEN_BY_KIND.get(note.kind, "")


def chat_of(target: str) -> str | None:
    """The chat a tap target opens, if it opens one."""
    return target.removeprefix("chat:") if target.startswith("chat:") else None


def routed(note: Notification) -> Notification:
    """`note` with its channel, tap target and collapse key filled from the kind's defaults."""
    channel = note.channel if note.channel in CHANNELS else _BY_KIND.get(note.kind, "results")
    collapse = note.collapse or (note.kind if note.kind in _COLLAPSE_BY_KIND else "")
    return replace(note, channel=channel, open=open_for(note), collapse=collapse)
