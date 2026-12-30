"""The house's Cast TVs: found by mDNS, each held on an open connection, every status
logged.

The one module that imports pychromecast. Holding a connection per TV (rather than
asking on demand) is what makes the timeline possible: a TV pushes a receiver status
whenever its app, standby or input changes, and a media status whenever playback does,
so the history records the owner's experiments as they happen instead of whenever
somebody next asks.

A cast — the test card, or a notice's frame — plays one still image on the Default
Media Receiver (no registered app, no HTTPS origin) and quits it after a while, but only
if that same cast is still what the TV is showing, so a child who picked up the remote
mid-notice is never interrupted by the quit. A YouTube video is the one cast that is
not ours to serve: the TV's own YouTube app plays it (live streams included), started
through YouTube's lounge API, and the same "only if it is still ours" rule holds for
its quit.
"""

from __future__ import annotations

import importlib
import socket
import threading
import time
import uuid as uuidlib
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import pychromecast
import zeroconf
from pychromecast.config import APP_MEDIA_RECEIVER, APP_YOUTUBE
from pychromecast.controllers.media import MediaStatus, MediaStatusListener
from pychromecast.controllers.receiver import CastStatus, CastStatusListener
from pychromecast.controllers.youtube import YOUTUBE_NAMESPACE, YouTubeController
from pychromecast.dial import get_cast_type
from pychromecast.error import PyChromecastError, RequestTimeout
from pychromecast.response_handler import WaitResponse
from pychromecast.discovery import CastBrowser, SimpleCastListener
from pychromecast.socket_client import (
    CONNECTION_STATUS_CONNECTED,
    ConnectionStatus,
    ConnectionStatusListener,
)

import gate
import live

# casttube pairs with the TV's YouTube app under this name, and the TV shows it as who is
# casting: "Python" unless told otherwise. Its lounge binding sends the dict as is. By
# module path: the package exports a class of the same name over it.
importlib.import_module("casttube.YouTubeSession").BIND_DATA["name"] = "JBrain"

TEST_TITLE = "jbrain cast test"
#: How often a YouTube cast is looked at, so a video that ended is quit then rather
#: than holding the TV busy until its ceiling; and how long after the launch before the
#: first look, for a TV still waking and buffering.
YOUTUBE_POLL_S = 30
YOUTUBE_GRACE_S = 90
#: A video set to loop is looked at this often, and from this soon after the launch: a
#: two-minute song must start over in seconds, not sit on YouTube's end screen for a
#: minute. Seeked back to the start this far ahead of its end, so the end screen and
#: autoplay never come up; one that ends anyway is started again.
YOUTUBE_LOOP_POLL_S = 3
YOUTUBE_LOOP_GRACE_S = 45
YOUTUBE_LOOP_LEAD_S = 1.0
#: Hand-overs in a row that never get it playing again before the loop gives up and the
#: video is quit as ended: each holds the TV's lock through a launch.
YOUTUBE_LOOP_TRIES = 3
#: How long the YouTube app may take to open, from off included.
YOUTUBE_LAUNCH_S = 45
#: How long the Default Media Receiver may take to open, from off included.
RECEIVER_LAUNCH_S = 20
#: Measured 2026-12-29 on the Parents set, lit though it read standby: the receiver
#: opened 30 s after the launch, past its 20 s. The launch failed, the box closed the
#: receiver when it came up empty, and the second press played. A launch that times out
#: has still been asked for, so the box waits this much longer for the app to come up,
#: without asking again: nothing is sent to it until it has, so a slow start never plays
#: twice.
LAUNCH_LATE_S = 30.0
#: An app the TV says is open may not yet list what it speaks. Measured 2026-12-22 on
#: the Parents set, waking from off: the Default Media Receiver and YouTube were each
#: reported up first with only the Cast framework's namespaces. pychromecast sent the
#: load at once, failed on the missing namespace, and the TV closed the app half a
#: second after it opened: the first cast failed and the second, to a warm app, worked.
#: So the box waits this long for the app's own namespace before sending anything.
APP_READY_S = 10.0
APP_READY_POLL_S = 0.25
#: Measured 2026-12-25 on the Parents set, lit at its home screen though it read standby:
#: YouTube was reported up 2 s after the launch, then the screen went dark and back to the
#: home screen 2 s later, with nothing sent to the app yet and nothing else opened. The
#: cast waited out its 10 s on an app that was gone, so the first cast failed and the
#: second worked. An app the box saw open that closes while it waits, with nothing else up
#: in its place, is launched again this many times.
APP_RELAUNCHES = 1
#: Measured 2026-12-25 19:31 on the Parents set, lit at its home screen though it read
#: standby: a clip loaded, buffered, played for a second, and the TV closed the receiver
#: 2 s after the load, back to its home screen. The cast had already answered "up", the
#: TV had seen it open so nothing resent it, and the second cast a minute later played.
#: So a cast answers only once its own media has stayed up this long, sends itself again
#: once if the TV closes it first (a YouTube cast only says so), and says it is still
#: loading if neither happens.
CONFIRM_STEADY_S = 4.0
CONFIRM_S = 15.0
CONFIRM_POLL_S = 0.25
MEDIA_NAMESPACE = "urn:x-cast:com.google.cast.media"
#: YouTube takes no upload longer than 12 hours, so a place past that is a live
#: stream's whatever the receiver calls it. Measured 2026-12-25 on the Big TV, a 24/7
#: stream in the YouTube app: it reported its place 353 h in and a duration fixed at
#: load, exactly an hour past where it started, that never moved while it played. That
#: duration is no live edge (an hour later the place would pass it), so the edge is
#: kept by the box instead: where the stream was first seen, run on at real time.
LIVE_TELL_S = 12 * 3600
#: How far back a live stream is offered for rewinding: the receiver doesn't say its
#: own window (pychromecast drops liveSeekableRange), and YouTube's DVR keeps at least
#: this much of the streams that allow seeking at all.
LIVE_WINDOW_S = 3600
#: The rest of that measurement: the duration was set at load exactly this far past the
#: first place, which tells a live stream younger than 12 h (`_looks_live`); a place under
#: a minute is a video's start, never a stream's.
YOUTUBE_LIVE_LOOKAHEAD_S = 3600.0
LIVE_TELL_MIN_S = 60.0
#: A place this far past its own duration is a live stream outrunning a duration fixed at
#: load; a video's place never passes its end by more than a status's rounding.
LIVE_PAST_END_S = 30.0
#: When a frame or clip that never loaded is sent again. Measured 2026-12-22: a cast
#: that woke a Philips set from off lost its connection as the receiver opened, and the
#: media never arrived; the receiver then sat open with nothing in it, reading busy,
#: and refused every cast until somebody used the remote. A load that worked read
#: BUFFERING within 3 s of the cast, from off included.
RESEND_AFTER_S = 12
#: A cast first asks the TV for its status, and the TV has this long to answer. A TV
#: left sitting on can hold a connection that is dead with neither end knowing yet
#: (pychromecast's heartbeat notices after 20 s): a cast written into it is lost with
#: no error, nothing shows, and the next try, after the reconnect, works.
ANSWER_S = 3.0
#: How long a cast waits for a TV's connection to come back (one it found dead, or one
#: the box was already redoing) before the gate reads the TV as unknown and refuses.
RECONNECT_WAIT_S = 12.0
RECONNECT_POLL_S = 0.5
#: How long a cast waits on another cast to the same TV still launching.
LOCK_WAIT_S = 10.0
#: A connection seen dropping this recently may still come back while a cast waits.
LOST_RECENT_S = 60.0
#: How long after its resend a live cast still showing nothing is given up on.
LIVE_GIVE_UP_S = 30
#: How long a cast sent but not yet seen up still reads as on the screen: past its
#: resend and a live cast's give-up, after which the box itself has stopped waiting.
LOADING_GRACE_S = RESEND_AFTER_S + LIVE_GIVE_UP_S + 5
#: How long the TV has to confirm a volume change, or a play, pause or seek.
VOLUME_ANSWER_S = 5.0
CONTROL_ANSWER_S = 8.0
#: Our own frames and clips recently cast to a TV: media in the receiver that is none
#: of these is somebody else's.
OURS_KEPT = 8


class ControlRefused(Exception):
    """The player answered a remote's command with an error rather than doing it."""


#: How a receiver says no to a media command: an answer, so pychromecast's own wait
#: reads it as done.
_REFUSALS = frozenset(
    {
        "INVALID_PLAYER_STATE",
        "INVALID_REQUEST",
        "ERROR",
        "LOAD_FAILED",
        "LOAD_CANCELLED",
    }
)


def _media_command(mc: Any, command: dict[str, Any]) -> None:
    """One command on the media channel, waited on, an error answer raised."""
    waiter = WaitResponse(CONTROL_ANSWER_S, str(command["type"]))
    mc._send_command(command, waiter.callback)  # noqa: SLF001 - its seek always resumes
    waiter.wait_response()
    if (waiter.response or {}).get("type") in _REFUSALS:
        raise ControlRefused(command["type"])


class AppNotReady(Exception):
    """The app opened but never said it speaks what the cast needs."""


@dataclass
class Tv:
    cc: pychromecast.Chromecast
    history: gate.History = field(default_factory=gate.History)
    connected: bool = False
    found_at: float = field(default_factory=time.time)
    last_test_at: float | None = None
    #: The cast this box last put up, the content it played (a frame or clip URL, or a
    #: YouTube video id) and the app that plays it, until it is quit or taken down: the
    #: only one a quit may end.
    casting: tuple[str, str, str] | None = None
    #: The cast set to start over each time it ends, by its cast id: never carried to the
    #: next cast, which starts as it was asked.
    loop: str | None = None
    #: The clip cast that may loop, by its cast id: one cast with `loop`, whose file is on
    #: offer until it is stopped. Any other clip's file goes when its play ends.
    loopable: str | None = None
    #: Held from the gate's check to the cast being up, and over a quit: a YouTube
    #: launch takes seconds, and a second cast must not slip in while it does.
    lock: threading.RLock = field(default_factory=threading.RLock)
    #: What this box recently cast here, and whether anybody else's media has shown up
    #: in the receiver since our last cast: a receiver with foreign media is never ours
    #: to resend over or close, even in the moment its status reads empty between loads.
    ours: deque[str] = field(default_factory=lambda: deque(maxlen=OURS_KEPT))
    foreign: bool = False
    #: The last cast the TV was seen to open (its app up, or its media in it), and the
    #: ones recently taken down: none is ever resent as lost.
    opened: str | None = None
    stopped: deque[str] = field(default_factory=lambda: deque(maxlen=OURS_KEPT))
    #: The last cast whose own media the TV was seen playing, and when the box last
    #: handed one over: until it is seen, a cast loading still reads as up, a while.
    shown: str | None = None
    cast_at: float = 0.0
    #: When the connection was last seen to drop: a cast waits for a reconnect only
    #: while one may still come, not on a TV gone for hours.
    #: A TV just found counts as a fresh drop: its first connection may still come.
    lost_at: float | None = field(default_factory=time.monotonic)
    #: Where a live stream's live edge was last pinned: the content, its media time
    #: there, and the monotonic clock then (`live_of`).
    live_mark: tuple[str, float, float] | None = None
    #: The content whose first sight `_looks_live` has already judged.
    live_judged: str | None = None
    #: `reading` runs on listener and request threads at once, and judging a first sight
    #: is a read then a write.
    live_lock: threading.Lock = field(default_factory=threading.Lock)


def local_address_for(host: str) -> str:
    """The box's own address on the route to `host`: what a TV must fetch the card from.
    A UDP connect sends nothing; it only asks the kernel to pick the route."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((host, 8009))
        return s.getsockname()[0]


class _Listen(CastStatusListener, MediaStatusListener, ConnectionStatusListener):
    def __init__(self, on_change: Callable[[], object], tv: Tv):
        self._on_change, self._tv = on_change, tv

    def new_cast_status(self, status: CastStatus) -> None:
        casting = self._tv.casting
        if casting is not None and status.app_id == casting[2]:
            self._tv.opened = casting[0]
        self._on_change()

    def new_media_status(self, status: MediaStatus) -> None:
        if status.content_id and status.content_id not in self._tv.ours:
            self._tv.foreign = True
        casting = self._tv.casting
        if casting is not None and status.content_id == casting[1]:
            self._tv.opened = casting[0]
            self._tv.shown = casting[0]
        self._on_change()

    def load_media_failed(self, queue_item_id: int, error_code: int) -> None:
        self._tv.history.note("load_failed", error_code=error_code)

    def new_connection_status(self, status: ConnectionStatus) -> None:
        was = self._tv.connected
        self._tv.connected = status.status == CONNECTION_STATUS_CONNECTED
        # Only a live connection going down: pychromecast's endless retries on a TV
        # gone for hours each report a failure, and must not read as a fresh drop.
        if was and not self._tv.connected:
            self._tv.lost_at = time.monotonic()
        self._tv.history.note("connection", status=status.status)
        self._on_change()


def _looks_live(tv: Tv, media: Any, position: float, content: str, app: str | None) -> bool:
    # The TV's own last place, not pychromecast's run-on one: a status left at PLAYING
    # by a dropped connection runs on past any video's end.
    told = getattr(media, "current_time", None)
    told = position if told is None else told
    if getattr(media, "stream_type", None) == "LIVE" or told >= LIVE_TELL_S:
        return True
    duration = getattr(media, "duration", None)
    if not duration:
        return False
    if told > duration + LIVE_PAST_END_S:
        return True
    # The YouTube app's own tell, on a stream too young for the 12 h one: its first place
    # with a duration sits exactly the lookahead short of it. Only at the first sight of
    # a video with a duration, since a video watched through passes that point once.
    first = getattr(tv, "live_judged", None) != content
    tv.live_judged = content
    return bool(
        first
        and app == APP_YOUTUBE
        and position >= LIVE_TELL_MIN_S
        and abs(duration - position - YOUTUBE_LIVE_LOOKAHEAD_S) < 0.5
    )


def live_of(
    tv: Tv,
    media: Any,
    position: float | None,
    app: str | None = None,
    now: float | None = None,
) -> tuple[bool, float | None, float | None]:
    """`(live, live_start, live_end)` for what the TV is playing. The edge is pinned
    where the stream was first seen, since YouTube starts a live cast at live, and runs
    on from there at real time, paused or not; a place past it moves the pin up to it.
    Only the YouTube app is offered a rewind: a camera's HLS keeps seconds, not an hour."""
    if position is None:
        return False, None, None
    lock = getattr(tv, "live_lock", None)
    if lock is None:
        return _live_of(tv, media, position, app, now)
    with lock:
        return _live_of(tv, media, position, app, now)


def _live_of(
    tv: Tv, media: Any, position: float, app: str | None, now: float | None
) -> tuple[bool, float | None, float | None]:
    at = time.monotonic() if now is None else now
    content = str(getattr(media, "content_id", None) or "")
    mark = getattr(tv, "live_mark", None)
    edge = mark[1] + (at - mark[2]) if mark and mark[0] == content else None
    # Far below any live window: the same id restarted from its own start (a stream
    # that ended and became a video), so it is judged afresh.
    if edge is not None and position < edge - LIVE_TELL_S:
        tv.live_mark = edge = None
        tv.live_judged = None
    if edge is None and not _looks_live(tv, media, position, content, app):
        return False, None, None
    if edge is None or position > edge:
        tv.live_mark = (content, position, at)
        edge = position
    window = LIVE_WINDOW_S if app == APP_YOUTUBE else 0.0
    return True, max(0.0, edge - window), edge


def reading(tv: Tv) -> gate.Reading:
    cc = tv.cc
    st = cc.status
    media = cc.media_controller.status
    position = (
        media.adjusted_current_time if st and st.app_id and media.player_state else None
    )
    live, live_start, live_end = live_of(tv, media, position, st.app_id if st else None)
    return gate.Reading(
        connected=tv.connected,
        has_status=st is not None,
        app_id=st.app_id if st else None,
        display_name=st.display_name if st else None,
        status_text=st.status_text if st else None,
        is_stand_by=st.is_stand_by if st else None,
        is_active_input=st.is_active_input if st else None,
        volume_level=st.volume_level if st else None,
        volume_muted=st.volume_muted if st else None,
        volume_control=st.volume_control_type if st else None,
        # The media controller keeps its last status after the app that sent it has
        # gone, so it only counts while the receiver still runs an app that could own
        # it.
        player_state=media.player_state
        if st and st.app_id and media.player_state
        else None,
        media_title=media.title if st and st.app_id else None,
        media_position=position,
        media_duration=media.duration if st and st.app_id else None,
        can_pause=bool(st and st.app_id and media.supports_pause),
        can_seek=bool(st and st.app_id and media.supports_seek),
        stream_type=getattr(media, "stream_type", None) if st and st.app_id else None,
        live=live,
        live_start=live_start,
        live_end=live_end,
        looping=tv.loop is not None
        and tv.casting is not None
        and tv.loop == tv.casting[0],
        can_loop=not live
        and tv.casting is not None
        and st is not None
        and (
            (tv.casting[2] == APP_YOUTUBE and st.app_id == APP_YOUTUBE)
            or (tv.loopable == tv.casting[0] and st.app_id == APP_MEDIA_RECEIVER)
        ),
    )


def _player(tv: Tv) -> dict[str, Any]:
    r = reading(tv)
    return {
        "state": r.player_state,
        "position": r.media_position,
        "duration": r.media_duration,
        "can_pause": r.can_pause,
        "can_seek": r.can_seek,
        "muted": r.volume_muted,
        "live": r.live,
        "live_start": r.live_start,
        "live_end": r.live_end,
        "loop": r.looping,
        "can_loop": r.can_loop,
    }


class Fleet:
    def __init__(self) -> None:
        self._tvs: dict[str, Tv] = {}
        self._ignored: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._zconf: zeroconf.Zeroconf | None = None
        self._browser: CastBrowser | None = None
        #: Told each live cast's id once its run is over, however it ended, so the
        #: server can end its unauthenticated stream with it (server.serve sets it).
        self.on_live_end: Callable[[str], None] | None = None
        #: Told a looping clip's cast id once its run is over, so its file (up to 2 GB,
        #: on offer for 12 h) goes with it, not at its ceiling.
        self.on_clip_end: Callable[[str], None] | None = None

    def start(self) -> None:
        self._zconf = zeroconf.Zeroconf()
        self._browser = CastBrowser(
            SimpleCastListener(add_callback=self._spawn, update_callback=self._spawn),
            self._zconf,
        )
        self._browser.start_discovery()

    def _spawn(self, uuid: uuidlib.UUID, service: str) -> None:
        # Off the zeroconf thread: _found may ask the device over HTTP, and a slow TV
        # must not hold up the discovery of the next one.
        threading.Thread(
            target=self._found, args=(uuid, service), daemon=True, name="cast-found"
        ).start()

    def _found(self, uuid: uuidlib.UUID, _service: str) -> None:
        key = str(uuid)
        with self._lock:
            if key in self._tvs or key in self._ignored or self._browser is None:
                return
            info = self._browser.devices.get(uuid)
        if info is None:
            return
        # Discovery leaves cast_type empty for a model it does not know, which is most
        # Android TVs; the device's own info endpoint says. Outside the lock: it is
        # HTTP.
        if not info.cast_type:
            info = get_cast_type(info, self._zconf)
        # Screens only. A speaker group especially: it can read idle while a TV in it is
        # busy, and a card cast to the group would land on that TV.
        if not gate.is_display(info.cast_type):
            with self._lock:
                self._ignored[key] = {
                    "id": key,
                    "name": info.friendly_name,
                    "model": info.model_name,
                    "cast_type": info.cast_type,
                }
            return
        cc = pychromecast.get_chromecast_from_cast_info(info, self._zconf)
        tv = Tv(cc=cc)
        with self._lock:
            if key in self._tvs:
                return
            self._tvs[key] = tv
        listen = _Listen(lambda: tv.history.record(reading(tv)), tv)
        cc.socket_client.receiver_controller.register_status_listener(listen)
        cc.media_controller.register_status_listener(listen)
        cc.socket_client.register_connection_listener(listen)
        tv.history.note("found", host=info.host, model=info.model_name)
        cc.start()

    def ignored(self) -> list[dict[str, Any]]:
        """Cast devices that are not screens (speakers, groups), listed so a missing TV
        can be told from one the box saw and set aside."""
        with self._lock:
            items = list(self._ignored.values())
        return sorted(items, key=lambda d: str(d["name"] or "").lower())

    def _get(self, key: str) -> Tv:
        with self._lock:
            tv = self._tvs.get(key)
        if tv is None:
            raise KeyError(key)
        return tv

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._tvs.items())
        out = []
        for key, tv in items:
            info = tv.cc.cast_info
            r = reading(tv)
            state, why = gate.verdict(r)
            out.append(
                {
                    "id": key,
                    "name": info.friendly_name,
                    "model": info.model_name,
                    "manufacturer": info.manufacturer,
                    "cast_type": info.cast_type,
                    "host": info.host,
                    "state": state,
                    "why": why,
                    "castable": gate.castable(state),
                    "reading": asdict(r),
                    "found_at": tv.found_at,
                    "last_test_at": tv.last_test_at,
                    "on_screen": self._on_screen(tv),
                }
            )
        return sorted(out, key=lambda t: str(t["name"] or "").lower())

    def history(self, key: str, since: float = 0.0) -> list[dict[str, Any]]:
        return self._get(key).history.since(since)

    def host_of(self, key: str) -> str:
        return self._get(key).cc.cast_info.host

    def test(self, key: str, url: str, seconds: int) -> dict[str, Any]:
        """Re-check the gate NOW, cast the card, and quit after `seconds` if it is
        still ours. Raises KeyError for an unknown TV and gate.Refused when the gate
        says no."""
        tv = self._get(key)
        tv.last_test_at = time.time()

        def start() -> None:
            self._open_app(tv, APP_MEDIA_RECEIVER, MEDIA_NAMESPACE, RECEIVER_LAUNCH_S)
            tv.cc.media_controller.play_media(url, "image/png", title=TEST_TITLE)

        seconds = gate.clamp_seconds(seconds)
        out = self._play(tv, seconds, "test", start, url, APP_MEDIA_RECEIVER)
        out.pop("cast_id")
        return {"id": key, **out}

    def cast(
        self,
        key: str,
        url: str,
        seconds: int,
        title: str,
        mime: str = "image/png",
        long: bool = False,
        replace: bool | str = False,
        loop: bool = False,
    ) -> dict[str, Any]:
        """A notice: the same gate, cast and quit as a test, under the notice's title.
        `long` is a clip, which may run as long as it plays (K3). `replace` lets it take the
        place of the box's own cast still on the screen (or, given a cast id, only of that
        one), and nothing else. A clip with `loop` starts over each time it ends, until it
        is stopped or `seconds` run out. `cast_id` names it for `stop`."""
        loop = loop and long
        if loop:
            clamp = gate.clamp_loop_seconds
        else:
            clamp = gate.clamp_media_seconds if long else gate.clamp_notice_seconds
        seconds = clamp(seconds)
        tv = self._get(key)

        def start() -> None:
            self._open_app(tv, APP_MEDIA_RECEIVER, MEDIA_NAMESPACE, RECEIVER_LAUNCH_S)
            tv.cc.media_controller.play_media(url, mime, title=title)

        out = self._play(
            tv, seconds, "notice", start, url, APP_MEDIA_RECEIVER, replace, loop
        )
        return {"id": key, **out}

    def live(
        self, key: str, url: str, seconds: int, title: str, replace: bool | str = False
    ) -> dict[str, Any]:
        """A camera's live picture (live.py) in the Default Media Receiver, as a LIVE
        stream so the player keeps to the live edge, under the same gate as a notice."""
        seconds = gate.clamp_live_seconds(seconds)
        tv = self._get(key)

        def start() -> None:
            self._open_app(tv, APP_MEDIA_RECEIVER, MEDIA_NAMESPACE, RECEIVER_LAUNCH_S)
            tv.cc.media_controller.play_media(
                url, live.CONTENT_TYPE, title=title, stream_type="LIVE"
            )

        out = self._play(tv, seconds, "live", start, url, APP_MEDIA_RECEIVER, replace)
        return {"id": key, **out}

    def youtube(
        self,
        key: str,
        video_id: str,
        seconds: int,
        replace: bool = False,
        loop: bool = False,
    ) -> dict[str, Any]:
        """A YouTube video (live or not) in the TV's own YouTube app, under the same
        gate. Blocking for a few seconds: the app is launched and handed the video
        through YouTube's lounge API, which needs the box online. `loop` starts it over
        each time it ends, until it is stopped or reaches its ceiling."""
        tv = self._get(key)

        def start() -> None:
            # Opened and waited on first: the controller's own launch waits only 10 s,
            # too short for a TV waking from off.
            self._open_app(tv, APP_YOUTUBE, YOUTUBE_NAMESPACE, YOUTUBE_LAUNCH_S)
            # A fresh controller per cast, dropped after: the lounge session it binds
            # is tied to the app instance that answered.
            yt = YouTubeController()
            tv.cc.register_handler(yt)
            try:
                yt.play_video(video_id)
            finally:
                tv.cc.socket_client.unregister_handler(yt)

        seconds = gate.clamp_youtube_seconds(seconds)
        out = self._play(
            tv, seconds, "youtube", start, video_id, APP_YOUTUBE, replace, loop
        )
        return {"id": key, **out}

    def stop(self, key: str, cast_id: str) -> bool:
        """Take a cast down now, if it is still the one on the screen, or if the receiver
        it opened is up and still empty (stopped before the TV had loaded it)."""
        tv = self._get(key)
        # Whatever happens next, a stopped cast is never resent as lost, nor looped: a
        # video on its end screen is not ours to quit here, and its watch must not start
        # it again.
        tv.stopped.append(cast_id)
        if tv.loop == cast_id:
            tv.loop = None
        if self._quit_if_ours(tv, cast_id, "stop"):
            return True
        with tv.lock:
            # Stricter than the timer's own check: any content at all may be a photo
            # somebody has just cast from their phone.
            loaded = tv.cc.media_controller.status.content_id
            if loaded or not self._empty_receiver(tv, cast_id):
                return False
            self._quit(tv, "stop")
            return True

    def volume(self, key: str, cast_id: str, level: float | None) -> dict[str, Any]:
        """The TV's own volume, 0..1, read, or set to `level` while the cast named is
        the one on its screen. The Cast volume is the set's, whatever app plays (the
        TV's YouTube app included), so the same rule as a quit keeps it to our own cast:
        it never turns up or down a show somebody else put on. A level above zero also
        unmutes, or the change would be silent. `set` is False when it was refused, and
        `why` says why."""
        tv = self._get(key)
        # Not behind a YouTube launch, which can hold the lock for over a minute.
        if not tv.lock.acquire(timeout=LOCK_WAIT_S):
            return {"id": key, "set": False, "why": "busy"}
        try:
            return self._volume_locked(tv, key, cast_id, level)
        finally:
            tv.lock.release()

    def _volume_locked(
        self, tv: Tv, key: str, cast_id: str, level: float | None
    ) -> dict[str, Any]:
        before = reading(tv)
        out: dict[str, Any] = {
            "id": key,
            "set": False,
            "volume": before.volume_level,
            "muted": before.volume_muted,
        }
        if level is None:
            return out
        if not self._volume_ours(tv, cast_id):
            return {**out, "why": "not_ours"}
        if before.volume_control == "fixed":
            return {**out, "why": "fixed"}
        level = max(0.0, min(1.0, level))
        unmute = level > 0 and bool(before.volume_muted)
        try:
            tv.cc.set_volume(level, timeout=VOLUME_ANSWER_S)
        except PyChromecastError as exc:
            tv.history.note("volume_failed", error=type(exc).__name__)
            return {**out, "why": "no_answer"}
        tv.history.note("volume", level=round(level, 2))
        muted = before.volume_muted
        # Looked at again: the level took seconds, and somebody may have cast over it.
        if unmute and self._volume_ours(tv, cast_id):
            try:
                tv.cc.set_volume_muted(False, timeout=VOLUME_ANSWER_S)
                muted = False
            except PyChromecastError as exc:
                # The level did change: said as set, still muted.
                tv.history.note("unmute_failed", error=type(exc).__name__)
        return {**out, "set": True, "volume": level, "muted": muted}

    def control(
        self, key: str, cast_id: str, op: str, seconds: float | None = None
    ) -> dict[str, Any]:
        """A remote's button for our own cast's player: play, pause, seek to `seconds`
        from the start, jump by `seconds` (negative is back), mute or unmute. The same
        rule as the volume: only while that cast is still the one on the screen. `done`
        is False when it was refused, and `why` says why; the player's state after
        rides along as `player`."""
        if op not in gate.CONTROL_OPS:
            raise ValueError(op)
        tv = self._get(key)
        if not tv.lock.acquire(timeout=LOCK_WAIT_S):
            return {"id": key, "done": False, "why": "busy"}
        try:
            return self._control_locked(tv, key, cast_id, op, seconds)
        finally:
            tv.lock.release()

    def _control_locked(
        self, tv: Tv, key: str, cast_id: str, op: str, seconds: float | None
    ) -> dict[str, Any]:
        def answer(done: bool, why: str = "") -> dict[str, Any]:
            out: dict[str, Any] = {"id": key, "done": done, "player": _player(tv)}
            return {**out, "why": why} if why else out

        if op == "unloop" and tv.casting is not None and tv.casting[0] == cast_id:
            # Never refused while it is the box's cast: on its end screen it is not "ours"
            # to work, yet its watch would start it again.
            return self._set_loop(tv, cast_id, False, answer)
        if not self._volume_ours(tv, cast_id):
            return answer(False, "not_ours")
        r = reading(tv)
        mc = tv.cc.media_controller
        if op in ("loop", "unloop"):
            return self._set_loop(tv, cast_id, op == "loop", answer)
        try:
            if op in ("mute", "unmute"):
                if r.volume_control == "fixed":
                    return answer(False, "fixed")
                tv.cc.set_volume_muted(op == "mute", timeout=VOLUME_ANSWER_S)
            elif op == "play":
                _media_command(mc, {"type": "PLAY"})
            elif op == "pause":
                if not r.can_pause:
                    return answer(False, "cant_pause")
                _media_command(mc, {"type": "PAUSE"})
            else:
                at = r.media_position
                if not r.can_seek or seconds is None or (op == "jump" and at is None):
                    return answer(False, "cant_seek")
                to = seconds if op == "seek" else (at or 0.0) + seconds
                if r.live and r.live_end is not None:
                    # A live stream's duration is no end (`LIVE_TELL_S`); its end is
                    # live, which a seek may reach.
                    to = min(to, r.live_end)
                elif r.media_duration:
                    # Short of the very end: a seek past it ends the video, and the
                    # box's watch would then quit the app.
                    to = min(to, max(0.0, r.media_duration - 5))
                to = max(0.0, to)
                # A jump ahead that the end leaves no room for stays put, never back.
                if op == "jump" and seconds > 0 and at is not None and to <= at:
                    return answer(True)
                # pychromecast's own seek always resumes; a paused video stays paused.
                paused = r.player_state == "PAUSED"
                resume = "PLAYBACK_PAUSE" if paused else "PLAYBACK_START"
                _media_command(
                    mc, {"type": "SEEK", "currentTime": to, "resumeState": resume}
                )
        except ControlRefused:
            tv.history.note(f"{op}_refused")
            return answer(False, "refused")
        except PyChromecastError as exc:
            tv.history.note(f"{op}_failed", error=type(exc).__name__)
            return answer(False, "no_answer")
        tv.history.note(op, **({"seconds": round(seconds, 1)} if seconds else {}))
        return answer(True)

    def _set_loop(
        self, tv: Tv, cast_id: str, on: bool, answer: Callable[..., dict[str, Any]]
    ) -> dict[str, Any]:
        # A YouTube video loops (its watch starts it over), and a clip cast to loop (its
        # file stays on offer); a live stream has no end, and another clip's file is gone.
        casting = tv.casting
        youtube = casting is not None and casting[2] == APP_YOUTUBE
        clip = casting is not None and tv.loopable == casting[0]
        if on and (not (youtube or clip) or reading(tv).live):
            return answer(False, "cant_loop")
        tv.loop = cast_id if on else None
        tv.history.note("loop" if on else "unloop")
        return answer(True)

    def _volume_ours(self, tv: Tv, cast_id: str) -> bool:
        """Whether `cast_id` is ours to set the volume under: as strict as a quit (our
        own content, playing in the app we started), or a cast just sent and not yet
        seen playing, with that app up and nobody else's media in it. Not the floating
        button's laxer reading: a YouTube video of ours that has ended is not, since
        somebody may be browsing the app's home by now."""
        casting = tv.casting
        if casting is None or casting[0] != cast_id:
            return False
        if reading(tv).app_id != casting[2]:
            return False
        if self._ours_on_screen(tv):
            return True
        loading = time.monotonic() - tv.cast_at < LOADING_GRACE_S
        return loading and tv.shown != cast_id and not tv.foreign

    def _play(
        self,
        tv: Tv,
        seconds: int,
        kind: str,
        start: Callable[[], None],
        content: str,
        app_id: str,
        replace: bool | str = False,
        loop: bool = False,
    ) -> dict[str, Any]:
        # Outside the lock: a stop must not queue behind a reconnect. The gate reads
        # the TV under the lock, after.
        since = tv.casting
        self._make_sure_connected(tv)
        # Bounded: a cast queued behind another's launch would go up after the api had
        # given up on it, with no cast id anybody could take it down by.
        if not tv.lock.acquire(timeout=LOCK_WAIT_S):
            tv.history.note(f"{kind}_refused", state="busy", why="starting")
            raise gate.Refused("busy", "another cast is starting")
        try:
            return self._play_checked(
                tv, seconds, kind, start, content, app_id, replace, since, loop
            )
        finally:
            tv.lock.release()

    def _play_checked(
        self,
        tv: Tv,
        seconds: int,
        kind: str,
        start: Callable[[], None],
        content: str,
        app_id: str,
        replace: bool | str,
        since: tuple[str, str, str] | None,
        loop: bool = False,
    ) -> dict[str, Any]:
        if tv.casting is not since:
            # Another cast went up while this one checked the TV, so what the TV
            # said then is stale. One still loading reads idle until it opens:
            # refused rather than silently replaced, unless this is its update.
            starting = tv.casting
            if (
                starting is not None
                and tv.opened != starting[0]
                and replace not in (True, starting[0])
            ):
                tv.history.note(f"{kind}_refused", state="busy", why="starting")
                raise gate.Refused("busy", "another cast is starting")
            self._answers(tv, ANSWER_S)
        return self._play_locked(
            tv, seconds, kind, start, content, app_id, replace, loop
        )

    def _play_locked(
        self,
        tv: Tv,
        seconds: int,
        kind: str,
        start: Callable[[], None],
        content: str,
        app_id: str,
        replace: bool | str,
        loop: bool = False,
    ) -> dict[str, Any]:
        before = reading(tv)
        state, why = gate.verdict(before)
        casting = tv.casting
        named = casting is not None and replace in (True, casting[0])
        ours = named and self._ours_on_screen(tv)
        replaced = casting[0] if ours and casting is not None else None
        if replaced is not None:
            # Our own cast reads as busy (finding 6); an update may take its place, and the
            # old cast's timer then finds it is no longer ours and leaves the new one alone.
            state, why = "ours", "replaced what the box had up"
        elif not gate.castable(state):
            tv.history.note(f"{kind}_refused", state=state, why=why)
            raise gate.Refused(state, why)
        cast_id = uuidlib.uuid4().hex
        tv.history.note(
            f"{kind}_cast",
            state_before=state,
            seconds=seconds,
            url=content,
            cast_id=cast_id,
        )
        tv.cast_at = time.monotonic()
        tv.casting = (cast_id, content, app_id)
        # Set before the watch starts, so its first look already knows.
        loop_before, tv.loop = tv.loop, cast_id if loop else None
        if loop and app_id == APP_MEDIA_RECEIVER:
            tv.loopable = cast_id
        # A new cast starts at live: no pin or judgment carries over from the last one.
        with tv.live_lock:
            tv.live_mark = tv.live_judged = None
        tv.ours.append(content)
        tv.foreign = False
        try:
            start()
            on_tv = self._confirm(tv, cast_id, kind, start)
        except Exception as exc:
            # Nothing new went up (a YouTube launch that timed out, the box offline for
            # the lounge API): what was ours before still is, and only that.
            if tv.casting is not None and tv.casting[0] == cast_id:
                tv.casting = casting
                tv.loop = loop_before
            # The launch's own words can carry the lounge session's ids: kept out.
            tv.history.note(f"{kind}_failed", error=type(exc).__name__)
            # Only the app the box itself opened: when it replaced our own YouTube
            # video, that video is still up and still ours.
            if app_id == APP_YOUTUBE and before.app_id != APP_YOUTUBE:
                self._close_if_empty(tv)
                # A launch that timed out may still open the app after the reply.
                threading.Thread(
                    target=self._close_late,
                    args=(tv, tv.casting),
                    daemon=True,
                    name="cast-youtube-close",
                ).start()
            elif app_id == APP_MEDIA_RECEIVER and before.app_id != APP_MEDIA_RECEIVER:
                self._close_if_empty(tv, APP_MEDIA_RECEIVER)
                # A launch that timed out may still open the receiver after the reply.
                threading.Thread(
                    target=self._close_late,
                    args=(tv, tv.casting, APP_MEDIA_RECEIVER),
                    daemon=True,
                    name="cast-receiver-close",
                ).start()
            raise
        out = {
            **({"replaced": replaced} if replaced is not None else {}),
            "state_before": state,
            "why_before": why,
            "seconds": seconds,
            "cast_id": cast_id,
            "on_tv": on_tv,
        }
        if on_tv == "closed":
            # Nothing of ours is up to time or take down. What was before still is,
            # unless this cast replaced it: the TV closed that with the app.
            if tv.casting is not None and tv.casting[0] == cast_id:
                tv.casting = None if replaced is not None else casting
                tv.loop = None if replaced is not None else loop_before
            return out
        # Timed from when it was handed over: a YouTube launch alone can take a minute.
        tv.cast_at = time.monotonic()
        # Again once it is up: the old media's statuses kept arriving through the launch.
        with tv.live_lock:
            tv.live_mark = tv.live_judged = None
        threading.Thread(
            target=self._end,
            args=(tv, seconds, cast_id, kind, state, start),
            daemon=True,
            name=f"cast-{kind}",
        ).start()
        return out

    def _confirm(
        self, tv: Tv, cast_id: str, kind: str, start: Callable[[], None]
    ) -> str:
        """What the TV did with a cast just sent (CONFIRM_STEADY_S): "playing" once our
        media has stayed up, "closed" if the TV closed it again after one resend, and
        "loading" if neither happened in time, so nobody is told it is up unseen."""
        resent = False
        steady_since: float | None = None
        deadline = time.monotonic() + CONFIRM_S
        while cast_id not in tv.stopped:
            now = time.monotonic()
            if self._ours_on_screen(tv):
                steady_since = steady_since if steady_since is not None else now
                if now - steady_since >= CONFIRM_STEADY_S:
                    return "playing"
            else:
                steady_since = None
                if self._closed_on_us(tv):
                    # Not YouTube: its launch and lounge pairing again could hold the
                    # TV's lock for minutes, and its own close is caught before it plays
                    # (APP_RELAUNCHES).
                    if resent or kind == "youtube":
                        tv.history.note(f"{kind}_closed_again")
                        return "closed"
                    resent = True
                    tv.history.note(f"{kind}_closed_by_tv")
                    start()
                    deadline = time.monotonic() + CONFIRM_S
                    continue
            if now >= deadline:
                tv.history.note(f"{kind}_not_seen_up")
                return "loading"
            time.sleep(CONFIRM_POLL_S)
            self._answers(tv, ANSWER_S)
        return "loading"

    def _closed_on_us(self, tv: Tv) -> bool:
        """The TV answers and has nothing open: a cast just sent was closed, not taken
        over (somebody's media or app is theirs) or cut off (a dropped connection clears
        the status as well)."""
        status = tv.cc.status
        return (
            tv.connected
            and status is not None
            and (status.app_id is None or status.app_id in gate.IDLE_APP_IDS)
            # Switched to a console, or really turned off (gate.verdict): theirs.
            and status.is_active_input is not False
            and not tv.foreign
        )

    def _make_sure_connected(self, tv: Tv) -> None:
        """Before the gate reads the TV: a status round trip proves the connection is
        alive and freshens the reading the gate is about to judge. A TV that does not
        answer is reconnected and waited on, so its first cast lands instead of being
        lost into a dead socket or refused as unknown. One whose connection has been
        down a while is not waited on: the gate refuses it at once."""
        since = tv.casting
        if self._answers(tv, ANSWER_S):
            return
        recent = tv.lost_at is not None and time.monotonic() - tv.lost_at < LOST_RECENT_S
        if not tv.connected and not recent:
            return
        tv.history.note("reconnecting", connected=tv.connected)
        # Not when another cast went out meanwhile: a TV slow to answer while it
        # launches that cast has a live connection, and dropping it would cut the load.
        if tv.connected and tv.casting is since:
            # pychromecast's own way to drop a connection it has stopped trusting;
            # waiting on the heartbeat instead would hold the cast up to 20 s.
            tv.cc.socket_client._force_recon = True  # noqa: SLF001
        deadline = time.monotonic() + RECONNECT_WAIT_S
        while (left := deadline - time.monotonic()) > 0:
            time.sleep(min(RECONNECT_POLL_S, left))
            if self._answers(tv, min(ANSWER_S, max(deadline - time.monotonic(), 0.01))):
                tv.history.note("reconnected")
                return
        tv.history.note("reconnect_timed_out")

    def _answers(self, tv: Tv, timeout: float) -> bool:
        probe = WaitResponse(timeout, "status")
        try:
            tv.cc.socket_client.receiver_controller.update_status(
                callback_function=probe.callback
            )
            probe.wait_response()
        except PyChromecastError:
            return False
        return tv.connected and tv.cc.status is not None

    def _open_app(self, tv: Tv, app_id: str, namespace: str, launch_s: float) -> None:
        """Open `app_id` (left be if it is up already) and return once it says it speaks
        `namespace`, asking the TV again meanwhile: the status that lists it is not
        always pushed. One a waking TV closes meanwhile is opened again (APP_RELAUNCHES).
        Raises AppNotReady if it never does."""
        self._launch(tv, app_id, launch_s)
        deadline = time.monotonic() + APP_READY_S
        waited = False
        seen = False
        relaunches = 0
        while not (
            tv.cc.status is not None
            and tv.cc.status.app_id == app_id
            and namespace in tv.cc.socket_client.app_namespaces
        ):
            status = tv.cc.status
            seen = seen or (status is not None and status.app_id == app_id)
            if seen and self._closed_on_us(tv) and relaunches < APP_RELAUNCHES:
                # A press of Home in these seconds reads the same as the TV closing it,
                # and gets the one relaunch.
                relaunches += 1
                seen = False
                tv.history.note("app_closed_relaunching", app_id=app_id)
                self._launch(tv, app_id, launch_s)
                deadline = time.monotonic() + APP_READY_S
                continue
            if time.monotonic() >= deadline:
                tv.history.note("app_not_ready", app_id=app_id)
                raise AppNotReady(app_id)
            waited = True
            time.sleep(APP_READY_POLL_S)
            self._answers(tv, ANSWER_S)
        if waited:
            tv.history.note("app_ready_after_wait", app_id=app_id)

    def _launch(self, tv: Tv, app_id: str, launch_s: float) -> None:
        """Ask the TV to open `app_id`, and give one slow to answer LAUNCH_LATE_S more
        to show it up, asking for a status meanwhile but never for the launch again."""
        try:
            tv.cc.start_app(app_id, timeout=launch_s)
            return
        except RequestTimeout:
            tv.history.note("app_launch_slow", app_id=app_id)
            deadline = time.monotonic() + LAUNCH_LATE_S
            while time.monotonic() < deadline:
                time.sleep(APP_READY_POLL_S)
                self._answers(tv, ANSWER_S)
                if tv.cc.status is not None and tv.cc.status.app_id == app_id:
                    tv.history.note("app_up_late", app_id=app_id)
                    return
            raise

    def _close_if_empty(self, tv: Tv, app_id: str = APP_YOUTUBE) -> None:
        """After a failed launch on a TV that was idle or off: if the app the box
        opened is up with nothing playing, nobody else is using it; close it so the TV
        doesn't read busy with no cast of ours to quit."""
        what = "youtube" if app_id == APP_YOUTUBE else "receiver"
        if tv.foreign:
            # Somebody else's media came in meanwhile: theirs, whatever it reads.
            return
        try:
            status = tv.cc.media_controller.status
            loaded = status.content_id
            if (
                reading(tv).app_id == app_id
                and status.player_state not in gate.ACTIVE_PLAYER_STATES
                and (not loaded or loaded in tv.ours)
            ):
                tv.cc.quit_app()
                tv.history.note(f"{what}_closed")
        except Exception as exc:  # noqa: BLE001 - best-effort cleanup after a failure
            tv.history.note(f"{what}_close_failed", error=type(exc).__name__)

    def _close_late(
        self,
        tv: Tv,
        casting: tuple[str, str, str] | None,
        app_id: str = APP_YOUTUBE,
    ) -> None:
        time.sleep(YOUTUBE_POLL_S)
        with tv.lock:
            if tv.casting == casting:
                self._close_if_empty(tv, app_id)

    def _end(
        self,
        tv: Tv,
        seconds: int,
        cast_id: str,
        kind: str,
        state_before: str,
        start: Callable[[], None] | None = None,
    ) -> None:
        if kind == "youtube":
            self._watch_youtube(tv, seconds, cast_id, state_before, start)
            return
        try:
            self._run(tv, seconds, cast_id, kind, state_before, start)
        finally:
            if kind == "live" and self.on_live_end is not None:
                self.on_live_end(cast_id)
            if tv.loopable == cast_id and self.on_clip_end is not None:
                self.on_clip_end(cast_id)

    def _run(
        self,
        tv: Tv,
        seconds: int,
        cast_id: str,
        kind: str,
        state_before: str,
        start: Callable[[], None] | None,
    ) -> None:
        first = min(seconds, RESEND_AFTER_S)
        time.sleep(first)
        if start is not None:
            self._resend_if_empty(tv, cast_id, kind, start, state_before)
        if cast_id in tv.stopped:
            # A stop that came while it was still loading found nothing to take down,
            # and one that came while the cast was watched took it down already: either
            # way it is over, and a live stream's URL must go now, not at its ceiling.
            if not self._quit_if_ours(tv, cast_id, kind, state_before=state_before):
                self._quit_if_empty(tv, cast_id, kind, state_before=state_before)
            return
        if kind == "live" and seconds - first > LIVE_GIVE_UP_S:
            # A camera stream that never loaded (the restream down, no such stream)
            # would hold the TV on an empty receiver, reading busy, for up to two hours.
            time.sleep(LIVE_GIVE_UP_S)
            if self._quit_if_empty(tv, cast_id, kind, state_before=state_before):
                return
            first += LIVE_GIVE_UP_S
        if tv.loopable == cast_id:
            # Watched rather than slept to its ceiling, so it starts over each time it
            # ends, and is quit once it ends with the loop turned off.
            self._watch_youtube(
                tv,
                seconds - first,
                cast_id,
                state_before,
                start,
                app_id=APP_MEDIA_RECEIVER,
                kind=kind,
                grace_s=0.0,
            )
            return
        time.sleep(seconds - first)
        if self._quit_if_empty(tv, cast_id, kind, state_before=state_before):
            return
        if not self._quit_if_ours(tv, cast_id, kind, state_before=state_before):
            # Somebody took the TV over, or a newer cast replaced this one: leave
            # whatever is on now alone, for good. A late stop naming this cast must not
            # find it still ours and close a receiver somebody has just opened. With the
            # connection down nothing says so, and our picture may still be up: a stop
            # may take it down once the TV is back.
            with tv.lock:
                r = reading(tv)
                if (
                    r.connected
                    and r.has_status
                    and not self._ours_on_screen(tv)
                    and tv.casting is not None
                    and tv.casting[0] == cast_id
                ):
                    tv.casting = None
            tv.history.note(
                f"{kind}_left", app_id=r.app_id, display_name=r.display_name
            )

    def _empty_receiver(self, tv: Tv, cast_id: str) -> bool:
        """The receiver this cast opened is still up with nothing of anybody's in it:
        our media not loaded, nothing playing or paused, and nobody else's seen
        since."""
        casting = tv.casting
        if tv.foreign:
            return False
        if casting is None or casting[0] != cast_id or casting[2] != APP_MEDIA_RECEIVER:
            return False
        if reading(tv).app_id != APP_MEDIA_RECEIVER:
            return False
        status = tv.cc.media_controller.status
        return (
            status.content_id != casting[1]
            and status.player_state not in gate.ACTIVE_PLAYER_STATES
        )

    def _never_opened(self, tv: Tv, cast_id: str, state_before: str) -> bool:
        """Our cast is still the last one sent, yet the TV never opened the receiver
        for it and still reads free: the cast was lost on the way (a connection that
        died as it was sent), not turned down by anybody."""
        casting = tv.casting
        if tv.foreign or casting is None or casting[0] != cast_id:
            return False
        # Seen up once, it was not lost: somebody dismissed it, or turned the TV off.
        if casting[2] != APP_MEDIA_RECEIVER or cast_id == tv.opened:
            return False
        if cast_id in tv.stopped:
            return False
        r = reading(tv)
        if r.app_id is not None and r.app_id not in gate.IDLE_APP_IDS:
            return False
        state = gate.verdict(r)[0]
        # A TV that went off since an idle cast was turned off: never woken again.
        return state == "idle" or (state == "standby" and state_before == "standby")

    def _resend_if_empty(
        self,
        tv: Tv,
        cast_id: str,
        kind: str,
        start: Callable[[], None],
        state_before: str = "idle",
    ) -> None:
        with tv.lock:
            lost = not self._empty_receiver(tv, cast_id) and self._never_opened(
                tv, cast_id, state_before
            )
        if lost:
            # Lost on the way, most likely into a dead connection: sent again only once
            # the TV answers, and only if it still reads free.
            self._make_sure_connected(tv)
        with tv.lock:
            if cast_id in tv.stopped:
                return
            if self._empty_receiver(tv, cast_id):
                why = "empty"
            elif lost and self._never_opened(tv, cast_id, state_before):
                why = "never_opened"
            else:
                return
            tv.history.note(f"{kind}_resent", why=why)
            try:
                start()
                tv.cast_at = time.monotonic()
                with tv.live_lock:
                    tv.live_mark = tv.live_judged = None
            except Exception as exc:  # noqa: BLE001 - the quit at its end still runs
                tv.history.note(f"{kind}_resend_failed", error=type(exc).__name__)

    def _quit_if_empty(self, tv: Tv, cast_id: str, kind: str, **extra: Any) -> bool:
        """Close the receiver our cast left open and empty, so the TV doesn't read busy
        with nothing on it."""
        with tv.lock:
            if not self._empty_receiver(tv, cast_id):
                return False
            self._quit(tv, kind, empty=True, **extra)
            return True

    def _watch_youtube(
        self,
        tv: Tv,
        seconds: int,
        cast_id: str,
        state_before: str,
        start_again: Callable[[], None] | None = None,
        *,
        app_id: str = APP_YOUTUBE,
        kind: str = "youtube",
        grace_s: float | None = None,
    ) -> None:
        """Look every so often rather than sleep to the ceiling: a video that ended
        leaves the app open on its end screen, which reads busy, so it is quit when it
        ends (the media status keeps our content id after playback ends, so the
        player state says it is over); and once it is no longer ours, it is left
        alone. One set to loop is started over instead, until it is stopped. A clip cast
        to loop is watched the same way in the Default Media Receiver (`app_id`), after
        `_run` has already waited out its first look (`grace_s`)."""
        start = time.time()
        if grace_s is None:
            grace_s = YOUTUBE_LOOP_GRACE_S if tv.loop == cast_id else YOUTUBE_GRACE_S
        time.sleep(min(seconds, grace_s))
        # Idle on two looks in a row, not one: the app may idle for a moment between an
        # ad and the video.
        idle_looks = 0
        tries = 0
        looping = False
        while True:
            with tv.lock:
                if tv.casting is None or tv.casting[0] != cast_id:
                    break
                status = tv.cc.media_controller.status
                r = reading(tv)
                # A Wi-Fi blip empties the media status and the app: no sign the video
                # moved on, so it is looked at again rather than given up on (a 12 h loop
                # would otherwise sit on the receiver's idle screen until somebody saw).
                blind = not (r.connected and r.has_status)
                if not blind and (
                    r.app_id != app_id or status.content_id != tv.casting[1]
                ):
                    break
                if not blind:
                    idle_looks = idle_looks + 1 if status.player_state == "IDLE" else 0
                if status.player_state == "PLAYING":
                    tries = 0
                looping = tv.loop == cast_id and cast_id not in tv.stopped
                again = looping and start_again is not None and tries < YOUTUBE_LOOP_TRIES
                if idle_looks >= 2 and again and start_again is not None:
                    tries += 1
                    self._loop_again(tv, start_again, kind)
                    idle_looks = 0
                elif idle_looks >= 2:
                    self._quit(tv, kind, state_before=state_before, ended=True)
                    return
            # Playing, paused or still loading: ours, and left to run.
            left = seconds - (time.time() - start)
            if left <= 0:
                ok = self._quit_if_ours(tv, cast_id, kind, state_before=state_before)
                if ok:
                    return
                break
            if looping:
                self._loop_near_end(tv, cast_id, left, kind)
                time.sleep(min(YOUTUBE_LOOP_POLL_S, left))
            else:
                time.sleep(min(YOUTUBE_POLL_S, left))
        r = reading(tv)
        # The content id says whether the app moved on by itself (autoplay) or was
        # taken over; either way it is not ours to quit.
        tv.history.note(
            f"{kind}_left",
            app_id=r.app_id,
            display_name=r.display_name,
            content_id=tv.cc.media_controller.status.content_id,
        )

    def _loop_near_end(
        self, tv: Tv, cast_id: str, left: float, kind: str = "youtube"
    ) -> None:
        """Seek a looping video back to its start just short of its end, when that end
        comes before the next look: the end screen, and autoplay's next video, never
        show. Best-effort: a video that ends anyway is started again from idle."""
        r = reading(tv)
        if r.player_state != "PLAYING" or r.live or not r.media_duration:
            return
        to_end = r.media_duration - (r.media_position or 0.0)
        if to_end > YOUTUBE_LOOP_POLL_S + YOUTUBE_LOOP_LEAD_S:
            return
        wait = to_end - YOUTUBE_LOOP_LEAD_S
        if wait >= left:
            return
        time.sleep(max(0.0, wait))
        with tv.lock:
            if tv.loop != cast_id or not self._ours_on_screen(tv):
                return
            try:
                _media_command(
                    tv.cc.media_controller,
                    {"type": "SEEK", "currentTime": 0, "resumeState": "PLAYBACK_START"},
                )
            except (ControlRefused, PyChromecastError) as exc:
                tv.history.note(f"{kind}_loop_seek_failed", error=type(exc).__name__)
                return
            tv.history.note(f"{kind}_looped", how="seek")

    def _loop_again(
        self, tv: Tv, start_again: Callable[[], None], kind: str = "youtube"
    ) -> None:
        """Hand a looping video that ended to the YouTube app again, under the lock: it is
        still ours, still loaded, and nobody else's."""
        try:
            start_again()
        except Exception as exc:  # noqa: BLE001 - the watch's next look decides what is up
            tv.history.note(f"{kind}_loop_failed", error=type(exc).__name__)
            return
        tv.cast_at = time.monotonic()
        tv.history.note(f"{kind}_looped", how="again")

    def _on_screen(self, tv: Tv) -> str | None:
        """Which of the box's casts this TV shows now, for the floating cast button:
        its cast id, "unknown" while the TV can't be read, or None for none of ours.
        A cast still loading counts as up, for as long as the box itself gives it.
        Standby is not read: the house's Philips sets report it while lit."""
        # Never waits: a cast launching holds the lock, and until it is up or has failed
        # (and put the old one back) nobody can honestly say which is on the screen.
        if not tv.lock.acquire(blocking=False):
            return "unknown"
        try:
            r = reading(tv)
            if not r.connected or not r.has_status:
                return "unknown"
            casting = tv.casting
            if casting is None:
                return None
            if self._ours_on_screen(tv):
                return casting[0]
            # Our video still loaded in YouTube but idle (between an ad and the video,
            # or just over): the box's own watch decides when it has ended and quits it.
            if (
                casting[2] == APP_YOUTUBE
                and r.app_id == APP_YOUTUBE
                and tv.cc.media_controller.status.content_id == casting[1]
            ):
                return casting[0]
            loading = time.monotonic() - tv.cast_at < LOADING_GRACE_S
            if loading and tv.shown != casting[0] and not tv.foreign:
                return casting[0]
            # Our app still up with no media status (a reconnect resets it until the
            # TV answers again): not known to be gone.
            if r.app_id == casting[2] and not tv.cc.media_controller.status.content_id:
                return "unknown"
            return None
        finally:
            tv.lock.release()

    def _ours_on_screen(self, tv: Tv) -> bool:
        # The app id alone is not enough: a photo cast from a phone uses the same
        # Default Media Receiver, and anybody's phone can cast to YouTube. Only our own
        # content, still playing in the app we started, is ours; a YouTube video that
        # ended is not, since somebody may be browsing the app's home by now.
        casting = tv.casting
        if casting is None or reading(tv).app_id != casting[2]:
            return False
        status = tv.cc.media_controller.status
        if status.content_id != casting[1]:
            return False
        return (
            casting[2] != APP_YOUTUBE
            or status.player_state in gate.ACTIVE_PLAYER_STATES
        )

    def _quit_if_ours(self, tv: Tv, cast_id: str, kind: str, **extra: Any) -> bool:
        with tv.lock:
            if tv.casting is None or tv.casting[0] != cast_id:
                return False
            if not self._ours_on_screen(tv):
                return False
            self._quit(tv, kind, **extra)
            return True

    def _quit(self, tv: Tv, kind: str, **extra: Any) -> None:
        # Ours until the TV has let go: a quit that fails can then be asked for again.
        tv.cc.quit_app()
        tv.casting = None
        tv.loop = None
        tv.history.note(f"{kind}_quit", **extra)
