"""Reshaping a YuE2 score in code (YUE2_MUSIC_PLAN Y6): a key change spelled in the new key, a
tempo set in the header, and bars added at the end, each pinned note for note."""

from __future__ import annotations

import pytest

from jbrain.music import abc_reshape as r

SONG = """X:1
T:Stay
M:4/4
L:1/8
Q:1/4=88
K:Dm
V:1
"Dm"D2 F2 A2 d2|"Bb"^c2 c2 _B2 B2|"A7/C#"A8|]
w:stay with me to-night and stay here now
V:2
D,8|B,,8|A,,8|]
"""


def _shape(**kw: object) -> r.Reshaped:
    args: dict[str, object] = {
        "key": None,
        "tempo": None,
        "longer": None,
        "bpm": 88,
        "quarters_per_bar": 4,
        "duration_s": 3 * 4 * 60 / 88 + 1.0,
        "max_s": 360.0,
        "bpm_range": (40, 200),
        **kw,
    }
    return r.reshape(SONG, **args)  # type: ignore[arg-type]


def test_up_a_tone_is_spelled_in_the_new_key() -> None:
    out = r.transpose(SONG, 2)
    assert "K:Em" in out
    # The bar's own C# (written once, then implied) becomes D#, and the Bb it carries
    # becomes a C the new key already gives, so only the written ones keep a mark.
    assert '"Em"E2 G2 B2 e2|"C"^d2 d2 =c2 c2|"B7/D#"B8|]' in out
    assert "E,8|C,8|B,,8|]" in out


def test_the_header_and_the_words_are_copied_exactly() -> None:
    out = r.transpose(SONG, 5)
    head = out.split("K:")[0]
    assert head == SONG.split("K:")[0]
    assert "w:stay with me to-night and stay here now" in out


def test_down_a_semitone_keeps_every_letter_a_step_below() -> None:
    out = r.transpose(SONG, -1)
    assert "K:C#m" in out
    assert '"C#m"C2 E2 G2 c2|"A"^B2 B2 =A2 A2|"G#7/B#"G8|]' in out


@pytest.mark.parametrize("semitones", [-12, -7, -5, -3, -1, 1, 2, 4, 6, 7, 11, 12])
def test_there_and_back_is_the_same_score(semitones: int) -> None:
    assert r.transpose(r.transpose(SONG, semitones), -semitones) == SONG


@pytest.mark.parametrize(
    ("key", "semitones", "new_key"),
    [
        ("K:C", 1, "K:Db"),
        ("K:C", 6, "K:Gb"),
        ("K:G", 2, "K:A"),
        ("K:Am", 3, "K:Cm"),
        ("K:F", -1, "K:E"),
        ("K:D dorian", 2, "K:E dorian"),
        ("K:Gmix", 5, "K:Cmix"),
        ("K:Bb clef=treble", 2, "K:C clef=treble"),
    ],
)
def test_a_new_key_takes_the_fewest_sharps_or_flats(key: str, semitones: int, new_key: str) -> None:
    assert f"{new_key}\n" in r.transpose(f"X:1\n{key}\nC2|\n", semitones)


def test_an_octave_moves_every_note_by_its_marks() -> None:
    assert r.transpose("X:1\nK:C\nC, c c'|\n", 12).endswith("C c' c''|\n")
    assert r.transpose("X:1\nK:C\nC, c c'|\n", -12).endswith("C,, C c|\n")


def test_an_inline_key_change_moves_too_and_the_new_key_rules_after_it() -> None:
    out = r.transpose("X:1\nK:C\nC F|[K:G] F G|\n", 2)
    # In G an F is F#: moved up a tone it is G#, which A major (the new inline key) gives.
    assert out.endswith("D G|[K:A] G A|\n")


def test_a_score_with_no_key_spells_its_notes_as_a_move_from_c() -> None:
    assert r.transpose("X:1\nK:none\nC E G|\n", 2).endswith("K:none\nD ^F A|\n")


def test_quoted_text_decorations_and_comments_are_left_alone() -> None:
    out = r.transpose('X:1\nK:C\n"^loud"!trill!C "Am"A|% C is home\n', 2)
    assert out.endswith('"^loud"!trill!D "Bm"B|% C is home\n')


def test_a_note_in_a_new_bar_forgets_the_old_bars_accidental() -> None:
    assert r.transpose("X:1\nK:C\n^F F|F|\n", 2).endswith("^G G|G|\n")


@pytest.mark.parametrize(
    ("ask", "semitones"),
    [("+2", 2), ("-3", -3), ("E minor", 2), ("Em", 2), ("g minor", 5), ("Bbm", -4), ("Am", -5)],
)
def test_a_key_is_asked_for_by_name_or_semitones(ask: str, semitones: int) -> None:
    assert r.shift_for(SONG, ask) == semitones


@pytest.mark.parametrize(
    ("ask", "words"),
    [
        ("+13", "at most 12"),
        ("F major", "keeps it minor"),
        ("H", "isn't a key"),
        ("up", "isn't a key"),
    ],
)
def test_a_key_that_cant_be_had_says_why(ask: str, words: str) -> None:
    with pytest.raises(r.ReshapeError, match=words):
        r.shift_for(SONG, ask)


@pytest.mark.parametrize(
    ("key", "words"),
    [("K:G exp ^f", "own accidentals"), ("K:Dxyz", "isn't one this can move")],
)
def test_a_key_this_cant_read_is_refused(key: str, words: str) -> None:
    with pytest.raises(r.ReshapeError, match=words):
        r.transpose(f"X:1\n{key}\nC|\n", 2)


def test_a_score_with_no_key_line_is_refused() -> None:
    with pytest.raises(r.ReshapeError, match="no K: line"):
        r.transpose("X:1\nC D|\n", 2)


def test_a_new_tempo_is_set_in_the_header() -> None:
    out = r.retempo(SONG, 100, 88)
    assert "Q:1/4=100\n" in out and out.replace("Q:1/4=100", "Q:1/4=88") == SONG


@pytest.mark.parametrize(
    ("q", "new"),
    [
        ("Q:1/4=88", "Q:1/4=110"),
        ("Q:88", "Q:110"),
        ("Q:3/8=60", "Q:3/8=73"),
        ('Q:"Slow" 1/4=88', 'Q:"Slow" 1/4=110'),
    ],
)
def test_every_shape_of_tempo_line_is_set(q: str, new: str) -> None:
    assert f"{new}\n" in r.retempo(f"X:1\n{q}\nK:C\nC|\n", 110, 120)


def test_a_score_with_no_tempo_line_gains_one() -> None:
    assert r.retempo("X:1\nK:C\nC|\n", 96, 120) == "X:1\nQ:1/4=96\nK:C\nC|\n"


def test_a_tempo_change_inside_the_song_keeps_its_ratio() -> None:
    out = r.retempo("X:1\nQ:1/4=100\nK:C\nC|[Q:1/4=50] D|\nQ:1/4=120\nE|\n", 120, 100)
    assert out == "X:1\nQ:1/4=120\nK:C\nC|[Q:1/4=60] D|\nQ:1/4=144\nE|\n"


def test_the_bars_played_count_repeats_and_long_rests() -> None:
    assert r.bars_played(SONG) == 3
    assert r.bars_played("X:1\nK:C\n|:C|D:|E|\n") == 5
    assert r.bars_played("X:1\nK:C\n|:C|D|[1 E:|[2 F|]\n") == 6
    assert r.bars_played("X:1\nK:C\n|:C|D|1 E:|2 F|]\n") == 6
    assert r.bars_played("X:1\nK:C\nZ4|C|\n") == 5


def test_longer_repeats_the_closing_bars_and_the_singer_rests() -> None:
    out = r.lengthen(SONG, 2)
    # The old end is no longer an end, and the tag closes the song instead.
    assert '"A7/C#"A8|\n' in out and "A,,8|\nV:1" in out
    assert out.endswith("V:1\nZ2 |]\nV:2\nB,,8 | A,,8 |]\n")
    assert r.bars_played(out) == 5


def test_a_song_of_one_voice_keeps_its_melody_in_the_tag() -> None:
    out = r.lengthen("X:1\nK:C\nC D|E F|]\nw:la la la la\n", 3)
    assert out.endswith("w:la la la la\nE F | C D | E F |]\n")


@pytest.mark.parametrize("bars", [0, 33])
def test_longer_takes_one_to_thirty_two_bars(bars: int) -> None:
    with pytest.raises(r.ReshapeError, match="between 1 and 32"):
        r.lengthen(SONG, bars)


def test_a_key_and_a_tempo_come_in_one_edit_with_their_steps() -> None:
    out = _shape(key="E minor", tempo=96)
    assert "K:Em" in out.score and "Q:1/4=96" in out.score and out.extend_from_s is None
    assert out.steps == [
        "Move it up 2 semitones, from D minor to E minor",
        "Play it at 96 BPM instead of 88",
    ]


def test_longer_starts_its_new_bars_on_the_old_end() -> None:
    out = _shape(longer=4)
    bar = 4 * 60 / 88
    assert out.extend_from_s == pytest.approx(3 * bar, abs=0.001)
    assert r.bars_played(out.score) == 7


def test_a_take_that_stopped_early_is_extended_from_its_last_whole_bar() -> None:
    out = _shape(longer=2, duration_s=2.5 * 4 * 60 / 88)
    assert out.extend_from_s == pytest.approx(2 * 4 * 60 / 88, abs=0.001)


def test_new_bars_written_into_the_score_are_used_as_they_are() -> None:
    written = SONG.replace("A,,8|]", "A,,8|D,8|]").replace("A8|]", "A8|d8|]")
    out = _shape(longer=1, written=written)
    assert out.score == written and out.steps[-1].startswith("Add 1 bar at the end: the new")


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({"longer": 4, "key": "+2"}, "can't change the key or tempo"),
        ({"longer": 2, "written": SONG}, "no more bars than the song"),
        ({"longer": 8, "max_s": 20.0}, "room for 4"),
        ({"longer": 2, "duration_s": 1.0}, "shorter than a bar"),
        ({"tempo": 300}, "between 40 and 200"),
        ({"key": "D minor"}, "nothing to change"),
        ({"tempo": 88}, "nothing to change"),
    ],
)
def test_what_a_reshape_cant_do_says_why(kw: dict[str, object], words: str) -> None:
    with pytest.raises(r.ReshapeError, match=words):
        _shape(**kw)
