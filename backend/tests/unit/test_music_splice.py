"""Re-rendering part of a song (YUE2_MUSIC_PLAN Y3): the new take is cut in over the window
widened to bar lines, and the rest stays the original."""

import io

import numpy as np
import pytest
import soundfile as sf

from jbrain.music import splice

RATE = 44100


def _tone(hz: float, seconds: float) -> bytes:
    t = np.arange(round(seconds * RATE)) / RATE
    mono = 0.4 * np.sin(2 * np.pi * hz * t).astype(np.float32)
    out = io.BytesIO()
    sf.write(out, np.stack([mono, mono], axis=1), RATE, format="WAV")
    return out.getvalue()


def _pitch(audio: np.ndarray, at_s: float) -> float:
    """The loudest frequency in a tenth of a second around `at_s`."""
    a = round(at_s * RATE)
    chunk = audio[a : a + RATE // 10, 0]
    spectrum = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk))))
    return float(np.fft.rfftfreq(len(chunk), 1 / RATE)[int(np.argmax(spectrum))])


def test_the_window_widens_outward_to_whole_bars() -> None:
    # 120 BPM in 4/4: a bar is 2 s, so 31-49 s becomes 30-50 s.
    assert splice.bar_window(31.0, 49.0, 120, 4) == (30.0, 50.0)
    assert splice.bar_window(30.0, 50.0, 120, 4) == (30.0, 50.0)
    # 3/4 at 90 BPM: a bar is 2 s as well.
    assert splice.bar_window(5.0, 7.0, 90, 3) == (4.0, 8.0)


@pytest.mark.parametrize(
    ("start", "end"), [(-1.0, 4.0), (5.0, 5.0), (6.0, 2.0), (0.0, float("nan"))]
)
def test_a_window_that_is_not_a_window_is_refused(start: float, end: float) -> None:
    with pytest.raises(splice.SpliceError):
        splice.bar_window(start, end, 120, 4)


def test_only_the_window_is_the_new_take() -> None:
    out = splice.splice(
        _tone(440, 12), _tone(660, 12), bpm=120, beats_per_bar=4, start_s=4.5, end_s=7.5
    )
    assert (out.start_s, out.end_s) == (4.0, 8.0)
    audio, rate = sf.read(io.BytesIO(out.audio), dtype="float32", always_2d=True)
    assert rate == RATE and abs(out.duration_s - 12.0) < 0.1
    # MP3 shifts by its encoder delay (a few ms), so each check sits well inside its stretch.
    assert abs(_pitch(audio, 2.0) - 440) < 15
    assert abs(_pitch(audio, 6.0) - 660) < 15
    assert abs(_pitch(audio, 10.0) - 440) < 15


def test_a_window_to_the_end_keeps_the_new_take_to_the_end() -> None:
    out = splice.splice(
        _tone(440, 10), _tone(660, 10), bpm=120, beats_per_bar=4, start_s=6.0, end_s=30.0
    )
    assert (out.start_s, out.end_s) == (6.0, 10.0)
    audio, _ = sf.read(io.BytesIO(out.audio), dtype="float32", always_2d=True)
    assert abs(_pitch(audio, 9.0) - 660) < 15


def test_a_window_past_the_take_is_refused() -> None:
    with pytest.raises(splice.SpliceError, match="ended before the window"):
        splice.splice(
            _tone(440, 20), _tone(660, 5), bpm=120, beats_per_bar=4, start_s=10.0, end_s=14.0
        )


def test_a_take_ending_inside_the_window_is_refused_not_seamed_mid_bar() -> None:
    # The take stops at 13 s, inside the 12-16 s bars: no closing seam on a bar line.
    with pytest.raises(splice.SpliceError, match="ended before the window"):
        splice.splice(
            _tone(440, 20), _tone(660, 13), bpm=120, beats_per_bar=4, start_s=12.5, end_s=15.0
        )


def test_a_short_take_for_a_window_to_the_end_is_refused() -> None:
    # The window runs to the song's end, but the take stops at 15 s: no seam mid-bar there.
    with pytest.raises(splice.SpliceError, match="ended before the window"):
        splice.splice(
            _tone(440, 20), _tone(660, 15), bpm=120, beats_per_bar=4, start_s=12.0, end_s=20.0
        )


def test_a_window_reaching_the_end_needs_no_closing_seam() -> None:
    cut = splice.splice(
        _tone(440, 10), _tone(660, 10), bpm=120, beats_per_bar=4, start_s=8.0, end_s=10.0
    )
    assert cut.end_s == pytest.approx(10.0, abs=0.01)


def test_six_eight_counts_three_quarter_beats_a_bar() -> None:
    assert [splice.quarters_per_bar(m) for m in ("2", "3", "4", "6")] == [2, 3, 4, 3]
    with pytest.raises(splice.SpliceError, match="no bar grid"):
        splice.quarters_per_bar("free")


def test_takes_at_different_rates_are_refused() -> None:
    other = io.BytesIO()
    sf.write(other, np.zeros((48000, 2), dtype=np.float32), 48000, format="WAV")
    with pytest.raises(splice.SpliceError, match="sample rate"):
        splice.splice(
            _tone(440, 4), other.getvalue(), bpm=120, beats_per_bar=4, start_s=0, end_s=0.5
        )


def _check(*lines: tuple[str, int | None, int | None]) -> dict:
    return {
        "lines": [{"section": s, "start_ms": a, "end_ms": b, "text": "la"} for s, a, b in lines]
    }


CHECK = _check(
    ("Verse 1", 5000, 9000),
    ("Verse 1", 9500, 14000),
    ("Chorus", 15000, 22000),
    ("Verse 2", 24000, 30000),
    ("Chorus", 31000, 36000),
    ("Chorus", 36500, 41000),
)


def test_a_section_is_found_by_name_and_number() -> None:
    assert splice.section_window(CHECK, "chorus", 2) == (31.0, 41.0)
    assert splice.section_window(CHECK, "Chorus") == (15.0, 22.0)
    # A bare name takes its numbered tags in order; an exact one only itself.
    assert splice.section_window(CHECK, "verse", 2) == (24.0, 30.0)
    assert splice.section_window(CHECK, "verse 1") == (5.0, 14.0)


def test_an_unheard_section_still_splits_the_runs_either_side() -> None:
    # The verse whisper never heard keeps the two choruses apart, and is no band itself, so
    # "the second chorus" is the one the page shows second.
    check = _check(("Chorus", 0, 8000), ("Verse", None, None), ("Chorus", 20000, 28000))
    assert splice.section_runs(check) == [("Chorus", 0.0, 8.0), ("Chorus", 20.0, 28.0)]
    assert splice.section_window(check, "chorus", 2) == (20.0, 28.0)


def test_an_untagged_line_is_the_song() -> None:
    check = _check(("", 1000, 5000))
    assert splice.section_window(check, "Song") == (1.0, 5.0)


@pytest.mark.parametrize(
    ("check", "name", "nth", "words"),
    [
        (CHECK, "chorus", 3, "2 time(s)"),
        (CHECK, "bridge", 1, "Its sections: Verse 1, Chorus, Verse 2"),
        (None, "chorus", 1, "haven't been checked"),
        (_check(("Chorus", None, None)), "chorus", 1, "haven't been checked"),
    ],
)
def test_a_section_that_isnt_there_says_so(
    check: dict | None, name: str, nth: int, words: str
) -> None:
    with pytest.raises(splice.SpliceError, match=words.replace("(", r"\(").replace(")", r"\)")):
        splice.section_window(check, name, nth)


def test_a_longer_song_keeps_the_start_and_carries_on_with_the_take() -> None:
    out = splice.extend(_tone(440, 10), _tone(660, 16), bpm=120, beats_per_bar=4, from_s=8.4)
    # The new part starts on the bar line at or before the asked second: 8 s at 2 s a bar.
    assert (out.start_s, out.end_s) == (8.0, pytest.approx(16.0, abs=0.01))
    audio, _ = sf.read(io.BytesIO(out.audio), dtype="float32", always_2d=True)
    assert abs(out.duration_s - 16.0) < 0.1
    assert abs(_pitch(audio, 5.0) - 440) < 15
    assert abs(_pitch(audio, 12.0) - 660) < 15


@pytest.mark.parametrize(
    ("original_s", "take_s", "from_s", "words"),
    [
        (10, 16, 0.0, "after 0 s"),
        (10, 16, float("nan"), "after 0 s"),
        (10, 16, 12.0, "past the end of the song"),
        (10, 8.02, 8.0, "ended before the new bars"),
    ],
)
def test_a_longer_song_that_cant_be_cut_says_why(
    original_s: float, take_s: float, from_s: float, words: str
) -> None:
    with pytest.raises(splice.SpliceError, match=words):
        splice.extend(
            _tone(440, original_s), _tone(660, take_s), bpm=120, beats_per_bar=4, from_s=from_s
        )


def test_a_longer_song_from_takes_at_different_rates_is_refused() -> None:
    other = io.BytesIO()
    sf.write(other, np.zeros((RATE * 12, 2), dtype=np.float32), 48000, format="WAV")
    with pytest.raises(splice.SpliceError, match="sample rate"):
        splice.extend(_tone(440, 10), other.getvalue(), bpm=120, beats_per_bar=4, from_s=4.0)
