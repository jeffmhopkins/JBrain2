"""The automatic checks of a made video (jbrain.video.qc): what video_status flags before jerv
watches it."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from jbrain.video import qc

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
GOOD = {"lufs": -16.1, "true_peak_dbtp": -1.5, "target_lufs": -16.0, "ok": True, "notes": []}


def test_a_clean_render_has_no_flags() -> None:
    assert qc.red_flags(GOOD, duration=12.0, declared=12.0, black=(0.2, 0.0)) == []


def test_silence_loudness_length_and_black_ends_are_each_flagged() -> None:
    assert qc.red_flags(None, duration=None, declared=None, black=None) == [
        "it is silent (no sound was measured); fine only if it is meant to be"
    ]
    hushed = {**GOOD, "lufs": -70.0, "ok": False, "notes": ["overall -70.0 LUFS"]}
    assert qc.red_flags(hushed, duration=None, declared=None, black=None)[0].startswith(
        "it is silent"
    )
    loud = {
        **GOOD,
        "ok": False,
        "notes": ["loud at 1:42 (-9.0 LUFS)", "peaks at 0.3 dBTP, over -1"],
    }
    assert qc.red_flags(loud, duration=8.0, declared=12.0, black=(1.5, 1.2)) == [
        "loud at 1:42 (-9.0 LUFS)",
        "peaks at 0.3 dBTP, over -1",
        "it runs 8 s, but its page declares 12 s",
        "the first 1.5 s are black",
        "the last 1.2 s are black",
    ]


def test_black_is_counted_only_where_it_opens_or_closes_the_video() -> None:
    assert qc.black_at_ends([(0.0, 1.5)], [(0.8, 1.97)], window_end=2.0) == (1.5, 1.17)
    # Black in the middle of a window is a cut, not an end.
    assert qc.black_at_ends([(0.4, 1.6)], [(0.1, 1.2)], window_end=2.0) == (0.0, 0.0)
    assert qc.black_spans("[blackdetect @ 0x1] black_start:0 black_end:1.5 black_duration:1.5") == [
        (0.0, 1.5)
    ]


@pytest.fixture
def black_ended(tmp_path: Path) -> Path:
    """5.2 s: 1.5 s of black, 2.5 s of red, 1.2 s of black."""
    out = tmp_path / "v.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:d=1.5:r=30",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=320x180:d=2.5:r=30",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:d=1.2:r=30",
            "-filter_complex",
            "[0][1][2]concat=n=3:v=1:a=0",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],  # fmt: skip
        check=True,
    )
    return out


@needs_ffmpeg
async def test_black_ends_reads_a_real_file_once(black_ended: Path) -> None:
    out = black_ended
    opening, closing = await qc.black_ends("sha-of-v", out, 5.2) or (0.0, 0.0)
    assert opening == pytest.approx(1.5, abs=0.1) and closing >= qc.MIN_BLACK_S
    out.unlink()
    # Remembered by its sha: a render never changes, so a second status check costs nothing.
    assert await qc.black_ends("sha-of-v", out, 5.2) == (opening, closing)
    assert await qc.black_ends("another", out.parent / "missing.mp4", 5.2) is None
