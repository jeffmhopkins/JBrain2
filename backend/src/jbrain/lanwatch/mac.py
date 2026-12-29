"""A Wi-Fi (MAC) address as people paste it, in the one form the box stores.

The sidecar's own copy is deploy/lanwatch/lan.py `normal_mac`; the two must agree, and
the tests pin both on the same cases.
"""

from __future__ import annotations

_HEX = frozenset("0123456789abcdef")
_ALLOWED = frozenset("0123456789abcdefABCDEF:-. ")


def normal_mac(value: object) -> str | None:
    """`aa:bb:cc:dd:ee:ff`, lower case, from dashes, dots, none, or upper case."""
    if not isinstance(value, str) or len(value) > 32 or any(c not in _ALLOWED for c in value):
        return None
    hexes = "".join(c for c in value.lower() if c in _HEX)
    if len(hexes) != 12:
        return None
    return ":".join(hexes[i : i + 2] for i in range(0, 12, 2))
