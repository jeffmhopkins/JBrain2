"""A Coder session's two secrets (CODER_SESSIONS_PLAN §3 step 1). A security path.

- The **model token** is the sandbox's credential towards `/api/coder/llm` and `/mcp`, added
  by its gateway. It is random; the api stores only its sha256 and only ever verifies it.
- The **relay secret** is the api's own credential towards the gateway's `coder_core`
  listener. It is derived, never stored: `HMAC-SHA256(key, "<sid>:<generation>")` as 43
  url-safe base64 characters, under a 32-byte key in the api-only `coder_secrets` volume
  (`internal_secrets` is mounted by other services, two of them host-networked). Only the
  generation is in the database; a stop bumps it, which revokes the old secret, and a
  restarted api re-derives the current one.

The key file goes through the storage abstraction's secret store (`FsInternalSecrets`): an
O_EXCL 0600 temp file hard-linked into place, so two processes racing on a fresh volume end
with one key.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from typing import Final

from jbrain.coder.registry import SID_RE, TOKEN_RE, new_token
from jbrain.storage import InternalSecrets

KEY_NAME: Final = "relay"
_HEX_KEY_RE: Final = re.compile(r"^[0-9a-f]{64}$")

__all__ = ["KEY_NAME", "RelayKey", "relay_secret", "token_hash", "new_token"]


class RelayKey:
    """The relay-secret key, minted on first use and read from the secret store after."""

    def __init__(self, store: InternalSecrets) -> None:
        self._store = store

    def key(self) -> bytes:
        self._store.ensure(KEY_NAME)
        raw = self._store.read(KEY_NAME)
        text = raw.decode("ascii", "replace") if raw is not None else ""
        # A short or garbled key would derive guessable secrets: refuse, never fall back.
        if not _HEX_KEY_RE.fullmatch(text):
            raise RuntimeError("the coder relay key is missing or malformed")
        return bytes.fromhex(text)

    def secret(self, sid: str, generation: int) -> str:
        return relay_secret(self.key(), sid, generation)


def relay_secret(key: bytes, sid: str, generation: int) -> str:
    if len(key) != 32:
        raise ValueError("the relay key must be 32 bytes")
    if not SID_RE.fullmatch(sid):
        raise ValueError("malformed sid")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
        raise ValueError("malformed generation")
    mac = hmac.new(key, f"{sid}:{generation}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).rstrip(b"=").decode("ascii")


def token_hash(token: str) -> bytes:
    """The stored form of a model token; a malformed one hashes to nothing that can match."""
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("malformed coder token")
    return hashlib.sha256(token.encode("ascii")).digest()
