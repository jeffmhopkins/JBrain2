"""Every model call the box makes, open while it runs, so the vitals page can name what is busy.

The vitals surface used to explain a pinned GPU from two lists: the agent-turn roster and the
box's own events (loads, renders, prefills). Neither sees most of what actually runs. A
GrowBot creature thinks through its own OpenAI proxy (`api.growbot_llm`), code mode and an
external coder through theirs, and the worker's ingest, vision and wiki jobs call the router
with no agent turn around them. So the page read "No agent turns" under a trace at 98% while
two Daves were thinking, and guessed "an image, or loading a model" (owner, 2026-11-18).

This is the layer every one of those passes through: the router's three entry points and the
three proxies that forward straight to the gateway. Each call opens a row when it starts and
settles it when it ends, tagged with WHO asked (the caller and its label, a persona for a
creature) and which model ran it.

Its own table rather than `app.box_events`: that one is sized for a handful of rows an hour
and read whole, and a thinking creature alone makes thousands of these. The read here groups
in SQL and returns only the newest rows individually, so the page's 1 Hz poll stays small
however busy the box is.

Narration, never part of the work: the writes run on a background task the call never awaits,
and every failure is swallowed. A database hiccup can cost a row, never a reply.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Iterator,
    Mapping,
)
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import structlog
from sqlalchemy import text

from jbrain import box_events, cache_verdict
from jbrain.db.session import SessionContext, scoped_session
from jbrain.live_hub import LivePublisher, units

if TYPE_CHECKING:
    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# Callers. Free text in the column; named here so the writers and the page agree.
ASSISTANT = "assistant"
CREATURE = "creature"
CODE = "code"
EXTERNAL = "external"
PET = "pet"
BACKGROUND = "background"
# An image or music render (`image_gen.render`): listed like a call so the page can show what it
# was asked and what asked for it, but it holds no language model, so it has no tokens and no
# speeds, and its GPU time is drawn from the box's own render record (`attribution`).
RENDER = "render"
# A Qwen3 voice speaking (`audio.speech_calls`): on the GPU like a render, with no tokens either.
SPEECH = "speech"
# The callers that hold the GPU with no language model, left out of every speed.
TOKENLESS = (RENDER, SPEECH)
_TOKENLESS_SQL = ", ".join(f"'{c}'" for c in TOKENLESS)

# What the page groups and colors by: the feature a call served, in the owner's words. Set
# by an `about` scope where the work starts; a call outside any scope falls back on its caller.
CHAT = "chat"
GAMES = "games"
CODER = "coder"
JOBS = "jobs"
ACTIVITIES = (CHAT, GAMES, CODER, JOBS)
# Renders hold the GPU with no language model behind them, and get lanes of their own in the
# graph (owner, 2026-12-14: "categories for images and music in the plot"): their RENDER rows
# carry one of these as their activity.
IMAGES = "images"
MUSIC = "music"
RENDER_LANES = (IMAGES, MUSIC)
_CALLER_ACTIVITY = {
    RENDER: IMAGES,
    SPEECH: CHAT,
    ASSISTANT: CHAT,
    CREATURE: GAMES,
    PET: GAMES,
    CODE: CODER,
    EXTERNAL: CODER,
    BACKGROUND: JOBS,
}

# Who set the work going, when it is not the owner's own app: the label a call made through
# the debug console carries, so Box vitals never passes the token holder's calls off as the
# owner's (owner, 2026-12-17: "Box vitals should say source was debug token").
DEBUG_TOKEN = "debug token"

# How long rows are kept: the page's widest range is seven days, and its Speed tab compares a
# week against the one before it, so a month leaves room for both.
RETENTION = timedelta(days=30)
# How long a call keeps the opening lines of what it was asked: the page's widest range. Past
# it no card shows them, and the owner's words have no reason to sit in host telemetry.
PREVIEW_RETENTION = timedelta(days=7)

# A row still open after this belongs to a process that died under it, and is no longer listed.
# Far past any real call (a long generation runs minutes), so a call that is still running is
# never dropped while it pins the GPU. A process that
# restarts settles its own leftovers at once (`settle_orphans`), so this only matters for one
# that died and never came back.
STALE_AFTER = timedelta(hours=2)

# The newest rows the page gets one by one. Everything else in the window is in the groups.
RECENT_LIMIT = 60

_WRITE_TIMEOUT_SECONDS = 5.0
_TEXT_MAX = 200
# How often a running call's live token count is written. The page polls at 1 Hz, but a row
# per second per streaming call is write load for a number the eye reads as a rate anyway.
_LIVE_EVERY_SECONDS = 2.0
# The most of a running call's newest output its row holds: enough to fill the call page's
# four wrapped lines on a tablet, which the list's single line also trims from. Narration of
# what is being written, never a copy of it: the row drops it the moment the call settles.
_TAIL_MAX = 600
# A running call's words reach Box vitals over the live hub this often: the line reads as the
# model writes it, at half the NOTIFY rate of a chat-sized stream, since every running call on
# the box streams whether or not a page is open.
CALL_LIVE_S = 0.1
CALL_PREFIX = "call:"

_maker: async_sessionmaker[AsyncSession] | None = None
_source = ""
# Reads one served model's `/slots` (`configure_slots`).
SlotsReader = Callable[[str], Awaitable[list[dict[str, object]]]]
_slots: SlotsReader | None = None
# One `/slots` read for a running call's count. Under the narration's own pace, so a slow read
# costs that tick's count; the call ending cuts it short (`_counted_unless_done`).
_SLOT_READ_TIMEOUT_SECONDS = 1.5
_CTX = SessionContext(principal_id="box", principal_kind="owner")
# The narration tasks in flight, held so the loop does not collect one before it lands.
_TASKS: set[asyncio.Task[None]] = set()

# What a router task is, in the owner's words. A task missing here still lists, by its name.
_TASK_LABELS: dict[str, str] = {
    "agent.turn": "assistant turn",
    "agent.voice_turn": "jerv light answering",
    "agent.minecraft_bot": "the Minecraft bot playing",
    "agent.vision": "looking at an image",
    "browse.step": "browsing a page",
    "agent.tool_review": "reviewing tool use",
    "research.title": "titling a report",
    "session.title": "naming a chat",
    "tasks.rule": "reading a task's rule",
    "theme.ideas": "suggesting background ideas",
    "widget.research_fill": "filling a widget's research",
    "puppet.draw": "drawing a puppet",
    "music.title": "naming a song",
    "music.lyrics": "checking a song's lyrics",
    "door.reply": "answering the door",
    "keyboard.rewrite": "rewriting text on the phone keyboard",
    "voice.describe": "describing a voice",
    "agent.script_repair": "fixing a word in the wrong language",
    "pet.turn": "pet answering",
    "pet.thought": "pet daydreaming",
    "pet.statue": "pet building a statue",
    "vision.ocr": "reading text in an image",
    "vision.caption": "captioning an image",
    "vision.meal": "estimating a meal",
    "vision.cards": "reading trading cards",
    "video.summarize": "summarizing a video",
    "wiki.rewrite": "writing a wiki article",
    "wiki.ground": "checking a wiki article",
    "wiki.lint.contradiction": "wiki health check",
    "wiki.lint.stale": "wiki health check",
    "triage.classify": "sorting the inbox",
    "fact.adjudicate": "weighing a fact",
    "entity.disambiguate": "matching an entity",
    "correction_note.extract": "reading a correction",
    "intake.materialize": "reading an intake",
}
_ASSISTANT_TASKS = frozenset(
    {
        "agent.turn",
        "agent.voice_turn",
        "agent.vision",
        "browse.step",
        "research.title",
        "session.title",
        "tasks.rule",
        "theme.ideas",
        "voice.describe",
        "music.title",
        "music.lyrics",
        "agent.script_repair",
    }
)


def configure(maker: async_sessionmaker[AsyncSession], *, source: str) -> None:
    """Wire the writer for this process; `source` names it ("api" / "worker")."""
    global _maker, _source
    _maker = maker
    _source = source


def configure_slots(reader: SlotsReader | None) -> None:
    """Wire how this process reads an on-box model's `/slots`, which is where a running call's
    token count comes from. Unwired, a running call shows no live count and no speed until it
    settles with the server's own."""
    global _slots
    _slots = reader


def reset() -> None:
    """Unwire the writer (tests, shutdown): every call goes back to recording nothing."""
    global _maker, _source, _slots
    _maker = None
    _source = ""
    _slots = None


def router_caller(task: str) -> tuple[str, str]:
    """The (caller, label) a router task is listed under."""
    label = _TASK_LABELS.get(task, task.replace(".", " ").replace("_", " "))
    if task in _ASSISTANT_TASKS:
        return ASSISTANT, label
    if task.startswith("pet."):
        return PET, label
    return BACKGROUND, label


@dataclass(frozen=True)
class About:
    """What a call is for, as the page names it: the feature (`activity`), what kind of work
    (`kind`, "Campaign GM"), the thing it belongs to (`subject`, a chat's title, a campaign,
    a Coder session), a link the page can open (`ref`, "chat:<uuid>"), why it ran
    (`purpose`, "Narrating round 14"), who set it going when that was not the owner's
    own app (`via`, DEBUG_TOKEN), the opening lines of what it was asked (`preview`), so a
    card says at a glance what a turn is about, and the run whose agent loop made it (`turn`),
    so the page keys one card per turn and can show the turn itself (owner, 2026-12-22)."""

    activity: str = ""
    kind: str = ""
    subject: str = ""
    ref: str = ""
    purpose: str = ""
    via: str = ""
    preview: str = ""
    turn: str = ""
    # The work reads a firewalled domain (health, finance, location): host telemetry holds
    # no domain data, so the call's words are neither kept nor streamed, only its numbers.
    walled: bool = False


_NOWHERE = About()
# None outside any scope (B039: a ContextVar default must not be an instance).
_about: ContextVar[About | None] = ContextVar("model_call_about", default=None)


@contextmanager
def about(
    *,
    activity: str = "",
    kind: str = "",
    subject: str = "",
    ref: str = "",
    purpose: str = "",
    via: str = "",
    preview: str = "",
    turn: str = "",
    walled: bool = False,
) -> Iterator[None]:
    """Name every model call made inside the block.

    Ambient, like `box_events.because`, so the feature that starts the work names it once and
    every call underneath (a turn's rounds, a sub-agent's, a tool's vision call) is listed
    under it without each call site threading the description through. Nested scopes refine:
    a field left empty keeps the outer value, so a campaign names itself and its runner adds
    the round. `walled` only ever turns on: work inside a firewalled chat stays walled."""
    outer = _about.get() or _NOWHERE
    given = {"activity": activity, "kind": kind, "subject": subject, "ref": ref}
    given["purpose"] = purpose
    given["via"] = via
    given["turn"] = turn
    fields = {k: _clip(v) for k, v in given.items() if v}
    if opening := preview_of(preview):
        fields["preview"] = opening
    token = _about.set(replace(outer, **fields, walled=outer.walled or walled))
    try:
        yield
    finally:
        # A scope held across an async generator's yield can be closed from another
        # context (the loop finalizing an abandoned stream), where reset refuses the token;
        # that context is being thrown away, so there is nothing left to restore.
        with contextlib.suppress(ValueError):
            _about.reset(token)


def mark_via(via: str) -> None:
    """Name who set the work going for the rest of the current task, and every task it
    starts (a task copies the scope when it is created).

    For a request's auth dependency, which cannot wrap the route in a block: each request
    runs in its own task, so the mark ends with the request, while a background job the
    route submits copies it and is still named when its calls run long after."""
    _about.set(replace(current(), via=_clip(via)))


def mark_preview(text: str) -> None:
    """Name what the rest of the current task was asked, as `mark_via` names who asked: for a
    route that hands its prompt straight to the router with no block around the work."""
    _about.set(replace(current(), preview=preview_of(text)))


def current() -> About:
    """The scope a call made here would be listed under."""
    return _about.get() or _NOWHERE


def _clip(value: str) -> str:
    return value if len(value) <= _TEXT_MAX else value[: _TEXT_MAX - 1] + "…"


# The most of a render's prompt a row keeps: every prompt the image and music screens take fits,
# and a runaway one is still cut short of bloating a row the page reads every second.
_PROMPT_MAX = 4000

# A card shows two lines of a preview; a third is never read, so it is never kept.
_PREVIEW_LINES = 2


def preview_of(text: str) -> str:
    """The first lines of what a turn was asked, blank lines skipped, as a card shows them."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return _clip("\n".join(lines[:_PREVIEW_LINES]))


# Both timestamps are taken in Python when the call starts and ends, never `now()` at write
# time: the writes run on a background task that may wait for a pooled connection, and a row
# stamped by its write would start late and end with a near-zero duration.
_INSERT = """
    INSERT INTO app.model_calls
        (id, started_at, caller, label, task, model, local, persona_id, robot, source,
         activity, kind, subject, ref, purpose, via, preview, turn, walled, prompt, detail)
    VALUES (:id, :started_at, :caller, :label, :task, :model, :local, :persona_id, :robot,
            :source, :activity, :kind, :subject, :ref, :purpose, :via, :preview, :turn,
            :walled, :prompt, :detail)
"""

_LIVE = """
    UPDATE app.model_calls SET first_token_at = :first_token_at, live_tokens = :live_tokens,
        decode_ms = CAST(:live_decode_ms AS double precision),
        live_text = :live_text, token_trace = CAST(:token_trace AS jsonb),
        input_tokens = CAST(:seen_input AS integer), cached_tokens = CAST(:seen_cached AS integer)
    WHERE id = :id AND ended_at IS NULL
"""

_SETTLE = """
    UPDATE app.model_calls SET ended_at = :ended_at, status = :status, error = :error,
        first_token_at = :first_token_at,
        input_tokens = COALESCE(CAST(:input_tokens AS integer), CAST(:seen_input AS integer),
            input_tokens),
        cached_tokens = COALESCE(CAST(:cached_tokens AS integer), CAST(:seen_cached AS integer),
            cached_tokens),
        prompt_ms = :prompt_ms,
        decode_ms = CASE WHEN CAST(:output_tokens AS integer) IS NULL
            THEN COALESCE(CAST(:decode_ms AS double precision),
                CAST(:live_decode_ms AS double precision), decode_ms)
            ELSE CAST(:decode_ms AS double precision) END,
        cache_trace = COALESCE(CAST(:cache_trace AS jsonb), cache_trace),
        output_tokens = COALESCE(CAST(:output_tokens AS integer), CAST(:live_tokens AS integer)),
        live_tokens = NULL, live_text = NULL, token_trace = CAST(:token_trace AS jsonb)
    WHERE id = :id
"""

# What a settled row's usage reads as before (or without) a report: unknown, never zero.
_NO_USAGE: dict[str, Any] = {
    "first_token_at": None,
    "input_tokens": None,
    "cached_tokens": None,
    "output_tokens": None,
    "prompt_ms": None,
    "decode_ms": None,
    "cache_trace": None,
}

_ORPHANS = """
    UPDATE app.model_calls SET ended_at = started_at, status = 'stopped',
        error = 'the process restarted during the call', first_token_at = NULL,
        live_tokens = NULL, live_text = NULL
    WHERE source = :source AND ended_at IS NULL
"""


async def _write(sql: str, params: dict[str, Any]) -> None:
    if _maker is None:
        return
    try:
        async with asyncio.timeout(_WRITE_TIMEOUT_SECONDS):
            async with scoped_session(_maker, _CTX) as session:
                await session.execute(text(sql), params)
    except Exception:  # noqa: BLE001 - narration must never break the call it narrates
        log.warning("model_calls.write_failed", exc_info=True)


async def walled_before(ref: str) -> bool:
    """Whether a call under `ref` ran walled within RETENTION: what that turn read is still in
    the chat's context, so the chat's later turns are walled too. Fails closed."""
    if _maker is None or not ref:
        return False
    try:
        async with asyncio.timeout(_WRITE_TIMEOUT_SECONDS):
            async with scoped_session(_maker, _CTX) as session:
                found = await session.execute(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM app.model_calls WHERE walled AND ref = :ref)"
                    ),
                    {"ref": ref},
                )
                return bool(found.scalar())
    except Exception:  # noqa: BLE001 - a lookup that fails walls the turn, never breaks it
        log.warning("model_calls.walled_lookup_failed", exc_info=True)
        return True


# The most pairs a call's trace keeps. Past it the trace keeps every other reading and only
# takes every second one after (then every fourth...), so a long call stays evenly spaced at
# a coarser step instead of thinning its start ever further than its end.
_TRACE_MAX = 400


class _Trace:
    def __init__(self, started: datetime) -> None:
        self.started = started
        self.points: list[list[int]] = []
        self._stride = 1
        self._seen = 0

    def add(self, at: datetime, tokens: int, *, final: bool = False) -> None:
        self._seen += 1
        if not final and (self._seen - 1) % self._stride:
            return
        # Thinned before the append, so the newest reading (the settle above all) is kept.
        if len(self.points) >= _TRACE_MAX:
            del self.points[1::2]
            self._stride *= 2
        self.points.append([max(0, round((at - self.started).total_seconds() * 1000)), tokens])

    def json(self) -> str | None:
        return json.dumps(self.points) if self.points else None


def _end_trace(trace: _Trace, outcome: dict[str, Any]) -> None:
    """The trace's last point: the server's own count at the end. Every earlier point is the
    engine's count already (`_slot_count`), so only the stretch since the last read is new,
    and a call too short for any read still gets a line from its first word to its total. A
    trace whose count fell (a re-asked stream restarts its count while the usage adds both)
    ends on its last read instead, since the summed total would not continue its line. With
    no usage (a Stop) the last read stays the last point: repeating it at the end would draw
    a stretch of writing nothing."""
    ended, reported = outcome["ended_at"], outcome["output_tokens"]
    if ended is None or reported is None:
        return
    points = trace.points
    rising = all(a[1] <= b[1] for a, b in zip(points, points[1:], strict=False))
    if rising and (not points or points[-1][1] <= reported):
        trace.add(ended, reported, final=True)
    elif outcome["live_tokens"] is not None:
        trace.add(ended, outcome["live_tokens"], final=True)


async def _narrate(row: dict[str, Any], done: asyncio.Event, outcome: dict[str, Any]) -> None:
    # One task per call, so the settle can never land before the insert it updates, and a
    # live update can never land after it.
    await _write(_INSERT, row)
    # Streamed only once the row exists: the stream's route reads it to check the caller.
    publisher = outcome.get("live")
    pump = (
        asyncio.get_running_loop().create_task(_pump(publisher, done))
        if isinstance(publisher, LivePublisher)
        else None
    )
    written: tuple[Any, ...] = (None, None, None, None, None, None)
    trace = _Trace(row["started_at"])
    while not done.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(done.wait(), _LIVE_EVERY_SECONDS)
        if not done.is_set() and row["local"]:
            await _counted_unless_done(row["model"], outcome, done)
        live = (
            outcome["first_token_at"],
            outcome["live_tokens"],
            outcome.get("seen_input"),
            outcome.get("seen_cached"),
            outcome.get("live_text"),
            outcome.get("live_decode_ms"),
        )
        if not done.is_set() and live != written and live[0] is not None:
            # A tick that only learned the prompt's size wrote nothing new: a repeated count
            # would draw as a stall and then a burst.
            if live[1] is not None and live[1] != written[1]:
                trace.add(datetime.now(tz=UTC), live[1])
            await _write(
                _LIVE,
                {
                    "id": row["id"],
                    "first_token_at": live[0],
                    "live_tokens": live[1],
                    "token_trace": trace.json(),
                    "seen_input": live[2],
                    "seen_cached": live[3],
                    "live_text": live[4],
                    "live_decode_ms": live[5],
                },
            )
            written = live
    if pump is not None:
        with contextlib.suppress(Exception):
            await pump
    _end_trace(trace, outcome)
    _first_word_from_timings(outcome, row["started_at"])
    await _write(
        _SETTLE,
        {
            "id": row["id"],
            "token_trace": trace.json(),
            # The newest read's pair, so a count and its writing time always come from one read,
            # and the engine's prompt size for a call that ended before any live write.
            "live_decode_ms": outcome.get("live_decode_ms"),
            "seen_input": outcome.get("seen_input"),
            "seen_cached": outcome.get("seen_cached"),
            **{k: outcome[k] for k in _SETTLE_KEYS},
        },
    )
    # The end only once the row is settled: a screen told the call is over reads it closed.
    if isinstance(publisher, LivePublisher):
        await publisher.end()


async def _pump(publisher: LivePublisher, done: asyncio.Event) -> None:
    """A running call's new words onto the live hub every CALL_LIVE_S, until it ends."""
    while not done.is_set():
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(done.wait(), CALL_LIVE_S)
        await publisher.flush(force=True)


def call_key(turn: str, call_id: str) -> str:
    """A call's key on the live hub: under its turn, so a turn's peek follows only its own."""
    return f"{CALL_PREFIX}{turn or '-'}:{call_id}"


def call_of(key: str) -> tuple[str, str] | None:
    """The turn and call a hub key names, or None for one that is not a call's: the channel
    is the database's, so a key is checked rather than trusted."""
    if not key.startswith(CALL_PREFIX):
        return None
    turn, _, call_id = key[len(CALL_PREFIX) :].rpartition(":")
    try:
        call_id = str(uuid.UUID(call_id))
    except ValueError:
        return None
    return ("" if turn == "-" else turn), call_id


async def _counted_unless_done(model: str, outcome: dict[str, Any], done: asyncio.Event) -> None:
    """`_slot_count`, given up the moment the call ends: `/slots` answers between batches, so
    a read can take a whole one, and the settle must not wait on it."""
    count = asyncio.ensure_future(_slot_count(model, outcome))
    ended = asyncio.ensure_future(done.wait())
    try:
        await asyncio.wait({count, ended}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in (count, ended):
            task.cancel()
        await asyncio.gather(count, ended, return_exceptions=True)


async def _slot_count(model: str, outcome: dict[str, Any]) -> None:
    """A running call's tokens written so far and the time spent writing them, as the engine
    counts them: its slot's `n_decoded` and `predicted_ms`. The owner asked for the real rate,
    never characters over four (2026-12-28).

    Gufo serves every call unpinned, so the slot is found by the prompt it holds: the one
    writing slot of this model whose `n_prompt_tokens` is the size the engine reported for
    this call's prompt. Two writing slots holding prompts of the same size could be either
    call, so neither is claimed; such a call, one whose prompt size never arrived, and a
    process with no `/slots` reader keep their last count (none before the first) until the
    server's usage settles it."""
    prompt = outcome.get("seen_input")
    if _slots is None or outcome.get("first_token_at") is None or not isinstance(prompt, int):
        return
    try:
        async with asyncio.timeout(_SLOT_READ_TIMEOUT_SECONDS):
            slots = await _slots(model)
    except Exception:  # noqa: BLE001 - a count is narration; the call goes on without one
        log.debug("model_calls.slot_read_failed", model=model, exc_info=True)
        return
    found = slot_for_prompt(slots, prompt)
    if found is None:
        return
    decoded, decode_ms = found
    Call(outcome).progress(decoded)
    if decode_ms is not None:
        outcome["live_decode_ms"] = decode_ms


def _prompt_sizes(slot: dict[str, object]) -> set[int]:
    keys = ("n_prompt_tokens", "n_prompt_tokens_processed", "n_prompt_tokens_cache")
    total, processed, cache = (slot.get(k) for k in keys)
    sizes = {total} if isinstance(total, int) else set()
    if isinstance(processed, int):
        sizes.add(processed + (cache if isinstance(cache, int) else 0))
    return sizes


def slot_for_prompt(
    slots: list[dict[str, object]], prompt_tokens: int
) -> tuple[int, float | None] | None:
    """(`n_decoded`, `predicted_ms`) of the one writing slot holding a prompt of this size, or
    None when no slot or more than one does. The size is the slot's `n_prompt_tokens`, or its
    processed plus cached count, the same rule `llm.prefill.prompt_size` reads a prompt by
    (llama-server's `n_prompt_tokens` trailed the total by a batch)."""
    # Here, not at the top: the llm package imports this module (the router's call rows).
    from jbrain.llm.prefill import decoded_tokens  # noqa: PLC0415

    matches: list[tuple[int, float | None]] = []
    for slot in slots:
        decoded = decoded_tokens(slot)
        if decoded is None or prompt_tokens not in _prompt_sizes(slot):
            continue
        ms = slot.get("predicted_ms")
        real_ms = (
            float(ms)
            if isinstance(ms, int | float) and not isinstance(ms, bool) and ms > 0
            else None
        )
        matches.append((decoded, real_ms))
    return matches[0] if len(matches) == 1 else None


def _first_word_from_timings(outcome: dict[str, Any], started: datetime) -> None:
    """A call whose answer arrived whole (a proxied client that asked for no stream, the
    GrowBot replay) never saw its first word. The engine says how long it wrote, so the
    first word was that long before the end; without it the page counts the whole call as
    reading the prompt. Timed back from the end rather than forward from the start, so a
    cold load still counts as prefill, as it does on a streamed call; never before the
    start, which summed re-asks or a skewed clock could otherwise put it."""
    ended, decode_ms = outcome["ended_at"], outcome["decode_ms"]
    if outcome["first_token_at"] is None and ended is not None and decode_ms is not None:
        outcome["first_token_at"] = max(started, ended - timedelta(milliseconds=decode_ms))


# A call that settles with no reported usage (a Stop, a proxy stream without it) keeps the
# engine's last count of it as its output, so its time never counts as zero tokens written.
_SETTLE_KEYS = ("ended_at", "status", "error", "live_tokens", *_NO_USAGE)


async def settle_orphans() -> None:
    """Settle the rows this process's previous life left open, as `stopped`.

    Called once at startup, after `configure`. A call cut off by a restart (Ops → Update)
    never settles, and without this it would read as running until it aged out. Only one
    process carries each source name, so every open row under it is from a life that ended.
    Ended at its own start, not now: when the process died is unknown, and the restart time
    would credit the call with GPU time the box spent down."""
    await _write(_ORPHANS, {"source": _source})


def _described(caller: str, **given: str) -> dict[str, Any]:
    """The row's description: what the call site says itself, over its ambient scope."""
    scope = current()
    return {
        "activity": given["activity"] or scope.activity or _CALLER_ACTIVITY.get(caller, JOBS),
        "kind": _clip(given["kind"] or scope.kind),
        "subject": _clip(given["subject"] or scope.subject),
        "ref": _clip(given["ref"] or scope.ref),
        "purpose": _clip(given["purpose"] or scope.purpose),
        "via": scope.via,
        "preview": "" if scope.walled else scope.preview,
        "turn": scope.turn,
        # On the row too: the turn peek reads it to hide the turn's transcript and mirror.
        "walled": scope.walled,
    }


class Call:
    """The open call. A caller reports what only it sees: a failure that arrives in-band (a
    proxy writes the gateway's refusal into a 200 body), the first token, the prompt's size,
    the text being written, and the usage the server reports at the end. The running output
    count is the engine's, read off its slot (`_slot_count`). Every report is a dict write, so a
    stream can make one per chunk."""

    def __init__(self, outcome: dict[str, Any]) -> None:
        self._outcome = outcome

    def failed(self, reason: str) -> None:
        self._outcome["status"] = "failed"
        self._outcome["error"] = _clip(reason)

    def prompt_tokens(self) -> int | None:
        """The prompt size the server reported, once it has."""
        value = self._outcome.get("input_tokens")
        return value if isinstance(value, int) else None

    def first_token(self) -> None:
        """The model started answering: everything before this was reading the prompt."""
        if self._outcome.get("first_token_at") is None:
            self._outcome["first_token_at"] = datetime.now(tz=UTC)

    def progress(self, tokens: int) -> None:
        """Output written so far, as the engine counts it (the settle replaces it with the
        server's own usage)."""
        self.first_token()
        self._outcome["live_tokens"] = max(0, int(tokens))

    def wrote(self, text: str) -> None:
        """Text the model just streamed, on any channel: streamed to Box vitals as it lands
        (`live_hub`, `call:<turn>:<id>`), so a running call's card shows what it is writing
        this second (owner, 2026-12-17: "a 1 line streaming stream of text from the turn
        that's active"). The row no longer keeps a tail of it: the stream is the live view,
        gated per call, and a stored copy was host telemetry holding words a firewalled chat
        wrote. A walled call sends none of it."""
        if not text or self._outcome.get("walled"):
            return
        publisher = self._outcome.get("live")
        if isinstance(publisher, LivePublisher):
            sent = int(self._outcome.get("live_units", 0))
            publisher.push(sent, text)
            self._outcome["live_units"] = sent + units(text)

    def prompt_seen(self, *, input_tokens: int, cached_tokens: int) -> None:
        """The prompt's size as the engine's slot reported it once the model began answering.
        A local stream's usage only arrives with its last chunk, so without this a running
        call's page read "Prompt in —" and no prefill speed for the whole answer (owner,
        2026-12-17). The server's own usage replaces it at the settle."""
        if input_tokens > 0 and 0 <= cached_tokens <= input_tokens:
            self._outcome["seen_input"] = input_tokens
            self._outcome["seen_cached"] = cached_tokens

    def _cache(self, cache: Mapping[str, object] | None, *, clear: bool) -> None:
        if cache:
            self._outcome["cache_trace"] = json.dumps(dict(cache), sort_keys=True)
        elif clear:
            self._outcome["cache_trace"] = None

    def usage(
        self,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_tokens: int | None = None,
        prompt_ms: float | None = None,
        decode_ms: float | None = None,
        cache: Mapping[str, object] | None = None,
    ) -> None:
        """What the server reported. Several reports (a re-ask) add up, so the row carries
        everything the call spent. The engine's own timings, when it sends them, are the
        honest prefill and decode speeds; the page falls back on the first-token time. The
        engine's cache verdict is the last round's: a re-ask's verdict is the one that read
        the prompt the call kept."""
        out = self._outcome
        # A re-asked round without a verdict clears the first round's rather than keep it.
        self._cache(cache, clear=True)
        for key, value in (
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
            ("cached_tokens", cached_tokens),
            ("prompt_ms", prompt_ms),
            ("decode_ms", decode_ms),
        ):
            if value is None or value < 0:
                continue
            out[key] = value if out.get(key) is None else out[key] + value

    def report(
        self,
        *,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_tokens: int | None = None,
        prompt_ms: float | None = None,
        decode_ms: float | None = None,
        cache: Mapping[str, object] | None = None,
    ) -> None:
        """Like `usage`, but the latest report replaces the last: a proxied stream may repeat
        its running usage on several events, and those are one call's, not several. A verdict
        stands until another replaces it: a later event may carry timings alone."""
        self._cache(cache, clear=False)
        for key, value in (
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
            ("cached_tokens", cached_tokens),
            ("prompt_ms", prompt_ms),
            ("decode_ms", decode_ms),
        ):
            if value is not None:
                self._outcome[key] = value


class Tap:
    """Reads a proxied OpenAI-style response as it passes, for the call's row: the first
    token, the prompt's size, the newest text, and the usage and engine timings at the end.
    The proxies forward the gateway's bytes verbatim, so this only looks; whatever it cannot
    parse it ignores, and it holds no more than one unfinished line (or, for a whole-JSON body, the
    body up to a cap).

    It is also the relays' loop watch, the same one every adapter call has
    (`llm/repetition.py`): `looping` turns True once a streamed answer, thinking or tool
    argument is one block repeated, and `relayed` ends the stream there. A whole-JSON body
    arrives only once it is done, so it cannot be cut early."""

    _BODY_CAP = 4 << 20

    def __init__(self, call: Call) -> None:
        self._call = call
        self._pending = b""
        self._chars = 0
        self._sse: bool | None = None
        # Here, not at the top: the llm package imports this module (the router's call rows).
        from jbrain.llm import repetition  # noqa: PLC0415

        self._text_watch = repetition.RepetitionWatch()
        self._args_watch = repetition.RepetitionWatch(near=False)
        # The last event's identity, so a stop chunk reads as the same stream's.
        self._meta: dict[str, Any] = {}

    @property
    def written_chars(self) -> int:
        """Characters of answer, thinking and tool arguments seen so far."""
        return self._chars

    def stop_chunk(self) -> bytes:
        """The event a stream cut on a loop ends with: a `length` finish (the OpenAI reason a
        client already reads as "cut short, the answer is incomplete") carrying the stream's own
        id, model and created, so a strictly typed client takes it, then the stream's end."""
        event = {
            "object": "chat.completion.chunk",
            **self._meta,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "length"}],
        }
        return b"data: " + json.dumps(event).encode() + b"\n\ndata: [DONE]\n\n"

    def cut_at_line(self, chunk: bytes) -> bytes:
        """`chunk` up to its last complete line. A loop is seen only on a complete line, so
        what `feed` holds back is this chunk's own unfinished tail; dropping it keeps a stop
        chunk from being glued onto half an event (or half a character)."""
        return chunk[: len(chunk) - len(self._pending)] if self._pending else chunk

    @property
    def looping(self) -> bool:
        return self._text_watch.looping or self._args_watch.looping

    def feed(self, chunk: bytes) -> None:
        try:
            self._feed(chunk)
        except Exception:  # noqa: BLE001 - narration must never break the stream it reads
            log.debug("model_calls.tap_failed", exc_info=True)

    def close(self) -> None:
        """The body ended: a whole-JSON response is read now."""
        try:
            if self._sse is False and self._pending:
                self._event(json.loads(self._pending))
        except Exception:  # noqa: BLE001 - narration must never break the stream it reads
            log.debug("model_calls.tap_failed", exc_info=True)
        self._pending = b""

    def _feed(self, chunk: bytes) -> None:
        if self._sse is None:
            head = (self._pending + chunk).lstrip()
            if not head:
                return
            self._sse = not head.startswith(b"{")
        if not self._sse:
            if len(self._pending) + len(chunk) <= self._BODY_CAP:
                self._pending += chunk
            return
        lines = (self._pending + chunk).split(b"\n")
        self._pending = lines.pop()[-self._BODY_CAP :]
        for line in lines:
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if not data or data == b"[DONE]":
                continue
            with contextlib.suppress(ValueError, TypeError):
                self._event(json.loads(data))

    def _event(self, event: Any) -> None:
        if not isinstance(event, dict):
            return
        for key in ("id", "model", "created"):
            if key in event:
                self._meta[key] = event[key]
        for choice in event.get("choices") or ():
            part = choice.get("delta") or choice.get("message") or {}
            for key in ("content", "reasoning_content"):
                value = part.get(key)
                if isinstance(value, str) and value:
                    self._chars += len(value)
                    self._call.wrote(value)
                    if self._sse:
                        self._text_watch.feed(value)
            for tc in part.get("tool_calls") or ():
                args = (tc.get("function") or {}).get("arguments")
                if isinstance(args, str):
                    self._chars += len(args)
                    self._call.wrote(args)
                    if self._sse:
                        self._args_watch.feed(args)
        if self._chars:
            # Writing has begun; how many tokens is the engine's count (`_slot_count`), not
            # these characters over four.
            self._call.first_token()
        progress = event.get("prompt_progress")
        if isinstance(progress, dict):
            total, cache = _int(progress.get("total")), _int(progress.get("cache"))
            if total is not None:
                self._call.prompt_seen(input_tokens=total, cached_tokens=cache or 0)
        usage = event.get("usage")
        timings = event.get("timings")
        if isinstance(usage, dict) or isinstance(timings, dict):
            usage = usage if isinstance(usage, dict) else {}
            timings = timings if isinstance(timings, dict) else {}
            details = usage.get("prompt_tokens_details")
            cached = details.get("cached_tokens") if isinstance(details, dict) else None
            # A client that asks for no usage (the creature page) still gets llama-server's
            # timings, whose counts are the prompt read fresh plus the part served from cache.
            fresh, reused = _int(timings.get("prompt_n")), _int(timings.get("cache_n"))
            counted = fresh + (reused or 0) if fresh is not None else None
            self._call.report(
                input_tokens=_int(usage.get("prompt_tokens")) or counted,
                output_tokens=_int(usage.get("completion_tokens"))
                or _int(timings.get("predicted_n")),
                cached_tokens=_int(cached) if cached is not None else _int(timings.get("cache_n")),
                prompt_ms=_num(timings.get("prompt_ms")),
                decode_ms=_num(timings.get("predicted_ms")),
                cache=cache_verdict.from_usage(usage),
            )


async def relayed(upstream: httpx.Response, tap: Tap) -> AsyncGenerator[bytes]:
    """A proxied gateway response's bytes, as they arrive, through `tap`: the one reader every
    relay forwards through (jcode, the Coder, GrowBot, external sessions), so each is metered
    and loop-watched the same way. On a loop the stream ends, at a line boundary, on
    `Tap.stop_chunk`; the caller leaving its `client.stream` block then drops the request,
    which frees the slot."""
    try:
        async for chunk in upstream.aiter_raw():
            tap.feed(chunk)
            if not tap.looping:
                yield chunk
                continue
            log.warning("model_calls.relay_stopped", stop="repetition")
            head = tap.cut_at_line(chunk)
            # The stop chunk opens its own event: a blank line ends whatever event came before.
            gap = b"" if not head or head.endswith(b"\n\n") else b"\n"
            yield head + gap + tap.stop_chunk()
            break
    finally:
        # Also when the reader stops early (a client gone, a body over its cap): a whole-JSON
        # body is read here.
        tap.close()


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or value < 0:
        return None
    return float(value)


@asynccontextmanager
async def track(
    caller: str,
    label: str,
    *,
    model: str,
    task: str = "",
    local: bool = True,
    persona_id: str | None = None,
    robot: str = "",
    kind: str = "",
    subject: str = "",
    ref: str = "",
    purpose: str = "",
    activity: str = "",
    prompt: str = "",
    detail: str = "",
    bare_errors: bool = False,
    keep_preview: bool = True,
) -> AsyncIterator[Call]:
    """Record one model call for the duration of the block.

    `activity` overrides the scope's feature (a render is Images or Music whoever asked for
    it); `prompt` is kept whole and stands in for the scope's preview (a render's own prompt,
    not the chat message it came from), and `detail` is what else the work was (a size).
    `bare_errors` keeps only a failure's type, for a call whose error text can quote what it
    was asked (an HTTP error names its URL, and a speech URL carries the words), and
    `keep_preview` False keeps none of the scope's preview either.

    Never awaits a write: the row is opened and settled by a background task, so the call
    pays for creating a task and nothing else. A call the caller abandons (an owner's Stop,
    a phone hanging up, a caller's timeout) settles as `stopped` rather than being left open
    to age out, because setting the event below is synchronous and still works inside a
    canceled scope."""
    outcome: dict[str, Any] = {
        "status": "ok",
        "error": "",
        "ended_at": None,
        "live_tokens": None,
        **_NO_USAGE,
    }
    if _maker is None:
        yield Call(outcome)
        return
    done = asyncio.Event()
    row = {
        "id": uuid.uuid4(),
        "started_at": datetime.now(tz=UTC),
        "caller": caller,
        "label": _clip(label),
        "task": task,
        "model": _clip(model),
        "local": local,
        "persona_id": persona_id,
        "robot": robot,
        "source": _source,
        **_described(
            caller, kind=kind, subject=subject, ref=ref, purpose=purpose, activity=activity
        ),
        "prompt": "",
        "detail": _clip(detail),
    }
    if not keep_preview:
        row["preview"] = ""
    if prompt and not row["walled"]:
        row["prompt"] = prompt[:_PROMPT_MAX]
        row["preview"] = preview_of(prompt)
    outcome["walled"] = row["walled"]
    if not outcome["walled"]:
        outcome["live"] = LivePublisher(
            _maker, _CTX, call_key(row["turn"], str(row["id"])), 0, every=CALL_LIVE_S
        )
    narration = asyncio.get_running_loop().create_task(_narrate(row, done, outcome))
    _TASKS.add(narration)
    narration.add_done_callback(_TASKS.discard)
    try:
        yield Call(outcome)
    except (asyncio.CancelledError, GeneratorExit):
        outcome["status"] = "stopped"
        raise
    except BaseException as exc:
        outcome["status"] = "failed"
        outcome["error"] = (
            type(exc).__name__ if bare_errors else _clip(f"{type(exc).__name__}: {exc}")
        )
        raise
    finally:
        outcome["ended_at"] = datetime.now(tz=UTC)
        done.set()


async def prune(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    now: datetime | None = None,
) -> int:
    """Delete rows past RETENTION, drop the live text any row still holds once it is no
    longer running (a settle whose write failed, or a process that died and never came back,
    would otherwise keep a call's words for the whole month), and drop each preview once it is
    older than any range the page shows. Returns the number removed."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        result = await session.execute(
            text("DELETE FROM app.model_calls WHERE started_at < :cut"),
            {"cut": moment - RETENTION},
        )
        await session.execute(
            text(
                "UPDATE app.model_calls SET live_text = NULL WHERE live_text IS NOT NULL"
                " AND (ended_at IS NOT NULL OR started_at < :stale)"
            ),
            {"stale": moment - STALE_AFTER},
        )
        await session.execute(
            text(
                "UPDATE app.model_calls SET preview = '', prompt = ''"
                " WHERE (preview <> '' OR prompt <> '') AND started_at < :shown"
            ),
            {"shown": moment - PREVIEW_RETENTION},
        )
    return cast("Any", result).rowcount or 0


# Rows overlapping the window: settled inside it, or still open and not abandoned. Each arm
# has its own index (migration 0275), so a poll reads the window's rows and the open ones,
# not every row since the oldest call that could still be live.
_WINDOW = """
    FROM app.model_calls m
    LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
    WHERE (m.ended_at >= :cut OR (m.ended_at IS NULL AND m.started_at >= :stale))
"""

# Who the row is for: a creature by its persona's name, else its robot, else the label alone.
_WHO = "COALESCE(p.name, NULLIF(m.robot, ''), '')"

_ROW = f"""
    SELECT m.id, m.started_at, m.ended_at, m.caller, {_WHO} AS who, m.label, m.task, m.model,
           m.local, m.status, m.error, m.source, m.activity, m.kind, m.subject, m.ref,
           m.purpose, m.via, m.preview, m.turn, m.first_token_at, m.input_tokens,
           m.cached_tokens, m.output_tokens, m.live_tokens, m.live_text, m.prompt_ms, m.decode_ms,
           m.prompt, m.detail
"""

# Seconds a call spent reading its prompt and writing its answer. The engine's own timings
# when it sent them; otherwise the first token splits the call's wall time, which also counts
# a cold load as prefill (said on the page as "includes loading").
_PREFILL_S = """COALESCE(m.prompt_ms / 1000.0,
    extract(epoch FROM m.first_token_at - m.started_at))"""
_DECODE_S = """COALESCE(m.decode_ms / 1000.0,
    GREATEST(extract(epoch FROM COALESCE(m.ended_at, :now) - m.first_token_at), 0))"""
_PREFILL_TOKENS = "GREATEST(COALESCE(m.input_tokens, 0) - COALESCE(m.cached_tokens, 0), 0)"
_DECODE_TOKENS = "COALESCE(m.output_tokens, m.live_tokens, 0)"
# Whether the engine ever said how much a call wrote. A call it never counted (stopped before
# its slot was read, or run where no `/slots` reader is wired) has writing time but no tokens,
# and is left out of a speed rather than read as writing nothing.
_DECODE_COUNTED = "(m.output_tokens IS NOT NULL OR m.live_tokens IS NOT NULL)"


def _ms(at: datetime | None) -> int | None:
    return int(at.timestamp() * 1000) if at is not None else None


def _rate(tokens: float | None, seconds: float | None) -> float | None:
    """Tokens a second, or None when either side is unknown or too small to mean anything:
    a 3-token prefill in 2 ms is a quirk of the clock, not a speed."""
    if not tokens or seconds is None or seconds < 0.05:
        return None
    return round(float(tokens) / float(seconds), 1)


def _speeds(r: Any, now: datetime) -> dict[str, Any]:
    first = r.first_token_at
    prefill_s = (
        r.prompt_ms / 1000.0
        if r.prompt_ms is not None
        else (first - r.started_at).total_seconds()
        if first is not None
        else None
    )
    decode_s = (
        r.decode_ms / 1000.0
        if r.decode_ms is not None
        else ((r.ended_at or now) - first).total_seconds()
        if first is not None
        else None
    )
    prefill_tokens = (
        max(0, (r.input_tokens or 0) - (r.cached_tokens or 0))
        if r.input_tokens is not None
        else None
    )
    decode_tokens = r.output_tokens if r.output_tokens is not None else r.live_tokens
    return {
        "first_token_ms": _ms(first),
        "prefill_tps": _rate(prefill_tokens, prefill_s),
        "decode_tps": _rate(decode_tokens, decode_s),
        # Whether the speeds came from the engine (exact) or the first-token split (an
        # estimate that counts a cold load as reading).
        "timed_by_engine": r.prompt_ms is not None,
    }


def _call(r: Any, now: datetime | None = None) -> dict[str, Any]:
    return {
        "id": str(r.id),
        "started_ms": _ms(r.started_at),
        "ended_ms": _ms(r.ended_at),
        "caller": r.caller,
        "who": r.who,
        "label": r.label,
        "task": r.task,
        "model": r.model,
        "local": bool(r.local),
        "status": r.status,
        "error": r.error,
        "source": r.source,
        "activity": r.activity or _CALLER_ACTIVITY.get(r.caller, JOBS),
        "kind": r.kind,
        "subject": r.subject,
        "ref": r.ref,
        "purpose": r.purpose,
        "via": r.via,
        "preview": r.preview,
        "prompt": r.prompt,
        "detail": r.detail,
        "turn": r.turn,
        "card": _card(r.turn, r.caller, r.id),
        "input_tokens": r.input_tokens,
        "cached_tokens": r.cached_tokens,
        "output_tokens": r.output_tokens,
        "live_tokens": r.live_tokens,
        # Only while it runs: the settle clears the column, and an old row is never shown
        # writing.
        "live_text": r.live_text if r.ended_at is None else None,
        **_speeds(r, now or datetime.now(tz=UTC)),
    }


# The row shape another reader (a turn's peek) selects, and turns into the same dict.
ROW_SELECT = _ROW


def call_out(r: Any, now: datetime | None = None) -> dict[str, Any]:
    return _call(r, now)


def _card(turn: str, caller: str, call_id: Any) -> str:
    """The card a call is listed on: its turn's, else its own for an assistant call no turn
    made (a debug probe), else "" for a call grouped by what it is (a creature's thousand
    thinks are one card). The SQL twin is `_CARD_SQL`."""
    if turn:
        return f"turn:{turn}"
    return f"call:{call_id}" if caller == ASSISTANT else ""


_CARD_SQL = (
    "CASE WHEN m.turn <> '' THEN 'turn:' || m.turn"
    f" WHEN m.caller = '{ASSISTANT}' THEN 'call:' || m.id::text ELSE '' END"
)
# What a card shows of its calls: the first call's, which for a turn is its opening round.
_FIRST = "(array_agg({col} ORDER BY m.started_at))[1] AS {name}"


def _sum_rate(tokens: Any, seconds: Any) -> float | None:
    return _rate(float(tokens or 0), float(seconds) if seconds is not None else None)


async def window(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    seconds: float,
    now: datetime | None = None,
) -> dict[str, Any]:
    """The model calls overlapping the trailing window: every one still running (on its own,
    so a long call is never pushed out by a busy creature's newer ones), a group per thing a
    call belonged to (feature, kind, subject, label, model) with how many ran, how long they
    held a model, what they read and wrote and how fast, one total per feature, and the
    newest RECENT_LIMIT rows one by one. Times are epoch milliseconds, like the vitals
    history the page plots them against."""
    moment = now or datetime.now(tz=UTC)
    cut = moment - timedelta(seconds=seconds)
    stale = moment - STALE_AFTER
    params = {"cut": cut, "stale": stale, "now": moment}
    busy = """sum(extract(epoch FROM
                   LEAST(COALESCE(m.ended_at, :now), :now) - GREATEST(m.started_at, :cut)))"""
    activity = f"COALESCE(NULLIF(m.activity, ''), {_ACTIVITY_SQL})"
    async with scoped_session(maker, ctx) as session:
        groups = (
            await session.execute(
                text(
                    f"""
                    WITH m AS (
                        SELECT m.*, {activity} AS act, {_WHO} AS who_, {_CARD_SQL} AS card
                        {_WINDOW}
                    )
                    SELECT m.card,
                           {_FIRST.format(col="m.act", name="activity")},
                           {_FIRST.format(col="m.kind", name="kind")},
                           {_FIRST.format(col="m.subject", name="subject")},
                           max(m.ref) AS ref,
                           {_FIRST.format(col="m.caller", name="caller")},
                           {_FIRST.format(col="m.who_", name="who")},
                           {_FIRST.format(col="m.label", name="label")},
                           {_FIRST.format(col="m.model", name="model")},
                           {_FIRST.format(col="m.via", name="via")},
                           max(m.turn) AS turn,
                           bool_or(m.local) AS local,
                           count(*) AS calls,
                           count(*) FILTER (WHERE m.ended_at IS NULL) AS running,
                           count(*) FILTER (WHERE m.status = 'failed') AS failed,
                           {busy} AS busy_s,
                           sum(m.input_tokens) AS input_tokens,
                           sum(m.cached_tokens) AS cached_tokens,
                           sum({_DECODE_TOKENS}) AS output_tokens,
                           sum({_PREFILL_TOKENS}) FILTER (WHERE {_PREFILL_S} IS NOT NULL)
                               AS prefill_tokens,
                           sum({_PREFILL_S}) AS prefill_s,
                           sum({_DECODE_TOKENS})
                               FILTER (WHERE {_DECODE_S} IS NOT NULL AND {_DECODE_COUNTED})
                               AS decode_tokens,
                           sum({_DECODE_S}) FILTER (WHERE {_DECODE_COUNTED}) AS decode_s,
                           max(m.started_at) AS last_at,
                           -- A turn's card keeps what the turn was asked while a render
                           -- it made runs; a render's own card shows its prompt.
                           COALESCE((array_agg(m.preview ORDER BY m.started_at DESC)
                                        FILTER (WHERE m.preview <> ''
                                                AND m.caller <> '{RENDER}'))[1],
                                    (array_agg(m.preview ORDER BY m.started_at DESC)
                                        FILTER (WHERE m.preview <> ''))[1]) AS preview
                    FROM m
                    -- A turn or a lone assistant call is its own card; anything else is
                    -- grouped by what it is, as before turns were recorded.
                    GROUP BY m.card,
                             CASE WHEN m.card = '' THEN m.act END,
                             CASE WHEN m.card = '' THEN m.kind END,
                             CASE WHEN m.card = '' THEN m.subject END,
                             CASE WHEN m.card = '' THEN m.caller END,
                             CASE WHEN m.card = '' THEN m.who_ END,
                             CASE WHEN m.card = '' THEN m.label END,
                             CASE WHEN m.card = '' THEN m.model END,
                             CASE WHEN m.card = '' THEN m.via END
                    ORDER BY last_at DESC
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()
        activities = (
            await session.execute(
                text(
                    f"""
                    SELECT {activity} AS activity, count(*) AS calls,
                           {busy} FILTER (WHERE m.local) AS busy_s,
                           sum({_DECODE_TOKENS}) AS output_tokens,
                           count(*) FILTER (WHERE NOT m.local) AS cloud
                    {_WINDOW}
                    GROUP BY 1
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()
        running = (
            await session.execute(
                text(
                    f"""
                    {_ROW}
                    FROM app.model_calls m
                    LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
                    WHERE m.ended_at IS NULL AND m.started_at >= :stale
                    ORDER BY m.started_at
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                {"stale": stale},
            )
        ).all()
        rows = (
            await session.execute(
                text(
                    f"""
                    {_ROW}
                    {_WINDOW}
                    ORDER BY m.started_at DESC
                    LIMIT :limit
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                {**params, "limit": RECENT_LIMIT},
            )
        ).all()

    out_groups = [
        {
            "activity": g.activity,
            "kind": g.kind,
            "subject": g.subject,
            "ref": g.ref or "",
            "caller": g.caller,
            "who": g.who,
            "label": g.label,
            "model": g.model,
            "via": g.via,
            "preview": g.preview or "",
            "card": g.card,
            "turn": g.turn or "",
            "local": bool(g.local),
            "calls": int(g.calls),
            "running": int(g.running),
            "failed": int(g.failed),
            "busy_ms": max(0, round(float(g.busy_s or 0) * 1000)),
            "input_tokens": int(g.input_tokens or 0),
            "cached_tokens": int(g.cached_tokens or 0),
            "output_tokens": int(g.output_tokens or 0),
            "prefill_tps": _sum_rate(g.prefill_tokens, g.prefill_s),
            "decode_tps": _sum_rate(g.decode_tokens, g.decode_s),
            "last_ms": _ms(g.last_at),
        }
        for g in groups
    ]
    # Per row's own feature, not per card: a render a chat turn made sits on the turn's card,
    # whose feature is Chat, yet its time is Images'. A call off the box (a legacy ledger row)
    # holds no GPU: a call, never busy time.
    totals = [
        {
            "activity": a.activity,
            "calls": int(a.calls),
            "busy_ms": max(0, round(float(a.busy_s or 0) * 1000)),
            "output_tokens": int(a.output_tokens or 0),
            "cloud": int(a.cloud),
        }
        for a in activities
    ]
    return {
        "groups": out_groups,
        "activities": sorted(totals, key=lambda t: -t["busy_ms"]),
        "running": [_call(r, moment) for r in running],
        "calls": [_call(r, moment) for r in rows],
    }


# The caller fallback in SQL, for rows written before `activity` existed.
_ACTIVITY_SQL = (
    "CASE m.caller "
    + " ".join(f"WHEN '{c}' THEN '{a}'" for c, a in _CALLER_ACTIVITY.items())
    + f" ELSE '{JOBS}' END"
)


async def attribution(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    seconds: float,
    buckets: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """How long each feature held an on-box model, per bucket of the trailing window.

    The page colors its GPU graph with this: a bucket's height is the GPU reading, split
    between features by their share of model-busy seconds in it. A GPU reading cannot be
    divided between concurrent calls honestly, so the split is by time held, and what no
    call accounts for (a load) stays uncolored. Image and music renders are lanes of their own:
    their RENDER rows say which, and a render from before those rows existed (January 2027) is
    read from the box's render record instead. Each call is expanded only
    into the buckets it overlaps, so the cost follows the rows, not rows x buckets. Cloud
    calls are left out: they hold no GPU."""
    moment = now or datetime.now(tz=UTC)
    buckets = max(1, min(buckets, 1000))
    step = seconds / buckets
    # Bucket edges on whole steps of the clock, the last bucket holding now: a grid that
    # started at now - seconds moved every edge on every read, and the page's columns
    # changed shape as it polled.
    end = (int(moment.timestamp() // step) + 1) * step
    start = datetime.fromtimestamp(end - seconds, tz=UTC)
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    f"""
                    WITH c AS (
                        SELECT COALESCE(NULLIF(m.activity, ''), {_ACTIVITY_SQL}) AS activity,
                               extract(epoch FROM GREATEST(m.started_at, :start) - :start) AS a,
                               extract(epoch FROM LEAST(COALESCE(m.ended_at, :now), :now)
                                   - :start) AS b
                        {_WINDOW.replace(":cut", ":start")}
                          AND m.local
                        UNION ALL
                        SELECT CASE WHEN e.subject LIKE 'ace-step%' THEN '{MUSIC}'
                                    ELSE '{IMAGES}' END,
                               extract(epoch FROM GREATEST(e.at, :start) - :start),
                               extract(epoch FROM LEAST(COALESCE(e.ended_at, :now), :now)
                                   - :start)
                        FROM app.box_events e
                        WHERE e.kind = :render
                          AND (e.ended_at >= :start
                               OR (e.ended_at IS NULL AND e.at >= :render_stale))
                          -- A render with its own row above is drawn from that row.
                          AND NOT EXISTS (
                              SELECT 1 FROM app.model_calls r
                              WHERE r.caller = '{RENDER}' AND r.model = e.subject
                                AND r.started_at BETWEEN e.at - interval '5 seconds'
                                                     AND e.at + interval '5 seconds')
                    )
                    SELECT i, c.activity,
                           sum(LEAST(c.b, (i + 1) * :step) - GREATEST(c.a, i * :step)) AS s
                    FROM c
                    CROSS JOIN LATERAL generate_series(
                        LEAST(floor(c.a / :step)::int, :last),
                        LEAST(floor(GREATEST(c.b - 1e-6, c.a) / :step)::int, :last)) AS i
                    WHERE c.b > c.a
                    GROUP BY i, c.activity
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                {
                    "start": start,
                    "now": moment,
                    "stale": moment - STALE_AFTER,
                    # A render a dead process left open stops counting where its list calls it
                    # stale.
                    "render_stale": moment - box_events.STALE_AFTER,
                    "render": box_events.IMAGE_RENDER,
                    "step": step,
                    "last": buckets - 1,
                },
            )
        ).all()
    series: dict[str, list[float]] = {a: [0.0] * buckets for a in (*ACTIVITIES, *RENDER_LANES)}
    for r in rows:
        lane = series.setdefault(r.activity, [0.0] * buckets)
        lane[int(r.i)] += max(0.0, float(r.s or 0))
    return {
        "start_ms": _ms(start),
        "step_ms": round(step * 1000),
        "busy_s": {k: [round(v, 2) for v in vals] for k, vals in series.items()},
    }


# The most calls a model's speed points carry, thinned evenly across the window so a busy
# model's line still spans the whole range (a newest-N cut left a week's line covering its
# last twenty minutes): the window is cut into this many bins on the wall clock and each
# bin keeps its newest call. Bins on the clock, not every k-th call, so a poll keeps the
# same calls as the last one and the line holds still; the newest call is always kept.
# Beside it a bin keeps the calls still running when it started, up to `_SPEED_OVERLAP` in
# all: the graph adds up calls that ran at once, so thinning helpers spawned together to
# one would draw one helper's speed (owner, 2026-12-20).
_SPEED_POINTS = 400
_SPEED_OVERLAP = 8


async def call_trace(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, call_id: uuid.UUID
) -> dict[str, Any] | None:
    """One call's timeline for its page: when it started, answered and ended, the engine's
    prefill time if it sent one, and its output count over time (`token_trace`)."""
    async with scoped_session(maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT started_at, first_token_at, ended_at, prompt_ms, input_tokens,
                           cached_tokens, token_trace
                    FROM app.model_calls WHERE id = :id
                    """
                ),
                {"id": call_id},
            )
        ).one_or_none()
    if row is None:
        return None
    return {
        "started_ms": _ms(row.started_at),
        "first_token_ms": _ms(row.first_token_at),
        "ended_ms": _ms(row.ended_at),
        "prompt_ms": row.prompt_ms,
        "input_tokens": row.input_tokens,
        "cached_tokens": row.cached_tokens,
        "points": [[int(ms), int(n)] for ms, n in (row.token_trace or [])],
    }


# The widest range whose decode line is read from each call's output over time. Past it a
# column spans minutes and a call's own average says as much, while reading every trace of a
# busy week each poll would cost far more than it shows.
# The graph reads a window's width either side of the one on screen, so a 6-hour view asks
# for about eighteen.
_TRACED_SECONDS = 18 * 3600


def _decode_columns(
    rows: list[Any], start: float, step: float, buckets: int
) -> dict[str, list[float | None]]:
    """Each model's decode speed per column of the graph's grid, from its calls' output over
    time: the tokens written in a column over the seconds spent writing there, so a call that
    slowed as its context grew draws as a line that sinks, not one flat average. Concurrent
    calls add up: their tokens count over the seconds ANY of them was writing, so three
    helpers on one model draw the model's whole speed, not one helper's (owner, 2026-12-20),
    while a lone call still reads its own speed. A column with under a second of
    writing (a tenth of a wide column) is left empty rather than drawn from a sliver. Every
    point of a trace is the engine's own count (`_slot_count`), so a running call's columns
    are real speeds, read every couple of seconds."""
    tokens: dict[str, list[float]] = {}
    spans: dict[str, list[list[tuple[float, float]]]] = {}
    for row in rows:
        trace = [list(p) for p in (row.token_trace or [])]
        if not trace:
            continue
        t0 = row.started_at.timestamp()
        if row.first_token_at is not None:
            first = (row.first_token_at.timestamp() - t0) * 1000
            # Writing began at the first word, before the trace's first reading.
            if trace[0][1] > 0 and first < trace[0][0]:
                trace.insert(0, [first, 0])
        tk = tokens.setdefault(row.model, [0.0] * buckets)
        sp = spans.setdefault(row.model, [[] for _ in range(buckets)])
        for a, b in zip(trace, trace[1:], strict=False):
            ta, tb, dn = t0 + a[0] / 1000, t0 + b[0] / 1000, b[1] - a[1]
            if tb <= ta or dn < 0:
                continue
            first_col = max(0, int((ta - start) // step))
            last_col = min(buckets - 1, -int(-(tb - start) // step) - 1)
            for i in range(first_col, last_col + 1):
                c0 = start + i * step
                lo, hi = max(ta, c0), min(tb, c0 + step)
                if hi > lo:
                    tk[i] += dn * (hi - lo) / (tb - ta)
                    sp[i].append((lo, hi))
    floor = min(1.0, step / 10)
    out: dict[str, list[float | None]] = {}
    for model, cols in spans.items():
        secs = [_covered(c) for c in cols]
        out[model] = [
            round(tokens[model][i] / s, 1) if s >= floor else None for i, s in enumerate(secs)
        ]
    return out


def _covered(spans: list[tuple[float, float]]) -> float:
    """Seconds at least one of `spans` covers: overlapping writing counted once."""
    total, reach = 0.0, float("-inf")
    for lo, hi in sorted(spans):
        if hi > reach:
            total += hi - max(lo, reach)
            reach = hi
    return total


async def speed(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    seconds: float,
    buckets: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Prefill and decode speed per model over the trailing window: each model's medians,
    cache reuse and time to first token, each timeable call's own speeds over its own span
    (a few hundred at most, thinned evenly across the window), and the slowest calls by
    decode speed. Calls too small to time (a handful of tokens) are left out of the speeds
    but still counted.

    Up to eighteen hours, each on-box model also gets `decode_cols`: its decode speed per
    column of the graph's grid (`buckets` columns on whole steps of the clock, as
    `attribution` cuts them), read from its calls' output over time."""
    moment = now or datetime.now(tz=UTC)
    start = moment - timedelta(seconds=seconds)
    buckets = max(1, min(buckets, 1000))
    step = seconds / buckets
    grid_end = (int(moment.timestamp() // step) + 1) * step
    grid_start = grid_end - seconds
    rate = f"""
        SELECT m.*, {_WHO} AS who,
               CASE WHEN {_PREFILL_S} >= 0.05 AND {_PREFILL_TOKENS} >= 32
                    THEN {_PREFILL_TOKENS} / {_PREFILL_S} END AS prefill_tps,
               CASE WHEN {_DECODE_S} >= 0.05 AND {_DECODE_TOKENS} >= 16
                    THEN {_DECODE_TOKENS} / {_DECODE_S} END AS decode_tps,
               extract(epoch FROM m.first_token_at - m.started_at) AS ttft_s
        FROM app.model_calls m
        LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
        WHERE m.started_at >= :start AND m.started_at < :now
          AND m.ended_at IS NOT NULL AND m.status = 'ok'
          AND m.caller NOT IN ({_TOKENLESS_SQL})
    """
    params = {"start": start, "now": moment}
    pct = "percentile_cont({q}) WITHIN GROUP (ORDER BY {col})"
    async with scoped_session(maker, ctx) as session:
        models = (
            await session.execute(
                text(
                    f"""
                    WITH r AS ({rate})
                    SELECT model, bool_or(local) AS local, count(*) AS calls,
                           {pct.format(q=0.5, col="prefill_tps")} AS prefill,
                           {pct.format(q=0.5, col="decode_tps")} AS decode,
                           {pct.format(q=0.5, col="ttft_s")} AS ttft,
                           sum(cached_tokens) FILTER (WHERE input_tokens IS NOT NULL)::float
                               / NULLIF(sum(input_tokens), 0) AS reuse,
                           sum(output_tokens) AS output_tokens,
                           sum(input_tokens) AS input_tokens
                    FROM r GROUP BY model ORDER BY count(*) DESC
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()
        points = (
            await session.execute(
                text(
                    f"""
                    WITH r AS ({rate}), binned AS (
                        SELECT model, started_at, first_token_at, ended_at, prefill_tps,
                               decode_tps, date_bin(make_interval(secs => :bin), started_at,
                                        timestamptz 'epoch') AS bin
                        FROM r WHERE prefill_tps IS NOT NULL OR decode_tps IS NOT NULL
                    ), ranked AS (
                        SELECT b.*, row_number() OVER w AS rn,
                               first_value(started_at) OVER w AS newest_at
                        FROM binned b
                        WINDOW w AS (PARTITION BY model, bin ORDER BY started_at DESC)
                    ), kept AS (
                        SELECT model, started_at, first_token_at, ended_at, prefill_tps,
                               decode_tps
                        FROM ranked
                        WHERE rn = 1 OR (rn <= :overlap AND ended_at > newest_at)
                    )
                    SELECT * FROM kept ORDER BY model, started_at
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                {**params, "bin": seconds / _SPEED_POINTS, "overlap": _SPEED_OVERLAP},
            )
        ).all()
        traced = (
            (
                await session.execute(
                    text(
                        """
                        SELECT model, started_at, first_token_at, ended_at, token_trace
                        FROM app.model_calls
                        WHERE local AND token_trace IS NOT NULL
                          AND started_at < :grid_end
                          AND (ended_at IS NULL OR (ended_at > :grid_start AND status = 'ok'))
                        """
                    ),
                    {
                        "grid_start": datetime.fromtimestamp(grid_start, tz=UTC),
                        "grid_end": datetime.fromtimestamp(grid_end, tz=UTC),
                    },
                )
            ).all()
            if seconds <= _TRACED_SECONDS
            else []
        )
        slowest = (
            await session.execute(
                text(
                    f"""
                    WITH r AS ({rate})
                    SELECT * FROM r WHERE decode_tps IS NOT NULL AND local
                    ORDER BY decode_tps LIMIT 5
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()

    def _f(v: Any) -> float | None:
        return round(float(v), 1) if v is not None else None

    lanes: dict[str, list[dict[str, Any]]] = {}
    for p in points:
        lanes.setdefault(p.model, []).append(
            {
                "at_ms": _ms(p.started_at),
                "first_token_ms": _ms(p.first_token_at),
                "end_ms": _ms(p.ended_at),
                "prefill_tps": _f(p.prefill_tps),
                "decode_tps": _f(p.decode_tps),
            }
        )
    decode = _decode_columns(list(traced), grid_start, step, buckets)
    listed = {m.model for m in models}
    open_now = {row.model for row in traced if row.ended_at is None}
    # A model whose only call in the window is still running has no finished row to rank it,
    # yet it is what the box is writing for: without it the graph had no model to follow and
    # drew no decode line over a long answer (owner, 2026-12-17). It joins last, so a model
    # with finished calls still leads, and carries its running call's decode columns.
    running = [
        {
            "model": model,
            "local": True,
            "calls": 0,
            "prefill_tps": None,
            "decode_tps": None,
            "ttft_ms": None,
            "cache_reuse": None,
            "input_tokens": 0,
            "output_tokens": 0,
            "points": [],
            "decode_cols": cols,
        }
        for model, cols in sorted(decode.items())
        if model not in listed and model in open_now
    ]
    return {
        "start_ms": _ms(start),
        "grid_start_ms": round(grid_start * 1000),
        "step_ms": round(step * 1000),
        "models": [
            {
                "model": m.model,
                "local": bool(m.local),
                "calls": int(m.calls),
                "prefill_tps": _f(m.prefill),
                "decode_tps": _f(m.decode),
                "ttft_ms": round(float(m.ttft) * 1000) if m.ttft is not None else None,
                "cache_reuse": round(float(m.reuse), 3) if m.reuse is not None else None,
                "input_tokens": int(m.input_tokens or 0),
                "output_tokens": int(m.output_tokens or 0),
                "points": lanes.get(m.model, []),
                "decode_cols": decode.get(m.model),
            }
            for m in models
        ]
        + running,
        "slowest": [_call(r, moment) for r in slowest],
    }


# One row per stream: a chat or a sub-agent (its `ref`), else whoever asked under what label.
_STREAM_KEY = (
    f"COALESCE(NULLIF(m.ref, ''), m.caller || '|' || m.label || '|' || {_WHO} || '|' || m.subject)"
)


async def streams(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    model: str,
    seconds: float,
    limit: int = 30,
    first: tuple[str, ...] = (),
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every stream that ran on `model` in the trailing window, newest first (`first`'s refs
    ahead of the rest, so a busy engine never cuts them): each chat,
    sub-agent and caller once, with its newest call's prompt and how much of it the engine's
    prompt cache served.

    For an engine that places no slot per stream (Gufo), this is the only record of who holds
    its sessions and cache: its `/slots` reads 0 for an idle session and names no caller. The
    prompt is the newest call's that has one, so a call still reading its prompt shows the
    stream's last size rather than a blank. A chat's naming call shares its ref but is not its
    prompt, so it is left out; a stream's title fields come from its newest call that has a
    subject, since a chat's first turn runs before it has a title."""
    moment = now or datetime.now(tz=UTC)
    params: dict[str, Any] = {
        "first": list(first),
        "cut": moment - timedelta(seconds=seconds),
        "stale": moment - STALE_AFTER,
        "now": moment,
        "model": model,
        "limit": limit,
    }
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    f"""
                    WITH w AS (
                        SELECT m.*, {_WHO} AS who, {_STREAM_KEY} AS stream
                        {_WINDOW}
                          AND m.model = :model AND m.local
                          AND m.task IS DISTINCT FROM 'session.title'
                          AND (m.ended_at IS NOT NULL OR m.started_at >= :cut)
                    ), s AS (
                        SELECT DISTINCT ON (stream) stream, caller, who, label, kind, subject,
                               ref, purpose, started_at,
                               first_value(input_tokens) OVER sized AS input_tokens,
                               first_value(cached_tokens) OVER sized AS cached_tokens,
                               count(*) OVER whole AS calls,
                               bool_or(ended_at IS NULL) OVER whole AS running,
                               max(COALESCE(ended_at, :now)) OVER whole AS last_at
                        FROM w
                        WINDOW whole AS (PARTITION BY stream),
                               sized AS (PARTITION BY stream
                                         ORDER BY input_tokens IS NULL, started_at DESC
                                         ROWS BETWEEN UNBOUNDED PRECEDING
                                              AND UNBOUNDED FOLLOWING)
                        ORDER BY stream, (subject = ''), started_at DESC
                    )
                    SELECT * FROM s
                    ORDER BY (ref = ANY(:first)) DESC, running DESC, last_at DESC
                    LIMIT :limit
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()
    return [
        {
            "caller": r.caller,
            "who": r.who,
            "label": r.label,
            "kind": r.kind,
            "subject": r.subject,
            "ref": r.ref,
            "purpose": r.purpose,
            "input_tokens": r.input_tokens,
            "cached_tokens": r.cached_tokens,
            "calls": int(r.calls),
            "running": bool(r.running),
            "last_used": r.last_at.timestamp(),
        }
        for r in rows
    ]


# How far back the SSD view looks for the keeper's primes: the whole record, since a persona is
# primed once per api start and its checkpoint can outlive a long uptime.
DISK_PRIMES_WINDOW = RETENTION


async def disk_primes(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    model: str,
    purpose: str,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every settled call on `model` made under `purpose` (the keeper's primes) in the trailing
    `DISK_PRIMES_WINDOW`: its subject (the prompt's name), prompt length, end, and whether it
    wrote its prompt to the SSD (`llm/gufo_disk.py` names Gufo's disk checkpoints by them)."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT subject, input_tokens, ended_at,
                           COALESCE((cache_trace->>'cache_disk_queued_bytes')::bigint, 0) > 0
                           -- A send that restored it from disk still queues a copy of its
                           -- own end, so only a send that found no disk copy wrote it.
                           AND NOT COALESCE((cache_trace->>'cache_disk_hit')::boolean, false)
                               AS wrote
                    FROM app.model_calls
                    WHERE local AND model = :model AND purpose = :purpose
                      AND ended_at >= :cut AND input_tokens IS NOT NULL AND status = 'ok'
                    """
                ),
                {"model": model, "purpose": purpose, "cut": moment - DISK_PRIMES_WINDOW},
            )
        ).all()
    return [
        {
            "name": r.subject,
            "tokens": r.input_tokens,
            "at": r.ended_at.timestamp(),
            "wrote": bool(r.wrote),
        }
        for r in rows
    ]


async def disk_writes(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    tz: str,
    days: int,
    now: datetime | None = None,
) -> dict[date, int]:
    """Bytes every on-box call queued for the engine's SSD tier, per day in `tz`, over the
    trailing `days` days counting today. Every model's: their folders share one disk."""
    moment = now or datetime.now(tz=UTC)
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT (ended_at AT TIME ZONE :tz)::date AS day,
                           sum((cache_trace->>'cache_disk_queued_bytes')::bigint) AS bytes
                    FROM app.model_calls
                    WHERE local AND ended_at >= :cut
                      AND (cache_trace->>'cache_disk_queued_bytes')::bigint > 0
                    GROUP BY 1
                    """
                ),
                {"tz": tz, "cut": moment - timedelta(days=days + 1)},
            )
        ).all()
    return {r.day: int(r.bytes) for r in rows}


# The most calls one cache-trace read returns: a busy afternoon's chats, short of a scan.
CACHE_TRACE_LIMIT = 2000


async def cache_trace(
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    seconds: float,
    model: str | None = None,
    ref: str | None = None,
    limit: int = CACHE_TRACE_LIMIT,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Every settled on-box call in the window, oldest first, grouped by stream (a chat or
    sub-agent by its ref, else its caller and label), with what it read fresh and the engine's
    cache verdict: the turn-by-turn record of when a conversation re-read its prompt and why.

    `by_reason` totals the fresh tokens by Gufo's miss reason (`hit` for a call it served from
    a checkpoint, `unreported` for an engine that sends no verdict), so one read says whether
    prefill is going to evicted checkpoints or to prompts that changed early."""
    moment = now or datetime.now(tz=UTC)
    params: dict[str, Any] = {
        "cut": moment - timedelta(seconds=seconds),
        "model": model,
        "ref": ref,
        "limit": limit,
    }
    async with scoped_session(maker, ctx) as session:
        rows = (
            await session.execute(
                text(
                    f"""
                    SELECT * FROM (
                        SELECT m.started_at, m.ended_at, m.caller, m.label, m.task, m.model,
                               m.subject, m.ref, m.purpose, m.status, m.input_tokens,
                               m.cached_tokens, m.prompt_ms, m.cache_trace,
                               {_STREAM_KEY} AS stream
                        FROM app.model_calls m
                        LEFT JOIN app.growbot_personas p ON p.id = m.persona_id
                        WHERE m.ended_at >= :cut AND m.local AND m.input_tokens IS NOT NULL
                          AND (CAST(:model AS text) IS NULL OR m.model = :model)
                          AND (CAST(:ref AS text) IS NULL OR m.ref = :ref)
                        ORDER BY m.started_at DESC
                        LIMIT :limit
                    ) newest ORDER BY started_at
                    """  # noqa: S608 - fixed SQL fragments, every value is bound
                ),
                params,
            )
        ).all()
    streams: dict[str, dict[str, Any]] = {}
    by_reason: dict[str, dict[str, int]] = {}
    for r in rows:
        fresh = max(0, (r.input_tokens or 0) - (r.cached_tokens or 0))
        verdict = r.cache_trace if isinstance(r.cache_trace, dict) else None
        reason = (
            "unreported"
            if verdict is None
            else str(
                verdict.get("cache_miss_reason") or ("hit" if verdict.get("cache_hit") else "miss")
            )
        )
        total = by_reason.setdefault(reason, {"calls": 0, "fresh_tokens": 0})
        total["calls"] += 1
        total["fresh_tokens"] += fresh
        stream = streams.setdefault(
            r.stream,
            {
                "stream": r.stream,
                "ref": r.ref,
                "caller": r.caller,
                "label": r.label,
                "subject": "",
                "fresh_tokens": 0,
                "calls": [],
            },
        )
        if r.subject:
            stream["subject"] = r.subject
        stream["fresh_tokens"] += fresh
        stream["calls"].append(
            {
                "started_ms": _ms(r.started_at),
                "ended_ms": _ms(r.ended_at),
                "task": r.task,
                "model": r.model,
                "purpose": r.purpose,
                "status": r.status,
                "input_tokens": r.input_tokens,
                "cached_tokens": r.cached_tokens,
                "fresh_tokens": fresh,
                "prompt_ms": r.prompt_ms,
                "cache": verdict,
            }
        )
    return {
        "calls": len(rows),
        "truncated": len(rows) >= limit,
        "fresh_tokens": sum(t["fresh_tokens"] for t in by_reason.values()),
        "by_reason": by_reason,
        "streams": sorted(streams.values(), key=lambda s: -s["fresh_tokens"]),
    }
