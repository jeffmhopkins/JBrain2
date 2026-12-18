"""The song page's ask bar (YUE2_MUSIC_PLAN Y3): the owner's words become one edit plan, read
back from the model's JSON and resolved to a window before anything renders."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import music_render
from jbrain.music import edit_plan
from jbrain.music.assist import AssistError
from tests.unit.test_make_loop_tool import SOURCE, _Blobs, _Repo, _track, scoped  # noqa: F401

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")
SCORE = "X:1\nQ:1/4=88\nK:Dm\nD2 F2|\n"
CHECK = {
    "lines": [
        {"section": "Verse 1", "start_ms": 5000, "end_ms": 14000},
        {"section": "Chorus", "start_ms": 15000, "end_ms": 22000},
        {"section": "Chorus", "start_ms": 22500, "end_ms": 26000},
        {"section": "Verse 2", "start_ms": 27000, "end_ms": 30000},
        {"section": "Chorus", "start_ms": 31000, "end_ms": 41000},
    ]
}


class _Llm:
    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def converse(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        return SimpleNamespace(text=self.answers.pop(0))


def test_sections_are_listed_with_their_times() -> None:
    assert edit_plan.sections_line(CHECK) == (
        "Verse 1 5-14 s; Chorus 15-26 s; Verse 2 27-30 s; Chorus 31-41 s"
    )
    assert "not checked" in edit_plan.sections_line(None)


def test_a_plan_is_read_from_fenced_json() -> None:
    plan = edit_plan.parse_plan(
        '```json\n{"steps": ["Drop the drums"], "style": "pop, no drums", "lyrics": null}\n```'
    )
    assert (plan.steps, plan.style, plan.lyrics, plan.section) == (
        ["Drop the drums"],
        "pop, no drums",
        None,
        None,
    )


def test_a_section_wins_over_times_and_half_a_window_is_dropped() -> None:
    plan = edit_plan.parse_plan(
        json.dumps({"steps": ["x"], "section": "chorus", "occurrence": 2, "start": 3, "end": 9})
    )
    assert (plan.section, plan.occurrence, plan.start, plan.end) == ("chorus", 2, None, None)
    plan = edit_plan.parse_plan(json.dumps({"steps": ["x"], "style": "s", "start": 3}))
    assert (plan.start, plan.end) == (None, None)


@pytest.mark.parametrize("text", ["not json", '{"steps": ["nothing"]}', "[]"])
def test_an_unusable_plan_is_an_error(text: str) -> None:
    with pytest.raises(AssistError):
        edit_plan.parse_plan(text)


def test_a_refusal_is_a_plan_with_no_change() -> None:
    plan = edit_plan.parse_plan('{"steps": [], "refusal": "That is not about this song."}')
    assert plan.refusal == "That is not about this song." and plan.steps == []


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch, scoped: list) -> None:  # noqa: F811
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


def _request(rows: dict, llm: object | None) -> Any:
    state = SimpleNamespace(
        generated_music_repo=_Repo(rows), blob_store=_Blobs({}), session_maker=object(),
        llm_router=llm,
    )  # fmt: skip
    return SimpleNamespace(app=SimpleNamespace(state=state))


def _song() -> Any:
    return _track(
        model="yue2-3b", score_abc=SCORE, lyric_check=CHECK, prompt="pop", lyrics="[Chorus]\nla"
    )


async def test_the_second_chorus_comes_back_as_its_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music_render, "YUE2_BEAT_CHECKED", True)
    llm = _Llm(
        json.dumps(
            {
                "steps": ["Redo the second chorus slower"],
                "style": "pop, slower",
                "section": "chorus",
                "occurrence": 2,
            }
        )  # fmt: skip
    )
    out = await music_render.ask_music_edit(
        str(SOURCE),
        music_render.AskEditIn(text="redo the second chorus slower"),
        OWNER,
        _request({str(SOURCE): _song()}, llm),
    )
    assert (out.window_start_s, out.window_end_s, out.prompt, out.score, out.lyrics) == (
        31.0,
        41.0,
        "pop, slower",
        SCORE,
        "[Chorus]\nla",
    )
    # The model is shown the song as it is: its sections with times and its score.
    system = llm.calls[0]["system"]
    assert "Chorus 31-41 s" in system and SCORE.strip() in system


async def test_a_window_is_refused_in_the_plan_until_the_beat_is_checked() -> None:
    llm = _Llm(json.dumps({"steps": ["Redo the chorus"], "section": "chorus"}))
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="redo the chorus"), OWNER,
        _request({str(SOURCE): _song()}, llm),
    )  # fmt: skip
    assert out.refusal is not None and "beat is checked" in out.refusal


@pytest.mark.parametrize(
    ("rows", "llm", "status"),
    [
        ({}, _Llm(), 404),
        ({str(SOURCE): _track()}, _Llm(), 400),
        ({str(SOURCE): _song()}, None, 503),
        ({str(SOURCE): _song()}, _Llm('{"steps":["x"],"section":"bridge"}'), 400),
        ({str(SOURCE): _song()}, _Llm("nope", "still nope"), 502),
    ],
)
async def test_what_the_ask_bar_cant_plan_says_so(
    rows: dict, llm: object, status: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A missing section is a 400 once windows are allowed; before, the plan refuses any window.
    monkeypatch.setattr(music_render, "YUE2_BEAT_CHECKED", True)
    with pytest.raises(HTTPException) as exc:
        await music_render.ask_music_edit(
            str(SOURCE), music_render.AskEditIn(text="x"), OWNER, _request(rows, llm)
        )
    assert exc.value.status_code == status


def test_a_plan_reads_a_key_a_tempo_and_bars_to_add() -> None:
    plan = edit_plan.parse_plan('{"steps": ["Up a tone"], "key": "+2", "tempo": "96.4"}')
    assert (plan.key, plan.tempo, plan.longer, plan.reshapes) == ("+2", 96, None, True)
    assert edit_plan.parse_plan('{"steps": ["x"], "longer": 8}').longer == 8


async def test_a_key_change_is_done_to_the_score_in_code() -> None:
    llm = _Llm(json.dumps({"steps": ["Raise it a tone"], "key": "E minor"}))
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="up a tone"), OWNER,
        _request({str(SOURCE): _song()}, llm),
    )  # fmt: skip
    assert out.refusal is None and out.extend_from_s is None
    assert out.score == "X:1\nQ:1/4=88\nK:Em\nE2 G2|\n"
    # The code's step says what the score now does; the model's adds nothing past it.
    assert out.steps == ["Move it up 2 semitones, from D minor to E minor"]
    system = llm.calls[0]["system"]
    assert "120 BPM, D minor" in system


async def test_a_reshape_with_another_change_keeps_the_models_steps_too() -> None:
    llm = _Llm(json.dumps({"steps": ["Acoustic"], "style": "acoustic", "tempo": 100}))
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="acoustic and faster"), OWNER,
        _request({str(SOURCE): _song()}, llm),
    )  # fmt: skip
    assert out.steps == ["Acoustic", "Play it at 100 BPM instead of 88"]
    assert (out.prompt, out.score) == ("acoustic", "X:1\nQ:1/4=100\nK:Dm\nD2 F2|\n")


LONG = "X:1\nQ:1/4=120\nM:4/4\nK:Dm\nD8|F8|A8|\n"


@pytest.mark.parametrize(("beat", "words"), [(False, "beat is checked"), (True, None)])
async def test_a_longer_song_is_planned_from_the_old_end(
    monkeypatch: pytest.MonkeyPatch, beat: bool, words: str | None
) -> None:
    monkeypatch.setattr(music_render, "YUE2_BEAT_CHECKED", beat)
    llm = _Llm(json.dumps({"steps": ["Add 4 bars"], "longer": 4}))
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="make it longer"), OWNER,
        _request({str(SOURCE): _track(model="yue2-3b", score_abc=LONG)}, llm),
    )  # fmt: skip
    # Three 2 s bars: the take carries on from the start of the last one.
    assert out.extend_from_s == 4.0
    assert (out.refusal is None) if words is None else (words in (out.refusal or ""))


async def test_a_reshape_of_just_one_part_is_refused_in_the_plan() -> None:
    llm = _Llm(json.dumps({"steps": ["x"], "key": "+2", "section": "chorus"}))
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="the chorus up a tone"), OWNER,
        _request({str(SOURCE): _song()}, llm),
    )  # fmt: skip
    assert out.refusal is not None and "whole song" in out.refusal


async def test_the_song_page_reshapes_with_no_model() -> None:
    out = await music_render.reshape_music(
        str(SOURCE), music_render.ReshapeIn(key="-2", tempo=80), OWNER,
        _request({str(SOURCE): _song()}, None),
    )  # fmt: skip
    assert out.score == "X:1\nQ:1/4=80\nK:Cm\nC2 E2|\n"
    assert (out.prompt, out.lyrics, out.refusal, out.window_start_s) == (
        "pop",
        "[Chorus]\nla",
        None,
        None,
    )


@pytest.mark.parametrize(
    ("rows", "body", "status"),
    [
        ({}, {"key": "+1"}, 404),
        ({str(SOURCE): _track()}, {"key": "+1"}, 400),
        ({str(SOURCE): "song"}, {}, 400),
        ({str(SOURCE): "song"}, {"key": "C major"}, 400),
    ],
)
async def test_what_the_song_page_cant_reshape_says_so(rows: dict, body: dict, status: int) -> None:
    rows = {k: _song() if v == "song" else v for k, v in rows.items()}
    with pytest.raises(HTTPException) as exc:
        await music_render.reshape_music(
            str(SOURCE), music_render.ReshapeIn(**body), OWNER, _request(rows, None)
        )
    assert exc.value.status_code == status


@pytest.mark.parametrize(
    ("answer", "refusal", "score"),
    [
        # The tempo the song already has, beside a style change: the style still stands.
        ({"steps": ["Acoustic"], "style": "acoustic", "tempo": 88}, None, SCORE),
        # Alone, it is said as the plan's refusal, not a failed request.
        ({"steps": ["Same"], "tempo": 88}, "nothing to change", SCORE),
        ({"steps": ["Major"], "key": "F major"}, "keeps it minor", SCORE),
        ({"steps": ["Longer, louder"], "longer": 4, "style": "loud"}, "sound or words", SCORE),
    ],
)
async def test_a_reshape_the_song_cant_take_is_a_refusal_in_the_plan(
    answer: dict, refusal: str | None, score: str
) -> None:
    out = await music_render.ask_music_edit(
        str(SOURCE), music_render.AskEditIn(text="x"), OWNER,
        _request({str(SOURCE): _song()}, _Llm(json.dumps(answer))),
    )  # fmt: skip
    assert (refusal is None) == (out.refusal is None)
    assert refusal is None or refusal in (out.refusal or "")
    assert out.score == score


def test_a_model_writing_zero_means_no_change() -> None:
    plan = edit_plan.parse_plan('{"steps": ["x"], "style": "s", "tempo": 0, "longer": "0"}')
    assert (plan.tempo, plan.longer, plan.reshapes) == (None, None, False)
