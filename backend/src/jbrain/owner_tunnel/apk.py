"""Signs the Android app on the box (docs/plans/ANDROID_APP_PLAN.md, design change 8).

GitHub builds the app but holds no key for it: the box makes the signing key and signs each
release itself, so an update Android accepts can only have come through this box. Only APK
Signature Scheme v3, the one scheme every phone the app runs on (Android 13 and later) reads:
https://source.android.com/docs/security/features/apksigning/v3
CI checks the result with Google's own `apksigner` (.github/workflows/android.yml).

This module imports nothing from jbrain, so that CI job can load it alone.
"""

import hashlib
import struct
from collections.abc import Sequence

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

_V3_BLOCK_ID = 0xF05368C0
_ECDSA_SHA512 = 0x0202
_MAGIC = b"APK Sig Block 42"
_CHUNK = 1024 * 1024
_EOCD = struct.Struct("<4s4H2LH")
_EOCD_MAGIC = b"PK\x05\x06"
_CD_OFFSET_AT = 16
_MIN_SDK, _MAX_SDK = 28, 0x7FFFFFFF


class NotAnApk(ValueError):
    """The file is no unsigned ZIP this can sign."""


def _prefixed(data: bytes) -> bytes:
    return struct.pack("<L", len(data)) + data


def _sequence(items: Sequence[bytes]) -> bytes:
    return _prefixed(b"".join(_prefixed(i) for i in items))


def _split(apk: bytes) -> tuple[bytes, bytes, bytes]:
    """The file's entries, its central directory, and the end record."""
    at = len(apk) - _EOCD.size
    # A comment would make the end record ambiguous to find, and the build writes none.
    if at < 0 or apk[at : at + 4] != _EOCD_MAGIC:
        raise NotAnApk("no end record where a ZIP without a comment has one")
    _, disk, cd_disk, here, total, size, offset, comment = _EOCD.unpack_from(apk, at)
    if comment or disk or cd_disk or here != total or offset + size != at:
        raise NotAnApk("the end record does not match the file")
    if apk[max(0, offset - len(_MAGIC)) : offset] == _MAGIC:
        raise NotAnApk("already signed")
    return apk[:offset], apk[offset:at], apk[at:]


def _digest(sections: Sequence[bytes]) -> bytes:
    chunks = [
        hashlib.sha512(b"\xa5" + struct.pack("<L", len(piece)) + piece).digest()
        for section in sections
        for piece in (section[i : i + _CHUNK] for i in range(0, len(section), _CHUNK))
    ]
    return hashlib.sha512(b"\x5a" + struct.pack("<L", len(chunks)) + b"".join(chunks)).digest()


def sign(apk: bytes, key: ec.EllipticCurvePrivateKey, cert: x509.Certificate) -> bytes:
    """[apk] with a v3 signature by [key], whose certificate becomes the app's identity: Android
    takes an update only from the same one."""
    entries, directory, end = _split(apk)
    # The digest is taken over an end record that points at the signing block, which is where the
    # directory sits before the block goes in: that is the unsigned file's own end record.
    sdks = struct.pack("<2L", _MIN_SDK, _MAX_SDK)
    signed = (
        _sequence(
            [struct.pack("<L", _ECDSA_SHA512) + _prefixed(_digest([entries, directory, end]))]
        )
        + _sequence([cert.public_bytes(serialization.Encoding.DER)])
        + sdks
        + _sequence([])
    )
    signature = key.sign(signed, ec.ECDSA(hashes.SHA512()))
    spki = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    signer = (
        _prefixed(signed)
        + sdks
        + _sequence([struct.pack("<L", _ECDSA_SHA512) + _prefixed(signature)])
        + _prefixed(spki)
    )
    value = struct.pack("<L", _V3_BLOCK_ID) + _sequence([signer])
    pair = struct.pack("<Q", len(value)) + value
    size = struct.pack("<Q", len(pair) + 8 + len(_MAGIC))
    block = size + pair + size + _MAGIC
    moved = bytearray(end)
    struct.pack_into("<L", moved, _CD_OFFSET_AT, len(entries) + len(block))
    return entries + block + directory + bytes(moved)
