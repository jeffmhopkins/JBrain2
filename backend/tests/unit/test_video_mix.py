"""The build-time sound mix (video.mix): measured gain staging, riding, ducking, the voice
bus and the master limiter, written as HyperFrames attributes."""

from __future__ import annotations

import asyncio
import html
import io
import json
import math
import re
import shutil
import wave
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pytest

from jbrain.media import run_media_proc
from jbrain.video import mix
from jbrain.video.mix import (
    CEILING_DBTP,
    DUCK_LU,
    MAX_LANE_POINTS,
    STEP_S,
    TARGET_LUFS,
    Loudness,
    LoudnessError,
    apply_mix,
    audio_check,
    lane_points,
    measure_bytes,
    mix_page,
    parse_ebur128,
)

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")


def _loud(integrated: float, short: list[float] | np.ndarray, peak: float = -3.0) -> Loudness:
    return Loudness(integrated=integrated, lra=5.0, true_peak=peak, short=np.asarray(short, float))


def _flat(level: float, seconds: float) -> Loudness:
    return _loud(level, np.full(int(round(seconds / STEP_S)), level))


def _page(body: str, root: str = "") -> str:
    return (
        '<!doctype html><html><head></head><body><div id="root" data-composition-id="v"'
        f' data-start="0" data-duration="40" data-width="640" data-height="360"{root}>'
        f"{body}</div></body></html>"
    )


BED = '<audio id="track" src="assets/m.wav" data-start="0" data-duration="40" data-volume="1">'
LINE = (
    '<audio id="n{i}" src="assets/n{i}.wav" data-start="{start}" data-duration="4"'
    ' data-volume="1" data-audio-group="voiceover">'
)


def _tag(page: str, element_id: str) -> str:
    m = re.search(rf'<audio\b[^>]*\bid="{element_id}"[^>]*>', page)
    assert m is not None
    return m.group(0)


def _attr(tag: str, name: str) -> str | None:
    m = re.search(rf'\s{name}="([^"]*)"', tag)
    return html.unescape(m.group(1)) if m else None


def _lane(page: str, element_id: str = "track") -> list[dict[str, float]]:
    raw = _attr(_tag(page, element_id), "data-automation")
    assert raw is not None
    lanes = json.loads(raw)["lanes"]
    assert lanes[0]["target"] == "volume"
    return lanes[0]["points"]


def _gain_at(points: list[dict[str, float]], t: float) -> float:
    """The lane's gain in dB at t, interpolated linearly as HyperFrames does."""
    ts = [p["t"] for p in points]
    vs = [p["v"] for p in points]
    return 20 * math.log10(float(np.interp(t, ts, vs)))


# ---- reading ffmpeg ------------------------------------------------------------------------


def _frame(t: float, m: str, s: str, i: str, tpk: str) -> str:
    return (
        f"[Parsed_ebur128_0 @ 0x1] t: {t:<10} TARGET:-23 LUFS    M:{m} S:{s}     I: {i} LUFS"
        f"       LRA:   0.0 LU  FTPK: {tpk} {tpk} dBFS  TPK: {tpk} {tpk} dBFS\n"
    )


LOG = (
    _frame(0.0999792, "-120.7", "-120.7", "-70.0", "-15.1")
    + _frame(0.199979, " -20.0", " -18.5", "-70.0", "-15.1")
    + _frame(0.299979, " -11.0", " -14.1", "-14.9", " -6.0")
    + """[Parsed_ebur128_0 @ 0x1] Summary:

  Integrated loudness:
    I:         -14.1 LUFS
    Threshold: -25.4 LUFS

  Loudness range:
    LRA:         6.2 LU
    Threshold: -34.1 LUFS
    LRA low:   -18.5 LUFS
    LRA high:  -12.3 LUFS

  True peak:
    Peak:       -6.0 dBFS
"""
)


def test_the_meter_log_reads_into_loudness() -> None:
    loud = parse_ebur128(LOG)
    assert (loud.integrated, loud.lra, loud.true_peak) == (-14.1, 6.2, -6.0)
    # ffmpeg's -120.7 is a window with nothing in it yet: silence, not a level.
    assert loud.short[0] == -math.inf
    assert list(loud.short[1:]) == [-18.5, -14.1]
    assert loud.seconds == pytest.approx(0.3)


def test_a_log_without_its_summary_is_refused() -> None:
    with pytest.raises(LoudnessError):
        parse_ebur128(LOG.split("Summary:")[0])
    with pytest.raises(LoudnessError):
        parse_ebur128("Summary:\n  nothing here\n")


def _tone_wav(seconds: float, amplitude: float, rate: int = 22050) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    pcm = (np.sin(2 * np.pi * 440 * t) * amplitude * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


@needs_ffmpeg
async def test_a_real_file_is_measured_and_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    quiet, loud = _tone_wav(4, 0.05), _tone_wav(4, 0.5)
    a, b = await measure_bytes(quiet), await measure_bytes(loud)
    assert a is not None and b is not None
    # Ten times the amplitude is 20 dB louder, to the meter's rounding.
    assert b.integrated - a.integrated == pytest.approx(20, abs=0.3)
    assert b.true_peak == pytest.approx(20 * math.log10(0.5), abs=0.5)
    assert b.seconds == pytest.approx(4, abs=0.2)

    async def never(_: Path) -> None:
        raise AssertionError("measured twice")

    monkeypatch.setattr(mix, "measure_file", never)
    assert await measure_bytes(loud) == b


@needs_ffmpeg
async def test_bytes_ffmpeg_cannot_read_are_an_error() -> None:
    with pytest.raises(LoudnessError):
        await measure_bytes(b"not audio at all" * 10)


# ---- gain staging ----------------------------------------------------------------------------


def test_each_line_and_the_bed_are_gained_to_the_target() -> None:
    page = _page(BED + LINE.format(i=1, start=5))
    out, report = mix_page(
        page, {"assets/m.wav": _flat(-10.0, 40), "assets/n1.wav": _flat(-22.0, 4)}
    )
    assert report.changed
    # The line is 6 dB under the target, the bed 6 dB over it.
    assert float(_attr(_tag(out, "n1"), "data-volume") or 0) == pytest.approx(
        10 ** (6 / 20), abs=1e-3
    )
    assert float(_attr(_tag(out, "track"), "data-volume") or 0) == pytest.approx(
        10 ** (-6 / 20), abs=1e-3
    )


def test_the_pages_own_volume_stays_as_a_trim() -> None:
    page = _page(BED.replace('data-volume="1"', 'data-volume="0.5"'))
    out, _ = mix_page(page, {"assets/m.wav": _flat(TARGET_LUFS, 40)})
    assert float(_attr(_tag(out, "track"), "data-volume") or 0) == pytest.approx(0.5)


def test_a_gain_never_passes_hyperframes_ceiling() -> None:
    page = _page(LINE.format(i=1, start=1).replace('data-volume="1"', 'data-volume="2"'))
    out, _ = mix_page(page, {"assets/n1.wav": _flat(-60.0, 4)})
    assert float(_attr(_tag(out, "n1"), "data-volume") or 0) <= mix.MAX_VOLUME


# ---- riding ---------------------------------------------------------------------------------


def test_a_loud_passage_is_ridden_down_ahead_of_time_and_back_up_after() -> None:
    short = np.full(400, TARGET_LUFS)
    short[150:250] = TARGET_LUFS + 10  # 15 s to 25 s, 10 LU over
    out, report = mix_page(_page(BED), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    points = _lane(out)
    assert len(points) <= MAX_LANE_POINTS and points[0]["t"] == 0
    assert _gain_at(points, 5) == pytest.approx(0, abs=0.6)
    # Inside, held down to the window's top edge.
    assert _gain_at(points, 19) <= -(10 - mix.RIDE_OVER_LU) + 0.6
    # The cut begins before the passage (the reading is centered, then the fall runs early) …
    assert _gain_at(points, 12.5) < -0.5
    # … and is gone again a few seconds after.
    assert _gain_at(points, 35) == pytest.approx(0, abs=0.6)
    assert any("ride to" in line for line in report.lines)


def test_silence_and_fades_are_never_lifted() -> None:
    short = np.full(400, -70.0)
    out, _ = mix_page(_page(BED), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    assert _attr(_tag(out, "track"), "data-automation") is None


def test_a_sagging_passage_is_lifted_a_little() -> None:
    short = np.full(400, TARGET_LUFS)
    short[100:300] = TARGET_LUFS - 15
    out, _ = mix_page(_page(BED), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    assert _gain_at(_lane(out), 20) == pytest.approx(mix.MAX_LIFT_DB, abs=0.6)


# ---- ducking ------------------------------------------------------------------------------


def test_the_bed_sits_duck_lu_under_each_line() -> None:
    page = _page(BED + LINE.format(i=1, start=10))
    bed = _flat(TARGET_LUFS, 40)
    out, report = mix_page(page, {"assets/m.wav": bed, "assets/n1.wav": _flat(TARGET_LUFS, 4)})
    points = _lane(out)
    assert _gain_at(points, 12) == pytest.approx(-DUCK_LU, abs=0.6)
    # Down by the time the line starts, ramping before it, and up again after.
    assert _gain_at(points, 10.0) == pytest.approx(-DUCK_LU, abs=0.6)
    assert -DUCK_LU < _gain_at(points, 9.85) < 0
    assert _gain_at(points, 16) == pytest.approx(0, abs=0.6)
    assert any("ducked under 1 line" in line for line in report.lines)


def test_a_bed_already_quiet_under_the_voice_still_dips_a_little() -> None:
    page = _page(BED + LINE.format(i=1, start=10))
    out, _ = mix_page(
        page,
        {"assets/m.wav": _flat(TARGET_LUFS, 40), "assets/n1.wav": _flat(TARGET_LUFS, 4)},
    )
    quiet, _ = mix_page(
        page.replace('data-volume="1">', 'data-volume="0.1">', 1),
        {"assets/m.wav": _flat(TARGET_LUFS, 40), "assets/n1.wav": _flat(TARGET_LUFS, 4)},
    )
    assert _gain_at(_lane(quiet), 12) == pytest.approx(mix.MIN_DUCK_DB, abs=0.6)
    assert _gain_at(_lane(out), 12) < _gain_at(_lane(quiet), 12)


def test_close_lines_stay_ducked_between_them() -> None:
    page = _page(BED + LINE.format(i=1, start=10) + LINE.format(i=2, start=15))
    loud = {
        "assets/m.wav": _flat(TARGET_LUFS, 40),
        "assets/n1.wav": _flat(TARGET_LUFS, 4),
        "assets/n2.wav": _flat(TARGET_LUFS, 4),
    }
    out, _ = mix_page(page, loud)
    # A 1 s gap between the lines: no pump back up.
    assert _gain_at(_lane(out), 14.5) == pytest.approx(-DUCK_LU, abs=0.6)


def test_an_unmeasured_bed_still_ducks_at_the_old_depth() -> None:
    page = _page(BED + LINE.format(i=1, start=10))
    out, _ = mix_page(page, {"assets/m.wav": None, "assets/n1.wav": None})
    assert _gain_at(_lane(out), 12) == pytest.approx(mix.FALLBACK_DUCK_DB, abs=0.6)
    # Unmeasured, its level is left as written.
    assert _attr(_tag(out, "track"), "data-volume") == "1"


def test_a_line_on_a_bed_that_starts_later_is_placed_in_the_beds_own_time() -> None:
    bed = BED.replace('data-start="0" data-duration="40"', 'data-start="10" data-duration="30"')
    page = _page(bed + LINE.format(i=1, start=20))
    out, _ = mix_page(
        page, {"assets/m.wav": _flat(TARGET_LUFS, 40), "assets/n1.wav": _flat(TARGET_LUFS, 4)}
    )
    assert _gain_at(_lane(out), 12) == pytest.approx(-DUCK_LU, abs=0.6)
    assert _gain_at(_lane(out), 2) == pytest.approx(0, abs=0.6)


# ---- what is left alone ---------------------------------------------------------------------


def test_data_mix_off_leaves_the_page_as_written() -> None:
    page = _page(BED + LINE.format(i=1, start=10), root=' data-mix="off"')
    out, report = mix_page(page, {"assets/m.wav": _flat(-8, 40)})
    assert out == page and not report.changed


def test_an_elements_own_lane_is_kept() -> None:
    own = '{"version":1,"lanes":[{"target":"volume","points":[{"t":0,"v":0.5}]}]}'
    bed = BED.replace("<audio ", f"<audio data-automation='{own}' ")
    page = _page(bed + LINE.format(i=1, start=10))
    out, _ = mix_page(page, {"assets/m.wav": _flat(-10, 40)})
    assert own in out
    assert out.count("data-automation") == 1


def test_a_short_sound_effect_is_left_as_written() -> None:
    sfx = '<audio id="boom" src="assets/b.wav" data-start="3" data-duration="1.5" data-volume="1">'
    out, _ = mix_page(_page(sfx), {"assets/b.wav": _flat(-3, 1.5)})
    assert _tag(out, "boom") == sfx


def test_audio_inside_a_comment_is_not_mixed() -> None:
    page = _page(f"<!-- {BED} -->")
    out, _ = mix_page(page, {"assets/m.wav": _flat(-8, 40)})
    assert f"<!-- {BED} -->" in out
    assert "data-fx-chain" not in out  # no audio that plays, so no master either


def test_a_page_without_a_root_is_untouched() -> None:
    out, report = mix_page(BED, {"assets/m.wav": _flat(-8, 40)})
    assert out == BED and not report.changed


# ---- buses and the master -------------------------------------------------------------------


def _root(page: str) -> str:
    m = re.search(r"<div[^>]*data-composition-id[^>]*>", page)
    assert m is not None
    return m.group(0)


def test_the_master_gets_a_glue_compressor_and_a_true_peak_ceiling() -> None:
    out, _ = mix_page(_page(BED), {"assets/m.wav": _flat(TARGET_LUFS, 40)})
    chain = json.loads(_attr(_root(out), "data-fx-chain") or "{}")
    kinds = [n["type"] for n in chain["nodes"]]
    assert kinds == ["compressor", "truepeak"]
    assert chain["nodes"][-1]["params"]["ceiling"] == CEILING_DBTP
    # Written after the tag's name: the rest of the root reads as the page wrote it.
    assert _root(out).endswith('data-width="640" data-height="360">')


def test_a_pages_own_master_chain_is_kept() -> None:
    own = html.escape('{"version":1,"nodes":[]}', quote=True)
    page = _page(BED, root=f' data-fx-chain="{own}"')
    out, _ = mix_page(page, {"assets/m.wav": _flat(TARGET_LUFS, 40)})
    assert _root(out).count("data-fx-chain") == 1 and own in _root(out)


def test_narration_plays_through_one_voice_bus() -> None:
    page = _page(BED + LINE.format(i=1, start=5) + LINE.format(i=2, start=20))
    out, _ = mix_page(page, {})
    assert out.count('<hf-audio-group id="voiceover"') == 1
    bus = re.search(
        r'<hf-audio-group id="voiceover" data-fx-chain="([^"]*)"></hf-audio-group>', out
    )
    assert bus is not None
    assert [n["type"] for n in json.loads(html.unescape(bus.group(1)))["nodes"]] == [
        "highpass",
        "compressor",
    ]
    # The page's own bus is never doubled.
    again, _ = mix_page(out, {})
    assert again.count("<hf-audio-group") == 1


# ---- the lane -----------------------------------------------------------------------------


def test_a_busy_curve_is_simplified_under_hyperframes_cap() -> None:
    times = np.arange(0, 600, STEP_S)
    db = -6 + 5 * np.sin(times * 3.0)
    points = lane_points(times, db)
    assert 2 < len(points) <= MAX_LANE_POINTS
    assert points[0]["t"] == 0 and points[-1]["t"] == pytest.approx(times[-1], abs=0.01)


def test_a_flat_curve_needs_no_lane() -> None:
    times = np.arange(0, 30, STEP_S)
    assert lane_points(times, np.zeros_like(times)) == []


# ---- apply_mix ----------------------------------------------------------------------------


async def test_apply_mix_measures_each_file_once(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bytes] = []

    async def fake(data: bytes) -> Loudness:
        seen.append(data)
        return _flat(-10, 40)

    monkeypatch.setattr(mix, "measure_bytes", fake)
    page = _page(BED + BED.replace('id="track"', 'id="again"'))
    out, report = await apply_mix(page, {"assets/m.wav": b"m"})
    assert seen == [b"m"] and report.changed
    assert _attr(_tag(out, "again"), "data-volume") == _attr(_tag(out, "track"), "data-volume")


async def test_stored_files_are_measured_in_place_a_few_at_a_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A long briefing has dozens of narration lines: each is read from its blob's own file
    (no staged copy), at most MEASURE_AT_ONCE ffmpegs at once, and once per sha."""
    running = peak = 0
    read: list[Path] = []

    async def measure(path: Path) -> Loudness:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        read.append(path)
        return _flat(-20, 4)

    async def staged(_: bytes) -> Loudness:
        raise AssertionError("a stored file was staged from memory")

    monkeypatch.setattr(mix, "measure_file", measure)
    monkeypatch.setattr(mix, "measure_bytes", staged)
    monkeypatch.setattr(mix, "_cache", OrderedDict())
    lines = "".join(LINE.format(i=i, start=i * 5) for i in range(10))
    files = {f"assets/n{i}.wav": b"w" for i in range(10)}
    stored = {f"assets/n{i}.wav": (f"{i:064x}", tmp_path / f"n{i}") for i in range(10)}
    out, report = await apply_mix(_page(lines), files, stored=stored)
    assert sorted(read) == sorted(p for _, p in stored.values())
    assert 1 < peak <= mix.MEASURE_AT_ONCE and report.changed
    read.clear()
    await apply_mix(_page(lines), files, stored=stored)
    assert read == []  # remembered by sha


async def test_a_file_that_fails_to_measure_is_mixed_unmeasured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken(_: bytes) -> Loudness:
        raise LoudnessError("no")

    monkeypatch.setattr(mix, "measure_bytes", broken)
    out, _ = await apply_mix(_page(BED + LINE.format(i=1, start=10)), {"assets/m.wav": b"m"})
    assert _gain_at(_lane(out), 12) == pytest.approx(mix.FALLBACK_DUCK_DB, abs=0.6)
    assert "truepeak" in out


# ---- the finished render ------------------------------------------------------------------


def test_a_render_on_target_checks_ok() -> None:
    check = audio_check(_loud(-16.3, np.full(300, -15.0), peak=-1.2))
    assert check is not None and check["ok"] is True and check["notes"] == []
    assert (check["lufs"], check["true_peak_dbtp"], check["target_lufs"]) == (-16.3, -1.2, -16.0)


def test_a_render_off_target_says_where_and_why() -> None:
    short = np.full(1200, -16.0)
    short[1019] = -9.0  # a window ending at 102 s, so it starts at 1:39
    check = audio_check(_loud(-21.0, short, peak=0.2))
    assert check is not None and check["ok"] is False
    assert check["loudest_at_s"] == 99.0
    assert check["notes"] == [
        "overall -21.0 LUFS, aiming for -16",
        "loud at 1:39 (-9.0 LUFS)",
        "peaks at 0.2 dBTP, over -1",
    ]


def test_a_silent_render_has_no_check() -> None:
    assert audio_check(None) is None
    assert audio_check(_loud(-math.inf, [])) is None


# ---- review fixes ---------------------------------------------------------------------------


def test_the_meter_reads_only_media_demuxers_and_a_bounded_length() -> None:
    # A crafted upload must not be an HLS or concat list that opens other files on the box.
    cmd = mix._measure_cmd(Path("/tmp/x"))
    formats = cmd[cmd.index("-format_whitelist") + 1].split(",")
    assert "hls" not in formats and "concat" not in formats and "mp3" in formats
    assert cmd.index("-format_whitelist") < cmd.index("-i")
    assert float(cmd[cmd.index("-t") + 1]) == mix.MAX_MEASURE_S


def test_an_ungated_reading_is_no_level() -> None:
    # Under 400 ms ffmpeg's gate passes nothing and it prints -70: not a level to gain to.
    loud = parse_ebur128(LOG.replace("I:         -14.1 LUFS", "I:         -70.0 LUFS"))
    assert loud.integrated == -math.inf
    out, _ = mix_page(_page(LINE.format(i=1, start=1)), {"assets/n1.wav": loud})
    assert _attr(_tag(out, "n1"), "data-volume") == "1.000"


def test_a_spiky_file_is_not_gained_far_into_the_limiter() -> None:
    page = _page(LINE.format(i=1, start=1))
    out, _ = mix_page(page, {"assets/n1.wav": _loud(-30.0, np.full(40, -30.0), peak=-2.0)})
    gain = 20 * math.log10(float(_attr(_tag(out, "n1"), "data-volume") or 0))
    assert gain == pytest.approx(CEILING_DBTP + mix.PEAK_HEADROOM_DB + 2.0, abs=0.05)


def test_a_muted_line_ducks_nothing() -> None:
    page = _page(BED + LINE.format(i=1, start=10).replace('data-volume="1"', 'data-volume="0"'))
    out, _ = mix_page(
        page, {"assets/m.wav": _flat(TARGET_LUFS, 40), "assets/n1.wav": _flat(TARGET_LUFS, 4)}
    )
    assert _attr(_tag(out, "track"), "data-automation") is None


def test_audio_before_the_root_is_left_and_the_root_stays_whole() -> None:
    head = '<audio id="early" src="assets/m.wav" data-start="0" data-duration="40">'
    page = _page(BED).replace("<head></head>", f"<head>{head}</head>")
    out, _ = mix_page(page, {"assets/m.wav": _flat(-10.0, 40)})
    assert f"<head>{head}</head>" in out
    assert out.count("data-composition-id") == 1 and "<<" not in out
    assert "truepeak" in _root(out)


def test_one_loud_frame_dips_the_bed_only_a_little() -> None:
    short = np.full(400, TARGET_LUFS)
    short[200] = TARGET_LUFS + 16
    out, _ = mix_page(_page(BED), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    raw = _attr(_tag(out, "track"), "data-automation")
    deepest = min(_gain_at(_lane(out), t / 10) for t in range(400)) if raw else 0.0
    assert deepest > -3.0


def test_an_unquoted_trim_on_a_self_closed_tag_is_read() -> None:
    bed = BED.replace('data-volume="1">', "data-volume=0.5/>")
    out, _ = mix_page(_page(bed), {"assets/m.wav": _flat(TARGET_LUFS, 40)})
    assert float(_attr(_tag(out, "track"), "data-volume") or 0) == pytest.approx(0.5)


def test_the_playback_start_alias_trims_the_file_like_media_start() -> None:
    short = np.full(800, TARGET_LUFS)
    short[100:250] = TARGET_LUFS + 10  # loud from 10 s to 25 s of the file
    bed = BED.replace('data-volume="1"', 'data-volume="1" data-playback-start="40"')
    out, _ = mix_page(_page(bed), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    # Playing from 40 s into the file, the loud part is never heard, so nothing rides.
    assert _attr(_tag(out, "track"), "data-automation") is None


@needs_ffmpeg
async def test_a_video_without_sound_measures_as_none(tmp_path: Path) -> None:
    clip = tmp_path / "silent.mp4"
    make = ["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=d=1:s=64x36", str(clip)]
    code, _, _ = await run_media_proc(make, timeout_s=60)
    assert code == 0
    assert await mix.measure_file(clip) is None


def test_a_bed_loud_from_its_first_frame_is_held_down_from_it() -> None:
    out, _ = mix_page(_page(BED), {"assets/m.wav": _flat(TARGET_LUFS + 12, 40)})
    # Gained down to the target statically, so the lane has nothing to ride: flat all through.
    assert _attr(_tag(out, "track"), "data-automation") is None
    short = np.full(400, TARGET_LUFS + 12)
    out, _ = mix_page(_page(BED), {"assets/m.wav": _loud(TARGET_LUFS, short)})
    points = _lane(out)
    assert _gain_at(points, 0) == pytest.approx(_gain_at(points, 20), abs=0.6)


# ---- crossfading beds laid back to back ------------------------------------------------------


def _song(seconds: float = 60.0, fade_in: float = 8.0, fade_out: float = 15.0) -> Loudness:
    """A generated song's reading: it rises out of silence, holds at -14, and fades away."""

    def level(t: float) -> float:
        if t < fade_in:
            return -14.0 - 40.0 * (1 - max(0.0, t) / fade_in)
        if t > seconds - fade_out:
            return -14.0 - 50.0 * (t - (seconds - fade_out)) / fade_out
        return -14.0

    ends = np.arange(1, int(round(seconds / STEP_S)) + 1) * STEP_S
    return _loud(-15.0, [level(t - 1.5) for t in ends])


def _repeat(second: str = "") -> str:
    return _page(
        '<audio id="mus1" src="assets/t.flac" data-start="0" data-duration="60"'
        ' data-volume="0.45"></audio>'
        f'<audio id="mus2" src="assets/t.flac" data-start="60" data-duration="30"'
        f' data-volume="0.45"{second}></audio>'
    )


def _bed(page: str, name: str) -> dict[str, str]:
    m = re.search(rf'<audio\b[^>]*\sid="{name}"[^>]*>', page)
    assert m is not None
    return mix._attrs(m.group(0))


def test_body_of_a_song_is_between_its_fades() -> None:
    start, end = mix.bed_body(_song())
    assert 6.0 < start < 9.0
    assert 44.0 < end < 47.0


def test_a_repeated_track_crossfades_inside_its_music() -> None:
    out, report = mix_page(_repeat(), {"assets/t.flac": _song()})
    one, two = _bed(out, "mus1"), _bed(out, "mus2")
    body_start, body_end = mix.bed_body(_song())
    # The first copy stops where its fade-out would begin, and the second starts past its
    # fade-in, overlapping it by the crossfade.
    assert float(one["data-duration"]) == pytest.approx(body_end, abs=0.01)
    assert float(two["data-media-start"]) == pytest.approx(body_start, abs=0.01)
    assert float(two["data-start"]) == pytest.approx(body_end - mix.CROSSFADE_S, abs=0.01)
    # The music still runs to where the page had it end.
    assert float(two["data-start"]) + float(two["data-duration"]) == pytest.approx(90, abs=0.02)
    assert any("mus2: crossfades in from mus1 over 4 s" in line for line in report.lines)
    lane_one = json.loads(one["data-automation"])["lanes"][0]["points"]
    lane_two = json.loads(two["data-automation"])["lanes"][0]["points"]
    assert lane_two[0]["v"] < 0.01  # rises from silence
    assert lane_one[-1]["v"] < 0.01  # falls to it


def test_the_videos_own_start_and_end_keep_their_fades() -> None:
    page = _repeat(' data-fade-out="2"').replace('id="mus1" ', 'id="mus1" data-fade-in="1" ', 1)
    out, _ = mix_page(page, {"assets/t.flac": _song()})
    one, two = _bed(out, "mus1"), _bed(out, "mus2")
    assert one.get("data-fade-in") == "1"
    assert "data-fade-out" not in one
    assert two.get("data-fade-out") == "2"
    assert float(one["data-start"]) == 0


def test_data_crossfade_sets_the_overlap() -> None:
    out, report = mix_page(_repeat(' data-crossfade="8"'), {"assets/t.flac": _song()})
    _, body_end = mix.bed_body(_song())
    assert float(_bed(out, "mus2")["data-start"]) == pytest.approx(body_end - 8, abs=0.01)
    assert any("over 8 s" in line for line in report.lines)


def test_data_crossfade_off_keeps_the_join() -> None:
    out, report = mix_page(_repeat(' data-crossfade="off"'), {"assets/t.flac": _song()})
    two = _bed(out, "mus2")
    assert two["data-start"] == "60"
    assert "data-media-start" not in two
    assert any("left as written" in line for line in report.lines)


def test_an_overlap_the_page_chose_is_its_own() -> None:
    page = _repeat().replace('data-start="60"', 'data-start="50"')
    out, report = mix_page(page, {"assets/t.flac": _song()})
    assert _bed(out, "mus2")["data-start"] == "50"
    assert _bed(out, "mus1")["data-duration"] == "60"
    assert not any("crossfades" in line for line in report.lines)


def test_an_unmeasured_bed_is_joined_as_written() -> None:
    out, _ = mix_page(_repeat(), {"assets/t.flac": None})
    assert _bed(out, "mus2")["data-start"] == "60"


def test_a_short_last_repeat_still_crossfades() -> None:
    page = _repeat().replace('data-duration="30"', 'data-duration="3"')
    out, _ = mix_page(page, {"assets/t.flac": _song()})
    two = _bed(out, "mus2")
    assert float(two["data-start"]) < 50
    assert "data-automation" in two


def _music_end(page: str) -> float:
    ends = [
        float(t["data-start"]) + float(t["data-duration"])
        for t in (mix._attrs(m) for m in re.findall(r"<audio\b[^>]*>", page))
    ]
    return max(ends)


def test_a_repeat_with_too_little_music_left_gets_one_more_play() -> None:
    page = _repeat().replace('data-duration="30"', 'data-duration="58"')
    out, report = mix_page(page, {"assets/t.flac": _song()})
    two = _bed(out, "mus2")
    # Past its fade-in the file has less than the page asked for, so it is cut at its body
    # and one more play from the top carries the music to where the page had it end.
    assert float(two["data-media-start"]) > 0
    again = _bed(out, "mus2-again1")
    assert float(again["data-media-start"]) > 0  # crossfaded in past its own fade-in
    assert _music_end(out) == pytest.approx(118, abs=0.05)
    assert out.count("</audio>") == out.count("<audio")
    assert any("one more play" in line for line in report.lines)


def test_three_copies_chain_and_still_reach_the_end() -> None:
    page = _page(
        "".join(
            f'<audio id="m{i}" src="assets/t.flac" data-start="{i * 60}" data-duration="60"'
            ' data-volume="1"></audio>'
            for i in range(3)
        )
    )
    out, report = mix_page(page, {"assets/t.flac": _song()})
    starts = [float(_bed(out, f"m{i}")["data-start"]) for i in range(3)]
    assert starts[0] == 0 and starts[0] < starts[1] < starts[2] < 120
    assert sum("crossfades in" in line for line in report.lines) >= 2
    assert _music_end(out) == pytest.approx(180, abs=0.05)


@pytest.mark.parametrize("times", [1.5, 2.0, 5.0])
def test_a_recipes_repeats_reach_the_videos_end(times: float) -> None:
    from jbrain.video.recipes import with_track

    length = 60 * times
    silent = _page("").replace('data-duration="40"', f'data-duration="{length:g}"')
    page, _ = with_track(silent, {"track": {"name": "t.flac", "duration_s": 60}})
    out, _ = mix_page(page, {"assets/t.flac": _song()})
    assert _music_end(out) == pytest.approx(length, abs=0.1)


def test_a_seam_starts_on_the_bar_in_both_plays() -> None:
    bars = [round(0.5 + 2.0 * i, 3) for i in range(30)]  # a bar every 2 s from 0.5 s
    out, _ = mix_page(_repeat(), {"assets/t.flac": _song()}, bars={"assets/t.flac": bars})
    one, two = _bed(out, "mus1"), _bed(out, "mus2")
    blend_starts_in_one = float(one["data-duration"]) - mix.CROSSFADE_S
    assert min(abs(blend_starts_in_one - b) for b in bars) < 0.01
    assert min(abs(float(two["data-media-start"]) - b) for b in bars) < 0.01
    body_start, _ = mix.bed_body(_song())
    assert float(two["data-media-start"]) >= body_start


def test_a_sound_effect_at_the_join_does_not_stop_the_crossfade() -> None:
    page = _repeat().replace(
        "</div>",
        '<audio id="whoosh" src="assets/w.wav" data-start="60" data-duration="2"></audio></div>',
    )
    out, report = mix_page(page, {"assets/t.flac": _song(), "assets/w.wav": _flat(-20, 2)})
    assert any("mus2: crossfades in from mus1" in line for line in report.lines)
    assert _bed(out, "whoosh")["data-start"] == "60"


def test_a_song_with_no_fade_keeps_its_first_beat_and_last_second() -> None:
    # The meter reads nothing until its first 3 s are in.
    short = np.full(400, -14.0)
    short[:29] = -np.inf
    start, end = mix.bed_body(_loud(-14.0, short))
    assert start == 0.0
    assert end == pytest.approx(40.0)


def _gaps(page: str) -> list[tuple[float, float]]:
    """Stretches with no music, between plays, as the mixed page lays them."""
    spans = sorted(
        (float(t["data-start"]), float(t["data-start"]) + float(t["data-duration"]))
        for t in (mix._attrs(m) for m in re.findall(r"<audio\b[^>]*>", page))
    )
    out, reach = [], spans[0][1]
    for start, end in spans[1:]:
        if start > reach + 0.05:
            out.append((reach, start))
        reach = max(reach, end)
    return out


OFF = ' data-crossfade="off"'


def test_a_join_that_cannot_crossfade_follows_the_moved_play_with_no_hole() -> None:
    page = _page(
        "".join(
            f'<audio id="m{i}" src="assets/t.flac" data-start="{i * 60}" data-duration="60"'
            f' data-volume="1"{OFF if i == 2 else ""}></audio>'
            for i in range(3)
        )
    )
    out, report = mix_page(page, {"assets/t.flac": _song()})
    assert _gaps(out) == []
    assert any("m2: data-crossfade=off" in line for line in report.lines)
    assert _music_end(out) == pytest.approx(180, abs=0.05)


def test_an_unmeasured_song_after_a_repeat_has_no_hole_before_it() -> None:
    page = _page(
        '<audio id="m0" src="assets/t.flac" data-start="0" data-duration="60"></audio>'
        '<audio id="m1" src="assets/t.flac" data-start="60" data-duration="60"></audio>'
        '<audio id="other" src="assets/o.mp3" data-start="120" data-duration="30"></audio>'
    )
    out, _ = mix_page(page, {"assets/t.flac": _song(), "assets/o.mp3": None})
    assert _gaps(out) == []


def test_a_short_loop_fills_a_long_video_with_no_holes() -> None:
    from jbrain.video.recipes import with_track

    silent = _page("").replace('data-duration="40"', 'data-duration="600"')
    page, _ = with_track(silent, {"track": {"name": "t.flac", "duration_s": 9}})
    out, report = mix_page(page, {"assets/t.flac": _song(9, 1.5, 2.5)})
    assert _gaps(out) == []
    assert _music_end(out) == pytest.approx(600, abs=0.1)
    assert not any("crossfades in" in line for line in report.lines)


def test_a_short_last_tail_of_a_loop_is_gained_like_the_rest() -> None:
    page = _page(
        '<audio id="m0" src="assets/q.flac" data-start="0" data-duration="9"></audio>'
        '<audio id="m1" src="assets/q.flac" data-start="9" data-duration="1"></audio>'
    )
    out, _ = mix_page(page, {"assets/q.flac": _flat(-24.0, 9)})
    assert _bed(out, "m0")["data-volume"] == _bed(out, "m1")["data-volume"] != "1"


def test_a_seamless_loop_is_joined_as_written() -> None:
    page = _repeat()
    out, report = mix_page(page, {"assets/t.flac": _flat(-14.0, 60)})
    assert _bed(out, "mus2")["data-start"] == "60"
    assert not any("crossfades in" in line for line in report.lines)


def test_two_skipped_joins_after_a_seam_leave_no_hole() -> None:
    page = _page(
        "".join(
            f'<audio id="m{i}" src="assets/t.flac" data-start="{i * 60}" data-duration="60"'
            f' data-volume="1"{OFF if i >= 2 else ""}></audio>'
            for i in range(4)
        )
    )
    out, _ = mix_page(page, {"assets/t.flac": _song()})
    assert _gaps(out) == []


def test_an_added_play_is_gained_like_the_one_before_it() -> None:
    quiet = _song(9, 1.5, 2.5)
    quiet = _loud(-24.0, quiet.short - 10)
    page = _page(
        '<audio id="m0" src="assets/q.flac" data-start="0" data-duration="9"></audio>'
        '<audio id="m1" src="assets/q.flac" data-start="9" data-duration="9"></audio>'
    )
    out, _ = mix_page(page, {"assets/q.flac": quiet})
    volumes = {
        t["id"]: t["data-volume"]
        for t in (mix._attrs(m) for m in re.findall(r"<audio\b[^>]*>", out))
    }
    assert len(set(volumes.values())) == 1, volumes


def test_no_play_is_added_inside_an_unclosed_audio() -> None:
    page = _repeat().replace('data-duration="30"', 'data-duration="58"')
    page = page.replace('data-volume="0.45"></audio></div>', 'data-volume="0.45"></div>')
    out, _ = mix_page(page, {"assets/t.flac": _song()})
    assert "again" not in out


def test_a_long_quiet_intro_is_music_not_a_fade() -> None:
    def level(t: float) -> float:
        return -30.0 if t < 40 else -14.0

    ends = np.arange(1, 1201) * STEP_S
    song = _loud(-16.0, [level(t - 1.5) for t in ends])
    page = _page(
        '<audio id="m0" src="assets/s.flac" data-start="0" data-duration="120"></audio>'
        '<audio id="m1" src="assets/s.flac" data-start="120" data-duration="120"></audio>'
    )
    out, _ = mix_page(page, {"assets/s.flac": song})
    assert float(_bed(out, "m1")["data-media-start"]) <= mix.MAX_FADE_S + 0.01


def test_crossfade_curves_hold_the_power() -> None:
    times = np.arange(0.0, 10.05, STEP_S)
    rising = mix.crossfade_db(times, 10.0, 4.0, 0.0)
    falling = mix.crossfade_db(times, 4.0, 0.0, 4.0)
    inside = times < 4.0
    power = 10 ** (rising[inside] / 10) + 10 ** (falling[inside] / 10)
    assert np.allclose(power[1:], 1.0, atol=1e-6)


def test_one_song_crossfades_into_another_inside_both() -> None:
    page = _page(
        '<audio id="track" src="assets/a.mp3" data-start="0" data-duration="60"></audio>'
        '<audio id="track2" src="assets/b.flac" data-start="60" data-duration="40"></audio>'
    )
    a, b = _song(60, 8, 15), _song(80, 4, 10)
    out, report = mix_page(page, {"assets/a.mp3": a, "assets/b.flac": b})
    two = _bed(out, "track2")
    assert float(two["data-media-start"]) == pytest.approx(mix.bed_body(b)[0], abs=0.01)
    assert float(_bed(out, "track")["data-duration"]) == pytest.approx(mix.bed_body(a)[1], abs=0.01)
    assert _gaps(out) == [] and _music_end(out) == pytest.approx(100, abs=0.05)
    assert any("track2: crossfades in from track" in line for line in report.lines)


def test_a_recipe_of_two_songs_ends_on_the_last_songs_own_ending() -> None:
    from jbrain.video.recipes import build_recipe

    a, b = _song(100, 8, 15), _song(80, 6, 12)
    bars_a = [round(0.3 + 2.1 * i, 2) for i in range(48)]
    bars_b = [round(0.7 + 1.9 * i, 2) for i in range(42)]
    manifest = {
        "pictures": [
            {
                "name": f"p{i}.jpg",
                "sha256": "c" * 64,
                "media_type": "image/jpeg",
                "width": 4,
                "height": 3,
            }
            for i in range(4)
        ],
        "clips": [],
        "narration": [],
        "track": {
            "name": "a.mp3",
            "sha256": "a" * 64,
            "duration_s": 100,
            "bpm": 114,
            "body_s": list(mix.bed_body(a)),
        },
        "more_tracks": [
            {
                "name": "b.flac",
                "sha256": "b" * 64,
                "duration_s": 80,
                "bpm": 126,
                "body_s": list(mix.bed_body(b)),
            }
        ],
    }
    page = build_recipe("slideshow", {}, manifest, width=640, height=360).html
    out, _ = mix_page(
        page,
        {"assets/a.mp3": a, "assets/b.flac": b},
        bars={"assets/a.mp3": bars_a, "assets/b.flac": bars_b},
    )
    assert "-again" not in out
    assert _gaps(out) == []
