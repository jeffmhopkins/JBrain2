"""Is this TV free to show a notice? The rule, kept apart from the library so it is
testable.

The owner, 2026-10-14: *"it would always have to be idle. Or ambient or whatever"*, and
a TV that is off may be turned on. So a TV is `idle` (cast over it), `standby` (wake it,
cast), `busy` (never covered, paused included: paused still means somebody is in the
room) or `unknown`, which is refused like `busy` — a probe that cannot tell must not
guess.

Every reading also lands in a per-TV history, because the open question this spike
exists to answer (docs/mocks/jpanel-cast/README.md) is what a TV reports in each real
state, above all whether an app opened with the remote shows up at all. The owner
changes the TVs' states at leisure; the timeline is read back afterwards.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from typing import Any

#: The Cast "Backdrop" (ambient / idle screen) app. Anything else running is an app.
BACKDROP_APP_ID = "E8C28D3C"
IDLE_APP_IDS = frozenset({BACKDROP_APP_ID})
#: Media states that mean somebody is watching; IDLE and UNKNOWN do not.
ACTIVE_PLAYER_STATES = frozenset({"PLAYING", "PAUSED", "BUFFERING"})

#: What a remote may ask of our own cast's player (tvs.Fleet.control).
CONTROL_OPS = frozenset(
    {"play", "pause", "seek", "jump", "mute", "unmute", "loop", "unloop"}
)

HISTORY_LEN = 400
#: A test card's bounds, enforced where the request lands: the LAN control port is not
#: behind the api's validation, and the card's unauthenticated URL lives this long.
MIN_TEST_S, MAX_TEST_S = 5, 120
#: A notice may stay up longer than a test card: the mock's default is 30 s.
MAX_NOTICE_S = 300
#: A clip plays as long as it runs, up to half an hour (K3).
MAX_MEDIA_S = 1800
#: A YouTube video plays in the TV's own YouTube app, live streams included, so it has
#: no length the box knows. This is only the ceiling on when the box quits it (if it is
#: still our video on the screen): a launch's coverage runs for hours.
MAX_YOUTUBE_S = 12 * 3600
#: A clip set to loop plays until it is stopped: bounded like a YouTube video, so a
#: forgotten song never holds a TV for days, and its file stays on offer that long.
MAX_LOOP_S = 12 * 3600
#: A camera's live picture has no end of its own: "until I stop" is bounded here, so a
#: forgotten porch never holds a TV all night (LAN_CAMERAS_PLAN.md W3d).
MAX_LIVE_S = 2 * 3600

#: pychromecast's cast_type for a device with a screen. "audio" is a speaker, and
#: "group" a speaker group, which can look idle while a member is busy: neither is ever
#: tracked.
DISPLAY_CAST_TYPE = "cast"


def is_display(cast_type: str | None) -> bool:
    return cast_type == DISPLAY_CAST_TYPE


def clamp_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_TEST_S, seconds))


def clamp_notice_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_NOTICE_S, seconds))


def clamp_media_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_MEDIA_S, seconds))


def clamp_youtube_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_YOUTUBE_S, seconds))


def clamp_loop_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_LOOP_S, seconds))


def clamp_live_seconds(seconds: int) -> int:
    return max(MIN_TEST_S, min(MAX_LIVE_S, seconds))


@dataclass(frozen=True)
class Reading:
    """What one TV said, flattened from the receiver and media status messages."""

    connected: bool = False
    app_id: str | None = None
    display_name: str | None = None
    status_text: str | None = None
    is_stand_by: bool | None = None
    is_active_input: bool | None = None
    volume_level: float | None = None
    volume_muted: bool | None = None
    #: "fixed" on a set whose volume only its own remote moves: a cast can't change it.
    volume_control: str | None = None
    player_state: str | None = None
    media_title: str | None = None
    #: Where the media in our app is (seconds, as of the read) and how long it runs
    #: (None for a still, a live stream, or anything that doesn't say), and what it
    #: lets a remote do.
    media_position: float | None = None
    media_duration: float | None = None
    can_pause: bool = False
    can_seek: bool = False
    has_status: bool = False
    #: The receiver's own stream type ("LIVE", "BUFFERED" or "UNKNOWN"), kept so a
    #: history says what a set reported; `live` is what the box concluded (tvs.live_of).
    stream_type: str | None = None
    #: A live stream, and the stretch of it the remote offers (media time, as of the
    #: read): `live_end` is where live is now, `live_start` how far back it rewinds.
    live: bool = False
    live_start: float | None = None
    live_end: float | None = None
    #: Our YouTube video is set to start over each time it ends (tvs.Fleet.control), and
    #: whether what the box has up could be: a YouTube video of ours, not a live stream.
    looping: bool = False
    can_loop: bool = False


def verdict(r: Reading) -> tuple[str, str]:
    """`(state, why)`. `why` is said in the owner's words, for the PWA row."""
    if not r.connected or not r.has_status:
        return "unknown", "not connected" if not r.connected else "no status yet"
    # An open app is checked before standby: measured 2026-10-15, the house's Philips
    # sets report is_stand_by while lit, Netflix included, so standby alone would cast
    # over a show. A stale app on a TV that is really off is refused, the safe miss.
    if r.player_state in ACTIVE_PLAYER_STATES:
        what = r.display_name or r.media_title or "something"
        return "busy", f"{what} · {r.player_state.lower()}"
    if r.app_id is not None and r.app_id not in IDLE_APP_IDS:
        return "busy", f"{r.display_name or r.app_id} open"
    # Before the input check: a TV that is really off reads standby with its input
    # inactive (measured on all three Philips), so the other order never wakes one.
    if r.is_stand_by is True:
        return "standby", "off"
    # An external input (a console, a cable box) leaves the cast receiver idle; the TV
    # says so only when it reports CEC, and None means it does not.
    if r.is_active_input is False:
        return "busy", "on another input"
    return "idle", r.display_name or "nothing open"


def castable(state: str) -> bool:
    return state in ("idle", "standby")


class Refused(Exception):
    """A cast the gate turned down; `state` and `why` are the verdict that refused
    it."""

    def __init__(self, state: str, why: str):
        super().__init__(f"{state}: {why}")
        self.state, self.why = state, why


@dataclass
class History:
    """A bounded timeline of distinct readings and events, thread-safe: pychromecast
    calls its listeners on its own socket threads while the HTTP server reads."""

    entries: deque[dict[str, Any]] = field(
        default_factory=lambda: deque(maxlen=HISTORY_LEN)
    )
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _last: Reading | None = None

    def record(self, r: Reading, now: float | None = None) -> bool:
        """Append `r` if it differs from the last reading; True when it did."""
        with self._lock:
            if r == self._last:
                return False
            self._last = r
            state, why = verdict(r)
            self.entries.append(
                {
                    "at": now if now is not None else time.time(),
                    "kind": "status",
                    "state": state,
                    "why": why,
                    **asdict(r),
                }
            )
            return True

    def note(self, event: str, now: float | None = None, **detail: Any) -> None:
        with self._lock:
            self.entries.append(
                {
                    "at": now if now is not None else time.time(),
                    "kind": "event",
                    "event": event,
                    **detail,
                }
            )

    def since(self, at: float = 0.0) -> list[dict[str, Any]]:
        with self._lock:
            return [e for e in self.entries if e["at"] > at]
