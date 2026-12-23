"""The Music launcher's API and the `generated_music` table against real Postgres, with
FakeImageGen (no ComfyUI, no network). The mandatory RLS isolation test for the new table: the
owner round-trips a row, a non-owner principal sees none and cannot insert, and the rows are
immutable. Then the routes end to end: generate stores a row and its blob, the library lists it,
the audio serves, delete removes it, and a bad request or a missing model is a clean 400.

The route tests are synchronous (TestClient + asyncio.run for direct-DB checks), like
test_images_render_pg.py, because asyncpg connections are bound to the loop that made them."""

import asyncio
import hashlib
import io
import uuid
from collections.abc import AsyncIterator, Awaitable, Iterator
from pathlib import Path
from typing import TypeVar

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.image_gen import catalog
from jbrain.image_gen.fake import FAKE_MP3, FakeImageGen
from jbrain.image_gen.render import GEN_MODEL, MUSIC_MODEL, ImageRenderService
from jbrain.main import create_app
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401
from tests.unit.fakes import FakeComfyUiGateway

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

_T = TypeVar("_T")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


def _run(coro: Awaitable[_T]) -> _T:
    return asyncio.run(coro)  # type: ignore[arg-type]


async def _owner_ctx(maker: async_sessionmaker) -> SessionContext:
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as s:
        pid = (await s.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


def _row(**over: object) -> dict:
    row: dict = {
        "blob_sha256": "ab" * 32,
        "media_type": "audio/mpeg",
        "model": MUSIC_MODEL,
        "prompt": "ambient drones",
        "duration_s": 30.0,
        "bpm": 90,
        "keyscale": "D minor",
        "timesignature": "4",
        "steps": 8,
        "seed": 4242424242,
        "render_seconds": 12.5,
    }
    row.update(over)
    return row


# ---------- RLS isolation (rule 3) ----------


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    m = async_sessionmaker(engine, expire_on_commit=False)
    await service.rotate_owner_key(SqlAuthRepo(m))
    yield m
    await engine.dispose()


async def test_owner_round_trips_a_track(maker: async_sessionmaker) -> None:
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        row = await repo.insert(session, **_row())
        music_id = str(row.id)
    async with scoped_session(maker, owner) as session:
        got = await repo.get(session, music_id)
        listed = await repo.list(session, limit=500)
    assert got is not None and got.seed == 4242424242 and got.keyscale == "D minor"
    assert music_id in {str(r.id) for r in listed}


async def test_a_chat_render_stores_its_row_under_the_id_its_card_named(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    named = uuid.uuid4()
    async with scoped_session(maker, owner) as session:
        row = await repo.insert(session, **_row(), row_id=named)
    assert row.id == named
    async with scoped_session(maker, owner) as session:
        assert await repo.get(session, str(named)) is not None


async def test_a_loop_keeps_its_bars_and_its_source(maker: async_sessionmaker) -> None:
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        track = await repo.insert(session, **_row())
        made = await repo.insert(
            session, **_row(media_type="audio/flac", loop_bars=8, source_id=track.id)
        )
        loop_id = str(made.id)
    async with scoped_session(maker, owner) as session:
        got = await repo.get(session, loop_id)
        plain = await repo.get(session, str(track.id))
    assert got is not None and got.loop_bars == 8 and got.source_id == track.id
    assert got.media_type == "audio/flac"
    assert plain is not None and plain.loop_bars is None and plain.source_id is None


async def test_a_prefix_finds_one_owner_track_and_nothing_for_a_non_owner(
    maker: async_sessionmaker,
) -> None:
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        music_id = str((await repo.insert(session, **_row())).id)
    async with scoped_session(maker, owner) as session:
        got = await repo.get_by_prefix(session, music_id[:8])
        whole = await repo.get_by_prefix(session, music_id)
        missing = await repo.get_by_prefix(session, "ffffffff-ffff")
        # With a second row, the empty prefix matches both: ambiguity is a miss, never a guess.
        await repo.insert(session, **_row())
        ambiguous = await repo.get_by_prefix(session, "")
    assert got is not None and str(got.id) == music_id
    assert whole is not None and str(whole.id) == music_id
    assert missing is None and ambiguous is None
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.get_by_prefix(session, music_id[:8]) is None


async def test_a_child_reaches_only_its_crews_tracks_and_what_was_handed_over(
    maker: async_sessionmaker,
) -> None:
    """BUILDER_AGENTS_PLAN.md B4b: a builder remixes or loops only a track a child session of
    its chat stored, or one jerv handed over; jerv's own, another chat's crew's and an
    unstamped track read as missing, and a non-owner reaches none."""
    from tests.integration.test_generated_images_rls import _session

    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    chat = await _session(maker, owner)
    child = await _session(maker, owner, parent=chat)
    other_child = await _session(maker, owner, parent=await _session(maker, owner))

    async def _track(stamp: str | None) -> uuid.UUID:
        async with scoped_session(maker, owner) as session:
            return (await repo.insert(session, **_row(agent_session_id=stamp))).id

    crew_made, jervs = await _track(child), await _track(chat)
    elsewhere, unstamped = await _track(other_child), await _track(None)

    async def _reach(
        music_id: str, granted: frozenset[uuid.UUID] = frozenset(), who: SessionContext = owner
    ) -> uuid.UUID | None:
        async with scoped_session(maker, who) as session:
            found = await repo.get_in_crew(session, music_id, chat=uuid.UUID(chat), granted=granted)
        return found.id if found is not None else None

    assert await _reach(str(crew_made)) == crew_made
    assert await _reach(str(crew_made)[:8]) == crew_made
    for out_of_reach in (jervs, elsewhere, unstamped):
        assert await _reach(str(out_of_reach)) is None
    assert await _reach(str(jervs), frozenset({jervs})) == jervs
    assert await _reach(str(crew_made), frozenset({crew_made}), NON_OWNER) is None


async def test_a_song_is_found_by_its_name_and_never_by_a_non_owner(
    maker: async_sessionmaker,
) -> None:
    """jerv is told a Music-screen song's name, not its id: the exact name (case aside) wins
    over the names that merely contain it, and a LIKE wildcard in the words is just a letter."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        song = await repo.insert(session, **_row(title="Saturday Mornings 100%"))
        mix = await repo.insert(
            session, **_row(title="Saturday Mornings 100% (no drums)", in_library=False)
        )
    async with scoped_session(maker, owner) as session:
        exact = await repo.find_by_title(session, "saturday mornings 100%")
        part = await repo.find_by_title(session, "mornings 100% (no")
        wild = await repo.find_by_title(session, "Saturday_Mornings")
        blank = await repo.find_by_title(session, "  ")
    assert [r.id for r in exact] == [song.id]
    assert [r.id for r in part] == [mix.id]
    assert wild == [] and blank == []
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.find_by_title(session, "saturday mornings 100%") == []


async def test_a_non_owner_sees_no_tracks_and_cannot_insert(maker: async_sessionmaker) -> None:
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        await repo.insert(session, **_row(prompt="owner's"))
        before = (await session.execute(text("SELECT count(*) FROM app.generated_music"))).scalar()

    async with scoped_session(maker, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.generated_music"))).scalar()
    assert count == 0

    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await repo.insert(session, **_row(prompt="sneaky"))

    # Nor delete: the policy's USING hides the owner's row from a non-owner's DELETE.
    async with scoped_session(maker, owner) as session:
        owners_id = str((await repo.list(session, limit=1))[0].id)
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.delete(session, owners_id) is False

    async with scoped_session(maker, owner) as session:
        after = (await session.execute(text("SELECT count(*) FROM app.generated_music"))).scalar()
    assert after == before


async def test_tracks_are_immutable(maker: async_sessionmaker) -> None:
    owner = await _owner_ctx(maker)
    async with scoped_session(maker, owner) as session:
        row = await GeneratedMusicRepo().insert(session, **_row())
        music_id = str(row.id)
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text("UPDATE app.generated_music SET prompt = 'x' WHERE id = cast(:id AS uuid)"),
                {"id": music_id},
            )


async def test_a_model_s_name_lands_only_on_an_untitled_track(maker: async_sessionmaker) -> None:
    """The after-render name is one conditional UPDATE: a name the owner saved while the model
    was thinking stands, and another owner's track is out of reach."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        blank = str((await repo.insert(session, **_row())).id)
        mine = str((await repo.insert(session, **_row(), title="Mine")).id)
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.name_if_untitled(session, blank, "Theirs") is None
    async with scoped_session(maker, owner) as session:
        named = await repo.name_if_untitled(session, blank, "Swamp Puppies")
        kept = await repo.name_if_untitled(session, mine, "Swamp Puppies")
    assert named is not None and named.title == "Swamp Puppies"
    assert kept is not None and kept.title == "Mine"


async def test_a_yue2_track_keeps_its_finish_and_score_insert_only(
    maker: async_sessionmaker,
) -> None:
    """Migration 0326: both written at insert and read back by the owner alone; neither joins
    the column-level UPDATE grant, so the render record stays as it was rendered."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    score = "X:1\nQ:1/4=88\nK:Dm\nD2 F2|\n"
    async with scoped_session(maker, owner) as session:
        row = await repo.insert(
            session, **_row(model="yue2-3b"), finish="truncated", score_abc=score
        )
        ace = await repo.insert(session, **_row())
        music_id = str(row.id)
    async with scoped_session(maker, owner) as session:
        got = await repo.get(session, music_id)
        plain = await repo.get(session, str(ace.id))
    assert got is not None and (got.finish, got.score_abc) == ("truncated", score)
    assert plain is not None and (plain.finish, plain.score_abc) == (None, None)
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.get(session, music_id) is None
    for column in ("finish", "score_abc"):
        with pytest.raises(ProgrammingError):
            async with scoped_session(maker, owner) as session:
                await session.execute(
                    text(
                        f"UPDATE app.generated_music SET {column} = 'x' "
                        "WHERE id = cast(:id AS uuid)"
                    ),
                    {"id": music_id},
                )


async def test_a_songs_versions_are_walked_both_ways_under_rls(
    maker: async_sessionmaker,
) -> None:
    """YUE2_MUSIC_PLAN Y6: the Versions tab's lineage. From any version the walk finds the
    oldest and everything made from it, part-redo windows kept insert-only (migration 0328),
    an unrelated song left out, and a non-owner reaches none of it."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()

    async def add(**over: object) -> GeneratedMusic:
        # One transaction each, as renders are: `created_at` is the transaction's time.
        async with scoped_session(maker, owner) as session:
            return await repo.insert(session, **_row(), **over)  # type: ignore[arg-type]

    root = await add()
    take = await add(source_id=root.id)
    part = await add(source_id=take.id, window=(12.0, 30.5))
    loop = await add(loop_bars=8, source_id=root.id)
    other = await add()
    family = [str(r.id) for r in (root, take, part, loop)]
    async with scoped_session(maker, owner) as session:
        from_leaf = await repo.family(session, str(part.id), limit=100)
        from_root = await repo.family(session, str(root.id), limit=100)
        alone = await repo.family(session, str(other.id), limit=100)
        assert await repo.family(session, "not-a-uuid", limit=100) == []
    assert [str(r.id) for r in from_leaf] == family
    assert [str(r.id) for r in from_root] == family
    assert [str(r.id) for r in alone] == [str(other.id)]
    assert (from_leaf[2].window_start_s, from_leaf[2].window_end_s) == (12.0, 30.5)
    assert from_leaf[0].window_start_s is None
    async with scoped_session(maker, owner) as session:
        capped = await repo.family(session, str(root.id), limit=2)
    # Past the cap the asked-for version stays, with the newest beside it.
    assert [str(r.id) for r in capped] == [str(root.id), str(loop.id)]
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.family(session, str(part.id), limit=100) == []
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text(
                    "UPDATE app.generated_music SET window_start_s = 1 WHERE id = cast(:id AS uuid)"
                ),
                {"id": str(part.id)},
            )


async def test_a_track_s_stems_are_stored_by_its_owner_alone(maker: async_sessionmaker) -> None:
    """Migration 0327: `stems` joins the column-level UPDATE grant, and a non-owner can neither
    read a track's stems nor set them."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    stems = {s: {"flac": "a" * 64, "mp3": "b" * 64} for s in ("vocals", "drums", "bass", "other")}
    async with scoped_session(maker, owner) as session:
        music_id = str((await repo.insert(session, **_row())).id)
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.set_stems(session, music_id, stems) is None
    async with scoped_session(maker, owner) as session:
        assert (await repo.get(session, music_id)).stems is None  # type: ignore[union-attr]
        split = await repo.set_stems(session, music_id, stems)
    assert split is not None and split.stems == stems
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.get(session, music_id) is None


async def test_only_the_library_columns_take_an_update(maker: async_sessionmaker) -> None:
    """Migration 0306's column-level grant: name, star, tags and library membership change;
    the render record (here the seed) still refuses, and a non-owner's update reaches nothing."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        row = await repo.insert(session, **_row(), in_library=False)
        music_id = str(row.id)
        assert (row.title, row.starred, row.tags, row.in_library) == ("", False, [], False)
        assert music_id not in {str(r.id) for r in await repo.list(session, limit=500)}
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.file(session, music_id, starred=True) is None
    async with scoped_session(maker, owner) as session:
        filed = await repo.file(
            session, music_id, title="Theme", starred=True, tags=["boss"], in_library=True
        )
        assert filed is not None
        assert (filed.title, filed.starred, filed.tags, filed.in_library) == (
            "Theme",
            True,
            ["boss"],
            True,
        )
        assert music_id in {str(r.id) for r in await repo.list(session, limit=500)}
    async with scoped_session(maker, owner) as session:
        again = await repo.file(session, music_id, starred=False)
        assert again is not None and (again.starred, again.title) == (False, "Theme")
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text("UPDATE app.generated_music SET seed = 1 WHERE id = cast(:id AS uuid)"),
                {"id": music_id},
            )


async def test_the_lyric_check_takes_an_update_and_a_non_owner_reaches_none(
    maker: async_sessionmaker,
) -> None:
    """Migration 0313: the lyric check joins the column-level grant; the owner-only policy
    still keeps a non-owner's write from reaching the row."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        row = await repo.insert(session, **_row())
        music_id = str(row.id)
        assert row.lyric_check is None
    async with scoped_session(maker, NON_OWNER) as session:
        assert await repo.set_lyric_check(session, music_id, {"state": "done"}) is None
    async with scoped_session(maker, owner) as session:
        stored = await repo.set_lyric_check(
            session, music_id, {"state": "done", "coverage": 0.75, "lines": []}
        )
        assert stored is not None and stored.lyric_check == {
            "state": "done",
            "coverage": 0.75,
            "lines": [],
        }


# ---------- the routes ----------


class FileBlobStore:
    """Content-addressed blobs on a temp dir, so the audio route's FileResponse has a file."""

    def __init__(self, root: Path) -> None:
        self._root = root

    async def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        (self._root / digest).write_bytes(data)
        return digest

    def path_for(self, sha256: str) -> Path:
        return self._root / sha256

    async def exists(self, sha256: str) -> bool:
        return (self._root / sha256).is_file()


async def _clean_and_rotate(url: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        m = async_sessionmaker(engine, expire_on_commit=False)
        key = await service.rotate_owner_key(SqlAuthRepo(m))
        async with scoped_session(m, await _owner_ctx(m)) as s:
            await s.execute(text("DELETE FROM app.generated_music"))
        return key
    finally:
        await engine.dispose()


async def _count(url: str) -> int:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        m = async_sessionmaker(engine, expire_on_commit=False)
        async with scoped_session(m, await _owner_ctx(m)) as s:
            return (await s.execute(text("SELECT count(*) FROM app.generated_music"))).scalar() or 0
    finally:
        await engine.dispose()


def _provision(root: Path) -> str:
    # The music model, and klein for a track's cover art.
    for model_id in (MUSIC_MODEL, GEN_MODEL):
        model = catalog.get(model_id)
        assert model is not None
        for f in model.files:
            (root / f.dest_subdir).mkdir(parents=True, exist_ok=True)
            (root / f.dest_subdir / Path(f.repo_path).name).write_bytes(b"w")
    return str(root)


@pytest.fixture
def app_client(
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> Iterator[tuple[TestClient, FastAPI, FakeImageGen, str]]:
    fake = FakeImageGen()
    (tmp_path / "blobs").mkdir()
    (tmp_path / "models").mkdir()
    blobs = FileBlobStore(tmp_path / "blobs")
    settings = Settings(
        secure_cookies=False, database_url=database_url, comfyui_url="http://comfyui:8188"
    )
    app = create_app(settings)
    with TestClient(app) as client:
        app.state.blob_store = blobs
        app.state.generated_music_repo = GeneratedMusicRepo()
        app.state.image_render = ImageRenderService(
            fake,
            blobs,  # type: ignore[arg-type]
            GeneratedImageRepo(),
            app.state.session_maker,
            FakeComfyUiGateway(),
            _provision(tmp_path / "models"),
            music_repo=app.state.generated_music_repo,
            read_memory=lambda: (121.0, 21.0),
        )
        owner_key = _run(_clean_and_rotate(database_url))
        login = client.post(
            "/api/auth/session", json={"owner_key": owner_key, "device_label": "it"}
        )
        assert login.status_code == 204
        yield client, app, fake, database_url


def test_generate_list_serve_and_delete(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, fake, url = app_client
    resp = client.post(
        "/api/music/generate",
        json={"prompt": "calm space", "durationS": 30, "bpm": 70, "keyscale": "A minor"},
    )
    assert resp.status_code == 200, resp.text
    track = resp.json()
    assert set(track) == {
        "id",
        "prompt",
        "durationS",
        "bpm",
        "keyscale",
        "timesignature",
        "seed",
        "model",
        "renderSeconds",
        "createdAt",
        "lyrics",
        "language",
        "mediaType",
        "loopBars",
        "lyricCheck",
        "title",
        "starred",
        "tags",
        "inLibrary",
        "cover",
        "finish",
        "hasScore",
        "sourceId",
        "windowStartS",
        "windowEndS",
        "stems",
    }
    assert (track["finish"], track["hasScore"], track["stems"]) == (None, False, False)
    assert (track["title"], track["starred"], track["tags"], track["inLibrary"]) == (
        "",
        False,
        [],
        True,
    )
    assert (track["lyrics"], track["language"], track["lyricCheck"]) == ("", "en", None)
    assert (track["mediaType"], track["loopBars"]) == ("audio/mpeg", None)
    assert (track["bpm"], track["keyscale"], track["timesignature"]) == (70, "A minor", "4")
    assert fake.last_music is not None and fake.last_music.duration_s == 30.0
    assert _run(_count(url)) == 1

    listed = client.get("/api/music/generated").json()
    assert [t["id"] for t in listed] == [track["id"]]

    audio = client.get(f"/api/music/generated/{track['id']}/audio")
    assert audio.status_code == 200 and audio.content == FAKE_MP3
    assert audio.headers["content-type"].startswith("audio/mpeg")
    assert audio.headers["x-content-type-options"] == "nosniff"
    # A take is never replaced under its id, so the phone keeps it for good.
    assert audio.headers["cache-control"] == "private, max-age=31536000, immutable"
    kept = client.get(
        f"/api/music/generated/{track['id']}/audio",
        headers={"If-None-Match": audio.headers["etag"]},
    )
    assert kept.status_code == 304

    assert client.delete(f"/api/music/generated/{track['id']}").status_code == 204
    assert client.get(f"/api/music/generated/{track['id']}/audio").status_code == 404
    assert client.delete(f"/api/music/generated/{track['id']}").status_code == 404
    assert _run(_count(url)) == 0


async def _insert_loop(url: str, sha: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        m = async_sessionmaker(engine, expire_on_commit=False)
        async with scoped_session(m, await _owner_ctx(m)) as s:
            row = await GeneratedMusicRepo().insert(
                s, **_row(blob_sha256=sha, media_type="audio/flac", loop_bars=8)
            )
            return str(row.id)
    finally:
        await engine.dispose()


def test_a_loop_is_served_as_the_flac_it_was_stored_as(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, _fake, url = app_client
    flac = b"fLaC" + b"\0" * 60
    sha = _run(app.state.blob_store.put(flac))
    loop_id = _run(_insert_loop(url, sha))
    audio = client.get(f"/api/music/generated/{loop_id}/audio")
    assert audio.status_code == 200 and audio.content == flac
    assert audio.headers["content-type"].startswith("audio/flac")
    listed = client.get("/api/music/generated").json()
    assert (listed[0]["mediaType"], listed[0]["loopBars"]) == ("audio/flac", 8)


def test_a_sung_track_keeps_its_lyrics(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, fake, _url = app_client
    body = {"prompt": "folk", "durationS": 30, "lyrics": "[verse]\nhome", "language": "fr"}
    resp = client.post("/api/music/generate", json=body)
    assert resp.status_code == 200, resp.text
    assert (resp.json()["lyrics"], resp.json()["language"]) == ("[verse]\nhome", "fr")
    assert fake.last_music is not None and fake.last_music.lyrics == "[verse]\nhome"
    listed = client.get("/api/music/generated").json()
    assert (listed[0]["lyrics"], listed[0]["language"]) == ("[verse]\nhome", "fr")


def test_overlong_lyrics_are_refused(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, fake, _url = app_client
    body = {"prompt": "folk", "durationS": 30, "lyrics": "x" * 4001}
    assert client.post("/api/music/generate", json=body).status_code == 422
    assert fake.last_music is None


def test_an_overlong_prompt_is_refused(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, fake, _url = app_client
    resp = client.post("/api/music/generate", json={"prompt": "x" * 2001, "durationS": 30})
    assert resp.status_code == 422 and fake.last_music is None


def test_a_bad_request_is_a_400_and_stores_nothing(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, fake, url = app_client
    resp = client.post("/api/music/generate", json={"prompt": "x", "durationS": 3})
    assert resp.status_code == 400 and "length" in resp.json()["detail"]
    assert fake.last_music is None and _run(_count(url)) == 0


def test_a_missing_model_is_a_400_naming_the_fix(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str], tmp_path: Path
) -> None:
    client, app, _fake, _url = app_client
    empty = tmp_path / "empty"
    empty.mkdir()
    render = app.state.image_render
    render._models_dir = str(empty)
    resp = client.post("/api/music/generate", json={"prompt": "x", "durationS": 30})
    assert resp.status_code == 400 and "ACE-Step" in resp.json()["detail"]


def test_an_unknown_track_is_a_404(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, *_ = app_client
    assert client.get("/api/music/generated/not-a-uuid/audio").status_code == 404


def _await_job(client: TestClient, job_id: str) -> dict:
    import time

    for _ in range(200):
        job = client.get(f"/api/music/jobs/{job_id}").json()
        if job["state"] != "running":
            return job
        time.sleep(0.02)
    raise AssertionError("the job never finished")


def test_a_background_render_is_polled_to_its_track(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    """The launcher's long-render path: the start answers at once with a job, and the poll
    carries the track once it lands, so no request outlives the tunnel's edge timeout."""
    client, _app, fake, url = app_client
    started = client.post("/api/music/jobs", json={"prompt": "calm space", "durationS": 180})
    assert started.status_code == 202, started.text
    body = started.json()
    assert set(body) == {"id", "state", "step", "total", "errorStatus", "error", "track"}
    job = _await_job(client, body["id"])
    assert job["state"] == "done" and job["errorStatus"] is None
    assert job["track"]["durationS"] == 180.0
    assert fake.last_music is not None and fake.last_music.duration_s == 180.0
    assert _run(_count(url)) == 1
    listed = client.get("/api/music/generated").json()
    assert [t["id"] for t in listed] == [job["track"]["id"]]


def test_a_failed_background_render_carries_the_routes_words(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, _app, _fake, url = app_client
    started = client.post("/api/music/jobs", json={"prompt": "x", "durationS": 1})
    job = _await_job(client, started.json()["id"])
    assert job["state"] == "failed" and job["errorStatus"] == 400
    assert "length must be between" in job["error"] and job["track"] is None
    assert _run(_count(url)) == 0
    missing = client.get("/api/music/jobs/nope")
    assert missing.status_code == 404 and "restarted" in missing.json()["detail"]


async def _insert_chat_track(url: str, sha: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        m = async_sessionmaker(engine, expire_on_commit=False)
        async with scoped_session(m, await _owner_ctx(m)) as s:
            row = await GeneratedMusicRepo().insert(
                s, **_row(blob_sha256=sha, prompt="dark synthwave, driving"), in_library=False
            )
            return str(row.id)
    finally:
        await engine.dispose()


def test_a_chat_track_waits_outside_the_library_until_added(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, _fake, url = app_client
    sha = _run(app.state.blob_store.put(FAKE_MP3))
    music_id = _run(_insert_chat_track(url, sha))
    assert client.get("/api/music/generated").json() == []
    # The card still plays it, and can read whether it was added.
    assert client.get(f"/api/music/generated/{music_id}/audio").status_code == 200
    assert client.get(f"/api/music/generated/{music_id}").json()["inLibrary"] is False

    filed = client.patch(
        f"/api/music/generated/{music_id}",
        json={"inLibrary": True, "starred": True, "title": " Night  drive ", "tags": ["Boss"]},
    )
    assert filed.status_code == 200, filed.text
    body = filed.json()
    assert (body["inLibrary"], body["starred"], body["title"], body["tags"]) == (
        True,
        True,
        "Night drive",
        ["boss"],
    )
    assert [t["id"] for t in client.get("/api/music/generated").json()] == [music_id]
    missing = client.patch("/api/music/generated/not-a-uuid", json={"starred": True})
    assert missing.status_code == 404


def test_a_shared_track_plays_at_its_jshare_link(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, _fake, url = app_client
    sha = _run(app.state.blob_store.put(FAKE_MP3))
    music_id = _run(_insert_chat_track(url, sha))
    first = client.post(f"/api/music/generated/{music_id}/share")
    assert first.status_code == 200, first.text
    item = first.json()
    assert (item["kind"], item["media_type"]) == ("audio", "audio/mpeg")
    assert item["filename"] == "dark-synthwave.mp3"
    # Sharing again is the same link, not a second item.
    again = client.post(f"/api/music/generated/{music_id}/share").json()
    assert again["slug"] == item["slug"]
    listed = client.get("/api/jshare/items").json()
    assert [i["slug"] for i in listed].count(item["slug"]) == 1
    public = client.get(f"/s/{item['slug']}/")
    assert public.status_code == 200 and public.content == FAKE_MP3
    assert public.headers["content-type"].startswith("audio/mpeg")
    # Unpublishing frees no bytes the track still holds.
    assert client.delete(f"/api/jshare/items/{item['id']}").status_code == 204
    assert client.get(f"/api/music/generated/{music_id}/audio").status_code == 200


def test_deleting_a_shared_track_takes_its_link_down(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, _fake, url = app_client
    sha = _run(app.state.blob_store.put(b"ID3" + b"\1" * 64))
    music_id = _run(_insert_chat_track(url, sha))
    item = client.post(f"/api/music/generated/{music_id}/share").json()
    assert client.get(f"/s/{item['slug']}/").status_code == 200
    assert client.delete(f"/api/music/generated/{music_id}").status_code == 204
    assert client.get(f"/s/{item['slug']}/").status_code == 404
    slugs = [i["slug"] for i in client.get("/api/jshare/items").json()]
    assert item["slug"] not in slugs


def test_a_cover_is_drawn_kept_and_served(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, fake, url = app_client
    sha = _run(app.state.blob_store.put(FAKE_MP3))
    music_id = _run(_insert_chat_track(url, sha))
    assert client.get(f"/api/music/generated/{music_id}/cover").status_code == 404
    made = client.post(f"/api/music/generated/{music_id}/cover")
    assert made.status_code == 200, made.text
    assert made.json()["cover"] is True
    assert fake.last_gen is not None and "dark synthwave" in fake.last_gen.prompt
    served = client.get(f"/api/music/generated/{music_id}/cover")
    assert served.status_code == 200 and served.content[:4] == b"\x89PNG"
    assert served.headers["content-type"].startswith("image/png")
    # A new cover can replace this one under the same track: kept, but checked each open.
    assert served.headers["cache-control"] == "private, no-cache"
    # The track itself is unchanged: the cover is the only column the route wrote.
    assert client.get(f"/api/music/generated/{music_id}").json()["prompt"].startswith("dark")


def test_a_painted_preview_is_kept_only_on_keep(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    client, app, fake, url = app_client
    sha = _run(app.state.blob_store.put(FAKE_MP3))
    music_id = _run(_insert_chat_track(url, sha))
    preview = client.post(f"/api/music/generated/{music_id}/cover/paint")
    assert preview.status_code == 200, preview.text
    assert preview.content[:4] == b"\x89PNG"
    # A preview is stored nowhere: the track still has no cover.
    assert client.get(f"/api/music/generated/{music_id}").json()["cover"] is False
    # The fake render's PNG is a header only; a real picture stands in for the kept preview.
    picture = io.BytesIO()
    Image.new("RGB", (64, 64), (20, 120, 90)).save(picture, format="PNG")
    kept = client.put(
        f"/api/music/generated/{music_id}/cover",
        files={"file": ("cover.png", picture.getvalue(), "image/png")},
    )
    assert kept.status_code == 200, kept.text
    assert kept.json()["cover"] is True
    served = client.get(f"/api/music/generated/{music_id}/cover")
    assert served.status_code == 200 and served.content[:4] == b"\x89PNG"


async def _insert_song(url: str) -> str:
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        m = async_sessionmaker(engine, expire_on_commit=False)
        async with scoped_session(m, await _owner_ctx(m)) as s:
            row = await GeneratedMusicRepo().insert(
                s, **_row(model="yue2-3b"), finish="truncated", score_abc="X:1\nK:Dm\nD2|\n"
            )
            return str(row.id)
    finally:
        await engine.dispose()


def test_a_yue2_tracks_score_is_served_and_its_finish_listed(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    """YUE2_MUSIC_PLAN Y2/Y3: the card reads `finish`; the score route is the owner's only."""
    client, _app, _fake, url = app_client
    song = _run(_insert_song(url))
    got = client.get(f"/api/music/generated/{song}").json()
    assert (got["finish"], got["hasScore"]) == ("truncated", True)
    score = client.get(f"/api/music/generated/{song}/score")
    assert score.status_code == 200 and score.text == "X:1\nK:Dm\nD2|\n"
    assert score.headers["content-type"].startswith("text/vnd.abc")
    ace = client.post("/api/music/generate", json={"prompt": "ambient", "durationS": 30}).json()
    assert (ace["finish"], ace["hasScore"]) == (None, False)
    assert client.get(f"/api/music/generated/{ace['id']}/score").status_code == 404
    client.cookies.clear()
    assert client.get(f"/api/music/generated/{song}/score").status_code == 401


def test_a_new_take_lists_with_its_source_in_versions(
    app_client: tuple[TestClient, FastAPI, FakeImageGen, str],
) -> None:
    """YUE2_MUSIC_PLAN Y6: a new take of a stored song (ACE-Step here) keeps its `sourceId`,
    and the versions route lists the pair from either end; an unknown id is a 404."""
    client, _app, _fake, _url = app_client
    first = client.post("/api/music/generate", json={"prompt": "ambient", "durationS": 30})
    source = first.json()
    assert source["sourceId"] is None
    again = client.post(
        "/api/music/generate",
        json={"prompt": "ambient", "durationS": 30, "sourceId": source["id"]},
    ).json()
    assert again["sourceId"] == source["id"]
    for start in (source["id"], again["id"]):
        listed = client.get(f"/api/music/generated/{start}/versions")
        assert listed.status_code == 200
        assert [t["id"] for t in listed.json()] == [source["id"], again["id"]]
    missing = "00000000-0000-0000-0000-000000000000"
    assert client.get(f"/api/music/generated/{missing}/versions").status_code == 404
    client.cookies.clear()
    assert client.get(f"/api/music/generated/{source['id']}/versions").status_code == 401


async def test_a_track_keeps_the_session_that_stored_it_and_only_the_owner_reads_it(
    maker: async_sessionmaker,
) -> None:
    """Migration 0334: a track records the chat session whose turn stored it, so a child's
    reads can be held to its crew's (BUILDER_AGENTS_PLAN.md §4.3); the column is the owner's
    alone like the row, and any turn's session id stores, a chat or not."""
    owner = await _owner_ctx(maker)
    repo = GeneratedMusicRepo()
    async with scoped_session(maker, owner) as session:
        chat = str(
            (
                await session.execute(
                    text(
                        "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes,"
                        " subject_ids) VALUES (cast(:id AS uuid), cast(:p AS uuid), 'jerv',"
                        " ARRAY['general'], ARRAY[]::uuid[]) RETURNING id"
                    ),
                    {"id": str(uuid.uuid4()), "p": owner.principal_id},
                )
            ).scalar()
        )
        music_id = str((await repo.insert(session, **_row(), agent_session_id=chat)).id)
    async with scoped_session(maker, owner) as session:
        got = await repo.get(session, music_id)
    assert got is not None and str(got.agent_session_id) == chat
    async with scoped_session(maker, NON_OWNER) as session:
        seen = await session.execute(
            text("SELECT count(*) FROM app.generated_music WHERE agent_session_id IS NOT NULL")
        )
        assert seen.scalar() == 0
    # No foreign key: a turn's session id is not always a stored chat, and a track stores anyway.
    async with scoped_session(maker, owner) as session:
        loose = await repo.insert(session, **_row(), agent_session_id=str(uuid.uuid4()))
    assert loose.agent_session_id is not None
