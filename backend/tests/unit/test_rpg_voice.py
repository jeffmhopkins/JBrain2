"""Voiced play (`rpg/voice.py`): who says each quoted line, which voice and pitch reads it, how
an NPC gets a voice for good, and how a stored row is read when parts of it are bad."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.rpg import voice
from jbrain.rpg.voice import Crew, CrewVoice, GmVoice, Npc, VoiceError, Voices

CREW = [Crew("s1", "Rin Okafor", 4), Crew("s2", "Kade", 5)]
NPCS = [Npc("sela-vunn", "Sela Vunn"), Npc("marcus-hale", "Marcus Hale", "male")]


def said(transcript: list[dict[str, Any]], **kw: Any) -> list[tuple[int, str, str, float]]:
    got = voice.script(
        transcript,
        kw.pop("start", 0),
        voices=kw.pop("voices", Voices()),
        gm_name="Vesper",
        crew=kw.pop("crew", CREW),
        npcs=kw.pop("npcs", NPCS),
        assigned=kw.pop("assigned", {}),
    )
    return [(ln.at, p.who, p.text, p.pitch) for ln in got.lines for p in ln.parts]


def gm(text: str) -> dict[str, Any]:
    return {"t": "narration", "seat": "gm", "text": text}


def test_vesper_narrates_and_each_npc_speaks_their_own_lines() -> None:
    lines = said(
        [
            gm(
                'Sela Vunn keeps her hand on the case. She looks at Rin. "You\'re late."'
                ' Marcus Hale steps up. "Pay first," he says.\n\n"Hold it," Sela says.'
            )
        ]
    )
    assert [(who, text) for _, who, text, _ in lines] == [
        ("Vesper", "Sela Vunn keeps her hand on the case. She looks at Rin."),
        ("Sela Vunn", "You're late."),
        ("Vesper", "Marcus Hale steps up."),
        ("Marcus Hale", "Pay first,"),
        ("Vesper", "he says."),
        ("Sela Vunn", "Hold it,"),
        ("Vesper", "Sela says."),
    ]


def test_who_speaks_when_no_name_is_beside_the_line() -> None:
    # The speaker of the line before carries on; with nobody named at all, Vesper reads it.
    lines = said([gm('Marcus Hale shrugs. "Fine." He turns. "Out."'), gm('"Who is there?"')])
    assert [who for _, who, _, _ in lines] == [
        "Vesper",
        "Marcus Hale",
        "Vesper",
        "Marcus Hale",
        "Vesper",
    ]
    # A name earlier in the line's own text, before another paragraph, still counts.
    lines = said([gm('Sela Vunn waits by the hatch.\n\nThe lights dim. "Now."')])
    assert lines[-1][1] == "Sela Vunn"
    # A crew member named in a tag speaks in their own voice, at their speaking pitch.
    v = Voices(crew={4: CrewVoice("kokoro-am_adam", -2, 3)})
    lines = said([gm('"Go," Rin says.')], voices=v)
    assert lines[0][1:] == ("Rin Okafor", "Go,", 3)


def test_a_crew_turn_reads_actions_at_one_pitch_and_quoted_words_at_another() -> None:
    v = Voices(crew={4: CrewVoice("kokoro-am_adam", -2, 3)})
    lines = said(
        [
            {"t": "speech", "seat": "s1", "text": "I lean over the console. 'Can you get us in?'"},
            {"t": "speech", "seat": "s1", "text": "Now or never.", "said": True},
            {"t": "speech", "seat": "s1", "text": "I can't wait."},
            {"t": "speech", "seat": "s9", "text": "A seat nobody holds."},
        ],
        voices=v,
    )
    assert lines == [
        (0, "Rin Okafor", "I lean over the console.", -2),
        (0, "Rin Okafor", "Can you get us in?", 3),
        (1, "Rin Okafor", "Now or never.", 3),
        (2, "Rin Okafor", "I can't wait.", -2),
    ]


def test_only_spoken_lines_from_start_are_read_and_struck_ones_are_not() -> None:
    lines = said(
        [
            gm("Old words."),
            gm("Wrong words."),
            {"t": "retract", "seat": "gm", "of": [1], "why": "x"},
            {"t": "roll", "seat": "s1"},
            {"t": "talk", "seat": "s1", "text": "brb"},
            {"t": "thought", "seat": "gm", "text": "hmm"},
            gm("New words."),
        ],
        start=1,
    )
    assert lines == [(6, "Vesper", "New words.", 0.0)]
    assert said([gm("x")], start=5) == []


def test_long_narration_is_cut_at_sentence_ends() -> None:
    long = " ".join(["The corridor curves out of sight after nine meters."] * 12)
    parts = [t for _, _, t, _ in said([gm(long + "\n\n" + "x" * 700)])]
    assert all(len(t) <= voice.PART_MAX for t in parts)
    assert parts[0].endswith("meters.") and len(parts) == 6
    assert "".join(parts[-3:]) == "x" * 700
    # Punctuation alone is never sent to be read.
    assert said([gm('"…" ')]) == []


def test_an_npc_keeps_the_voice_they_were_given() -> None:
    got = voice.script(
        [gm('Marcus Hale nods. "Done."'), gm('Sela Vunn sighs. She waits. "Fine."')],
        0,
        voices=Voices(),
        gm_name="Vesper",
        crew=CREW,
        npcs=NPCS,
        assigned={"marcus-hale": "kokoro-bm_lewis"},
    )
    voices = {p.who: p.voice for ln in got.lines for p in ln.parts}
    assert voices["Marcus Hale"] == "kokoro-bm_lewis"
    # Sela had none: "she" after her name puts her in the female pool.
    assert got.new_npc_voices == {"sela-vunn": voices["Sela Vunn"]}
    assert voices["Sela Vunn"] in voice.DEFAULT_POOLS["female"]


def test_a_new_npc_gets_the_least_used_voice_of_their_pool_and_never_vesper_s() -> None:
    v = Voices(
        gm=GmVoice("kokoro-af_bella"),
        pools={
            "female": ("kokoro-af_bella", "kokoro-af_sky", "kokoro-af_nova"),
            "male": ("kokoro-am_puck",),
        },
    )
    used = {"a": "kokoro-af_sky"}
    assert voice.pick_voice("b", "female", v, used) == "kokoro-af_nova"
    assert voice.pick_voice("b", "male", v, used) == "kokoro-am_puck"
    # Unknown: either pool, by least used, the same pick for the same key every time.
    first = voice.pick_voice("c", "", v, used)
    assert first in ("kokoro-af_nova", "kokoro-am_puck") and first == voice.pick_voice(
        "c", "", v, used
    )
    # A pool of only Vesper's voice still gives one.
    only = Voices(
        gm=GmVoice("kokoro-af_bella"),
        pools={"female": ("kokoro-af_bella",), "male": ("kokoro-am_puck",)},
    )
    assert voice.pick_voice("d", "female", only, {}) == "kokoro-af_bella"


def test_gender_comes_from_the_gm_or_else_the_pronouns_after_the_name() -> None:
    sela = Npc("sela-vunn", "Sela Vunn")
    rin = voice._names([], [Crew("s1", "Rin", 1)])
    assert voice.infer_gender(Npc("x", "X", "male"), []) == "male"
    assert voice.infer_gender(sela, ["Sela Vunn grins. She waves."]) == "female"
    # Only the pronoun opening the next sentence, and only when nobody else was named.
    assert voice.infer_gender(sela, ["Sela waits. Rin knows him."]) == ""
    assert voice.infer_gender(sela, ["Sela turns to Rin. He nods."], rin) == ""
    assert voice.infer_gender(sela, ["Sela waits for her cue. Then he says no"]) == "female"
    assert voice.infer_gender(sela, ["Nobody here."]) == ""


def test_a_name_word_shared_by_two_speakers_names_neither() -> None:
    npcs = [Npc("a", "Jo Vance"), Npc("b", "Mara Vance")]
    lines = said([gm('Vance shrugs. "No."'), gm('Captain Mara Vance nods. "Yes."')], npcs=npcs)
    assert lines[1][1] == "Vesper" and lines[3][1] == "Mara Vance"


def test_the_stored_row_keeps_what_passes_and_defaults_the_rest() -> None:
    assert voice.parse(None) == Voices()
    got = voice.parse(
        {
            "gm": {"voice": "kokoro-af_nicole", "pitch": -1, "speed": 0.9},
            "npc": {"female": ["kokoro-af_sky", "kokoro-af_sky"], "male": "x"},
            "characters": {"4": {"voice": "kokoro-am_adam", "speaking_pitch": 2}, "x": {}, "5": 3},
        }
    )
    # A row from before the lock: a Vesper the owner moved off the default is their pick.
    assert got.gm == GmVoice("kokoro-af_nicole", -1.0, 0.9, locked=True)
    assert got.pools["female"] == ("kokoro-af_sky",)
    assert got.pools["male"] == voice.DEFAULT_POOLS["male"]
    assert got.crew == {4: CrewVoice("kokoro-am_adam", 0.0, 2.0)}
    assert voice.parse(got.to_dict()) == got
    assert voice.parse({"gm": {"voice": "nope"}}).gm == GmVoice()
    # A character with no voice chosen still speaks, in a voice that is not Vesper's.
    assert Voices().for_character(None).voice != Voices().gm.voice
    assert (
        voice.crew_default(
            Voices(pools={"female": ("kokoro-bf_emma",), "male": ("kokoro-bf_emma",)}), 3
        )
        == "kokoro-bf_emma"
    )


@pytest.mark.parametrize(
    ("check", "value"),
    [
        (voice.check_voice, "af_heart"),
        (voice.check_voice, 3),
        (voice.check_pitch, 13),
        (voice.check_pitch, True),
        (voice.check_pitch, "1"),
        (voice.check_speed, 0.1),
        (voice.check_gm, "x"),
        (voice.check_crew, []),
        (lambda v: voice.check_pool(v, "female"), []),
        (lambda v: voice.check_pool(v, "female"), ["kokoro-af_sky"] * 17),
    ],
)
def test_bad_settings_are_refused(check: Any, value: Any) -> None:
    with pytest.raises(VoiceError):
        check(value)


def test_the_crew_and_npcs_are_read_from_the_game_and_the_roster() -> None:
    state = {
        "seats": [
            {"seat": "gm", "kind": "persona", "persona": "game_master"},
            {"seat": "s1", "kind": "owner", "character_id": 4, "sheet": {"name": "Rin Okafor"}},
            {"seat": "s2", "kind": "empty"},
            {"seat": "s3", "kind": "persona", "character_id": "7", "sheet": {"name": "Ash"}},
            "junk",
        ]
    }
    assert voice.crew_of(state) == [Crew("s1", "Rin Okafor", 4), Crew("s3", "Ash", None)]
    notes = [
        SimpleNamespace(kind="npc", body={"npc": "sela", "name": "Sela", "voice": "female"}),
        SimpleNamespace(kind="npc", body={"npc": "sela", "name": "Sela", "known": "x"}),
        SimpleNamespace(kind="npc", body={"npc": "nameless"}),
        SimpleNamespace(kind="npc", body={"name": "keyless"}),
        SimpleNamespace(kind="fact", body={"npc": "z", "name": "Z"}),
        SimpleNamespace(kind="npc", body={"npc": "t", "name": "T", "voice": "robot"}),
    ]
    assert voice.npcs_of(notes) == [Npc("sela", "Sela", "female"), Npc("t", "T", "")]


def test_a_tag_names_its_speaker_only_beside_the_verb() -> None:
    v = Voices(crew={4: CrewVoice("kokoro-am_adam", -2, 3)})
    npcs = [*NPCS, Npc("dax", "Dax")]
    # A pronoun tag looks back, never at the person named after it.
    lines = said([gm('Sela Vunn frowns. "Hold it," she says, glancing at Rin.')], voices=v)
    assert lines[1][1] == "Sela Vunn"
    lines = said([gm('Sela Vunn frowns. "Hold it," she says, turning to Dax.')], npcs=npcs)
    assert lines[1][1] == "Sela Vunn"
    # A beat after a finished line is an action, not a tag.
    lines = said([gm('Dax grins. "Rin, you owe me." Sela laughs.')], npcs=npcs)
    assert lines[1][1] == "Dax"
    # `says Sela` tags too.
    lines = said([gm('"Out," says Sela.')])
    assert lines[0][1] == "Sela Vunn"
    # Nobody before: the one who acts right after the line said it.
    lines = said([gm('"You\'re late." Sela folds her arms.')])
    assert lines[0][1] == "Sela Vunn"


def test_a_crew_member_is_not_carried_to_the_next_untagged_line() -> None:
    lines = said([gm('"Down!" Rin shouts. A shot rings out. "Too slow," comes a voice.')])
    assert [who for _, who, _, _ in lines] == ["Rin Okafor", "Vesper", "Vesper", "Vesper"]


def test_apostrophes_are_prose_not_lines() -> None:
    lines = said([gm("They wait 'til dawn by the Makers' gate. Sela says nothing.")])
    assert [who for _, who, _, _ in lines] == ["Vesper"]


def test_a_huge_line_is_bounded() -> None:
    import time

    npcs = [Npc(f"n{i}", f"Name{i} Person{i}") for i in range(50)]
    text = '"a" ' * 2000
    t0 = time.perf_counter()
    lines = said([gm(text)] * 3, npcs=npcs)
    assert time.perf_counter() - t0 < 2
    # Past QUOTES_MAX quotes Vesper reads the rest as prose; past READ_CHARS_MAX a read stops.
    assert {at for at, *_ in lines} == {0, 1}
    got = voice.script(
        [gm(text)] * 3, 0, voices=Voices(), gm_name="V", crew=[], npcs=[], assigned={}
    )
    assert got.next == 2


def test_a_pronoun_tag_with_nobody_before_is_vesper_s_and_titles_do_not_end_sentences() -> None:
    npcs = [*NPCS, Npc("dax", "Dax"), Npc("hale", "Dr. Hale")]
    lines = said([gm('"Run," he says, turning to Dax.')], npcs=npcs)
    assert lines[0][1] == "Vesper"
    assert said([gm('"Hi," said Dr. Hale.')], npcs=npcs)[0][1] == "Dr. Hale"
    assert said([gm('"Hi," Dr. Hale says.')], npcs=npcs)[0][1] == "Dr. Hale"


def test_an_npc_is_not_carried_over_a_crew_member_s_line() -> None:
    npcs = [*NPCS, Npc("dax", "Dax")]
    lines = said([gm('"Hi," Dax says. "Go," Rin says. "Now."')], npcs=npcs)
    assert [who for _, who, t, _ in lines if t in ("Hi,", "Go,", "Now.")] == [
        "Dax",
        "Rin Okafor",
        "Vesper",
    ]
    lines = said([gm('Dax nods to Rin. "Go," Rin says. "Now."')], npcs=npcs)
    assert lines[-1][1:3] == ("Vesper", "Now.")


@pytest.mark.parametrize(
    "ok",
    [
        "kokoro-bf_emma",
        "qwen3-ryan",
        "qwen3-npu-uncle_fu",
        "qwen3-clone-0b9c2d4e-1111-4222-8333-444455556666",
        "qwen3-npu-clone-0b9c2d4e-1111-4222-8333-444455556666",
    ],
)
def test_any_box_voice_can_read_at_the_table(ok: str) -> None:
    # Vesper and the crew take Qwen3 and cloned voices too (owner, 2026-12-31).
    assert voice.check_voice(ok) == ok


@pytest.mark.parametrize(
    "bad", ["qwen3-", "qwen3-clone-nope", "qwen3-Ryan", "piper-amy", "qwen3-clone-../x"]
)
def test_a_voice_that_is_no_box_voice_is_refused(bad: str) -> None:
    with pytest.raises(VoiceError):
        voice.check_voice(bad)


def test_the_npc_pools_stay_kokoro() -> None:
    with pytest.raises(VoiceError):
        voice.check_pool(["kokoro-af_bella", "qwen3-vivian"], "female")
    with pytest.raises(VoiceError):
        voice.check_voice("kokoro-af_bella\n")
