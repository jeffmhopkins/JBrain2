import io
import wave

import numpy as np

from jbrain.audio import levels


def _wav(pcm: np.ndarray, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes())
    return out.getvalue()


def _speech(amps: list[float], rate: int = 24000, each_s: float = 1.2) -> np.ndarray:
    """A voice-like tone that changes loudness each stretch, with a short pause between."""
    parts = []
    for i, a in enumerate(amps):
        t = np.arange(int(rate * each_s)) / rate
        tone = a * np.sin(2 * np.pi * (140 + 20 * i) * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
        parts += [tone, np.zeros(int(rate * 0.2))]
    return np.concatenate([np.zeros(rate // 2), *parts, np.zeros(rate // 2)])


def test_an_uneven_clip_measures_as_a_wide_spread() -> None:
    even = levels.measure(_wav(_speech([0.2] * 6)))
    uneven = levels.measure(_wav(_speech([0.4, 0.05, 0.3, 0.04, 0.4, 0.06])))
    assert even.spread_db < 3
    assert uneven.spread_db > 12
    assert uneven.seconds > 8 and len(uneven.windows_db) > 15
    assert uneven.clipped_pct == 0


def test_leveling_evens_the_speech_trims_the_ends_and_keeps_its_peaks_under_the_ceiling() -> None:
    raw = _wav(_speech([0.4, 0.05, 0.3, 0.04, 0.4, 0.06]))
    out = levels.measure(levels.level(raw))
    before = levels.measure(raw)
    assert out.spread_db < before.spread_db * 0.7
    assert abs(out.speech_db - levels.TARGET_DB) < 4
    assert out.peak_db <= -0.9
    assert out.seconds < before.seconds - 0.6


def test_silence_and_a_too_short_clip_pass_through() -> None:
    quiet = _wav(np.zeros(24000))
    assert levels.level(quiet) == quiet
    assert levels.measure(_wav(np.zeros(0))).seconds == 0


def test_a_phones_room_noise_is_not_raised_toward_the_speech() -> None:
    rng = np.random.default_rng(7)
    voice = _speech([0.4, 0.1, 0.35, 0.08])
    noisy = voice + rng.normal(0, 0.004, len(voice))
    before = levels.measure(_wav(noisy))
    after = levels.measure(levels.level(_wav(noisy)))
    # The pauses' level against the speech's: leveling keeps the hiss as far under it.
    assert min(after.windows_db) - after.speech_db <= min(before.windows_db) - before.speech_db + 3
    assert after.spread_db < before.spread_db


def test_a_soft_last_word_is_kept_so_the_clip_still_matches_its_words() -> None:
    clip = _speech([0.4, 0.4, 0.01])
    assert levels.measure(levels.level(_wav(clip))).seconds > len(clip) / 24000 - 1.2


def test_a_sentence_recorded_at_arms_length_is_brought_up_to_the_rest() -> None:
    # 16 dB under the others, and well clear of the room: the speech a phone moved away records.
    rng = np.random.default_rng(3)
    voice = _speech([0.3, 0.3, 0.048, 0.048, 0.3, 0.3], each_s=2.0)
    clip = _wav(voice + rng.normal(0, 0.0012, len(voice)))
    before, after = levels.measure(clip), levels.measure(levels.level(clip))
    assert before.spread_db > 12
    assert after.spread_db < before.spread_db / 2


def test_a_lone_click_in_a_pause_is_not_lifted_to_the_voice() -> None:
    rate = 24000
    rng = np.random.default_rng(5)
    t = np.arange(rate * 2) / rate
    talk = 0.14 * np.sin(2 * np.pi * 150 * t)
    pause = np.zeros(rate * 3)
    pause[int(rate * 1.35) : int(rate * 1.65)] = 0.008 * np.sin(
        2 * np.pi * 900 * t[: int(rate * 0.3)]
    )
    clip = np.concatenate([talk, pause, talk])
    clip = clip + rng.normal(0, 0.001, len(clip))
    out, _ = levels._read(levels.level(_wav(clip)))
    win = levels._db(levels._frame_rms(out, int(rate * 0.1)))
    talk_db, click_db = float(np.median(win[:15])), float(win[33])
    assert talk_db - click_db > 15


def test_a_clip_whose_speech_is_under_a_second_still_levels() -> None:
    rate = 24000
    t = np.arange(rate // 2) / rate
    clip = np.concatenate(
        [np.zeros(rate), 0.3 * np.sin(2 * np.pi * 150 * t), np.zeros(rate * 3 // 2)]
    )
    assert levels.measure(levels.level(_wav(clip))).seconds < 1.0
