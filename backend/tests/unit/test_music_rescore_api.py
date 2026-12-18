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
    request, render = _request(_Repo({str(SOURCE): _track(model="yue2-3b", duration_s=120.0)}))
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
        (
            {"source_id": str(SOURCE), "window_start_s": 30, "window_end_s": 40},
            "past the song's end",
        ),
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


def test_a_window_that_isnt_a_number_is_refused_by_the_shape() -> None:
    from pydantic import ValidationError

    for bad in (float("inf"), float("nan"), 1e9):
        with pytest.raises(ValidationError):
            _body(window_start_s=0, window_end_s=bad)


class _Sketcher:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.kw: dict[str, Any] = {}

    async def render_gufo_music(self, **kw: Any) -> tuple[Any, None, None]:
        self.kw = kw
        if self.fail is not None:
            raise self.fail
        score = "X:1\nM:3/4\nQ:1/4=96\nK:Am\nA2 c2 e2|"
        return SimpleNamespace(score=score, seed=777), None, None


def _sketch_request(sketcher: _Sketcher) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(image_render=sketcher)))


async def _finished(request: Any, job_id: str) -> music_render.SketchJobOut:
    import asyncio

    for _ in range(50):
        out = await music_render.get_music_sketch(job_id, OWNER, request)
        if out.state != "running":
            return out
        await asyncio.sleep(0.01)
    raise AssertionError("the sketch never finished")


async def test_a_sketch_runs_as_a_job_and_reads_its_header() -> None:
    sketcher = _Sketcher()
    request = _sketch_request(sketcher)
    body = music_render.SketchRequest(prompt="warm pop", lyrics="[verse]\nla", seed=5)
    started = await music_render.start_music_sketch(body, OWNER, request)
    out = await _finished(request, started.id)
    assert out.state == "done" and out.sketch is not None
    assert (out.sketch.seed, out.sketch.bpm, out.sketch.keyscale) == (777, 96, "A minor")
    assert sketcher.kw["plan_only"] is True
    assert (sketcher.kw["prompt"], sketcher.kw["seed"]) == ("warm pop", 5)


async def test_a_failed_sketch_says_why() -> None:
    request = _sketch_request(_Sketcher(RenderValidationError("YuE2 isn't on this box.")))
    started = await music_render.start_music_sketch(
        music_render.SketchRequest(prompt="p"), OWNER, request
    )
    out = await _finished(request, started.id)
    assert (out.state, out.error_status, out.error) == ("failed", 400, "YuE2 isn't on this box.")


async def test_an_unknown_sketch_is_a_404_and_a_full_table_a_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException

    from jbrain.music.jobs import JobLimitError

    request = _sketch_request(_Sketcher())
    with pytest.raises(HTTPException) as gone:
        await music_render.get_music_sketch("nope", OWNER, request)
    assert gone.value.status_code == 404

    def _full(_self: object, _run: object) -> None:
        raise JobLimitError("too many")

    monkeypatch.setattr(music_render.RenderJobs, "start", _full)
    with pytest.raises(HTTPException) as busy:
        await music_render.start_music_sketch(
            music_render.SketchRequest(prompt="p"), OWNER, request
        )
    assert busy.value.status_code == 429


async def test_where_a_longer_song_starts_reaches_the_render(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(music_render, "start_lyric_check", lambda *_a: None)
    request, render = _request(_Repo({str(SOURCE): _track(model="yue2-3b", duration_s=120.0)}))
    body = _body(score="X:1\n", source_id=str(SOURCE), extend_from_s=96)
    await music_render._render_one(body, OWNER, request, None)
    assert (render.kw["extend_from"], render.kw["window"]) == (96.0, None)


@pytest.mark.parametrize(
    ("kw", "words"),
    [
        ({"extend_from_s": 10}, "Only a stored song"),
        ({"source_id": str(SOURCE), "extend_from_s": 30}, "past the song's end"),
    ],
)
async def test_a_longer_song_from_nowhere_is_refused(kw: dict[str, Any], words: str) -> None:
    request, render = _request(_Repo({str(SOURCE): _track(model="yue2-3b")}))
    with pytest.raises(RenderValidationError, match=words):
        await music_render._render_one(_body(**kw), OWNER, request, None)
    assert render.kw == {}
