"""Task attachments against real Postgres (migration 0355, docs/plans/TASK_ATTACHMENTS_PLAN.md).

A task's file is the owner's alone, read by its own firewall: a health file is invisible to a
general read and to every non-owner principal. Only the owner's unscoped routes write a row, so a
run, which reads under a scoped context, can neither add, change nor remove one. A run is handed
read-only copies over the same blob, the attachment's blob is held against a delete, and the rows
go with their task (CLAUDE.md rule 3).
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.blob_refs import BLOB_REFERENCES
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import FsBlobStore
from jbrain.tasks.attachments import (
    MAX_PER_TASK,
    AttachError,
    FileCopy,
    TaskAttachmentRepo,
    shelve_for_run,
)
from jbrain.tasks.repo import TaskRepo
from tests.conftest import docker_available
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


def _copy(domain: str = "general", sha: str = "ab" * 32, mt: str = "text/markdown") -> FileCopy:
    return FileCopy(sha, "guide.md", mt, 12, domain, "Guide")


async def _setup(maker: async_sessionmaker) -> tuple[str, SessionContext, str]:  # noqa: F811
    pid = await _owner_principal(maker)
    owner = SessionContext(principal_id=pid, principal_kind="owner")
    task = await TaskRepo(maker).create(
        owner,
        name="Weekly video",
        prompt="Make the video",
        agent="curator",
        domain_scopes=["health"],
        schedule_kind="on_demand",
        schedule_freq=None,
        schedule_days=[],
        schedule_time=None,
        run_at=None,
        timezone="UTC",
    )
    return pid, owner, task.id


async def test_a_task_file_is_read_by_its_own_firewall(maker: async_sessionmaker) -> None:  # noqa: F811
    pid, owner, tid = await _setup(maker)
    repo = TaskAttachmentRepo(maker)
    await repo.add(owner, tid, _copy("health"), source={"from": "upload"})
    await repo.add(owner, tid, _copy("general"), source={"from": "upload"})

    assert {a.domain_code for a in await repo.list(owner, tid)} == {"health", "general"}
    assert [a.domain_code for a in await repo.list(read_context(pid, ("health",)), tid)] == [
        "health"
    ]
    assert [a.domain_code for a in await repo.list(read_context(pid, ("general",)), tid)] == [
        "general"
    ]
    assert await repo.list(UNSCOPED, tid) == []
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health", "general"))
    assert await repo.list(token, tid) == []


async def test_a_scoped_context_writes_nothing(maker: async_sessionmaker) -> None:  # noqa: F811
    pid, owner, tid = await _setup(maker)
    repo = TaskAttachmentRepo(maker)
    row = await repo.add(owner, tid, _copy("health"), source={"from": "upload"})
    run = read_context(pid, ("health",))

    with pytest.raises((ProgrammingError, DBAPIError)):
        await repo.add(run, tid, _copy("health"), source={"from": "upload"})
    # An update or a delete from the run's context matches no row it may touch.
    assert await repo.update(run, tid, row.id, note="rewritten by a run") is None
    assert await repo.remove(run, tid, row.id) is False
    kept = await repo.get(owner, tid, row.id)
    assert kept is not None and kept.note == ""


async def test_the_cap_and_read_at_start(maker: async_sessionmaker) -> None:  # noqa: F811
    _, owner, tid = await _setup(maker)
    repo = TaskAttachmentRepo(maker)
    rows = [
        await repo.add(owner, tid, _copy("health"), source={"from": "upload"})
        for _ in range(MAX_PER_TASK)
    ]
    with pytest.raises(AttachError):
        await repo.add(owner, tid, _copy("health"), source={"from": "upload"})
    assert [r.position for r in rows] == list(range(MAX_PER_TASK))

    await repo.update(owner, tid, rows[0].id, read_at_start=True)
    await repo.update(owner, tid, rows[1].id, read_at_start=True)
    with pytest.raises(AttachError):
        await repo.update(owner, tid, rows[2].id, read_at_start=True)
    video = await repo.replace_file(owner, tid, rows[0].id, _copy("health", mt="video/mp4"), {})
    assert video is not None and video.read_at_start is False and video.name == "Guide"


async def test_a_run_gets_copies_and_the_blob_is_held(
    maker: async_sessionmaker,  # noqa: F811
    tmp_path,  # noqa: ANN001
) -> None:
    pid, owner, tid = await _setup(maker)
    repo = TaskAttachmentRepo(maker)
    blobs = FsBlobStore(tmp_path)
    sha = await blobs.put(b"1. Gather clips")
    await repo.update(
        owner,
        tid,
        (await repo.add(owner, tid, _copy("health", sha=sha), source={})).id,
        read_at_start=True,
    )
    sessions = AgentSessionRepo(maker)
    chat = await sessions.create(owner, domain_scopes=["health"], title="run", agent="curator")
    files = TurnAttachmentRepo(maker, sessions)
    got = await shelve_for_run(
        repo=repo,
        attachments=files,
        blobs=blobs,
        principal_id=pid,
        task_id=tid,
        agent="curator",
        domain_scopes=("health",),
        chat_id=chat.id,
    )
    assert len(got.shelved) == 1 and "1. Gather clips" in got.message
    copy = got.shelved[0]
    assert copy.shelved and copy.from_task is not None and copy.sha256 == sha

    # The attachment's blob is referenced, so a delete elsewhere leaves it.
    ref = next(r for r in BLOB_REFERENCES if r.table == "app.task_attachments")
    async with scoped_session(maker, owner) as s:
        held = (
            await s.execute(
                text(f"SELECT count(*) FROM {ref.table} WHERE {ref.where}"), {"sha": sha}
            )
        ).scalar_one()
    assert held == 1

    # Deleting the task takes its rows; the run's chat keeps its copy, now unlinked.
    await TaskRepo(maker).delete(owner, tid)
    assert await repo.list(owner, tid) == []
    left = await files.get(read_context(pid, ("health",)), copy.id)
    assert left is not None and left.from_task is None
