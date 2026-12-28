"""The video card's Cast button (`POST /api/cast/video`) against a fake cast service: owner-only,
a finished render's own file goes to `play_clip` (never its bytes), its poster is the record's
picture, and a render that isn't the owner's, isn't done or can't be made into a clip is
refused with a reason. The clip itself is test_cast_clip's, the record test_cast_notice_pg's."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent import casttools
from jbrain.api import cast_notices
from jbrain.auth import service as auth_service
from jbrain.cast.service import CastRefused, CastView, TvOutcome
from jbrain.config import Settings
from jbrain.main import create_app
from jbrain.storage import FsBlobStore
from tests.unit.fakes import FakeAuthRepo

BIG = "tv-big"
READY = uuid.UUID("11111111-0000-4000-8000-000000000001")
RENDERING = uuid.UUID("11111111-0000-4000-8000-000000000002")


@dataclass
class FakeCasts:
    plays: list[dict[str, Any]] = field(default_factory=list)
    refuse: str | None = None

    async def play(self, **kw: Any) -> CastView:
        if self.refuse:
            raise CastRefused(self.refuse, status=422)
        clip = kw["clip"]
        self.plays.append({**kw, "clip": clip.read_bytes() if isinstance(clip, Path) else clip})
        tvs = [TvOutcome(tv, "Big TV", "shown", "", "c1") for tv in kw["tv_ids"]]
        return CastView("n1", kw["sender"], kw["title"], "", 60, datetime.now(UTC), None, tvs)


class FakeVideos:
    def __init__(self, rows: dict[uuid.UUID, Any]) -> None:
        self.rows = rows

    async def get(self, _session: object, video_id: str) -> Any:
        return self.rows.get(uuid.UUID(video_id))


@dataclass
class Rig:
    client: TestClient
    casts: FakeCasts
    made: list[Any]
    videos: FakeVideos


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Rig]:
    blobs = FsBlobStore(tmp_path)
    film = asyncio.run(blobs.put(b"\x00\x00\x00\x18ftypisom the render"))
    poster = asyncio.run(blobs.put(b"poster jpeg"))
    rows = {
        READY: SimpleNamespace(
            status="ready", blob_sha256=film, poster_sha256=poster, title="Your First Game"
        ),
        RENDERING: SimpleNamespace(
            status="rendering", blob_sha256=None, poster_sha256=None, title="Later"
        ),
    }
    made: list[Any] = []

    async def video(source: Any, root: Path) -> Any:
        made.append(source)
        out = root / "out.mp4"
        out.write_bytes(b"clip of " + source.read_bytes())
        return casttools.K.FileClip(out, 410.0)

    @asynccontextmanager
    async def no_rls(_maker: object, _ctx: object) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(casttools.K, "video", video)
    monkeypatch.setattr(cast_notices, "scoped_session", no_rls)
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/n")
    )
    with TestClient(app) as client:
        app.state.auth_repo = FakeAuthRepo()
        key = asyncio.run(auth_service.rotate_owner_key(app.state.auth_repo))
        client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        casts = FakeCasts()
        app.state.cast_notices = casts
        app.state.blob_store = blobs
        videos = FakeVideos(rows)
        app.state.generated_video_repo = videos
        yield Rig(client, casts, made, videos)


def test_a_render_is_cast_from_its_own_file_with_its_poster(rig: Rig) -> None:
    r = rig.client.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
    assert r.status_code == 200, r.text
    assert r.json()["tvs"][0]["outcome"] == "shown"
    (source,) = rig.made
    assert isinstance(source, Path)  # the stored file, never its bytes
    (play,) = rig.casts.plays
    assert play["sender"] == "owner" and play["title"] == "Your First Game"
    assert play["poster"] == b"poster jpeg" and play["tv_ids"] == [BIG]
    assert play["clip"] == b"clip of \x00\x00\x00\x18ftypisom the render"
    assert play["clip_seconds"] == 410.0


@pytest.mark.parametrize(
    ("video_id", "code", "reason"),
    [
        (str(uuid.UUID(int=7)), 404, "not_found"),
        (str(RENDERING), 409, "not_ready"),
    ],
)
def test_a_render_not_there_or_not_done_is_refused(
    rig: Rig, video_id: str, code: int, reason: str
) -> None:
    r = rig.client.post("/api/cast/video", json={"video_id": video_id, "tv_ids": [BIG]})
    assert (r.status_code, r.json()["detail"]["reason"]) == (code, reason)
    assert rig.casts.plays == []


def test_a_file_the_clip_cant_be_made_from_says_so(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(source: Any, root: Path) -> Any:
        raise casttools.K.ClipError("moov atom not found")

    monkeypatch.setattr(casttools.K, "video", broken)
    r = rig.client.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
    assert (r.status_code, r.json()["detail"]["reason"]) == (422, "bad_video")


def test_a_render_over_what_a_tv_takes_says_so_before_any_work(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cast_notices, "VIDEO_MAX_BYTES", 4)
    r = rig.client.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
    assert (r.status_code, r.json()["detail"]["reason"]) == (422, "too_big")
    assert rig.made == [] and rig.casts.plays == []


def test_a_blank_title_casts_under_a_plain_one(rig: Rig) -> None:
    rig.videos.rows[READY].title = "   "
    r = rig.client.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
    assert r.status_code == 200 and rig.casts.plays[0]["title"] == "A video"


def test_the_cast_services_refusal_is_passed_on(rig: Rig) -> None:
    rig.casts.refuse = "no_tvs"
    r = rig.client.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
    assert (r.status_code, r.json()["detail"]["reason"]) == (422, "no_tvs")


def test_casting_a_video_needs_the_owner() -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/n")
    )
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        r = anon.post("/api/cast/video", json={"video_id": str(READY), "tv_ids": [BIG]})
        assert r.status_code == 401
