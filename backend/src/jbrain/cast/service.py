"""Cast a notice to the house's TVs, and keep the record of how each took it (JPANEL_CAST_PLAN.md
K1).

One instance lives on `app.state.cast_notices`. `send` draws the frame once (`cast.frame`, on a
thread), stores it in the blob store (CLAUDE.md #2), writes the notice, then asks the sidecar to
cast it to each chosen TV at once. The sidecar re-checks each TV's gate at that instant, so
every TV's outcome is what the TV was doing then, not when the PWA listed it: `shown`, `woke`,
`skipped` (with the gate's words) or `failed`. Every query runs as the owner: both tables are
owner-only (CLAUDE.md #3, migration 0250).
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from dataclasses import replace as dc_replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import structlog
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.blob_refs import blob_referenced
from jbrain.cameras.activity import ActivityEntry, ActivityLog, Actor
from jbrain.cast import frame as F
from jbrain.cast.screens import NOT_ON_NETWORK, UP, Screens, TvOutcome
from jbrain.cast.sidecar import Sidecar
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import BlobStore

log = structlog.get_logger()

_OWNER = SessionContext(principal_kind="owner")
#: The owner's record of what he cast, kept a week like the panel's (owner, 2026-10-14).
KEEP_S = 7 * 24 * 3600
TITLE_MAX = 120
BODY_MAX = 600
SECONDS_MIN, SECONDS_MAX = 5, 300
#: A clip plays to its end, up to the sidecar's own bound (migration 0331, K3).
CLIP_SECONDS_MAX = 1800
#: Past a clip's end, so the box's quit never cuts its last moment: the quit is timed from the
#: cast, and a TV may buffer or wake from off for several seconds before it starts playing.
CLIP_TAIL_S = 10
#: A YouTube video plays in the TV's own app, so the box can't know how long it runs; this is
#: only when the box quits it if our video is still on (deploy/cast/gate.py MAX_YOUTUBE_S,
#: migration 0341). A launch's coverage runs for hours.
YOUTUBE_SECONDS_MAX = 12 * 3600
#: How long a clip cast to loop plays at most, the sidecar's own ceiling (`gate.MAX_LOOP_S`): a
#: forgotten song never holds a TV for days.
LOOP_SECONDS_MAX = 12 * 3600
#: A camera's live picture has no end of its own; "until I stop" is bounded by the sidecar's
#: own ceiling (deploy/cast/gate.py MAX_LIVE_S, LAN_CAMERAS_PLAN.md W3d).
LIVE_SECONDS_MAX = 2 * 3600
#: How the top line of the frame names a sender (the mock: "Dad · via jbrain").
SENDER_LABELS = {
    "owner": "Dad",
    "jerv": "Jerv",
    "ops": "Ops",
    "debug": "jbrain test",
    "motion": "The door",
}


async def meta_line(settings_store: Any, sender: str) -> str:
    """The frame's top line: who it is from and the house's time."""
    zone = await settings_store.owner_timezone(_OWNER)
    now = datetime.now(ZoneInfo(zone) if zone else UTC)
    who = SENDER_LABELS.get(sender, sender.removeprefix("workflow:"))
    return f"{who} · via jbrain · {now:%H:%M}"


class CastRefused(Exception):
    """A send turned away before anything was cast; `status` and `reason` are the reply."""

    def __init__(self, reason: str, status: int = 422, **extra: Any) -> None:
        super().__init__(reason)
        self.reason, self.status, self.extra = reason, status, extra

    def detail(self) -> dict[str, Any]:
        return {"reason": self.reason, **self.extra}


@dataclass(frozen=True)
class CastView:
    id: str
    sender: str
    title: str
    body: str
    seconds: int
    created_at: datetime
    stopped_at: datetime | None
    tvs: list[TvOutcome] = field(default_factory=list)


@dataclass(frozen=True)
class LiveUp:
    """A camera's live picture the box has up: what the Cameras screen badges and stops.
    Kept in memory only: after a restart the sidecar still quits it on time, and the screen
    merely stops showing it as live."""

    notice_id: str
    camera_id: str
    camera_name: str
    sender: str
    until: datetime
    #: tv_id -> the sidecar's cast id, for the TVs that took it.
    casts: dict[str, str]
    tv_names: dict[str, str]


@dataclass(frozen=True)
class NowUp:
    """One TV showing one of the box's casts: what the floating cast button lists
    (docs/mocks/cast-float/). The record says what went up; the sidecar says whether it is
    still on the screen, and the first time it is not, `ended_at` and `ended_why` say when
    and how (the phone hides the row then)."""

    notice_id: str
    tv_id: str
    tv_name: str
    sender: str
    title: str
    started_at: datetime
    until: datetime
    #: "live" for a camera's live picture, else "cast"; a finer kind is the record's to add.
    kind: str
    #: "yes", "no" (it ended: see `ended_at`), "unknown" (the TV can't be read now) or "lost"
    #: (the box restarted since and can't tell, or take it down; the TV may still show it).
    on_screen: str = "unknown"
    ended_at: datetime | None = None
    ended_why: str | None = None
    #: The TV's own volume, 0-100, or None while it can't be read; and whether only its own
    #: remote moves it (the set reports its volume "fixed").
    volume: int | None = None
    volume_fixed: bool = False
    #: The player, for the remote: PLAYING / PAUSED / BUFFERING / IDLE or None (a still, or
    #: nothing read), where it is and how long it runs in seconds (None for a still or a live
    #: stream), whether it can pause and seek, and whether the TV is muted.
    player_state: str | None = None
    position: float | None = None
    duration: float | None = None
    can_pause: bool = False
    can_seek: bool = False
    muted: bool = False
    #: A live stream, and the stretch the remote offers, in the same media time as
    #: `position` as of the read: `live_end` is live, `live_start` how far back it rewinds.
    live: bool = False
    live_start: float | None = None
    live_end: float | None = None
    #: Our YouTube video starts over each time it ends (the remote's loop), and whether
    #: what is up could (a YouTube video of ours, not a live stream).
    loop: bool = False
    can_loop: bool = False


#: How long a cast must read gone from its TV before the floating cast button is told it
#: ended (the phone reads every few seconds while it shows one).
END_AFTER = timedelta(seconds=10)


@dataclass(frozen=True)
class VolumeOut:
    """A TV's volume after a read or a change. `why` is empty when set, else "not_ours" (our
    cast is no longer on that screen), "fixed" (only its remote moves it), "busy" (a cast to
    it is still launching) or "no_answer" (the TV didn't confirm)."""

    set: bool
    volume: int | None
    why: str = ""


@dataclass(frozen=True)
class ControlOut:
    """A remote button's outcome. `why` is empty when done, else "not_ours", "cant_pause",
    "cant_seek", "cant_loop", "fixed", "busy", "no_answer" or "refused"; `player` is the
    player after (`_player_of`)."""

    done: bool
    why: str
    player: dict[str, Any]


def _as_reading(player: Any) -> dict[str, Any]:
    """The sidecar's `player` (control's answer) in its reading's own names."""
    p = player if isinstance(player, dict) else {}
    return {
        "player_state": p.get("state"),
        "media_position": p.get("position"),
        "media_duration": p.get("duration"),
        "can_pause": p.get("can_pause"),
        "can_seek": p.get("can_seek"),
        "volume_muted": p.get("muted"),
        "live": p.get("live"),
        "live_start": p.get("live_start"),
        "live_end": p.get("live_end"),
        "looping": p.get("loop"),
        "can_loop": p.get("can_loop"),
    }


#: The apps a cast of ours plays in: YouTube and the Default Media Receiver.
_CAST_APPS = frozenset({"233637DE", "CC1AD845"})
_ACTIVE = frozenset({"PLAYING", "PAUSED", "BUFFERING"})


def _on_screen(tv: dict[str, Any] | None, row: Any) -> tuple[str, str]:
    """Is this record's cast still on that TV, by the sidecar's reading: `("yes" | "no" |
    "unknown" | "lost", why it ended)`. "lost" is a cast the sidecar no longer knows (it
    restarted since) that the TV may still be showing: nothing can stop or turn it down."""
    # No reading of it, or a sidecar a release behind that doesn't report it.
    if tv is None or "on_screen" not in tv:
        return "unknown", ""
    seen = tv.get("on_screen")
    if seen == "unknown":
        return "unknown", ""
    if seen is not None and seen == row.cast_id:
        return "yes", ""
    found = tv.get("found_at")
    if isinstance(found, (int, float)) and found > row.created_at.timestamp():
        # The sidecar restarted since and no longer knows the cast, so only the TV can say:
        # another app, or nothing at all, means ours is over; one of the two apps a cast
        # plays in may still be showing it. Measured 2026-12-25: a sidecar restart left the
        # Big TV's fireplace "can't reach the TV" for hours over Disney+ from its remote.
        # Playing, too: the app sitting open on its home screen is not our video any more.
        r = tv.get("reading") or {}
        if r.get("app_id") in _CAST_APPS and r.get("player_state") in _ACTIVE:
            return "lost", ""
    if seen is not None:
        return "no", "replaced by another cast"
    state = tv.get("state")
    if state == "standby":
        # Not "turned off" alone: the house's Philips sets read standby while lit.
        return "no", "turned off or closed"
    if state == "busy":
        return "no", "something else took over"
    return "no", "closed on the TV"


def _volume_of(tv: dict[str, Any] | None) -> tuple[int | None, bool]:
    """The TV's volume as 0-100 from the sidecar's reading, and whether it is fixed."""
    reading = (tv or {}).get("reading") or {}
    level = reading.get("volume_level")
    fixed = reading.get("volume_control") == "fixed"
    if not isinstance(level, (int, float)) or isinstance(level, bool):
        return None, fixed
    return round(max(0.0, min(1.0, float(level))) * 100), fixed


def _seconds_or_none(raw: Any) -> float | None:
    if not isinstance(raw, (int, float)) or isinstance(raw, bool) or not math.isfinite(raw):
        return None
    return max(0.0, float(raw))


def _player_of(tv: dict[str, Any] | None) -> dict[str, Any]:
    """The player's reading for the remote, from the sidecar's (an older sidecar says none)."""
    r = (tv or {}).get("reading") or {}
    state = r.get("player_state")
    return {
        "player_state": state if isinstance(state, str) else None,
        "position": _seconds_or_none(r.get("media_position")),
        "duration": _seconds_or_none(r.get("media_duration")) or None,
        "can_pause": r.get("can_pause") is True,
        "can_seek": r.get("can_seek") is True,
        "muted": r.get("volume_muted") is True,
        "live": r.get("live") is True,
        "live_start": _seconds_or_none(r.get("live_start")),
        "live_end": _seconds_or_none(r.get("live_end")),
        "loop": r.get("looping") is True,
        "can_loop": r.get("can_loop") is True,
    }


#: How many replaced live notices `handed_on` remembers: far more than are ever up at once.
HANDED_KEPT = 64


def sender_actor(sender: str) -> Actor:
    """Who a cast's sender is, in the camera Activity's words: a workflow is a task, the
    door's switch is the box's own motion, and a test or Ops cast was the owner's doing."""
    if sender == "jerv":
        return "jerv"
    if sender == "motion":
        return "motion"
    return "task" if sender.startswith("workflow:") else "owner"


def live_stream(camera_id: str) -> str:
    """The camera's go2rtc stream name (the camaudio restream's own naming)."""
    return f"cam_{camera_id}"


class CastService:
    def __init__(
        self,
        maker: async_sessionmaker,
        blobs: BlobStore,
        sidecar: Sidecar,
        activity: ActivityLog | None = None,
    ) -> None:
        self._maker = maker
        self._blobs = blobs
        self._activity = activity
        self.screens = Screens(sidecar)
        self._live: dict[str, LiveUp] = {}
        #: (notice, TV) pairs taken down one TV at a time: the notice stays open for the rest,
        #: so the record alone would still read them up. In memory like `_live`.
        self._ended: set[tuple[str, str]] = set()
        #: Live notices another cast of ours took the place of on some TV, newest last: how a
        #: door visit tells "handed on" from "taken off" (`cameras.door_cast`). In memory.
        self._handed: dict[str, str] = {}
        #: (notice, TV) -> when and how the sidecar first saw it gone from the screen.
        self._gone: dict[tuple[str, str], tuple[datetime, str]] = {}
        #: The same, seen gone but not for long enough yet to say so: (first, last, why).
        self._doubt: dict[tuple[str, str], tuple[datetime, datetime, str]] = {}

    async def tvs(self) -> dict[str, Any]:
        return await self.screens.list()

    async def send(
        self,
        *,
        sender: str,
        title: str,
        body: str,
        picture: bytes | None,
        tv_ids: list[str],
        seconds: int,
        meta: str,
        frame: bytes | None = None,
        replace: bool = False,
    ) -> CastView:
        """`frame` is a picture the phone drew whole (a photo with the words placed over it);
        without one, the box draws the frame from `title`, `body` and `picture`. `replace`
        lets it take the place of the box's own notice still up on a TV (an update)."""
        title, body = title.strip(), body.strip()
        if not title:
            raise CastRefused("bad_field", field="title", want="1-120 bytes")
        if len(title.encode()) > TITLE_MAX:
            raise CastRefused("too_long", field="title", max_bytes=TITLE_MAX)
        if len(body.encode()) > BODY_MAX:
            raise CastRefused("too_long", field="body", max_bytes=BODY_MAX)
        if not tv_ids:
            raise CastRefused("no_tvs")
        seconds = max(SECONDS_MIN, min(SECONDS_MAX, seconds))
        await self.sweep()
        try:
            if frame is not None:
                png = await asyncio.to_thread(F.take, frame)
            else:
                png = await asyncio.to_thread(F.render, title, body, picture, meta=meta)
        except F.FrameError:
            raise CastRefused("bad_picture", status=415) from None
        return await self._deliver(
            sender,
            title,
            body,
            png,
            seconds,
            tv_ids,
            lambda tv, name: self.screens.frame(tv, name, png, seconds, title, replace),
        )

    async def play(
        self,
        *,
        sender: str,
        title: str,
        poster: bytes,
        clip: bytes | Path,
        clip_seconds: float,
        tv_ids: list[str],
        replace: bool = False,
        loop: bool = False,
    ) -> CastView:
        """A notice with sound or motion (K3): `clip` is the MP4 the TVs play to its end (a file is
        streamed to each TV's sidecar upload from disk), and
        `poster` the still the record and the Sent list show for it. `loop` starts it over each
        time it ends, until it is stopped or `LOOP_SECONDS_MAX` runs out."""
        title = title.strip()
        if not title or len(title.encode()) > TITLE_MAX:
            raise CastRefused("bad_field", field="title", want="1-120 bytes")
        if not tv_ids:
            raise CastRefused("no_tvs")
        seconds = max(SECONDS_MIN, min(CLIP_SECONDS_MAX, math.ceil(clip_seconds) + CLIP_TAIL_S))
        if loop:
            seconds = LOOP_SECONDS_MAX
        await self.sweep()
        try:
            png = await asyncio.to_thread(F.take, poster)
        except F.FrameError:
            raise CastRefused("bad_picture", status=415) from None
        return await self._deliver(
            sender,
            title,
            "",
            png,
            seconds,
            tv_ids,
            lambda tv, name: self.screens.clip(tv, name, clip, seconds, title, replace, loop),
        )

    async def youtube(
        self,
        *,
        sender: str,
        title: str,
        poster: bytes,
        video_id: str,
        seconds: int,
        tv_ids: list[str],
        replace: bool = False,
        loop: bool = False,
    ) -> CastView:
        """A YouTube video, live or not, in each TV's own YouTube app: `poster` is the still the
        record and the Sent list show for it, and `seconds` when the box quits it if it is
        still our video on the screen. `loop` starts it over each time it ends."""
        title = title.strip()
        if not title or len(title.encode()) > TITLE_MAX:
            raise CastRefused("bad_field", field="title", want="1-120 bytes")
        if not tv_ids:
            raise CastRefused("no_tvs")
        seconds = max(SECONDS_MIN, min(YOUTUBE_SECONDS_MAX, seconds))
        await self.sweep()
        try:
            png = await asyncio.to_thread(F.take, poster)
        except F.FrameError:
            raise CastRefused("bad_picture", status=415) from None
        return await self._deliver(
            sender,
            title,
            "",
            png,
            seconds,
            tv_ids,
            lambda tv, name: self.screens.youtube(tv, name, video_id, seconds, replace, loop),
        )

    async def live(
        self,
        *,
        sender: str,
        camera_id: str,
        camera_name: str,
        poster: bytes | None,
        seconds: int,
        tv_ids: list[str],
        meta: str = "",
        replace: str | bool | None = None,
        actor: Actor | None = None,
    ) -> CastView:
        """A camera's live picture on each TV (LAN_CAMERAS_PLAN.md W3d): the sidecar relays the
        camera's restream, so the box sends only the stream's name. `poster` is the still the
        record shows; without one a plain card is drawn. `replace` is a live notice of ours to
        take the place of on the TVs it is up on (Cameras' +5 min); each TV that takes the new
        one leaves the old. `True` takes the place of whatever the box has up (jerv's update
        over its own still)."""
        title = f"{camera_name} · live"
        if not tv_ids:
            raise CastRefused("no_tvs")
        seconds = max(SECONDS_MIN, min(LIVE_SECONDS_MAX, seconds))
        old = self._live.get(replace) if isinstance(replace, str) else None
        if isinstance(replace, str) and old is None:
            raise CastRefused("not_live", status=404)
        await self.sweep()
        try:
            if poster is not None:
                png = await asyncio.to_thread(F.take, poster)
            else:
                png = await asyncio.to_thread(
                    F.render, title, "Live from the camera", None, meta=meta
                )
        except F.FrameError:
            raise CastRefused("bad_picture", status=415) from None
        stream = live_stream(camera_id)
        view = await self._deliver(
            sender,
            title,
            "",
            png,
            seconds,
            tv_ids,
            lambda tv, name: self.screens.live(
                tv,
                name,
                stream,
                seconds,
                title,
                old.casts.get(tv) if old else replace is True,
            ),
        )
        up = {t.tv_id: t.cast_id for t in view.tvs if t.cast_id and t.outcome in UP}
        if up:
            # Again now that it is recorded: a live cast to the same TV that finished in the
            # meantime would otherwise list that TV twice.
            for gone in self._forget_live(set(up), view.id):
                await self._mark_stopped(gone)
            self._live[view.id] = LiveUp(
                notice_id=view.id,
                camera_id=camera_id,
                camera_name=camera_name,
                sender=sender,
                until=view.created_at + timedelta(seconds=seconds),
                casts=up,
                tv_names={t.tv_id: t.name for t in view.tvs if t.tv_id in up},
            )
        await self._log_live(
            view,
            camera_id,
            camera_name,
            seconds,
            extend=old is not None and old.camera_id == camera_id,
            actor=actor,
        )
        return view

    async def _log_live(
        self,
        view: CastView,
        camera_id: str,
        camera_name: str,
        seconds: int,
        *,
        extend: bool,
        actor: Actor | None = None,
    ) -> None:
        """Every live cast, by hand, by jerv or by the door's own switch, is a row in the
        camera's Activity (the approved mock): the TVs it went up on, for how long, and the
        ones that didn't take it. `actor` is who did it when that is not the sender: the owner
        giving the door's cast more time keeps its sender. Never fails the cast."""
        if self._activity is None:
            return
        up = [t.name for t in view.tvs if t.cast_id and t.outcome in UP]
        missed = [f"{t.name}: {t.why or t.outcome}" for t in view.tvs if t.outcome not in UP]
        mins = f"{seconds // 60}:{seconds % 60:02d}"
        said = f"On {', '.join(up)} for {mins}" if up else "No TV took it"
        try:
            await self._activity.record(
                _OWNER,
                ActivityEntry(
                    camera_id=camera_id,
                    camera_name=camera_name,
                    kind="cast",
                    actor=actor or sender_actor(view.sender),
                    action="extend" if extend else "live",
                    ok=bool(up),
                    detail="; ".join([said, *missed])[:500],
                ),
            )
        except Exception:  # noqa: BLE001 — the record never fails the cast
            log.warning("cast.activity_failed", notice=view.id, exc_info=True)

    def _forget_live(self, tvs: set[str], keep: str) -> list[str]:
        """A cast that went up on a TV replaced whatever live picture the box had there
        (only our own could be, the gate refusing anything else), so that TV leaves it.
        Returns the live casts that no TV holds any more."""
        emptied: list[str] = []
        for nid, up in list(self._live.items()):
            if nid == keep or not (tvs & set(up.casts)):
                continue
            left = {k: v for k, v in up.casts.items() if k not in tvs}
            self._handed[nid] = keep
            if left:
                self._live[nid] = dc_replace(up, casts=left)
            else:
                del self._live[nid]
                emptied.append(nid)
        while len(self._handed) > HANDED_KEPT:
            del self._handed[next(iter(self._handed))]
        return emptied

    def handed_on(self, notice_id: str) -> bool:
        """Whether another of our casts took this live one's place on a TV."""
        return notice_id in self._handed

    def live_now(self, now: datetime | None = None) -> list[LiveUp]:
        """The live pictures still within their time, newest first. One the owner took down,
        or that a TV dropped on its own, may linger here until its time is up."""
        now = now or datetime.now(UTC)
        for k in [k for k, v in self._live.items() if v.until <= now]:
            del self._live[k]
        return sorted(self._live.values(), key=lambda v: v.until, reverse=True)

    async def _deliver(
        self,
        sender: str,
        title: str,
        body: str,
        png: bytes,
        seconds: int,
        tv_ids: list[str],
        cast_one: Callable[[str, str], Awaitable[TvOutcome]],
    ) -> CastView:
        """Record the notice, cast it to each TV at once, and record how each took it."""
        names = {str(t["id"]): str(t.get("name") or "TV") for t in (await self.tvs())["tvs"]}
        sha = await self._blobs.put(png)
        async with scoped_session(self._maker, _OWNER) as s:
            notice_id = (
                await s.execute(
                    text(
                        """
                        INSERT INTO app.cast_notice (sender, title, body, frame_sha256, seconds)
                        VALUES (:sender, :title, :body, :sha, :seconds) RETURNING id
                        """
                    ),
                    {
                        "sender": sender,
                        "title": title,
                        "body": body,
                        "sha": sha,
                        "seconds": seconds,
                    },
                )
            ).scalar_one()
            await s.commit()
        unique = list(dict.fromkeys(tv_ids))
        outcomes = await asyncio.gather(*(self._one(cast_one, tv, names.get(tv)) for tv in unique))
        async with scoped_session(self._maker, _OWNER) as s:
            for o in outcomes:
                await s.execute(
                    text(
                        """
                        INSERT INTO app.cast_notice_tv
                            (notice_id, tv_id, tv_name, outcome, why, cast_id)
                        VALUES (:n, :tv, :name, :outcome, :why, :cast_id)
                        """
                    ),
                    {
                        "n": notice_id,
                        "tv": o.tv_id,
                        "name": o.name,
                        "outcome": o.outcome,
                        "why": o.why,
                        "cast_id": o.cast_id,
                    },
                )
            await s.commit()
        for gone in self._forget_live(
            {o.tv_id for o in outcomes if o.outcome in UP}, str(notice_id)
        ):
            await self._mark_stopped(gone)
        log.info(
            "cast.sent",
            notice=str(notice_id),
            sender=sender,
            outcomes={o.tv_id: o.outcome for o in outcomes},
        )
        view = await self.get(str(notice_id))
        assert view is not None
        return view

    @staticmethod
    async def _one(
        cast_one: Callable[[str, str], Awaitable[TvOutcome]], tv_id: str, name: str | None
    ) -> TvOutcome:
        if name is None:
            return TvOutcome(tv_id, "TV", "skipped", NOT_ON_NETWORK)
        return await cast_one(tv_id, name)

    async def get(self, notice_id: str) -> CastView | None:
        views = await self._read("WHERE n.id = CAST(:id AS uuid)", {"id": notice_id})
        return views[0] if views else None

    async def history(self, limit: int) -> list[CastView]:
        return await self._read(
            "WHERE n.id IN (SELECT id FROM app.cast_notice ORDER BY created_at DESC LIMIT :limit)",
            {"limit": limit},
        )

    async def _read(self, where: str, params: dict[str, Any]) -> list[CastView]:
        async with scoped_session(self._maker, _OWNER) as s:
            rows = (
                await s.execute(
                    text(
                        f"""
                        SELECT n.id, n.sender, n.title, n.body, n.seconds, n.created_at,
                               n.stopped_at, t.tv_id, t.tv_name, t.outcome, t.why, t.cast_id
                        FROM app.cast_notice n
                        LEFT JOIN app.cast_notice_tv t ON t.notice_id = n.id
                        {where}
                        ORDER BY n.created_at DESC, t.tv_name
                        """
                    ),
                    params,
                )
            ).all()
        views: dict[str, CastView] = {}
        for r in rows:
            key = str(r.id)
            if key not in views:
                views[key] = CastView(
                    key, r.sender, r.title, r.body, r.seconds, r.created_at, r.stopped_at
                )
            if r.tv_id is not None:
                views[key].tvs.append(TvOutcome(r.tv_id, r.tv_name, r.outcome, r.why, r.cast_id))
        return list(views.values())

    async def frame(self, notice_id: str) -> bytes | None:
        async with scoped_session(self._maker, _OWNER) as s:
            sha = (
                await s.execute(
                    text("SELECT frame_sha256 FROM app.cast_notice WHERE id = CAST(:id AS uuid)"),
                    {"id": notice_id},
                )
            ).scalar_one_or_none()
        return await self._blobs.get(str(sha)) if sha else None

    async def stop(self, notice_id: str, tv_ids: list[str] | None = None) -> dict[str, bool] | None:
        """Take it down: quit the notice on every TV still showing it, or on `tv_ids` alone
        (then the notice stays open for the rest). A TV somebody took over since is left
        alone (the sidecar checks the cast is still its own)."""
        view = await self.get(notice_id)
        if view is None:
            return None
        stopped: dict[str, bool] = {}
        for tv in view.tvs:
            if tv.cast_id is None or (tv_ids is not None and tv.tv_id not in tv_ids):
                continue
            stopped[tv.tv_id] = await self.screens.stop(tv.tv_id, tv.cast_id)
        if tv_ids is not None:
            # Quit or taken over since, it is no longer ours on that TV either way.
            self._ended.update((notice_id, t) for t in stopped)
            # Stopped TV by TV off every TV it reached: closed, as one stop of them all would.
            if all((notice_id, t.tv_id) in self._ended for t in view.tvs if t.cast_id):
                self._live.pop(notice_id, None)
                await self._mark_stopped(notice_id)
                return stopped
            up = self._live.get(notice_id)
            if up is not None:
                left = {k: v for k, v in up.casts.items() if k not in tv_ids}
                if left:
                    self._live[notice_id] = dc_replace(up, casts=left)
                else:
                    self._live.pop(notice_id, None)
            return stopped
        self._live.pop(notice_id, None)
        await self._mark_stopped(notice_id)
        return stopped

    async def volume(self, notice_id: str, tv_id: str, level: int | None) -> VolumeOut | None:
        """The volume (0-100) of a TV this notice went to, read, or set to `level`. Only while
        the notice is still the one on its screen: the volume is the set's own, whatever app
        plays, so it must never move under a show somebody else put on (the sidecar checks
        that, as it does for a stop). None for an unknown notice, or a TV it never reached."""
        view = await self.get(notice_id)
        if view is None:
            return None
        tv = next((t for t in view.tvs if t.tv_id == tv_id and t.cast_id), None)
        if tv is None or tv.cast_id is None:
            return None
        if view.stopped_at is not None or (notice_id, tv_id) in self._ended:
            return VolumeOut(set=False, volume=None, why="not_ours")
        out = await self.screens.volume(tv_id, tv.cast_id, None if level is None else level / 100)
        raw = out.get("volume")
        got = round(float(raw) * 100) if isinstance(raw, (int, float)) else None
        return VolumeOut(set=bool(out.get("set")), volume=got, why=str(out.get("why") or ""))

    async def control(
        self, notice_id: str, tv_id: str, op: str, seconds: float | None = None
    ) -> ControlOut | None:
        """A remote's button for the player of a TV this notice is on, under the volume's
        rule: only while the notice is still the one on that screen. None for an unknown
        notice, or a TV it never reached."""
        view = await self.get(notice_id)
        if view is None:
            return None
        tv = next((t for t in view.tvs if t.tv_id == tv_id and t.cast_id), None)
        if tv is None or tv.cast_id is None:
            return None
        if view.stopped_at is not None or (notice_id, tv_id) in self._ended:
            return ControlOut(done=False, why="not_ours", player={})
        out = await self.screens.control(tv_id, tv.cast_id, op, seconds)
        player = out.get("player")
        return ControlOut(
            done=bool(out.get("done")),
            why=str(out.get("why") or ""),
            player=_player_of({"reading": _as_reading(player)}),
        )

    async def now(self) -> list[NowUp]:
        """Every TV showing a cast of ours: the newest cast that went up on it (a later one
        replaced the rest), not taken down and still within its time. Newest first."""
        async with scoped_session(self._maker, _OWNER) as s:
            rows = (
                await s.execute(
                    text(
                        """
                        SELECT DISTINCT ON (t.tv_id) n.id, n.sender, n.title, n.created_at,
                               n.created_at + make_interval(secs => n.seconds) AS until,
                               n.stopped_at, t.tv_id, t.tv_name, t.cast_id
                        FROM app.cast_notice n
                        JOIN app.cast_notice_tv t ON t.notice_id = n.id
                        WHERE t.cast_id IS NOT NULL AND t.outcome IN ('shown', 'woke')
                        ORDER BY t.tv_id, n.created_at DESC, n.id DESC
                        """
                    )
                )
            ).all()
        at = datetime.now(UTC)
        live = {(k, tv) for k, v in self._live.items() if v.until > at for tv in v.casts}
        screens = await self._screens_now()
        out = []
        for r in rows:
            key = (str(r.id), r.tv_id)
            if r.stopped_at is not None or r.until <= at or key in self._ended:
                continue
            tv = screens.get(r.tv_id) if screens else None
            seen, why = _on_screen(tv, r)
            seen = self._settle(key, seen, why, at)
            # The TV's volume and player are only this cast's while it is on the screen:
            # otherwise they are whatever somebody else is watching.
            volume, fixed = _volume_of(tv) if seen == "yes" else (None, False)
            player = _player_of(tv if seen == "yes" else None)
            gone = self._gone.get(key)
            out.append(
                NowUp(
                    notice_id=key[0],
                    tv_id=r.tv_id,
                    tv_name=r.tv_name,
                    sender=r.sender,
                    title=r.title,
                    started_at=r.created_at,
                    until=r.until,
                    kind="live" if key in live else "cast",
                    # Once gone, gone: a reading that flickers back must not revive it.
                    on_screen="no" if gone else seen,
                    ended_at=gone[0] if gone else None,
                    ended_why=gone[1] if gone else None,
                    volume=volume,
                    volume_fixed=fixed,
                    **player,
                )
            )
        # A pair whose TV has a newer cast since can never be listed again.
        newest = {(str(r.id), r.tv_id) for r in rows}
        self._ended &= newest
        self._gone = {k: v for k, v in self._gone.items() if k in newest}
        self._doubt = {k: v for k, v in self._doubt.items() if k in newest}
        return sorted(out, key=lambda u: u.started_at, reverse=True)

    def _settle(self, key: tuple[str, str], seen: str, why: str, at: datetime) -> str:
        """Hold a reading of gone until it has lasted END_AFTER, then record the end."""
        if seen != "no":
            self._doubt.pop(key, None)
            return seen
        if key in self._gone:
            return seen
        # One reading is not enough: an ad break, a reconnect or a slow load can each read
        # gone for a moment, and an ended row never comes back. Only readings close
        # together count: one from before the phone went quiet says nothing about now.
        was = self._doubt.get(key)
        first = was[0] if was is not None and at - was[1] <= END_AFTER else at
        if at - first >= END_AFTER:
            self._doubt.pop(key, None)
            self._gone[key] = (first, why)
            return seen
        self._doubt[key] = (first, at, why)
        return "yes"

    async def _screens_now(self) -> dict[str, dict[str, Any]] | None:
        try:
            listed = await self.screens.list()
        except HTTPException:
            return None
        return {str(t.get("id")): t for t in listed.get("tvs", [])}

    async def _mark_stopped(self, notice_id: str) -> None:
        async with scoped_session(self._maker, _OWNER) as s:
            await s.execute(
                text(
                    "UPDATE app.cast_notice SET stopped_at = now()"
                    " WHERE id = CAST(:id AS uuid) AND stopped_at IS NULL"
                ),
                {"id": notice_id},
            )
            await s.commit()

    async def sweep(self) -> int:
        """Delete notices older than the week they are kept, with their frames, each blob only
        once `blob_refs` says nothing else holds the same bytes. Lazy, on every send and read,
        because nothing else touches these tables."""
        async with scoped_session(self._maker, _OWNER) as s:
            gone = (
                await s.execute(
                    text(
                        """
                        DELETE FROM app.cast_notice
                        WHERE created_at <= now()
                            - make_interval(secs => CAST(:keep AS double precision))
                        RETURNING frame_sha256
                        """
                    ),
                    {"keep": KEEP_S},
                )
            ).all()
            shas = {str(r.frame_sha256) for r in gone}
            free = [sha for sha in shas if not await blob_referenced(s, sha)]
            await s.commit()
        for sha in free:
            await self._blobs.delete(sha)
        return len(gone)
