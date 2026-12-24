"""The api's Coder background work (CODER_SESSIONS_PLAN §3 Egress and Bookkeeping, C1):
the token registry, the public-address task that keeps coder-egress's ACL current (fail
closed on a failed lookup or a change), and the orphan sweep that releases a `coder:<sid>`
ledger row with no running sandbox — and never one being created, or after a failed list."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from jbrain import external_calls
from jbrain.coder import bookkeeping, public_address
from jbrain.coder.public_address import PublicAddress, parse_trace
from jbrain.coder.registry import (
    SID_RE,
    TOKEN_RE,
    CoderRegistry,
    CoderSession,
    CoderStats,
    digest,
    new_sid,
    new_token,
)
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import CoderRow

# --- registry ------------------------------------------------------------------------------


def test_tokens_and_sids_have_the_shapes_the_supervisor_validates() -> None:
    sid, token = new_sid(), new_token()
    assert SID_RE.fullmatch(sid) and TOKEN_RE.fullmatch(token)
    assert len(token) == 43


def test_registry_keeps_only_a_digest_and_revokes() -> None:
    reg = CoderRegistry()
    token = new_token()
    session = CoderSession(sid="abcdefghijk", model="m")
    reg.register(token, session)
    assert token not in str(reg._by_digest) and digest(token) in reg._by_digest
    assert reg.lookup(token) is session
    assert reg.lookup("short") is None
    reg.revoke(token)
    assert reg.lookup(token) is None
    with pytest.raises(ValueError):
        reg.register("bad", session)
    with pytest.raises(ValueError):
        reg.register(token, CoderSession(sid="UPPER", model="m"))


async def test_sid_locks_are_shared_and_dropped_only_when_free() -> None:
    reg = CoderRegistry()
    lock = reg.sid_lock("abcdefghijk")
    assert reg.sid_lock("abcdefghijk") is lock
    async with lock:
        reg.drop_sid_lock("abcdefghijk")
        assert reg.sid_lock("abcdefghijk") is lock
    reg.drop_sid_lock("abcdefghijk")
    reg.drop_sid_lock("nothere0000")
    assert reg.sid_lock("abcdefghijk") is not lock


def test_stats_as_dict() -> None:
    stats = CoderStats(completions=2)
    assert stats.as_dict()["completions"] == 2 and stats.as_dict()["usage"] == []


# --- the public address ------------------------------------------------------------------


def test_parse_trace() -> None:
    assert parse_trace("fl=1\nip=203.0.113.9\nts=1") is None  # documentation range: not global
    assert parse_trace("h=x\nip=8.8.8.8\n") == "8.8.8.8"
    assert parse_trace("ip=2606:4700::1111\n") == "2606:4700::1111"
    assert parse_trace("ip=192.168.1.4\n") is None
    assert parse_trace("ip=nope\n") is None
    assert parse_trace("no ip here") is None


class Acl:
    def __init__(self) -> None:
        self.pushes: list[tuple[list[str], bool]] = []
        self.fail = False

    async def push(self, ips: list[str], open_: bool) -> None:
        self.pushes.append((ips, open_))
        if self.fail:
            raise RuntimeError("supervisor down")


def _fetcher(answers: list[str | Exception]) -> Any:
    async def fetch() -> str:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return fetch


async def test_a_known_address_opens_egress_and_is_re_pushed_each_tick() -> None:
    acl = Acl()
    addr = PublicAddress(acl.push, _fetcher(["ip=8.8.8.8\n", "ip=8.8.8.8\n"]))
    assert not addr.known
    await addr.tick()
    await addr.tick()
    assert addr.ip == "8.8.8.8" and addr.known
    assert acl.pushes == [(["8.8.8.8"], True), (["8.8.8.8"], True)]


async def test_a_change_closes_egress_before_opening_on_the_new_address() -> None:
    acl = Acl()
    addr = PublicAddress(acl.push, _fetcher(["ip=8.8.8.8\n", "ip=1.1.1.1\n"]))
    await addr.tick()
    await addr.tick()
    assert acl.pushes[1:] == [(["8.8.8.8", "1.1.1.1"], False), (["1.1.1.1"], True)]
    assert addr.ip == "1.1.1.1"


async def test_a_failed_lookup_closes_egress_and_forgets_the_address() -> None:
    acl = Acl()
    addr = PublicAddress(acl.push, _fetcher(["ip=8.8.8.8\n", OSError("down"), "garbage"]))
    await addr.tick()
    await addr.tick()
    assert not addr.known and acl.pushes[-1] == (["8.8.8.8"], False)
    await addr.tick()
    assert acl.pushes[-1] == (["8.8.8.8"], False)


async def test_a_failed_push_leaves_the_address_unknown() -> None:
    acl = Acl()
    acl.fail = True
    addr = PublicAddress(acl.push, _fetcher(["ip=8.8.8.8\n", OSError("x")]))
    await addr.tick()
    assert not addr.known
    await addr.tick()  # the close fails too; still unknown, nothing raised
    assert not addr.known
    fresh = PublicAddress(acl.push, _fetcher([OSError("x")]))
    await fresh.tick()
    assert acl.pushes[-1] == ([], False)


async def test_run_ticks_on_its_interval() -> None:
    acl = Acl()
    addr = PublicAddress(acl.push, _fetcher(["ip=8.8.8.8\n", "ip=8.8.8.8\n"]))
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)
        if len(slept) == 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await addr.run(sleep=sleep)
    assert slept == [public_address.INTERVAL_S] * 2


async def test_fetch_trace_goes_through_coder_egress(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    seen: dict[str, Any] = {}

    class _Client:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

        async def __aenter__(self) -> _Client:
            return self

        async def __aexit__(self, *a: object) -> None:
            return None

        async def get(self, url: str) -> httpx.Response:
            seen["url"] = url
            return httpx.Response(200, text="ip=8.8.8.8\n", request=httpx.Request("GET", url))

    monkeypatch.setattr(public_address.httpx, "AsyncClient", _Client)
    assert await public_address.fetch_trace() == "ip=8.8.8.8\n"
    transport = seen["transport"]
    # Through coder-egress, and left out of the outside-call record (it is a probe).
    proxy = transport._pool._proxy_url
    assert (proxy.host, proxy.port) == (b"coder-egress", 3128)
    assert external_calls._untracked(transport)
    assert seen["url"] == "https://cloudflare.com/cdn-cgi/trace"


# --- the orphan sweep ----------------------------------------------------------------------

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


class Ledger:
    def __init__(self, rows: list[CoderRow]) -> None:
        self.rows = rows
        self.released: list[str] = []

    async def coder_rows(self) -> list[CoderRow]:
        return list(self.rows)

    async def discharge(self, instance_id: str | None) -> None:
        assert instance_id is not None
        self.released.append(instance_id)


def _row(sid: str, phase: Phase, age_min: float = 1) -> CoderRow:
    return CoderRow(
        instance_id=f"id-{sid}",
        served_model=f"coder:{sid}",
        phase=phase,
        phase_at=NOW - timedelta(minutes=age_min),
    )


def _listing(*sids: str, state: str = "running") -> Any:
    async def list_coder() -> dict[str, Any]:
        return {
            "containers": [{"sid": s, "state": state} for s in sids] + [5, {"state": "running"}],
            "networks": [],
        }

    return list_coder


async def test_sweep_releases_resident_and_stale_planned_rows_with_no_sandbox() -> None:
    ledger = Ledger(
        [
            _row("aaaaaaaaaaa", Phase.RESIDENT),  # running: kept
            _row("bbbbbbbbbbb", Phase.RESIDENT),  # gone: released
            _row("ccccccccccc", Phase.PLANNED, 5),  # being created: kept
            _row("ddddddddddd", Phase.PLANNED, 30),  # a create that died: released
            _row("eeeeeeeeeee", Phase.STARTING),  # not this sweep's phase: kept
        ]
    )
    released = await bookkeeping.sweep_orphans(
        ledger,  # type: ignore[arg-type]
        _listing("aaaaaaaaaaa"),
        CoderRegistry(),
        now=NOW,
    )
    assert released == ["id-bbbbbbbbbbb", "id-ddddddddddd"]


async def test_an_empty_successful_list_is_authoritative() -> None:
    ledger = Ledger([_row("bbbbbbbbbbb", Phase.RESIDENT)])
    out = await bookkeeping.sweep_orphans(ledger, _listing(), CoderRegistry(), now=NOW)  # type: ignore[arg-type]
    assert out == ["id-bbbbbbbbbbb"]


async def test_an_exited_container_is_not_running() -> None:
    ledger = Ledger([_row("bbbbbbbbbbb", Phase.RESIDENT)])
    out = await bookkeeping.sweep_orphans(
        ledger,  # type: ignore[arg-type]
        _listing("bbbbbbbbbbb", state="exited"),
        CoderRegistry(),
        now=NOW,
    )
    assert out == ["id-bbbbbbbbbbb"]


async def test_a_failed_list_touches_nothing() -> None:
    async def broken() -> dict[str, Any]:
        raise RuntimeError("supervisor down")

    ledger = Ledger([_row("bbbbbbbbbbb", Phase.RESIDENT)])
    assert await bookkeeping.sweep_orphans(ledger, broken, CoderRegistry(), now=NOW) == []  # type: ignore[arg-type]
    assert ledger.released == []


async def test_a_live_smoke_or_a_create_in_progress_is_never_released() -> None:
    reg = CoderRegistry()
    reg.live_smokes.add("bbbbbbbbbbb")
    ledger = Ledger([_row("bbbbbbbbbbb", Phase.RESIDENT), _row("ccccccccccc", Phase.PLANNED, 99)])
    async with reg.sid_lock("ccccccccccc"):
        out = await bookkeeping.sweep_orphans(ledger, _listing(), reg, now=NOW)  # type: ignore[arg-type]
    assert out == [] and ledger.released == []


async def test_a_create_that_lands_while_the_sweep_waits_is_seen_under_the_lock() -> None:
    """The interleaving the per-sid lock exists for: the listing predates the create, but the
    smoke registers itself before it releases the sid lock, so the sweep sees it."""
    reg = CoderRegistry()
    ledger = Ledger([_row("bbbbbbbbbbb", Phase.RESIDENT)])

    async def listing_then_create() -> dict[str, Any]:
        reg.live_smokes.add("bbbbbbbbbbb")
        return {"containers": [], "networks": []}

    out = await bookkeeping.sweep_orphans(ledger, listing_then_create, reg, now=NOW)  # type: ignore[arg-type]
    assert out == []


async def test_run_sweeps_survives_a_failed_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    async def sweep(*a: object, **k: object) -> list[str]:
        calls.append(1)
        raise RuntimeError("db down")

    monkeypatch.setattr(bookkeeping, "sweep_orphans", sweep)
    slept: list[float] = []

    async def sleep(s: float) -> None:
        slept.append(s)
        if len(slept) == 2:
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await bookkeeping.run_sweeps(None, None, CoderRegistry(), sleep=sleep)  # type: ignore[arg-type]
    assert calls == [1, 1] and slept == [bookkeeping.SWEEP_INTERVAL_S] * 2


# --- wiring --------------------------------------------------------------------------------


async def test_the_coder_tasks_start_only_where_a_sandbox_can_run() -> None:
    from types import SimpleNamespace

    from jbrain.coder.runner import CoderRunner
    from jbrain.coder.sessions import CoderDeps
    from jbrain.coder.web_tools import CoderFetcher
    from jbrain.main import _start_coder_tasks

    state = SimpleNamespace(
        supervisor_client=object(),
        coder_registry=CoderRegistry(),
        session_maker=object(),
        settings_store=object(),
        agent_runlog=object(),
        agent_transcript=object(),
        live_turns={},
        run_bus=None,
    )
    app = SimpleNamespace(state=state)
    off = SimpleNamespace(supervisor_token="", local_llm_enabled=True)
    assert _start_coder_tasks(app, off, None) == []  # type: ignore[arg-type]
    assert not hasattr(state, "coder_public_address") and not hasattr(state, "coder_deps")
    # The session-token fallback is wired whatever the box: it only ever reads the table.
    assert callable(state.coder_token_lookup)
    on = SimpleNamespace(
        supervisor_token="sek",
        local_llm_enabled=True,
        coder_secrets_dir="/nonexistent",
        searxng_url="http://searxng:8080",
    )
    tasks = _start_coder_tasks(app, on, None)  # type: ignore[arg-type]
    # The runner's boot and update watch, the address lookup and the sweep.
    assert len(tasks) == 4 and isinstance(state.coder_public_address, PublicAddress)
    assert isinstance(state.coder_deps, CoderDeps)
    assert isinstance(state.coder_runner, CoderRunner)
    assert isinstance(state.coder_web.fetcher, CoderFetcher)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
