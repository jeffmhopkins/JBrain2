"""The screenshot decoder the throwaway container runs (deploy/coder/desktop).

It reads hostile bytes, so what is pinned is that it answers pixels only for the PNGs
the desktop's screenshots are, refuses everything else with a reason, and never
inflates past the size the header promises.
"""

from __future__ import annotations

import base64
import importlib.util
import struct
import sys
import zlib
from pathlib import Path
from typing import Any

import pytest

DESKTOP = Path(__file__).resolve().parents[2] / "deploy" / "coder" / "desktop"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location(
        "png_decode", DESKTOP / "png_decode.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["png_decode"] = module
    spec.loader.exec_module(module)
    return module


pd = _load()


def _chunk(kind: bytes, body: bytes) -> bytes:
    crc = struct.pack(">I", zlib.crc32(kind + body))
    return struct.pack(">I", len(body)) + kind + body + crc


def _png(
    width: int,
    height: int,
    rows: list[bytes],
    *,
    colour: int = 2,
    depth: int = 8,
    interlace: int = 0,
    idat_split: int = 0,
) -> bytes:
    header = struct.pack(">IIBBBBB", width, height, depth, colour, 0, 0, interlace)
    data = zlib.compress(b"".join(rows))
    idats = [data[:idat_split], data[idat_split:]] if idat_split else [data]
    return (
        pd.SIGNATURE
        + _chunk(b"IHDR", header)
        + b"".join(_chunk(b"IDAT", d) for d in idats)
        + _chunk(b"IEND", b"")
    )


def _filter(kind: int, line: bytes, prev: bytes, bpp: int) -> bytes:
    """The encoder side of each PNG filter, to round-trip through the decoder."""
    out = bytearray()
    for i, x in enumerate(line):
        a = line[i - bpp] if i >= bpp else 0
        b = prev[i]
        c = prev[i - bpp] if i >= bpp else 0
        if kind == 0:
            pred = 0
        elif kind == 1:
            pred = a
        elif kind == 2:
            pred = b
        elif kind == 3:
            pred = (a + b) >> 1
        else:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
        out.append((x - pred) & 0xFF)
    return bytes([kind]) + bytes(out)


def _pixels(width: int, height: int, bpp: int) -> list[bytes]:
    return [
        bytes(
            (x * 7 + y * 13 + k * 31) & 0xFF for x in range(width) for k in range(bpp)
        )
        for y in range(height)
    ]


@pytest.mark.parametrize("colour,bpp", [(2, 3), (6, 4)])
def test_every_filter_round_trips(colour: int, bpp: int) -> None:
    width, height = 5, 5
    lines = _pixels(width, height, bpp)
    prev = bytes(width * bpp)
    rows = []
    for y, line in enumerate(lines):
        rows.append(_filter(y % 5, line, prev, bpp))
        prev = line
    w, h, rgb = pd.decode(_png(width, height, rows, colour=colour, idat_split=7))
    expected = b"".join(
        bytes(b for i, b in enumerate(line) if i % bpp < 3) for line in lines
    )
    assert (w, h) == (width, height) and rgb == expected


@pytest.mark.parametrize(
    "data,reason",
    [
        (b"GIF89a", "not a PNG"),
        (pd.SIGNATURE + b"\x00\x00", "past the end"),
        (pd.SIGNATURE + struct.pack(">I", 99) + b"IHDR" + b"x" * 8, "past the end"),
        (pd.SIGNATURE + _chunk(b"IHDR", b"x" * 13)[:-1] + b"!", "CRC"),
        (pd.SIGNATURE + _chunk(b"tEXt", b"") + _chunk(b"IEND", b""), "IHDR"),
        (pd.SIGNATURE + _chunk(b"IHDR", b"x" * 12) + _chunk(b"IEND", b""), "IHDR"),
        (b"\x00" * (pd.MAX_INPUT_BYTES + 1), "over"),
    ],
)
def test_malformed_files_are_refused(data: bytes, reason: str) -> None:
    with pytest.raises(pd.BadImage, match=reason):
        pd.decode(data)


@pytest.mark.parametrize(
    "kwargs,size,reason",
    [
        ({}, (1921, 1), "over 1920x1200"),
        ({}, (1, 1201), "over 1920x1200"),
        ({}, (0, 1), "over"),
        ({"depth": 16}, (1, 1), "8-bit"),
        ({"colour": 3}, (1, 1), "8-bit"),
        ({"interlace": 1}, (1, 1), "non-interlaced"),
    ],
)
def test_unsupported_headers_are_refused(
    kwargs: dict[str, int], size: tuple[int, int], reason: str
) -> None:
    with pytest.raises(pd.BadImage, match=reason):
        pd.decode(_png(size[0], size[1], [b"\x00\x00\x00\x00"], **kwargs))


def test_an_unknown_filter_is_refused() -> None:
    with pytest.raises(pd.BadImage, match="filter 5"):
        pd.decode(_png(1, 1, [b"\x05\x00\x00\x00"]))


def test_a_short_or_long_stream_is_refused() -> None:
    with pytest.raises(pd.BadImage, match="size its header"):
        pd.decode(_png(2, 2, [b"\x00" * 7]))
    # A bomb: far more than the header promises stops one byte past it.
    with pytest.raises(pd.BadImage, match="size its header"):
        pd.decode(_png(2, 2, [b"\x00" * 100_000, b"\x00" * 100_000]))


def test_a_broken_stream_is_refused() -> None:
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    data = (
        pd.SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", b"\xff\xff not zlib")
        + _chunk(b"IEND", b"")
    )
    with pytest.raises(pd.BadImage, match="inflate"):
        pd.decode(data)


def test_main_prints_size_then_base64(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "in.png"
    path.write_bytes(_png(2, 1, [b"\x00" + bytes(range(6))]))
    assert pd.main(["coder-png-decode", str(path)]) == 0
    head, body = capsys.readouterr().out.split("\n", 1)
    assert head == "2 1" and base64.b64decode(body) == bytes(range(6))


def test_main_refuses_with_a_reason(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "in.png"
    path.write_bytes(b"nope")
    assert pd.main(["coder-png-decode", str(path)]) == 2
    assert "refused: not a PNG" in capsys.readouterr().err
    assert pd.main(["coder-png-decode", str(tmp_path / "missing")]) == 2
    assert pd.main(["coder-png-decode"]) == 2
    assert "usage" in capsys.readouterr().err
