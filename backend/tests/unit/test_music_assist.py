"""The Music launcher's writing help: ACE-Step's guide in the prompts, Random's starting
points, Expand built on the owner's words, and the route's refusals. The model is faked."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import music_assist
from jbrain.llm.errors import LlmError
from jbrain.music import assist

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


class _Llm:
    def __init__(self, *answers: str | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def converse(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer)


def _request(llm: object | None) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(llm_router=llm)))


async def test_random_style_draws_starting_points_and_follows_the_guide() -> None:
    llm = _Llm("dream pop, airy, breathy female vocal, glassy synth pads")
    text = await assist.draft_style(llm, idea="", lyrics="[Verse]\nhello", rng=random.Random(7))
    assert text.startswith("dream pop")
    call = llm.calls[0]
    # The agent's own model, thinking off, on the workshop slot.
    assert call["task"] == "agent.turn" and call["effort_override"] == "none"
    assert "Starting points" in call["system"]
    assert "Never put tempo, BPM, key or time signature" in call["system"]
    assert "name the voice" in call["system"]
    assert call["messages"][0].text == "Write the style caption."


async def test_an_instrumental_style_names_no_voice() -> None:
    llm = _Llm("dark ambient, drones")
    await assist.draft_style(llm, idea="", lyrics="")
    assert "name no voice" in llm.calls[0]["system"]


async def test_expand_builds_on_the_owners_words_without_random_points() -> None:
    llm = _Llm('"Creepy goth, surreal, breathy female vocal, pipe organ"')
    text = await assist.draft_style(llm, idea="Creepy goth female vocals", lyrics="x")
    # Quotes the model wrapped it in are dropped.
    assert text == "Creepy goth, surreal, breathy female vocal, pipe organ"
    assert "Starting points" not in llm.calls[0]["system"]
    assert "My idea:\nCreepy goth female vocals" in llm.calls[0]["messages"][0].text


async def test_lyrics_carry_the_style_language_and_length() -> None:
    llm = _Llm("```\n[Verse 1]\nLittle robot\n```")
    text = await assist.draft_lyrics(
        llm,
        idea="",
        style="children's song, ukulele",
        language="ja",
        duration_s=60,
        bpm=120,
        beats=4,
        rng=random.Random(1),
    )
    assert text == "[Verse 1]\nLittle robot"
    system = llm.calls[0]["system"]
    assert "children's song, ukulele" in system and '"ja"' in system
    assert "60 seconds" in system and "A starting point" in system
    assert "[Intro] short" in system


def test_the_length_reckoning_matches_the_screens() -> None:
    assert "about 24 sung lines" in assist.sung_lines(120, 120, 4)
    assert "about 4 sung lines" in assist.sung_lines(10, 60, 4)
    assert "full song" in assist.sung_lines(None, None, 4)
    # An 8 min track asks for a song that long, not a 4 min one.
    assert "about 84 sung lines" in assist.sung_lines(480, 90, 4)


async def test_an_empty_answer_is_asked_again_then_refused() -> None:
    llm = _Llm("", "  ")
    with pytest.raises(assist.AssistError):
        await assist.draft_style(llm, idea="x", lyrics="")
    assert len(llm.calls) == 2


def test_an_overlong_answer_is_cut_at_a_line() -> None:
    assert assist._clean("one\ntwo\nthree", 9) == "one\ntwo"


async def test_the_route_drafts_lyrics_from_the_form() -> None:
    llm = _Llm("[Chorus]\nBeep boop")
    body = music_assist.AssistIn(
        field="lyrics", mode="expand", style="folk", lyrics="beep boop", timesignature="6"
    )
    out = await music_assist.assist_music(body, OWNER, _request(llm))
    assert out.text == "[Chorus]\nBeep boop"
    assert "My idea:\nbeep boop" in llm.calls[0]["messages"][0].text


async def test_edit_revises_the_owners_text_by_their_direction() -> None:
    llm = _Llm("[Verse]\nLittle robot, rusty and old")
    body = music_assist.AssistIn(
        field="lyrics", mode="edit", lyrics="[Verse]\nLittle robot", change="make it sadder"
    )
    await music_assist.assist_music(body, OWNER, _request(llm))
    ask = llm.calls[0]["messages"][0].text
    assert "The change:\nmake it sadder" in ask and "My lyrics:\n[Verse]\nLittle robot" in ask
    assert "keep everything the change doesn't touch" in ask


@pytest.mark.parametrize(
    ("llm", "body", "status"),
    [
        (None, {"field": "style", "mode": "random"}, 503),
        (_Llm(), {"field": "lyrics", "mode": "expand", "lyrics": "  "}, 400),
        (_Llm(), {"field": "style", "mode": "edit", "style": "folk", "change": " "}, 400),
        (_Llm(), {"field": "style", "mode": "edit", "change": "sadder"}, 400),
        (_Llm("", ""), {"field": "style", "mode": "random"}, 502),
        (_Llm(LlmError("down")), {"field": "style", "mode": "random"}, 503),
    ],
)
async def test_the_route_refuses_cleanly(llm: object, body: dict, status: int) -> None:
    with pytest.raises(HTTPException) as exc:
        await music_assist.assist_music(music_assist.AssistIn(**body), OWNER, _request(llm))
    assert exc.value.status_code == status


@pytest.mark.parametrize(
    ("text", "frame"),
    [
        ('{"bpm": 92, "key": "D minor"}', (92, "D minor")),
        ('Sure! {"bpm": 250, "key": "f# Minor"}', (200, "F# minor")),
        ("Tempo 70 BPM, key of Bb major.", (70, "Bb major")),
        ('{"bpm": 120.4, "key": "Am"}', (120, "A minor")),
        ('{"bpm": 30, "key": "E♭ maj"}', (40, "Eb major")),
        ('{"bpm": "92", "key": "G-minor"}', (92, "G minor")),
        ('{"bpm": 100, "key": "E flat major"}', (100, "Eb major")),
        ('{"bpm": 100, "key": "F sharp minor"}', (100, "F# minor")),
    ],
)
def test_a_frame_is_read_leniently_and_kept_in_range(text: str, frame: tuple) -> None:
    assert assist.parse_frame(text) == frame


@pytest.mark.parametrize(
    "text",
    [
        "no idea",
        '{"bpm": 90}',
        '{"key": "C major"}',
        # Prose that only looks like a key, or a number inside a longer one.
        "Go for 128 bpm, a minimal techno feel",
        '{"bpm": 100, "key": "D dorian"} for a mind-bending feel, A minor',
        "In 2024 style, C major",
        '{"bpm": true, "key": "C major"}',
        '{"bpm": NaN, "key": "C major"}',
        '{"bpm": ' + "9" * 400 + ', "key": "C major"}',
    ],
)
def test_a_frame_without_both_is_refused(text: str) -> None:
    with pytest.raises(assist.AssistError):
        assist.parse_frame(text)


async def test_the_frame_route_reads_style_and_lyrics() -> None:
    llm = _Llm("nope", '{"bpm": 66, "key": "E minor"}')
    body = music_assist.FrameIn(style="goth, female vocal", lyrics="[Verse]\nwho")
    out = await music_assist.suggest_music_frame(body, OWNER, _request(llm))
    assert (out.bpm, out.keyscale) == (66, "E minor")
    system = llm.calls[0]["system"]
    assert "goth, female vocal" in system and "[Verse]\nwho" in system
    assert len(llm.calls) == 2


@pytest.mark.parametrize(
    ("llm", "body", "status"),
    [
        (None, {"style": "folk"}, 503),
        (_Llm(), {"style": " ", "lyrics": ""}, 400),
        (_Llm("x", "y"), {"style": "folk"}, 502),
        (_Llm(LlmError("down")), {"style": "folk"}, 503),
    ],
)
async def test_the_frame_route_refuses_cleanly(llm: object, body: dict, status: int) -> None:
    with pytest.raises(HTTPException) as exc:
        await music_assist.suggest_music_frame(music_assist.FrameIn(**body), OWNER, _request(llm))
    assert exc.value.status_code == status
