"""`jbrain.video.audio_data` against synthetic tracks whose beats and bars are known exactly."""

from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from jbrain.video import audio_data as ad

RATE = ad.RATE
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def track(
    bpm: float,
    *,
    secs: float = 30.0,
    start: float = 0.3,
    accent_phase: int = 0,
    hats: bool = False,
    seed: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """A kick on every beat, louder on every fourth (from beat `accent_phase`), optional
    off-beat hats and a noise floor. Returns (samples, beat times, downbeat times)."""
    rng = np.random.default_rng(seed)
    n = int(secs * RATE)
    x = np.zeros(n, np.float32)
    t = np.arange(int(0.25 * RATE)) / RATE
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-t * 18)
    kick = kick + 0.5 * rng.standard_normal(len(t)) * np.exp(-t * 200)
    hat = rng.standard_normal(int(0.05 * RATE)) * np.exp(-np.arange(int(0.05 * RATE)) / RATE * 80)
    period = 60.0 / bpm
    beats = np.arange(start, secs - 0.3, period)
    for i, bt in enumerate(beats):
        s = round(bt * RATE)
        seg = kick[: n - s]
        x[s : s + len(seg)] += (1.0 if (i - accent_phase) % 4 == 0 else 0.45) * seg
        if hats:
            h = round((bt + period / 2) * RATE)
            hs = hat[: max(0, n - h)]
            x[h : h + len(hs)] += 0.15 * hs
    x += 0.003 * rng.standard_normal(n).astype(np.float32)
    downbeats = beats[[(i - accent_phase) % 4 == 0 for i in range(len(beats))]]
    return x, beats, downbeats


def wav_bytes(x: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, x, RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def assert_beats(found: list[float], truth: np.ndarray, tol: float = 0.030) -> None:
    est = np.array(found)
    assert len(est) == len(truth)
    assert np.max(np.abs(est - truth)) < tol


@pytest.mark.parametrize("bpm", [90.0, 97.3, 120.0, 150.0])
@pytest.mark.parametrize("accent_phase", [0, 1, 3])
def test_tempo_beats_and_bars(bpm: float, accent_phase: int) -> None:
    x, beats, downbeats = track(bpm, accent_phase=accent_phase, hats=True)
    a = ad.analyze_samples(x)
    assert abs(a.bpm - bpm) / bpm < 0.01
    assert_beats(a.beats, beats)
    assert_beats(a.downbeats, downbeats)
    assert a.downbeat_confidence >= 0.9


@pytest.mark.parametrize(("bpm", "hint"), [(90.0, 94.5), (120.0, 114.0), (150.0, 157.5)])
def test_a_wrong_hint_does_not_override_the_tempo(bpm: float, hint: float) -> None:
    x, beats, _ = track(bpm, hats=True)
    a = ad.analyze_samples(x, bpm_hint=hint)
    assert abs(a.bpm - bpm) / bpm < 0.01
    assert_beats(a.beats, beats)


def test_a_hint_settles_the_octave() -> None:
    # Eighth-note hats over 72 BPM read as 144 without a hint; the requested tempo picks 72.
    x, beats, _ = track(72.0, hats=True)
    assert ad.analyze_samples(x).bpm == pytest.approx(144.0, rel=0.01)
    a = ad.analyze_samples(x, bpm_hint=36.0)  # folded into range
    assert a.bpm == pytest.approx(72.0, rel=0.01)
    assert_beats(a.beats, beats)


def test_unaccented_beats_have_no_confident_bar() -> None:
    rng = np.random.default_rng(3)
    x, beats, _ = track(120.0)
    # Every kick at a random level, so no phase of four carries the accent.
    flat = np.zeros_like(x)
    t = np.arange(int(0.25 * RATE)) / RATE
    kick = (np.sin(2 * np.pi * 60 * t) * np.exp(-t * 18)).astype(np.float32)
    for bt in beats:
        s = round(bt * RATE)
        seg = kick[: len(x) - s]
        flat[s : s + len(seg)] += float(rng.uniform(0.6, 1.0)) * seg
    b = ad.analyze_samples(flat)
    assert abs(b.bpm - 120.0) < 1.2
    assert b.downbeat_confidence < 0.6


def test_silence_has_frames_but_no_beats() -> None:
    a = ad.analyze_samples(np.zeros(5 * RATE, np.float32))
    assert (a.bpm, a.beats, a.downbeats, a.downbeat_confidence) == (0.0, [], [], 0.0)
    assert a.frames == 150
    assert not a.rms.any() and not a.bands.any() and not a.onset.any()


def test_noise_has_no_pulse() -> None:
    x = 0.2 * np.random.default_rng(1).standard_normal(10 * RATE).astype(np.float32)
    a = ad.analyze_samples(x)
    assert a.bands.shape == (300, ad.BAND_COUNT)
    assert float(a.bands.min()) >= 0.0
    assert float(a.bands.max()) <= 1.0


def test_a_short_clip() -> None:
    a = ad.analyze_samples(np.ones(100, np.float32) * 0.1)
    assert a.frames == 1 and a.bpm == 0.0 and a.beats == []
    b = ad.analyze_samples(track(120.0, secs=2.0)[0])
    assert b.frames == 60
    assert b.downbeat_confidence == 0.0  # too few bars to tell


def test_few_bars_give_beats_without_confidence() -> None:
    x, beats, _ = track(120.0, secs=8.0, start=0.2)
    a = ad.analyze_samples(x)
    assert a.downbeat_confidence == 0.0
    assert a.downbeats == a.beats[::4]


def test_refusals() -> None:
    with pytest.raises(ad.AudioDataError, match="no samples"):
        ad.analyze_samples(np.zeros(0, np.float32))
    with pytest.raises(ad.AudioDataError, match="frame rate"):
        ad.analyze_samples(np.zeros(100, np.float32), fps=0)
    with pytest.raises(ad.AudioTooLongError, match="over 15 minutes"):
        ad.analyze_samples(np.zeros(int(ad.MAX_SECONDS * RATE) + RATE, np.float32))
    with pytest.raises(ad.AudioDataError, match="empty"):
        ad.decode(b"")
    with pytest.raises(ad.AudioDataError, match="100 MB"):
        ad.decode(b"\0" * (ad.MAX_BYTES + 1))


def test_bands_follow_the_spectrum() -> None:
    t = np.arange(4 * RATE) / RATE
    low = ad.analyze_samples((0.5 * np.sin(2 * np.pi * 100 * t)).astype(np.float32))
    high = ad.analyze_samples((0.5 * np.sin(2 * np.pi * 8000 * t)).astype(np.float32))
    assert np.argmax(low.bands[60]) < 5 < np.argmax(high.bands[60])
    assert low.rms[60] == pytest.approx(1.0, abs=0.02)
    assert len(low.band_edges_hz) == ad.BAND_COUNT + 1
    assert low.band_edges_hz[-1] == ad.BAND_HIGH_HZ


def test_frame_rate_sets_the_hop() -> None:
    a = ad.analyze_samples(np.zeros(2 * RATE, np.float32), fps=60)
    assert (a.fps, a.frames) == (60, 120)


def test_track_fields() -> None:
    a = ad.analyze_samples(track(120.0, secs=10.0)[0])
    fields = a.track_fields()
    assert set(fields) == {"duration_s", "bpm", "beats", "downbeats", "downbeat_confidence"}
    assert fields["duration_s"] == 10.0


def _decode_js(js: bytes) -> dict[str, object]:
    text = js.decode()
    assert text.startswith("window.__audio=") and text.endswith(";\n")
    return json.loads(text[len("window.__audio=") : -2])


def test_to_js_round_trips() -> None:
    a = ad.analyze_samples(track(120.0, secs=12.0, hats=True)[0])
    data = _decode_js(ad.to_js(a))
    assert data["frames"] == a.frames == 360
    assert data["beats"] == a.beats and data["downbeats"] == a.downbeats
    assert data["bpm"] == a.bpm and data["downbeatConfidence"] == a.downbeat_confidence
    for key, values in (("rms", a.rms), ("onset", a.onset), ("bands", a.bands)):
        raw = np.frombuffer(base64.b64decode(str(data[key])), np.uint8)
        back = raw.reshape(values.shape).astype(np.float64) / 255.0
        assert np.max(np.abs(back - values)) <= 0.5 / 255 + 1e-9


def test_to_js_size_for_the_longest_video() -> None:
    frames = int(ad.MAX_SECONDS * 30)
    rng = np.random.default_rng(0)
    beats = [round(0.5 * i + 0.123, 4) for i in range(1800)]
    a = ad.AudioAnalysis(
        duration_s=ad.MAX_SECONDS,
        fps=30,
        bpm=120.0,
        beats=beats,
        downbeats=beats[::4],
        downbeat_confidence=0.9,
        rms=rng.random(frames),
        onset=rng.random(frames),
        bands=rng.random((frames, ad.BAND_COUNT)),
        band_edges_hz=tuple(float(e) for e in ad._band_edges()),
    )
    size = len(ad.to_js(a))
    # 18 Uint8 columns x 27000 frames (15 minutes) is 486 KB; base64 adds a third.
    assert 600_000 < size < 700_000


@needs_ffmpeg
def test_analyze_decodes_through_ffmpeg() -> None:
    x, beats, downbeats = track(120.0, secs=12.0, accent_phase=2)
    a = ad.analyze(wav_bytes(x))
    assert a.duration_s == pytest.approx(12.0, abs=0.01)
    assert abs(a.bpm - 120.0) < 1.2
    assert_beats(a.beats, beats)
    assert_beats(a.downbeats, downbeats)


@needs_ffmpeg
async def test_analyze_async_matches() -> None:
    x = track(150.0, secs=8.0)[0]
    a = await ad.analyze_async(wav_bytes(x))
    assert a.beats == ad.analyze_samples(ad.decode(wav_bytes(x))).beats


@needs_ffmpeg
async def test_a_stored_file_is_analyzed_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A track already on disk (a blob's path_for) is decoded where it is, never copied."""
    x = track(150.0, secs=8.0)[0]
    stored = tmp_path / "blob"
    stored.write_bytes(wav_bytes(x))

    def no_staging(*_a: object, **_k: object) -> None:
        raise AssertionError("staged a copy of a stored file")

    monkeypatch.setattr(ad.tempfile, "TemporaryDirectory", no_staging)
    a = await ad.analyze_async(stored)
    assert a.duration_s == pytest.approx(8.0, abs=0.01)
    with pytest.raises(ad.AudioDataError, match="no longer stored"):
        await ad.decode_async(tmp_path / "gone")


@needs_ffmpeg
async def test_unreadable_audio_is_refused() -> None:
    with pytest.raises(ad.AudioDataError, match="could not read"):
        ad.decode(b"not audio at all")
    with pytest.raises(ad.AudioDataError, match="could not read"):
        await ad.decode_async(b"not audio at all")


@needs_ffmpeg
def test_the_length_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ad, "MAX_SECONDS", 3.0)
    data = wav_bytes(np.zeros(5 * RATE, np.float32))
    # ffmpeg stops a second past the cap, so an over-long track is seen as over it.
    assert len(ad.decode(data)) == 4 * RATE
    with pytest.raises(ad.AudioDataError, match="over"):
        ad.analyze(data)
    assert ad.analyze(wav_bytes(np.zeros(3 * RATE, np.float32))).frames == 90


def test_no_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ad.shutil, "which", lambda _: None)
    with pytest.raises(ad.AudioDataError, match="no ffmpeg"):
        ad.decode(b"abc")


@needs_ffmpeg
async def test_ffmpeg_that_cannot_finish(monkeypatch: pytest.MonkeyPatch) -> None:
    def hang(*_a: object, **_k: object) -> None:
        raise subprocess.TimeoutExpired("ffmpeg", 1)

    async def hang_async(*_a: object, **_k: object) -> None:
        raise TimeoutError

    monkeypatch.setattr(ad.subprocess, "run", hang)
    monkeypatch.setattr(ad, "run_media_proc", hang_async)
    with pytest.raises(ad.AudioDataError, match="did not finish"):
        ad.decode(b"abc")
    with pytest.raises(ad.AudioDataError, match="did not finish"):
        await ad.decode_async(b"abc")


def test_the_helper_ships_in_the_package() -> None:
    js = ad.jb_audio_js()
    assert b"root.__hfAudio" in js and b"root.JBAudio" in js
    assert (Path(ad.__file__).parent / "jb_audio.js").read_bytes() == js


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_helper_reads_the_data_file(tmp_path: Path) -> None:
    a = ad.analyze_samples(track(120.0, secs=10.0, start=0.5)[0])
    data = tmp_path / "audio-data.js"
    data.write_bytes(ad.to_js(a))
    helper = tmp_path / "jb-audio.js"
    helper.write_bytes(ad.jb_audio_js())
    probe = tmp_path / "probe.js"
    probe.write_text(
        "global.window = global;\n"
        f"require({json.dumps(str(data))});\n"
        f"require({json.dumps(str(helper))});\n"
        "const J = window.JBAudio, H = window.__hfAudio, b = J.beats;\n"
        "console.log(JSON.stringify({\n"
        "  total: H.totalFrames, fps: H.fps, duration: H.duration, n: H.frames.length,\n"
        "  time10: H.frames[10].time, rms10: H.frames[10].rms, bands10: H.frames[10].bands,\n"
        "  rmsAt: J.rmsAt(10 / 30), bandsAt: J.bandsAt(10 / 30), clampLow: J.rmsAt(-5),\n"
        "  onsetAt: J.onsetAt(10 / 30),\n"
        "  onBeat: J.beatPhase(b[3]), midBeat: J.beatPhase((b[3] + b[4]) / 2),\n"
        "  before: J.beatPhase(b[0] - 0.25 * (b[1] - b[0])),\n"
        "  after: J.beatPhase(b[b.length - 1] + 0.5 * (b[1] - b[0])),\n"
        "  bar: J.barPhase(J.downbeats[1] + 1.0), beats: b.length, bpm: J.bpm,\n"
        "}));\n"
    )
    out = subprocess.run(
        ["node", str(probe)], capture_output=True, text=True, check=True, timeout=30
    )
    got = json.loads(out.stdout)
    assert got["total"] == got["n"] == a.frames == 300
    assert (got["fps"], got["duration"], got["beats"]) == (30, 10.0, len(a.beats))
    assert got["time10"] == pytest.approx(1 / 3)
    assert got["rms10"] == pytest.approx(a.rms[10], abs=0.5 / 255 + 1e-9)
    assert got["rmsAt"] == got["rms10"] and got["bandsAt"] == got["bands10"]
    assert np.allclose(got["bands10"], a.bands[10], atol=0.5 / 255 + 1e-9)
    assert got["onsetAt"] == pytest.approx(a.onset[10], abs=0.5 / 255 + 1e-9)
    assert got["clampLow"] == pytest.approx(a.rms[0], abs=0.5 / 255 + 1e-9)
    assert got["onBeat"] == pytest.approx(0.0)
    assert got["midBeat"] == pytest.approx(0.5, abs=1e-6)
    assert got["before"] == pytest.approx(0.75, abs=1e-6)
    assert got["after"] == pytest.approx(0.5, abs=0.01)
    assert got["bar"] == pytest.approx(0.5, abs=0.01)  # 1 s into a 2 s bar at 120 BPM
    assert got["bpm"] == a.bpm


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_helper_without_a_track(tmp_path: Path) -> None:
    helper = tmp_path / "jb-audio.js"
    helper.write_bytes(ad.jb_audio_js())
    probe = tmp_path / "probe.js"
    probe.write_text(
        "global.window = global;\n"
        f"require({json.dumps(str(helper))});\n"
        "const J = window.JBAudio;\n"
        "console.log(JSON.stringify({total: window.__hfAudio.totalFrames,\n"
        "  bands: J.bandsAt(1), rms: J.rmsAt(1), onset: J.onsetAt(1), beat: J.beatPhase(3),\n"
        "  bar: J.barPhase(3)}));\n"
    )
    out = subprocess.run(
        ["node", str(probe)], capture_output=True, text=True, check=True, timeout=30
    )
    got = json.loads(out.stdout)
    assert got == {"total": 0, "bands": [0] * 16, "rms": 0, "onset": 0, "beat": 0, "bar": 0}


def test_the_analysis_keeps_the_samples_own_peak() -> None:
    from jbrain.video.audio_data import RATE, analyze_samples

    t = np.arange(RATE * 2) / RATE
    loud = analyze_samples((0.5 * np.sin(2 * np.pi * 220 * t)).astype(np.float32))
    faint = analyze_samples(np.full(RATE * 2, 1e-4, np.float32))
    assert loud.peak_dbfs == pytest.approx(-6.0, abs=0.1)
    assert faint.peak_dbfs == pytest.approx(-80.0, abs=0.1)
