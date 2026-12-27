"""jerv light's reply fields: the time, a sum and a reminder, worked out by the box.

docs/plans/WATCH_APP_PLAN.md "Why not just full jerv": a spoken answer wants its first word in
about two seconds, and a tool call costs a second model call. So jerv light asks for these
three in the reply itself, as a tag where the words would go, and the box fills each one in
before the reply is filed or spoken:

    [[time]]                      the box's clock in the owner's zone: "6:42 PM"
    [[calc: 17*23]]               the `calculate` tool's own grammar (agent/mathtools.py): "391"
    [[remind: 18:00 | call Mum]]  a reminder, through the `reminder` tool's own set: "at 6 PM"
    [[days: 1980-03-19]]          whole days from a date to today in the owner's zone: "17,081"

"It's [[time]]." is spoken "It's 6:42 PM." A tag that can't be filled in (a sum the grammar
refuses, a reminder a limit refuses) takes its whole sentence with it, and the box says why in
one of its own; a reminder set in that sentence is still said. A sentence still holding `[[` or
`]]` once every tag is filled (a tag nested, unclosed or missing its colon) is dropped, so a
half-tag is never filed or read out, and a reply left with nothing says `NOTHING_LEFT`.

A reminder's time is what the tool takes (a clock time, an ISO date-time) or a few spoken
forms the box turns into one: "in 20 min", "in half an hour", "tomorrow 9:00". The model
writes the time it was asked for ("18:00"), but never today's date or the clock now: the
day is worked out here from the box's clock, so a wrong guess of the date can't move one.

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
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Final

import structlog

from jbrain.agent.mathtools import EVAL_TIMEOUT_SECONDS, MathError, evaluate
from jbrain.agent.remindertools import MAX_LINE_CHARS, Reminder, clock_time, zone_for

log = structlog.get_logger()

TAG: Final = re.compile(r"\[\[\s*([A-Za-z]+)\s*(?::([^\[\]]*))?\]\]")
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+")
_HELD: Final = re.compile(r"\x00(\d+)\x00")
_IN: Final = re.compile(
    r"^in\s+((?:\d+(?:\.\d+)?\s*(?:h|hrs?|hours?|m|mins?|minutes?)\s*(?:and\s+)?)+)$",
    re.IGNORECASE,
)
_PART: Final = re.compile(r"(\d+(?:\.\d+)?)\s*(h|m)", re.IGNORECASE)
_DAY: Final = re.compile(r"^(today|tomorrow)\s+(?:at\s+)?(.+)$", re.IGNORECASE)
#: Spoken spans said as numbers, longest first so "an hour and a half" isn't read as "an hour".
_SPOKEN_SPANS: Final = (
    (re.compile(r"\ban hour and a half\b", re.IGNORECASE), "90 min"),
    (re.compile(r"\bhalf an hour\b", re.IGNORECASE), "30 min"),
    (re.compile(r"\ban hour\b", re.IGNORECASE), "1 h"),
    (re.compile(r"\ba minute\b", re.IGNORECASE), "1 min"),
)
#: One reply sets at most this many: "at 6 and at 7" is a person; ten is a page talking.
MAX_REMINDERS: Final = 2
#: A reply carries at most this many tags; the rest are dropped with their sentences.
MAX_FIELDS: Final = 6
#: Digits a spoken result keeps. The exact form is still `calculate`'s, rounded only to say.
SPOKEN_DIGITS: Final = 6
#: Past this in size a result is said "about 1.18 times 10 to the 21": a longer string of
#: digits is more than a listener can hold, and a rounded one read out in full sounds exact.
_SAY_ABOUT: Final = Decimal(10**7)
# A whole number reads out exactly up to the trillions; past that the digits are noise.
_SAY_WHOLE: Final = Decimal(10**15)
#: Below this a non-zero result is said the same way, not as a run of spoken zeros.
_SAY_TINY: Final = Decimal("0.001")

COULD_NOT_SUM: Final = "I couldn't work that sum out."
NOTHING_LEFT: Final = "Sorry, I couldn't put that answer together."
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


@dataclass(frozen=True)
class FieldStep:
    """One tag as the chat shows it: a step named for the tool it stands in for, so a reminder
    the reply set reads "Set a reminder" in the Watch chat (owner, 2026-12-24: "make sure tools
    are appropriately shown"), though the model called no tool."""

    name: str
    args: dict[str, str]
    ok: bool
    summary: str


@dataclass
class Filled:
    text: str
    reminders: list[SetReminder] = field(default_factory=list)
    steps: list[FieldStep] = field(default_factory=list)
    #: How many tags the reply carried, and which of them failed, for the turn's log line.
    tags: int = 0
    failed: list[str] = field(default_factory=list)


#: Sets one reminder in the turn's chat: the tool's arguments in, the reminder or why not out.
Setter = Callable[[dict], Awaitable[Reminder | str]]


def has_tags(text: str) -> bool:
    """Any tag, or what is left of one: a half-tag needs the same pass a whole one does."""
    return "[[" in text or "]]" in text


def _half_tag(sentence: str) -> bool:
    return "[[" in sentence or "]]" in sentence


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


def when_arguments(raw: str, *, tz: str | None, now: datetime) -> dict[str, object]:
    """The tool's `in_minutes` for "in 20 min", "in 1 h 30 min" or "in half an hour", an ISO
    `at` for "tomorrow 9:00" or "today 5pm" (the day from the box's clock in the owner's
    zone), else `at` as written, which the tool reads as a clock time or an ISO date-time and
    refuses anything else in words."""
    raw = " ".join(raw.split())
    if (day := _DAY.match(raw)) and (at := clock_time(day.group(2))) is not None:
        date = now.astimezone(zone_for(tz)).date()
        if day.group(1).lower() == "tomorrow":
            date += timedelta(days=1)
        return {"at": datetime.combine(date, at).isoformat(timespec="minutes")}
    spans = raw
    for spoken, said in _SPOKEN_SPANS:
        spans = spoken.sub(said, spans)
    if m := _IN.match(spans):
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
    if re.fullmatch(r"-?\d+", exact):
        whole = Decimal(exact)
        return f"{int(exact):,}" if abs(whole) < _SAY_WHOLE else _about(whole)
    # `calculate` gives no decimal for a result that isn't real: sqrt(-4) is 2*I, no answer
    # to read out to someone who asked for a number.
    if rendered.decimal is None:
        return None
    value = Decimal(rendered.decimal)
    if value and not _SAY_TINY <= abs(value) < _SAY_ABOUT:
        return _about(value)
    return rendered.decimal


def _days(arg: str, today: date) -> str | None:
    """Whole days from the first date to the second ("1980-03-19 | 2026-12-24"), or to today
    when there is one: the date span the watch kept working out by hand (2026-12-24), which
    `calculate` cannot do because it knows no calendar."""
    first, _, second = arg.partition("|")
    try:
        start = date.fromisoformat(first.strip())
        end = date.fromisoformat(second.strip()) if second.strip() else today
    except ValueError:
        return None
    return f"{abs((end - start).days):,}"


def _about(value: Decimal) -> str:
    """ "about 1.18 times 10 to the 21": words Kokoro says as they are written, where
    "1.18e+21" has no spoken form at all."""
    mantissa, power = f"{value:.2e}".split("e")
    mantissa = mantissa.rstrip("0").rstrip(".")
    exponent = int(power)
    said = f"minus {-exponent}" if exponent < 0 else str(exponent)
    sign = "minus " if mantissa.startswith("-") else ""
    return f"about {sign}{mantissa.lstrip('-')} times 10 to the {said}"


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
        # The reminders this sentence set, said even when another of its tags fails: one
        # that is set but never mentioned would go off as a surprise.
        reminded: list[str] = []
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
                out.steps.append(FieldStep("current_time", {}, True, value))
            elif kind == "calc":
                value = await _sum(arg)
                if value is None:
                    failure = failure or COULD_NOT_SUM
                out.steps.append(
                    FieldStep(
                        "calculate", {"expression": arg}, value is not None, value or COULD_NOT_SUM
                    )
                )
            elif kind == "days":
                value = _days(arg, now.astimezone(zone).date())
                if value is None:
                    failure = failure or COULD_NOT_SUM
                out.steps.append(
                    FieldStep(
                        "calculate",
                        {"expression": f"days: {arg}"},
                        value is not None,
                        value or COULD_NOT_SUM,
                    )
                )
            elif kind == "remind":
                value, why = await _remind(arg, out, set_reminder, prompt, tz, now)
                if value is None:
                    failure = failure or why
                else:
                    reminded.append(value)
                when, _, message = arg.partition("|")
                out.steps.append(
                    FieldStep(
                        "reminder",
                        {
                            "action": "set",
                            "message": " ".join(message.split()),
                            "when": when.strip(),
                        },
                        value is not None,
                        out.reminders[-1].chip if value is not None else why,
                    )
                )
            else:
                failure = failure or ""
            if value is None:
                out.failed.append(kind)
            pieces.append(sentence[last : m.start()] + (value or ""))
            last = m.end()
        if failure is not None:
            if reminded:
                kept.append(f"I'll remind you {' and '.join(reminded)}.")
            if failure:
                kept.append(failure)
            continue
        pieces.append(sentence[last:])
        said = "".join(pieces)
        if _half_tag(said):
            out.failed.append("malformed")
            log.warning("agent.reply_fields_malformed", sentence=said[:200])
            if reminded:
                kept.append(f"I'll remind you {' and '.join(reminded)}.")
            continue
        kept.append(said)
    out.text = re.sub(r"[ \t]{2,}", " ", " ".join(s for s in kept if s.strip())).strip()
    if not out.text and text.strip():
        out.text = NOTHING_LEFT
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
        {
            "action": "set",
            "message": message,
            "prompt": prompt,
            **when_arguments(when, tz=tz, now=now),
        }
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
    return " ".join(s for s in sentences if not _HELD.search(s) and not _half_tag(s)).strip()
