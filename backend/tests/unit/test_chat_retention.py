"""The retention sweep's own rules, on a fake repo: one chat failing never stops the rest, and
the loop outlives a failed pass (docs/plans/CHAT_PANEL_TABS_PLAN.md W2)."""

from __future__ import annotations

import asyncio

import pytest

from jbrain.agent import chat_retention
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
