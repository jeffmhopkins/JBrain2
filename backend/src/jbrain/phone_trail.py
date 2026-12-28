"""The Android app's own trail of what it did, as the phones last sent it.

A phone's background services fail where nothing on the box can see them: a listening service
the system never started, a session mint refused through the tunnel, a stream that never
connected. The owner has no adb and no terminal, so the app keeps a short log of its own and sends
it here whenever the box answers (`POST /api/app/logs`), and whoever is debugging reads it back
with `GET /api/debug/phone-logs`.

Read from memory, and kept in `app.phone_trail` (migration 0419) for a week, the newest 5,000
lines a phone: the phone forgets each line once the box has it, and the owner runs a box update
several times a day, so a trail held only in memory lost exactly the dictations being asked
about. The api reads the week back
when it starts; every write is best-effort and never awaited, so a database hiccup costs a line,
never the phone's request. Lines are scrubbed again here, whatever the phone did, because the
debug token reads them: no link and no long token reaches a reader (as `fix(ops)` #2705 keeps
them out of the container logs).

The box adds its own dictation timings under the device `box` (`note`), so one read shows the
phone and the speech engine side by side, and they outlive the container log too. Timings and
events only, never words. How many lines a phone dropped before the box heard them is not
stored, and starts at zero after an update.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

log = structlog.get_logger()

# Days of a quiet phone; an afternoon of one whose line keeps dropping.
PER_PHONE = 5000
MAX_TEXT = 200
RETENTION = timedelta(days=7)
# Events whose lines are about speech, and the longest string one of their fields may hold.
_SPOKEN = ("keyboard.", "dictate.")
SHORT = 40
BOX = "box"

_LINK = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://\S+")
_TOKEN = re.compile(r"[A-Za-z0-9_\-+/=%]{24,}")
# Lowercase last label, and not followed by more: `java.net.SocketTimeoutException` is a clue.
_HOST = re.compile(r"\b(?:[A-Za-z0-9-]+\.)+[a-z]{2,}\b(?!\.[A-Za-z])")


def scrub(text: str) -> str:
    """A link can carry a secret in its path or query, a long unbroken run of letters and
    digits is far likelier a token than anything a reader needs, and a host name says where
    the box is reached from outside. An address stays: on the home network it is the clue."""
    return _HOST.sub("<host>", _TOKEN.sub("<token>", _LINK.sub("<link>", text)))[:MAX_TEXT]


def _plain(value: Any) -> str | int | float | bool | None:
    if value is None or isinstance(value, bool | int | float):
        return value
    return scrub(str(value))


def _facts(event: str, fields: dict[str, Any]) -> dict[str, str | int | float | bool | None]:
    """A dictation line keeps a week, so it keeps no sentence: its fields are counts, durations
    and short reasons, and a longer string there could only be words someone said."""
    kept = {scrub(k): _plain(v) for k, v in fields.items()}
    if event.startswith(_SPOKEN):
        kept = {k: v for k, v in kept.items() if not (isinstance(v, str) and len(v) > SHORT)}
    return kept


@dataclass(frozen=True)
class TrailLine:
    device: str
    label: str
    at: datetime
    received_at: datetime
    event: str
    seq: int | None
    app_version: int | None
    fields: dict[str, str | int | float | bool | None]

    def out(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "label": self.label,
            "at": self.at.isoformat(),
            "received_at": self.received_at.isoformat(),
            "event": self.event,
            "seq": self.seq,
            "app_version": self.app_version,
            "fields": self.fields,
        }


_INSERT = text(
    "INSERT INTO app.phone_trail"
    " (device, label, at, received_at, event, seq, app_version, fields)"
    " VALUES (:device, :label, :at, :received_at, :event, :seq, :app_version,"
    " CAST(:fields AS jsonb))"
)


@dataclass
class PhoneTrail:
    per_phone: int = PER_PHONE
    # Where lines are kept through a restart; None keeps them in memory only.
    maker: async_sessionmaker[AsyncSession] | None = None
    ctx: SessionContext | None = None
    _lines: dict[str, deque[TrailLine]] = field(default_factory=dict)
    # Lines a phone dropped to its own cap before the box heard them, so a gap reads as one.
    _lost: dict[str, int] = field(default_factory=dict)
    _tasks: set[asyncio.Task[None]] = field(default_factory=set)

    def add(
        self,
        device: str,
        label: str,
        lines: list[dict[str, Any]],
        *,
        app_version: int | None,
        lost: int,
        now: datetime | None = None,
    ) -> None:
        received = now or datetime.now(UTC)
        if lost:
            self._lost[device] = self._lost.get(device, 0) + lost
        new = [
            TrailLine(
                device=device,
                label=scrub(label),
                at=line["at"],
                received_at=received,
                event=line["event"],
                seq=line.get("seq"),
                app_version=app_version,
                fields=_facts(line["event"], line.get("fields") or {}),
            )
            for line in lines
        ]
        self._keep(new)
        self._save(new)

    def note(self, event: str, *, now: datetime | None = None, **fields: Any) -> None:
        """One line of the box's own, beside the phones' (`device` is `box`)."""
        at = now or datetime.now(UTC)
        self.add(
            BOX,
            "Box",
            [{"at": at, "event": event, "fields": fields}],
            app_version=None,
            lost=0,
            now=at,
        )

    def _keep(self, lines: list[TrailLine]) -> None:
        for line in lines:
            self._lines.setdefault(line.device, deque(maxlen=self.per_phone)).append(line)

    def _save(self, lines: list[TrailLine]) -> None:
        if self.maker is None or self.ctx is None or not lines:
            return
        try:
            task = asyncio.get_running_loop().create_task(self._write(lines))
        except RuntimeError:
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _write(self, lines: list[TrailLine]) -> None:
        assert self.maker is not None and self.ctx is not None
        try:
            async with scoped_session(self.maker, self.ctx) as session:
                await session.execute(_INSERT, [_row(line) for line in lines])
        except Exception as exc:  # noqa: BLE001 - a lost line never fails the phone's request
            log.warning("phone_trail.save_failed", error=repr(exc), lines=len(lines))

    async def settled(self) -> None:
        """Wait for the writes in flight, for a test or a clean shutdown."""
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)

    async def load(self, *, now: datetime | None = None) -> int:
        """Read back the last week, so an update does not empty the trail. Returns the count."""
        if self.maker is None or self.ctx is None:
            return 0
        cut = (now or datetime.now(UTC)) - RETENTION
        async with scoped_session(self.maker, self.ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT device, label, at, received_at, event, seq, app_version, fields"
                        " FROM (SELECT *, row_number() OVER (PARTITION BY device"
                        " ORDER BY received_at DESC, at DESC, seq DESC NULLS LAST) AS rn"
                        " FROM app.phone_trail WHERE received_at >= :cut) newest"
                        " WHERE rn <= :per_phone ORDER BY received_at, at, seq NULLS FIRST"
                    ),
                    {"cut": cut, "per_phone": self.per_phone},
                )
            ).all()
        self._lines.clear()
        self._keep(
            [
                TrailLine(
                    device=r.device,
                    label=r.label,
                    at=r.at,
                    received_at=r.received_at,
                    event=r.event,
                    seq=r.seq,
                    app_version=r.app_version,
                    fields=dict(r.fields or {}),
                )
                for r in rows
            ]
        )
        return len(rows)

    def read(
        self,
        *,
        device: str | None = None,
        event: str | None = None,
        since: datetime | None = None,
        limit: int = 500,
    ) -> list[TrailLine]:
        """The newest `limit` matching lines, oldest first, by when the phone wrote them."""
        if since is not None and since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        picked = [
            line
            for d, kept in self._lines.items()
            if device is None or d == device
            for line in kept
            if (event is None or line.event.startswith(event))
            and (since is None or line.at >= since)
        ]
        picked.sort(key=lambda line: (line.at, line.seq or 0))
        return picked[-limit:] if limit else []

    def phones(self) -> list[dict[str, Any]]:
        return [
            {
                "device": d,
                "label": kept[-1].label if kept else "",
                "lines": len(kept),
                "lost": self._lost.get(d, 0),
                "last_received_at": kept[-1].received_at.isoformat() if kept else None,
            }
            for d, kept in self._lines.items()
        ]


def _row(line: TrailLine) -> dict[str, Any]:
    return {
        "device": line.device,
        "label": line.label,
        "at": line.at,
        "received_at": line.received_at,
        "event": line.event,
        "seq": line.seq,
        "app_version": line.app_version,
        "fields": json.dumps(line.fields),
    }


async def prune(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, *, now: datetime | None = None
) -> int:
    """Delete lines past RETENTION. Returns the number removed."""
    cut = (now or datetime.now(UTC)) - RETENTION
    async with scoped_session(maker, ctx) as session:
        result = await session.execute(
            text("DELETE FROM app.phone_trail WHERE received_at < :cut"), {"cut": cut}
        )
    return int(getattr(result, "rowcount", 0) or 0)


_ACTIVE: PhoneTrail | None = None


def configure(trail: PhoneTrail | None) -> None:
    """The api's trail, for the box's own lines from code that has no request (`box_note`)."""
    global _ACTIVE
    _ACTIVE = trail


def box_note(event: str, **fields: Any) -> None:
    if _ACTIVE is not None:
        _ACTIVE.note(event, **fields)
