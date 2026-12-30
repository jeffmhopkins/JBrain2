"""Migration 0433 against real Postgres: `app.voice_clones` is owner-only (CLAUDE.md rule 3)
and the repo keeps a recording byte for byte.

A cloned voice's recording is enough to speak as that person, so a non-owner session (a
capability token, a device key, an unscoped session) sees none, and writes none.
"""

from typing import Any, cast

import pytest
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.audio.voice_clones import VoiceCloneRepo
from jbrain.db.session import SessionContext, device_context, scoped_session
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

CLIP = b"RIFF" + bytes(range(256)) * 40
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


async def test_the_owner_keeps_renames_reads_and_deletes_a_clone(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = VoiceCloneRepo(maker)
    made = await repo.add(OWNER, "Dad", "The morning was quiet.", CLIP, 12.5)
    assert made.name == "Dad" and made.seconds == 12.5
    assert [c.id for c in await repo.list(OWNER)] == [made.id]
    assert await repo.reference(OWNER, made.id) == (CLIP, "The morning was quiet.")
    renamed = await repo.update(OWNER, made.id, name="Pop")
    assert renamed is not None and renamed.name == "Pop"
    assert renamed.transcript == "The morning was quiet."
    fixed = await repo.update(OWNER, made.id, transcript="The morning was still.")
    assert (
        fixed is not None and fixed.name == "Pop" and fixed.transcript == "The morning was still."
    )
    assert await repo.delete(OWNER, made.id) is True
    assert await repo.delete(OWNER, made.id) is False
    assert await repo.list(OWNER) == []


async def test_no_one_but_the_owner_sees_or_writes_a_clone(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = VoiceCloneRepo(maker)
    mine = await repo.add(OWNER, "Dad", "words", CLIP, 5.0)
    dev_pid, dev_sid = await _device(maker, "phone")
    for ctx in (NON_OWNER, UNSCOPED, device_context(dev_pid, dev_sid)):
        assert await repo.list(ctx) == [], ctx
        assert await repo.reference(ctx, mine.id) is None, ctx
        assert await repo.update(ctx, mine.id, name="x") is None, ctx
        assert await repo.delete(ctx, mine.id) is False, ctx
        with pytest.raises(DBAPIError):
            await repo.add(ctx, "Theirs", "words", CLIP, 5.0)
        async with scoped_session(maker, ctx) as s:
            done = cast(
                CursorResult[Any],
                await s.execute(text("UPDATE app.voice_clones SET name = 'x'")),
            )
            assert done.rowcount == 0, ctx
    assert await repo.reference(OWNER, mine.id) == (CLIP, "words")
    await repo.delete(OWNER, mine.id)


@pytest.mark.parametrize(
    ("name", "transcript", "audio", "seconds"),
    [
        ("", "words", CLIP, 5.0),
        ("x" * 41, "words", CLIP, 5.0),
        ("Dad", "", CLIP, 5.0),
        ("Dad", "words", b"RIFF", 5.0),
        ("Dad", "words", CLIP, 31.0),
        ("Dad", "words", CLIP, 0.0),
    ],
)
async def test_the_table_refuses_what_the_api_would(
    maker: async_sessionmaker,  # noqa: F811
    name: str,
    transcript: str,
    audio: bytes,
    seconds: float,
) -> None:
    with pytest.raises(DBAPIError):
        await VoiceCloneRepo(maker).add(OWNER, name, transcript, audio, seconds)
