"""Motion zones, their rules, a camera's detection settings, and the rules engine that turns
what a camera saw into one outcome (docs/plans/LAN_CAMERAS_PLAN.md W3b).

The owner has not reviewed the motion design yet, so the rules are data: pydantic models
stored as JSON (a zone's `rule`, a camera's `settings`), validated on the way in and on the
way out, so a change to what a rule can say is a model change and no migration. A stored
value the model no longer accepts reads as the defaults rather than failing detection.

The engine is pure: detections, zones, settings and the camera's situation (the time, where
it points, what fired already today) go in; one `Verdict` comes out. Zones are percent of
the picture (0-100 on each axis, y down), drawn on the camera's watch view, and an object
counts where it stands: the bottom-center of its box (the Frigate convention, so a zone is
drawn on the ground, not the air above it). Ignore zones are tested before watch zones.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, tzinfo
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

ObjectClass = Literal[
    "person", "vehicle", "animal", "package", "motion", "knock", "doorbell", "speech"
]
# What the camera's microphone hears (DOOR_TALK_PLAN.md A2): no place in the picture, so a
# sound matches only a watch zone that names it, no ignore zone masks it, and it has no dwell.
SOUND_CLASSES: frozenset[str] = frozenset({"knock", "doorbell", "speech"})
# What a watch zone does with a hit: wake jerv with the still, tell the owner's phone
# straight away with no jerv, or only log it.
Action = Literal["wake_jerv", "notify", "log"]
# What happens to an alert in the camera's quiet hours.
QuietMode = Literal["jerv_decides", "log_only", "as_usual"]
ZoneKind = Literal["watch", "ignore"]
Outcome = Literal["dropped", "logged", "notify", "wake"]

OUTCOME_RANK: dict[Outcome, int] = {"dropped": 0, "logged": 1, "notify": 2, "wake": 3}

# Why motion was dropped, or why an alert was turned into a log line. The order is how far
# through the checks the motion got, so of several detections the event keeps the reason of
# the one that came closest to alerting (the most useful one to read when tuning a zone).
REASONS = (
    "disabled",
    "unreachable",
    "no_watch_view",
    "camera_moving",
    "off_watch_view",
    "no_zones",
    "nothing_found",
    "low_confidence",
    "too_small",
    "ignore_zone",
    "outside_zones",
    "class_not_watched",
    "outside_hours",
    "too_short",
    "quiet_hours",
    "repeat",
    "daily_cap",
)
Reason = Literal[
    "disabled",
    "unreachable",
    "no_watch_view",
    "camera_moving",
    "off_watch_view",
    "no_zones",
    "nothing_found",
    "low_confidence",
    "too_small",
    "ignore_zone",
    "outside_zones",
    "class_not_watched",
    "outside_hours",
    "too_short",
    "quiet_hours",
    "repeat",
    "daily_cap",
]

MAX_ZONE_POINTS = 32
MAX_ZONES_PER_VIEW = 16
# A sighting not seen again for this long has left: its dwell clock starts over.
PRESENCE_GAP_S = 15.0

_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

Pct = Annotated[float, Field(ge=0, le=100)]
# A cast sidecar TV id (its Chromecast uuid), as the Cast sheet sends it.
TvId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")]


class Hours(BaseModel):
    """A daily window in the owner's time zone, `HH:MM` to `HH:MM`. An end before the start
    runs past midnight (23:00-06:30); equal ends are the whole day."""

    model_config = ConfigDict(extra="forbid")
    start: str
    end: str

    @field_validator("start", "end")
    @classmethod
    def _clock(cls, value: str) -> str:
        if not _CLOCK.match(value):
            raise ValueError("a time is HH:MM, 00:00 to 23:59")
        return value

    def contains(self, at: time) -> bool:
        start, end = _parse(self.start), _parse(self.end)
        if start == end:
            return True
        if start < end:
            return start <= at < end
        return at >= start or at < end


def _parse(clock: str) -> time:
    hour, minute = clock.split(":")
    return time(int(hour), int(minute))


class WatchRule(BaseModel):
    """What a watch zone alerts on, for how long it must stay, when, and who hears."""

    model_config = ConfigDict(extra="forbid")
    classes: list[ObjectClass] = Field(default_factory=lambda: ["person"], max_length=8)
    min_dwell_s: float = Field(default=0, ge=0, le=600)
    hours: Hours | None = None
    action: Action = "wake_jerv"
    # An alert from this zone may have the door agent answer (DOOR_TALK_PLAN.md A3b), on a
    # camera whose `answer_door` is on: a zone at the door, with a dwell so a quick drop-off
    # that never knocks stays quiet.
    answer: bool = False


class IgnoreRule(BaseModel):
    """What an ignore zone drops: everything (None), or only some classes, so a street can
    drop cars while a person walking up from it still counts."""

    model_config = ConfigDict(extra="forbid")
    classes: list[ObjectClass] | None = None

    @field_validator("classes")
    @classmethod
    def _no_sounds(cls, value: list[ObjectClass] | None) -> list[ObjectClass] | None:
        # A sound has no place in the picture for an ignore zone to cover.
        if value is not None and SOUND_CLASSES & set(value):
            raise ValueError("an ignore zone covers a place in the picture, not a sound")
        return value


class PackageRule(BaseModel):
    """Package drop-offs at one camera's door (W3g): when a visit ends (no person seen for
    `gone_after_s`), a still from before it is compared with one from after, over the door
    area, and jerv confirms a package from the pair. Off until the owner turns it on."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    # The saved view the door is seen from; None: the camera's watch view.
    view_id: str | None = Field(default=None, max_length=64)
    # The zone on that view that is the door area; None: every watch zone on it (or, with
    # none, the whole picture).
    zone_id: str | None = Field(default=None, max_length=64)
    gone_after_s: int = Field(default=60, ge=15, le=900)
    # Tell again if a package is still there after this many hours (None: never).
    still_out_after_h: int | None = Field(default=None, ge=1, le=24)
    # Tell when a later look finds it gone.
    tell_taken: bool = False


FollowClass = Literal["person", "vehicle", "animal"]
FollowMode = Literal["smooth", "views"]


class FollowRule(BaseModel):
    """A pan/tilt camera following what it sees from its watch view, then going back
    (W3h, `cameras.follow`). Off until the owner turns it on. The motor numbers are guesses
    until the cameras arrive (W2): the Pan v3's step speed is known only second-hand, so the
    pace is slow and a camera measured slower than `slow_move_s` follows by saved views."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    classes: list[FollowClass] = Field(default_factory=lambda: ["person"], min_length=1)
    # smooth: small moves that keep the box near the middle; views: a jump to the saved view
    # nearest where it is.
    mode: FollowMode = "smooth"
    max_follow_s: int = Field(default=90, ge=10, le=600)
    # Nothing followed seen for this long: back to the watch view.
    return_after_s: int = Field(default=10, ge=3, le=120)
    move_every_s: float = Field(default=2.0, ge=0.5, le=10)
    # After a move, frames are not read for this long: the picture is still swinging.
    settle_s: float = Field(default=1.5, ge=0.3, le=10)
    # A move that takes longer than this, start to stop, makes the camera follow by views.
    slow_move_s: float = Field(default=4.0, ge=1, le=20)
    # The box's centre may sit this far from the middle (percent of the picture, each axis)
    # before the camera moves.
    dead_zone_pct: float = Field(default=15, ge=5, le=40)
    # How much of each axis's travel one picture spans: the Pan v3 is about 360 degrees of
    # pan and 180 of tilt behind a lens of roughly 90 by 50.
    fov_pan_pct: float = Field(default=25, ge=5, le=100)
    fov_tilt_pct: float = Field(default=30, ge=5, le=100)

    @field_validator("classes")
    @classmethod
    def _once(cls, value: list[FollowClass]) -> list[FollowClass]:
        return list(dict.fromkeys(value))


class DetectionSettings(BaseModel):
    """One camera's detection settings. Everything the PWA's settings page sets."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    # 0 ignores small or unsure things; 100 takes nearly anything. Also how big a change the
    # stream's frame differencer counts as motion (`framediff.threshold`).
    sensitivity: int = Field(default=50, ge=0, le=100)
    # Ask the object detector what moved (person, vehicle, animal). On by default; it only
    # runs where the box has one (the rapidocr sidecar's YOLOX-nano), and without one, or
    # with this off, motion counts as class "motion".
    detector: bool = True
    quiet_hours: Hours | None = None
    quiet_mode: QuietMode = "jerv_decides"
    # No second alert from the same zone within this many seconds (0: no limit).
    repeat_s: int = Field(default=300, ge=0, le=3600)
    # jerv is woken at most this many times a day, then hits are only logged until midnight.
    daily_wake_cap: int = Field(default=20, ge=0, le=500)
    # How long motion events are kept.
    retention_days: int = Field(default=7, ge=1, le=90)
    # Keep the still of dropped motion for a day, so a miss can be checked.
    keep_dropped_stills: bool = True
    # How long the camera's looks, moves and stills are kept (the camera log).
    history_days: int = Field(default=30, ge=1, le=365)
    # Listen at the door for a knock, a doorbell or speech (DOOR_TALK_PLAN.md A2): each one
    # goes through the zones like motion. Nothing heard is kept.
    listen: bool = False
    # The door agent answers an alert from a zone that asks it to (`WatchRule.answer`): this
    # is the camera's Outside switch (§6b). It waits `answer_wait_s` for the owner to choose
    # (Let jerv answer, Talk myself) and then answers itself; 0 answers at once.
    answer_door: bool = False
    answer_wait_s: int = Field(default=20, ge=0, le=120)
    # Send the camera back to its watch view after this long without a move (None: never).
    return_after_s: int | None = Field(default=120, ge=30, le=3600)
    packages: PackageRule = Field(default_factory=PackageRule)
    follow: FollowRule = Field(default_factory=FollowRule)
    # A person in a watch zone puts this camera live on these TVs, with no card: the switch
    # is the owner's standing okay (LAN_CAMERAS_PLAN.md W3e, `cameras.door_cast`).
    cast_live: bool = False
    cast_tvs: list[TvId] = Field(default_factory=list, max_length=16)

    @property
    def min_confidence(self) -> float:
        return round(0.8 - 0.5 * self.sensitivity / 100, 3)

    @property
    def min_area_pct(self) -> float:
        """The smallest box (percent of the picture's area) that counts."""
        return round(2.0 * (100 - self.sensitivity) / 100, 3)


def read_settings(raw: object) -> DetectionSettings:
    """A stored settings value, or the defaults for one the model no longer accepts."""
    try:
        return DetectionSettings.model_validate(raw if isinstance(raw, dict) else {})
    except ValidationError:
        return DetectionSettings()


def read_rule(kind: ZoneKind, raw: object) -> WatchRule | IgnoreRule:
    model: type[WatchRule] | type[IgnoreRule] = WatchRule if kind == "watch" else IgnoreRule
    try:
        return model.model_validate(raw if isinstance(raw, dict) else {})
    except ValidationError:
        return model()


def check_polygon(points: Sequence[Sequence[float]]) -> list[tuple[float, float]]:
    """A zone's corners, each `[x, y]` in percent; three to `MAX_ZONE_POINTS` of them."""
    if not 3 <= len(points) <= MAX_ZONE_POINTS:
        raise ValueError(f"a zone has 3 to {MAX_ZONE_POINTS} corners")
    out: list[tuple[float, float]] = []
    for point in points:
        if len(point) != 2:
            raise ValueError("a corner is [x, y]")
        x, y = float(point[0]), float(point[1])
        if not (0 <= x <= 100 and 0 <= y <= 100):
            raise ValueError("a corner is in percent of the picture, 0 to 100")
        out.append((x, y))
    if abs(_area(out)) < 0.01:
        raise ValueError("a zone needs some area")
    return out


def _area(points: Sequence[tuple[float, float]]) -> float:
    return 0.5 * sum(
        x1 * y2 - x2 * y1
        for (x1, y1), (x2, y2) in zip(points, [*points[1:], points[0]], strict=True)
    )


def point_in_polygon(x: float, y: float, polygon: Sequence[tuple[float, float]]) -> bool:
    """Even-odd ray cast. A point on an edge counts as inside, so a zone drawn edge to edge
    with the frame still takes a foot on the frame's bottom row."""
    inside = False
    n = len(polygon)
    for i in range(n):
        (x1, y1), (x2, y2) = polygon[i], polygon[(i + 1) % n]
        if _on_segment(x, y, x1, y1, x2, y2):
            return True
        if (y1 > y) != (y2 > y):
            cross = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < cross:
                inside = not inside
    return inside


def _on_segment(x: float, y: float, x1: float, y1: float, x2: float, y2: float) -> bool:
    if abs((x2 - x1) * (y - y1) - (y2 - y1) * (x - x1)) > 1e-9:
        return False
    return min(x1, x2) - 1e-9 <= x <= max(x1, x2) + 1e-9 and (
        min(y1, y2) - 1e-9 <= y <= max(y1, y2) + 1e-9
    )


@dataclass(frozen=True)
class Box:
    """A box in percent of the picture: left, top, width, height."""

    x: float
    y: float
    w: float
    h: float

    @property
    def foot(self) -> tuple[float, float]:
        return (self.x + self.w / 2, self.y + self.h)

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.w / 2, self.y + self.h / 2)

    @property
    def area_pct(self) -> float:
        return self.w * self.h / 100


@dataclass(frozen=True)
class Detection:
    """One thing seen. A box of None is motion the camera reported with no place in the
    picture (its own motion alarm): it can match any watch zone that takes "motion", and no
    ignore zone can place it."""

    cls: ObjectClass
    confidence: float
    box: Box | None = None


@dataclass(frozen=True)
class Zone:
    id: str
    name: str
    kind: ZoneKind
    points: tuple[tuple[float, float], ...]
    rule: WatchRule | IgnoreRule

    def holds(self, detection: Detection) -> bool:
        if detection.box is None:
            return self.kind == "watch"
        return point_in_polygon(*detection.box.foot, self.points)


@dataclass(frozen=True)
class Sighting:
    """When a class was first and last seen in a watch zone, for the dwell check."""

    first: datetime
    last: datetime


PresenceKey = tuple[str, str]


@dataclass(frozen=True)
class Situation:
    """Everything about the moment the engine needs besides the detections."""

    now: datetime
    tz: tzinfo
    has_watch_view: bool
    at_watch_view: bool
    moving: bool = False
    woken_today: int = 0
    # The last alert (notify or wake) from each zone, by zone id.
    last_alert: Mapping[str, datetime] = field(default_factory=dict)
    presence: Mapping[PresenceKey, Sighting] = field(default_factory=dict)


@dataclass(frozen=True)
class Verdict:
    outcome: Outcome
    reason: Reason | None = None
    zone: Zone | None = None
    detection: Detection | None = None
    # The alert falls in quiet hours (jerv is told, and decides).
    quiet: bool = False
    classes: tuple[str, ...] = ()
    presence: Mapping[PresenceKey, Sighting] = field(default_factory=dict)


def gate(settings: DetectionSettings, situation: Situation) -> Reason | None:
    """The checks that need no picture: a camera that fails one is not even looked at."""
    if not settings.enabled:
        return "disabled"
    if not situation.has_watch_view:
        return "no_watch_view"
    if situation.moving:
        return "camera_moving"
    if not situation.at_watch_view:
        return "off_watch_view"
    return None


def motion_in_view(regions: Sequence[Box], zones: Sequence[Zone]) -> bool:
    """Whether any frame-difference region lies outside every ignore zone that takes all
    classes: the motion mask, applied before any detector runs. A region counts where its
    box stands, as a detection does (`Zone.holds`), so the mask and the ignore check after
    the detector never disagree about the same box. Ignore zones limited to some classes
    need a detector to tell, so they leave the region in."""
    masks = [z for z in zones if z.kind == "ignore" and _ignores_everything(z)]
    return any(not any(point_in_polygon(*r.foot, z.points) for z in masks) for r in regions)


def _ignores_everything(zone: Zone) -> bool:
    return isinstance(zone.rule, IgnoreRule) and zone.rule.classes is None


def _ignored_by(detection: Detection, zone: Zone) -> bool:
    if zone.kind != "ignore" or detection.box is None or not zone.holds(detection):
        return False
    classes = zone.rule.classes if isinstance(zone.rule, IgnoreRule) else None
    return classes is None or detection.cls in classes


@dataclass(frozen=True)
class _Try:
    rank: int
    reason: Reason | None
    zone: Zone | None
    detection: Detection
    action: Action | None = None


def _furthest(tries: Sequence[_Try]) -> _Try:
    return max(tries, key=lambda t: t.rank)


def _rank(reason: Reason) -> int:
    return REASONS.index(reason)


def track(
    presence: Mapping[PresenceKey, Sighting],
    seen: Sequence[PresenceKey],
    now: datetime,
    gap_s: float = PRESENCE_GAP_S,
) -> dict[PresenceKey, Sighting]:
    """The presence map after this frame: what is seen keeps its first sighting (or starts
    one), and what has not been seen for `gap_s` is forgotten."""
    out = {k: s for k, s in presence.items() if (now - s.last).total_seconds() <= gap_s}
    for key in seen:
        old = out.get(key)
        out[key] = Sighting(first=old.first if old else now, last=now)
    return out


def evaluate(
    detections: Sequence[Detection],
    zones: Sequence[Zone],
    settings: DetectionSettings,
    situation: Situation,
) -> Verdict:
    """The one outcome for what the camera saw now."""
    stopped = gate(settings, situation)
    if stopped is not None:
        return Verdict("dropped", stopped, presence=situation.presence)
    watch = [z for z in zones if z.kind == "watch"]
    if not watch:
        return Verdict("dropped", "no_zones", presence=situation.presence)
    if not detections:
        return Verdict("dropped", "nothing_found", presence=situation.presence)
    local = situation.now.astimezone(situation.tz).time()
    ignore = [z for z in zones if z.kind == "ignore"]
    # What left long ago is forgotten first, so its dwell clock starts over.
    fresh = track(situation.presence, [], situation.now)
    misses: list[_Try] = []
    hits: list[_Try] = []
    seen: list[PresenceKey] = []
    for det in detections:
        miss, acted = _try_one(det, watch, ignore, settings, situation, fresh, local, seen)
        misses.append(miss)
        hits += acted
    presence = track(fresh, seen, situation.now)
    if not hits:
        best = _furthest(misses)
        return Verdict(
            "dropped",
            best.reason,
            best.zone,
            best.detection,
            classes=_classes(best.detection, detections),
            presence=presence,
        )
    # Every hit goes through the limits, and the strongest that survives is the outcome: a
    # zone held back by its repeat limit must not swallow another zone's alert.
    limited = [
        (
            _limit(
                h.action or "log",
                h.zone,
                h.detection,
                settings,
                situation,
                local,
                _classes(h.detection, detections),
                presence,
            ),
            h,
        )
        for h in hits
        if h.zone is not None
    ]
    verdict, _ = max(
        limited,
        key=lambda vh: (
            OUTCOME_RANK[vh[0].outcome],
            _ACTION_ORDER[vh[1].action or "log"],
            vh[1].detection.confidence,
        ),
    )
    return verdict


_ACTION_ORDER: dict[Action, int] = {"log": 0, "notify": 1, "wake_jerv": 2}


def _classes(det: Detection, detections: Sequence[Detection]) -> tuple[str, ...]:
    """Everything seen, the verdict's own detection's class first: what the alert names."""
    return (det.cls, *sorted({d.cls for d in detections} - {det.cls}))


def _try_one(
    det: Detection,
    watch: Sequence[Zone],
    ignore: Sequence[Zone],
    settings: DetectionSettings,
    situation: Situation,
    presence: Mapping[PresenceKey, Sighting],
    local: time,
    seen: list[PresenceKey],
) -> tuple[_Try, list[_Try]]:
    """How far one detection got, and each watch zone it hit (one per zone, unlimited)."""
    sound = det.cls in SOUND_CLASSES
    # A sound's score already cleared its own floor (`audio.tagger.DOOR_SOUNDS`); the
    # picture's sensitivity says nothing about it.
    if not sound and det.confidence < settings.min_confidence:
        return _Try(_rank("low_confidence"), "low_confidence", None, det), []
    if det.box is not None and det.box.area_pct < settings.min_area_pct:
        return _Try(_rank("too_small"), "too_small", None, det), []
    masked = next((z for z in ignore if _ignored_by(det, z)), None)
    if masked is not None:
        return _Try(_rank("ignore_zone"), "ignore_zone", masked, det), []
    inside = [z for z in watch if z.holds(det)]
    if not inside:
        return _Try(_rank("outside_zones"), "outside_zones", None, det), []
    best = _Try(_rank("class_not_watched"), "class_not_watched", inside[0], det)
    actions: list[_Try] = []
    for zone in inside:
        rule = zone.rule
        if not isinstance(rule, WatchRule) or det.cls not in rule.classes:
            continue
        if rule.hours is not None and not rule.hours.contains(local):
            best = max(best, _Try(_rank("outside_hours"), "outside_hours", zone, det), key=_by)
            continue
        key = (zone.id, det.cls)
        seen.append(key)
        sighting = presence.get(key)
        first = sighting.first if sighting is not None else situation.now
        if not sound and (situation.now - first).total_seconds() < rule.min_dwell_s:
            best = max(best, _Try(_rank("too_short"), "too_short", zone, det), key=_by)
            continue
        actions.append(_Try(len(REASONS), None, zone, det, rule.action))
    return best, actions


def _by(t: _Try) -> int:
    return t.rank


def _limit(
    action: Action,
    zone: Zone,
    det: Detection,
    settings: DetectionSettings,
    situation: Situation,
    local: time,
    classes: tuple[str, ...],
    presence: Mapping[PresenceKey, Sighting],
) -> Verdict:
    """A hit, after quiet hours, the repeat limit and the daily cap have had their say."""

    def logged(reason: Reason | None, *, quiet: bool = False) -> Verdict:
        return Verdict("logged", reason, zone, det, quiet, classes, presence)

    if action == "log":
        return logged(None)
    quiet = settings.quiet_hours is not None and settings.quiet_hours.contains(local)
    if quiet and settings.quiet_mode == "log_only":
        return logged("quiet_hours", quiet=True)
    if quiet and settings.quiet_mode == "jerv_decides":
        # A zone set to tell the owner straight away goes through jerv at night instead.
        action = "wake_jerv"
    else:
        quiet = False
    last = situation.last_alert.get(zone.id)
    if (
        settings.repeat_s
        and last is not None
        and situation.now - last < timedelta(seconds=settings.repeat_s)
    ):
        return logged("repeat", quiet=quiet)
    if action == "wake_jerv":
        if situation.woken_today >= settings.daily_wake_cap:
            return logged("daily_cap", quiet=quiet)
        return Verdict("wake", None, zone, det, quiet, classes, presence)
    return Verdict("notify", None, zone, det, quiet, classes, presence)


def describe_hit(detection: Detection | None, zone: Zone | None) -> str:
    """'Person at Path & gate': the line a zone set to tell the owner straight away sends."""
    what = (detection.cls if detection is not None else "motion").capitalize()
    return f"{what} at {zone.name}" if zone is not None else what
