"""The Music screen's Make loop (`POST /music/generated/{id}/loop`): the same cut and row as
jerv's make_loop through `music.loop_store`, with the route's refusals as clean statuses."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from jbrain.api import music_render
from jbrain.models.music import GeneratedMusic
from jbrain.music import loop as looper
from tests.unit.test_make_loop_tool import SOURCE, _Blobs, _Repo, _track, _wav, scoped  # noqa: F401

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


class _DatedRepo(_Repo):
    async def insert(self, session: object, **kw: Any) -> GeneratedMusic:
        row = await super().insert(session, **kw)
        row.created_at = datetime(2026, 12, 14, tzinfo=UTC)
        return row


def _request(repo: _Repo, blobs: _Blobs) -> Any:
    state = SimpleNamespace(generated_music_repo=repo, blob_store=blobs, session_maker=object())
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.fixture(autouse=True)
def _scoped_route(monkeypatch: pytest.MonkeyPatch, scoped: list) -> None:  # noqa: F811
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _s(_maker: object, _ctx: object):
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", _s)


async def test_a_track_becomes_a_stored_flac_loop() -> None:
    repo = _DatedRepo({str(SOURCE): _track()})
    blobs = _Blobs({"sha-src": _wav(30.0)})
    out = await music_render.make_music_loop(
        str(SOURCE), music_render.MakeLoopRequest(bars=4), OWNER, _request(repo, blobs)
    )
    assert out.track.loop_bars == 4 and out.track.media_type == looper.LOOP_MEDIA_TYPE
    assert out.seam_ok is True
    assert repo.inserted is not None and repo.inserted["source_id"] == SOURCE
    assert blobs.store["sha-loop"][:4] == b"fLaC"


async def test_longest_loops_the_most_whole_phrases_the_track_holds() -> None:
    repo = _DatedRepo({str(SOURCE): _track()})
    blobs = _Blobs({"sha-src": _wav(30.0)})
    out = await music_render.make_music_loop(
        str(SOURCE), music_render.MakeLoopRequest(bars=None), OWNER, _request(repo, blobs)
    )
    bars = out.track.loop_bars
    assert bars is not None and bars >= 8 and bars % 4 == 0
    # Four bars more, the next whole phrase, is past what the track holds.
    with pytest.raises(HTTPException, match="holds at most"):
        await music_render.make_music_loop(
            str(SOURCE),
            music_render.MakeLoopRequest(bars=bars + 4),
            OWNER,
            _request(_DatedRepo({str(SOURCE): _track()}), _Blobs({"sha-src": _wav(30.0)})),
        )


@pytest.mark.parametrize("bars", [0, 257])
def test_a_bar_count_out_of_range_is_refused(bars: int) -> None:
    with pytest.raises(ValidationError):
        music_render.MakeLoopRequest(bars=bars)


@pytest.mark.parametrize(
    ("rows", "store", "bars", "status", "words"),
    [
        ({}, {}, 4, 404, "track not found"),
        ({str(SOURCE): _track(loop_bars=8)}, {}, 4, 400, "already a seamless loop"),
        ({str(SOURCE): _track(model="yue2-3b")}, {}, 4, 400, "can't be looped yet"),
        ({str(SOURCE): _track()}, {}, 4, 404, "audio is missing"),
        ({str(SOURCE): _track()}, {"sha-src": _wav(30.0)}, 64, 400, "holds at most"),
    ],
)
async def test_refusals_are_clean(
    rows: dict, store: dict, bars: int, status: int, words: str
) -> None:
    request = _request(_DatedRepo(rows), _Blobs(store))
    with pytest.raises(HTTPException) as exc:
        await music_render.make_music_loop(
            str(SOURCE), music_render.MakeLoopRequest(bars=bars), OWNER, request
        )
    assert exc.value.status_code == status and words in str(exc.value.detail)
