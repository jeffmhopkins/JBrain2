"""jerv's `edit_music` and `track_score` (YUE2_MUSIC_PLAN Y3): one call carries the whole change
to a YuE2 song, rendered from its score with its seed, whole or over a section or a window."""

from __future__ import annotations

import dataclasses
from typing import Any, cast

import pytest

from jbrain.agent.musicmaketools import build_music_make_handlers
from jbrain.db.session import SessionContext
from jbrain.image_gen import catalog
from jbrain.models.music import GeneratedMusic
from tests.unit.test_make_loop_tool import SOURCE, _ctx, _Repo, _track, scoped  # noqa: F401

SCORE = "X:1\nQ:1/4=88\nK:Dm\nD2 F2|\n"
LONG = "X:1\nQ:1/4=120\nM:4/4\nK:Dm\nD8|F8|A8|\n"
CHECK = {
    "lines": [
        {"section": "Verse 1", "start_ms": 5000, "end_ms": 14000},
        {"section": "Chorus", "start_ms": 15000, "end_ms": 22000},
        {"section": "Verse 2", "start_ms": 24000, "end_ms": 30000},
        {"section": "Chorus", "start_ms": 31000, "end_ms": 41000},
    ]
}


class _PrefixRepo(_Repo):
    async def get_by_prefix(self, session: object, prefix: str) -> GeneratedMusic | None:
        return next((r for k, r in self.rows.items() if k.startswith(prefix)), None)


class _Render:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
        self.calls.append(kw)
        return _track(model="yue2-3b")


@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    yue2 = catalog.get("yue2-3b")
    assert yue2 is not None
    monkeypatch.setitem(catalog._BY_ID, "yue2-3b", dataclasses.replace(yue2, probe_only=False))  # pyright: ignore[reportPrivateUsage]


class _NoBlobs:
    """No audio stored: the silence check reads nothing and stays quiet."""

    async def get(self, sha256: str) -> bytes:
        raise FileNotFoundError(sha256)


def _handlers(render: _Render, repo: _Repo) -> dict[str, Any]:
    return build_music_make_handlers(*cast(Any, (render, _NoBlobs(), repo, object())))


def _song(**over: Any) -> GeneratedMusic:
    fields: dict[str, Any] = {
        "model": "yue2-3b",
        "score_abc": SCORE,
        "lyrics": "[Verse]\nhello",
        "language": "zh",
        "lyric_check": CHECK,
        "prompt": "warm piano pop",
        "title": "Stay",
        **over,
    }
    return _track(**fields)


@pytest.mark.usefixtures("yue2_probe_only")
def test_the_edit_tools_wait_until_yue2_is_offered() -> None:
    handlers = _handlers(_Render(), _PrefixRepo({}))
    assert "edit_music" not in handlers and "track_score" not in handlers


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_a_style_change_renders_the_whole_song_from_its_score(scoped: list) -> None:  # noqa: F811
    render = _Render()
    edit = _handlers(render, _PrefixRepo({str(SOURCE): _song()}))["edit_music"]
    await edit({"music_id": str(SOURCE)[:8], "style": "warm piano pop, no drums"}, _ctx())
    kw = render.calls[0]
    assert (kw["model"], kw["prompt"], kw["score"], kw["source_id"], kw["window"]) == (
        "yue2-3b",
        "warm piano pop, no drums",
        SCORE,
        SOURCE,
        None,
    )
    song = _song()
    assert (kw["lyrics"], kw["language"], kw["seed"], kw["title"]) == (
        song.lyrics,
        "zh",
        song.seed,
        "Stay",
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_the_second_chorus_is_found_by_its_lyric_times(scoped: list) -> None:  # noqa: F811
    render = _Render()
    edit = _handlers(render, _PrefixRepo({str(SOURCE): _song()}))["edit_music"]
    await edit({"music_id": str(SOURCE), "section": "chorus", "occurrence": 2}, _ctx())
    kw = render.calls[0]
    # Nothing changed but the window: the song's own style and score.
    assert (kw["window"], kw["prompt"], kw["score"]) == ((31.0, 41.0), "warm piano pop", SCORE)


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_notes_words_and_a_window_go_in_one_call(scoped: list) -> None:  # noqa: F811
    render = _Render()
    edit = _handlers(render, _PrefixRepo({str(SOURCE): _song()}))["edit_music"]
    await edit(
        {
            "music_id": str(SOURCE),
            "score": "X:1\nK:Dm\nA2|",
            "lyrics": "[Chorus]\nnew words",
            "start": 30,
            "end": "50",
        },
        _ctx(),
    )
    kw = render.calls[0]
    assert (kw["score"], kw["lyrics"], kw["window"]) == (
        "X:1\nK:Dm\nA2|",
        "[Chorus]\nnew words",
        (30.0, 50.0),
    )


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
@pytest.mark.parametrize(
    ("rows", "args", "words"),
    [
        ({}, {}, "No track"),
        ({str(SOURCE): _track()}, {}, "has no score"),
        ({str(SOURCE): _song()}, {"start": 3}, "both `start` and `end`"),
        ({str(SOURCE): _song()}, {"section": "chorus", "start": 3, "end": 9}, "not both"),
        ({str(SOURCE): _song()}, {"section": "bridge"}, "Its sections"),
        ({str(SOURCE): _song()}, {"score": "x" * 20001}, "too long"),
        ({str(SOURCE): _song()}, {"key": "+2", "section": "chorus"}, "change the whole song"),
        ({str(SOURCE): _song()}, {"key": "F major"}, "keeps it minor"),
        ({str(SOURCE): _song()}, {"tempo": 92.5}, "whole number"),
        ({str(SOURCE): _song()}, {"longer": 4, "tempo": 90}, "can't change the key or tempo"),
        ({str(SOURCE): _song(score_abc=LONG)}, {"longer": 4}, "beat is checked"),
        ({str(SOURCE): _song(score_abc=LONG)}, {"longer": 4, "style": "x"}, "leave out `style`"),
        ({str(SOURCE): _song(timesignature="free")}, {"longer": 4}, "no bar grid"),
    ],
)
async def test_what_edit_music_cant_take_is_refused(
    scoped: list,  # noqa: F811
    rows: dict[str, GeneratedMusic],
    args: dict[str, Any],
    words: str,
) -> None:
    render = _Render()
    edit = _handlers(render, _PrefixRepo(rows))["edit_music"]
    out = await edit({"music_id": str(SOURCE), **args}, _ctx())
    assert words in out and render.calls == []


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_track_score_reads_the_score_with_its_header(scoped: list) -> None:  # noqa: F811
    read = _handlers(_Render(), _PrefixRepo({str(SOURCE): _song(), "1234abcd-0000": _track()}))[
        "track_score"
    ]
    out = await read({"music_id": str(SOURCE)[:8]}, _ctx())
    assert SCORE in out and "edit_music" in out
    assert "no score" in await read({"music_id": "1234abcd"}, _ctx())


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_a_key_and_tempo_are_done_to_the_score_and_the_whole_song_renders(
    scoped: list,  # noqa: F811
) -> None:
    render = _Render()
    edit = _handlers(render, _PrefixRepo({str(SOURCE): _song()}))["edit_music"]
    await edit({"music_id": str(SOURCE), "key": "E minor", "tempo": 96}, _ctx())
    kw = render.calls[0]
    assert kw["score"] == "X:1\nQ:1/4=96\nK:Em\nE2 G2|\n"
    assert (kw["window"], kw["extend_from"], kw["source_id"]) == (None, None, SOURCE)


@pytest.mark.asyncio
@pytest.mark.usefixtures("offered")
async def test_a_longer_song_renders_the_longer_score_and_keeps_the_old_start(
    scoped: list,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.agent import musicmaketools

    monkeypatch.setattr(musicmaketools, "YUE2_BEAT_CHECKED", True)
    render = _Render()
    edit = _handlers(render, _PrefixRepo({str(SOURCE): _song(score_abc=LONG)}))["edit_music"]
    await edit({"music_id": str(SOURCE), "longer": 2.0}, _ctx())
    kw = render.calls[0]
    # Three 2 s bars: the take carries on from the start of the last one.
    assert kw["score"] == LONG + "F8 | A8 |]\n"
    assert (kw["extend_from"], kw["window"]) == (4.0, None)
