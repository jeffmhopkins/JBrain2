"""A render from an edited score (YUE2_MUSIC_PLAN Y3): the API finds the source under the
owner's scope and checks the window before any render is spent."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.api import music_render
from jbrain.image_gen.render import RenderValidationError
from tests.unit.test_make_loop_tool import SOURCE, _Blobs, _Repo, _track, scoped  # noqa: F401

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch, scoped: list) -> None:  # noqa: F811
    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


class _Render:
    def __init__(self) -> None:
        self.kw: dict[str, Any] = {}

    async def music(self, _ctx: object, **kw: Any) -> object:
        self.kw = kw
        return _track()


def _request(repo: _Repo) -> tuple[Any, _Render]:
    render = _Render()
    state = SimpleNamespace(
        generated_music_repo=repo,
        blob_store=_Blobs({}),
        session_maker=object(),
        image_render=render,
    )
    return SimpleNamespace(app=SimpleNamespace(state=state)), render


def _body(**kw: Any) -> music_render.GenerateMusicRequest:
    return music_render.GenerateMusicRequest(prompt="p", duration_s=None, model="yue2-3b", **kw)


async def test_the_score_source_and_window_reach_the_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music_render, "start_lyric_check", lambda *_a: None)
    request, render = _request(_Repo({str(SOURCE): _track(model="yue2-3b")}))
    body = _body(score="X:1\n", source_id=str(SOURCE), window_start_s=30, window_end_s=50)
    await music_render._render_one(body, OWNER, request, None)
    assert (render.kw["score"], render.kw["source_id"], render.kw["window"]) == (
        "X:1\n",
        SOURCE,
        (30.0, 50.0),
    )


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({"source_id": "0" * 8, "score": "X:1\n"}, "is gone"),
        ({"window_start_s": 30}, "both its start and its end"),
        ({"window_start_s": 30, "window_end_s": 50}, "name it"),
    ],
)
async def test_a_bad_lineage_is_refused_before_any_render(kw: dict[str, Any], words: str) -> None:
    request, render = _request(_Repo({str(SOURCE): _track(model="yue2-3b")}))
    with pytest.raises(RenderValidationError, match=words):
        await music_render._render_one(_body(**kw), OWNER, request, None)
    assert render.kw == {}


def test_an_oversized_score_is_refused_by_the_shape() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _body(score="x" * (music_render.SCORE_MAX + 1))
