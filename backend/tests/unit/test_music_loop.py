"""The music loop toolkit (jbrain.music.loop) on synthetic audio: tones, noise, swells and a
change of timbre, no model. The seam scorer's thresholds are pinned here."""

from __future__ import annotations

import dataclasses

import numpy as np
import pytest

from jbrain.music import loop as lp

RATE = 8000  # low, to keep the fixtures small; nothing in the toolkit assumes 44.1 or 48 kHz


def _tone(seconds: float, hz: float = 221.7, amp: float = 0.4) -> np.ndarray:
    t = np.arange(round(seconds * RATE)) / RATE
    x = amp * np.sin(2 * np.pi * hz * t)
    return np.stack([x, 0.8 * x], axis=1).astype(np.float32)


def _noise(seconds: float, seed: int = 3) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return (0.2 * rng.standard_normal((round(seconds * RATE), 2))).astype(np.float32)


# --- bar math -------------------------------------------------------------------------------


def test_a_bar_is_beats_times_the_beat() -> None:
    assert lp.bar_frames(120, 4, 48000) == 96000
    assert lp.bar_frames(90, 3, 8000) == pytest.approx(16000)


@pytest.mark.parametrize(("bpm", "beats", "rate"), [(0, 4, 8000), (90, 0, 8000), (90, 4, 0)])
def test_a_bar_needs_positive_numbers(bpm: float, beats: int, rate: int) -> None:
    with pytest.raises(lp.LoopError):
        lp.bar_frames(bpm, beats, rate)


def test_the_crossfade_is_a_beat_within_bounds() -> None:
    assert lp.crossfade_frames(120, RATE) == RATE // 2
    assert lp.crossfade_frames(30, RATE) == round(1.5 * RATE)  # a 2 s beat, capped
    assert lp.crossfade_frames(6000, RATE) == round(0.05 * RATE)  # a 10 ms beat, floored


def test_max_bars_leaves_the_intro_outro_and_crossfade() -> None:
    bar = 1000.0
    assert lp.max_bars(10_000, bar, 500) == 7  # 10000 - 500 - 1500 - 2 slack = 7998 frames
    assert lp.max_bars(1_000, bar, 500) == 0


@pytest.mark.parametrize(
    ("available", "wanted", "got"),
    [(13, None, 12), (8, None, 8), (3, None, 3), (13, 5, 5), (13, 13, 13)],
)
def test_pick_bars_prefers_whole_phrases(available: int, wanted: int | None, got: int) -> None:
    assert lp.pick_bars(available, wanted) == got


def test_pick_bars_refuses_what_will_not_fit() -> None:
    with pytest.raises(lp.LoopError, match="at most 6 bars"):
        lp.pick_bars(6, 8)
    with pytest.raises(lp.LoopError, match="at most 1 bar of"):
        lp.pick_bars(1, 2)
    with pytest.raises(lp.LoopError, match="at least one bar"):
        lp.pick_bars(6, 0)
    with pytest.raises(lp.LoopError, match="too short"):
        lp.pick_bars(0, None)


# --- loops ----------------------------------------------------------------------------------


def test_a_steady_tone_loops_seamlessly_on_whole_bars() -> None:
    made = lp.make_loop(_tone(30), RATE, bpm=90, beats_per_bar=4)
    bar = lp.bar_frames(90, 4, RATE)
    assert made.bars % lp.PHRASE_BARS == 0
    assert len(made.audio) == round(made.bars * bar)
    assert made.audio.dtype == np.float32 and made.audio.shape[1] == 2
    assert made.seconds == pytest.approx(made.bars * 60 * 4 / 90, abs=1 / RATE)
    # It starts on a bar line past the intro.
    assert made.start_s * RATE / bar == pytest.approx(round(made.start_s * RATE / bar), abs=1e-3)
    assert made.start_s >= lp.HEAD_BARS * 60 * 4 / 90 - 1 / RATE
    assert made.score.ok, made.score
    # 221.7 Hz meets itself out of phase at these bar lines (r < 0): the crossfade must not dip.
    assert made.score.level_db < 0.5, made.score


@pytest.mark.parametrize("bpm", [60, 90, 120])
def test_an_out_of_phase_tone_holds_its_level_through_the_crossfade(bpm: int) -> None:
    made = lp.make_loop(_tone(40, amp=0.5), RATE, bpm=bpm, beats_per_bar=4)
    xfade = lp.crossfade_frames(bpm, RATE)
    blend = made.audio[:xfade, 0]
    steady = made.audio[xfade : 2 * xfade, 0]
    assert float(np.sqrt(np.mean(blend**2)) / np.sqrt(np.mean(steady**2))) == pytest.approx(
        1.0, abs=0.06
    )
    assert float(np.max(np.abs(made.audio))) < 0.52


def test_the_same_tone_cut_without_a_crossfade_clicks() -> None:
    audio = _tone(30)
    bar = round(lp.bar_frames(90, 4, RATE))
    hard = audio[bar : bar + 8 * bar]  # 221.7 Hz never lands a whole cycle on a bar line
    score = lp.score_seam(hard, RATE, 0)
    assert score.click > lp.CLICK_OK
    assert not score.ok


def test_steady_noise_loops_seamlessly() -> None:
    made = lp.make_loop(_noise(30), RATE, bpm=120, beats_per_bar=4, bars=8)
    assert made.bars == 8
    assert made.score.ok, made.score


def test_a_swell_is_scored_as_a_level_jump() -> None:
    audio = _noise(30)
    audio *= np.linspace(0.02, 1.0, len(audio), dtype=np.float32)[:, None]
    made = lp.make_loop(audio, RATE, bpm=120, beats_per_bar=4, bars=8)
    assert made.score.level_db > lp.LEVEL_OK_DB
    assert not made.score.ok


def test_a_change_of_timbre_is_scored_as_a_spectral_jump() -> None:
    half = _tone(15, hz=150.3)
    audio = np.concatenate([half, _tone(15, hz=2900.7)])
    bar = lp.bar_frames(120, 4, RATE)
    loop = audio[round(5 * bar) : round(5 * bar) + round(10 * bar)]  # spans the change
    score = lp.score_seam(loop, RATE, lp.crossfade_frames(120, RATE))
    assert score.spectral > lp.SPECTRAL_OK
    assert not score.ok


def test_the_best_seam_wins_among_bar_aligned_starts() -> None:
    # A loud hit in the half bar before the first candidate's wrap: its seam would jump in
    # level, so the toolkit must move to a later bar line rather than keep it.
    audio = _noise(30)
    bar = round(lp.bar_frames(120, 4, RATE))
    audio[bar * 9 - bar // 2 : bar * 9] *= 6
    made = lp.make_loop(audio, RATE, bpm=120, beats_per_bar=4, bars=8)
    assert round(made.start_s * RATE) != bar
    assert made.score.ok, made.score


def test_mono_audio_is_accepted() -> None:
    made = lp.make_loop(_tone(20)[:, 0], RATE, bpm=100, beats_per_bar=3)
    assert made.audio.shape[1] == 1


def test_a_track_too_short_for_a_bar_is_refused() -> None:
    with pytest.raises(lp.LoopError, match="too short"):
        lp.make_loop(_tone(2), RATE, bpm=60, beats_per_bar=4)


# --- files ----------------------------------------------------------------------------------


def test_flac_round_trips_sample_exact_length() -> None:
    made = lp.make_loop(_tone(20), RATE, bpm=90, beats_per_bar=4)
    data = lp.encode_flac(made.audio, made.rate)
    assert data[:4] == b"fLaC"
    back, rate = lp.decode(data)
    assert rate == RATE and back.shape == made.audio.shape
    assert np.max(np.abs(back - made.audio)) < 1e-3


def test_flac_clips_rather_than_wraps() -> None:
    loud = np.full((800, 1), 1.7, dtype=np.float32)
    back, _ = lp.decode(lp.encode_flac(loud, RATE))
    assert float(back.max()) == pytest.approx(1.0, abs=1e-3)


def test_garbage_is_a_loop_error() -> None:
    with pytest.raises(lp.LoopError, match="could not be decoded"):
        lp.decode(b"not audio at all")


def test_the_kept_score_is_the_whole_loop_s_own() -> None:
    # Candidates are scored on a slice of frames, not a full copy; the slice must read the
    # same seam the finished loop has.
    made = lp.make_loop(_noise(30), RATE, bpm=100, beats_per_bar=4)
    # (The fade part is read off the track's beat levels, so it rides on the slice's score.)
    seam = lp.score_seam(made.audio, RATE, lp.crossfade_frames(100, RATE))
    assert dataclasses.replace(seam, fade_db=made.score.fade_db) == made.score


def test_a_mono_seam_scores_like_a_one_channel_one() -> None:
    made = lp.make_loop(_tone(20), RATE, bpm=90, beats_per_bar=4)
    xfade = lp.crossfade_frames(90, RATE)
    assert lp.score_seam(made.audio[:, 0], RATE, xfade) == lp.score_seam(
        made.audio[:, :1], RATE, xfade
    )


def test_an_mp3_render_decodes() -> None:
    # Renders arrive as MP3: the bundled libsndfile must read it (MP3 support is 1.1+), or
    # every loop fails on a box whose wheel lacks it.
    import io

    import soundfile as sf

    out = io.BytesIO()
    sf.write(out, _tone(2), RATE, format="MP3")
    audio, rate = lp.decode(out.getvalue())
    assert rate == RATE and audio.shape[1] == 2 and len(audio) > RATE


def test_a_periodic_tone_neither_swells_nor_clips_at_the_join() -> None:
    # Where the loop point is good the two faded signals are alike, and plain equal-power
    # gains would sum them to +3 dB: 0.9 would peak near 1.27 and clip on the way out.
    made = lp.make_loop(_tone(30, hz=200.0, amp=0.9), RATE, bpm=120, beats_per_bar=4)
    assert float(np.max(np.abs(made.audio))) < 0.92
    assert made.score.ok, made.score


def test_a_swell_inside_the_crossfade_is_scored() -> None:
    made = lp.make_loop(_noise(30), RATE, bpm=120, beats_per_bar=4, bars=8)
    xfade = lp.crossfade_frames(120, RATE)
    loud = made.audio.copy()
    loud[:xfade] *= 2.0
    assert lp.score_seam(loud, RATE, xfade).level_db > lp.LEVEL_OK_DB


# --- a song's intro and ending ----------------------------------------------------------------


def _song(seconds: float, ramp_s: float, fade_s: float) -> np.ndarray:
    """Steady noise that ramps in and fades out, as a rendered track does."""
    audio = _noise(seconds)
    env = np.ones(len(audio), dtype=np.float32)
    ramp, fade = round(ramp_s * RATE), round(fade_s * RATE)
    env[:ramp] = np.linspace(0.0, 1.0, ramp)
    env[len(env) - fade :] = np.linspace(1.0, 0.0, fade)
    return audio * env[:, None]


def test_a_loop_is_cut_from_the_body_not_the_intro_or_the_ending() -> None:
    """The owner heard a loop fade out and back in at every repeat: the cut had taken in the
    track's ending. It must sit between the ramp-in and the fade-out."""
    made = lp.make_loop(_song(60, ramp_s=6, fade_s=12), RATE, bpm=72, beats_per_bar=4, bars=8)
    assert made.start_s >= 3.0, "inside the ramp-in"
    assert made.start_s + made.seconds <= 60 - 12 + 4.0, "inside the fade-out"
    assert made.score.fade_db < lp.FADE_OK_DB and made.score.ok, made.score


def test_a_loop_that_must_take_in_the_ending_is_scored_as_a_fade() -> None:
    audio = _song(40, ramp_s=1, fade_s=15)
    made = lp.make_loop(audio, RATE, bpm=120, beats_per_bar=4, bars=18)
    assert made.score.fade_db > lp.FADE_OK_DB
    assert not made.score.ok


def test_unasked_the_loop_is_the_longest_phrase_the_body_holds() -> None:
    made = lp.make_loop(_song(60, ramp_s=6, fade_s=12), RATE, bpm=120, beats_per_bar=4)
    assert made.bars % lp.PHRASE_BARS == 0
    # Within 3 dB of the sustained level: at most ~3.5 s into a 12 s linear fade.
    assert made.start_s + made.seconds <= 60 - 12 + 3.6
    assert made.score.ok, made.score


def test_a_track_rendered_for_a_loop_leaves_room_for_its_intro_and_ending() -> None:
    bar_s = 4 * 60 / 72
    seconds = lp.render_seconds(9, 72, 4, 480.0)
    assert seconds >= lp.RENDER_HEAD_S + 9 * bar_s + lp.RENDER_TAIL_S
    assert seconds >= (lp.RENDER_HEAD_S + 10 * bar_s) / lp.RENDER_BODY_FRACTION
    # A loop near the cap gets the least track that holds it, never past the cap.
    assert lp.render_seconds(100, 72, 4, 480.0) == 480.0
    assert lp.least_render_seconds(100, 72, 4) <= 480.0


def test_a_track_that_ended_early_does_not_call_its_silence_the_body() -> None:
    """A track whose music stops a quarter of the way in: the body is the music."""
    audio = _song(60, ramp_s=1, fade_s=1)
    audio[round(15 * RATE) :] = 0.0
    levels = lp.beat_levels(audio, RATE, 120)
    _, end = lp.body_bounds(levels, 0.5 * RATE, 4)
    assert end <= 16 * RATE
    made = lp.make_loop(audio, RATE, bpm=120, beats_per_bar=4)
    assert made.start_s + made.seconds <= 16.0
