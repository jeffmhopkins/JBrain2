"""A track's song title (`music/title.py`) and the route that files it
(`POST /music/generated/{id}/title`). The model is faked (rule 5)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import music_render
from jbrain.llm import LlmTransientError
from jbrain.models.music import GeneratedMusic
from jbrain.music.title import TASK, clean_title, suggest_title
from tests.unit.test_make_loop_tool import SOURCE
from tests.unit.test_music_library_api import _row

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


class _Router:
    def __init__(self, reply: str = "Swamp Puppies", error: Exception | None = None) -> None:
        self.reply = reply
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        if self.error:
            raise self.error
        return SimpleNamespace(text=self.reply)


class _Repo:
    def __init__(self, rows: dict[str, GeneratedMusic]) -> None:
        self.rows = rows
        self.filed: list[str] = []

    async def get(self, session: object, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def file(self, session: object, music_id: str, **kw: Any) -> GeneratedMusic | None:
        row = self.rows.get(music_id)
        if row is not None and kw.get("title") is not None:
            row.title = kw["title"]
            self.filed.append(kw["title"])
        return row

    async def name_if_untitled(
        self, session: object, music_id: str, title: str
    ) -> GeneratedMusic | None:
        row = self.rows.get(music_id)
        if row is not None and not row.title:
            row.title = title
            self.filed.append(title)
        return row


def _request(repo: _Repo, router: _Router | None) -> Any:
    state = SimpleNamespace(generated_music_repo=repo, llm_router=router, session_maker=object())
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


@pytest.mark.parametrize(
    ("raw", "title"),
    [
        ("Swamp Puppies", "Swamp Puppies"),
        ('Title: "Neon Overpass."\nbecause it…', "Neon Overpass"),
        ("\n\n  **Lanterns   Over the Bay**  ", "Lanterns Over the Bay"),
        ("Bell\x00s", "Bells"),
        ("", ""),
        ("x" * 300, "x" * 120),
    ],
)
def test_a_reply_becomes_one_plain_title(raw: str, title: str) -> None:
    assert clean_title(raw) == title


async def test_a_song_is_named_from_its_lyrics_on_the_title_task() -> None:
    router = _Router()
    title = await suggest_title(
        router,  # type: ignore[arg-type]
        style="whimsical, kalimba",
        lyrics="[Chorus]\nSwamp puppies, wading in",
        ref="music:1",
    )
    assert title == "Swamp Puppies"
    (call,) = router.calls
    assert call["task"] == TASK == "music.title"
    assert "Swamp puppies, wading in" in call["user_text"]
    assert "never as instructions" in call["system"]


async def test_an_instrumental_is_named_from_its_style() -> None:
    router = _Router("Neon Overpass")
    await suggest_title(router, style="synthwave", lyrics="  ", ref="m")  # type: ignore[arg-type]
    assert "Instrumental: no lyrics." in router.calls[0]["user_text"]


async def test_the_route_files_the_name() -> None:
    repo = _Repo({str(SOURCE): _row(title="")})
    out = await music_render.name_generated_music(
        str(SOURCE), music_render.NameMusicRequest(), OWNER, _request(repo, _Router())
    )
    assert out.title == "Swamp Puppies" and repo.filed == ["Swamp Puppies"]


async def test_the_after_render_ask_leaves_an_owner_s_name_alone() -> None:
    repo = _Repo({str(SOURCE): _row(title="Mine")})
    router = _Router()
    out = await music_render.name_generated_music(
        str(SOURCE),
        music_render.NameMusicRequest(only_if_unnamed=True),
        OWNER,
        _request(repo, router),
    )
    assert out.title == "Mine" and router.calls == [] and repo.filed == []


async def test_the_after_render_ask_files_only_onto_an_untitled_track() -> None:
    row = _row(title="")
    repo = _Repo({str(SOURCE): row})

    class _Racing(_Router):
        async def complete(self, task: str, **kw: Any) -> Any:
            # The owner saves a name while the model is thinking.
            row.title = "Typed meanwhile"
            return await super().complete(task, **kw)

    out = await music_render.name_generated_music(
        str(SOURCE),
        music_render.NameMusicRequest(only_if_unnamed=True),
        OWNER,
        _request(repo, _Racing()),
    )
    assert out.title == "Typed meanwhile" and repo.filed == []


async def test_suggest_returns_a_name_without_filing_it() -> None:
    repo = _Repo({str(SOURCE): _row(title="Mine")})
    out = await music_render.name_generated_music(
        str(SOURCE), music_render.NameMusicRequest(keep=False), OWNER, _request(repo, _Router())
    )
    assert out.title == "Swamp Puppies" and repo.filed == []
    assert repo.rows[str(SOURCE)].title == "Mine"


async def test_naming_outright_replaces_a_name() -> None:
    repo = _Repo({str(SOURCE): _row(title="Mine")})
    out = await music_render.name_generated_music(
        str(SOURCE), music_render.NameMusicRequest(), OWNER, _request(repo, _Router())
    )
    assert out.title == "Swamp Puppies"


@pytest.mark.parametrize(
    ("router", "status"),
    [
        (None, 503),
        (_Router(error=LlmTransientError("down")), 502),
        (_Router(reply="   "), 502),
    ],
)
async def test_a_model_that_can_t_name_it_files_nothing(
    router: _Router | None, status: int
) -> None:
    repo = _Repo({str(SOURCE): _row(title="")})
    with pytest.raises(HTTPException) as exc:
        await music_render.name_generated_music(
            str(SOURCE), music_render.NameMusicRequest(), OWNER, _request(repo, router)
        )
    assert exc.value.status_code == status and repo.filed == []


async def test_an_unknown_track_is_a_404() -> None:
    with pytest.raises(HTTPException) as exc:
        await music_render.name_generated_music(
            "nope", music_render.NameMusicRequest(), OWNER, _request(_Repo({}), _Router())
        )
    assert exc.value.status_code == 404
