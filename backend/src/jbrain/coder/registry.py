"""The api's in-process record of live Coder model tokens (CODER_SESSIONS_PLAN C1).

C1 mints a token only for the debug smoke, and the api runs one uvicorn worker
(`backend/Dockerfile`'s CMD sets no `--workers`), so the registry lives in memory: a
restart forgets every token, which revokes it, and the gateway's next call is a 401. C2's
sessions keep the hash in `coder_sandboxes` instead; the registry only holds their
per-sid queue lock and stats.

Only `sha256(token)` is kept, so a dump of this process's state does not hand out a
credential; a lookup by digest is constant-time in the secret that matters.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import re
import secrets
import string
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

SID_RE = re.compile(r"^[a-z0-9]{11}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
_SID_ALPHABET = string.ascii_lowercase + string.digits


def new_sid() -> str:
    return "".join(secrets.choice(_SID_ALPHABET) for _ in range(11))


def new_token() -> str:
    """32 random bytes as 43 url-safe base64 characters, the shape the supervisor validates."""
    return secrets.token_urlsafe(32)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


@dataclass
class SmokeHooks:
    """Smoke-only faults, by 1-based completion number: hold one for `hold_s` then serve it,
    fail another with a 500. Never set on a session token."""

    hold_completion: int | None = None
    fail_completion: int | None = None
    hold_s: float = 360.0


@dataclass
class CoderStats:
    """What the coder route saw for one token, for the smoke's report."""

    completions: int = 0
    tool_schema_refusals: int = 0
    image_refusals: int = 0
    other_refusals: int = 0
    busy: int = 0
    usage: list[dict[str, Any]] = field(default_factory=list)
    held: dict[str, Any] | None = None
    failed: dict[str, Any] | None = None
    mcp_calls: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "completions": self.completions,
            "tool_schema_refusals": self.tool_schema_refusals,
            "image_refusals": self.image_refusals,
            "other_refusals": self.other_refusals,
            "busy": self.busy,
            "usage": list(self.usage),
            "held": self.held,
            "failed": self.failed,
            "mcp_calls": self.mcp_calls,
        }


@dataclass
class CoderSession:
    sid: str
    model: str
    hooks: SmokeHooks | None = None
    stats: CoderStats = field(default_factory=CoderStats)
    # Completions are queued one at a time per session (plan §3 step 8).
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # The network mode (C2b) the MCP tools are held to, refreshed from the row on every
    # call. Off unless set, so a session whose mode was never read reaches nothing.
    network_mode: str = "off"
    extra_hosts: tuple[str, ...] = ()
    # The repo's host, on a Code session's list for its fetches.
    repo_host: str | None = None
    # The desktop (C6b), read off the row like the mode: its tools are allowed only then.
    desktop: bool = False
    # The repo's name, which Box vitals lists the session's model calls under.
    repo: str = ""
    # Screenshot answers by their source's SHA-256 (C6b; llm_route's `_ScreenshotAnswer`):
    # OpenCode resends the whole history on every call, and each screenshot is asked of
    # the supervisor once. Newest last, capped; one session's calls ask one at a time.
    screenshots: OrderedDict[str, Any] = field(default_factory=OrderedDict)
    screenshot_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # When this session's recent re-encodes started (monotonic): a budget per minute, so
    # one session cannot hold the supervisor's two decoders for every other one.
    reencodes: deque[float] = field(default_factory=deque)
    # The subagent children (OpenCode session ids) holding this session's subagent slot
    # keys, by key index, least recently used first (llm_route's `slot_key`).
    sub_keys: OrderedDict[str, int] = field(default_factory=OrderedDict)


# The usage list is for a report, not an audit: a runaway session must not grow it forever.
MAX_USAGE_ROWS = 1000


class CoderRegistry:
    def __init__(self) -> None:
        self._by_digest: dict[str, CoderSession] = {}
        # sids whose smoke job is live: the bookkeeping sweep treats them as running and
        # never touches their ledger row.
        self.live_smokes: set[str] = set()
        # One lock per sid, shared by a create (the smoke) and the sweep, so the sweep can
        # never drop the reservation of a sandbox still being built.
        self._sid_locks: dict[str, asyncio.Lock] = {}
        self._sid_users: dict[str, int] = {}
        # C2 sessions' tokens live in `coder_sandboxes`; this keeps one in-process session per
        # sid so its completions still queue on one lock and its stats accumulate.
        self._by_sid: dict[str, CoderSession] = {}
        # Open pty sockets per sid, capped by the bridge.
        self.pty_open: dict[str, int] = {}
        # In-flight completions' producer tasks per sid (C3): a turn's close or budget
        # expiry aborts them from the api side, and an update waits for none to be left.
        self.streams: dict[str, set[asyncio.Task[Any]]] = {}

    def track_stream(self, sid: str, task: asyncio.Task[Any]) -> None:
        self.streams.setdefault(sid, set()).add(task)

    def untrack_stream(self, sid: str, task: asyncio.Task[Any]) -> None:
        tasks = self.streams.get(sid)
        if tasks is not None:
            tasks.discard(task)
            if not tasks:
                del self.streams[sid]

    def abort_streams(self, sid: str) -> int:
        """Cancel the session's in-flight completions; how many there were."""
        tasks = list(self.streams.get(sid, ()))
        for task in tasks:
            task.cancel()
        return len(tasks)

    @property
    def inflight(self) -> int:
        return sum(len(t) for t in self.streams.values())

    def register(self, token: str, session: CoderSession) -> None:
        if not TOKEN_RE.fullmatch(token) or not SID_RE.fullmatch(session.sid):
            raise ValueError("malformed coder token or sid")
        self._by_digest[digest(token)] = session

    def revoke(self, token: str) -> None:
        self._by_digest.pop(digest(token), None)

    def lookup(self, token: str) -> CoderSession | None:
        if not TOKEN_RE.fullmatch(token):
            return None
        return self._by_digest.get(digest(token))

    def sid_lock(self, sid: str) -> asyncio.Lock:
        lock = self._sid_locks.get(sid)
        if lock is None:
            lock = self._sid_locks[sid] = asyncio.Lock()
        return lock

    def sid_locked(self, sid: str) -> bool:
        """Whether something holds or waits on `sid`'s lock, without creating one."""
        lock = self._sid_locks.get(sid)
        return self._sid_users.get(sid, 0) > 0 or (lock is not None and lock.locked())

    @contextlib.asynccontextmanager
    async def holding(self, sid: str) -> AsyncIterator[None]:
        """Hold `sid`'s lock, counted from before the wait: a lock is dropped only when no
        one holds or waits on it. `Lock.locked()` is already False after a release while a
        waiter is still queued, so dropping on that alone would hand a second caller a
        fresh lock beside the waiter."""
        lock = self.sid_lock(sid)
        self._sid_users[sid] = self._sid_users.get(sid, 0) + 1
        try:
            async with lock:
                yield
        finally:
            left = self._sid_users[sid] - 1
            if left:
                self._sid_users[sid] = left
            else:
                del self._sid_users[sid]
                if not lock.locked():
                    self._sid_locks.pop(sid, None)

    def drop_sid_lock(self, sid: str) -> None:
        lock = self._sid_locks.get(sid)
        if lock is not None and not lock.locked() and not self._sid_users.get(sid):
            del self._sid_locks[sid]

    def session_for(self, sid: str, model: str) -> CoderSession:
        """The in-process session of a database-backed sid; a model change makes a new one."""
        session = self._by_sid.get(sid)
        if session is None or session.model != model:
            session = self._by_sid[sid] = CoderSession(sid=sid, model=model)
        return session

    def forget(self, sid: str) -> None:
        self._by_sid.pop(sid, None)
