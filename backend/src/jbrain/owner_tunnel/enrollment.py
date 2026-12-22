"""Enrolling a phone by QR code (docs/plans/OWNER_TUNNEL_PLAN.md §3.5, ANDROID_APP_PLAN.md).

The owner opens a five-minute window from Settings → Devices and its single-use code is shown
as a QR on a TV or in the PWA; the box's own monitor shows it too. So the code is not a secret
and proves nothing about who scanned it: enrolling still takes the home network, and the phone
gets in only once the owner confirms it.

The code lives only in this process's memory, never on disk or in the database, so nothing
`/sql` or a backup can read derives it, and a restart simply closes the window. The api runs
one process, so this is the one copy.

Both directions of the exchange are bound to the code with labelled MACs: the phone's over
its certificate request, the box's over the phone's MAC and everything it hands back. The
labels stop either side's MAC being reflected as the other's.

The code is readable off a TV, so the box's MAC does not prove the box: whoever drew the QR
knows its code. `box_statement` is therefore signed with the owner CA's key as well, which the
app has baked in. The app must check that before it shows any words.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from jbrain.owner_tunnel.words import WORDS

WINDOW = timedelta(minutes=5)
#: The QR's format version; the app refuses one it does not know.
FORMAT = 1
#: Words a fingerprint is read out in: 48 bits, and each try at matching another
#: phone's costs an enrollment, as long as the id is the real box's (`fingerprint`).
FINGERPRINT_WORDS = 6

_APP_TO_BOX = b"jbrain-enroll app->box\0"
_BOX_TO_APP = b"jbrain-enroll box->app\0"
_BOX_SIGNED = b"jbrain-enroll box signed\0"
_WORDS = b"jbrain-enroll words\0"
_B64URL = re.compile(r"[A-Za-z0-9_-]*")


def _utcnow() -> datetime:
    return datetime.now(UTC)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64url_decode(text: str) -> bytes:
    """Strict: ValueError on anything but unpadded or padded URL-safe base64."""
    # urlsafe_b64decode silently drops characters outside the alphabet, and b64decode's
    # altchars still accept + and /, so the alphabet is checked here.
    body = text.rstrip("=")
    if not _B64URL.fullmatch(body) or len(body) % 4 == 1:
        raise ValueError("not URL-safe base64")
    return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))


def fingerprint(key_hash: str, device_id: str) -> tuple[str, ...]:
    """A phone's key as words, for the owner to compare with what the phone shows. The box's
    random id for it is mixed in, and the phone knows that only once enrolled: so a key's words
    cannot be known, or ground to match another phone's, before its enrollment is spent. That
    holds only for an id the real box chose. A fake box could search for one that makes this
    phone show another's words, so the app takes the id from a signed reply (`box_statement`)."""
    digest = hashlib.sha256(_WORDS + bytes.fromhex(key_hash) + device_id.encode()).digest()
    return tuple(WORDS[b] for b in digest[:FINGERPRINT_WORDS])


def app_mac(code: bytes, csr_pem: bytes) -> bytes:
    return hmac.new(code, _APP_TO_BOX + csr_pem, hashlib.sha256).digest()


def box_mac(code: bytes, app_tag: bytes, *issued: bytes) -> bytes:
    """Over the phone's own MAC and every certificate handed back, in order, so the reply
    is bound to that one request and nothing in it can be swapped."""
    return hmac.new(code, _labelled(_BOX_TO_APP, app_tag, issued), hashlib.sha256).digest()


def box_statement(qr: str, app_tag: bytes, *issued: bytes) -> bytes:
    """The bytes the owner CA's key signs: the QR's whole text and what `box_mac` covers, under
    a label of its own. The app puts in the text it scanned, so a QR this box did not draw fails,
    its addresses included; and its own MAC, so a signature for one phone fits no other."""
    return _labelled(_BOX_SIGNED, app_tag, (qr.encode(), *issued))


def _labelled(label: bytes, app_tag: bytes, parts: tuple[bytes, ...]) -> bytes:
    # The tag is always 32 bytes; the rest carry their lengths.
    payload = label + app_tag
    for part in parts:
        payload += len(part).to_bytes(4, "big") + part
    return payload


def qr_payload(
    code: bytes, *, owner_ca_pin: str, lan_url: str, lan_root_pin: str, public_url: str
) -> str:
    """What the QR holds: the code, where to enroll, and the keys to trust on the way."""
    return json.dumps(
        {
            "v": FORMAT,
            "code": b64url(code),
            "ca": owner_ca_pin,
            "lan": lan_url,
            "lanRoot": lan_root_pin,
            "public": public_url,
        },
        separators=(",", ":"),
    )


@dataclass(frozen=True)
class Enrolled:
    device_id: str
    words: tuple[str, ...]


@dataclass
class _Window:
    code: bytes
    expires_at: datetime
    claimed: bool = False
    enrolled: Enrolled | None = None
    handed_out: bool = False


@dataclass(frozen=True)
class Snapshot:
    """What the box's screen shows. `code` is set only while the window is open and unused."""

    state: str  # "idle" | "armed" | "enrolled"
    expires_at: datetime | None = None
    code: bytes | None = None
    enrolled: Enrolled | None = None


class EnrollmentWindow:
    def __init__(self, now: Callable[[], datetime] = _utcnow) -> None:
        self._now = now
        self._window: _Window | None = None

    def _live(self) -> _Window | None:
        if self._window is not None and self._window.expires_at <= self._now():
            self._window = None
        return self._window

    def arm(self) -> datetime:
        """Open a fresh window, replacing any open one and its code."""
        self._window = _Window(secrets.token_bytes(32), self._now() + WINDOW)
        return self._window.expires_at

    def close(self) -> None:
        self._window = None

    def hand_out(self, code: bytes) -> None:
        """`code` left the house: it went to a browser, which may be anywhere."""
        if self._window is not None and self._window.code == code:
            self._window.handed_out = True

    @property
    def handed_out(self) -> bool:
        window = self._live()
        return window is not None and window.handed_out

    def withdraw(self, code: bytes) -> None:
        """End the window that showed `code`, unless it was scanned or replaced meanwhile."""
        window = self._live()
        if window is not None and window.code == code and not window.claimed:
            self._window = None

    def snapshot(self) -> Snapshot:
        window = self._live()
        if window is None:
            return Snapshot("idle")
        if window.enrolled is not None:
            return Snapshot("enrolled", window.expires_at, enrolled=window.enrolled)
        if window.claimed:
            return Snapshot("armed", window.expires_at)
        return Snapshot("armed", window.expires_at, code=window.code)

    def claim(self, matches: Callable[[bytes], bool]) -> "Claim | None":
        """Use the code once: the claim if the window is open, unused and `matches` it.

        No await between the check and the mark, so two requests on the event loop cannot
        both claim it. A failed match leaves the window open: the code is 256 bits, so a
        wrong guess costs the guesser nothing and the owner nothing either."""
        window = self._live()
        if window is None or window.claimed or not matches(window.code):
            return None
        window.claimed = True
        # The phone's insert is in flight; a claim in the window's last moment must not
        # lapse before its words are recorded for the owner to compare.
        window.expires_at = max(window.expires_at, self._now() + WINDOW)
        return Claim(window)

    def in_use(self) -> bool:
        """A phone has spent the code: its words are pending or showing, for the box only
        to clear."""
        window = self._live()
        return window is not None and window.claimed

    def record(self, claim: "Claim", enrolled: Enrolled) -> None:
        """Show the new phone's fingerprint for the rest of the window it was claimed from.
        Never another one: the window may have been re-armed and claimed by a second phone
        while this one's insert was in flight, and the owner must see that phone's words."""
        # Identity: a close or re-arm since the claim drops this record. The claim already
        # extended the window by a full WINDOW, so only an insert slower than that, with the
        # screen purging the lapsed window meanwhile, loses its words; the phone then shows
        # in Settings -> Devices, where it can be revoked.
        if self._window is claim.window:
            claim.window.enrolled = enrolled
            # A phone that enrolled in the window's last seconds still gets a full window
            # for the owner to compare the words and reject a mismatch.
            claim.window.expires_at = max(claim.window.expires_at, self._now() + WINDOW)

    def settle(self, device_id: str) -> None:
        """The owner has let this phone in or turned it away, so its words are done with and
        the next phone need not wait out the window."""
        window = self._live()
        if window is not None and window.enrolled and window.enrolled.device_id == device_id:
            self._window = None

    def abandon(self, claim: "Claim") -> None:
        """The claimed enrollment failed: close its window so the screen asks for a new one
        rather than sitting on "armed" with no code."""
        if self._window is claim.window:
            self._window = None


@dataclass(frozen=True)
class Claim:
    window: _Window

    @property
    def code(self) -> bytes:
        return self.window.code
