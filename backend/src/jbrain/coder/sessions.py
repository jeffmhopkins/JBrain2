"""Coder sessions: the sandbox lifecycle on the api side (CODER_SESSIONS_PLAN §3, §5 C2).

Create validates the repo URL (public https only: a credential in the URL would sit in the
hostile sandbox's `.git/config`), applies the one-model rule and the live cap, writes the chat
row (`agent = "coder"`, no domain scopes) and the `coder_sandboxes` row with a fresh sid and
model-token hash, then launches: reserve the sandbox's 6.25 GB (7.25 with the desktop, C6b)
through residency (idle models are evicted for it, as for the C1 smoke), push the owner's
limits, ask the supervisor for the sandbox, move the ledger row PLANNED -> RESIDENT, and
clone through the gateway's relay.

Stop and delete take the sid's lock, which a launch holds while it builds, so a stop during a
create waits for it; a launch whose row a stop took first tears down what it built. Stop
revokes before it tears down: the row's token hash is cleared and its relay generation
bumped (so both secrets die even if the supervisor is unreachable), then the supervisor
removes the sandbox, gateway and network and the charge is released. The disk stays. Delete
marks the row `deleting`; the bookkeeping sweep removes the disk.

Start takes a stopped session back to `creating` with a fresh model token (the stop's
generation bump already made the relay secret fresh) and launches it as create does, minus
the clone: the supervisor re-mounts the disk it kept. Its model must be the one the pooled
engine serves now; a session is never switched to another model behind the owner's back.

The clone's output is untrusted sandbox text (Invariant 11): returned as data, never acted on.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, cast
from urllib.parse import urlsplit

import httpx
from sqlalchemy import CursorResult, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.coder import netmode, web_tools
from jbrain.coder import supervisor as coder_sup
from jbrain.coder.public_address import PublicAddress
from jbrain.coder.registry import SID_RE, CoderRegistry, new_sid, new_token
from jbrain.coder.request_check import peer_allowed
from jbrain.coder.secrets import RelayKey, token_hash
from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.admission import Phase
from jbrain.llm.ledger import ReservationLedger
from jbrain.llm.residency import ResidencyCoordinator, ResidencyError
from jbrain.llm.slot_roles import JCODE_ROLE
from jbrain.settings_store import CoderSettings

log = logging.getLogger(__name__)

CODER_AGENT: Final = "coder"
# The sandbox's and its gateway's mem_limit (6g + 256m), in both ledger pools.
RESERVE_GB: Final = 6.25
# A desktop session's extra (C6b): the supervisor raises its sandbox's limit by this much.
DESKTOP_GB: Final = 1.0
LIVE_STATES: Final = ("creating", "running")
GATEWAY_PORT: Final = 8090
RELAY_HEADER: Final = "X-Coder-Relay"
CLONE_TIMEOUT_S: Final = 900
# The sandbox is created and the clone sent at once, but gVisor takes a moment to start the
# relay (measured on the box: the first create's clone met "relay unreachable"). Until it
# listens nothing has run, so the call is retried this many times, a second apart.
READY_TRIES: Final = 60
READY_POLL_S: Final = 1.0
# Bounds the whole wait, whatever each try costs (a dropped connect, the gateway's own
# connect timeout to the relay): the create job must not hang on a sandbox that never starts.
READY_DEADLINE_S: Final = 120.0
WORKDIR: Final = "/home/coder/work"
TAIL_CAP: Final = 16 * 1024
# The longest test turn window the debug create may open (C2 has no turns of its own).
MAX_TEST_TURN_MIN: Final = 120

_BRANCH_RE: Final = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_HOST_LABEL_RE: Final = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_PATH_RE: Final = re.compile(r"^[A-Za-z0-9._~/@+-]*$")
_URL_MAX: Final = 2000

_ANON: Final = SessionContext()
_SYSTEM: Final = SessionContext(principal_kind="owner")


class CoderRefused(Exception):
    """A refusal the caller answers with `status` and `detail`."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


# --- input validation (a security path) -----------------------------------------------------


def validate_repo_url(url: str) -> str:
    """A public https clone URL: no userinfo, query, fragment, port but 443, IP literal,
    whitespace or percent-escape. The relay re-checks the same before git sees it."""
    if not isinstance(url, str) or not url or len(url) > _URL_MAX:
        raise CoderRefused(422, "the repo URL is missing or too long")
    # Checked before parsing: urlsplit silently drops tabs and newlines.
    if not url.isascii() or not url.isprintable() or " " in url or "\\" in url:
        raise CoderRefused(422, "the repo URL has characters a clone URL never needs")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise CoderRefused(422, "the repo URL does not parse") from None
    if parts.scheme != "https":
        raise CoderRefused(422, "the repo URL must be https://")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise CoderRefused(
            422, "the repo URL must not carry a username or password (public repos only)"
        )
    if parts.query or parts.fragment or "?" in url or "#" in url:
        raise CoderRefused(422, "the repo URL must not have a query or fragment")
    if port not in (None, 443):
        raise CoderRefused(422, "the repo URL must use the default https port")
    host = parts.hostname or ""
    labels = host.split(".")
    if len(labels) < 2 or not all(_HOST_LABEL_RE.fullmatch(label) for label in labels):
        raise CoderRefused(422, "the repo URL needs a plain host name")
    if labels[-1].isdigit():
        raise CoderRefused(422, "the repo URL must name a host, not an address")
    if not _PATH_RE.fullmatch(parts.path) or "/../" in f"{parts.path}/":
        raise CoderRefused(422, "the repo URL path has characters a clone URL never needs")
    return url


def validate_optional_repo_url(url: str) -> str:
    """An empty string is a session with no repo (an empty work dir, `git init`ed); anything
    else must be a public https clone URL."""
    return "" if url == "" else validate_repo_url(url)


def validate_branch(branch: str) -> str:
    if not isinstance(branch, str) or not _BRANCH_RE.fullmatch(branch) or branch[0] == "-":
        raise CoderRefused(422, "malformed branch name")
    return branch


def context_window(model: str) -> int:
    """The jcode slot's cap on a pooled model: the most one Coder prompt can hold. The
    context meter's denominator, and the window OpenCode is told to compact against."""
    pool = local_catalog.pool_of(model)
    return pool.cap(JCODE_ROLE) if pool is not None else local_catalog.context_window(model)


def gateway_base(ip: object) -> str:
    """The gateway's `coder_core` listener, from the address the supervisor returned. Only a
    gateway address on `coder_core` is ever dialed, so a confused supervisor reply cannot
    point the api's relay secret anywhere else."""
    if not isinstance(ip, str):
        raise CoderRefused(502, "the supervisor returned no gateway address")
    try:
        parsed = ipaddress.IPv4Address(ip)
    except ValueError:
        raise CoderRefused(502, "the supervisor returned a malformed gateway address") from None
    if str(parsed) != ip or not peer_allowed(ip):
        raise CoderRefused(502, "the supervisor returned an address off coder_core")
    return f"http://{ip}:{GATEWAY_PORT}"


# --- rows -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class SandboxRow:
    sid: str
    owner_id: str
    session_id: str | None
    state: str
    repo_url: str
    branch: str
    model: str
    relay_generation: int
    gateway_ip: str | None
    turn_open_until: datetime | None
    created_at: datetime
    last_owner_activity_at: datetime
    started_at: datetime | None
    stopped_reason: str | None
    network_mode: str = netmode.DEFAULT_MODE
    extra_hosts: tuple[str, ...] = ()
    desktop: bool = False
    # The runner's (C3): the ACP session OpenCode keeps on the disk, and the relay sequence
    # the live turn started after (None between turns).
    acp_session_id: str | None = None
    turn_start_seq: int | None = None

    def public(self) -> dict[str, Any]:
        """What a route returns: everything but the gateway address, the generation and the
        runner's bookkeeping."""
        out = asdict(self)
        for key in ("gateway_ip", "relay_generation", "acp_session_id", "turn_start_seq"):
            out.pop(key)
        out["extra_hosts"] = list(self.extra_hosts)
        for key in ("turn_open_until", "created_at", "last_owner_activity_at", "started_at"):
            value = out[key]
            out[key] = value.isoformat() if isinstance(value, datetime) else None
        return out


@dataclass(frozen=True)
class TokenRow:
    sid: str
    owner_id: str
    model: str
    state: str
    turn_open_until: datetime | None
    network_mode: str = netmode.DEFAULT_MODE
    extra_hosts: tuple[str, ...] = ()
    repo_url: str | None = None
    desktop: bool = False


@dataclass(frozen=True)
class SweepRow:
    sid: str
    owner_id: str
    state: str
    model: str
    created_at: datetime
    started_at: datetime | None
    last_owner_activity_at: datetime
    network_mode: str = netmode.DEFAULT_MODE
    extra_hosts: tuple[str, ...] = ()
    repo_url: str | None = None


_COLUMNS: Final = (
    "sid, owner_id::text AS owner_id, session_id::text AS session_id, state, repo_url, branch,"
    " model, relay_generation, gateway_ip, turn_open_until, created_at,"
    " last_owner_activity_at, started_at, stopped_reason, network_mode, extra_hosts,"
    " desktop, acp_session_id, turn_start_seq"
)


def _hosts(m: Any) -> dict[str, Any]:
    """A row mapping with `extra_hosts` as a tuple (the driver returns a list)."""
    out = dict(m)
    out["extra_hosts"] = tuple(out.get("extra_hosts") or ())
    return out


def _row(m: Any) -> SandboxRow:
    found = _hosts(m)
    return SandboxRow(**{k: found[k] for k in SandboxRow.__dataclass_fields__})


def owner_ctx(owner_id: str) -> SessionContext:
    return SessionContext(principal_id=owner_id, principal_kind="owner")


class SandboxRepo:
    """`app.coder_sandboxes` on RLS-scoped sessions; the two pre-owner lookups go through
    the migration's SECURITY DEFINER functions."""

    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def insert(
        self,
        ctx: SessionContext,
        *,
        sid: str,
        owner_id: str,
        repo_url: str,
        branch: str,
        model: str,
        model_token_hash: bytes,
        turn_open_until: datetime | None,
        network_mode: str = netmode.DEFAULT_MODE,
        extra_hosts: tuple[str, ...] = (),
        desktop: bool = False,
    ) -> SandboxRow:
        """The chat row and the sandbox row in one transaction, so a refusal strands neither."""
        async with scoped_session(self._maker, ctx) as session:
            chat_id = (
                await session.execute(
                    text(
                        "INSERT INTO app.agent_sessions"
                        # The ORM fills `id` client-side, so the column has no default.
                        " (id, principal_id, title, agent, domain_scopes)"
                        " VALUES (gen_random_uuid(), cast(:owner AS uuid), :title, :agent, '{}')"
                        " RETURNING id::text"
                    ),
                    {
                        "owner": owner_id,
                        "title": f"Coder: {repo_url or 'empty workspace'}"[:200],
                        "agent": CODER_AGENT,
                    },
                )
            ).scalar_one()
            found = (
                await session.execute(
                    text(
                        "INSERT INTO app.coder_sandboxes (sid, owner_id, session_id, repo_url,"
                        " branch, model, model_token_hash, turn_open_until, network_mode,"
                        " extra_hosts, desktop)"
                        " VALUES (:sid, cast(:owner AS uuid), cast(:chat AS uuid), :repo,"
                        " :branch, :model, :hash, :turn, :mode, :hosts, :desktop)"
                        f" RETURNING {_COLUMNS}"
                    ),
                    {
                        "sid": sid,
                        "owner": owner_id,
                        "chat": chat_id,
                        "repo": repo_url,
                        "branch": branch,
                        "model": model,
                        "hash": model_token_hash,
                        "turn": turn_open_until,
                        "mode": network_mode,
                        "hosts": list(extra_hosts),
                        "desktop": desktop,
                    },
                )
            ).mappings()
            return _row(found.one())

    async def get(self, ctx: SessionContext, sid: str) -> SandboxRow | None:
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(f"SELECT {_COLUMNS} FROM app.coder_sandboxes WHERE sid = :sid"),
                    {"sid": sid},
                )
            ).mappings()
            m = found.one_or_none()
        return None if m is None else _row(m)

    async def by_session(self, ctx: SessionContext, session_id: str) -> SandboxRow | None:
        """The sandbox row of a Coder chat (its newest, should there ever be two)."""
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.coder_sandboxes"
                        " WHERE session_id = cast(:chat AS uuid) AND state <> 'deleted'"
                        " ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"chat": session_id},
                )
            ).mappings()
            m = found.one_or_none()
        return None if m is None else _row(m)

    async def list(self, ctx: SessionContext) -> list[SandboxRow]:
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        f"SELECT {_COLUMNS} FROM app.coder_sandboxes"
                        " WHERE state <> 'deleted' ORDER BY created_at DESC"
                    )
                )
            ).mappings()
            return [_row(m) for m in found.all()]

    async def mark_running(self, ctx: SessionContext, sid: str, gateway_ip: str) -> int:
        """Rows moved; 0 when a stop or the sweep took the row out of `creating` first."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET state = 'running', started_at = now(),"
                    " gateway_ip = :gw WHERE sid = :sid AND state = 'creating'"
                ),
                {"sid": sid, "gw": gateway_ip},
            )
        return cast("CursorResult[Any]", result).rowcount or 0

    async def restart(
        self,
        ctx: SessionContext,
        sid: str,
        model_token_hash: bytes,
        desktop: bool | None = None,
    ) -> SandboxRow | None:
        """A stopped row back to `creating` with a fresh token hash, and the desktop switched when
        `desktop` is given; None when it was not `stopped`. The relay generation is the one the stop
        bumped, so the relay secret is fresh too. `started_at` restarts the sweep's create timeout
        and the owner's activity the idle clock, so a session stopped for being idle is not stopped
        again on the next sweep."""
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.coder_sandboxes SET state = 'creating',"
                        " model_token_hash = :hash, stopped_reason = NULL, started_at = now(),"
                        " last_owner_activity_at = now(),"
                        " desktop = coalesce(cast(:desktop AS boolean), desktop)"
                        " WHERE sid = :sid AND state = 'stopped'"
                        f" RETURNING {_COLUMNS}"
                    ),
                    {"sid": sid, "hash": model_token_hash, "desktop": desktop},
                )
            ).mappings()
            m = found.one_or_none()
        return None if m is None else _row(m)

    async def revoke(
        self, ctx: SessionContext, sid: str, *, state: str, reason: str, only_live: bool = False
    ) -> None:
        """Both secrets die here: the token hash is cleared, the relay generation bumped.
        `only_live` is for a caller outside the sid's lock: a delete that landed between its
        read and this write must not be turned back into `stopped`."""
        live = " AND state IN ('creating', 'running')" if only_live else ""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET state = :state, stopped_reason = :reason,"
                    " model_token_hash = NULL, relay_generation = relay_generation + 1,"
                    " gateway_ip = NULL, turn_open_until = NULL, turn_start_seq = NULL"
                    " WHERE sid = :sid" + live
                ),
                {"sid": sid, "state": state, "reason": reason[:300]},
            )

    async def set_network(
        self, ctx: SessionContext, sid: str, mode: str, extra_hosts: tuple[str, ...]
    ) -> SandboxRow | None:
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.coder_sandboxes SET network_mode = :mode,"
                        " extra_hosts = :hosts WHERE sid = :sid"
                        f" RETURNING {_COLUMNS}"
                    ),
                    {"sid": sid, "mode": mode, "hosts": list(extra_hosts)},
                )
            ).mappings()
            m = found.one_or_none()
        return None if m is None else _row(m)

    async def open_turn(
        self, ctx: SessionContext, sid: str, *, start_seq: int, until: datetime
    ) -> int:
        """Record a live turn (C3); 0 rows when the session is no longer running."""
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET turn_start_seq = :seq,"
                    " turn_open_until = :until WHERE sid = :sid AND state = 'running'"
                ),
                {"sid": sid, "seq": start_seq, "until": until},
            )
        return cast("CursorResult[Any]", result).rowcount or 0

    async def set_turn_open_until(self, ctx: SessionContext, sid: str, until: datetime) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET turn_open_until = :until"
                    " WHERE sid = :sid AND state = 'running'"
                ),
                {"sid": sid, "until": until},
            )

    async def close_turn(self, ctx: SessionContext, sid: str, grace_until: datetime) -> None:
        """The turn is over: no live run, completions only until the grace runs out."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET turn_start_seq = NULL,"
                    " turn_open_until = :until WHERE sid = :sid AND state = 'running'"
                ),
                {"sid": sid, "until": grace_until},
            )

    async def set_acp_session(self, ctx: SessionContext, sid: str, acp_id: str | None) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("UPDATE app.coder_sandboxes SET acp_session_id = :acp WHERE sid = :sid"),
                {"sid": sid, "acp": acp_id},
            )

    async def set_state(self, ctx: SessionContext, sid: str, state: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("UPDATE app.coder_sandboxes SET state = :state WHERE sid = :sid"),
                {"sid": sid, "state": state},
            )

    async def touch(self, ctx: SessionContext, sid: str) -> None:
        """Owner activity, the only thing idle stop counts (never model calls)."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.coder_sandboxes SET last_owner_activity_at = now() WHERE sid = :sid"
                ),
                {"sid": sid},
            )

    async def by_token(self, token: str) -> TokenRow | None:
        try:
            digest = token_hash(token)
        except ValueError:
            return None
        async with scoped_session(self._maker, _ANON) as session:
            found = (
                await session.execute(
                    text(
                        "SELECT sid, owner_id::text AS owner_id, model, state, turn_open_until,"
                        " network_mode, extra_hosts, repo_url, desktop"
                        " FROM app.coder_session_by_token_hash(:h)"
                    ),
                    {"h": digest},
                )
            ).mappings()
            m = found.one_or_none()
        return None if m is None else TokenRow(**_hosts(m))

    async def sweep_rows(self) -> list[SweepRow]:
        async with scoped_session(self._maker, _SYSTEM) as session:
            found = (
                await session.execute(
                    text(
                        "SELECT sid, owner_id::text AS owner_id, state, model, created_at,"
                        " started_at, last_owner_activity_at, network_mode, extra_hosts, repo_url"
                        " FROM app.coder_sweep_rows()"
                    )
                )
            ).mappings()
            return [SweepRow(**_hosts(m)) for m in found.all()]


# --- the lifecycle ----------------------------------------------------------------------------


async def _default_code_hosts() -> tuple[str, ...]:
    return netmode.DEFAULT_CODE_HOSTS


@dataclass
class CoderDeps:
    repo: SandboxRepo
    registry: CoderRegistry
    residency: ResidencyCoordinator | None
    ledger: ReservationLedger | None
    supervisor: httpx.AsyncClient
    token: str
    relay_key: RelayKey
    limits: Callable[[], Awaitable[CoderSettings]]
    engine: Callable[[], Awaitable[engines.Engine]]
    public_address: PublicAddress | None
    gateway_client: Callable[..., httpx.AsyncClient] = httpx.AsyncClient
    # Check-and-insert is one critical section, so two creates cannot both pass the cap.
    create_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The owner's Code host list (Settings).
    code_hosts: Callable[[], Awaitable[tuple[str, ...]]] = _default_code_hosts
    # Reading the rows and pushing coder-egress's lists from them is one critical section,
    # so an older read never lands after a newer one.
    egress_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Sessions whose clone is in flight (held under egress_lock): an Off session reaches its
    # repo's host until the clone returns. In memory, since a clone does not outlive the api.
    cloning: set[str] = field(default_factory=set)
    # A narrowing's second cut, after the gateway's hold on new tunnels (CUT_HOLD_S) has run
    # out: what Squid's reload took longer than the push to apply is cut then.
    recut_after_s: float = 6.0
    background: set[asyncio.Task[None]] = field(default_factory=set)


async def resolve_model(deps: CoderDeps, requested: str | None) -> str:
    active = await deps.engine()
    sole = local_catalog.sole_model(active)
    if active not in engines.SELECTABLE or sole is None:
        raise CoderRefused(409, "Coder needs the Gufo engine and its model; neither is serving")
    if requested is not None and requested != sole.served_model:
        raise CoderRefused(409, f"the pooled engine serves {sole.served_model}, not {requested!r}")
    return sole.served_model


def check_vision(served: str, desktop: bool) -> None:
    """The desktop's screenshots are the agent's eyes (C6b): refused, with the reason,
    for a model that cannot see them."""
    if desktop and not local_catalog.supports_vision(served):
        raise CoderRefused(
            409, f"the desktop needs a model that can see images, and {served} cannot"
        )


async def push_limits(deps: CoderDeps) -> CoderSettings:
    limits = await deps.limits()
    await coder_sup.set_limits(
        deps.supervisor,
        deps.token,
        max_live=limits.max_live,
        disk_gb=limits.disk_gb,
        disk_total_gb=limits.disk_total_gb,
    )
    return limits


async def _push_modes_locked(deps: CoderDeps) -> None:
    rows = [r for r in await deps.repo.sweep_rows() if r.state in LIVE_STATES]
    table = netmode.egress_table(
        [
            (
                r.sid,
                r.network_mode,
                r.extra_hosts,
                netmode.repo_host(r.repo_url),
                r.sid in deps.cloning,
            )
            for r in rows
        ],
        await deps.code_hosts(),
    )
    await coder_sup.egress_modes(deps.supervisor, deps.token, table)


async def push_modes(deps: CoderDeps) -> None:
    """Rebuild coder-egress's per-mode lists from every live row (C2b). Pushed before every
    create, since the supervisor lists a new gateway from what it last got, and by the
    sweep. Raises CoderSupervisorError when the supervisor or coder-egress refuses."""
    async with deps.egress_lock:
        await _push_modes_locked(deps)


def validate_network(mode: object, extra_hosts: object) -> tuple[str, tuple[str, ...]]:
    """A mode and a session's own hosts as the owner sent them; CoderRefused (422) else."""
    try:
        valid = netmode.validate_mode(mode)
        if not isinstance(extra_hosts, list | tuple):
            raise netmode.HostsError("extra_hosts must be a list")
        hosts = netmode.canonical_hosts(extra_hosts, limit=netmode.MAX_EXTRA_HOSTS)
    except netmode.HostsError as exc:
        raise CoderRefused(422, str(exc)) from None
    return valid, hosts


@dataclass(frozen=True)
class Prepared:
    row: SandboxRow
    model_token: str


async def prepare(
    deps: CoderDeps,
    ctx: SessionContext,
    owner_id: str,
    *,
    repo_url: str,
    branch: str,
    model: str | None,
    turn_minutes: int = 0,
    network_mode: str = netmode.DEFAULT_MODE,
    extra_hosts: list[str] | tuple[str, ...] = (),
    desktop: bool = False,
) -> Prepared:
    """Every fast refusal, then the rows. The long part is `launch`. An empty `repo_url`
    starts the session on an empty work dir."""
    repo_url = validate_optional_repo_url(repo_url)
    branch = validate_branch(branch)
    network_mode, hosts = validate_network(network_mode, extra_hosts)
    if not 0 <= turn_minutes <= MAX_TEST_TURN_MIN:
        raise CoderRefused(422, "turn_minutes out of range")
    if deps.public_address is None or not deps.public_address.known:
        raise CoderRefused(503, "the box's public address is not known yet; egress stays shut")
    if deps.residency is None or deps.ledger is None:
        raise CoderRefused(503, "Coder needs the on-box model ledger")
    served = await resolve_model(deps, model)
    check_vision(served, desktop)
    limits = await deps.limits()
    async with deps.create_lock:
        live = [r for r in await deps.repo.list(ctx) if r.state in LIVE_STATES]
        other = next((r for r in live if r.model != served), None)
        if other is not None:
            raise CoderRefused(409, f"session {other.sid} holds {other.model}; one model at a time")
        if len(live) >= limits.max_live:
            raise CoderRefused(
                409, f"{len(live)} Coder sessions are live (the cap is {limits.max_live})"
            )
        model_token = new_token()
        turn = datetime.now(UTC) + timedelta(minutes=turn_minutes) if turn_minutes else None
        row = await deps.repo.insert(
            ctx,
            sid=new_sid(),
            owner_id=owner_id,
            repo_url=repo_url,
            branch=branch,
            model=served,
            model_token_hash=token_hash(model_token),
            turn_open_until=turn,
            network_mode=network_mode,
            extra_hosts=hosts,
            desktop=desktop,
        )
    return Prepared(row=row, model_token=model_token)


async def prepare_start(
    deps: CoderDeps, ctx: SessionContext, sid: str, *, desktop: bool | None = None
) -> Prepared:
    """Start a stopped session again on its disk (§3 step 10): create's fast refusals, then
    the row back to `creating` with a fresh model token. The long part is `launch` with no
    clone: the disk keeps the checkout. `desktop` switches the desktop on or off for this
    start and the ones after (C6b): a running sandbox's limits are not changed live, so
    the switch rides a start."""
    if not SID_RE.fullmatch(sid):
        raise CoderRefused(404, "no such Coder session")
    if deps.public_address is None or not deps.public_address.known:
        raise CoderRefused(503, "the box's public address is not known yet; egress stays shut")
    if deps.residency is None or deps.ledger is None:
        raise CoderRefused(503, "Coder needs the on-box model ledger")
    served = await resolve_model(deps, None)
    limits = await deps.limits()
    async with deps.create_lock:
        row = await deps.repo.get(ctx, sid)
        if row is None:
            raise CoderRefused(404, "no such Coder session")
        if row.state != "stopped":
            raise CoderRefused(
                409, f"the Coder session is {row.state}; only a stopped session starts"
            )
        if row.model != served:
            # Never switched silently: OpenCode's session on the disk was made for its model.
            raise CoderRefused(
                409,
                f"this session runs {row.model} but the pooled engine serves {served} now;"
                " switch the engine back, or start a new session",
            )
        check_vision(served, row.desktop if desktop is None else desktop)
        live = [r for r in await deps.repo.list(ctx) if r.state in LIVE_STATES]
        other = next((r for r in live if r.model != served), None)
        if other is not None:
            raise CoderRefused(409, f"session {other.sid} holds {other.model}; one model at a time")
        if len(live) >= limits.max_live:
            raise CoderRefused(
                409, f"{len(live)} Coder sessions are live (the cap is {limits.max_live})"
            )
        model_token = new_token()
        started = await deps.repo.restart(ctx, sid, token_hash(model_token), desktop)
        if started is None:
            raise CoderRefused(409, "the Coder session changed state; read it again")
    return Prepared(row=started, model_token=model_token)


async def launch(
    deps: CoderDeps, ctx: SessionContext, prepared: Prepared, *, clone: bool = True
) -> dict[str, Any]:
    """Reserve, create and, for a new session, clone (`clone=False` starts a stopped one on
    the disk it kept). Any failure leaves the row `stopped` with its reason and the charge
    released once nothing can be running; the disk is kept for the owner to delete."""
    assert deps.residency is not None and deps.ledger is not None
    row = prepared.row
    sid = row.sid
    verb = "create" if clone else "start"
    instance: str | None = None
    built = False
    # A session with no repo has nothing to fetch: its work dir is `git init`ed instead.
    fetch = clone and bool(row.repo_url)
    if fetch:
        # The repo's host is reachable from the first push on, whatever the mode, until the
        # clone has returned (`_end_clone`).
        async with deps.egress_lock:
            deps.cloning.add(sid)
    try:
        async with deps.registry.holding(sid):
            # A stop that landed before this launch took the lock: build nothing (no
            # reservation, so no idle model is evicted for it).
            current = await deps.repo.get(ctx, sid)
            # The generation check catches a stop and a second start that both landed while
            # this launch waited: the row is `creating` again, but for the later start, and
            # this launch's token and relay secret are already revoked.
            if (
                current is None
                or current.state != "creating"
                or current.relay_generation != row.relay_generation
            ):
                raise CoderRefused(409, f"the session was stopped before the {verb} began")
            try:
                reserve = RESERVE_GB + (DESKTOP_GB if row.desktop else 0.0)
                instance = await deps.residency.admit_reservation(
                    f"coder:{sid}", host_gb=reserve, device_gb=reserve
                )
                await push_limits(deps)
                # The supervisor lists the new gateway in its mode from this push.
                await push_modes(deps)
                secret = deps.relay_key.secret(sid, row.relay_generation)
                built = True
                out = await coder_sup.create_session(
                    deps.supervisor,
                    deps.token,
                    sid=sid,
                    model_token=prepared.model_token,
                    relay_secret=secret,
                    model=row.model,
                    context=context_window(row.model),
                    desktop=row.desktop,
                )
                base = gateway_base(out.get("gateway_ip"))
                await deps.ledger.advance(instance, Phase.RESIDENT)
                stopped_first = not await deps.repo.mark_running(ctx, sid, str(out["gateway_ip"]))
            except ResidencyError as exc:
                await deps.repo.revoke(ctx, sid, state="stopped", reason=f"refused: {exc}")
                raise CoderRefused(409, str(exc)) from None
            except coder_sup.CoderSupervisorError as exc:
                # A 409/503 is the supervisor's refusal before it built anything; anything
                # else may have left pieces, which the teardown removes.
                refused = exc.status in (409, 503) or not built
                await _fail(deps, ctx, sid, instance, f"{verb} failed: {exc.detail}", refused)
                raise CoderRefused(exc.status, exc.detail) from None
            except Exception as exc:
                await _fail(deps, ctx, sid, instance, f"{verb} failed: {exc}", not built)
                raise
            if stopped_first:
                # Stopped (or swept) before this launch took the lock: its secrets are
                # already revoked, so take down what was built and clone nothing.
                await _teardown(deps, sid, instance)
                raise CoderRefused(409, f"the session was stopped during its {verb}")
    except BaseException:
        if fetch:
            async with deps.egress_lock:
                deps.cloning.discard(sid)
        raise
    finally:
        deps.registry.drop_sid_lock(sid)
    if not clone:
        return {"sid": sid, "session_id": row.session_id, "model": row.model, "clone": None}
    if fetch:
        try:
            cloned = await run_clone(deps, base, secret, row.repo_url, row.branch)
        finally:
            await _end_clone(deps, ctx, sid)
    else:
        cloned = await run_clone(deps, base, secret, None, row.branch)
    if cloned.get("exit_code") != 0:
        await stop(deps, ctx, sid, reason="clone failed" if fetch else "workspace init failed")
    return {"sid": sid, "session_id": row.session_id, "model": row.model, "clone": cloned}


async def _end_clone(deps: CoderDeps, ctx: SessionContext, sid: str) -> None:
    """Take the clone's allowance away: re-push without it and, when that narrowed the
    session (Off), cut what the gateway has open. A push that fails while it narrows stops
    the session rather than leave the allowance listed."""
    async with deps.egress_lock:
        deps.cloning.discard(sid)
        narrowed = False
        try:
            row = await deps.repo.get(ctx, sid)
            if row is not None and row.state in LIVE_STATES:
                code_hosts = await deps.code_hosts()
                narrowed = netmode.is_narrowing(
                    *_reach(row, code_hosts, cloning=True), *_reach(row, code_hosts, cloning=False)
                )
        except Exception:  # noqa: BLE001 — the push below must still take the allowance away
            log.warning("coder: reading %s after its clone failed", sid, exc_info=True)
            row = None
        try:
            await _push_modes_locked(deps)
            pushed = True
        except coder_sup.CoderSupervisorError:
            log.warning("coder: re-pushing modes after %s's clone failed", sid, exc_info=True)
            pushed = False
    if row is None or not narrowed:
        return
    if not pushed:
        await stop(deps, ctx, sid, reason="the network mode could not be applied after the clone")
        return
    await narrow_cut(deps, row)


async def _fail(
    deps: CoderDeps,
    ctx: SessionContext,
    sid: str,
    instance: str | None,
    reason: str,
    nothing_built: bool,
) -> None:
    assert deps.ledger is not None
    await deps.repo.revoke(ctx, sid, state="stopped", reason=reason)
    if not nothing_built:
        await _teardown(deps, sid, instance)
    elif instance is not None:
        await deps.ledger.discharge(instance)


async def _teardown(deps: CoderDeps, sid: str, instance: str | None) -> None:
    """Remove what a create built (the disk stays), then release its charge. A sandbox that
    may still run keeps its charge; the sweep frees it once it is gone."""
    assert deps.ledger is not None
    try:
        await coder_sup.stop_session(deps.supervisor, deps.token, sid)
    except coder_sup.CoderSupervisorError:
        log.warning("coder create teardown failed sid=%s", sid, exc_info=True)
        return
    if instance is not None:
        await deps.ledger.discharge(instance)


def _detail(resp: httpx.Response) -> str:
    """An error answer's detail: the gateway's own, or the relay's (sandbox text, so
    untrusted like the clone's tails, and capped)."""
    try:
        data = resp.json()
    except ValueError:
        return ""
    detail = data.get("detail") if isinstance(data, dict) else None
    return detail[:200] if isinstance(detail, str) else ""


async def _post_when_ready(
    client: httpx.AsyncClient, url: str, body: dict[str, Any], secret: str
) -> httpx.Response | dict[str, Any]:
    """POST once the relay listens, or the failure to report. Only a call that never
    reached the relay is retried: anything else may have run the command."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READY_DEADLINE_S
    failure: dict[str, Any] = {}
    for attempt in range(READY_TRIES):
        if attempt:
            if loop.time() >= deadline:
                break
            await asyncio.sleep(READY_POLL_S)
        try:
            resp = await client.post(url, json=body, headers={RELAY_HEADER: secret})
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            failure = {"exit_code": None, "error": f"relay unreachable: {type(exc).__name__}"}
            continue
        except httpx.HTTPError as exc:
            return {"exit_code": None, "error": f"relay unreachable: {type(exc).__name__}"}
        if resp.status_code == 502 and _detail(resp) == "relay unreachable":
            failure = {"exit_code": None, "error": "relay answered 502: relay unreachable"}
            continue
        return resp
    return failure


async def run_clone(
    deps: CoderDeps, base: str, secret: str, repo_url: str | None, branch: str
) -> dict[str, Any]:
    """The relay's one-shot `git clone`, through the gateway's proxy, or with no repo the
    `git init` of an empty work dir on `branch`. Never raises: a failed call is reported as
    the clone's result."""
    if repo_url is None:
        argv = ["git", "init", "-q", "-b", branch, WORKDIR]
    else:
        argv = ["git", "clone", "--depth", "50", "--branch", branch, repo_url, WORKDIR]
    body = {"argv": argv, "timeout_s": CLONE_TIMEOUT_S}
    timeout = httpx.Timeout(CLONE_TIMEOUT_S + 60, connect=5.0)
    async with deps.gateway_client(timeout=timeout) as client:
        resp = await _post_when_ready(client, f"{base}/relay/cmd", body, secret)
    if isinstance(resp, dict):
        return resp
    if resp.status_code != 200:
        detail = _detail(resp)
        suffix = f": {detail}" if detail else ""
        return {"exit_code": None, "error": f"relay answered {resp.status_code}{suffix}"}
    try:
        data = resp.json()
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("exit_code"), int):
        return {"exit_code": None, "error": "relay answered a malformed result"}
    return {
        "exit_code": data["exit_code"],
        "stdout_tail": str(data.get("stdout_tail", ""))[-TAIL_CAP:],
        "stderr_tail": str(data.get("stderr_tail", ""))[-TAIL_CAP:],
    }


async def _discharge_sid(deps: CoderDeps, sid: str) -> None:
    if deps.ledger is None:
        return
    for charge in await deps.ledger.coder_rows():
        if charge.served_model == f"coder:{sid}":
            await deps.ledger.discharge(charge.instance_id)


async def stop(
    deps: CoderDeps, ctx: SessionContext, sid: str, *, reason: str, state: str = "stopped"
) -> SandboxRow:
    """Revoke, then tear down. A supervisor failure leaves the row stopped (its secrets are
    dead already) and the sweep removes the containers.

    Under the sid's lock, the one a launch holds while it builds: a stop during a create
    waits for it and then removes what it built, rather than racing it."""
    if not SID_RE.fullmatch(sid):
        raise CoderRefused(404, "no such Coder session")
    # Revoke at once, before waiting out a create that may take minutes: both secrets die
    # now, and the launch, finding its row no longer `creating`, tears down what it built.
    revoked = await _revoke_live(deps, ctx, sid, reason=reason, state=state)
    async with deps.registry.holding(sid):
        current = await deps.repo.get(ctx, sid)
        if (
            revoked is not None
            and current is not None
            and current.state in LIVE_STATES
            and current.started_at != revoked.started_at
        ):
            # The owner started it again while this stop waited for the lock (a start
            # resets `started_at`): the later action wins, and that start owns the row.
            return current
        return await stop_locked(deps, ctx, sid, reason=reason, state=state)


async def _revoke_live(
    deps: CoderDeps, ctx: SessionContext, sid: str, *, reason: str, state: str
) -> SandboxRow | None:
    """The row as this revoke left it, or None when there was no row."""
    row = await deps.repo.get(ctx, sid)
    if row is not None and row.state in LIVE_STATES:
        await deps.repo.revoke(ctx, sid, state=state, reason=reason, only_live=True)
        deps.registry.forget(sid)
        row = await deps.repo.get(ctx, sid)
    return row


async def stop_locked(
    deps: CoderDeps, ctx: SessionContext, sid: str, *, reason: str, state: str = "stopped"
) -> SandboxRow:
    """`stop` for a caller already holding the sid's lock (the sweep); the lock is not
    re-entrant."""
    row = await deps.repo.get(ctx, sid)
    if row is None:
        raise CoderRefused(404, "no such Coder session")
    if row.state in ("deleting", "deleted"):
        return row
    if row.state in LIVE_STATES:
        await deps.repo.revoke(ctx, sid, state=state, reason=reason)
    deps.registry.forget(sid)
    try:
        await coder_sup.stop_session(deps.supervisor, deps.token, sid)
    except coder_sup.CoderSupervisorError:
        log.warning("coder stop: supervisor failed sid=%s; the sweep retries", sid, exc_info=True)
    else:
        await _discharge_sid(deps, sid)
    found = await deps.repo.get(ctx, sid)
    assert found is not None
    return found


async def delete(deps: CoderDeps, ctx: SessionContext, sid: str) -> SandboxRow:
    """Stop, then mark `deleting`: the sweep (or `finish_delete`) removes the disk. Under the
    sid's lock, like `stop`."""
    if not SID_RE.fullmatch(sid):
        raise CoderRefused(404, "no such Coder session")
    await _revoke_live(deps, ctx, sid, reason="deleted", state="stopped")
    async with deps.registry.holding(sid):
        row = await stop_locked(deps, ctx, sid, reason="deleted")
        if row.state != "deleted":
            await deps.repo.set_state(ctx, sid, "deleting")
        found = await deps.repo.get(ctx, sid)
    assert found is not None
    return found


async def finish_delete(deps: CoderDeps, ctx: SessionContext, sid: str) -> bool:
    """The disk goes, and the row becomes `deleted`. False when the supervisor refused."""
    try:
        deleted = await coder_sup.delete_session(deps.supervisor, deps.token, sid)
    except coder_sup.CoderSupervisorError:
        log.warning("coder delete: supervisor failed sid=%s", sid, exc_info=True)
        return False
    await deps.repo.set_state(ctx, sid, "deleted")
    await _discharge_sid(deps, sid)
    return deleted


# --- network modes (C2b) -----------------------------------------------------------------------


async def cut_tunnels(deps: CoderDeps, row: SandboxRow) -> int | None:
    """Have the session's gateway end its open :3128 connections, which coder-egress's new
    lists do not reach; how many, or None when the gateway did not answer (coder-egress's
    tunnel lifetime is then the backstop)."""
    try:
        base = gateway_base(row.gateway_ip)
    except CoderRefused:
        return None
    secret = deps.relay_key.secret(row.sid, row.relay_generation)
    try:
        async with deps.gateway_client(timeout=httpx.Timeout(10.0, connect=5.0)) as client:
            resp = await client.post(f"{base}/egress/cut", headers={RELAY_HEADER: secret})
        cut = resp.json().get("cut") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError, AttributeError):
        cut = None
    if not isinstance(cut, int) or isinstance(cut, bool):
        log.warning("coder: the gateway of %s did not cut its tunnels", row.sid)
        return None
    return cut


# --- chat attachments -------------------------------------------------------------------------

# A file the owner attaches in a Coder chat: the gateway and the relay hold the same cap.
UPLOAD_MAX_BYTES: Final = 25 * 1024 * 1024
UPLOAD_NAME_HEADER: Final = "X-Upload-Name"
UPLOAD_ANSWER_CAP: Final = 4096
UPLOAD_DEADLINE_S: Final = 120.0
# What the relay writes: `~/uploads/` and a name from its own plain character set.
UPLOAD_PATH_RE: Final = re.compile(r"/home/coder/uploads/[A-Za-z0-9._ ()+-]{1,130}")


async def upload_file(deps: CoderDeps, row: SandboxRow, filename: str, data: bytes) -> str:
    """Write one attached file into the session's `~/uploads` through its gateway and
    relay; the path the relay chose (it never overwrites, so a second `shot.png` becomes
    `shot (2).png`). The relay cleans the name; it travels base64url so any name fits a
    header. CoderRefused when the file is too big or the sandbox did not take it.

    The answer is sandbox-written: read raw and capped (never inflated by httpx), under
    one deadline for the whole call (httpx's timeout is per read, which a relay dribbling
    bytes would never trip while the turn's claim waits), and its path is accepted only
    in the shape the relay writes."""
    if len(data) > UPLOAD_MAX_BYTES:
        raise CoderRefused(413, f"{filename} is over {UPLOAD_MAX_BYTES // (1024 * 1024)} MB")
    base = gateway_base(row.gateway_ip)
    secret = deps.relay_key.secret(row.sid, row.relay_generation)
    # Cut on a character boundary, so the relay can still decode the name.
    raw_name = filename.encode()[:1024].decode("utf-8", "ignore").encode()
    name = base64.urlsafe_b64encode(raw_name).decode().rstrip("=")
    headers = {RELAY_HEADER: secret, UPLOAD_NAME_HEADER: name, "Accept-Encoding": "identity"}

    async def post() -> tuple[int, bytes]:
        async with (
            deps.gateway_client(timeout=httpx.Timeout(60.0, connect=5.0)) as client,
            client.stream("POST", f"{base}/relay/upload", content=data, headers=headers) as resp,
        ):
            return resp.status_code, await web_tools.read_capped(resp, UPLOAD_ANSWER_CAP)

    try:
        status, body = await asyncio.wait_for(post(), UPLOAD_DEADLINE_S)
    except TimeoutError:
        raise CoderRefused(504, f"the sandbox took too long to take {filename}") from None
    except (httpx.HTTPError, web_tools.ToolError) as exc:
        raise CoderRefused(502, f"the sandbox did not answer ({type(exc).__name__})") from None
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    path = answer.get("path") if isinstance(answer, dict) else None
    if status != 200 or not isinstance(path, str) or not UPLOAD_PATH_RE.fullmatch(path):
        detail = answer.get("detail") if isinstance(answer, dict) else None
        why = detail[:200] if isinstance(detail, str) and detail else str(status)
        raise CoderRefused(502, f"the sandbox did not take {filename}: {why}")
    return path


PREVIEW_HEAD: Final = 2048
# The relay's own body cap: a probe never holds more of a preview than it would pass.
PREVIEW_CAP: Final = 1024 * 1024


async def preview_probe(deps: CoderDeps, row: SandboxRow, port: int) -> dict[str, Any]:
    """One GET of the session's preview port through its gateway and relay (C3), for the
    debug console: the status, type and size, and the head of the body (sandbox-written,
    untrusted text). CoderRefused when the session has no gateway or the port is outside
    the preview pool; the gateway's own refusals come back as its status."""
    if port not in range(5173, 5200):
        raise CoderRefused(422, "a preview port is 5173-5199")
    base = gateway_base(row.gateway_ip)
    secret = deps.relay_key.secret(row.sid, row.relay_generation)
    headers = {RELAY_HEADER: secret, "Accept-Encoding": "identity"}
    try:
        async with (
            deps.gateway_client(timeout=httpx.Timeout(20.0, connect=5.0)) as client,
            client.stream("GET", f"{base}/preview/{port}/", headers=headers) as resp,
        ):
            # Read raw and capped, at most one layer decoded: a sandbox-written body is
            # never inflated by httpx (CODER_SESSIONS_PLAN C3 note).
            body = await web_tools.read_capped(resp, PREVIEW_CAP)
    except httpx.HTTPError as exc:
        raise CoderRefused(502, f"the gateway did not answer ({type(exc).__name__})") from None
    except web_tools.ToolError as exc:
        raise CoderRefused(502, f"the preview's body was refused: {exc}") from None
    return {
        "status": resp.status_code,
        "content_type": resp.headers.get("content-type", ""),
        "bytes": len(body),
        "head": body[:PREVIEW_HEAD].decode("utf-8", errors="replace"),
    }


async def narrow_cut(deps: CoderDeps, row: SandboxRow) -> int | None:
    """A narrowing's cuts. `squid -k reconfigure` returns before the new lists are live, so a
    CONNECT checked in between passes under the old ones: the gateway refuses new tunnels for
    a hold after each cut, and a second cut once that hold has run out ends what got through
    a reload slower than it (in the background; logged). The first cut's count; None when
    the gateway did not answer, or has no address yet (nothing to dial)."""
    if row.gateway_ip is None:
        return None
    cut = await cut_tunnels(deps, row)

    async def again() -> None:
        try:
            await asyncio.sleep(deps.recut_after_s)
            late = await cut_tunnels(deps, row)
        except Exception:  # noqa: BLE001 — best effort; client_lifetime is the backstop
            log.warning("coder: second cut for %s failed", row.sid, exc_info=True)
            return
        log.info("coder: second cut for %s ended %s tunnels", row.sid, late)

    task = asyncio.create_task(again())
    deps.background.add(task)
    task.add_done_callback(deps.background.discard)
    return cut


def _reach(
    row: SandboxRow, code_hosts: tuple[str, ...], *, cloning: bool
) -> tuple[str, tuple[str, ...]]:
    return netmode.effective_reach(
        row.network_mode,
        code_hosts,
        row.extra_hosts,
        netmode.repo_host(row.repo_url),
        cloning=cloning,
    )


async def set_network(
    deps: CoderDeps,
    ctx: SessionContext,
    sid: str,
    *,
    network_mode: object,
    extra_hosts: object = None,
) -> tuple[SandboxRow, int | None]:
    """Change a session's mode (and its own hosts, when given). A live session's lists are
    pushed at once, and a narrowing cuts its gateway's open tunnels; a stopped one keeps the
    mode for its next start. A push the supervisor refuses puts the old mode back. The row,
    and how many tunnels were cut (None when none needed cutting or the cut failed)."""
    if not SID_RE.fullmatch(sid):
        raise CoderRefused(404, "no such Coder session")
    async with deps.egress_lock:
        row = await deps.repo.get(ctx, sid)
        if row is None or row.state in ("deleting", "deleted"):
            raise CoderRefused(404, "no such Coder session")
        mode, hosts = validate_network(
            network_mode, row.extra_hosts if extra_hosts is None else extra_hosts
        )
        updated = await deps.repo.set_network(ctx, sid, mode, hosts)
        if updated is None:
            raise CoderRefused(404, "no such Coder session")
        if row.state not in LIVE_STATES:
            return updated, None
        try:
            await _push_modes_locked(deps)
        except coder_sup.CoderSupervisorError as exc:
            await deps.repo.set_network(ctx, sid, row.network_mode, row.extra_hosts)
            try:
                await _push_modes_locked(deps)
            except coder_sup.CoderSupervisorError:
                log.warning("coder: re-pushing modes after a failed change failed", exc_info=True)
            raise CoderRefused(503, f"the network change was not applied ({exc.detail})") from None
        code_hosts = await deps.code_hosts()
        cloning = sid in deps.cloning
        narrowed = netmode.is_narrowing(
            *_reach(row, code_hosts, cloning=cloning),
            *_reach(updated, code_hosts, cloning=cloning),
        )
    if not narrowed or updated.state not in LIVE_STATES:
        return updated, None
    return updated, await narrow_cut(deps, updated)


async def apply_code_hosts(
    deps: CoderDeps, ctx: SessionContext, old_hosts: tuple[str, ...]
) -> list[str]:
    """After the owner's Code list changed: push the lists, then cut the open tunnels of
    every live Code session the change narrowed. The sids cut."""
    async with deps.egress_lock:
        await _push_modes_locked(deps)
        new_hosts = await deps.code_hosts()
        rows = [
            r
            for r in await deps.repo.list(ctx)
            if r.state in LIVE_STATES
            and r.network_mode == "code"
            and netmode.is_narrowing(
                *_reach(r, old_hosts, cloning=r.sid in deps.cloning),
                *_reach(r, new_hosts, cloning=r.sid in deps.cloning),
            )
        ]
    cut: list[str] = []
    for row in rows:
        if await narrow_cut(deps, row) is not None:
            cut.append(row.sid)
    return cut
