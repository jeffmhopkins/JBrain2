"""The lyric-length reckoning (jbrain.music.lyric_fit), which must agree with the launcher's
`lyricsLengthS` (frontend/src/screens/lyricsLength.test.ts pins the same cases)."""

from jbrain.music import lyric_fit


def test_counts_skip_blank_lines_and_split_tags_from_sung_lines() -> None:
    assert lyric_fit.counts("[Verse]\na\n\nb\n[Chorus - big]\nc\n") == (3, 2)


def test_needed_seconds_match_the_launchers_auto_length() -> None:
    # The launcher's own cases: 4 lines at 120 BPM is 30 s; 40 lines at 60 BPM is 340 s.
    assert lyric_fit.auto_seconds("[Verse]\na\nb\nc\nd", 120, "4", 30, 480) == 30
    assert lyric_fit.auto_seconds("\n".join(["la"] * 40), 60, "4", 30, 480) == 340
    assert lyric_fit.auto_seconds("\n".join(["la"] * 80), 60, "4", 30, 480) == 480


def test_fit_allows_a_little_over_and_refuses_a_lot() -> None:
    words = "\n".join(["la"] * 10)  # 24 bars: 96 s at 60 BPM in 4/4
    assert lyric_fit.fit(words, 80, 60, "4").fits
    assert not lyric_fit.fit(words, 60, 60, "4").fits
    assert lyric_fit.fit(words, 60, 60, "4").sung_lines == 10


def test_lines_that_fit_never_falls_below_one() -> None:
    assert lyric_fit.lines_that_fit("[Verse]\nla", 10, 60, "4") == 1
    assert lyric_fit.lines_that_fit("la", 96, 60, "4") == 12


def test_six_eight_counts_three_quarter_beats_a_bar_like_the_launcher() -> None:
    assert lyric_fit.auto_seconds("\n".join(["la"] * 10), 120, "6", 30, 480) == 40


def test_an_unknown_metre_reads_as_four_four() -> None:
    assert lyric_fit.needed_seconds("la", 60, "7") == lyric_fit.needed_seconds("la", 60, "4")


def test_shortest_that_fits_rounds_up_to_ten_under_the_slack() -> None:
    assert lyric_fit.shortest_that_fits(99) == 90
    assert lyric_fit.shortest_that_fits(485) == 410
