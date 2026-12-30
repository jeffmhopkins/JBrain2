"""`wifi_devices` / `wifi_device_history`: the Brain chat reads the home Wi-Fi watch.

The owner, 2026-12-29: "Brain conversations should be able to query the Wi-Fi devices status
and logs" (docs/plans/LAN_DEVICES_PLAN.md L7). Split the way the location reads are: one for
now (`home_status`'s shape: every watched device, its state and shares, and the watch's own
state), one for a window of one device's history (`location_history`'s shape: hours or local
days, up to 31). Text only, as `home_status` is: the Home network screen is the picture.

Read only, and only what the screens read: the devices the owner chose (`app.lan_devices`) and
their stretches online. Never the sidecar, so never a sweep, and never a device nobody chose:
the one route that names those (`POST /api/lan-devices/discover`) has no tool twin.

Whether a household's phones are home is location data, so both go through the location gate
(`locationtools.location_read_gate`): the owner in a chat holding `location`, read as the full
owner the tables' RLS asks for. Jerv doesn't get them: its location pass covers the owner's
own device alone, and these name everyone's, like `home_status`.

While location sharing is off or paused the present is hidden and the past kept, as the
location tools do (`locationtools._NOW_TOOLS`, owner 2026-12-23) and as the screen does: no
device is told as online or offline now, and history and shares run up to the last check that
looked, never past it.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from jbrain.agent.locationtools import (
    location_read_gate,
    read_window,
    told_duration,
    told_time,
)
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.lanwatch.devices import Device, Span, online_seconds
from jbrain.locations.appsource import ReadsSharing, switch_note

_DAY = timedelta(days=1)
# The screen's rules (frontend/src/screens/lanTime.ts), so the chat and the screen agree.
# A check every 30 s: past this a device online has missed one.
_MISSED = timedelta(seconds=75)
# The watch reports every round; a report older than this means the loop itself stopped.
_STALE = timedelta(seconds=150)
# The first stretch opens at the first check after it was added: found, not back.
_FIRST_CHECK = timedelta(seconds=90)
_HISTORY_DEFAULT_HOURS = 24.0
_HISTORY_MAX_HOURS = 31 * 24.0
# A flaky phone over a month can make hundreds; the answer lists the newest.
_STRETCHES_LISTED = 60
_SPAN_READ = 5000


def _now() -> datetime:
    # One seam, so tests can pin the clock their stretches are measured against.
    return datetime.now(UTC)


class LanReads(Protocol):
    async def list(self, ctx: SessionContext) -> list[Device]: ...

    async def spans(
        self,
        ctx: SessionContext,
        device_id: str,
        *,
        since: datetime,
        until: datetime | None = None,
        limit: int = 500,
    ) -> list[Span]: ...


class WatchReport(Protocol):
    """`lanwatch.watch.WatchStatus`: "ok", "failed" or "paused", when, and the last check
    that looked."""

    @property
    def state(self) -> str: ...

    @property
    def at(self) -> datetime: ...

    @property
    def checked_at(self) -> datetime | None: ...


class _Watch:
    """The watch as it stands now: its state, the line that tells it, and how far the box
    could see (`up_to`), past which nothing counts either way."""

    def __init__(self, state: str, line: str, up_to: datetime, checked: bool) -> None:
        self.state = state
        self.line = line
        self.up_to = up_to
        # No check that looked is known: an open stretch then ends where it was last seen.
        self.checked = checked

    @property
    def blind(self) -> bool:
        """Nobody's state now is known: the watch is paused, failing, or hasn't reported."""
        return self.state != "ok"


def _watch(report: WatchReport | None, paused: bool, now: datetime, tz: str | None) -> _Watch:
    checked = report.checked_at if report is not None else None
    up_to = min(now, checked) if checked is not None else now
    last = f" The last check that looked was {told_time(checked, tz)}." if checked else ""
    if paused or (report is not None and report.state == "paused"):
        return _Watch(
            "paused",
            "The watch is paused: location sharing is off, so the box isn't checking the Wi-Fi"
            f" and no device task runs. Nobody's state now is known.{last}",
            up_to,
            checked is not None,
        )
    if report is not None and (report.state == "failed" or now - report.at > _STALE):
        return _Watch(
            "failed",
            "The watch is failing: the box can't see the Wi-Fi right now, so nobody's state now"
            " is known and no device task runs. The owner can restart lanwatch from Ops,"
            f" Services.{last}",
            up_to,
            checked is not None,
        )
    if report is None:
        return _Watch(
            "unknown",
            "The box has no report from the watch here, so nobody's state now is known.",
            now,
            False,
        )
    return _Watch("ok", f"The watch is ok: it checked {told_time(report.at, tz)}.", now, True)


def _as_seen(spans: list[Span], w: _Watch) -> list[Span]:
    """With no check that looked to run them to, open stretches end where last seen."""
    if not w.blind or w.checked:
        return spans
    return [s if s.offline_at is not None else replace(s, offline_at=s.last_seen_at) for s in spans]


def _share(
    spans: list[Span], created: datetime, start: datetime, up_to: datetime
) -> tuple[float, float] | None:
    """(the share of [start, up_to] it was online, the seconds of it offline), from when
    watching began; None when none of that was watched. What the box couldn't see is left
    out, not counted as away. Watching begins at the first check when that opened a stretch
    (seconds after it was added, as the screens count it): those seconds are it being found."""
    began = created
    for s in spans:
        if created <= s.online_at <= created + _FIRST_CHECK:
            began = s.online_at
            break
    lo = max(start, began)
    if up_to <= lo:
        return None
    total = (up_to - lo).total_seconds()
    online = online_seconds(spans, lo, up_to)
    return online / total, max(0.0, total - online)


def _pct(share: tuple[float, float] | None) -> str:
    """As the screens read it: with a minute or more down it is 99% at most, never 100%."""
    if share is None:
        return "no share yet"
    p = round(share[0] * 100)
    return f"{99 if p == 100 and share[1] >= 60 else p}%"


def _shares(d: Device, spans: list[Span], now: datetime, up_to: datetime) -> str:
    day = _pct(_share(spans, d.created_at, now - _DAY, up_to))
    week = _pct(_share(spans, d.created_at, now - 7 * _DAY, up_to))
    since = " (since watching began)" if d.created_at > now - 7 * _DAY else ""
    return f"online {day} of the last 24 h, {week} of the last 7 days{since}"


def _state(d: Device, w: _Watch, now: datetime, tz: str | None) -> str:
    if w.blind:
        word = {"paused": "not checked", "failed": "unknown"}.get(w.state, "not known")
        seen = f", last seen {told_time(d.last_seen_at, tz)}" if d.last_seen_at else ""
        return f"{word} now{seen}"
    if d.online is None:
        return f"not seen yet (watched since {told_time(d.created_at, tz)})"
    since = d.state_since or d.created_at
    held = told_duration((now - since).total_seconds())
    seen = d.last_seen_at
    if d.online and seen is not None and now - seen > _MISSED:
        gone_at = seen + timedelta(seconds=d.offline_after_s)
        return (
            f"online but missed its last check: last seen {told_time(seen, tz)}, counts as"
            f" offline at {told_time(gone_at, tz)} unless it answers"
        )
    if d.online:
        return f"online since {told_time(since, tz)} ({held}), last seen {told_time(seen, tz)}"
    last = f", last seen {told_time(seen, tz)}" if seen is not None else ""
    return f"offline since {told_time(since, tz)} ({held}){last}"


def _pushes(d: Device) -> str:
    ways = [w for w, on in (("leaving", d.notify_offline), ("coming back", d.notify_online)) if on]
    return f"pushes on {' and '.join(ways)}" if ways else "no pushes"


_QUOTES = str.maketrans({"’": "'", "‘": "'", "`": "'"})
_POSSESSIVE = re.compile(r"'s\b")


def _norm(name: str) -> str:
    return " ".join(_POSSESSIVE.sub("", name.translate(_QUOTES).casefold()).split())


def _words_in(inner: list[str], outer: list[str]) -> bool:
    n = len(inner)
    return any(outer[i : i + n] == inner for i in range(len(outer) - n + 1))


def pick_device(devices: list[Device], want: str) -> tuple[list[Device], list[str]]:
    """The watched devices `want` names, and when none does, the names spelled closest to it.
    An exact name wins, then whole words either way round ("pixel" finds "Jeff's Pixel", and
    "Jeff's Pixel 8 phone" finds it too, but "Pixel 8" never finds "Pi"), then every word of
    `want` in the name. A near spelling is only ever a suggestion: picking it would read the
    wrong device's log without anyone asking for it. More than one back means ask which."""
    key = _norm(want)
    if not key:
        return [], []
    exact = [d for d in devices if _norm(d.name) == key]
    if exact:
        return exact, []
    words = key.split()
    loose = [
        d
        for d in devices
        if _words_in(words, _norm(d.name).split()) or _words_in(_norm(d.name).split(), words)
    ]
    if loose:
        return loose, []
    overlap = [d for d in devices if set(words) <= set(_norm(d.name).split())]
    if overlap:
        return overlap, []
    by_norm = {_norm(d.name): d.name for d in devices}
    # A shared whole word first ("Jeff's phone" → "Jeff's Pixel"), then the nearest spelling.
    near = [n for n in by_norm if set(words) & set(n.split())]
    near += difflib.get_close_matches(key, list(by_norm), n=3, cutoff=0.6)
    return [], [by_norm[n] for n in dict.fromkeys(near)][:3]


_NONE_WATCHED = (
    "No devices are watched on the home Wi-Fi yet. The owner adds one on the Home network"
    " screen (Watch a device); this chat can't add one or look at who else is on the network."
)


def build_lan_handlers(
    store: LanReads,
    status: Callable[[], WatchReport | None] | None = None,
    sharing: ReadsSharing | None = None,
) -> dict[str, ToolHandler]:
    async def _paused(ctx: ToolContext, now: datetime) -> bool:
        # A chat turn read the switch already; a task or a plan step hasn't, so it is read
        # here, failing closed as `locationtools._paused_now` does.
        if ctx.location_note is not None:
            return True
        return sharing is not None and await switch_note(sharing, ctx.session, now) is not None

    async def _state_of_watch(ctx: ToolContext, now: datetime) -> _Watch:
        report = status() if status is not None else None
        return _watch(report, await _paused(ctx, now), now, ctx.timezone)

    async def wifi_devices(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput:
        now = _now()
        devices = await store.list(ctx.session)
        w = await _state_of_watch(ctx, now)
        if not devices:
            return ToolOutput(f"{_NONE_WATCHED}\n{w.line}", result_brief="none watched")
        lines = [w.line, "Watched devices on the home Wi-Fi:"]
        online = 0
        for d in devices:
            spans = _as_seen(await store.spans(ctx.session, d.id, since=now - 7 * _DAY), w)
            if not w.blind and d.online:
                online += 1
            wait = told_duration(d.offline_after_s)
            lines.append(
                f"- {d.name}: {_state(d, w, now, ctx.timezone)}; {_shares(d, spans, now, w.up_to)};"
                f" counts as offline after {wait} unheard; {_pushes(d)}."
            )
        brief = f"watch {w.state}" if w.blind else f"{online} of {len(devices)} online"
        return ToolOutput("\n".join(lines), result_brief=brief)

    async def wifi_device_history(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput:
        now = _now()
        devices = await store.list(ctx.session)
        if not devices:
            return ToolOutput(_NONE_WATCHED, result_brief="none watched")
        raw = arguments.get("device")
        want = raw.strip() if isinstance(raw, str) else ""
        picked, near = pick_device(devices, want) if want else (devices, [])
        if len(picked) != 1:
            names = ", ".join(d.name for d in devices)
            if picked or not want:
                said = "Which device?"
            elif near:
                said = f"No watched device named {want}. Did you mean {' or '.join(near)}?"
            else:
                said = "No watched device is named like that."
            return ToolOutput(
                f"{said} The watched ones: {names}. Ask the owner which, or call again with one.",
                result_brief="which device?",
                failed=True,
            )
        d = picked[0]
        since, until = read_window(
            arguments,
            default_hours=_HISTORY_DEFAULT_HOURS,
            max_hours=_HISTORY_MAX_HOURS,
            now=now,
            tz=ctx.timezone,
        )
        # A day still to come reads nothing past now.
        since = min(since, now)
        w = await _state_of_watch(ctx, now)
        end = min(until, w.up_to)
        tz = ctx.timezone
        spans = (
            await store.spans(ctx.session, d.id, since=since, until=end, limit=_SPAN_READ)
            if end > since
            else []
        )
        head = f"{d.name}, {told_time(since, tz)} to {told_time(until, tz)}:"
        lines = [head, w.line] if w.state != "ok" else [head]
        if d.created_at > since:
            lines.append(f"Watched since {told_time(d.created_at, tz)}.")
        share = _share(_as_seen(spans, w), d.created_at, since, end)
        if share is not None:
            lines.append(f"Online {_pct(share)} of the time watched in this window.")
        lines.extend(_comings_and_goings(d, spans, since, end, tz))
        lines.extend(_stretches(spans, w, end, tz, cut=len(spans) >= _SPAN_READ, now=now))
        brief = f"{len(spans)} stretch{'' if len(spans) == 1 else 'es'}"
        return ToolOutput("\n".join(lines), result_brief=brief)

    handlers: dict[str, ToolHandler] = {
        "wifi_devices": wifi_devices,
        "wifi_device_history": wifi_device_history,
    }
    return {name: location_read_gate(name, h) for name, h in handlers.items()}


def _comings_and_goings(
    d: Device, spans: list[Span], since: datetime, end: datetime, tz: str | None
) -> list[str]:
    """Each change in the window, oldest first: back on the Wi-Fi when a stretch opened (not
    the first check after it was added), and left when it was last seen, with when the box
    noticed, a wait later."""
    events: list[tuple[datetime, str]] = []
    for s in spans:
        if s.online_at - d.created_at > _FIRST_CHECK and since <= s.online_at <= end:
            events.append((s.online_at, f"- {told_time(s.online_at, tz)} back on the Wi-Fi"))
        if s.offline_at is not None and since <= s.offline_at <= end:
            noticed = s.closed_at or s.offline_at + timedelta(seconds=d.offline_after_s)
            events.append(
                (
                    s.offline_at,
                    f"- {told_time(s.offline_at, tz)} left (last seen then; the box noticed"
                    f" {told_time(noticed, tz)})",
                )
            )
    if not events:
        return ["No comings or goings in this window."]
    events.sort(key=lambda e: e[0])
    back = sum(1 for _, line in events if line.endswith("back on the Wi-Fi"))
    return [
        f"Comings and goings ({back} back, {len(events) - back} left), oldest first:",
        *(
            [f"({len(events) - _STRETCHES_LISTED} earlier ones not listed.)"]
            if len(events) > _STRETCHES_LISTED
            else []
        ),
        *[line for _, line in events[-_STRETCHES_LISTED:]],
    ]


def _stretches(
    spans: list[Span], w: _Watch, end: datetime, tz: str | None, *, cut: bool, now: datetime
) -> list[str]:
    if not spans:
        return ["No stretches online in this window."]
    lines = ["Stretches online, newest first:"]
    for s in spans[:_STRETCHES_LISTED]:
        if s.offline_at is not None:
            took = told_duration((s.offline_at - s.online_at).total_seconds())
            lines.append(
                f"- {told_time(s.online_at, tz)} to {told_time(s.offline_at, tz)} ({took})"
            )
        elif w.blind and not w.checked:
            took = told_duration((s.last_seen_at - s.online_at).total_seconds())
            lines.append(
                f"- from {told_time(s.online_at, tz)}, online when last seen"
                f" ({told_time(s.last_seen_at, tz)}, {took}); not known since"
            )
        elif w.blind:
            took = told_duration((end - s.online_at).total_seconds())
            lines.append(
                f"- from {told_time(s.online_at, tz)}, online when the box last looked"
                f" ({told_time(end, tz)}, {took}); not checked since"
            )
        elif end < now:
            took = told_duration((end - s.online_at).total_seconds())
            lines.append(
                f"- from {told_time(s.online_at, tz)}, still online at the end of the window"
                f" ({told_time(end, tz)}, {took})"
            )
        else:
            took = told_duration((end - s.online_at).total_seconds())
            lines.append(
                f"- from {told_time(s.online_at, tz)}, still online ({took}, last seen"
                f" {told_time(s.last_seen_at, tz)})"
            )
    if len(spans) > _STRETCHES_LISTED or cut:
        lines.append("(Older stretches not listed; ask for a shorter window to see them.)")
    return lines
