"""A Coder session's secrets (CODER_SESSIONS_PLAN §3 step 1). A security path, held at 100%:
the relay secret is HMAC-SHA256 of `sid:generation` under a 32-byte key minted once into the
api-only volume (0600), 43 url-safe characters, different per sid and per generation; a
missing or garbled key refuses rather than deriving something guessable; the model token is
stored only as its sha256."""

from __future__ import annotations

import base64
import hashlib
import hmac
import stat
from pathlib import Path

import pytest

from jbrain.coder import secrets as cs
from jbrain.coder.registry import TOKEN_RE
from jbrain.storage import FsInternalSecrets

KEY = bytes(range(32))
SID = "abcdefghijk"


def test_the_secret_is_the_hmac_of_sid_and_generation() -> None:
    want = hmac.new(KEY, b"abcdefghijk:0", hashlib.sha256).digest()
    secret = cs.relay_secret(KEY, SID, 0)
    assert secret == base64.urlsafe_b64encode(want).rstrip(b"=").decode()
    assert TOKEN_RE.fullmatch(secret) and len(secret) == 43


def test_a_new_generation_or_sid_is_a_new_secret() -> None:
    assert cs.relay_secret(KEY, SID, 0) != cs.relay_secret(KEY, SID, 1)
    assert cs.relay_secret(KEY, SID, 0) != cs.relay_secret(KEY, "bbbbbbbbbbb", 0)
    assert cs.relay_secret(KEY, SID, 0) != cs.relay_secret(bytes(32), SID, 0)


@pytest.mark.parametrize(
    ("key", "sid", "generation"),
    [
        (b"short", SID, 0),
        (KEY, "ABCDEFGHIJK", 0),
        (KEY, "abc", 0),
        (KEY, "abcdefghijk:1", 0),
        (KEY, SID, -1),
        (KEY, SID, True),
        (KEY, SID, "1"),
    ],
)
def test_malformed_inputs_refuse(key: bytes, sid: str, generation: object) -> None:
    with pytest.raises(ValueError):
        cs.relay_secret(key, sid, generation)  # type: ignore[arg-type]


def test_the_key_is_minted_once_private_and_reused(tmp_path: Path) -> None:
    store = FsInternalSecrets(tmp_path)
    first = cs.RelayKey(store).key()
    assert len(first) == 32
    path = tmp_path / f"{cs.KEY_NAME}.token"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    # A restarted api (a fresh store over the same volume) re-derives the same secrets.
    again = cs.RelayKey(FsInternalSecrets(tmp_path))
    assert again.key() == first
    assert again.secret(SID, 2) == cs.relay_secret(first, SID, 2)


class _Store:
    def __init__(self, value: bytes | None) -> None:
        self.value = value

    def ensure(self, name: str) -> None:
        assert name == cs.KEY_NAME

    def read(self, name: str) -> bytes | None:
        return self.value

    def rotate(self, name: str) -> None:
        raise AssertionError("never rotated")


@pytest.mark.parametrize("value", [None, b"", b"ab" * 16, b"zz" * 32, b"\xff" * 64])
def test_a_missing_or_garbled_key_refuses(value: bytes | None) -> None:
    with pytest.raises(RuntimeError):
        cs.RelayKey(_Store(value)).key()


def test_the_token_is_stored_as_its_sha256_only() -> None:
    token = cs.new_token()
    assert cs.token_hash(token) == hashlib.sha256(token.encode()).digest()
    for bad in ("", "x" * 42, "x" * 44, "x" * 42 + "!"):
        with pytest.raises(ValueError):
            cs.token_hash(bad)
