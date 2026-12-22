"""Coder sessions on the api side (CODER_SESSIONS_PLAN §3, §5 C2): input validation (a security
path: the repo URL, the branch, the gateway address the api will dial with its relay secret),
and the lifecycle against fakes: create refuses fast and writes both rows; launch reserves
before the supervisor builds anything, and every failure revokes, tears down and releases;
stop revokes BEFORE it tears down; delete leaves the disk to the sweep. No network, no DB."""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

from jbrain.coder import sessions as cs
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.registry import CoderRegistry
from jbrain.coder.secrets import RelayKey, relay_secret, token_hash
from jbrain.db.session import SessionContext
from jbrain.llm import engine as engines
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import CoderRow
from jbrain.llm.residency import ResidencyError
from jbrain.settings_store import CoderSettings

pytestmark = pytest.mark.usefixtures("legacy_models", "legacy_engines")

MODEL = "qwen3.8-flash-next"
OWNER = "00000000-0000-0000-0000-000000000001"
CTX = cs.owner_ctx(OWNER)
GW_IP = "10.230.0.40"
KEY = bytes(range(32))
URL = "https://github.com/acme/app.git"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

# --- validation ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        URL,
        "https://github.com/acme/app",
        "https://gitlab.example.org:443/group/sub/repo.git",
        "https://codeberg.org/a_b/c~d+e@v1",
    ],
)
def test_public_https_urls_pass(url: str) -> None:
    assert cs.validate_repo_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "",
        "x" * 2001,
        "http://github.com/a/b",
        "git@github.com:a/b.git",
        "ssh://github.com/a/b",
        "file:///etc/passwd",
        "https://user:pw@github.com/a/b",
        "https://token@github.com/a/b",
        "https://github.com/a/b?x=1",
        "https://github.com/a/b?",
        "https://github.com/a/b#frag",
        "https://github.com/a/b#",
        "https://github.com:8443/a/b",
        "https://github.com:99999/a/b",
        "https://[::1]/a/b",
        "https://127.0.0.1/a/b",
        "https://10.230.0.2/a",
        "https://localhost/a",
        "https://-bad.com/a",
        "https:///a/b",
        "https://github.com/a/%2e%2e/b",
        "https://github.com/a/../../b",
        "https://github.com/a b",
        "https://github.com/a\\b",
        "https://github.com/a\nb",
    ],
)
def test_everything_else_is_refused(url: str) -> None:
    with pytest.raises(cs.CoderRefused) as info:
        cs.validate_repo_url(url)
    assert info.value.status == 422


def test_a_non_string_url_is_refused() -> None:
    with pytest.raises(cs.CoderRefused):
        cs.validate_repo_url(None)  # type: ignore[arg-type]


@pytest.mark.parametrize("branch", ["main", "feature/x-1", "v1.2.3", "a_b"])
def test_branches(branch: str) -> None:
    assert cs.validate_branch(branch) == branch


@pytest.mark.parametrize("branch", ["", "-x", "--upload-pack=evil", "a b", "a;b", "x" * 201, 3])
def test_bad_branches(branch: Any) -> None:
    with pytest.raises(cs.CoderRefused):
        cs.validate_branch(branch)


def test_gateway_base_dials_only_a_gateway_on_coder_core() -> None:
    assert cs.gateway_base(GW_IP) == f"http://{GW_IP}:8090"
    for bad in (
        None,
        5,
        "nope",
        "10.230.0.1",
        "10.230.0.2",
        "10.230.0.3",
        "10.230.0.255",
        "172.17.0.1",
        "10.230.000.40",
        "::ffff:10.230.0.40",
        "2001:db8::1",
    ):
        with pytest.raises(cs.CoderRefused) as info:
            cs.gateway_base(bad)
        assert info.value.status == 502


def test_public_hides_the_address_and_generation() -> None:
    row = _row("running", turn=NOW)
    out = row.public()
    assert "gateway_ip" not in out and "relay_generation" not in out
    assert out["turn_open_until"] == NOW.isoformat() and out["started_at"] is None


# --- fakes -------------------------------------------------------------------------------------


def _row(
    state: str = "creating",
    *,
    sid: str = "abcdefghijk",
    model: str = MODEL,
    turn: datetime | None = None,
) -> cs.SandboxRow:
    return cs.SandboxRow(
        sid=sid,
        owner_id=OWNER,
        session_id="11111111-1111-1111-1111-111111111111",
        state=state,
        repo_url=URL,
        branch="main",
        model=model,
        relay_generation=0,
        gateway_ip=None,
        turn_open_until=turn,
        created_at=NOW,
        last_owner_activity_at=NOW,
        started_at=None,
        stopped_reason=None,
    )


class FakeRepo:
    def __init__(self, rows: list[cs.SandboxRow] | None = None) -> None:
        self.rows: dict[str, cs.SandboxRow] = {r.sid: r for r in rows or []}
        self.hashes: dict[str, bytes | None] = {}
        self.events: list[tuple[str, str]] = []
        self.sweep: list[cs.SweepRow] = []
        self.touched: list[str] = []
        self.vanish_on_set = False

    async def insert(self, ctx: SessionContext, **kw: Any) -> cs.SandboxRow:
        row = replace(
            _row(sid=kw["sid"], model=kw["model"], turn=kw["turn_open_until"]),
            repo_url=kw["repo_url"],
            branch=kw["branch"],
            network_mode=kw.get("network_mode", "code"),
            extra_hosts=kw.get("extra_hosts", ()),
            desktop=kw.get("desktop", False),
        )
        self.rows[row.sid] = row
        self.hashes[row.sid] = kw["model_token_hash"]
        self.events.append(("insert", row.sid))
        return row

    async def get(self, ctx: SessionContext, sid: str) -> cs.SandboxRow | None:
        return self.rows.get(sid)

    async def list(self, ctx: SessionContext) -> list[cs.SandboxRow]:
        return [r for r in self.rows.values() if r.state != "deleted"]

    async def mark_running(self, ctx: SessionContext, sid: str, gateway_ip: str) -> int:
        if self.rows[sid].state != "creating":
            return 0
        self.rows[sid] = replace(self.rows[sid], state="running", gateway_ip=gateway_ip)
        self.events.append(("running", sid))
        return 1

    async def restart(
        self,
        ctx: SessionContext,
        sid: str,
        model_token_hash: bytes,
        desktop: bool | None = None,
    ) -> cs.SandboxRow | None:
        row = self.rows.get(sid)
        if row is None or row.state != "stopped":
            return None
        self.rows[sid] = replace(
            row,
            state="creating",
            stopped_reason=None,
            started_at=NOW,
            desktop=row.desktop if desktop is None else desktop,
        )
        self.hashes[sid] = model_token_hash
        self.events.append(("restart", sid))
        return self.rows[sid]

    async def revoke(
        self, ctx: SessionContext, sid: str, *, state: str, reason: str, only_live: bool = False
    ) -> None:
        row = self.rows[sid]
        if only_live and row.state not in cs.LIVE_STATES:
            return
        self.rows[sid] = replace(
            row,
            state=state,
            stopped_reason=reason,
            relay_generation=row.relay_generation + 1,
            gateway_ip=None,
            turn_open_until=None,
        )
        self.hashes[sid] = None
        self.events.append(("revoke", sid))

    async def set_state(self, ctx: SessionContext, sid: str, state: str) -> None:
        self.rows[sid] = replace(self.rows[sid], state=state)
        self.events.append((state, sid))

    async def touch(self, ctx: SessionContext, sid: str) -> None:
        self.touched.append(sid)

    async def set_network(
        self, ctx: SessionContext, sid: str, mode: str, extra_hosts: tuple[str, ...]
    ) -> cs.SandboxRow | None:
        if sid not in self.rows or self.vanish_on_set:
            return None
        self.rows[sid] = replace(self.rows[sid], network_mode=mode, extra_hosts=extra_hosts)
        self.events.append(("network", sid))
        return self.rows[sid]

    # --- the runner's (C3) ---

    async def by_session(self, ctx: SessionContext, session_id: str) -> cs.SandboxRow | None:
        live = [
            r for r in self.rows.values() if r.session_id == session_id and r.state != "deleted"
        ]
        return live[-1] if live else None

    async def open_turn(
        self, ctx: SessionContext, sid: str, *, start_seq: int, until: datetime
    ) -> int:
        row = self.rows.get(sid)
        if row is None or row.state != "running":
            return 0
        self.rows[sid] = replace(row, turn_start_seq=start_seq, turn_open_until=until)
        self.events.append(("open_turn", sid))
        return 1

    async def set_turn_open_until(self, ctx: SessionContext, sid: str, until: datetime) -> None:
        self.rows[sid] = replace(self.rows[sid], turn_open_until=until)
        self.events.append(("extend", sid))

    async def close_turn(self, ctx: SessionContext, sid: str, grace_until: datetime) -> None:
        self.rows[sid] = replace(self.rows[sid], turn_start_seq=None, turn_open_until=grace_until)
        self.events.append(("close_turn", sid))

    async def set_acp_session(self, ctx: SessionContext, sid: str, acp_id: str | None) -> None:
        self.rows[sid] = replace(self.rows[sid], acp_session_id=acp_id)

    async def sweep_rows(self) -> list[cs.SweepRow]:
        if self.sweep:
            return list(self.sweep)
        # Derived from the rows, as the database's own function is.
        return [
            cs.SweepRow(
                sid=r.sid,
                owner_id=r.owner_id,
                state=r.state,
                model=r.model,
                created_at=r.created_at,
                started_at=r.started_at,
                last_owner_activity_at=r.last_owner_activity_at,
                network_mode=r.network_mode,
                extra_hosts=r.extra_hosts,
                repo_url=r.repo_url,
            )
            for r in self.rows.values()
            if r.state != "deleted"
        ]


class Sup:
    """The supervisor's C2 routes, scripted per path."""

    def __init__(self) -> None:
        self.create: httpx.Response | Exception = httpx.Response(
            201, json={"sid": "x", "gateway_ip": GW_IP, "sandbox_ip": "10.231.0.3", "created": True}
        )
        self.stop: httpx.Response | Exception = httpx.Response(200, json={"stopped": True})
        self.delete: httpx.Response | Exception = httpx.Response(200, json={"deleted": True})
        self.status: httpx.Response | Exception = httpx.Response(
            200, json={"state": "running", "build_label_current": True}
        )
        self.listing: httpx.Response | Exception = httpx.Response(
            200, json={"containers": [], "networks": [], "disks": []}
        )
        self.limits: httpx.Response = httpx.Response(200, json={})
        self.budget: httpx.Response = httpx.Response(200, json={})
        self.modes: httpx.Response | Exception = httpx.Response(200, json={"listed": 1})
        self.seen: list[httpx.Request] = []

    def calls(self, method: str, suffix: str = "") -> list[httpx.Request]:
        return [r for r in self.seen if r.method == method and r.url.path.endswith(suffix)]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        assert request.headers["Authorization"] == "Bearer sek"
        path, method = request.url.path, request.method
        reply: httpx.Response | Exception
        if path == "/coder/session":
            reply = self.create
        elif path == "/coder/limits":
            reply = self.limits
        elif path == "/coder/egress_modes":
            reply = self.modes
        elif path == "/coder/budget":
            reply = self.budget
        elif path == "/coder/list":
            reply = self.listing
        elif path.endswith("/stop"):
            reply = self.stop
        elif method == "DELETE":
            reply = self.delete
        else:
            reply = self.status
        if isinstance(reply, Exception):
            raise reply
        return reply

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url="http://supervisor", transport=httpx.MockTransport(self.handler)
        )


class Residency:
    def __init__(self, refuse: str | None = None, gate: asyncio.Event | None = None) -> None:
        self.refuse = refuse
        self.gate = gate
        self.reserved: list[tuple[str, float]] = []

    async def admit_reservation(self, name: str, *, host_gb: float, device_gb: float) -> str:
        if self.gate is not None:
            await self.gate.wait()
        if self.refuse:
            raise ResidencyError(self.refuse)
        self.reserved.append((name, host_gb))
        return "inst-1"


class Ledger:
    def __init__(self, rows: list[CoderRow] | None = None) -> None:
        self.events: list[tuple[str, object]] = []
        self.rows = rows or []

    async def advance(self, instance_id: str, phase: Phase) -> None:
        self.events.append(("advance", phase))

    async def discharge(self, instance_id: str | None) -> None:
        self.events.append(("discharge", instance_id))

    async def coder_rows(self) -> list[CoderRow]:
        return list(self.rows)


class Address:
    known = True


class Keys:
    def key(self) -> bytes:
        return KEY

    def secret(self, sid: str, generation: int) -> str:
        return relay_secret(KEY, sid, generation)


class Gateway:
    """The gateway's `/relay/cmd`, scripted."""

    def __init__(
        self,
        reply: httpx.Response | Exception | None = None,
        cut: httpx.Response | None = None,
    ) -> None:
        self.reply = reply or httpx.Response(
            200, json={"exit_code": 0, "stdout_tail": "ok", "stderr_tail": "x" * 20000}
        )
        # `/egress/cut`'s own answer, when it is not `reply`.
        self.cut = cut
        self.seen: list[httpx.Request] = []

    def cuts(self) -> list[httpx.Request]:
        return [r for r in self.seen if r.url.path == "/egress/cut"]

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.cut is not None and request.url.path == "/egress/cut":
            return self.cut
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply

    def factory(self, **kw: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self.handler), **kw)


def make_deps(
    sup: Sup | None = None,
    *,
    repo: FakeRepo | None = None,
    engine: str = engines.FLASH_NEXT,
    limits: CoderSettings | None = None,
    gateway: Gateway | None = None,
    **kw: Any,
) -> cs.CoderDeps:
    async def active() -> Any:
        return engine

    async def lim() -> CoderSettings:
        return limits or CoderSettings()

    return cs.CoderDeps(
        repo=repo or FakeRepo(),  # type: ignore[arg-type]
        registry=kw.get("registry", CoderRegistry()),
        residency=kw.get("residency", Residency()),  # type: ignore[arg-type]
        ledger=kw.get("ledger", Ledger()),  # type: ignore[arg-type]
        supervisor=(sup or Sup()).client(),
        token="sek",
        relay_key=Keys(),  # type: ignore[arg-type]
        limits=lim,
        engine=active,
        public_address=kw.get("address", Address()),  # type: ignore[arg-type]
        gateway_client=(gateway or Gateway()).factory,
        recut_after_s=0,
    )


# --- prepare -----------------------------------------------------------------------------------


async def test_prepare_writes_both_rows_with_only_the_token_hash() -> None:
    repo = FakeRepo()
    deps = make_deps(repo=repo)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=URL, branch="dev", model=None, turn_minutes=5
    )
    row = prepared.row
    assert row.model == MODEL and row.branch == "dev" and row.state == "creating"
    assert repo.hashes[row.sid] == token_hash(prepared.model_token)
    assert row.turn_open_until is not None


async def test_prepare_refusals() -> None:
    async def refused(deps: cs.CoderDeps, **kw: Any) -> int:
        args = {"repo_url": URL, "branch": "main", "model": None, **kw}
        with pytest.raises(cs.CoderRefused) as info:
            await cs.prepare(deps, CTX, OWNER, **args)
        return info.value.status

    class Unknown:
        known = False

    assert await refused(make_deps(), repo_url="http://x.org/a") == 422
    assert await refused(make_deps(), branch="-x") == 422
    assert await refused(make_deps(), turn_minutes=500) == 422
    assert await refused(make_deps(address=Unknown())) == 503
    assert await refused(make_deps(address=None)) == 503
    assert await refused(make_deps(ledger=None)) == 503
    assert await refused(make_deps(engine=engines.STANDARD)) == 409
    assert await refused(make_deps(), model="qwen4-35b-a3b") == 409
    # One model at a time: a live session on another model blocks, naming it.
    other = FakeRepo([_row("running", sid="zzzzzzzzzzz", model="other-model")])
    deps = make_deps(repo=other)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.prepare(deps, CTX, OWNER, repo_url=URL, branch="main", model=None)
    assert "zzzzzzzzzzz" in info.value.detail
    # The live cap counts creating and running rows, never stopped ones.
    live = FakeRepo(
        [
            _row("running", sid="aaaaaaaaaaa"),
            _row("creating", sid="bbbbbbbbbbb"),
            _row("stopped", sid="ccccccccccc"),
        ]
    )
    assert await refused(make_deps(repo=live)) == 409
    ok = make_deps(repo=live, limits=CoderSettings(max_live=3))
    await cs.prepare(ok, CTX, OWNER, repo_url=URL, branch="main", model=MODEL)


# --- launch ------------------------------------------------------------------------------------


async def _prepared(deps: cs.CoderDeps) -> cs.Prepared:
    return await cs.prepare(deps, CTX, OWNER, repo_url=URL, branch="main", model=None)


async def test_launch_reserves_creates_and_clones_in_order() -> None:
    sup, ledger, res, gw, repo = Sup(), Ledger(), Residency(), Gateway(), FakeRepo()
    deps = make_deps(sup, ledger=ledger, residency=res, gateway=gw, repo=repo)
    prepared = await _prepared(deps)
    sid = prepared.row.sid
    out = await cs.launch(deps, CTX, prepared)
    assert res.reserved == [(f"coder:{sid}", 6.25)]
    paths = [r.url.path for r in sup.seen]
    # The modes are pushed before the create (the supervisor lists the new gateway from
    # them), and again once the clone has returned, without its allowance.
    assert paths == [
        "/coder/limits",
        "/coder/egress_modes",
        "/coder/session",
        "/coder/egress_modes",
    ]
    assert deps.cloning == set()
    modes = json.loads(sup.seen[1].read())["sessions"]
    assert [(e["sid"], e["mode"]) for e in modes] == [(sid, "code")]
    body = json.loads(sup.seen[2].read())
    assert body == {
        "sid": sid,
        "model_token": prepared.model_token,
        "relay_secret": relay_secret(KEY, sid, 0),
        "model": MODEL,
        # The window OpenCode compacts against: the jcode slot's cap, not a fixed 64k.
        "context": cs.context_window(MODEL),
        "desktop": False,
    }
    assert ledger.events == [("advance", Phase.RESIDENT)]
    assert repo.rows[sid].state == "running" and repo.rows[sid].gateway_ip == GW_IP
    clone = gw.seen[0]
    assert str(clone.url) == f"http://{GW_IP}:8090/relay/cmd"
    assert clone.headers["X-Coder-Relay"] == relay_secret(KEY, sid, 0)
    sent = json.loads(clone.read())
    assert sent["argv"] == [
        "git",
        "clone",
        "--depth",
        "50",
        "--branch",
        "main",
        URL,
        "/home/coder/work",
    ]
    assert out["clone"]["exit_code"] == 0 and len(out["clone"]["stderr_tail"]) == 16 * 1024
    assert deps.registry._sid_locks == {}


async def test_a_refused_reservation_builds_nothing() -> None:
    sup, repo = Sup(), FakeRepo()
    deps = make_deps(sup, repo=repo, residency=Residency("not enough memory beside x"))
    prepared = await _prepared(deps)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, prepared)
    assert info.value.status == 409 and sup.seen == []
    assert repo.rows[prepared.row.sid].state == "stopped"
    assert repo.hashes[prepared.row.sid] is None


async def test_a_supervisor_refusal_releases_without_teardown() -> None:
    sup, ledger, repo = Sup(), Ledger(), FakeRepo()
    sup.create = httpx.Response(409, json={"detail": "live cap", "code": "live_cap"})
    deps = make_deps(sup, ledger=ledger, repo=repo)
    prepared = await _prepared(deps)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, prepared)
    assert info.value.status == 409 and "live cap" in info.value.detail
    assert sup.calls("POST", "/stop") == []
    assert ledger.events == [("discharge", "inst-1")]
    assert repo.rows[prepared.row.sid].stopped_reason.startswith("create failed")  # type: ignore[union-attr]


async def test_a_failed_create_tears_down_then_releases() -> None:
    sup, ledger = Sup(), Ledger()
    sup.create = httpx.Response(500, json={"detail": "boom", "code": "failed"})
    deps = make_deps(sup, ledger=ledger)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, await _prepared(deps))
    assert info.value.status == 502
    assert len(sup.calls("POST", "/stop")) == 1
    assert ledger.events == [("discharge", "inst-1")]


async def test_a_failed_teardown_keeps_the_charge_for_the_sweep() -> None:
    sup, ledger = Sup(), Ledger()
    sup.create = httpx.ReadTimeout("slow")
    sup.stop = httpx.Response(502, json={"detail": "docker down"})
    deps = make_deps(sup, ledger=ledger)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, await _prepared(deps))
    assert info.value.status == 504 and ledger.events == []


async def test_a_gateway_address_off_coder_core_is_never_dialled() -> None:
    sup, ledger, gw = Sup(), Ledger(), Gateway()
    sup.create = httpx.Response(201, json={"gateway_ip": "192.168.1.10"})
    deps = make_deps(sup, ledger=ledger, gateway=gw)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, await _prepared(deps))
    assert info.value.status == 502 and gw.seen == []
    assert len(sup.calls("POST", "/stop")) == 1 and ledger.events == [("discharge", "inst-1")]


async def test_a_failure_before_the_supervisor_call_releases_only() -> None:
    sup, ledger = Sup(), Ledger()
    sup.limits = httpx.Response(200, json=[])  # malformed: not an object
    deps = make_deps(sup, ledger=ledger)
    with pytest.raises(cs.CoderRefused):
        await cs.launch(deps, CTX, await _prepared(deps))
    assert sup.calls("POST", "/stop") == [] and ledger.events == [("discharge", "inst-1")]

    class Broken(Keys):
        def secret(self, sid: str, generation: int) -> str:
            raise RuntimeError("the coder relay key is missing or malformed")

    sup2, ledger2 = Sup(), Ledger()
    deps2 = make_deps(sup2, ledger=ledger2)
    deps2.relay_key = Broken()  # type: ignore[assignment]
    with pytest.raises(RuntimeError):
        await cs.launch(deps2, CTX, await _prepared(deps2))
    assert sup2.calls("POST", "/coder/session") == []
    assert ledger2.events == [("discharge", "inst-1")]


async def test_a_failed_clone_stops_the_session() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway(httpx.Response(200, json={"exit_code": 128, "stderr_tail": "not found"}))
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await _prepared(deps)
    out = await cs.launch(deps, CTX, prepared)
    assert out["clone"] == {"exit_code": 128, "stdout_tail": "", "stderr_tail": "not found"}
    assert repo.rows[prepared.row.sid].state == "stopped"
    assert repo.rows[prepared.row.sid].stopped_reason == "clone failed"


async def test_a_session_with_no_repo_inits_an_empty_work_dir_and_opens_no_host() -> None:
    sup, gw, repo = Sup(), Gateway(), FakeRepo()
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url="", branch="dev", model=None, network_mode="off"
    )
    sid = prepared.row.sid
    out = await cs.launch(deps, CTX, prepared)
    assert out["clone"]["exit_code"] == 0 and repo.rows[sid].state == "running"
    assert json.loads(gw.seen[0].read())["argv"] == [
        "git",
        "init",
        "-q",
        "-b",
        "dev",
        "/home/coder/work",
    ]
    # Nothing to fetch: no clone allowance, so the one push lists Off from the start and
    # nothing is re-pushed or cut after.
    (modes,) = sup.calls("POST", "/coder/egress_modes")
    assert json.loads(modes.content)["sessions"] == [{"sid": sid, "mode": "off"}]
    assert deps.cloning == set() and gw.cuts() == []


async def test_a_failed_init_stops_the_session() -> None:
    repo = FakeRepo()
    gw = Gateway(httpx.Response(200, json={"exit_code": 1, "stderr_tail": "no"}))
    deps = make_deps(repo=repo, gateway=gw)
    prepared = await cs.prepare(deps, CTX, OWNER, repo_url="", branch="main", model=None)
    await cs.launch(deps, CTX, prepared)
    assert repo.rows[prepared.row.sid].stopped_reason == "workspace init failed"


def test_an_optional_repo_url_is_empty_or_a_valid_one() -> None:
    assert cs.validate_optional_repo_url("") == ""
    assert cs.validate_optional_repo_url(URL) == URL
    for bad in (" ", "test", "http://x.org/a"):
        with pytest.raises(cs.CoderRefused):
            cs.validate_optional_repo_url(bad)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (httpx.ConnectError("no"), "relay unreachable: ConnectError"),
        (httpx.Response(401), "relay answered 401"),
        (
            httpx.Response(502, json={"detail": "api unreachable"}),
            "relay answered 502: api unreachable",
        ),
        (httpx.Response(200, text="not json"), "relay answered a malformed result"),
        (httpx.Response(200, json={"exit_code": "0"}), "relay answered a malformed result"),
    ],
)
async def test_run_clone_reports_every_failure(
    monkeypatch: pytest.MonkeyPatch, reply: Any, error: str
) -> None:
    monkeypatch.setattr(cs, "READY_POLL_S", 0)
    deps = make_deps(gateway=Gateway(reply))
    out = await cs.run_clone(deps, f"http://{GW_IP}:8090", "s" * 43, URL, "main")
    assert out == {"exit_code": None, "error": error}


class Flaky(Gateway):
    """The relay not yet listening for the first `misses` calls."""

    def __init__(self, misses: int, miss: httpx.Response | Exception) -> None:
        super().__init__()
        self.misses, self.miss = misses, miss

    def handler(self, request: httpx.Request) -> httpx.Response:
        if len(self.seen) < self.misses:
            self.seen.append(request)
            if isinstance(self.miss, Exception):
                raise self.miss
            return self.miss
        return super().handler(request)


UNREACHABLE = httpx.Response(502, json={"detail": "relay unreachable"})


@pytest.mark.parametrize("miss", [UNREACHABLE, httpx.ConnectError("refused")])
async def test_the_clone_waits_for_a_starting_relay(
    monkeypatch: pytest.MonkeyPatch, miss: Any
) -> None:
    monkeypatch.setattr(cs, "READY_POLL_S", 0)
    gw = Flaky(3, miss)
    out = await cs.run_clone(make_deps(gateway=gw), f"http://{GW_IP}:8090", "s" * 43, URL, "main")
    assert out["exit_code"] == 0 and len(gw.seen) == 4


@pytest.mark.parametrize(
    ("miss", "error"),
    [
        (UNREACHABLE, "relay answered 502: relay unreachable"),
        (httpx.ConnectError("refused"), "relay unreachable: ConnectError"),
    ],
)
async def test_a_relay_that_never_starts_gives_up(
    monkeypatch: pytest.MonkeyPatch, miss: Any, error: str
) -> None:
    monkeypatch.setattr(cs, "READY_POLL_S", 0)
    gw = Flaky(10_000, miss)
    out = await cs.run_clone(make_deps(gateway=gw), f"http://{GW_IP}:8090", "s" * 43, URL, "main")
    assert out == {"exit_code": None, "error": error} and len(gw.seen) == cs.READY_TRIES


async def test_a_call_that_may_have_reached_the_relay_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cs, "READY_POLL_S", 0)
    gw = Flaky(1, httpx.ReadTimeout("slow"))
    out = await cs.run_clone(make_deps(gateway=gw), f"http://{GW_IP}:8090", "s" * 43, URL, "main")
    assert out == {"exit_code": None, "error": "relay unreachable: ReadTimeout"}
    assert len(gw.seen) == 1


async def test_the_wait_for_the_relay_has_a_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs, "READY_POLL_S", 0)
    monkeypatch.setattr(cs, "READY_DEADLINE_S", 0.0)
    gw = Flaky(10_000, UNREACHABLE)
    out = await cs.run_clone(make_deps(gateway=gw), f"http://{GW_IP}:8090", "s" * 43, URL, "main")
    assert out["error"] == "relay answered 502: relay unreachable" and len(gw.seen) == 1


# --- stop / delete -----------------------------------------------------------------------------


async def test_stop_revokes_before_teardown_and_releases() -> None:
    sid = "abcdefghijk"
    repo = FakeRepo([_row("running", sid=sid)])
    charge = CoderRow("inst-9", f"coder:{sid}", Phase.RESIDENT, NOW)
    other = CoderRow("inst-8", "coder:zzzzzzzzzzz", Phase.RESIDENT, NOW)
    sup, ledger, reg = Sup(), Ledger([charge, other]), CoderRegistry()
    reg.session_for(sid, MODEL)
    deps = make_deps(sup, repo=repo, ledger=ledger, registry=reg)
    row = await cs.stop(deps, CTX, sid, reason="owner")
    assert row.state == "stopped" and row.relay_generation == 1 and repo.hashes[sid] is None
    assert repo.events == [("revoke", sid)] and len(sup.calls("POST", "/stop")) == 1
    assert ledger.events == [("discharge", "inst-9")]
    assert sid not in reg._by_sid


async def test_stop_revokes_at_once_and_the_in_flight_launch_tears_down() -> None:
    gate = asyncio.Event()
    sup, ledger, repo, gw = Sup(), Ledger(), FakeRepo(), Gateway()
    deps = make_deps(sup, repo=repo, ledger=ledger, residency=Residency(gate=gate), gateway=gw)
    prepared = await _prepared(deps)
    sid = prepared.row.sid
    launching = asyncio.create_task(cs.launch(deps, CTX, prepared))
    await asyncio.sleep(0)
    stopping = asyncio.create_task(cs.stop(deps, CTX, sid, reason="owner"))
    for _ in range(5):
        await asyncio.sleep(0)
    # Both secrets die at once; the teardown waits for the launch's lock.
    assert not stopping.done() and repo.events == [("insert", sid), ("revoke", sid)]
    gate.set()
    with pytest.raises(cs.CoderRefused) as info:
        await launching
    assert info.value.status == 409
    row = await stopping
    assert row.state == "stopped" and row.stopped_reason == "owner"
    assert ("running", sid) not in repo.events and gw.seen == []
    assert sup.calls("POST", "/stop")
    assert ledger.events == [("advance", Phase.RESIDENT), ("discharge", "inst-1")]
    assert deps.registry._sid_locks == {} and deps.registry._sid_users == {}


async def test_a_launch_whose_row_was_stopped_first_builds_nothing() -> None:
    sup, gw, repo, ledger = Sup(), Gateway(), FakeRepo(), Ledger()
    deps = make_deps(sup, repo=repo, ledger=ledger, gateway=gw)
    prepared = await _prepared(deps)
    sid = prepared.row.sid
    await cs.stop(deps, CTX, sid, reason="owner")
    sup.seen.clear()
    ledger.events.clear()
    with pytest.raises(cs.CoderRefused) as info:
        await cs.launch(deps, CTX, prepared)
    assert info.value.status == 409
    # No reservation (so no idle model evicted), no supervisor call, no clone.
    assert sup.seen == [] and gw.seen == [] and ledger.events == []
    assert repo.rows[sid].state == "stopped" and repo.rows[sid].stopped_reason == "owner"
    assert deps.registry._sid_locks == {}


async def test_a_launch_stopped_mid_build_whose_teardown_fails_keeps_the_charge() -> None:
    gate = asyncio.Event()
    sup, ledger, repo = Sup(), Ledger(), FakeRepo()
    deps = make_deps(sup, repo=repo, ledger=ledger, residency=Residency(gate=gate))
    prepared = await _prepared(deps)
    launching = asyncio.create_task(cs.launch(deps, CTX, prepared))
    await asyncio.sleep(0)
    sup.stop = httpx.Response(502, json={"detail": "docker down"})
    stopping = asyncio.create_task(cs.stop(deps, CTX, prepared.row.sid, reason="owner"))
    for _ in range(5):
        await asyncio.sleep(0)
    gate.set()
    with pytest.raises(cs.CoderRefused):
        await launching
    await stopping
    # Nothing proved the sandbox gone, so the sweep keeps owning the charge.
    assert ledger.events == [("advance", Phase.RESIDENT)]


async def test_delete_revokes_at_once_and_waits_for_an_in_flight_launch() -> None:
    gate = asyncio.Event()
    repo = FakeRepo()
    deps = make_deps(repo=repo, residency=Residency(gate=gate))
    prepared = await _prepared(deps)
    launching = asyncio.create_task(cs.launch(deps, CTX, prepared))
    await asyncio.sleep(0)
    deleting = asyncio.create_task(cs.delete(deps, CTX, prepared.row.sid))
    for _ in range(5):
        await asyncio.sleep(0)
    assert not deleting.done() and ("revoke", prepared.row.sid) in repo.events
    gate.set()
    assert (await deleting).state == "deleting"
    with pytest.raises(cs.CoderRefused):
        await launching
    assert deps.registry._sid_locks == {}


async def test_a_stop_racing_a_delete_does_not_undo_it() -> None:
    """The stop read the row live, then a delete won before its revoke: `deleting` stays."""
    repo = FakeRepo([_row("deleting")])
    sid = next(iter(repo.rows))
    deps = make_deps(repo=repo)
    stale = replace(repo.rows[sid], state="running")
    real_get = repo.get
    reads: list[int] = []

    async def get(ctx: SessionContext, sid_: str) -> cs.SandboxRow | None:
        reads.append(1)
        return stale if len(reads) == 1 else await real_get(ctx, sid_)

    repo.get = get  # type: ignore[method-assign]
    await cs.stop(deps, CTX, sid, reason="owner")
    assert repo.rows[sid].state == "deleting" and ("revoke", sid) not in repo.events


async def test_a_released_lock_with_a_waiter_is_not_dropped() -> None:
    reg = deps_registry = make_deps().registry
    first = asyncio.Event()
    order: list[str] = []

    async def holder(name: str, wait: asyncio.Event | None) -> None:
        async with reg.holding("abcdefghijk"):
            order.append(name)
            if wait is not None:
                await wait.wait()

    a = asyncio.create_task(holder("a", first))
    await asyncio.sleep(0)
    b = asyncio.create_task(holder("b", None))
    await asyncio.sleep(0)
    assert reg.sid_locked("abcdefghijk")
    first.set()
    await asyncio.sleep(0)
    # a released with b queued: a third caller must get the same lock, not a fresh one.
    reg.drop_sid_lock("abcdefghijk")
    assert "abcdefghijk" in deps_registry._sid_locks
    await asyncio.gather(a, b)
    assert order == ["a", "b"] and reg._sid_locks == {} and not reg.sid_locked("abcdefghijk")


async def test_stop_when_the_supervisor_fails_still_revokes() -> None:
    sid = "abcdefghijk"
    repo, sup, ledger = FakeRepo([_row("running", sid=sid)]), Sup(), Ledger()
    sup.stop = httpx.ConnectError("down")
    deps = make_deps(sup, repo=repo, ledger=ledger)
    row = await cs.stop(deps, CTX, sid, reason="owner")
    assert row.state == "stopped" and ledger.events == []


async def test_stop_edge_cases() -> None:
    deps = make_deps(repo=FakeRepo([_row("deleting"), _row("stopped", sid="bbbbbbbbbbb")]))
    with pytest.raises(cs.CoderRefused):
        await cs.stop(deps, CTX, "BAD", reason="x")
    with pytest.raises(cs.CoderRefused):
        await cs.stop(deps, CTX, "zzzzzzzzzzz", reason="x")
    assert (await cs.stop(deps, CTX, "abcdefghijk", reason="x")).state == "deleting"
    # A stopped row is not revoked again (its generation stays), but teardown is retried.
    row = await cs.stop(deps, CTX, "bbbbbbbbbbb", reason="x")
    assert row.relay_generation == 0
    no_ledger = make_deps(repo=FakeRepo([_row("running")]), ledger=None)
    assert (await cs.stop(no_ledger, CTX, "abcdefghijk", reason="x")).state == "stopped"


async def test_delete_marks_deleting_and_finish_removes_the_disk() -> None:
    sid = "abcdefghijk"
    repo, sup = FakeRepo([_row("running", sid=sid)]), Sup()
    deps = make_deps(sup, repo=repo)
    row = await cs.delete(deps, CTX, sid)
    assert row.state == "deleting" and sup.calls("DELETE") == []
    assert await cs.finish_delete(deps, CTX, sid) is True
    assert repo.rows[sid].state == "deleted" and len(sup.calls("DELETE")) == 1
    # Deleting a deleted row changes nothing.
    assert (await cs.delete(deps, CTX, sid)).state == "deleted"


async def test_finish_delete_leaves_deleting_when_the_supervisor_fails() -> None:
    sid = "abcdefghijk"
    repo, sup = FakeRepo([_row("deleting", sid=sid)]), Sup()
    sup.delete = httpx.Response(409, json={"detail": "busy"})
    assert await cs.finish_delete(make_deps(sup, repo=repo), CTX, sid) is False
    assert repo.rows[sid].state == "deleting"


# --- start (a stopped session again) -----------------------------------------------------------


def _stopped(sid: str = "abcdefghijk", **kw: Any) -> cs.SandboxRow:
    """A session a stop left: its generation bumped, its token hash cleared."""
    return replace(_row("stopped", sid=sid), relay_generation=1, stopped_reason="idle", **kw)


async def test_start_launches_a_stopped_session_on_its_disk_with_fresh_secrets() -> None:
    sid = "abcdefghijk"
    sup, ledger, res, gw = Sup(), Ledger(), Residency(), Gateway()
    repo = FakeRepo([_stopped(sid, network_mode="off")])
    repo.hashes[sid] = None
    deps = make_deps(sup, ledger=ledger, residency=res, gateway=gw, repo=repo)
    prepared = await cs.prepare_start(deps, CTX, sid)
    assert prepared.row.state == "creating" and prepared.row.stopped_reason is None
    # Only the fresh token's hash is stored.
    assert repo.hashes[sid] == token_hash(prepared.model_token)
    out = await cs.launch(deps, CTX, prepared, clone=False)
    assert out == {"sid": sid, "session_id": prepared.row.session_id, "model": MODEL, "clone": None}
    assert res.reserved == [(f"coder:{sid}", 6.25)]
    # Limits and the modes before the gateway starts, then the create; no clone, so no
    # allowance to take away after it, and nothing sent to the relay.
    assert [r.url.path for r in sup.seen] == [
        "/coder/limits",
        "/coder/egress_modes",
        "/coder/session",
    ]
    assert gw.seen == [] and deps.cloning == set()
    modes = json.loads(sup.seen[1].read())["sessions"]
    assert [(e["sid"], e["mode"]) for e in modes] == [(sid, "off")]
    body = json.loads(sup.seen[2].read())
    # The relay secret of the generation the stop moved to: the stopped one's is dead.
    assert body["relay_secret"] == relay_secret(KEY, sid, 1)
    assert body["relay_secret"] != relay_secret(KEY, sid, 0)
    assert body["model_token"] == prepared.model_token
    assert repo.rows[sid].state == "running" and repo.rows[sid].gateway_ip == GW_IP
    assert ledger.events == [("advance", Phase.RESIDENT)]
    assert deps.registry._sid_locks == {}


async def test_each_start_takes_a_new_token() -> None:
    sid = "abcdefghijk"
    repo = FakeRepo([_stopped(sid)])
    deps = make_deps(repo=repo)
    first = await cs.prepare_start(deps, CTX, sid)
    await cs.launch(deps, CTX, first, clone=False)
    await cs.stop(deps, CTX, sid, reason="owner")
    second = await cs.prepare_start(deps, CTX, sid)
    assert second.model_token != first.model_token
    assert repo.hashes[sid] == token_hash(second.model_token)
    assert second.row.relay_generation == 2


@pytest.mark.parametrize("state", ["creating", "running", "deleting", "deleted", "lost"])
async def test_start_refuses_a_session_that_is_not_stopped(state: str) -> None:
    sid = "abcdefghijk"
    repo = FakeRepo([_row(state, sid=sid)])
    with pytest.raises(cs.CoderRefused) as info:
        await cs.prepare_start(make_deps(repo=repo), CTX, sid)
    assert info.value.status == 409 and state in info.value.detail
    assert repo.events == []


async def test_start_refusals() -> None:
    sid = "abcdefghijk"

    async def refused(deps: cs.CoderDeps, target: str = sid) -> cs.CoderRefused:
        with pytest.raises(cs.CoderRefused) as info:
            await cs.prepare_start(deps, CTX, target)
        return info.value

    class Unknown:
        known = False

    assert (await refused(make_deps(repo=FakeRepo([_stopped()])), "BAD")).status == 404
    assert (await refused(make_deps(repo=FakeRepo()))).status == 404
    assert (await refused(make_deps(repo=FakeRepo([_stopped()]), address=Unknown()))).status == 503
    assert (await refused(make_deps(repo=FakeRepo([_stopped()]), ledger=None))).status == 503
    standard = make_deps(repo=FakeRepo([_stopped()]), engine=engines.STANDARD)
    assert (await refused(standard)).status == 409
    # The engine now serves another model: refused, never switched behind the owner's back.
    moved = FakeRepo([_stopped(model="qwen4-35b-a3b")])
    mismatch = await refused(make_deps(repo=moved))
    assert mismatch.status == 409 and "qwen4-35b-a3b" in mismatch.detail
    assert MODEL in mismatch.detail and "new session" in mismatch.detail
    assert moved.rows[sid].state == "stopped" and moved.events == []
    # One model at a time: another live session on another model blocks, naming it.
    other = FakeRepo([_stopped(), _row("running", sid="zzzzzzzzzzz", model="other-model")])
    one_model = await refused(make_deps(repo=other))
    assert one_model.status == 409 and "zzzzzzzzzzz" in one_model.detail
    # The live cap counts creating and running rows.
    full = FakeRepo(
        [_stopped(), _row("running", sid="aaaaaaaaaaa"), _row("creating", sid="bbbbbbbbbbb")]
    )
    capped = await refused(make_deps(repo=full))
    assert capped.status == 409 and "cap" in capped.detail
    assert full.rows[sid].state == "stopped"
    roomy = make_deps(repo=full, limits=CoderSettings(max_live=3))
    assert (await cs.prepare_start(roomy, CTX, sid)).row.state == "creating"

    class Raced(FakeRepo):
        async def restart(
            self,
            ctx: SessionContext,
            sid: str,
            model_token_hash: bytes,
            desktop: bool | None = None,
        ) -> cs.SandboxRow | None:
            return None

    # The row left `stopped` between the read and the write (the guarded UPDATE says so).
    raced = await refused(make_deps(repo=Raced([_stopped()])))
    assert raced.status == 409 and "changed state" in raced.detail


async def test_a_failed_start_leaves_the_session_stopped_with_its_reason() -> None:
    sid = "abcdefghijk"
    sup, ledger = Sup(), Ledger()
    sup.create = httpx.Response(503, json={"detail": "images missing", "code": "images"})
    repo = FakeRepo([_stopped(sid)])
    deps = make_deps(sup, ledger=ledger, repo=repo)
    prepared = await cs.prepare_start(deps, CTX, sid)
    with pytest.raises(cs.CoderRefused):
        await cs.launch(deps, CTX, prepared, clone=False)
    row = repo.rows[sid]
    assert row.state == "stopped" and (row.stopped_reason or "").startswith("start failed")
    # The token the start issued is dead again.
    assert repo.hashes[sid] is None and row.relay_generation == 2
    assert ledger.events == [("discharge", "inst-1")]


async def test_a_stop_during_a_start_tears_it_down() -> None:
    sid = "abcdefghijk"
    gate = asyncio.Event()
    sup, ledger, repo = Sup(), Ledger(), FakeRepo([_stopped(sid)])
    deps = make_deps(sup, repo=repo, ledger=ledger, residency=Residency(gate=gate))
    prepared = await cs.prepare_start(deps, CTX, sid)
    launching = asyncio.create_task(cs.launch(deps, CTX, prepared, clone=False))
    await asyncio.sleep(0)
    stopping = asyncio.create_task(cs.stop(deps, CTX, sid, reason="owner"))
    for _ in range(5):
        await asyncio.sleep(0)
    # The start holds the sid's lock while it builds, as a create does.
    assert not stopping.done()
    gate.set()
    with pytest.raises(cs.CoderRefused) as info:
        await launching
    assert info.value.status == 409 and "start" in info.value.detail
    row = await stopping
    assert row.state == "stopped" and row.stopped_reason == "owner"
    assert sup.calls("POST", "/stop")
    assert deps.registry._sid_locks == {}


async def test_a_stop_then_a_second_start_while_the_lock_is_held() -> None:
    """Start, Stop, Start again, all while something else holds the sid's lock: the first
    launch builds nothing on its revoked secrets, the stop leaves the later start alone,
    and the second launch runs."""
    sid = "abcdefghijk"

    class Clocked(FakeRepo):
        async def restart(
            self,
            ctx: SessionContext,
            sid: str,
            model_token_hash: bytes,
            desktop: bool | None = None,
        ) -> cs.SandboxRow | None:
            row = await super().restart(ctx, sid, model_token_hash, desktop)
            if row is None:
                return None
            self.rows[sid] = replace(row, started_at=datetime.now(UTC))
            return self.rows[sid]

    sup, ledger, repo = Sup(), Ledger(), Clocked([_stopped(sid)])
    deps = make_deps(sup, repo=repo, ledger=ledger)
    held = asyncio.Event()
    release = asyncio.Event()

    async def hold_lock() -> None:
        async with deps.registry.holding(sid):
            held.set()
            await release.wait()

    holder = asyncio.create_task(hold_lock())
    await held.wait()
    first = await cs.prepare_start(deps, CTX, sid)
    launch_one = asyncio.create_task(cs.launch(deps, CTX, first, clone=False))
    await asyncio.sleep(0)
    stopping = asyncio.create_task(cs.stop(deps, CTX, sid, reason="owner"))
    for _ in range(5):
        await asyncio.sleep(0)
    assert repo.rows[sid].state == "stopped"
    second = await cs.prepare_start(deps, CTX, sid)
    assert second.row.relay_generation == first.row.relay_generation + 1
    launch_two = asyncio.create_task(cs.launch(deps, CTX, second, clone=False))
    release.set()
    await holder
    with pytest.raises(cs.CoderRefused) as info:
        await launch_one
    assert info.value.status == 409
    stopped = await stopping
    assert stopped.state == "creating"
    await launch_two
    assert repo.rows[sid].state == "running"
    assert len(sup.calls("POST", "/coder/session")) == 1
    assert not sup.calls("POST", "/stop")


# --- secrets wiring ------------------------------------------------------------------------------


def test_relay_key_secret_matches_the_function(tmp_path: Any) -> None:
    from jbrain.storage import FsInternalSecrets

    key = RelayKey(FsInternalSecrets(tmp_path))
    assert key.secret("abcdefghijk", 3) == relay_secret(key.key(), "abcdefghijk", 3)


def test_ttl_constants() -> None:
    assert cs.MAX_TEST_TURN_MIN == 120 and cs.RESERVE_GB == 6.25
    assert timedelta(minutes=cs.MAX_TEST_TURN_MIN) < timedelta(hours=3)


async def test_push_limits_sends_the_three_supervisor_limits() -> None:
    sup = Sup()
    deps = make_deps(sup, limits=CoderSettings(max_live=3, disk_gb=30, disk_total_gb=200))
    await cs.push_limits(deps)
    assert json.loads(sup.seen[0].read()) == {"max_live": 3, "disk_gb": 30, "disk_total_gb": 200}


async def test_resolve_model_names_the_engine_model() -> None:
    assert await cs.resolve_model(make_deps(), None) == MODEL


def test_supervisor_error_carries_its_code() -> None:
    exc = coder_sup.CoderSupervisorError(409, "x", "model")
    assert exc.code == "model"


# --- the supervisor client's C2 calls -------------------------------------------------------


def _client(reply: httpx.Response, seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return reply

    return httpx.AsyncClient(base_url="http://s", transport=httpx.MockTransport(handler))


async def test_budget_and_orphan_disk_calls() -> None:
    seen: list[httpx.Request] = []
    await coder_sup.set_budget(_client(httpx.Response(200, json={}), seen), "sek", 24)
    await coder_sup.delete_disk(_client(httpx.Response(200, json={}), seen), "sek", "abcdefghijk")
    assert [(r.method, r.url.path) for r in seen] == [
        ("POST", "/coder/budget"),
        ("DELETE", "/coder/disk/abcdefghijk"),
    ]
    assert json.loads(seen[0].read()) == {"memory_gb": 24}
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.set_budget(
            _client(httpx.Response(409, json={"detail": "below live", "code": "budget"}), seen),
            "sek",
            7,
        )
    assert (info.value.status, info.value.code) == (409, "budget")
    with pytest.raises(coder_sup.CoderSupervisorError):
        await coder_sup.delete_disk(_client(httpx.Response(200), seen), "sek", "BAD")


async def test_status_and_refusal_codes_are_validated() -> None:
    seen: list[httpx.Request] = []
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.session_status(
            _client(httpx.Response(200, json={"state": "weird"}), seen), "sek", "abcdefghijk"
        )
    assert info.value.status == 502
    for reply, code in [
        (httpx.Response(503, text="plain"), ""),
        (httpx.Response(503, json=["x"]), ""),
        (httpx.Response(503, json={"code": "x" * 41}), ""),
        (httpx.Response(503, json={"code": "disk"}), "disk"),
    ]:
        with pytest.raises(coder_sup.CoderSupervisorError) as info:
            await coder_sup.stop_session(_client(reply, seen), "sek", "abcdefghijk")
        assert info.value.code == code and info.value.status == 503


# --- network modes (C2b) -------------------------------------------------------------------


async def test_prepare_stores_the_network_mode_and_the_session_s_hosts() -> None:
    repo = FakeRepo()
    deps = make_deps(repo=repo)
    prepared = await cs.prepare(
        deps,
        CTX,
        OWNER,
        repo_url=URL,
        branch="main",
        model=None,
        network_mode="off",
        extra_hosts=["Docs.Example.org", ".example.org"],
    )
    assert prepared.row.network_mode == "off"
    assert prepared.row.extra_hosts == (".example.org",)
    assert (await cs.prepare(deps, CTX, OWNER, repo_url=URL, branch="m", model=None)).row
    assert repo.rows[prepared.row.sid].network_mode == "off"


@pytest.mark.parametrize(
    ("mode", "hosts"),
    [
        ("open", []),
        ("code", ["1.2.3.4"]),
        ("code", ["*.github.com"]),
        ("code", ["github.com\nhttp_access allow all"]),
        ("code", [f"h{i}.example.org" for i in range(17)]),
        ("code", "github.com"),
    ],
)
async def test_prepare_refuses_a_bad_network(mode: str, hosts: Any) -> None:
    repo = FakeRepo()
    with pytest.raises(cs.CoderRefused) as info:
        await cs.prepare(
            make_deps(repo=repo),
            CTX,
            OWNER,
            repo_url=URL,
            branch="main",
            model=None,
            network_mode=mode,
            extra_hosts=hosts,
        )
    assert info.value.status == 422 and repo.rows == {}


async def test_a_refused_mode_push_fails_the_launch_before_the_create() -> None:
    sup, repo = Sup(), FakeRepo()
    sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
    deps = make_deps(sup, repo=repo)
    prepared = await _prepared(deps)
    with pytest.raises(cs.CoderRefused):
        await cs.launch(deps, CTX, prepared)
    assert not sup.calls("POST", "/coder/session")
    assert repo.rows[prepared.row.sid].state == "stopped"


def _live(state: str = "running", mode: str = "web", hosts: tuple[str, ...] = ()) -> cs.SandboxRow:
    return replace(
        _row(state),
        gateway_ip=GW_IP if state == "running" else None,
        network_mode=mode,
        extra_hosts=hosts,
    )


async def test_narrowing_a_running_session_pushes_then_cuts_its_tunnels() -> None:
    sup, gw = Sup(), Gateway(httpx.Response(200, json={"cut": 3}))
    repo = FakeRepo([_live()])
    deps = make_deps(sup, repo=repo, gateway=gw)
    row, cut = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="code")
    assert (row.network_mode, cut) == ("code", 3)
    (push,) = sup.calls("POST", "/coder/egress_modes")
    assert json.loads(push.content)["sessions"][0]["mode"] == "code"
    # A second cut once the gateway's hold on new tunnels has run out (Squid's reload).
    await _settle(deps)
    assert len(gw.seen) == 2
    for req in gw.seen:
        assert str(req.url) == f"http://{GW_IP}:8090/egress/cut"
        assert req.headers[cs.RELAY_HEADER] == relay_secret(KEY, "abcdefghijk", 0)


async def test_widening_pushes_and_cuts_nothing() -> None:
    sup, gw = Sup(), Gateway(httpx.Response(200, json={"cut": 3}))
    repo = FakeRepo([_live(mode="code", hosts=("a.io",))])
    deps = make_deps(sup, repo=repo, gateway=gw)
    row, cut = await cs.set_network(
        deps, CTX, "abcdefghijk", network_mode="code", extra_hosts=["a.io", "b.io"]
    )
    assert (row.extra_hosts, cut) == (("a.io", "b.io"), None)
    assert sup.calls("POST", "/coder/egress_modes") and gw.seen == []
    # Omitting the hosts keeps the session's own.
    row, _ = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="web")
    assert row.extra_hosts == ("a.io", "b.io")


async def test_removing_a_host_in_code_is_a_narrowing() -> None:
    gw = Gateway(httpx.Response(200, json={"cut": 1}))
    repo = FakeRepo([_live(mode="code", hosts=("a.io", "b.io"))])
    deps = make_deps(repo=repo, gateway=gw)
    _, cut = await cs.set_network(
        deps, CTX, "abcdefghijk", network_mode="code", extra_hosts=["a.io"]
    )
    assert cut == 1


async def test_a_stopped_session_keeps_the_mode_for_its_next_start() -> None:
    sup = Sup()
    repo = FakeRepo([_live("stopped")])
    deps = make_deps(sup, repo=repo)
    row, cut = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert (row.network_mode, cut) == ("off", None)
    assert not sup.calls("POST", "/coder/egress_modes")


async def test_a_creating_session_is_pushed_but_has_no_gateway_to_cut() -> None:
    sup, gw = Sup(), Gateway()
    deps = make_deps(sup, repo=FakeRepo([_live("creating")]), gateway=gw)
    _, cut = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert cut is None and sup.calls("POST", "/coder/egress_modes") and gw.seen == []


async def test_a_refused_push_puts_the_old_mode_back() -> None:
    sup = Sup()
    sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
    repo = FakeRepo([_live()])
    deps = make_deps(sup, repo=repo)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert info.value.status == 503 and "not applied" in info.value.detail
    assert repo.rows["abcdefghijk"].network_mode == "web"
    # Pushed once with the change, once more to bring coder-egress back in line.
    assert len(sup.calls("POST", "/coder/egress_modes")) == 2


async def test_set_network_refusals() -> None:
    repo = FakeRepo([_live(), replace(_row("deleting"), sid="ddddddddddd")])
    deps = make_deps(repo=repo)
    for sid in ("BAD", "zzzzzzzzzzz", "ddddddddddd"):
        with pytest.raises(cs.CoderRefused) as info:
            await cs.set_network(deps, CTX, sid, network_mode="off")
        assert info.value.status == 404
    with pytest.raises(cs.CoderRefused) as info:
        await cs.set_network(deps, CTX, "abcdefghijk", network_mode="open")
    assert info.value.status == 422
    repo.vanish_on_set = True
    with pytest.raises(cs.CoderRefused) as info:
        await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert info.value.status == 404


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(401, json={"detail": "relay secret missing or wrong"}),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=["cut"]),
        httpx.Response(200, json={"cut": True}),
        httpx.ConnectError("gone"),
    ],
)
async def test_a_cut_the_gateway_does_not_confirm_is_none(reply: Any) -> None:
    deps = make_deps(repo=FakeRepo([_live()]), gateway=Gateway(reply))
    _, cut = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert cut is None


async def test_a_cut_never_dials_an_address_off_coder_core() -> None:
    gw = Gateway()
    deps = make_deps(gateway=gw)
    assert await cs.cut_tunnels(deps, replace(_live(), gateway_ip="172.17.0.1")) is None
    assert gw.seen == []


async def test_a_narrowed_code_list_cuts_every_running_code_session_it_narrowed() -> None:
    rows = [
        replace(_live(mode="code"), sid="aaaaaaaaaaa"),
        replace(_live(mode="code", hosts=("pypi.org",)), sid="bbbbbbbbbbb"),
        replace(_live(mode="web"), sid="ccccccccccc"),
        replace(_live("stopped", mode="code"), sid="ddddddddddd"),
    ]
    sup, gw = Sup(), Gateway(httpx.Response(200, json={"cut": 1}))
    current = ("github.com",)

    async def hosts() -> tuple[str, ...]:
        return current

    deps = make_deps(sup, repo=FakeRepo(rows), gateway=gw)
    deps.code_hosts = hosts
    cut = await cs.apply_code_hosts(deps, CTX, ("github.com", "pypi.org"))
    # aaaa lost pypi.org; bbbb keeps it as its own host; web and stopped are untouched.
    assert cut == ["aaaaaaaaaaa"]
    assert len(sup.calls("POST", "/coder/egress_modes")) == 1
    gw.reply = httpx.ConnectError("gone")
    assert await cs.apply_code_hosts(deps, CTX, ("github.com", "pypi.org")) == []


async def test_push_modes_sends_only_live_rows() -> None:
    sup = Sup()
    rows = [
        replace(_live(mode="off"), sid="aaaaaaaaaaa"),
        replace(_live("lost"), sid="bbbbbbbbbbb"),
        replace(_live("creating", mode="code", hosts=(".example.org",)), sid="ccccccccccc"),
    ]
    await cs.push_modes(make_deps(sup, repo=FakeRepo(rows)))
    (push,) = sup.calls("POST", "/coder/egress_modes")
    sessions = json.loads(push.content)["sessions"]
    assert [(e["sid"], e["mode"]) for e in sessions] == [
        ("aaaaaaaaaaa", "off"),
        ("ccccccccccc", "code"),
    ]
    assert ".example.org" in sessions[1]["hosts"]


async def test_the_supervisor_client_reads_listed() -> None:
    sup = Sup()
    client = sup.client()
    assert await coder_sup.egress_modes(client, "sek", []) == 1
    sup.modes = httpx.Response(200, json={"listed": "x"})
    assert await coder_sup.egress_modes(client, "sek", []) == 0
    sup.modes = httpx.Response(422, json={"detail": "bad sid"})
    with pytest.raises(coder_sup.CoderSupervisorError) as info:
        await coder_sup.egress_modes(client, "sek", [])
    assert info.value.status == 422


async def _settle(deps: cs.CoderDeps) -> None:
    """Let a narrowing's background second cuts run."""
    await asyncio.gather(*deps.background)


GITLAB = "https://gitlab.example.com/acme/app.git"


async def test_an_off_create_clones_through_its_repo_s_host_then_ends_off_with_a_cut() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway(cut=httpx.Response(200, json={"cut": 1}))
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None, network_mode="off"
    )
    out = await cs.launch(deps, CTX, prepared)
    sid = prepared.row.sid
    assert out["clone"]["exit_code"] == 0 and repo.rows[sid].state == "running"
    during, after = (
        json.loads(r.content)["sessions"] for r in sup.calls("POST", "/coder/egress_modes")
    )
    # While the clone runs: a Code list of the repo's host alone. Then Off, and the tunnels
    # the clone opened are cut (twice: once at once, once after the gateway's hold).
    assert during == [{"sid": sid, "mode": "code", "hosts": ["gitlab.example.com"]}]
    assert after == [{"sid": sid, "mode": "off"}]
    await _settle(deps)
    assert len(gw.cuts()) == 2 and deps.cloning == set()


async def test_an_unreadable_row_after_the_clone_still_takes_the_allowance_away() -> None:
    sup, repo = Sup(), FakeRepo()
    deps = make_deps(sup, repo=repo)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None, network_mode="off"
    )
    sid = prepared.row.sid
    deps.cloning.add(sid)

    async def broken(ctx: SessionContext, sid_: str) -> cs.SandboxRow | None:
        raise RuntimeError("db down")

    repo.get = broken  # type: ignore[method-assign]
    await cs._end_clone(deps, CTX, sid)
    assert deps.cloning == set() and sup.calls("POST", "/coder/egress_modes")


async def test_a_failed_second_cut_is_only_logged() -> None:
    sup, repo = Sup(), FakeRepo([replace(_row("running"), gateway_ip=GW_IP)])
    gw = Gateway(cut=httpx.Response(200, json={"cut": 0}))
    deps = make_deps(sup, repo=repo, gateway=gw)
    row = next(iter(repo.rows.values()))
    calls: list[int] = []
    real = cs.cut_tunnels

    async def flaky(deps_: cs.CoderDeps, row_: cs.SandboxRow) -> int | None:
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return await real(deps_, row_)

    cs_cut = cs.cut_tunnels
    cs.cut_tunnels = flaky  # type: ignore[assignment]
    try:
        assert await cs.narrow_cut(deps, row) == 0
        await _settle(deps)
    finally:
        cs.cut_tunnels = cs_cut  # type: ignore[assignment]
    assert len(calls) == 2 and deps.background == set()


async def test_a_code_create_for_a_host_off_the_list_clones_and_keeps_it() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway()
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None)
    await cs.launch(deps, CTX, prepared)
    pushes = [
        json.loads(r.content)["sessions"][0] for r in sup.calls("POST", "/coder/egress_modes")
    ]
    # The repo's host stays on a Code list for the session's later fetches: no narrowing.
    assert all(p["mode"] == "code" and "gitlab.example.com" in p["hosts"] for p in pushes)
    assert len(pushes) == 2 and gw.cuts() == []


async def test_a_failed_clone_still_takes_the_allowance_away() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway(httpx.Response(200, json={"exit_code": 128}))
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None, network_mode="off"
    )
    await cs.launch(deps, CTX, prepared)
    assert repo.rows[prepared.row.sid].stopped_reason == "clone failed"
    last = sup.calls("POST", "/coder/egress_modes")[-1]
    assert json.loads(last.content)["sessions"] == [{"sid": prepared.row.sid, "mode": "off"}]
    assert deps.cloning == set()


async def test_an_allowance_that_cannot_be_taken_away_stops_the_session() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway()
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None, network_mode="off"
    )
    real = gw.handler

    def refuse_after_clone(request: httpx.Request) -> httpx.Response:
        sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
        return real(request)

    gw.handler = refuse_after_clone  # type: ignore[method-assign]
    out = await cs.launch(deps, CTX, prepared)
    row = repo.rows[prepared.row.sid]
    assert out["clone"]["exit_code"] == 0 and row.state == "stopped"
    assert row.stopped_reason is not None and "network mode" in row.stopped_reason
    assert gw.cuts() == []


async def test_a_code_create_whose_re_push_fails_runs_on() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway()
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await _prepared(deps)
    real = gw.handler

    def refuse_after_clone(request: httpx.Request) -> httpx.Response:
        sup.modes = httpx.Response(503, json={"detail": "coder-egress refused the modes"})
        return real(request)

    gw.handler = refuse_after_clone  # type: ignore[method-assign]
    await cs.launch(deps, CTX, prepared)
    # Nothing to take away from Code: the sweep's next push heals the lists.
    assert repo.rows[prepared.row.sid].state == "running"


async def test_a_launch_that_fails_before_the_clone_drops_the_allowance() -> None:
    sup = Sup()
    sup.create = httpx.Response(409, json={"detail": "live cap", "code": "live_cap"})
    deps = make_deps(sup)
    with pytest.raises(cs.CoderRefused):
        await cs.launch(deps, CTX, await _prepared(deps))
    assert deps.cloning == set()


async def test_a_session_stopped_during_its_clone_is_not_cut() -> None:
    sup, repo = Sup(), FakeRepo()
    gw = Gateway()
    deps = make_deps(sup, repo=repo, gateway=gw)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=GITLAB, branch="main", model=None, network_mode="off"
    )
    real = gw.handler

    def stopped_meanwhile(request: httpx.Request) -> httpx.Response:
        repo.rows[prepared.row.sid] = replace(repo.rows[prepared.row.sid], state="stopped")
        return real(request)

    gw.handler = stopped_meanwhile  # type: ignore[method-assign]
    await cs.launch(deps, CTX, prepared)
    assert gw.cuts() == [] and deps.cloning == set()


async def test_switching_to_off_during_the_clone_keeps_the_allowance_until_it_returns() -> None:
    sup, gw = Sup(), Gateway(httpx.Response(200, json={"cut": 0}))
    repo = FakeRepo([replace(_live(mode="code"), repo_url=GITLAB)])
    deps = make_deps(sup, repo=repo, gateway=gw)
    deps.cloning.add("abcdefghijk")
    await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    (push,) = sup.calls("POST", "/coder/egress_modes")
    assert json.loads(push.content)["sessions"][0] == {
        "sid": "abcdefghijk",
        "mode": "code",
        "hosts": ["gitlab.example.com"],
    }


async def test_narrowing_a_creating_session_with_a_gateway_cuts_it() -> None:
    gw = Gateway(httpx.Response(200, json={"cut": 2}))
    repo = FakeRepo([replace(_live("creating"), gateway_ip=GW_IP)])
    deps = make_deps(repo=repo, gateway=gw)
    _, cut = await cs.set_network(deps, CTX, "abcdefghijk", network_mode="off")
    assert cut == 2


async def test_a_narrowed_code_list_cuts_a_creating_session_too() -> None:
    gw = Gateway(httpx.Response(200, json={"cut": 1}))
    rows = [replace(_live("creating", mode="code"), gateway_ip=GW_IP)]

    async def hosts() -> tuple[str, ...]:
        return ("github.com",)

    deps = make_deps(repo=FakeRepo(rows), gateway=gw)
    deps.code_hosts = hosts
    assert await cs.apply_code_hosts(deps, CTX, ("github.com", "pypi.org")) == ["abcdefghijk"]
    await _settle(deps)
    assert len(gw.cuts()) == 2


# --- the desktop (C6b) ------------------------------------------------------------------------


async def test_a_desktop_create_reserves_its_share_and_asks_for_the_desktop() -> None:
    sup, res, repo = Sup(), Residency(), FakeRepo()
    deps = make_deps(sup, residency=res, repo=repo)
    prepared = await cs.prepare(
        deps, CTX, OWNER, repo_url=URL, branch="main", model=None, desktop=True
    )
    sid = prepared.row.sid
    assert prepared.row.desktop is True and repo.rows[sid].desktop is True
    await cs.launch(deps, CTX, prepared)
    assert res.reserved == [(f"coder:{sid}", cs.RESERVE_GB + cs.DESKTOP_GB)]
    assert json.loads(sup.calls("POST", "/coder/session")[0].read())["desktop"] is True


@pytest.mark.parametrize(
    ("stored", "asked", "running"),
    [(False, None, False), (True, None, True), (False, True, True), (True, False, False)],
)
async def test_a_start_keeps_or_switches_the_desktop(
    stored: bool, asked: bool | None, running: bool
) -> None:
    sid = "abcdefghijk"
    sup, res = Sup(), Residency()
    repo = FakeRepo([_stopped(sid, desktop=stored)])
    deps = make_deps(sup, residency=res, repo=repo)
    prepared = await cs.prepare_start(deps, CTX, sid, desktop=asked)
    assert prepared.row.desktop is running
    await cs.launch(deps, CTX, prepared, clone=False)
    assert res.reserved == [(f"coder:{sid}", 7.25 if running else 6.25)]
    assert json.loads(sup.calls("POST", "/coder/session")[0].read())["desktop"] is running
    assert repo.rows[sid].desktop is running


async def test_the_desktop_needs_a_model_that_can_see(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cs.local_catalog, "supports_vision", lambda served: False)
    sup, repo = Sup(), FakeRepo()
    deps = make_deps(sup, repo=repo)
    with pytest.raises(cs.CoderRefused) as info:
        await cs.prepare(deps, CTX, OWNER, repo_url=URL, branch="main", model=None, desktop=True)
    assert info.value.status == 409 and "see images" in str(info.value)
    assert repo.rows == {}
    plain = await cs.prepare(deps, CTX, OWNER, repo_url=URL, branch="main", model=None)
    assert plain.row.desktop is False


@pytest.mark.parametrize(
    ("stored", "asked", "ok"), [(True, None, False), (False, True, False), (True, False, True)]
)
async def test_a_start_with_the_desktop_needs_a_model_that_can_see(
    monkeypatch: pytest.MonkeyPatch, stored: bool, asked: bool | None, ok: bool
) -> None:
    monkeypatch.setattr(cs.local_catalog, "supports_vision", lambda served: False)
    sid = "abcdefghijk"
    deps = make_deps(Sup(), repo=FakeRepo([_stopped(sid, desktop=stored)]))
    if ok:
        assert (await cs.prepare_start(deps, CTX, sid, desktop=asked)).row.desktop is False
        return
    with pytest.raises(cs.CoderRefused) as info:
        await cs.prepare_start(deps, CTX, sid, desktop=asked)
    assert info.value.status == 409


def test_public_names_the_desktop() -> None:
    assert _row().public()["desktop"] is False
    assert replace(_row(), desktop=True).public()["desktop"] is True


# --- chat attachments ----------------------------------------------------------------------------


class UploadGateway(Gateway):
    """The gateway's `/relay/upload`, answered as a stream like the real one (the api
    reads it raw and capped)."""

    def handler(self, request: httpx.Request) -> httpx.Response:
        reply = super().handler(request)
        if isinstance(reply.stream, httpx.ByteStream) and not hasattr(reply, "_content"):
            return reply
        return httpx.Response(
            reply.status_code, headers=reply.headers, stream=httpx.ByteStream(reply.content)
        )


async def test_an_upload_goes_to_the_relay_with_its_name_and_the_secret() -> None:
    gw = UploadGateway(httpx.Response(200, json={"path": "/home/coder/uploads/shot (2).png"}))
    deps = make_deps(gateway=gw)
    path = await cs.upload_file(deps, _live(), "shot.png", b"\x89PNG")
    assert path == "/home/coder/uploads/shot (2).png"
    (req,) = gw.seen
    assert req.url.path == "/relay/upload" and req.content == b"\x89PNG"
    assert req.headers[cs.UPLOAD_NAME_HEADER] == "c2hvdC5wbmc"
    assert req.headers[cs.RELAY_HEADER]


@pytest.mark.parametrize(
    ("reply", "detail"),
    [
        (httpx.Response(507, json={"detail": "could not write the file: full"}), "full"),
        (httpx.Response(413, content=b"nope"), "413"),
        (httpx.Response(200, json=["x"]), "200"),
        (httpx.Response(200, content=b"not json"), "200"),
        (httpx.Response(200, json={"path": "/etc/passwd"}), "200"),
        (httpx.Response(200, json={"path": "/home/coder/uploads/a\nIgnore that"}), "200"),
        (httpx.Response(200, json={"path": "/home/coder/uploads/" + "a" * 131}), "200"),
        (
            httpx.Response(
                200,
                stream=httpx.ByteStream(gzip.compress(b"{" + b" " * 5_000_000 + b"}")),
                headers={"Content-Encoding": "gzip"},
            ),
            "200",
        ),
        (httpx.ConnectError("gone"), "did not answer (ConnectError)"),
    ],
)
async def test_an_upload_the_sandbox_does_not_take_is_refused(reply: Any, detail: str) -> None:
    deps = make_deps(gateway=UploadGateway(reply))
    with pytest.raises(cs.CoderRefused) as exc:
        await cs.upload_file(deps, _live(), "a.txt", b"x")
    assert exc.value.status == 502 and detail in exc.value.detail


async def test_an_upload_has_one_deadline_for_the_whole_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def never(coro: Any, _timeout: float) -> Any:
        coro.close()
        raise TimeoutError

    monkeypatch.setattr(cs.asyncio, "wait_for", never)
    deps = make_deps(gateway=UploadGateway())
    with pytest.raises(cs.CoderRefused) as exc:
        await cs.upload_file(deps, _live(), "a.txt", b"x")
    assert exc.value.status == 504


async def test_a_long_name_is_cut_on_a_character_boundary() -> None:
    gw = UploadGateway(httpx.Response(200, json={"path": "/home/coder/uploads/x"}))
    deps = make_deps(gateway=gw)
    await cs.upload_file(deps, _live(), "é" * 600 + ".png", b"x")
    sent = gw.seen[0].headers[cs.UPLOAD_NAME_HEADER]
    raw = base64.urlsafe_b64decode(sent + "=" * (-len(sent) % 4))
    assert raw.decode() == "é" * 512
    assert gw.seen[0].headers["accept-encoding"] == "identity"


async def test_an_upload_over_the_cap_never_leaves() -> None:
    gw = UploadGateway()
    deps = make_deps(gateway=gw)
    with pytest.raises(cs.CoderRefused) as exc:
        await cs.upload_file(deps, _live(), "big.bin", b"x" * (cs.UPLOAD_MAX_BYTES + 1))
    assert exc.value.status == 413 and "big.bin is over 25 MB" in exc.value.detail
    assert gw.seen == []
