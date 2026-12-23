"""The sidecar's finish (deploy/videorender/server.py): a page's `data-finish` grade,
vignette and grain become FFmpeg filters in the render's encoders and on check_video's stills.

The filters are built from clamped numbers and fixed names only, so these pin the parsing,
the chain, where it reaches the CLI, and, with FFmpeg installed, that the chain runs, changes
the picture the way it says and makes the same bytes twice.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jbrain.video import finish as api_finish
from jbrain.video import page_root
from tests.unit import test_videorender_server as sidecar_tests
from tests.unit.test_videorender_server import (
    _DEPLOY,
    _SIZED,
    _load_server,
    _tar,
    _wait,
)

srv = _load_server()
# The sidecar suite's fixtures: a server on scratch with the fake CLI, and its client.
server, client = sidecar_tests.server, sidecar_tests.client

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _page(look: object, size: tuple[int, int] = (1920, 1080)) -> str:
    attr = f" data-finish='{json.dumps(look)}'" if look is not None else ""
    return _SIZED.format(*size).replace("<div id", f"<div{attr} id", 1)


# --- Parsing --------------------------------------------------------------------


def test_a_preset_name_is_its_params() -> None:
    look = srv.parse_finish({"grade": "warm"})
    assert look == srv.Finish(grade={"warmth": 0.45, "saturation": 1.08, "lift": 0.02})


def test_jbfx_look_names_are_presets_too() -> None:
    assert srv.parse_finish({"grade": "noir"}) == srv.parse_finish({"grade": "mono"})
    assert srv.parse_finish({"grade": "vivid"}) == srv.parse_finish({"grade": "punchy"})


def test_params_go_on_top_of_a_preset() -> None:
    look = srv.parse_finish({"grade": {"preset": "mono", "contrast": 1.4}})
    assert look is not None and look.grade == {"saturation": 0.0, "contrast": 1.4}


def test_numbers_are_clamped_into_range() -> None:
    look = srv.parse_finish(
        {"grade": {"contrast": 9, "lift": [-2, 0.1, 2]}, "grain": 4, "vignette": -1}
    )
    assert look == srv.Finish(grade={"contrast": 3.0, "lift": (-0.5, 0.1, 0.5)}, grain=1.0)


def test_a_grade_strength_takes_it_that_far_from_neutral() -> None:
    half = srv.parse_finish({"grade": {"preset": "teal-orange", "strength": 0.5}})
    assert half is not None
    assert half.grade["contrast"] == pytest.approx(1.05)
    assert half.grade["lift"] == pytest.approx((-0.015, 0.005, 0.03))
    full = srv.parse_finish({"grade": {"preset": "warm", "strength": 1}})
    assert full == srv.parse_finish({"grade": "warm"})
    # Clamped like every other number, and nothing at all at 0.
    assert srv.parse_finish({"grade": {"preset": "warm", "strength": 3}}) == full
    assert srv.parse_finish({"grade": {"preset": "punchy", "strength": 0}}) is None
    with pytest.raises(srv.FinishError, match="grade strength must be a number"):
        srv.parse_finish({"grade": {"preset": "warm", "strength": "half"}})


def test_a_finish_that_changes_nothing_is_none() -> None:
    assert srv.parse_finish({}) is None
    assert srv.parse_finish({"grade": "neutral", "grain": 0, "vignette": 0}) is None
    assert srv.parse_finish({"grade": {"contrast": 1, "lift": [0, 0, 0]}}) is None


@pytest.mark.parametrize(
    ("look", "says"),
    [
        ({"glow": 1}, "does not take glow"),
        ({"grade": "sepia"}, "preset 'sepia' is unknown"),
        ({"grade": {"hue": 3}}, "does not take hue"),
        ({"grade": {"contrast": [1, 1, 1]}}, "grade contrast must be a number"),
        ({"grade": {"lift": [0, 0]}}, "one number or three"),
        ({"grade": 3}, "preset name or an object"),
        ({"grain": "lots"}, "grain must be a number"),
        ({"grain": True}, "grain must be a number"),
        ({"vignette": float("nan")}, "vignette must be a number"),
        ({"vignette": 10**400}, "vignette must be a number"),
        (["warm"], "must be a JSON object"),
        # A filtergraph's own syntax is just an unknown name: nothing reaches FFmpeg as text.
        ({"grade": "warm,drawtext=text=x"}, "is unknown"),
        ({"grade": {"preset": ["warm"]}}, "is unknown"),
    ],
)
def test_a_bad_finish_is_refused_with_what_to_write(look: object, says: str) -> None:
    with pytest.raises(srv.FinishError, match=says):
        srv.parse_finish(look)


def test_the_root_attribute_is_read_as_the_api_writes_it() -> None:
    page = _page({"grade": "teal-orange", "grain": 0.3})
    canonical = page_root.canonical_root(page)
    assert 'data-finish="{&quot;grade&quot;' in canonical
    assert srv.page_finish(canonical) == srv.page_finish(page) is not None
    assert srv.page_finish(_SIZED.format(1920, 1080)) is None
    with pytest.raises(srv.FinishError, match="not JSON"):
        srv.page_finish(_page(None).replace("<div id", "<div data-finish='{grade' id", 1))


# --- The filter chain -----------------------------------------------------------


def test_only_the_tone_curve_runs_in_rgb() -> None:
    rgb, yuv = srv.finish_filters(
        srv.parse_finish({"grade": "teal-orange", "grain": 0.5, "vignette": 0.5})
    )
    assert rgb.startswith("lutrgb=r='clip(") and "vignette" not in rgb and "lut" not in rgb[3:]
    chroma = "'clip((val-128)*1.15+128,0,255)'"
    assert yuv.startswith(f"lutyuv=y=val:u={chroma}:v={chroma},vignette=angle=")
    assert yuv.endswith(f",noise=c0s=15:c0f=t:c0_seed={srv.GRAIN_SEED}")


def test_saturation_alone_needs_no_tone_curve() -> None:
    rgb, yuv = srv.finish_filters(srv.parse_finish({"grade": {"saturation": 0.5}}))
    assert rgb == "" and yuv.startswith("lutyuv=")


def test_a_draft_grain_is_the_full_grain_averaged_down() -> None:
    look = srv.parse_finish({"grain": 0.6})
    assert srv.finish_filters(look) == ("", "noise=c0s=18:c0f=t:c0_seed=1847")
    assert srv.finish_filters(look, 1 / 3) == ("", "noise=c0s=6:c0f=t:c0_seed=1847")
    # So faint a draft would round it to nothing: no filter at all.
    assert srv.finish_filters(srv.parse_finish({"grain": 0.01}), 1 / 3) == ("", "")


def test_a_vignette_darkens_the_corners_by_its_amount() -> None:
    import math

    rgb, yuv = srv.finish_filters(srv.parse_finish({"vignette": 0.55}))
    assert rgb == "" and yuv.startswith("vignette=angle=")
    angle = float(yuv.removeprefix("vignette=angle="))
    assert math.cos(angle) ** 4 == pytest.approx(0.45, abs=1e-3)


# --- Where it reaches the CLI ---------------------------------------------------


def test_a_render_carries_the_finish_to_its_encoders(client: TestClient, tmp_path: Path) -> None:
    project = _tar({"index.html": _page({"grade": "warm", "grain": 0.3})})
    job = _wait(client, client.post("/jobs", content=project).json()["id"])
    assert job["state"] == "done"
    env = json.loads((tmp_path / "env.json").read_text())
    assert env["JB_FINISH_RGB"].startswith("lutrgb=")
    assert env["JB_FINISH_YUV"].endswith(",noise=c0s=9:c0f=t:c0_seed=1847")
    # The image's patch adds it to the SDR conversion; an HDR render would skip it.
    assert "--sdr" in json.loads((tmp_path / "argv.json").read_text())


def test_a_draft_carries_its_scale_and_a_lighter_grain(client: TestClient, tmp_path: Path) -> None:
    project = _tar({"index.html": _page({"grain": 0.3})})
    job = _wait(client, client.post("/jobs?quality=draft", content=project).json()["id"])
    assert job["state"] == "done"
    env = json.loads((tmp_path / "env.json").read_text())
    assert env["JB_FINISH_YUV"] == "noise=c0s=3:c0f=t:c0_seed=1847"
    assert "JB_FINISH_RGB" not in env and float(env["JB_DRAFT_SCALE"]) > 0


def test_a_page_without_a_finish_sets_none(client: TestClient, tmp_path: Path) -> None:
    project = _tar({"index.html": _page(None)})
    assert _wait(client, client.post("/jobs", content=project).json()["id"])["state"] == "done"
    env = json.loads((tmp_path / "env.json").read_text())
    assert not {"JB_FINISH_RGB", "JB_FINISH_YUV"} & set(env)


def test_a_bad_finish_fails_the_job_with_its_sentence(client: TestClient, tmp_path: Path) -> None:
    project = _tar({"index.html": _page({"grade": "sepia"})})
    job = _wait(client, client.post("/jobs", content=project).json()["id"])
    assert job["state"] == "failed"
    assert job["error"].startswith("finish grade preset 'sepia' is unknown")
    assert not (tmp_path / "argv.json").exists()


def test_stills_get_the_page_finish(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str | None] = []

    async def fake(png: bytes, look: str | None, work: Path) -> bytes:
        seen.append(look)
        return b"finished" + png

    monkeypatch.setattr(server, "finish_still", fake)
    project = _tar({"index.html": _page({"vignette": 0.4})})
    stills = client.post("/snapshots?at=1,2", content=project).json()["stills"]
    assert len(stills) == 2 and len(seen) == 2
    assert seen[0] == server.still_finish_filter(server.parse_finish({"vignette": 0.4}))
    import base64

    assert base64.b64decode(stills[0]["png_base64"]).startswith(b"finished")


def test_the_image_puts_the_finish_into_every_encoder() -> None:
    """The image build applies these to the pinned HyperFrames and fails if they no longer
    match; this pins that they stay wired to the names the server sets."""
    dockerfile = (_DEPLOY / "Dockerfile.videorender").read_text()
    assert (
        "[process.env.JB_FINISH_RGB, SDR_RGB_TO_BT709_FILTER, '\n"
        "     'process.env.JB_FINISH_YUV, SDR_BT709_TV_SETPARAMS_FILTER]" in dockerfile
    )
    assert "if (!process.env.JB_FINISH_RGB && !process.env.JB_FINISH_YUV && '" in dockerfile
    assert (srv.FINISH_RGB_ENV, srv.FINISH_YUV_ENV) == ("JB_FINISH_RGB", "JB_FINISH_YUV")


def test_the_api_refuses_what_the_sidecar_refuses() -> None:
    """Two halves of one rule: check_video refuses early with the same keys, presets and
    ranges the sidecar builds from."""
    assert api_finish.KEYS == srv.FINISH_KEYS
    assert tuple(srv.GRADE_PRESETS) == api_finish.PRESETS
    assert api_finish.ALIASES == srv.GRADE_ALIASES
    assert {k: v[:2] for k, v in srv.GRADE_RANGES.items()} == api_finish.GRADE_RANGES
    assert api_finish.GRADE_CHANNELS == srv.GRADE_CHANNELS
    assert api_finish.GRADE_STRENGTH_RANGE == srv.GRADE_STRENGTH_RANGE


# --- With FFmpeg: the chain runs and does what it says --------------------------

# HyperFrames' encoder chain with the image's patch in place (Dockerfile.videorender).
_CAPTURE = "scale=in_color_matrix=bt601:in_range=pc:flags=neighbor+accurate_rnd,format=gbrp"
_TO_709 = "scale=out_color_matrix=bt709:out_range=tv:flags=neighbor"
_TAGS = "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"


def _encode(look: dict[str, object] | None, out: Path, *, scale: float = 1.0) -> Path:
    rgb, yuv = srv.finish_filters(srv.parse_finish(look) if look else None, scale)
    vf = ",".join(p for p in (_CAPTURE, rgb, _TO_709, yuv, _TAGS) if p)
    subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi",
            "-i", "testsrc2=s=320x180:r=30:d=0.5", "-vf", vf, "-c:v", "libx264",
            "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p", str(out),
        ],
        check=True,
    )  # fmt: skip
    return out


def _frames(path: Path) -> bytes:
    return subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(path), "-f", "rawvideo", "-pix_fmt",
         "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip


def _mean(frames: bytes, channel: int) -> float:
    values = frames[channel::3]
    return sum(values) / len(values)


@needs_ffmpeg
@pytest.mark.parametrize("preset", [*srv.GRADE_PRESETS, *srv.GRADE_ALIASES])
def test_every_preset_is_a_chain_ffmpeg_runs(preset: str, tmp_path: Path) -> None:
    _encode({"grade": preset, "grain": 0.4, "vignette": 0.4}, tmp_path / "out.mp4")


@needs_ffmpeg
def test_a_finished_encode_is_the_same_bytes_every_time(tmp_path: Path) -> None:
    look = {"grade": "teal-orange", "grain": 0.5, "vignette": 0.5}
    first = _frames(_encode(look, tmp_path / "a.mp4"))
    assert first == _frames(_encode(look, tmp_path / "b.mp4"))
    assert first != _frames(_encode(None, tmp_path / "plain.mp4"))


@needs_ffmpeg
def test_the_grade_moves_colour_the_way_it_says(tmp_path: Path) -> None:
    plain = _frames(_encode(None, tmp_path / "p.mp4"))
    warm = _frames(_encode({"grade": {"warmth": 1}}, tmp_path / "w.mp4"))
    assert _mean(warm, 0) > _mean(plain, 0) + 5
    assert _mean(warm, 2) < _mean(plain, 2) - 5
    mono = _frames(_encode({"grade": "mono"}, tmp_path / "m.mp4"))
    pixels = [mono[i : i + 3] for i in range(0, len(mono), 3)]
    assert max(max(p) - min(p) for p in pixels) <= 6  # chroma subsampling's rounding only


@needs_ffmpeg
def test_a_weaker_grade_moves_colour_less(tmp_path: Path) -> None:
    plain = _mean(_frames(_encode(None, tmp_path / "p.mp4")), 0)
    full = _mean(_frames(_encode({"grade": {"warmth": 1}}, tmp_path / "f.mp4")), 0)
    half = _frames(_encode({"grade": {"warmth": 1, "strength": 0.5}}, tmp_path / "h.mp4"))
    assert plain < _mean(half, 0) < full


@needs_ffmpeg
def test_the_vignette_darkens_the_corners_not_the_middle(tmp_path: Path) -> None:
    def corner_and_middle(frames: bytes) -> tuple[int, int]:
        w, frame = 320, frames[: 320 * 180 * 3]
        at = lambda x, y: sum(frame[(y * w + x) * 3 : (y * w + x) * 3 + 3])  # noqa: E731
        return at(2, 2), at(160, 90)

    plain = corner_and_middle(_frames(_encode(None, tmp_path / "p.mp4")))
    dark = corner_and_middle(_frames(_encode({"vignette": 0.9}, tmp_path / "v.mp4")))
    assert dark[0] < plain[0] * 0.4
    assert dark[1] == pytest.approx(plain[1], abs=12)


@needs_ffmpeg
def test_grain_is_luma_noise_and_lighter_in_a_draft(tmp_path: Path) -> None:
    def spread(frames: bytes) -> float:
        frame = frames[: 320 * 180 * 3]
        # Sum of neighbour differences: noise raises it, flat test-card areas keep it low.
        return sum(abs(frame[i] - frame[i + 3]) for i in range(0, len(frame) - 3, 3)) / len(frame)

    plain = spread(_frames(_encode(None, tmp_path / "p.mp4")))
    full = spread(_frames(_encode({"grain": 0.6}, tmp_path / "f.mp4")))
    draft = spread(_frames(_encode({"grain": 0.6}, tmp_path / "d.mp4", scale=1 / 3)))
    assert full > draft > plain


@needs_ffmpeg
def test_a_still_gets_the_same_finish(tmp_path: Path) -> None:
    import asyncio

    png = tmp_path / "s.png"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180",
         "-frames:v", "1", str(png)],
        check=True,
    )  # fmt: skip
    look = srv.still_finish_filter(srv.parse_finish({"grade": "mono", "grain": 0.3}))
    out = asyncio.run(srv.finish_still(png.read_bytes(), look, tmp_path))
    assert out.startswith(b"\x89PNG") and out != png.read_bytes()
    assert out == asyncio.run(srv.finish_still(png.read_bytes(), look, tmp_path))
    # FFmpeg failing keeps the still as it was rather than losing it.
    assert asyncio.run(srv.finish_still(b"not a png", look, tmp_path)) == b"not a png"
    assert asyncio.run(srv.finish_still(b"x", None, tmp_path)) == b"x"


@needs_ffmpeg
def test_a_still_keeps_its_whites_through_a_saturation_change(tmp_path: Path) -> None:
    """lutyuv clips luma to TV range unless told otherwise, which greyed a full-range still."""
    import asyncio

    png = tmp_path / "white.png"
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "color=white:s=64x64",
         "-frames:v", "1", str(png)],
        check=True,
    )  # fmt: skip
    look = srv.still_finish_filter(srv.parse_finish({"grade": "punchy"}))
    out = tmp_path / "out.png"
    out.write_bytes(asyncio.run(srv.finish_still(png.read_bytes(), look, tmp_path)))
    raw = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "rgb24",
         "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    assert min(raw) >= 253
