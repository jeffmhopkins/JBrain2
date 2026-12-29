"""The chat's background pictures against real Postgres: stored as owner rows the Images
gallery hides, found again by age for the night's sweep, and deleted with RLS in force."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import queue
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from jbrain.storage import FsBlobStore
from jbrain.theme_backgrounds import SqlPictureRows
from jbrain.theme_store import Size
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_pictures_are_hidden_owner_rows_swept_by_age(
    maker: async_sessionmaker, tmp_path: Path
) -> None:
    repo = GeneratedImageRepo()
    rows = SqlPictureRows(FsBlobStore(tmp_path), repo, maker, queue.SYSTEM_CTX)
    made = await rows.add(
        b"\xff\xd8 a jpeg", "tide pools", "theme_background", Size(w=1080, h=2400)
    )
    photo = await rows.add(b"\xff\xd8 a photo", "A photo", "theme_photo", Size(w=720, h=1600))
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        row = await repo.get(s, made)
        assert row is not None and (row.width, row.height) == (1080, 2400)
        # Kept out of the owner's Images gallery, which lists only rows without provenance.
        assert all(str(r.id) not in (made, photo) for r in await repo.list(s, limit=500))
    # The table is immutable to the app role, so age is read against a moving cutoff.
    assert not {made, photo} & set(await rows.older_than(datetime.now(UTC) - timedelta(days=1)))
    assert {made, photo} <= set(await rows.older_than(datetime.now(UTC) + timedelta(days=1)))

    # A made picture's prompt reads back for "use this idea"; a photo has none.
    assert await rows.prompt(made) == "tide pools"
    assert await rows.prompt(photo) is None
    assert await rows.prompt("not-a-uuid") is None

    # A non-owner context finds and deletes nothing, and reads no prompt.
    outsider = SqlPictureRows(FsBlobStore(tmp_path), repo, maker, NON_OWNER)
    assert await outsider.older_than(datetime.now(UTC) + timedelta(days=1)) == []
    assert await outsider.prompt(made) is None
    assert await outsider.delete([made, photo]) == 0

    assert await rows.delete([made, photo, "not-a-uuid"]) == 2
    async with scoped_session(maker, queue.SYSTEM_CTX) as s:
        assert await repo.get(s, made) is None
