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
