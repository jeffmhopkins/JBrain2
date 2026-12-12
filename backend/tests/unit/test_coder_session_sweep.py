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
        "/coder/egress_modes",
    ]
    assert repo.events == []


async def test_a_failed_list_touches_nothing_even_when_limits_fail() -> None:
    deps, sup, repo = _setup([_sweep_row("aaaaaaaaaaa", "deleting")], [])
    sup.limits = httpx.Response(503, json={"detail": "x"})
    sup.listing = httpx.ConnectError("down")
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values()) and repo.events == []
    # The modes are re-pushed all the same: they need only the rows.
    assert len(sup.calls("POST", "/coder/egress_modes")) == 1


async def test_an_empty_list_while_rows_say_running_touches_nothing() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "deleting")]
    deps, sup, repo = _setup(rows, [])
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values()) and repo.events == []
    assert sup.calls("DELETE") == []
    (push,) = sup.calls("POST", "/coder/egress_modes")
    assert [e["sid"] for e in json.loads(push.content)["sessions"]] == ["aaaaaaaaaaa"]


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
    old = NOW - timedelta(minutes=30)
    rows = [
        # A first create has no `started_at` until it runs.
        _sweep_row("aaaaaaaaaaa", "creating", created_at=old, started_at=None),
        _sweep_row("bbbbbbbbbbb", "creating", started_at=None),
        _sweep_row("ccccccccccc", "deleting"),
        # Stranded by an api restart with its containers up: still lost, still stopped.
        _sweep_row("ddddddddddd", "creating", created_at=old, started_at=None),
        # A launch is building it (its lock is held): never touched, however old.
        _sweep_row("eeeeeeeeeee", "creating", created_at=old, started_at=None),
        # A stopped session started again: its timeout runs from the start, not the create.
        _sweep_row("fffffffffff", "creating", created_at=old - timedelta(days=3)),
        _sweep_row("ggggggggggg", "creating", created_at=old - timedelta(days=3), started_at=old),
    ]
    reg = CoderRegistry()
    containers = [_c("xxxxxxxxxxx"), _c("ddddddddddd"), _c("ddddddddddd", role="gw")]
    deps, sup, repo = _setup(rows, containers, registry=reg)
    async with reg.sid_lock("ccccccccccc"), reg.sid_lock("eeeeeeeeeee"):
        done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["aaaaaaaaaaa", "ddddddddddd", "ggggggggggg"]
    assert done["deleted"] == []
    assert repo.rows["bbbbbbbbbbb"].state == "creating"
    assert repo.rows["fffffffffff"].state == "creating"
    assert repo.rows["eeeeeeeeeee"].state == "creating"
    assert repo.hashes["ddddddddddd"] is None and repo.rows["ddddddddddd"].relay_generation == 1
    stops = [r.url.path for r in sup.calls("POST", "/stop")]
    assert "/coder/session/aaaaaaaaaaa/stop" in stops
    assert "/coder/session/ddddddddddd/stop" in stops
    assert "/coder/session/eeeeeeeeeee/stop" not in stops


async def test_a_stale_create_whose_teardown_fails_is_still_lost() -> None:
    old = NOW - timedelta(minutes=30)
    stale = _sweep_row("aaaaaaaaaaa", "creating", created_at=old, started_at=None)
    deps, sup, repo = _setup([stale], [])
    sup.stop = httpx.Response(502, json={"detail": "x"})
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["aaaaaaaaaaa"] and repo.rows["aaaaaaaaaaa"].state == "lost"


async def test_rows_are_read_before_the_list() -> None:
    """A row read after the list could be a session that started since: it would look lost."""
    order: list[str] = []
    deps, sup, repo = _setup([_sweep_row("aaaaaaaaaaa", "running")], [_c("aaaaaaaaaaa")])
    real = repo.sweep_rows

    async def rows() -> list[cs.SweepRow]:
        order.append("list seen" if sup.calls("GET", "/coder/list") else "rows first")
        return await real()

    repo.sweep_rows = rows  # type: ignore[method-assign]
    await bookkeeping.sweep_sessions(deps, now=NOW)
    assert order[0] == "rows first"


async def test_a_row_started_after_the_listing_is_skipped() -> None:
    later = NOW + timedelta(seconds=5)
    rows = [
        _sweep_row("aaaaaaaaaaa", "running", started_at=later),
        _sweep_row("bbbbbbbbbbb", "running"),
    ]
    deps, _, repo = _setup(rows, [_c("bbbbbbbbbbb")])
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == [] and repo.rows["aaaaaaaaaaa"].state == "running"


async def test_a_container_whose_row_appeared_after_the_first_read_is_not_an_orphan() -> None:
    deps, sup, repo = _setup([], [_c("aaaaaaaaaaa")])
    reads: list[int] = []

    async def rows() -> list[cs.SweepRow]:
        reads.append(1)
        return [] if len(reads) == 1 else [_sweep_row("aaaaaaaaaaa", "creating")]

    repo.sweep_rows = rows  # type: ignore[method-assign]
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["orphans"] == [] and sup.calls("POST", "/stop") == []


async def test_a_container_whose_launch_holds_its_lock_is_not_an_orphan() -> None:
    reg = CoderRegistry()
    deps, sup, _ = _setup([], [_c("aaaaaaaaaaa")], registry=reg)
    async with reg.sid_lock("aaaaaaaaaaa"):
        done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["orphans"] == [] and sup.calls("POST", "/stop") == []


async def test_a_row_that_changed_since_the_read_is_skipped() -> None:
    """The owner stopped it between the sweep's read and its lock: no `lost` over `stopped`."""
    deps, _, repo = _setup([], [_c("bbbbbbbbbbb", state="exited")])
    repo.rows["aaaaaaaaaaa"] = _row("stopped", sid="aaaaaaaaaaa")
    repo.sweep = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "running")]
    repo.rows["bbbbbbbbbbb"] = _row("running", sid="bbbbbbbbbbb")
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["bbbbbbbbbbb"] and repo.rows["aaaaaaaaaaa"].state == "stopped"
    assert deps.registry._sid_locks == {}


async def test_an_orphan_sweep_leaves_no_lock_behind() -> None:
    reg = CoderRegistry()
    deps, sup, _ = _setup([], [_c("aaaaaaaaaaa"), _c("bbbbbbbbbbb")], registry=reg)
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["orphans"] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert reg._sid_locks == {} and reg._sid_users == {}


async def test_an_unknown_disk_list_is_not_an_empty_one() -> None:
    """`disks: null` (the supervisor's disk helper failed) leaves the container work intact."""
    rows = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "running")]
    deps, sup, repo = _setup(rows, [_c("aaaaaaaaaaa")])
    sup.listing = httpx.Response(
        200, json={"containers": [_c("aaaaaaaaaaa")], "networks": [], "disks": None}
    )
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert done["lost"] == ["bbbbbbbbbbb"] and repo.rows["aaaaaaaaaaa"].state == "running"


async def test_a_malformed_disk_list_fails_the_list() -> None:
    rows = [_sweep_row("aaaaaaaaaaa", "running"), _sweep_row("bbbbbbbbbbb", "running")]
    deps, sup, repo = _setup(rows, [])
    sup.listing = httpx.Response(
        200, json={"containers": [_c("bbbbbbbbbbb")], "networks": [], "disks": "x"}
    )
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values()) and repo.events == []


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


async def test_the_sweep_re_pushes_the_network_modes_from_the_rows() -> None:
    rows = [
        _sweep_row("aaaaaaaaaaa", "running"),
        cs.SweepRow(
            sid="bbbbbbbbbbb",
            owner_id=OWNER,
            state="creating",
            model="m",
            created_at=NOW,
            started_at=None,
            last_owner_activity_at=NOW,
            network_mode="web",
        ),
        _sweep_row("ccccccccccc", "stopped"),
    ]
    deps, sup, _ = _setup(rows, [_c("aaaaaaaaaaa")])
    await bookkeeping.sweep_sessions(deps, now=NOW)
    (push,) = sup.calls("POST", "/coder/egress_modes")
    sessions = json.loads(push.content)["sessions"]
    # Every live row, stopped ones never: a stopped session's gateway is in no list.
    assert [(e["sid"], e["mode"]) for e in sessions] == [
        ("aaaaaaaaaaa", "code"),
        ("bbbbbbbbbbb", "web"),
    ]
    assert "github.com" in sessions[0]["hosts"]


async def test_a_failed_mode_push_does_not_fail_the_sweep() -> None:
    deps, sup, _ = _setup([_sweep_row("aaaaaaaaaaa", "running")], [_c("aaaaaaaaaaa")])
    sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
    done = await bookkeeping.sweep_sessions(deps, now=NOW)
    assert all(v == [] for v in done.values())
    assert sup.calls("POST", "/coder/egress_modes")
