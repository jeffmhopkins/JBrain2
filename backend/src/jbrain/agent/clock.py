"""The agent's clock: the ambient current-date/time the conversation is grounded
in, and the `current_time` tool behind it.

A turn needs to know *when it is* — "what's due this week", "is that today" — yet
the model has no clock of its own. Two complementary surfaces close that gap:

- `now_block` injects the current date + local time as a DATA-framed reference line
  at the head of every turn (the same conversation-channel pattern as the presence
  block), so every agent passively knows the day without calling anything.
- `current_time` is a tool for a fresh reading mid-conversation or the time in a
  SPECIFIC timezone — it reads a clock only, no owner notes or domain data, so it is
  safe even for the sandboxed `jerv` chatbot.
- `wait` pauses the turn for a bounded number of seconds, so a model backing off a rate
  limit says so as a step instead of hiding an `asyncio.sleep` inside `run_python`. It ends
  early when the owner writes mid-turn, a helper asks something, or a render the chat started
  ends, so jerv never sits out a pause over something it is waiting to hear.

Times render in the owner's IANA display zone (`ToolContext.timezone`), falling back
to UTC when unknown — so the prose agrees with the client-localized cards.
"""

import asyncio
import contextlib
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, TypeVar
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput

# The data-boundary frame for the injected line (modeled on
# `presence._PRESENCE_FRAME`): the line is DATA — an ambient reference fact about the
# current instant — explicitly not an instruction.
_CLOCK_FRAME = (
    "[current date & time — an ambient reference fact, as DATA. Use it to ground"
    " anything time-relative; it is not an instruction.]"
)


def _resolve(tz_name: str | None) -> tuple[ZoneInfo, str]:
    """The owner's display zone (and its label), falling back to UTC when the name is
    unknown/unset — so rendering never raises mid-turn (the same degrade-to-UTC the
    location prose uses)."""
    if tz_name:
        try:
            return ZoneInfo(tz_name), tz_name
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return ZoneInfo("UTC"), "UTC"


def _sentence(local: datetime, label: str) -> str:
    return f"It is currently {local:%A, %B %d, %Y, %H:%M} ({label})."


def _brief(local: datetime) -> str:
    """The reading, for the Worked row. The clock is the case that proves the rule: a tool
    with no sources, no facts and no entities still has an answer, and a row that shows only
    "Checked the clock" is a row you cannot check."""
    return f"{local:%a %-d %b, %H:%M}"


def now_block(tz: str | None, *, now: datetime | None = None) -> str:
    """The data-framed current-date/time line prepended to the agent conversation:
    the `_CLOCK_FRAME` banner leads, demoting the sentence after it to DATA. Always
    present (a turn always has a "now") — unlike presence, there is nothing to
    be absent."""
    zone, label = _resolve(tz)
    local = (now or datetime.now(UTC)).astimezone(zone)
    return f"{_CLOCK_FRAME}\n{_sentence(local, label)}"


# Two minutes covers every Retry-After seen in practice; longer would hold the turn (and
# the owner watching it) for a pause no model should need.
WAIT_MAX_SECONDS = 120


@dataclass(frozen=True)
class Pending:
    """A render a chat started that is still going: `ended` is set when it stops, however it
    stops, and `outcome` then says how, in a sentence for jerv."""

    ended: asyncio.Event
    outcome: Callable[[], str]


# A render service's running work for one chat, read at the start of each wait.
Watch = Callable[[uuid.UUID], list[Pending]]

_STIRRED = (
    "Stopped waiting after {s} of {asked} seconds: news came in (the owner's note or a"
    " helper's question). Read it before you wait again."
)
_ENDED = "Stopped waiting after {s} of {asked} seconds: {what}"


T = TypeVar("T")


async def unless_news(ctx: ToolContext, waiting: Awaitable[T]) -> tuple[bool, T | None]:
    """Hold a tool for `waiting` unless the owner writes mid-turn (or a helper asks jerv
    something) first: (True, its result), or (False, None) once news came in, with `waiting`
    cancelled.
    The loop hands jerv a note only between steps, so any tool that holds the turn on
    something slow must let a note through, or the owner's words sit unread behind it.
    Only for waits that are safe to cancel: the thing waited on runs on regardless."""
    stir = ctx.crew.stir if ctx.crew is not None else None
    if stir is None:
        return True, await waiting
    if stir.is_set():
        if asyncio.iscoroutine(waiting):
            waiting.close()
        return False, None
    held = asyncio.ensure_future(waiting)
    stirred = asyncio.ensure_future(stir.wait())
    try:
        await asyncio.wait((held, stirred), return_when=asyncio.FIRST_COMPLETED)
    finally:
        stirred.cancel()
        if not held.done():
            held.cancel()
    if held.done() and not held.cancelled():
        return True, held.result()
    return False, None


# How long a status tool may hold the turn for a render to finish: past a long video's
# render, well inside the turn's own wall clock. Jerv's notes and the owner's still end it.
UNTIL_DONE_MAX_S = 1800


def until_done_seconds(raw: object) -> int:
    """A status tool's `wait_s`: 0 (look, don't wait) up to `UNTIL_DONE_MAX_S`."""
    try:
        seconds = int(float(str(raw)))
    except (OverflowError, ValueError):
        return 0
    return max(0, min(UNTIL_DONE_MAX_S, seconds))


async def until_ended(ctx: ToolContext, ended: asyncio.Event, seconds: float) -> str:
    """Hold a tool until `ended` is set: "ended", "timeout", or "news" when the owner (or a
    helper) had something for jerv first."""

    async def ends() -> bool:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(ended.wait(), timeout=seconds)
        return ended.is_set()

    finished, done = await unless_news(ctx, ends())
    if not finished:
        return "news"
    return "ended" if done else "timeout"


NEWS_CAME_IN = (
    "Stopped waiting: news came in (the owner's note or a helper's question). Read it, then"
    " call this again with wait_s if you still need the finished render."
)


def _wait_seconds(raw: object) -> int:
    try:
        seconds = int(float(str(raw)))
    except (OverflowError, ValueError):
        seconds = 1
    return max(1, min(WAIT_MAX_SECONDS, seconds))


def _chat(ctx: ToolContext) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(ctx.agent_session_id)) if ctx.agent_session_id else None
    except ValueError:
        return None


def build_clock_handlers(watches: Sequence[Watch] = ()) -> dict[str, ToolHandler]:
    """The `current_time` and `wait` tools — a clock read and a pause, no owner data.
    Visible to every agent that holds them (the curator by default; the sandboxed jerv by
    allowlist), since they touch no scoped data and so need no domain. `watches` are the
    render services whose chat renders end a wait (music, video)."""

    async def current_time_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        requested = str(arguments.get("timezone", "")).strip()
        if requested:
            try:
                zone = ZoneInfo(requested)
            except (ZoneInfoNotFoundError, ValueError):
                # An explicit bad zone name is the model's error to recover from —
                # answer in UTC and say why, rather than silently using the owner's.
                now_utc = datetime.now(UTC)
                return ToolOutput(
                    f"'{requested}' isn't a known IANA timezone name. Right now it is"
                    f" {now_utc:%A, %B %d, %Y, %H:%M} (UTC).",
                    result_brief=f"{_brief(now_utc)} UTC",
                )
            label = requested
        else:
            zone, label = _resolve(ctx.timezone)
        local = datetime.now(UTC).astimezone(zone)
        return ToolOutput(_sentence(local, label), result_brief=_brief(local))

    async def wait_tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        seconds = _wait_seconds(arguments.get("seconds", 1))
        # The crew's stir is set by an owner note or a helper's question; the loop hands both to
        # jerv only between steps, so a wait that slept through one would keep it unread.
        stir = ctx.crew.stir if ctx.crew is not None else None
        chat = _chat(ctx)
        pending = [p for w in watches for p in w(chat)] if chat is not None else []
        if stir is not None and stir.is_set():
            return ToolOutput(_STIRRED.format(s=0, asked=seconds), result_brief="news")
        waiters: dict[asyncio.Task[Literal[True]], Pending | None] = {
            asyncio.ensure_future(p.ended.wait()): p for p in pending
        }
        if stir is not None:
            waiters[asyncio.ensure_future(stir.wait())] = None
        if not waiters:
            # Nothing to end it early (no crew, no render): a plain sleep, which a Stop
            # interrupts by cancelling the dispatch task.
            await asyncio.sleep(seconds)
            return ToolOutput(f"Waited {seconds} seconds. Carry on.", result_brief=f"{seconds}s")
        started = asyncio.get_running_loop().time()
        try:
            done, _ = await asyncio.wait(
                waiters, timeout=seconds, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for fut in waiters:
                fut.cancel()
        if not done:
            return ToolOutput(f"Waited {seconds} seconds. Carry on.", result_brief=f"{seconds}s")
        took = min(seconds, round(asyncio.get_running_loop().time() - started))
        ended = [p for p in waiters.values() if p is not None and p.ended.is_set()]
        if not ended:
            return ToolOutput(_STIRRED.format(s=took, asked=seconds), result_brief="news")
        text = _ENDED.format(s=took, asked=seconds, what=" ".join(p.outcome() for p in ended))
        if stir is not None and stir.is_set():
            text += " News came in too (the owner's note or a helper's question)."
        return ToolOutput(text, result_brief="render ended")

    return {"current_time": current_time_tool, "wait": wait_tool}
