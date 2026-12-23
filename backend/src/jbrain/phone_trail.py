"""The Android app's own trail of what it did, as the phones last sent it.

A phone's background services fail where nothing on the box can see them: a listening service
the system never started, a session mint refused through the tunnel, an alarm the phone could
not arm. The owner has no adb and no terminal, so the app keeps a short log of its own and sends
it here whenever the box answers (`POST /api/app/logs`), and whoever is debugging reads it back
with `GET /api/debug/phone-logs`.

Held in memory, per process, like the client vitals: the phone keeps every line until the box
has it, and a trail is wanted for the day's problem, not as a record. A box update starts it
empty. Lines are scrubbed again here, whatever the phone did, because the debug token reads
them: no link and no long token reaches a reader (as `fix(ops)` #2705 keeps them out of the
container logs).
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

# Days of a quiet phone; an afternoon of one whose line keeps dropping.
PER_PHONE = 5000
MAX_TEXT = 200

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


@dataclass
class PhoneTrail:
    per_phone: int = PER_PHONE
    _lines: dict[str, deque[TrailLine]] = field(default_factory=dict)
    # Lines a phone dropped to its own cap before the box heard them, so a gap reads as one.
    _lost: dict[str, int] = field(default_factory=dict)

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
        kept = self._lines.setdefault(device, deque(maxlen=self.per_phone))
        if lost:
            self._lost[device] = self._lost.get(device, 0) + lost
        for line in lines:
            kept.append(
                TrailLine(
                    device=device,
                    label=scrub(label),
                    at=line["at"],
                    received_at=received,
                    event=line["event"],
                    seq=line.get("seq"),
                    app_version=app_version,
                    fields={scrub(k): _plain(v) for k, v in (line.get("fields") or {}).items()},
                )
            )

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
