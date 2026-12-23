"""The `videorender` sidecar's span renders: part of a page rendered again and spliced into the
earlier render, or rendered alone as a clip (deploy/videorender/server.py "Span renders").

The CLI is faked as in `test_videorender_server.py`, here by a script that records its argv
and "renders" a clip made beforehand by real FFmpeg, so the splice itself runs for real: the
frames outside the span must be the base's own, bit for bit, and the length the base's.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import types
from fractions import Fraction
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.unit.test_videorender_server import _tar, _wait, client, server  # noqa: F401

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg not installed",
)

# Records its argv and copies the clip the test made to the output, as a render of the span.
_SPAN_CLI = """\
import json, os, shutil, sys
from pathlib import Path

args = sys.argv[3:]
Path(os.environ["VR_TEST_OUT"], "argv.json").write_text(json.dumps(sys.argv))
out = Path(args[args.index("-o") + 1])
shutil.copyfile(Path(os.environ["VR_TEST_OUT"], "clip.mp4"), out)
print("@hf-progress " + json.dumps({"code": "capture", "done": 3, "total": 3}), flush=True)
"""

# 6 s of 320x180 at 30 fps, a keyframe every second.
_PAGE = (
    '<div id="root" data-composition-id="v" data-start="0" data-duration="{seconds}"'
    ' data-width="{w}" data-height="{h}"></div>'
)


def _encode(path: Path, *, source: str, seconds: float, profile: str = "high") -> None:
    """An MP4 as HyperFrames makes one (H.264 with B-frames, AAC), from a lavfi `source`."""
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source]
    cmd += ["-f", "lavfi", "-i", "sine=f=330:sample_rate=48000", "-t", f"{seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-g", "30"]
    cmd += ["-profile:v", profile, "-pix_fmt", "yuv420p", "-ac", "2", "-c:a", "aac"]
    subprocess.run([*cmd, "-shortest", "-movflags", "+faststart", str(path)], check=True)


def _frames(path: Path) -> list[str]:
    out = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(path), "-map", "0:v", "-f", "framemd5", "-"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [line.rsplit(",", 1)[1].strip() for line in out.splitlines() if not line.startswith("#")]


@pytest.fixture
def span_cli(
    server: types.ModuleType,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Path:
    cli = tmp_path / "span-cli"
    cli.write_text(f"#!{sys.executable}\n{_SPAN_CLI}")
    cli.chmod(0o755)
    monkeypatch.setattr(server, "CLI", str(cli))
    return tmp_path


def _job(client: TestClient, query: str, files: dict[str, bytes | str]) -> dict:  # noqa: F811
    started = client.post(f"/jobs?{query}", content=_tar(files))
    assert started.status_code == 202, started.text
    return _wait(client, started.json()["id"])


def _argv(out: Path) -> list[str]:
    return json.loads((out / "argv.json").read_text())


# --- The splice, for real -------------------------------------------------------------


@needs_ffmpeg
def test_a_span_is_spliced_into_the_base_and_the_rest_is_the_bases_own(
    client: TestClient,  # noqa: F811
    span_cli: Path,
    tmp_path: Path,
) -> None:
    base, clip = tmp_path / "base.mp4", tmp_path / "clip.mp4"
    _encode(base, source="testsrc2=s=320x180:r=30", seconds=6)
    # The revised page's frames from 2 s to 4 s: the span, widened to the base's keyframes.
    _encode(clip, source="testsrc2=s=320x180:r=30,negate", seconds=2)
    page = _PAGE.format(seconds=6, w=320, h=180)
    job = _job(
        client,
        "quality=standard&start_s=2.5&end_s=3.5",
        {"index.html": page, "_jb_base.mp4": base.read_bytes()},
    )
    assert job["state"] == "done", job
    assert job["spliced"] is True and job["span"] == [2.0, 4.0]
    # The card reads the video's length from its frames: the base's, not the span's.
    assert (job["done"], job["total"]) == (180, 180)
    assert "splice" in job["timings"]
    argv = _argv(span_cli)
    assert argv[argv.index("--start") + 1] == "2.000000"
    assert argv[argv.index("--end") + 1] == "4.000000"
    assert "--sdr" in argv

    spliced = tmp_path / "spliced.mp4"
    spliced.write_bytes(client.get(f"/jobs/{job['id']}/output").content)
    got, before, span = _frames(spliced), _frames(base), _frames(clip)
    assert len(got) == 180
    assert got[:60] == before[:60] and got[120:] == before[120:]
    assert got[60:120] == span
    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "csv=p=0",
         str(spliced)],
        check=True, capture_output=True, text=True,
    ).stdout.split()  # fmt: skip
    kinds = dict(line.split(",") for line in streams)
    assert set(kinds) == {"video", "audio"}
    assert float(kinds["audio"]) == pytest.approx(6.0, abs=0.05)
    # The earlier render is the owner's video: it goes with the job's other files.
    assert not (span_cli / "scratch" / job["id"] / "base.mp4").exists()


@needs_ffmpeg
def test_a_span_encoded_unlike_the_base_fails_rather_than_join_badly(
    client: TestClient,  # noqa: F811
    span_cli: Path,
    tmp_path: Path,
    server: types.ModuleType,  # noqa: F811
) -> None:
    base, clip = tmp_path / "base.mp4", tmp_path / "clip.mp4"
    _encode(base, source="testsrc2=s=320x180:r=30", seconds=6)
    _encode(clip, source="testsrc2=s=320x180:r=30", seconds=2, profile="baseline")
    job = _job(
        client,
        "quality=standard&start_s=2&end_s=4",
        {"index.html": _PAGE.format(seconds=6, w=320, h=180), "_jb_base.mp4": base.read_bytes()},
    )
    assert job["state"] == "failed" and job["error"] == server.SPLICE_MISMATCH


@needs_ffmpeg
def test_a_base_of_another_size_renders_the_page_whole_and_says_why(
    client: TestClient,  # noqa: F811
    span_cli: Path,
    tmp_path: Path,
) -> None:
    base = tmp_path / "base.mp4"
    _encode(base, source="testsrc2=s=320x180:r=30", seconds=6)
    shutil.copyfile(base, tmp_path / "clip.mp4")
    job = _job(
        client,
        "quality=standard&start_s=2&end_s=4",
        {"index.html": _PAGE.format(seconds=6, w=640, h=360), "_jb_base.mp4": base.read_bytes()},
    )
    assert job["state"] == "done"
    assert job["spliced"] is False and job["span"] is None
    assert "320x180" in job["span_note"]
    assert "--start" not in _argv(span_cli)


@needs_ffmpeg
def test_a_span_that_reaches_both_ends_renders_whole(
    client: TestClient,  # noqa: F811
    span_cli: Path,
    tmp_path: Path,
) -> None:
    base = tmp_path / "base.mp4"
    # One keyframe only: any span widens to the whole video.
    _encode(base, source="testsrc2=s=320x180:r=30", seconds=1)
    shutil.copyfile(base, tmp_path / "clip.mp4")
    job = _job(
        client,
        "quality=standard&start_s=0.2&end_s=0.5",
        {"index.html": _PAGE.format(seconds=1, w=320, h=180), "_jb_base.mp4": base.read_bytes()},
    )
    assert job["state"] == "done" and job["spliced"] is False
    assert "rendered whole" in job["span_note"]
    assert "--start" not in _argv(span_cli)


# --- A clip, and what is refused ------------------------------------------------------


def test_a_span_without_a_base_renders_alone_as_a_clip(
    client: TestClient,  # noqa: F811
    span_cli: Path,
) -> None:
    (span_cli / "clip.mp4").write_bytes(b"\x00\x00\x00\x18ftypmp42clip")
    job = _job(
        client,
        "quality=draft&fps=30&start_s=1.01&end_s=2.5",
        {"index.html": _PAGE.format(seconds=6, w=1920, h=1080)},
    )
    assert job["state"] == "done"
    assert job["span"] == [pytest.approx(1.0), 2.5] and job["spliced"] is False
    argv = _argv(span_cli)
    # On the frame: 1.01 s at 30 fps is frame 30.
    assert argv[argv.index("--start") + 1] == "1.000000"
    assert argv[argv.index("--end") + 1] == "2.500000"


@pytest.mark.parametrize(
    "query",
    ["start_s=2", "end_s=2", "start_s=3&end_s=2", "start_s=-1&end_s=2", "start_s=1&end_s=901"],
)
def test_a_span_is_a_start_before_an_end(client: TestClient, query: str) -> None:  # noqa: F811
    assert client.post(f"/jobs?{query}", content=_tar({"index.html": "x"})).status_code == 422


@pytest.mark.parametrize("query", ["quality=standard", "quality=draft&start_s=1&end_s=2"])
def test_a_base_comes_only_with_a_full_quality_span(
    client: TestClient,  # noqa: F811
    server: types.ModuleType,  # noqa: F811
    query: str,
) -> None:
    files = {"index.html": _PAGE.format(seconds=6, w=320, h=180), "_jb_base.mp4": b"mp4"}
    assert client.post(f"/jobs?{query}", content=_tar(files)).status_code == 422
    assert not any(server.SCRATCH.iterdir())


# --- The pieces -----------------------------------------------------------------------


def _base(module: types.ModuleType, **over: object) -> object:
    values: dict[str, object] = {
        "frames": 300,
        # Two frames of B-frame delay: each keyframe decodes 2/30 s before it shows.
        "keyframes": {k: (Fraction(k, 30), Fraction(k - 2, 30)) for k in (0, 125, 250)},
        "width": 1920,
        "height": 1080,
        "fps": Fraction(30),
        "pix_fmt": "yuv420p",
        "codec": "h264",
        "extradata": "x",
        "has_audio": True,
    }
    values.update(over)
    return module.SpliceBase(**values)


def test_a_span_widens_to_the_keyframes_around_it(server: types.ModuleType) -> None:  # noqa: F811
    keys = [0, 125, 250]
    assert server.snap_span(keys, 300, 130, 200) == (125, 250)
    assert server.snap_span(keys, 300, 125, 250) == (125, 250)
    assert server.snap_span(keys, 300, 260, 290) == (250, 300)
    assert server.snap_span(keys, 300, 10, 20) == (0, 125)


def test_the_cut_times_keep_each_keyframe_on_its_own_side(
    server: types.ModuleType,  # noqa: F811
) -> None:
    """The base's first stretch ends where its keyframe at 125/30 s decodes (123/30 s, B-frames
    first), the second starts where the keyframe at 250/30 s shows, each rounded to the side
    that keeps the keyframe out of the one and in the other, and every stretch says its length
    in frames, so nothing after it shifts by the B-frame delay."""
    text = server.concat_list(_base(server), 125, 250)
    assert text.splitlines() == [
        "ffconcat version 1.0",
        "file base.mp4",
        "outpoint 4.100000",
        "duration 4.166666",
        "file span.mp4",
        "duration 4.166666",
        "file base.mp4",
        "inpoint 8.333334",
    ]
    # A span from the start, or to the end, has no stretch of the base on that side.
    assert "outpoint" not in server.concat_list(_base(server), 0, 125)
    assert "inpoint" not in server.concat_list(_base(server), 250, 300)


def test_the_sound_is_cut_where_the_picture_is(server: types.ModuleType) -> None:  # noqa: F811
    graph = server.splice_audio_graph(_base(server), True, 125, 250)
    assert "[1:a]atrim=start=0.000000:end=4.166667" in graph
    assert "[2:a]atrim=start=0.000000:end=4.166667" in graph
    assert "[1:a]atrim=start=8.333333:end=10.000000" in graph
    assert graph.endswith("concat=n=3:v=0:a=1[a]")
    # A side without sound is silence of its length; neither with sound is no sound at all.
    silent = server.splice_audio_graph(_base(server, has_audio=False), True, 0, 125)
    assert "anullsrc" in silent and "[1:a]" not in silent and "concat=n=2" in silent
    assert server.splice_audio_graph(_base(server, has_audio=False), False, 0, 125) is None
    assert "-an" in server.splice_command(Path("/j"), None, Path("/j/out.mp4"))


def test_keyframes_are_read_by_frame_index(server: types.ModuleType) -> None:  # noqa: F811
    out = b"0,-1024,K__\n512,-512,___\n1024,0,___\n4096,3072,K__\n1536,3584,___\n"
    frames, keys = server.read_keyframes(out, Fraction(1, 15360), Fraction(30))
    assert frames == 5
    assert keys == {
        0: (Fraction(0), Fraction(-1024, 15360)),
        8: (Fraction(4096, 15360), Fraction(3072, 15360)),
    }
    # A file that does not start on a keyframe cannot be cut by copy.
    assert server.read_keyframes(b"512,0,K__\n", Fraction(1, 15360), Fraction(30)) is None
    assert server.read_keyframes(b"x\n", Fraction(1, 15360), Fraction(30)) is None


def test_a_base_must_be_the_pages_size_rate_and_length(
    server: types.ModuleType,  # noqa: F811
) -> None:
    page = _PAGE.format(seconds=10, w=1920, h=1080)
    assert server.base_mismatch(_base(server), page, 30) == ""
    assert "frames" in server.base_mismatch(_base(server, frames=301), page, 30)
    assert "fps" in server.base_mismatch(_base(server), page, 25)
    assert "1280x720" in server.base_mismatch(_base(server, width=1280, height=720), page, 30)
    assert "8-bit" in server.base_mismatch(_base(server, pix_fmt="yuv420p10le"), page, 30)
