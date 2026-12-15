"""The Coder runner: a Coder chat's turns, driven over ACP in the session's sandbox
(CODER_SESSIONS_PLAN §3 step 7, §5 C3).

A turn rides the chat run machinery jerv's do — `live_turns`, the frame buffer, the run bus,
`GET /chat/runs/{id}/stream`, the `live-run` snapshot, cancel — through `jbrain.agent.live_turn`,
but never jerv's handler: the prompt and the answer never reach the wall display or the speech
sidecar (sandbox text is data, Invariant 11), Coder turns take none of jerv's concurrent-turn
slots (their own cap is the owner's live-session limit), and their run kind is `coder`, which
the stranded-run reapers skip.

**One turn.** Connect to the session's `/relay` through its gateway with the relay secret,
from now on (`FROM_NOW`); make sure OpenCode has the session's ACP session (initialize, then
`session/resume` when advertised, else `session/load` with its replay consumed outside the
turn under the turn's caps and 60 s, else a fresh `session/new` whose first prompt carries a
summary of the last turns); set the owner's Plan/Build pick with `session/set_mode` (every
turn, since OpenCode holds a session's mode in memory only); record the relay sequence the
turn starts after (`turn_start_seq`) with only the after-window open; send `session/prompt`
under the deterministic id `prompt-<start seq>`, and only then grant the turn its minutes in
`turn_open_until`; translate every update into chat events (`acp_translate`). The turn ends
on the prompt's answer, an owner Stop (ACP `session/cancel`, and the session's in-flight
completions aborted from the api side), a cap (20,000 frames, 48 MiB raw, 8 MiB translated),
the budget (completions, and minutes not held for an update), or the agent going away.
Outside a turn the runner holds no socket: it stops reading, and resumes from the relay's
sequence next time.

**Surviving an api restart.** The turn lives in the sandbox, so a restart must not end it:
the lifespan shutdown detaches Coder turns (`CoderTurn.detach`: the local task stops, no
`session/cancel`, no run close, `turn_open_until` untouched), and at start `boot` finds every
session with a live turn, answers its completions `503 X-Coder-Hold: reattach` until it is
back, reconnects from `turn_start_seq` into a fresh accumulator under a new run id (the old
run closed as `resumed`), and waits for the same `prompt-<start seq>` answer, with only the
minutes the row says are left. A turn with none left (its prompt never sent, or its minutes
spent) is closed as `interrupted` without reconnecting, as is one whose sandbox is gone.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol

import websockets

from jbrain.agent.contracts import (
    ChatEvent,
    DoneEvent,
    SubagentUsageEvent,
    TextDelta,
    UsageEvent,
)
from jbrain.agent.live_turn import _LiveTurn
from jbrain.agent.run_bus import announce
from jbrain.agent.transcript_accumulator import TranscriptAccumulator
from jbrain.coder.acp_client import (
    FRAME_CAP,
    FROM_NOW,
    LINE_CAP,
    MAX_QUEUE,
    SUBAGENT,
    AcpConnection,
    AcpError,
    AgentGone,
    Socket,
)
from jbrain.coder.acp_translate import Translator, TurnCapExceeded
from jbrain.coder.sessions import (
    RELAY_HEADER,
    CoderDeps,
    CoderRefused,
    SandboxRow,
    context_window,
    gateway_base,
    owner_ctx,
)
from jbrain.db.session import SessionContext

log = logging.getLogger(__name__)

RUN_KIND: Final = "coder"
PROMPT_VERSION: Final = "coder-1"
WORKDIR: Final = "/home/coder/work"
# OpenCode's after-turn title call still gets completions this long, and at most this many:
# the window is bounded in memory whether or not the row's close was written.
GRACE: Final = timedelta(minutes=2)
GRACE_COMPLETIONS: Final = 4
GRACE_TOMBSTONE_S: Final = 24 * 3600.0
LOAD_TIMEOUT_S: Final = 60.0
RPC_TIMEOUT_S: Final = 60.0
# The OpenCode primary agents a turn may run as (its ACP session modes): build is its default,
# plan its no-edit agent (`deploy/coder/opencode.json`'s `agent.plan`: a guardrail against an
# early edit, not a boundary; the sandbox is that).
MODES: Final = frozenset({"build", "plan"})
CANCEL_WAIT_S: Final = 30.0
TICK_S: Final = 1.0
# How often a turn re-writes `turn_open_until` while an update holds it.
EXTEND_EVERY_S: Final = 60.0
SUMMARY_TURNS: Final = 6
SUMMARY_CHARS: Final = 2000
MAX_ACP_ID: Final = 200
UPDATE_POLL_S: Final = 5.0
# The gateway retries a held completion every 5 s: a `busy` not seen again for three of
# those is over (the sandbox gave up, or the turn moved on without a completion).
BUSY_FRESH_S: Final = 15.0
RESUMED_NOTE: Final = "_(Resumed with a summary of the earlier conversation.)_\n\n"
# A turn the api cut says so in the chat: otherwise it just stops, mid-thought, and reads as
# a hang (owner, 2026-12-13).
END_NOTES: Final = {
    "truncated": "The turn stopped: it streamed more than one turn may hold. "
    "Send a message to carry on from here.",
    "turn_budget": "The turn stopped at its time limit (Settings, Coder). "
    "Send a message to carry on from here.",
}

Connect = Callable[[str, str], Awaitable[Socket]]


async def ws_connect(url: str, secret: str) -> Socket:
    """The session gateway's `/relay`, authenticated with the relay secret."""
    return await websockets.connect(
        url,
        additional_headers={RELAY_HEADER: secret},
        max_size=FRAME_CAP,
        max_queue=MAX_QUEUE,
        open_timeout=10,
    )


def relay_url(row: SandboxRow) -> str:
    return gateway_base(row.gateway_ip).replace("http://", "ws://", 1) + "/relay"


def valid_acp_id(value: object) -> str | None:
    if isinstance(value, str) and 0 < len(value) <= MAX_ACP_ID and value.isprintable():
        return value
    return None


# The most of an interruption's reason a turn keeps (a stderr tail plus its framing).
REASON_CHARS = 1000


# Room on the prompt's ACP line for its envelope and a resumed session's note.
PROMPT_HEADROOM = 64 * 1024


def prompt_fits(text: str, images: Sequence[str]) -> bool:
    """Whether the prompt fits one ACP line: the relay drops a longer one, and the turn
    with it. The text is measured as it is sent (JSON, non-ASCII escaped)."""
    size = len(json.dumps(text)) + sum(len(i) + 64 for i in images)
    return size + PROMPT_HEADROOM <= LINE_CAP


class Attachments(Protocol):
    """The owner's files for one turn (`jbrain.coder.attachments`)."""

    async def upload(self, row: SandboxRow) -> tuple[str, list[str]]: ...

    async def bind(self, turn_id: str) -> None: ...


class CoderTurn(_LiveTurn):
    """A Coder turn's live broker: as jerv's, plus `detach` for the api's shutdown."""

    def __init__(self, session_id: str, sid: str, *, started: float | None = None) -> None:
        super().__init__(session_id, started=started)
        self.kind = RUN_KIND
        self.sid = sid
        self.detaching = False
        # Why an interrupted or failed turn ended, for the debug turn job (the log is
        # not where an owner without a terminal can read it).
        self.reason: str | None = None

    def detach(self) -> None:
        """Stop the local task only: the turn goes on in the sandbox, and the next api
        process reattaches to it."""
        self.detaching = True
        self.cancel()


class Holds:
    """Why a session's completions are held right now, besides `busy`, and since when."""

    def __init__(self) -> None:
        self.update_since: datetime | None = None

    @property
    def update(self) -> bool:
        return self.update_since is not None

    @update.setter
    def update(self, on: bool) -> None:
        # Kept from the poll that first saw the update, so the owner sees how long it held.
        if not on:
            self.update_since = None
        elif self.update_since is None:
            self.update_since = datetime.now(UTC)


@dataclass
class _Busy:
    """A session's run of `busy` answers: since when (shown), and the last (monotonic)."""

    since: datetime
    last: float


@dataclass
class _Grace:
    """A closed turn's after-window: until when (monotonic), and completions left."""

    deadline: float
    left: int


@dataclass
class _Turn:
    sid: str
    session_id: str
    owner_id: str
    run_id: str
    live: CoderTurn
    model: str
    max_completions: int
    max_seconds: float
    completions: int = 0
    counted_s: float = 0.0
    acp_id: str | None = None
    mode: str | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)
    end_reason: str = ""
    # The turn's translator, once it is driven: a subagent's usage needs its child map,
    # and a main completion's start is a step of it (`count_completion`).
    translator: Translator | None = None


class CoderRunner:
    def __init__(
        self,
        deps: CoderDeps,
        *,
        runlog: Any,
        transcript: Any,
        live_turns: dict[str, Any],
        run_bus: Any = None,
        connect: Connect = ws_connect,
        tick_s: float = TICK_S,
        cancel_wait_s: float = CANCEL_WAIT_S,
        load_timeout_s: float = LOAD_TIMEOUT_S,
    ) -> None:
        self.deps = deps
        self.runlog = runlog
        self.transcript = transcript
        self.live_turns = live_turns
        self.run_bus = run_bus
        self.connect = connect
        self.tick_s = tick_s
        self.cancel_wait_s = cancel_wait_s
        self.load_timeout_s = load_timeout_s
        self.holds = Holds()
        self.turns: dict[str, _Turn] = {}
        # Sessions with a live turn the runner has not reattached to yet.
        self.pending: set[str] = set()
        # sid -> ((relay secret generation, relay boot, agent generation), ACP session id)
        # this process initialized. The agent generation restarts at 1 with the relay, so
        # it is only meaningful beside the relay's per-process `boot` nonce.
        self.agents: dict[str, tuple[tuple[object, ...], str]] = {}
        # Sessions whose turn is being started: claimed with no await after the checks, so
        # two owner messages arriving together cannot both start one.
        self.opening: set[str] = set()
        self.grace: dict[str, _Grace] = {}
        self.background: set[asyncio.Task[Any]] = set()
        # Runs opened but not yet registered as turns, which the sweep must not close.
        self.starting: set[str] = set()
        # Until `boot` has found the live turns, every completion is held as `reattach`
        # (one only reaches here inside an open turn, so nothing else is held).
        self.booted = False
        self.booted_at: datetime | None = None
        # The model route's `busy` answers, per session, until a completion is admitted.
        self.busy: dict[str, _Busy] = {}

    # --- what the model route asks ------------------------------------------------------

    def hold_reason(self, sid: str) -> str | None:
        """`update` while the box updates, `reattach` until a restarted api is back."""
        if self.holds.update:
            return "update"
        if not self.booted or sid in self.pending:
            return "reattach"
        return None

    def note_busy(self, sid: str) -> None:
        """The model route answered one of the session's completions `busy`: the gateway
        holds it and retries, which the owner's screen shows as a hold."""
        now = time.monotonic()
        held = self.busy.get(sid)
        if held is None or now - held.last > BUSY_FRESH_S:
            self.busy[sid] = _Busy(datetime.now(UTC), now)
        else:
            held.last = now

    def hold(self, sid: str) -> dict[str, str] | None:
        """Why the session's live turn is held right now and since when, for the owner's
        screen; None when it has no live turn or nothing holds it. The model route asks
        `hold_reason` instead: it holds every completion of an open turn, this only one the
        runner is driving or reattaching."""
        if sid not in self.turns and sid not in self.pending:
            # A busy mark outlives its turn only until the screen next asks.
            self.busy.pop(sid, None)
            return None
        since: datetime | None
        if self.holds.update:
            reason, since = "update", self.holds.update_since
        elif sid in self.pending:
            reason, since = "reattach", self.booted_at
        else:
            held = self.busy.get(sid)
            if held is None or time.monotonic() - held.last > BUSY_FRESH_S:
                return None
            reason, since = "busy", held.since
        return {"reason": reason, "since": (since or datetime.now(UTC)).isoformat()}

    def admit_completion(self, sid: str) -> str | None:
        """None to admit a completion; else why the turn's budget, or its after-window,
        refuses it (a turn past its budget is ended). Asking costs nothing: a completion is
        counted once the model has started answering it (`count_completion`), so a `busy`
        refusal the gateway retries for minutes is never charged."""
        turn = self.turns.get(sid)
        if turn is not None:
            if turn.completions < turn.max_completions:
                return None
            self._end(turn, "turn_budget")
            return "this turn has used its completion budget"
        now = time.monotonic()
        grace = self.grace.get(sid)
        if grace is None:
            # An after-window this process did not open (it began before a restart): the
            # same allowance, from now.
            grace = self._open_grace(sid, now)
        if now >= grace.deadline or grace.left <= 0:
            return "this turn is over"
        return None

    def _open_grace(self, sid: str, now: float) -> _Grace:
        # An expired window stays as a tombstone, well past any window the row could still
        # hold after a failed close, so pruning it never grants that session a fresh one.
        for old in [k for k, g in self.grace.items() if g.deadline + GRACE_TOMBSTONE_S <= now]:
            del self.grace[old]
        grace = self.grace[sid] = _Grace(now + GRACE.total_seconds(), GRACE_COMPLETIONS)
        return grace

    def count_completion(self, sid: str, *, small: bool = False, compaction: bool = False) -> None:
        """The model began answering one of the session's completions: charge the turn, or
        the after-window. Counted then, not when the completion ends, so one the sandbox
        abandons mid-stream is charged too. A main-model one is also the turn's next step
        (`Translator.step`); `small` is one that runs beside the steps (a `coder-small`
        title, a subagent child's call), not as one."""
        self.busy.pop(sid, None)
        turn = self.turns.get(sid)
        if turn is not None:
            turn.completions += 1
            if not small and turn.translator is not None:
                try:
                    self._emit(turn, turn.translator.step(compaction=compaction))
                except TurnCapExceeded:
                    self._end(turn, "truncated")
            return
        grace = self.grace.get(sid)
        if grace is not None:
            grace.left -= 1

    def on_usage(self, sid: str, usage: dict[str, Any]) -> None:
        """One completion of the turn ran: show its fill on the meter."""
        turn = self.turns.get(sid)
        if turn is None:
            return
        # `coder-small` (titles, summaries) is left off the context meter.
        if usage.get("small"):
            return
        prompt = usage.get("prompt_tokens")
        output = usage.get("completion_tokens")
        if not isinstance(prompt, int) or not isinstance(output, int):
            return
        child = usage.get("child")
        if child is not None:
            # A subagent's call fills its own context, not the session's: its fan row's
            # meter, once the relay has said which task call the child answers.
            call = turn.translator.children.get(child) if turn.translator else None
            if call is not None:
                used = SubagentUsageEvent(
                    tool_call_id=call,
                    child_id=child,
                    used=prompt + output,
                    context_window=context_window(turn.model),
                )
                self._emit(turn, [used])
            return
        event = UsageEvent(
            input_tokens=prompt,
            output_tokens=output,
            context_window=context_window(turn.model),
            slot="coder",
        )
        self._emit(turn, [event])

    # --- turns ---------------------------------------------------------------------------

    def live_coder_turns(self) -> int:
        return sum(
            1 for lt in self.live_turns.values() if isinstance(lt, CoderTurn) and not lt.done
        )

    async def start_turn(
        self,
        principal_id: str,
        session_id: str,
        message: str,
        *,
        max_live: int,
        attach: Attachments | None = None,
        mode: str | None = None,
    ) -> tuple[str, CoderTurn]:
        """Open a run and start driving one owner message. CoderRefused-like ValueError
        texts are the caller's 409 details. `attach` puts the owner's files into the
        sandbox once the turn is sure to start, and its note and images ride the prompt
        (not the recorded message, which keeps the files as its attachments instead).
        `mode` is the owner's Plan/Build pick (`MODES`), set on the agent before the
        prompt; None leaves it as it is."""
        if mode is not None and mode not in MODES:
            raise TurnRefused(422, "unknown Coder mode")
        ctx = owner_ctx(principal_id)
        row = await self.deps.repo.by_session(ctx, session_id)
        if row is None:
            raise TurnRefused(404, "this chat has no Coder session")
        if row.state != "running" or row.gateway_ip is None:
            raise TurnRefused(409, _not_running(row.sid, row.state))
        if row.sid in self.opening or any(
            getattr(lt, "session_id", None) == session_id and not lt.done
            for lt in self.live_turns.values()
        ):
            raise TurnRefused(409, "a turn is already running for this session")
        if not self.booted or row.sid in self.pending:
            raise TurnRefused(409, "the session's last turn is still being reattached")
        if self.live_coder_turns() + len(self.opening) >= max_live:
            raise TurnRefused(429, "too many Coder turns running; try again shortly")
        # No await between the checks above and this claim.
        self.opening.add(row.sid)
        try:
            try:
                note, images = await attach.upload(row) if attach is not None else ("", [])
            except CoderRefused as exc:
                raise TurnRefused(exc.status, exc.detail) from None
            if not prompt_fits(message + note, images):
                raise TurnRefused(413, "this message is too long to send to the agent")
            return await self._open(
                ctx,
                row,
                session_id,
                message,
                prompt=message + note,
                images=images,
                attach=attach,
                mode=mode,
            )
        finally:
            self.opening.discard(row.sid)

    async def _open(
        self,
        ctx: SessionContext,
        row: SandboxRow,
        session_id: str,
        message: str,
        *,
        prompt: str,
        images: Sequence[str] = (),
        attach: Attachments | None,
        mode: str | None = None,
    ) -> tuple[str, CoderTurn]:
        limits = await self.deps.limits()
        run_id = await self.runlog.start(
            ctx, session_id=session_id, prompt_version=PROMPT_VERSION, kind=RUN_KIND
        )
        self.starting.add(run_id)
        live = CoderTurn(session_id, row.sid)
        live.question = message
        turn = _Turn(
            sid=row.sid,
            session_id=session_id,
            owner_id=row.owner_id,
            run_id=run_id,
            live=live,
            model=row.model,
            max_completions=limits.turn_max_completions,
            max_seconds=limits.turn_max_minutes * 60.0,
            mode=mode,
        )
        with contextlib.suppress(Exception):
            await self.deps.repo.touch(ctx, row.sid)
        with contextlib.suppress(Exception):
            turn_id = await self.transcript.record_user(
                ctx, session_id=session_id, run_id=run_id, user_text=message
            )
            if attach is not None:
                await attach.bind(turn_id)
        self._register(turn, self._drive(turn, row, message=prompt, images=images))
        return run_id, live

    def _register(self, turn: _Turn, driver: Awaitable[None]) -> None:
        live = turn.live
        self.turns[turn.sid] = turn
        self.grace.pop(turn.sid, None)
        self.starting.discard(turn.run_id)
        live.task = asyncio.ensure_future(driver)
        self.live_turns[turn.run_id] = live
        bus = self.run_bus

        def settled(_task: object) -> None:
            self.live_turns.pop(turn.run_id, None)
            if self.turns.get(turn.sid) is turn:
                del self.turns[turn.sid]
            announce(bus, turn.owner_id, turn.session_id, turn.run_id, "ended")

        live.task.add_done_callback(settled)
        announce(bus, turn.owner_id, turn.session_id, turn.run_id, "started")

    def _emit(self, turn: _Turn, events: list[ChatEvent]) -> None:
        acc = turn.live.acc
        for event in events:
            if acc is not None:
                acc.feed(event)
            turn.live.emit(f"data: {event.model_dump_json()}\n\n".encode())

    def _end(self, turn: _Turn, reason: str) -> None:
        if not turn.ended.is_set():
            turn.end_reason = reason
            turn.ended.set()

    async def _drive(
        self,
        turn: _Turn,
        row: SandboxRow,
        *,
        message: str | None,
        images: Sequence[str] = (),
        reattach_seq: int | None = None,
    ) -> None:
        """One turn, from its first frame to its close; see the module docstring."""
        live = turn.live
        acc = TranscriptAccumulator()
        live.acc = acc
        translator = Translator()
        turn.translator = translator
        ctx = owner_ctx(turn.owner_id)
        stop_reason, status = "error", "error"
        conn: AcpConnection | None = None
        prompt: asyncio.Future[dict[str, Any]] | None = None
        detached = False

        async def on_update(params: dict[str, Any], _seq: int) -> None:
            if turn.acp_id is None or params.get("sessionId") != turn.acp_id:
                return
            try:
                if SUBAGENT in params:
                    events = translator.feed_subagent(params[SUBAGENT])
                else:
                    events = await translator.feed(params.get("update"))
            except TurnCapExceeded:
                self._end(turn, "truncated")
                return
            self._emit(turn, events)

        try:
            secret = self.deps.relay_key.secret(row.sid, row.relay_generation)
            socket = await self.connect(relay_url(row), secret)
            conn = AcpConnection(socket, on_update=on_update)
            if reattach_seq is not None:
                prompt_id = f"prompt-{reattach_seq}"
                prompt = conn.expect(prompt_id)
                hello = await conn.start(reattach_seq)
                if int(hello.get("next", 0)) - 1 < reattach_seq:
                    raise AgentGone("the relay restarted; the turn is gone")
                conn.count()
            else:
                assert message is not None
                hello = await conn.start(FROM_NOW)
                note = await self._ensure_session(conn, turn, row, hello)
                if turn.mode is not None:
                    await self._set_mode(conn, turn)
                conn.count()
                start_seq = max(conn.last_seq, int(hello.get("next", 1)) - 1)
                # Opened with no budget (the after-window alone) until the prompt is sent:
                # a later process that finds no budget left knows there is nothing to wait
                # for, whether the prompt was never sent or the minutes ran out.
                if not await self.deps.repo.open_turn(
                    ctx, row.sid, start_seq=start_seq, until=datetime.now(UTC) + GRACE
                ):
                    raise AgentGone("the session stopped")
                text = message
                if note is not None:
                    self._emit(turn, [TextDelta(text=RESUMED_NOTE)])
                    text = f"{note}\n\n{message}"
                prompt_id = f"prompt-{start_seq}"
                prompt = conn.expect(prompt_id)
                await conn.send(
                    {
                        "jsonrpc": "2.0",
                        "id": prompt_id,
                        "method": "session/prompt",
                        "params": {
                            "sessionId": turn.acp_id,
                            "prompt": [
                                {"type": "text", "text": text},
                                *(
                                    {"type": "image", "mimeType": "image/png", "data": image}
                                    for image in images
                                ),
                            ],
                        },
                    }
                )
                until = datetime.now(UTC) + timedelta(seconds=turn.max_seconds) + GRACE
                await self.deps.repo.set_turn_open_until(ctx, row.sid, until)
            stop_reason = await self._await_end(turn, conn, prompt_id, prompt)
            status = "done" if stop_reason in ("end_turn", "max_tokens", "refusal") else "error"
        except asyncio.CancelledError:
            if live.detaching:
                detached = True
                raise
            # The owner's Stop.
            stop_reason = await self._cancel(turn, conn, prompt, "cancelled")
            raise
        except (AcpError, OSError, websockets.WebSocketException) as exc:
            log.warning("coder.turn_interrupted sid=%s reason=%r", turn.sid, exc)
            live.reason = f"{type(exc).__name__}: {exc}"[:REASON_CHARS]
            stop_reason = "interrupted"
        except Exception as exc:  # noqa: BLE001 — the turn closes with an error, never hangs
            log.warning("coder.turn_failed sid=%s", turn.sid, exc_info=True)
            live.reason = f"{type(exc).__name__}: {exc}"[:REASON_CHARS]
            stop_reason = "error"
        finally:
            if not detached:
                if stop_reason in ("interrupted", "error"):
                    # Whatever the agent holds is in doubt: initialize again next turn.
                    self.agents.pop(turn.sid, None)
                await self._close(turn, translator, acc, stop_reason, status)
            if conn is not None:
                await conn.close()

    async def _await_end(
        self,
        turn: _Turn,
        conn: AcpConnection,
        prompt_id: str,
        prompt: asyncio.Future[dict[str, Any]] | None,
    ) -> str:
        """The turn's stop reason: the prompt's own, or why it was cut."""
        assert prompt is not None
        ticker = asyncio.create_task(self._tick(turn))
        caps = asyncio.create_task(conn.cap_hit.wait())
        ended = asyncio.create_task(turn.ended.wait())
        closed = asyncio.create_task(conn.closed.wait())
        try:
            done, _ = await asyncio.wait(
                {prompt, caps, ended, closed}, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for task in (ticker, caps, ended, closed):
                task.cancel()
        if prompt in done:
            result = await conn.wait(prompt_id, prompt)
            reason = result.get("stopReason")
            return reason[:40] if isinstance(reason, str) else "end_turn"
        if caps in done:
            self._end(turn, "truncated")
        if closed in done and not turn.ended.is_set():
            raise AgentGone("the relay connection closed")
        return await self._cancel(turn, conn, prompt, turn.end_reason)

    async def _tick(self, turn: _Turn) -> None:
        """The minutes budget, counted on time not held for an update; while an update
        holds the turn, `turn_open_until` keeps moving so its completions stay admitted."""
        ctx = owner_ctx(turn.owner_id)
        last = time.monotonic()
        extended = last
        while True:
            await asyncio.sleep(self.tick_s)
            now = time.monotonic()
            if self.holds.update:
                if now - extended >= EXTEND_EVERY_S:
                    extended = now
                    left = max(turn.max_seconds - turn.counted_s, 0.0)
                    until = datetime.now(UTC) + timedelta(seconds=left) + GRACE
                    with contextlib.suppress(Exception):
                        await self.deps.repo.set_turn_open_until(ctx, turn.sid, until)
            else:
                turn.counted_s += now - last
            last = now
            if turn.counted_s >= turn.max_seconds:
                self._end(turn, "turn_budget")
                return

    async def _cancel(
        self,
        turn: _Turn,
        conn: AcpConnection | None,
        prompt: asyncio.Future[dict[str, Any]] | None,
        reason: str,
    ) -> str:
        """Ask OpenCode to stop, abort the session's completions from the api side (the
        budget never depends on ACP), and give the prompt a little time to answer."""
        self.deps.registry.abort_streams(turn.sid)
        if conn is None or prompt is None or turn.acp_id is None:
            return reason
        with contextlib.suppress(Exception):
            await conn.notify("session/cancel", {"sessionId": turn.acp_id})
            await asyncio.wait_for(asyncio.shield(prompt), self.cancel_wait_s)
        return reason

    async def _close(
        self,
        turn: _Turn,
        translator: Translator,
        acc: TranscriptAccumulator,
        stop_reason: str,
        status: str,
    ) -> None:
        ctx = owner_ctx(turn.owner_id)
        # A completion starting from here (the after-window) is no step of this turn: its
        # row would follow the turn's `done` and never close.
        turn.translator = None
        if status != "done":
            self.deps.registry.abort_streams(turn.sid)
        # A normal end leaves its streams (OpenCode's title call) to finish inside the
        # after-window, which is bounded here in memory, whatever the row's close does.
        self._open_grace(turn.sid, time.monotonic())
        if status == "done":
            self._emit(turn, translator.finish())
        self._emit(turn, translator.interrupted())
        note = END_NOTES.get(stop_reason)
        if note is not None:
            lead = "\n\n" if any(acc.answer) else ""
            self._emit(turn, [TextDelta(text=f"{lead}_({note})_")])
        self._emit(turn, [DoneEvent(stop_reason=stop_reason)])
        with contextlib.suppress(Exception):
            await self.transcript.record_answer(
                ctx,
                session_id=turn.session_id,
                run_id=turn.run_id,
                assistant_text=acc.answer_text,
                tools=acc.tool_steps(),
                reasoning=acc.reasoning_text,
                plan=acc.plan,
            )
        with contextlib.suppress(Exception):
            await self.runlog.finish(
                ctx,
                turn.run_id,
                status=status,
                stop_reason=stop_reason,
                step_count=len(translator.calls),
                cost_tokens=0,
            )
        try:
            await self.deps.repo.close_turn(ctx, turn.sid, datetime.now(UTC) + GRACE)
        except Exception:  # noqa: BLE001 — the after-window is bounded in memory anyway
            log.warning("coder.close_turn_failed sid=%s", turn.sid, exc_info=True)
        turn.live.finish()

    # --- the ACP session ---------------------------------------------------------------

    async def _ensure_session(
        self, conn: AcpConnection, turn: _Turn, row: SandboxRow, hello: dict[str, Any]
    ) -> str | None:
        """Make the agent hold the session's ACP session; the summary to prefix the
        prompt with when the old one could not be restored, else None."""
        generation = (row.relay_generation, hello.get("boot"), hello.get("agent"))
        known = self.agents.get(row.sid)
        if known is not None and row.acp_session_id and known == (generation, row.acp_session_id):
            turn.acp_id = row.acp_session_id
            return None
        init = await conn.initialize()
        caps = init.get("agentCapabilities")
        caps = caps if isinstance(caps, dict) else {}
        session_caps = caps.get("sessionCapabilities")
        session_caps = session_caps if isinstance(session_caps, dict) else {}
        acp_id = row.acp_session_id
        restored = False
        if acp_id:
            params = {"sessionId": acp_id, "cwd": WORKDIR, "mcpServers": []}
            if "resume" in session_caps:
                try:
                    await conn.request("session/resume", params, wait_s=RPC_TIMEOUT_S)
                    restored = True
                except (AcpError, TimeoutError) as exc:
                    # An unanswered resume falls back like a refused one: load, else new.
                    log.info("coder.acp_resume_failed sid=%s reason=%r", row.sid, exc)
            if not restored and caps.get("loadSession") is True:
                try:
                    restored = await self._load(conn, params)
                except (AcpError, TimeoutError) as exc:
                    log.info("coder.acp_load_failed sid=%s reason=%r", row.sid, exc)
        note = None
        if not restored:
            result = await conn.request(
                "session/new", {"cwd": WORKDIR, "mcpServers": []}, wait_s=RPC_TIMEOUT_S
            )
            new_id = valid_acp_id(result.get("sessionId"))
            if new_id is None:
                raise AcpError("session/new returned no session id")
            if acp_id:
                note = await self._summary(turn)
            acp_id = new_id
            await self.deps.repo.set_acp_session(owner_ctx(row.owner_id), row.sid, acp_id)
        assert acp_id is not None
        turn.acp_id = acp_id
        self.agents[row.sid] = (generation, acp_id)
        return note

    async def _set_mode(self, conn: AcpConnection, turn: _Turn) -> None:
        """Put the agent in the turn's mode. Sent every turn, never cached: OpenCode keeps a
        session's mode in memory only and announces no change of it, so after a restart or
        a reload the agent's mode is unknown until it is set again."""
        try:
            await conn.request(
                "session/set_mode",
                {"sessionId": turn.acp_id, "modeId": turn.mode},
                wait_s=RPC_TIMEOUT_S,
            )
        except AgentGone:
            raise
        except (AcpError, TimeoutError) as exc:
            if turn.mode == "plan":
                # Never fall through to a turn that builds when the owner asked for a plan.
                raise AcpError(f"the agent could not switch to plan mode: {exc}") from None
            log.info("coder.acp_set_mode_failed sid=%s reason=%r", turn.sid, exc)

    async def _load(self, conn: AcpConnection, params: dict[str, Any]) -> bool:
        """`session/load`, its replayed history consumed (never emitted: `turn.acp_id` is
        not set yet) under the turn's caps and LOAD_TIMEOUT_S; False past either."""
        conn.count()
        request = asyncio.ensure_future(
            conn.request("session/load", params, wait_s=self.load_timeout_s)
        )
        capped = asyncio.ensure_future(conn.cap_hit.wait())
        try:
            done, _ = await asyncio.wait({request, capped}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            capped.cancel()
            # Dispatch resumes for what follows (the fresh session's answer, the turn).
            conn.count(False)
        if request not in done:
            request.cancel()
            return False
        try:
            request.result()
        except TimeoutError:
            return False
        return True

    async def _summary(self, turn: _Turn) -> str:
        """The last turns of the stored transcript, for a session that lost its history."""
        try:
            turns = await self.transcript.load(owner_ctx(turn.owner_id), turn.session_id)
        except Exception:  # noqa: BLE001 — a summary is a courtesy, never a reason to fail
            return "(This conversation was resumed; its earlier history is unavailable.)"
        lines = [
            f"{t.role}: {t.content[:SUMMARY_CHARS]}"
            for t in turns[-SUMMARY_TURNS - 1 : -1]
            if t.content
        ]
        return (
            "(This conversation was resumed in a fresh session. The last turns were:\n"
            + "\n".join(lines)
            + ")"
        )

    # --- an api restart ----------------------------------------------------------------

    async def boot(self) -> None:
        """Mark every session with a live turn as pending reattach, then reattach each in
        the background. Called once at api start, before requests are served."""
        found: list[SandboxRow] = []
        try:
            for sweep_row in await self.deps.repo.sweep_rows():
                if sweep_row.state != "running":
                    continue
                row = await self.deps.repo.get(owner_ctx(sweep_row.owner_id), sweep_row.sid)
                if row is not None and row.turn_start_seq is not None and row.session_id:
                    found.append(row)
        except Exception:  # noqa: BLE001 — a turn not found closes at its deadline
            log.warning("coder.boot_scan_failed", exc_info=True)
        self.pending.update(r.sid for r in found)
        self.booted_at = datetime.now(UTC)
        self.booted = True
        for row in found:
            task = asyncio.create_task(self._reattach(row))
            self.background.add(task)
            task.add_done_callback(self.background.discard)

    async def _reattach(self, row: SandboxRow) -> None:
        ctx = owner_ctx(row.owner_id)
        try:
            assert row.session_id is not None and row.turn_start_seq is not None
            # The minutes the turn has left are what its window says: granted when the
            # prompt was sent, kept moving only while an update held it.
            left = (
                (row.turn_open_until - GRACE - datetime.now(UTC)).total_seconds()
                if row.turn_open_until is not None
                else 0.0
            )
            for old_run, session_id in await self.runlog.open_runs(ctx, kind=RUN_KIND):
                if session_id == row.session_id:
                    await self.runlog.finish(
                        ctx,
                        old_run,
                        status="done" if left > 0 else "error",
                        stop_reason="resumed" if left > 0 else "interrupted",
                        step_count=0,
                        cost_tokens=0,
                    )
            if left <= 0:
                # No prompt was sent, or the turn's minutes are spent: nothing to wait for.
                log.info("coder.reattach_nothing_left sid=%s", row.sid)
                self.deps.registry.abort_streams(row.sid)
                await self.deps.repo.close_turn(ctx, row.sid, datetime.now(UTC))
                return
            limits = await self.deps.limits()
            run_id = await self.runlog.start(
                ctx, session_id=row.session_id, prompt_version=PROMPT_VERSION, kind=RUN_KIND
            )
            live = CoderTurn(row.session_id, row.sid)
            turn = _Turn(
                sid=row.sid,
                session_id=row.session_id,
                owner_id=row.owner_id,
                run_id=run_id,
                live=live,
                model=row.model,
                max_completions=limits.turn_max_completions,
                max_seconds=min(left, limits.turn_max_minutes * 60.0),
                acp_id=row.acp_session_id,
            )
            self._register(
                turn, self._drive(turn, row, message=None, reattach_seq=row.turn_start_seq)
            )
        except Exception:  # noqa: BLE001 — the sweep closes what a failed reattach leaves
            log.warning("coder.reattach_failed sid=%s", row.sid, exc_info=True)
            with contextlib.suppress(Exception):
                await self.deps.repo.close_turn(ctx, row.sid, datetime.now(UTC))
        finally:
            self.pending.discard(row.sid)

    async def watch_updates(
        self, update_running: Callable[[], Awaitable[bool]], *, poll_s: float = UPDATE_POLL_S
    ) -> None:
        """Close Coder admission (`update` hold) the moment the supervisor reports an update,
        and reopen it when the update is over. A failed read keeps what was known."""
        while True:
            try:
                self.holds.update = await update_running()
            except Exception:  # noqa: BLE001 — the next poll retries
                log.debug("coder.update_poll_failed", exc_info=True)
            await asyncio.sleep(poll_s)

    def detach_all(self) -> list[asyncio.Task[Any]]:
        """The lifespan's shutdown: every Coder turn's local task stops, the turns go on."""
        tasks = []
        for live in list(self.live_turns.values()):
            if isinstance(live, CoderTurn) and live.task is not None:
                live.detach()
                tasks.append(live.task)
        for task in self.background:
            task.cancel()
        return tasks

    async def sweep(self) -> int:
        """Close every Coder run that thinks it is live but has no turn here: its sandbox is
        gone, or its reattach failed. Nothing is closed before `boot` has looked for live
        turns, nor while a reattach is pending."""
        if not self.booted or self.pending:
            return 0
        live_runs = {t.run_id for t in self.turns.values()} | self.starting
        closed = 0
        for owner in {r.owner_id for r in await self.deps.repo.sweep_rows()}:
            ctx = owner_ctx(owner)
            for run_id, _session in await self.runlog.open_runs(ctx, kind=RUN_KIND):
                if run_id in live_runs:
                    continue
                await self.runlog.finish(
                    ctx,
                    run_id,
                    status="error",
                    stop_reason="interrupted",
                    step_count=0,
                    cost_tokens=0,
                )
                closed += 1
        return closed


def _not_running(sid: str, state: str) -> str:
    """A turn's refusal on a session that is not running, naming what the owner can do."""
    if state == "stopped":
        return (
            "the Coder session is stopped; start it again first"
            f" (Start, or POST /api/coder/sessions/{sid}/start)"
        )
    if state in ("creating", "running"):
        return "the Coder session is still starting; try again once it is running"
    return f"the Coder session is {state}; it cannot take a turn"


class TurnRefused(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def frames_of(live: _LiveTurn) -> list[dict[str, Any]]:
    """The translated events a turn emitted, for the debug turn job."""
    out = []
    for frame in live.frames:
        text = frame.decode().removeprefix("data: ").strip()
        with contextlib.suppress(ValueError):
            out.append(json.loads(text))
    return out
