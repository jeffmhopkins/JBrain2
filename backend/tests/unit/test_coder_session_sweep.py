"""The session half of the Coder bookkeeping sweep (CODER_SESSIONS_PLAN §3 Bookkeeping, C2).

Pinned: limits are pushed first; a failed list, or an empty one while rows say running,
touches nothing; a running row whose sandbox exited or vanished is `lost`; idle (owner
activity), lifetime and a stale build label stop a session; containers are removed only for
stopped, lost or deleting rows; a disk only for `deleting`; a container with no row is
stopped, never its disk; at most 5 removals; a sid being created is skipped."""

from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import timedelta
from typing import Any

import httpx

from jbrain.coder import bookkeeping
from jbrain.coder import sessions as cs
from jbrain.coder.registry import CoderRegistry
from jbrain.settings_store import CoderSettings
from tests.unit.test_coder_sessions import NOW, OWNER, FakeRepo, Sup, _row, make_deps


def _sweep_row(sid: str, state: str, **kw: Any) -> cs.SweepRow:
    return cs.SweepRow(
        sid=sid,
        owner_id=OWNER,
        state=state,
        model="m",
        created_at=kw.get("created_at", NOW),
        started_at=kw.get("started_at", NOW),
        last_owner_activity_at=kw.get("active", NOW),
    )


def _c(sid: str, role: str = "sandbox", state: str = "running", kind: str = "session") -> Any:
    return {"sid": sid, "role": role, "state": state, "kind": kind}


def _setup(
    rows: list[cs.SweepRow], containers: list[Any], **kw: Any
) -> tuple[cs.CoderDeps, Sup, FakeRepo]:
    sup = Sup()
    sup.listing = httpx.Response(200, json={"containers": containers, "networks": [], "disks": []})
    repo = FakeRepo([_row(r.state, sid=r.sid) for r in rows])
    repo.sweep = rows
    deps = make_deps(sup, repo=repo, **kw)
    return deps, sup, repo


async def test_a_healthy_running_session_is_left_alone() -> None:
    deps, sup, repo = _setup([_sweep_row("aaaaaaaaaaa", "running")], [_c("aaaaaaaaaaa")])
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values())
    assert [r.url.path for r in sup.seen] == [
        "/coder/limits",
        "/coder/list",
        "/coder/session/aaaaaaaaaaa",
    ]
    assert repo.events == []


async def test_a_failed_list_touches_nothing_even_when_limits_fail() -> None:
    deps, sup, repo = _setup([_sweep_row("aaaaaaaaaaa", "deleting")], [])
    sup.limits = httpx.Response(503, json={"detail": "x"})
    sup.listing = httpx.ConnectError("down")
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values()) and repo.events == []


async def test_an_empty_list_while_rows_say_running_touches_nothing() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "deleting")]
    deps, sup, repo = _setup(rows, [])
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values()) and repo.events == []
    assert sup.calls("DELETE") == []


async def test_an_exited_or_vanished_sandbox_is_lost() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "running")]
    containers = [_c("aaaaaaaaaaa", state="exited"), _c("aaaaaaaaaaa", role="gw")]
    deps, _, repo = _setup(rows, containers)
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert repo.rows["aaaaaaaaaaa"].state == "lost" and repo.hashes["aaaaaaaaaaa"] is None


async def test_idle_lifetime_and_a_stale_build_stop_a_session() -> None:
    rows = [
        _sweep_row("aaaaaaaaaaa", "running", active=NOW - timedelta(hours=13)),
        _sweep_row("bbbbbbbbbbb", "running", started_at=NOW - timedelta(hours=73)),
        _sweep_row("ccccccccccc", "running"),
    ]
    containers = [_c("aaaaaaaaaaa"), _c("bbbbbbbbbbb"), _c("ccccccccccc")]
    deps, sup, repo = _setup(rows, containers)
    sup.status = httpx.Response(200, json={"state": "running", "build_label_current": False})
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["stopped"] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    assert [repo.rows[s].stopped_reason for s in done["stopped"]] == ["idle", "lifetime", "update"]


async def test_owner_limits_set_the_idle_and_lifetime_windows() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running", active=NOW - timedelta(hours=13))]
    deps, _, _ = _setup(rows, [_c("aaaaaaaaaaa")], limits=CoderSettings(idle_stop_h=24))
    assert (await bookkeeping.sweep_sessions(deps, now=NOW))["stopped"] == []


async def test_an_unreadable_status_stops_nothing() -> None:
    deps, sup, _ = _setup([_sweep_row("aaaaaaaaaaa", "running")], [_c("aaaaaaaaaaa")])
    sup.status = httpx.Response(502, json={"detail": "x"})
    assert (await bookkeeping.sweep_sessions(deps, now=NOW))["stopped"] == []


async def test_stopped_rows_lose_their_containers_deleting_rows_their_disk() -> None:
    rows = [
        _sweep_row("aaaaaaaaaaa", "stopped"),
        _sweep_row("bbbbbbbbbbb", "lost"),
        _sweep_row("ccccccccccc", "deleting"),
        _sweep_row("ddddddddddd", "stopped"),  # nothing left to remove
    ]
    containers = [_c("aaaaaaaaaaa", state="exited"), _c("bbbbbbbbbbb", role="gw")]
    deps, sup, repo = _setup(rows, containers)
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["removed"] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert done["deleted"] == ["ccccccccccc"] and repo.rows["ccccccccccc"].state == "deleted"
    assert [r.url.path for r in sup.calls("DELETE")] == ["/coder/session/ccccccccccc"]


async def test_failed_removals_are_retried_next_sweep() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "stopped"), _sweep_row("ccccccccccc", "deleting")]
    deps, sup, repo = _setup(rows, [_c("aaaaaaaaaaa")])
    sup.stop = httpx.Response(502, json={"detail": "x"})
    sup.delete = httpx.Response(502, json={"detail": "x"})
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["removed"] == [] and done["deleted"] == []
    assert repo.rows["ccccccccccc"].state == "deleting"


async def test_a_container_with_no_row_is_stopped_never_its_disk() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running")]
    containers = [_c("aaaaaaaaaaa"), _c("zzzzzzzzzzz"), _c("yyyyyyyyyyy", kind="smoke")]
    deps, sup, _ = _setup(rows, containers)
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["orphans"] == ["zzzzzzzzzzz"]
    assert [r.url.path for r in sup.calls("POST", "/stop")] == ["/coder/session/zzzzzzzzzzz/stop"]
    assert sup.calls("DELETE") == []
    sup.stop = httpx.Response(502, json={"detail": "x"})
    assert (await bookkeeping.sweep_sessions(deps, now=NOW))["orphans"] == []


async def test_at_most_five_removals_a_sweep() -> None:
    sids = [f"{c}" * 11 for c in "abcdefg"]
    rows = [_sweep_row(s, "deleting") for s in sids]
    orphans = [_c("zzzzzzzzzzz")]
    deps, sup, _ = _setup(rows, orphans)
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert len(done["deleted"]) == 5 and done["orphans"] == []
    assert len(sup.calls("DELETE")) == 5


async def test_a_stale_create_is_lost_and_a_live_one_skipped() -> None:
    rows = [
        _sweep_row("aaaaaaaaaaa", "creating", created_at=NOW - timedelta(minutes=30)),
        _sweep_row("bbbbbbbbbbb", "creating"),
        _sweep_row("ccccccccccc", "deleting"),
    ]
    reg = CoderRegistry()
    deps, sup, repo = _setup(rows, [_c("xxxxxxxxxxx")], registry=reg)
    lock = reg.sid_lock("ccccccccccc")
    async with lock:
        done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["aaaaaaaaaaa"] and done["deleted"] == []
    assert repo.rows["bbbbbbbbbbb"].state == "creating"


async def test_run_sweeps_runs_the_session_sweep_first_and_survives_failures() -> None:
    order: list[str] = []
    slept: list[float] = []

    async def sessions() -> None:
        order.append("sessions")
        raise RuntimeError("boom")

    async def list_coder() -> dict[str, Any]:
        order.append("list")
        raise RuntimeError("down")

    async def sleep(s: float) -> None:
        slept.append(s)
        raise asyncio.CancelledError

    class _Ledger:
        async def coder_rows(self) -> list[Any]:
            return []

    with contextlib.suppress(asyncio.CancelledError):
        await bookkeeping.run_sweeps(
            _Ledger(),  # type: ignore[arg-type]
            list_coder,
            CoderRegistry(),
            sessions=sessions,
            sleep=sleep,
        )
    assert order == ["sessions", "list"] and slept == [bookkeeping.SWEEP_INTERVAL_S]


async def test_limits_are_pushed_with_the_owner_values() -> None:
    deps, sup, _ = _setup([], [], limits=CoderSettings(max_live=4, disk_gb=10, disk_total_gb=50))
    await bookkeeping.sweep_sessions(deps, now=NOW)
    sent = json.loads(sup.calls("POST", "/coder/limits")[0].read())
    assert sent == {"max_live": 4, "disk_gb": 10, "disk_total_gb": 50}
