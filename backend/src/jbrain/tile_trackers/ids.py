"""Which of the owner's Tiles an advert came from, worked out from each Tile's key.

A Tile broadcasts a privateId in its 0xFEED service data that changes every 15 minutes, so
an advert names nobody to anyone without the Tile's auth key. With it the whole cycle can be
precomputed and an advert looked up. The scheme is the Tile app's own (version 2), as
reverse-engineered and verified live by tile-ble-ha (MIT, github.com/jose1711/tile-ble-ha):

    seed      = HMAC-SHA256(auth_key, pad32(tile_id[8] || b"identity"))[:16]
    privateId = HMAC-SHA256(seed, pad32(uint32_le(ctr)))[:8],  ctr = 0..8640

Service data is [version][flags][privateId 8 B]. Older Tiles (version 0) carry their tile id
instead, in a layout nobody has verified, so they are not matched: an unaligned guess could
name a stranger's Tile as the owner's.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import struct
from collections.abc import Iterable, Mapping
from functools import lru_cache

COUNTER_COUNT = 8641
VERSION_HASHED = 2


def _hmac(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg.ljust(32, b"\0"), hashlib.sha256).digest()


@lru_cache(maxsize=32)
def private_ids(auth_key_b64: str, tile_uuid_hex: str) -> frozenset[bytes]:
    """Every privateId this Tile will ever broadcast (about 10 ms to build, then cached)."""
    auth_key = base64.b64decode(auth_key_b64)
    seed = _hmac(auth_key, bytes.fromhex(tile_uuid_hex) + b"identity")[:16]
    return frozenset(_hmac(seed, struct.pack("<I", c))[:8] for c in range(COUNTER_COUNT))


def match(
    service_data_hex: str, tiles: Iterable[Mapping[str, object]]
) -> Mapping[str, object] | None:
    """The stored Tile this 0xFEED service data belongs to, or None (someone else's, or junk)."""
    try:
        data = bytes.fromhex(service_data_hex)
    except ValueError:
        return None
    if len(data) < 10 or data[0] != VERSION_HASHED:
        return None
    heard = bytes(data[2:10])
    for tile in tiles:
        uuid, key = tile.get("tile_uuid"), tile.get("auth_key")
        if not isinstance(uuid, str) or not isinstance(key, str):
            continue
        try:
            if heard in private_ids(key, uuid):
                return tile
        except (ValueError, binascii.Error):
            continue
    return None


def channel_key(
    auth_key_b64: str, rand_a: bytes, channel_data: bytes, channel_prefix: int, token: bytes
) -> bytes:
    """The key of one authenticated channel to a Tile, so the phone can ring it without
    ever holding the Tile's own key (as tile-ble-ha's app does). Good only for the channel
    opened with these very values; the box's own ringer derives it the same way
    (`supervisor/ble_ring.py`)."""
    msg = rand_a + channel_data + bytes([channel_prefix]) + token
    if len(msg) > 32:
        raise ValueError("channel values longer than 32 bytes")
    return _hmac(base64.b64decode(auth_key_b64), msg)[:16]
