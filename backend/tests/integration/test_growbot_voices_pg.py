"""Migrations 0379 and 0380 against real Postgres: the family voices the GrowBot knows are
owner-only, are matched by their prints, keep at most their fill of prints, and go with their
voice; a person's profile photo and its face print ride the same owner-only row.

The mandatory RLS isolation test for `growbot_voices` and `growbot_voice_samples` (CLAUDE.md
rule 3), then the store's rules (docs/plans/VOICE_ID_PLAN.md), then the routes end to end.
"""

from __future__ import annotations

import math
from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.api import growbot_voices
from jbrain.api.deps import owner_only
from jbrain.api.internal_auth import require_growbot
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext, device_context, jshare_context, scoped_session
from jbrain.growbot.voices import DIM, FACE_DIM, MAX_SAMPLES, SqlVoices, VoiceRefused
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

SYSTEM_OWNER = SessionContext(principal_kind="owner")
NON_OWNERS = [
    UNSCOPED,
    SessionContext(principal_kind="capability_token", domain_scopes=("general",)),
    SessionContext(principal_kind="member", principal_id="m1", domain_scopes=("general",)),
    device_context("d1", "s1"),
    jshare_context("slug"),
    SessionContext(auth_context="login"),
]
OWNER_P = PrincipalInfo(id=OWNER.principal_id or "o", kind="owner", label="owner")


def _axis(i: int, lean: float = 0.0) -> list[float]:
    v = [0.0] * DIM
    v[(i + 1) % DIM] += math.sin(lean)
    v[i] += math.cos(lean)
    return v


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    made = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(made, SYSTEM_OWNER) as session:
        await session.execute(text("DELETE FROM app.growbot_voices"))
    yield made
    await engine.dispose()


async def _taught(maker: async_sessionmaker) -> tuple[SqlVoices, str]:
    voices = SqlVoices(maker)
    quorra = await voices.create(OWNER, "Quorra")
    for lean in (0.0, 0.1):
        assert await voices.add_sample(OWNER, quorra.id, _axis(0, lean), 3.0)
    return voices, quorra.id


# -- isolation ------------------------------------------------------------------------------


async def test_voices_and_their_prints_are_owner_only(maker: async_sessionmaker) -> None:
    await _taught(maker)
    for table, rows in (("growbot_voices", 1), ("growbot_voice_samples", 2)):
        async with scoped_session(maker, OWNER) as session:
            got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
            assert got.scalar_one() == rows
        for ctx in NON_OWNERS:
            async with scoped_session(maker, ctx) as session:
                got = await session.execute(text(f"SELECT count(*) FROM app.{table}"))
                assert got.scalar_one() == 0, (table, ctx)


@pytest.mark.parametrize("ctx", NON_OWNERS)
async def test_a_non_owner_can_neither_read_match_nor_change_a_voice(
    maker: async_sessionmaker, ctx: SessionContext
) -> None:
    voices, vid = await _taught(maker)
    assert await voices.list(ctx) == []
    assert await voices.rank(ctx, _axis(0)) == []
    assert await voices.rename(ctx, vid, "Tamsin") is None
    assert not await voices.delete(ctx, vid)
    assert await voices.add_sample(ctx, vid, _axis(3), 2.0) is None
    with pytest.raises(DBAPIError):
        await voices.create(ctx, "Tamsin")
    await voices.heard(ctx, "Quorra")
    # The samples table's own policy, not only the store's check of the voice first.
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.growbot_voice_samples (voice_id, print, seconds)"
                    " VALUES (CAST(:id AS uuid), CAST(:p AS real[]), 1.0)"
                ),
                {"id": vid, "p": _axis(3)},
            )
    (voice,) = await voices.list(OWNER)
    assert (voice.name, voice.samples, voice.last_heard_at) == ("Quorra", 2, None)
    # The profile photo and its face print ride the same owner-only row.
    face = [1.0] + [0.0] * (FACE_DIM - 1)
    assert await voices.set_photo(ctx, vid, b"\xff\xd8jpeg", face) is None
    assert await voices.photo(ctx, vid) is None
    assert await voices.rank_faces(ctx, face) == []
    assert await voices.clear_photo(ctx, vid) is None


async def test_a_photo_is_kept_whole_matched_by_its_face_and_taken_away(
    maker: async_sessionmaker,
) -> None:
    voices, vid = await _taught(maker)
    tamsin = await voices.create(OWNER, "Tamsin")
    face = [1.0] + [0.0] * (FACE_DIM - 1)
    other = [0.0, 1.0] + [0.0] * (FACE_DIM - 2)
    assert await voices.rank_faces(SYSTEM_OWNER, face) == []
    got = await voices.set_photo(OWNER, vid, b"\xff\xd8quorra", [2.0 * x for x in face])
    assert got is not None and got.photo_at is not None
    await voices.set_photo(OWNER, tamsin.id, b"\xff\xd8tamsin", other)
    ranked = await voices.rank_faces(SYSTEM_OWNER, face)
    assert [(m.name, m.score) for m in ranked] == [("Quorra", 1.0), ("Tamsin", 0.0)]
    assert await voices.photo(SYSTEM_OWNER, vid) == b"\xff\xd8quorra"
    cleared = await voices.clear_photo(OWNER, vid)
    assert cleared is not None and cleared.photo_at is None
    assert await voices.photo(OWNER, vid) is None
    assert [m.name for m in await voices.rank_faces(SYSTEM_OWNER, face)] == ["Tamsin"]
    with pytest.raises(VoiceRefused):
        await voices.set_photo(OWNER, vid, b"", face)
    # A photo without its print, or a print of the wrong size, is refused by the table itself.
    for sql, args in (
        ("UPDATE app.growbot_voices SET photo = :j WHERE id = CAST(:id AS uuid)", {"j": b"x"}),
        (
            "UPDATE app.growbot_voices SET photo = :j, face_print = CAST(:p AS real[]),"
            " photo_at = now() WHERE id = CAST(:id AS uuid)",
            {"j": b"x", "p": [0.5] * 3},
        ),
    ):
        with pytest.raises(DBAPIError):
            async with scoped_session(maker, OWNER) as session:
                await session.execute(text(sql), {**args, "id": vid})


# -- the store ------------------------------------------------------------------------------


async def test_a_print_is_matched_to_its_voice(maker: async_sessionmaker) -> None:
    voices, vid = await _taught(maker)
    tamsin = await voices.create(OWNER, "Tamsin")
    await voices.add_sample(OWNER, tamsin.id, _axis(7), 2.5)
    ranked = await voices.rank(SYSTEM_OWNER, _axis(0, 0.05))
    assert [m.name for m in ranked] == ["Quorra", "Tamsin"]
    assert ranked[0].voice_id == vid and ranked[0].score > 0.99
    await voices.heard(SYSTEM_OWNER, "quorra")
    listed = {v.name: v for v in await voices.list(OWNER)}
    assert listed["Quorra"].last_heard_at is not None and listed["Tamsin"].last_heard_at is None
    assert (listed["Quorra"].samples, listed["Quorra"].seconds) == (2, 6.0)


async def test_names_are_unique_whatever_their_case(maker: async_sessionmaker) -> None:
    voices, vid = await _taught(maker)
    with pytest.raises(VoiceRefused, match="already"):
        await voices.create(OWNER, "quorra")
    tamsin = await voices.create(OWNER, "Tamsin")
    with pytest.raises(VoiceRefused, match="already"):
        await voices.rename(OWNER, tamsin.id, "QUORRA")
    renamed = await voices.rename(OWNER, vid, "Quorra Lee")
    assert renamed is not None and renamed.name == "Quorra Lee" and renamed.samples == 2


async def test_a_voice_keeps_its_newest_prints_and_starts_over_empty(
    maker: async_sessionmaker,
) -> None:
    voices, vid = await _taught(maker)
    for i in range(MAX_SAMPLES):
        await voices.add_sample(OWNER, vid, _axis(10 + i), 2.0)
    (voice,) = await voices.list(OWNER)
    assert voice.samples == MAX_SAMPLES
    # The two first prints, along axis 0, are the ones that went.
    assert (await voices.rank(OWNER, _axis(0)))[0].score < 0.1
    # A re-record keeps the lines it just uploaded and drops the rest.
    kept = await voices.clear_samples(OWNER, vid, keep_newest=3)
    assert kept is not None and kept.samples == 3
    assert (await voices.rank(OWNER, _axis(10 + MAX_SAMPLES - 1)))[0].score > 0.5
    cleared = await voices.clear_samples(OWNER, vid)
    assert cleared is not None and cleared.samples == 0
    assert await voices.rank(OWNER, _axis(0)) == []


async def test_a_deleted_voice_takes_its_prints(maker: async_sessionmaker) -> None:
    voices, vid = await _taught(maker)
    assert await voices.delete(OWNER, vid)
    assert not await voices.delete(OWNER, vid)
    async with scoped_session(maker, OWNER) as session:
        got = await session.execute(text("SELECT count(*) FROM app.growbot_voice_samples"))
        assert got.scalar_one() == 0
    assert await voices.add_sample(OWNER, vid, _axis(0), 2.0) is None
    assert await voices.rename(OWNER, "not-a-uuid", "X") is None


async def test_the_table_refuses_a_print_of_the_wrong_size(maker: async_sessionmaker) -> None:
    voices, vid = await _taught(maker)
    with pytest.raises(DBAPIError):
        async with scoped_session(maker, OWNER) as session:
            await session.execute(
                text(
                    "INSERT INTO app.growbot_voice_samples (voice_id, print, seconds)"
                    " VALUES (CAST(:id AS uuid), CAST(:p AS real[]), 1.0)"
                ),
                {"id": vid, "p": [0.5] * 3},
            )


# -- the routes -----------------------------------------------------------------------------


async def test_the_sidecar_matches_against_the_owners_voices(maker: async_sessionmaker) -> None:
    app = FastAPI()
    app.include_router(growbot_voices.router, prefix="/api")
    app.include_router(growbot_voices.internal_router, prefix="/internal")
    app.state.growbot_voices = SqlVoices(maker)
    app.dependency_overrides[owner_only] = lambda: OWNER_P
    app.dependency_overrides[require_growbot] = lambda: None
    c = TestClient(app)
    made = c.post("/api/growbot/voices", json={"name": "Tamsin"}).json()
    assert made["samples"] == 0
    assert c.post("/internal/growbot/voices/match", json={"voiceprint": _axis(0)}).json() == {
        "name": None,
        "known": False,
    }
    assert await SqlVoices(maker).add_sample(OWNER, made["id"], _axis(0), 2.0)
    got = c.post("/internal/growbot/voices/match", json={"voiceprint": _axis(0, 0.2)}).json()
    assert got == {"name": "Tamsin", "known": True}
    assert c.get("/api/growbot/voices").json()[0]["last_heard_at"] is None
    assert c.post("/internal/growbot/voices/heard", json={"name": "Tamsin"}).json() == {"ok": True}
    assert c.get("/api/growbot/voices").json()[0]["last_heard_at"] is not None
