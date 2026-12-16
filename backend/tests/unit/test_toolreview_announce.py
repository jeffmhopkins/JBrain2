"""A delivered weekly report is announced on the owner's devices once, from the web process."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from typing import Any

import pytest

from jbrain.toolreview import announce
from jbrain.toolreview.repo import Report


class _Repo:
    def __init__(self, reports: list[Report]) -> None:
        self.waiting = list(reports)
        self.marked: list[date] = []

    async def unannounced(self, ctx: Any) -> list[Report]:
        return list(self.waiting)

    async def mark_announced(self, ctx: Any, report: Report) -> None:
        self.marked.append(report.week_start)
        self.waiting.remove(report)


class _Bus:
    def __init__(self) -> None:
        self.notes: list[Any] = []

    def publish(self, note: Any) -> None:
        self.notes.append(note)


def _report(sid: str | None) -> Report:
    stats = {"findings": 4, "calls": 90, "conversations": 12}
    return Report(date(2026, 12, 7), date(2026, 12, 13), "# R", stats, sid, datetime.now(UTC))


async def test_each_delivered_report_is_announced_once(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(announce, "owner_principal_id", owner)
    repo, bus = _Repo([_report("s-1")]), _Bus()
    assert await announce.announce_once(None, repo, bus) == 1  # type: ignore[arg-type]
    assert await announce.announce_once(None, repo, bus) == 0  # type: ignore[arg-type]
    (note,) = bus.notes
    assert note.kind == "task_run" and note.ref == "s-1"
    assert note.body == "4 mistakes in 90 tool calls across 12 conversations."
    assert repo.marked == [date(2026, 12, 7)]


async def test_no_owner_announces_nothing_and_the_loop_survives_a_blip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def none(maker: Any) -> None:
        return None

    monkeypatch.setattr(announce, "owner_principal_id", none)
    assert await announce.announce_once(None, _Repo([_report("s")]), _Bus()) == 0  # type: ignore[arg-type]

    calls: list[int] = []

    async def flaky(maker: Any, repo: Any, bus: Any) -> int:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("db blip")
        raise asyncio.CancelledError

    monkeypatch.setattr(announce, "announce_once", flaky)
    with pytest.raises(asyncio.CancelledError):
        await announce.run_announce_loop(None, None, None, interval=0)  # type: ignore[arg-type]
    assert len(calls) == 2
