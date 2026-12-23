"""jerv light's reply fields: the time, a sum and a reminder, worked out by the box.

docs/plans/WATCH_APP_PLAN.md "Why not just full jerv": a spoken answer wants its first word in
about two seconds, and a tool call costs a second model call. So jerv light asks for these
three in the reply itself, as a tag where the words would go, and the box fills each one in
before the reply is filed or spoken:

    [[time]]                      the box's clock in the owner's zone: "6:42 PM"
    [[calc: 17*23]]               the `calculate` tool's own grammar (agent/mathtools.py): "391"
    [[remind: 18:00 | call Mum]]  a reminder, through the `reminder` tool's own set: "at 6 PM"

"It's [[time]]." is spoken "It's 6:42 PM." A tag that can't be filled in (a sum the grammar
refuses, a reminder a limit refuses) takes its whole sentence with it, and the box says why in
one of its own. A reminder's time is a clock time or an ISO date-time, as the tool takes, or
"in 20 min"; jerv light never names the hour, so a wrong clock in the model can't set one.

WHOSE WORDS. The model picks only when and the line the phone shows. The reminder's `prompt`,
what its turn acts on when it goes off, is the owner's own words as the watch heard them
(`owner_words`), never model text, and that turn runs with no tools (`agent/reminder_turns.py`).
Every guard of the tool holds, because this calls the tool's own `set_reminder`.

Why tags and not structured output: the turn is the /chat loop streaming prose, which has no
schema mode, and a tag costs the model a few tokens in the one call it makes anyway.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Final

from jbrain.agent.mathtools import EVAL_TIMEOUT_SECONDS, MathError, evaluate
from jbrain.agent.remindertools import MAX_LINE_CHARS, Reminder, zone_for

TAG: Final = re.compile(r"\[\[\s*([A-Za-z]+)\s*(?::([^\[\]]*))?\]\]")
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+")
_HELD: Final = re.compile(r"\x00(\d+)\x00")
_IN: Final = re.compile(
    r"^in\s+((?:\d+(?:\.\d+)?\s*(?:h|hrs?|hours?|m|mins?|minutes?)\s*(?:and\s+)?)+)$",
    re.IGNORECASE,
)
_PART: Final = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m)", re.IGNORECASE)
#: One reply sets at most this many: "at 6 and at 7" is a person; ten is a page talking.
MAX_REMINDERS: Final = 2
#: A reply carries at most this many tags; the rest are dropped with their sentences.
MAX_FIELDS: Final = 6
#: Digits a spoken result keeps. The exact form is still `calculate`'s, rounded only to say.
SPOKEN_DIGITS: Final = 6
#: The longest exact result said as it is; past it the rounded decimal is said.
_SAY_EXACT_CHARS: Final = 16

COULD_NOT_SUM: Final = "I couldn't work that sum out."
NO_REMINDERS: Final = "I can't set a reminder from here."
TOO_MANY: Final = f"I can set {MAX_REMINDERS} reminders at a time."


@dataclass(frozen=True)
class SetReminder:
    """A reminder a reply set, for the watch's chip (`panel_stream` REMINDER)."""

    id: str
    fire_at: datetime
    message: str
    #: "6:00 PM · call Mum", in the owner's zone: what the chip reads.
    chip: str


@dataclass
class Filled:
    text: str
    reminders: list[SetReminder] = field(default_factory=list)
    #: How many tags the reply carried, and which of them failed, for the turn's log line.
    tags: int = 0
    failed: list[str] = field(default_factory=list)


#: Sets one reminder in the turn's chat: the tool's arguments in, the reminder or why not out.
Setter = Callable[[dict], Awaitable[Reminder | str]]


def has_tags(text: str) -> bool:
    return TAG.search(text) is not None


def clock(at: datetime, *, spoken: bool) -> str:
    """ "6 PM" to say and "6:00 PM" to read; "6:42 PM" either way."""
    hour = at.hour % 12 or 12
    meridiem = "AM" if at.hour < 12 else "PM"
    if spoken and at.minute == 0:
        return f"{hour} {meridiem}"
    return f"{hour}:{at.minute:02d} {meridiem}"


def when_words(fire_at: datetime, tz: str | None, now: datetime) -> str:
    """Where a reminder goes, as it is said after "I'll remind you": "at 6 PM", "tomorrow at
    7 AM", "on Thursday at 9 AM", "on 14 January at 9 AM"."""
    zone = zone_for(tz)
    at, today = fire_at.astimezone(zone), now.astimezone(zone).date()
    days = (at.date() - today).days
    hour = clock(at, spoken=True)
    if days == 0:
        return f"at {hour}"
    if days == 1:
        return f"tomorrow at {hour}"
    if days < 7:
        return f"on {at:%A} at {hour}"
    return f"on {at.day} {at:%B} at {hour}"


def chip(fire_at: datetime, message: str, tz: str | None, now: datetime) -> str:
    zone = zone_for(tz)
    at = fire_at.astimezone(zone)
    day = "" if at.date() == now.astimezone(zone).date() else f"{at:%a} "
    return f"{day}{clock(at, spoken=False)} · {message}"


def when_arguments(raw: str) -> dict[str, object]:
    """The tool's `in_minutes` for "in 20 min" or "in 1 h 30 min", else its `at`, which
    reads a clock time or an ISO date-time and refuses anything else in words."""
    raw = " ".join(raw.split())
    if m := _IN.match(raw):
        minutes = 0.0
        for amount, unit in _PART.findall(m.group(1)):
            minutes += float(amount) * (60 if unit.lower() == "h" else 1)
        return {"in_minutes": minutes}
    return {"at": raw}


async def _sum(expression: str) -> str | None:
    try:
        rendered = await asyncio.wait_for(
            asyncio.to_thread(evaluate, expression, digits=SPOKEN_DIGITS), EVAL_TIMEOUT_SECONDS
        )
    except (MathError, TimeoutError):
        return None
    exact = rendered.exact
    if re.fullmatch(r"-?\d+", exact) and len(exact) <= _SAY_EXACT_CHARS:
        return f"{int(exact):,}"
    return rendered.decimal or (exact if len(exact) <= _SAY_EXACT_CHARS else None)


def _first_sentence(why: str) -> str:
    first = _SENTENCE.split(why.strip(), maxsplit=1)[0].strip()
    return first if first.endswith((".", "!", "?")) else f"{first}."


async def fill(
    text: str,
    *,
    tz: str | None,
    set_reminder: Setter | None,
    owner_words: str = "",
    now: datetime | None = None,
) -> Filled:
    """`text` with every tag filled in, and the reminders it set. `set_reminder` None (a
    turn the owner did not speak) refuses every reminder tag. Never raises for a tag."""
    if not has_tags(text):
        return Filled(text)
    now = now or datetime.now(UTC)
    zone = zone_for(tz)
    out = Filled(text="")
    prompt = " ".join(owner_words.split())[:MAX_LINE_CHARS]
    tags, sentences = _sentences(text)
    kept: list[str] = []
    for sentence in sentences:
        failure: str | None = None
        pieces: list[str] = []
        last = 0
        for m in _HELD.finditer(sentence):
            out.tags += 1
            tag = tags[int(m.group(1))]
            kind, arg = tag.group(1).lower(), (tag.group(2) or "").strip()
            value: str | None = None
            if out.tags > MAX_FIELDS:
                failure = failure or ""
            elif kind == "time":
                value = clock(now.astimezone(zone), spoken=True)
            elif kind == "calc":
                value = await _sum(arg)
                if value is None:
                    failure = failure or COULD_NOT_SUM
            elif kind == "remind":
                value, why = await _remind(arg, out, set_reminder, prompt, tz, now)
                if value is None:
                    failure = failure or why
            else:
                failure = failure or ""
            if value is None:
                out.failed.append(kind)
            pieces.append(sentence[last : m.start()] + (value or ""))
            last = m.end()
        if failure is not None:
            if failure:
                kept.append(failure)
            continue
        pieces.append(sentence[last:])
        kept.append("".join(pieces))
    out.text = re.sub(r"[ \t]{2,}", " ", " ".join(s for s in kept if s.strip())).strip()
    return out


async def _remind(
    arg: str,
    out: Filled,
    set_reminder: Setter | None,
    prompt: str,
    tz: str | None,
    now: datetime,
) -> tuple[str | None, str]:
    if set_reminder is None or not prompt:
        return None, NO_REMINDERS
    if len(out.reminders) >= MAX_REMINDERS:
        return None, TOO_MANY
    when, _, message = arg.partition("|")
    message = " ".join(message.split())
    if not when.strip() or not message:
        return None, "I didn't catch when to remind you."
    made = await set_reminder(
        {"action": "set", "message": message, "prompt": prompt, **when_arguments(when)}
    )
    if isinstance(made, str):
        return None, f"I couldn't set that reminder. {_first_sentence(made)}"
    out.reminders.append(
        SetReminder(
            id=made.id,
            fire_at=made.fire_at,
            message=made.message,
            chip=chip(made.fire_at, made.message, tz, now),
        )
    )
    return when_words(made.fire_at, tz, now), ""


def _sentences(text: str) -> tuple[list[re.Match[str]], list[str]]:
    """The reply's sentences with each tag held as a mark, so a full stop inside one ("call
    Dr. Lee") never splits it across two sentences."""
    text = text.replace("\x00", "")
    tags = list(TAG.finditer(text))
    marks = iter(range(len(tags)))
    held = TAG.sub(lambda _m: f"\x00{next(marks)}\x00", text)
    return tags, _SENTENCE.split(held.strip())


def strip_tags(text: str) -> str:
    """A reply whose tags must not act (a reminder's own turn): each one's sentence goes."""
    if not has_tags(text):
        return text
    _tags, sentences = _sentences(text)
    return " ".join(s for s in sentences if not _HELD.search(s)).strip()
