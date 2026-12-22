"""The retention sweep's own rules, on a fake repo: one chat failing never stops the rest, and
the loop outlives a failed pass (docs/archive/CHAT_PANEL_TABS_PLAN.md W2)."""

from __future__ import annotations

import asyncio

import pytest

from jbrain.agent import chat_retention
from jbrain.agent.chat_media import MediaPlan
from jbrain.agent.chat_retention import chat_retention_loop, sweep_chat_retention
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="worker", principal_kind="owner")


class FakeRepo:
    def __init__(self, lapsed: list[tuple[str, str]], broken: str = "") -> None:
        self._lapsed = lapsed
        self.broken = broken
        self.archived: list[str] = []
        self.deleted: list[str] = []
        self.passes = 0
        # Kept by the owner between the read and the act.
        self.kept: set[str] = set()
        # Deleted by hand between the read and the act.
        self.gone: set[str] = set()

    async def get(self, ctx: SessionContext, sid: str) -> object | None:
        return None if sid in self.gone or sid in self.deleted else object()

    async def lapsed(self, ctx: SessionContext) -> list[tuple[str, str]]:
        self.passes += 1
        if self.broken == "lapsed":
            raise RuntimeError("db down")
        return self._lapsed

    async def apply_lapsed(self, ctx: SessionContext, sid: str) -> str | None:
        if sid == self.broken:
            raise RuntimeError("boom")
        if sid in self.kept:
            return None
        if sid in self.gone:
            return None
        action = dict(self._lapsed)[sid]
        (self.deleted if action == "delete" else self.archived).append(sid)
        return action


async def test_one_failing_chat_does_not_stop_the_rest_and_a_kept_one_is_not_counted() -> None:
    repo = FakeRepo(
        [("a", "archive"), ("b", "delete"), ("c", "delete"), ("d", "delete")], broken="b"
    )
    repo.kept.add("d")
    forgot: list[str] = []

    async def forget(sid: str) -> None:
        forgot.append(sid)

    assert await sweep_chat_retention(repo, CTX, forget) == (1, 1)  # type: ignore[arg-type]
    assert (repo.archived, repo.deleted, forgot) == (["a"], ["c"], ["c"])


async def test_the_loop_outlives_a_failed_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    repo = FakeRepo([], broken="lapsed")
    sleeps = 0

    async def sleep(_s: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if sleeps == 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(chat_retention.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await chat_retention_loop(repo, CTX)  # type: ignore[arg-type]
    assert repo.passes == 2


class FakeKept:
    def __init__(self) -> None:
        self.shelf: dict[str, str] = {}

    async def save_from_chat(self, ctx: SessionContext, sid: str) -> list[str]:
        self.shelf[f"k-{sid}"] = sid
        return [f"k-{sid}"]

    async def remove(self, ctx: SessionContext, ids: list[str]) -> None:
        for i in ids:
            self.shelf.pop(i, None)


async def test_kept_copies_leave_with_a_chat_that_stays_and_stay_with_one_that_went() -> None:
    repo = FakeRepo([("kept", "delete"), ("gone", "delete"), ("broke", "delete"), ("ok", "delete")])
    repo.kept.add("kept")
    repo.gone.add("gone")
    repo.broken = "broke"
    shelf = FakeKept()
    await sweep_chat_retention(repo, CTX, None, shelf)  # type: ignore[arg-type]
    # The chat kept meanwhile and the failed delete both stayed: no strays. The one deleted by
    # hand meanwhile is gone, and its copy is all that's left of it.
    assert set(shelf.shelf.values()) == {"gone", "ok"}


class FakeMedia:
    def __init__(self, repo: FakeRepo) -> None:
        self._repo = repo
        self.planned: list[str] = []
        self.applied: list[str] = []

    async def plan(self, ctx: SessionContext, sid: str) -> MediaPlan:
        # Read while the chat stands.
        assert sid not in self._repo.deleted
        self.planned.append(sid)
        return MediaPlan(rows={"generated_images": [(f"img-{sid}", [])]})

    async def apply(self, ctx: SessionContext, plan: MediaPlan) -> int:
        self.applied += [i for i, _ in plan.rows["generated_images"]]
        return 1


async def test_the_sweep_takes_a_deleted_chats_media_and_spares_one_that_stayed() -> None:
    repo = FakeRepo([("a", "archive"), ("kept", "delete"), ("gone", "delete")])
    repo.kept.add("kept")
    media = FakeMedia(repo)
    await sweep_chat_retention(repo, CTX, None, None, media)  # type: ignore[arg-type]
    assert media.planned == ["kept", "gone"]
    assert media.applied == ["img-gone"]
