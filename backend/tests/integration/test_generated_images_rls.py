"""Migration 0077 against real Postgres: `generated_images` is owner-only (CLAUDE.md rule 3).

The mandatory per-new-table RLS isolation test for the image-gen chat-artifact table. The
owner round-trips an insert/select via `GeneratedImageRepo`; a non-owner (capability-token)
principal sees ZERO rows and cannot insert (the owner WITH CHECK blocks the write); and the
table is immutable to the app role (no UPDATE grant), asserted directly.
"""

import uuid
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImageRepo
from tests.conftest import docker_available
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

# A non-owner principal: a capability token with no owner identity — app.is_owner() is false.
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def _owner(maker: async_sessionmaker) -> SessionContext:
    await service.rotate_owner_key(SqlAuthRepo(maker))
    async with scoped_session(maker, SessionContext(principal_kind="owner")) as session:
        pid = (
            await session.execute(text("SELECT id FROM app.principals WHERE kind = 'owner'"))
        ).scalar()
    return SessionContext(principal_id=str(pid), principal_kind="owner")


async def test_owner_insert_select_roundtrips(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo = GeneratedImageRepo()

    async with scoped_session(maker, owner) as session:
        row = await repo.insert(
            session,
            blob_sha256="ab" * 32,
            kind="generate",
            model="qwen-image-2512",
            prompt="a red bicycle",
            source_sha256=None,
            width=1024,
            height=1024,
            steps=20,
            seed=4242424242,
        )
        image_id = str(row.id)

    async with scoped_session(maker, owner) as session:
        fetched = await repo.get(session, image_id)
    assert fetched is not None
    assert fetched.kind == "generate"
    assert fetched.prompt == "a red bicycle"
    assert fetched.seed == 4242424242  # bigint round-trips
    assert fetched.source_sha256 is None


async def test_non_owner_sees_no_rows_and_cannot_insert(maker: async_sessionmaker) -> None:
    owner = await _owner(maker)
    repo = GeneratedImageRepo()

    # Baseline so the assertions are independent of rows other tests left in the
    # shared module DB (the non-owner count is absolute — RLS hides every row).
    async with scoped_session(maker, owner) as session:
        baseline = (
            await session.execute(text("SELECT count(*) FROM app.generated_images"))
        ).scalar() or 0

    async with scoped_session(maker, owner) as session:
        await repo.insert(
            session,
            blob_sha256="cd" * 32,
            kind="edit",
            model="qwen-image-edit",
            prompt="make it blue",
            source_sha256="ab" * 32,
            width=768,
            height=768,
            steps=15,
            seed=7,
        )

    # A non-owner principal sees zero rows — RLS hides the owner's artifacts entirely.
    async with scoped_session(maker, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.generated_images"))).scalar()
    assert count == 0

    # …and cannot write: the owner WITH CHECK rejects a non-owner insert.
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, NON_OWNER) as session:
            await repo.insert(
                session,
                blob_sha256="ef" * 32,
                kind="generate",
                model="qwen-image-2512",
                prompt="sneaky",
                source_sha256=None,
                width=512,
                height=512,
                steps=10,
                seed=1,
            )

    # The failed write left nothing behind: only the one owner row was added.
    async with scoped_session(maker, owner) as session:
        owner_count = (
            await session.execute(text("SELECT count(*) FROM app.generated_images"))
        ).scalar()
    assert owner_count == baseline + 1


async def test_provenanced_rows_owner_only_hidden_from_gallery_but_resolvable(
    maker: async_sessionmaker,
) -> None:
    """A grabbed/fetched still (migration 0139) is owner-only like any row, is EXCLUDED from
    the gallery `list()` (it is a transient chat image, not a render the owner made), yet is
    still resolvable by id so the in-chat tools reach it."""
    owner = await _owner(maker)
    repo = GeneratedImageRepo()

    async with scoped_session(maker, owner) as session:
        row = await repo.insert(
            session,
            blob_sha256="a1" * 32,
            kind="generate",
            model="web_fetch",
            prompt="https://intellijel.com/metropolis.jpg",
            source_sha256=None,
            width=800,
            height=800,
            steps=0,
            seed=0,
            provenance="web_fetch",
        )
        image_id = str(row.id)

    async with scoped_session(maker, owner) as session:
        # Resolvable by id (what analyze_image/compare_images use)…
        fetched = await repo.get(session, image_id)
        assert fetched is not None and fetched.provenance == "web_fetch"
        # …but never in the gallery listing.
        gallery = await repo.list(session, limit=1000)
    assert all(r.provenance is None for r in gallery)
    assert image_id not in {str(r.id) for r in gallery}

    # Owner-only: a non-owner sees nothing, provenance notwithstanding.
    async with scoped_session(maker, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.generated_images"))).scalar()
    assert count == 0


async def test_rows_are_immutable_no_update_grant(maker: async_sessionmaker) -> None:
    """Rows are generation provenance: the app role has SELECT/INSERT/DELETE but NO UPDATE
    grant (migration 0077), so even the owner cannot mutate a recorded image."""
    owner = await _owner(maker)
    repo = GeneratedImageRepo()

    async with scoped_session(maker, owner) as session:
        row = await repo.insert(
            session,
            blob_sha256="11" * 32,
            kind="generate",
            model="qwen-image-2512",
            prompt="immutable",
            source_sha256=None,
            width=1024,
            height=1024,
            steps=20,
            seed=99,
        )
        image_id = str(row.id)

    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, owner) as session:
            await session.execute(
                text("UPDATE app.generated_images SET prompt = 'x' WHERE id = cast(:id AS uuid)"),
                {"id": image_id},
            )


async def test_the_agent_reader_hides_retired_nsfw_rows_in_sql(maker: async_sessionmaker) -> None:
    """The retired NSFW klein's renders are the owner's gallery only: the agents' reader drops
    them in the query itself (list, id and prefix), while the owner's reader still lists them."""
    from jbrain.image_gen import catalog

    owner = await _owner(maker)
    agent = GeneratedImageRepo(hidden_models=catalog.RETIRED_HIDDEN_IDS)
    ids: dict[str, str] = {}
    async with scoped_session(maker, owner) as session:
        for model in ("flux2-klein-9b", "flux2-klein-9b-nsfw"):
            row = await GeneratedImageRepo().insert(
                session,
                blob_sha256="cd" * 32,
                kind="generate",
                model=model,
                prompt="p",
                source_sha256=None,
                width=1024,
                height=1024,
                steps=4,
                seed=1,
            )
            ids[model] = str(row.id)

    async with scoped_session(maker, owner) as session:
        seen = {r.model for r in await agent.list(session, limit=50)}
        all_seen = {r.model for r in await GeneratedImageRepo().list(session, limit=50)}
        hidden = ids["flux2-klein-9b-nsfw"]
        assert await agent.get(session, hidden) is None
        assert await agent.get_by_prefix(session, hidden[:8]) is None
        assert await agent.get(session, ids["flux2-klein-9b"]) is not None
    assert "flux2-klein-9b-nsfw" not in seen and "flux2-klein-9b" in seen
    assert "flux2-klein-9b-nsfw" in all_seen


async def _session(maker: async_sessionmaker, owner: SessionContext, **kw: object) -> str:
    """An agent session row: a root chat, or a child of one (`parent`)."""
    parent = kw.get("parent")
    async with scoped_session(maker, owner) as session:
        return str(
            (
                await session.execute(
                    text(
                        "INSERT INTO app.agent_sessions (id, principal_id, agent,"
                        " parent_session_id, depth, domain_scopes, subject_ids) VALUES"
                        " (cast(:id AS uuid), cast(:p AS uuid), :agent,"
                        " cast(:parent AS uuid), :depth, ARRAY['general'], ARRAY[]::uuid[])"
                        " RETURNING id"
                    ),
                    {
                        "id": str(uuid.uuid4()),
                        "p": owner.principal_id,
                        "agent": "builder" if parent else "jerv",
                        "parent": parent,
                        "depth": 1 if parent else 0,
                    },
                )
            ).scalar()
        )


async def test_a_child_reaches_only_its_crews_pictures_and_what_was_handed_over(
    maker: async_sessionmaker,
) -> None:
    """Migration 0334 (BUILDER_AGENTS_PLAN.md §4.3): `get_in_crew` resolves only a row a child
    session of the chat stored, or one jerv granted; jerv's own, another chat's crew's and an
    unstamped row read as missing. Deleting the chat keeps the row, no longer crew-made."""
    owner = await _owner(maker)
    repo = GeneratedImageRepo()
    chat = await _session(maker, owner)
    child = await _session(maker, owner, parent=chat)
    other_chat = await _session(maker, owner)
    other_child = await _session(maker, owner, parent=other_chat)

    async def _image(stamp: str | None) -> uuid.UUID:
        async with scoped_session(maker, owner) as session:
            row = await repo.insert(
                session,
                blob_sha256="cd" * 32,
                kind="generate",
                model="canvas",
                prompt="p",
                source_sha256=None,
                width=8,
                height=8,
                steps=0,
                seed=0,
                agent_session_id=stamp,
            )
        return row.id

    crew_made = await _image(child)
    jervs = await _image(chat)
    elsewhere = await _image(other_child)
    unstamped = await _image(None)

    async def _reach(image_id: uuid.UUID, granted: frozenset[uuid.UUID] = frozenset()) -> bool:
        async with scoped_session(maker, owner) as session:
            found = await repo.get_in_crew(
                session, str(image_id), chat=uuid.UUID(chat), granted=granted
            )
        return found is not None

    assert await _reach(crew_made)
    assert not await _reach(jervs)
    assert not await _reach(elsewhere)
    assert not await _reach(unstamped)
    assert await _reach(jervs, frozenset({jervs}))
    # A prefix resolves within the reach only.
    async with scoped_session(maker, owner) as session:
        short = await repo.get_in_crew(
            session, str(crew_made)[:8], chat=uuid.UUID(chat), granted=frozenset()
        )
    assert short is not None and short.id == crew_made
    # A non-owner reaches nothing, crew or not.
    async with scoped_session(maker, NON_OWNER) as session:
        assert (
            await repo.get_in_crew(
                session, str(crew_made), chat=uuid.UUID(chat), granted=frozenset({crew_made})
            )
            is None
        )
    async with scoped_session(maker, owner) as session:
        await session.execute(text("DELETE FROM app.agent_sessions WHERE id = :c"), {"c": chat})
    # The chat's children go with it, so what they made is no crew's any more; the row stays.
    assert not await _reach(crew_made)
    async with scoped_session(maker, owner) as session:
        assert await repo.get(session, str(crew_made)) is not None
