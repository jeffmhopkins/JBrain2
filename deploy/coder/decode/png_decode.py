#!/usr/bin/env python3
"""Decode one PNG to raw RGB, inside a throwaway container (CODER_SESSIONS_PLAN C6b).

Installed as /usr/local/bin/coder-png-decode in the session image (the desktop image
inherits it). The supervisor runs it in a fresh gVisor container with no network, one
core and a small memory cap, once per image a session sends the model (a desktop
screenshot, an image the owner attached): the PNG came through the sandbox, so it is
hostile bytes, and this is the only place they are decoded. What leaves is pixels alone,
`<width> <height>\\n` then the RGB bytes in base64, which the supervisor checks for the
exact length and encodes into a PNG of its own. llama-server only ever decodes that one.

Standard library only, and only what the desktop's screenshots and the api's attachment
PNGs are: 8-bit RGB or RGBA, not interlaced, at most 1920x1200 (the MCP server's screen
cap). Anything else exits 2
with the reason on stderr.
"""

from __future__ import annotations

import base64
import struct
import sys
import zlib
from pathlib import Path

SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_WIDTH = 1920
MAX_HEIGHT = 1200
MAX_INPUT_BYTES = 4 * 1024 * 1024
# Bytes per pixel by colour type: RGB and RGBA only.
_CHANNELS = {2: 3, 6: 4}


class BadImage(ValueError):
    """Not a PNG this decoder takes; the message says why."""


def _chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if not data.startswith(SIGNATURE):
        raise BadImage("not a PNG")
    pos = len(SIGNATURE)
    out: list[tuple[bytes, bytes]] = []
    while True:
        if pos + 12 > len(data):
            raise BadImage("PNG chunk runs past the end")
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        end = pos + 12 + length
        if end > len(data):
            raise BadImage("PNG chunk runs past the end")
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : end])
        if zlib.crc32(ctype + body) != crc:
            raise BadImage("PNG chunk CRC mismatch")
        out.append((ctype, body))
        pos = end
        if ctype == b"IEND":
            return out


def _header(body: bytes) -> tuple[int, int, int]:
    if len(body) != 13:
        raise BadImage("PNG does not start with IHDR")
    width, height, depth, colour, method, filt, interlace = struct.unpack(">IIBBBBB", body)
    if not (0 < width <= MAX_WIDTH and 0 < height <= MAX_HEIGHT):
        raise BadImage(f"PNG is {width}x{height}, over {MAX_WIDTH}x{MAX_HEIGHT}")
    if depth != 8 or colour not in _CHANNELS:
        raise BadImage("only 8-bit RGB or RGBA PNGs are taken")
    if method != 0 or filt != 0 or interlace != 0:
        raise BadImage("only non-interlaced PNGs are taken")
    return width, height, _CHANNELS[colour]


def _unfilter(line: bytearray, prev: bytes | bytearray, kind: int, bpp: int) -> None:
    n = len(line)
    if kind == 0:
        return
    if kind == 1:
        for i in range(bpp, n):
            line[i] = (line[i] + line[i - bpp]) & 0xFF
    elif kind == 2:
        for i in range(n):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif kind == 3:
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif kind == 4:
        for i in range(n):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
            line[i] = (line[i] + pred) & 0xFF
    else:
        raise BadImage(f"unknown PNG filter {kind}")


def decode(data: bytes) -> tuple[int, int, bytes]:
    """(width, height, RGB bytes) of a PNG this decoder takes; BadImage otherwise."""
    if len(data) > MAX_INPUT_BYTES:
        raise BadImage(f"PNG over {MAX_INPUT_BYTES} bytes")
    chunks = _chunks(data)
    if chunks[0][0] != b"IHDR":
        raise BadImage("PNG does not start with IHDR")
    width, height, bpp = _header(chunks[0][1])
    stride = width * bpp
    expected = height * (stride + 1)
    # Bounded inflate: a zlib bomb stops at one byte past the size the header promises.
    inflater = zlib.decompressobj()
    raw = bytearray()
    try:
        for ctype, body in chunks:
            if ctype == b"IDAT":
                raw += inflater.decompress(body, expected + 1 - len(raw))
                if len(raw) > expected:
                    break
    except zlib.error as exc:
        raise BadImage(f"PNG data does not inflate ({exc})") from None
    if len(raw) != expected:
        raise BadImage("PNG data is not the size its header says")
    rgb = bytearray(width * height * 3)
    prev = bytearray(stride)
    out = 0
    for y in range(height):
        start = y * (stride + 1)
        line = raw[start + 1 : start + 1 + stride]
        _unfilter(line, prev, raw[start], bpp)
        if bpp == 3:
            rgb[out : out + stride] = line
        else:
            # Alpha dropped: a screenshot of an X display is opaque.
            row = bytearray(width * 3)
            row[0::3] = line[0::4]
            row[1::3] = line[1::4]
            row[2::3] = line[2::4]
            rgb[out : out + width * 3] = row
        out += width * 3
        prev = line
    return width, height, bytes(rgb)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: coder-png-decode FILE", file=sys.stderr)
        return 2
    try:
        data = Path(argv[1]).read_bytes()[: MAX_INPUT_BYTES + 1]
        width, height, rgb = decode(data)
    except (OSError, BadImage) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    sys.stdout.write(f"{width} {height}\n")
    sys.stdout.write(base64.b64encode(rgb).decode())
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main(sys.argv))
