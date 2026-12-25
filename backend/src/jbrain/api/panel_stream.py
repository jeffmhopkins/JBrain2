"""The desk panel's turn as a stream: JT2 (firmware-c6 0.0.12).

JT1 (`endpoint.jerv_frame`) is one frame at the end of the turn: what was heard, the answer
condensed to 240 bytes, the speech. A tool-using turn can run for minutes, and for all of them
the panel could say only "Transcribing…" — then, at 100 s, "the answer will be in the app"
(owner, 2026-10-12: "I want better updates for tool use … to come through the panel and not to
have it direct me to my app"). JT2 is the same turn sent as it happens.

THE FORMAT. `JT2`, then records until the body ends. Every record is

    type: u8 | length: u16 little-endian | payload: `length` bytes

    0x01 HEARD   UTF-8: what the box heard, as soon as Whisper has it
    0x02 STATUS  UTF-8, at most STATUS_BYTES: what the agent is doing now ("Searching the web…")
    0x03 ALIVE   empty: nothing new, the turn is still going — at least every ALIVE_S
    0x04 ANSWER  flags: u8 (bit 0 speech follows, bit 1 text was cut to fit, bit 2 more: the
                 answer is still being written, and a later ANSWER replaces these words) | UTF-8
    0x05 PCM     16 kHz mono s16le speech, at most PCM_RECORD bytes, an even count
    0x06 END     code: u8 (0 answered, 1 nothing heard, 2 failed) | UTF-8 why
    0x07 STEP_START  index: u8 | UTF-8, at most STEP_BYTES: a tool the agent started
                     ("web_search · tide Port St John"); the same index again relabels it
    0x08 STEP_DONE   index: u8 | ok: u8 (1 succeeded, 0 failed)
    0x09 SPOKEN  from: u16 | to: u16 | bytes: u32, little-endian: the PCM records that follow
                 (`bytes` of them) speak the text from `from` to `to` thousandths of the way
                 through — what the panel's Listen ring fills by (0.0.21)
    0x0A IDS     asked: u64 | answer: u64, little-endian: the `seq` of the question and of the
                 answer this turn filed, once it has — what the panel names them by to Listen
                 and to Load earlier (0.0.21)
    0x0B REMINDER  at: u64 little-endian unix seconds | UTF-8, at most STEP_BYTES: a reminder
                 the turn set, as its chip reads in the owner's zone ("6:00 PM · call Mum");
                 the watch's turns only (`api/watch_talk.py`), before the ANSWER

THE STEPS (firmware-c6 0.0.14, asked for with `steps=1`). Owner, 2026-10-12: "if Jerv is using
tools we should be able to see that too … you could say using xtool or whatever the tool
shorthand is". One STATUS line that "Thinking…" overwrote the moment a tool ended could not show
that, so each tool is its own record pair and the panel keeps the list; STATUS carries only the
phase between them (THINKING, WRITING). A panel that does not ask keeps the 0.0.12 status lines.

A reader skips a type it does not know (its length says how far) and may refuse a record longer
than MAX_RECORD. A stream that ends without END was cut off. The panel asks for JT2 with
`jt=2`; a panel that does not keeps JT1, and the twins' pets are never offered either.

SPEECH WHILE IT IS STILL BEING WRITTEN (firmware-c6 0.0.28, asked for with `early=1`; owner,
2026-12-25: the desk panel's replies should be as quick as GrowBot's, which starts its first
sentence while Dave is still writing, `GROWBOT_PLAN.md` "He speaks while he is still writing").
Each sentence goes to the voice as soon as it is written, and the first ANSWER, flagged MORE,
goes out with the first sentence's speech: the words said so far, which every later piece's
ANSWER (MORE again) grows. The turn's last ANSWER has no MORE and is the whole answer, as a
panel that does not ask has always had it, followed by IDS and the speech still owed. A turn
that finishes before its first sentence is voiced is sent exactly as without `early`. A panel
before 0.0.28 takes only the first ANSWER and no PCM before it, which is why it must ask. On a
route whose tool-round text is thinking taken back at the round's end (gpt-oss), the box answers
as without `early` (`panel_agent.narration_is_answer`): by then it would have been read aloud. A
piece the voice fails ends speaking early; it and the rest are the speech owed after the turn.

THE SPEECH IS THE WHOLE ANSWER, sentence by sentence (owner, 2026-10-12: "longer replies have a
way to read longer than 30 seconds"): each group of sentences is synthesized while the one
before it is sent, and sent as PCM records as soon as it is ready. The panel plays from a 16 KB
ring and reads no faster than its speaker drains it, so the box is paced by TCP, never holds
more than two groups of audio, and stops synthesizing the moment the panel goes away. Capped at
SPEECH_CAP_S of audio. The text on the panel is the whole answer up to TEXT_BYTES.

NOTHING HERE OWNS THE TURN. The agent turn is the PWA's detached `/chat` task; this only follows
its live frames. A panel that disconnects — BOOT, a stop, a dropped radio — cancels this
generator and nothing else: the turn finishes into the thread as it would have.
"""

from __future__ import annotations

import asyncio
import bisect
import contextlib
import json
import re
import struct
import time
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import structlog

from jbrain.api import panel_agent
from jbrain.api.panel_labels import ING, STEP_LABELS
from jbrain.plaintext import speakable

log = structlog.get_logger()

MAGIC = b"JT2"
HEARD, STATUS, ALIVE, ANSWER, PCM, END = 0x01, 0x02, 0x03, 0x04, 0x05, 0x06
STEP_START, STEP_DONE = 0x07, 0x08
SPOKEN, IDS = 0x09, 0x0A
REMINDER = 0x0B
ANSWER_SPEECH, ANSWER_CUT, ANSWER_MORE = 0x01, 0x02, 0x04
END_OK, END_NOTHING, END_FAILED = 0, 1, 2

#: The largest record either side sends. The panel refuses anything longer.
MAX_RECORD = 4096
#: 128 ms of speech: small enough that the panel's 16 KB ring always has room for a whole one.
PCM_RECORD = 4096
#: The status line under the transcript is one line on the panel.
STATUS_BYTES = 60
#: A step's label: one line on the panel (firmware `TK_STEP_LABEL`).
STEP_BYTES = 60
#: Indices are a u8; a turn with more tools than this reuses the last one rather than wrapping
#: onto a step the panel already shows as finished.
STEP_MAX = 255
#: The panel keeps the newest agent answer up to this many bytes (firmware `MSG_LONG_TEXT`).
TEXT_BYTES = 1000
#: Something every this many seconds, so neither side's idle timeout fires (the panel's is 45 s).
ALIVE_S = 8.0
#: Five minutes of audio, the most one answer is read aloud for.
SPEECH_CAP_S = 300
PANEL_RATE = 16000
#: The first group is one sentence, so the voice starts quickly; later groups are longer, so
#: there are fewer seams between them. One synthesis call speaks at most 600 characters
#: (`endpoint._panel_speech`), so no group is longer than that.
GROUP_CHARS = 400
SENTENCE_CHARS = 500

#: Where a sentence may end: its stop (and a closing quote or bracket), then a space, or a line's
#: end, which `speakable` makes a sentence of.
_STOP = re.compile(r"[.!?…]+[\"'”’)\]*_]*(?=\s)|\n")
#: A stop that ends no sentence: a title before the rest of a name ("Dr. Ruiz", "St. Augustine").
#: Cutting there puts a seam, and a pause, in the middle of a name. A stop before a lowercase
#: word ("e.g. this", "approx. ten") ends none either.
_NOT_AN_END = re.compile(
    r"(?:^|[^\w])(?:mr|mrs|ms|dr|st|jr|sr|mt|ft|prof|gen|rev)\.$", re.IGNORECASE
)
_LOWER_NEXT = re.compile(r"\s+[a-z]")
#: A first breath may end at a comma, semicolon or colon with this many words before it, and two
#: whole ones after (GrowBot's `gbFirstPiece`): a long opening sentence is heard from its first
#: clause instead of once all of it has been synthesized.
CLAUSE_WORDS = 4
_CLAUSE = re.compile(r"[,;:](?=\s)")
_TWO_WORDS = re.compile(r"\s+[^\s.!?…]+\s+[^\s.!?…]+\s")
_FENCE = "```"


def sentence_ends(text: str, start: int = 0) -> list[int]:
    """Where a sentence of `text` after `start` ends, as offsets just past its stop: never inside
    a code block (whose words are not said), nor after a title or before a lowercase word."""
    out: list[int] = []
    # The fences once, not a recount from the top for every stop: a reply still being written is
    # scanned again with every frame.
    fences = [m.start() for m in re.finditer(re.escape(_FENCE), text)]
    for m in _STOP.finditer(text, start):
        if bisect.bisect_left(fences, m.end() - len(_FENCE) + 1) % 2:
            continue
        if m.group() != "\n" and (
            _NOT_AN_END.search(text[max(0, m.start() - 6) : m.start() + 1])
            or _LOWER_NEXT.match(text, m.end())
        ):
            continue
        out.append(m.end())
    return out


def first_clause(text: str) -> int:
    """Where `text`'s first clause ends, just past its comma, when it starts a long sentence: 0
    when a sentence ends first or no clause is long enough."""
    for m in _CLAUSE.finditer(text):
        before = text[: m.start()]
        if sentence_ends(before + " "):
            return 0
        if len(before.split()) >= CLAUSE_WORDS and _TWO_WORDS.match(text, m.end()):
            return m.end()
    return 0


def record(kind: int, payload: bytes = b"") -> bytes:
    if len(payload) > MAX_RECORD:
        raise ValueError(f"record of {len(payload)} bytes")
    return struct.pack("<BH", kind, len(payload)) + payload


def cut_utf8(text: str, limit: int) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return raw
    return raw[:limit].decode("utf-8", "ignore").encode("utf-8")


def text_record(kind: int, text: str, limit: int = MAX_RECORD) -> bytes:
    return record(kind, cut_utf8(text, limit))


def status_record(text: str) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > STATUS_BYTES:
        room = STATUS_BYTES - len("…".encode())
        text = raw[:room].decode("utf-8", "ignore").rstrip(" :,") + "…"
    return text_record(STATUS, text, STATUS_BYTES)


def fit_line(text: str, limit: int) -> bytes:
    """`text` as one line of at most `limit` UTF-8 bytes, cut on a character with "…"."""
    text = re.sub(r"\s+", " ", text).strip()
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return raw
    room = limit - len("…".encode())
    return (raw[:room].decode("utf-8", "ignore").rstrip(" :,·") + "…").encode("utf-8")


def step_start_record(index: int, label: str) -> bytes:
    return record(STEP_START, bytes([index]) + fit_line(label, STEP_BYTES))


def step_done_record(index: int, ok: bool) -> bytes:
    return record(STEP_DONE, bytes([index, 1 if ok else 0]))


def end_record(code: int, why: str = "") -> bytes:
    return record(END, bytes([code]) + cut_utf8(why, 200))


def answer_record(text: str, *, speech: bool, cut: bool, more: bool = False) -> bytes:
    flags = (
        (ANSWER_SPEECH if speech else 0) | (ANSWER_CUT if cut else 0) | (ANSWER_MORE if more else 0)
    )
    return record(ANSWER, bytes([flags]) + cut_utf8(text, MAX_RECORD - 1))


def spoken_record(start: int, end: int, pcm_bytes: int) -> bytes:
    return record(SPOKEN, struct.pack("<HHI", start, end, pcm_bytes))


def ids_record(asked: int, answer: int) -> bytes:
    return record(IDS, struct.pack("<QQ", asked, answer))


def reminder_record(at: int, chip: str) -> bytes:
    return record(REMINDER, struct.pack("<Q", max(at, 0)) + fit_line(chip, STEP_BYTES))


def pcm_records(pcm: bytes) -> list[bytes]:
    pcm = pcm[: len(pcm) - len(pcm) % 2]
    return [record(PCM, pcm[i : i + PCM_RECORD]) for i in range(0, len(pcm), PCM_RECORD)]


def whole(heard: str, reply: str, pcm: bytes) -> bytes:
    """A turn that was already finished when the response began (the tool-less persona): the
    same records a live one ends with."""
    text, cut = panel_agent.screen_text(reply, TEXT_BYTES)
    return b"".join(
        [
            MAGIC,
            text_record(HEARD, heard),
            answer_record(text, speech=bool(pcm), cut=cut),
            *pcm_records(pcm),
            end_record(END_OK),
        ]
    )


# ---- what the agent is doing, in words --------------------------------------------------------

#: The argument that names a tool's target, shown after its label ("Searching the web: tides").
_TARGET_KEYS = ("query", "goal", "url", "place", "location", "name", "title")


def progress_label(name: str, args: dict[str, Any] | None = None) -> str:
    """The PWA's step label for `name`, in the present, with the call's target when it has one:
    `web_search` + {"query": "high tide Port St John"} -> "Searching the web: high tide Port St
    John…". Every label is at most STATUS_BYTES once sent (`status_record`)."""
    past = STEP_LABELS.get(name)
    if past is None and name.startswith("lookup_"):
        past = f"Checked {name[7:].replace('_', ' ')}"
    if past is None:
        base = "Working"
    else:
        verb, _, rest = past.partition(" ")
        base = f"{ING.get(verb, verb)} {rest}".strip()
    target = _target(args)
    return f"{base}: {target}…" if target else f"{base}…"


def step_label(name: str, args: dict[str, Any] | None = None) -> str:
    """A step as the panel lists it: the tool's own short name and the call's target, the way
    the owner put it ("using xtool or whatever the tool shorthand is") — `web_search` +
    {"query": "tide Port St John"} -> "web_search · tide Port St John"; a URL is its host."""
    target = _target(args)
    return f"{name} · {target}" if target else (name or "tool")


def _target(args: dict[str, Any] | None) -> str:
    for key in _TARGET_KEYS:
        value = (args or {}).get(key)
        if isinstance(value, str) and value.strip():
            target = value.strip()
            if key == "url":
                target = re.sub(r"^https?://(www\.)?", "", target).split("/", 1)[0]
            return re.sub(r"\s+", " ", target)
    return ""


THINKING = "Thinking…"

#: A look-up this long in, with nothing said yet, has the watch say it is still at it (owner,
#: 2026-12-24: a news fetch held the watch silent for over a minute); then again this often, a
#: few times at most. A quick answer never hears one.
FILLER_AFTER_S = 6.0
FILLER_EVERY_S = 20.0
FILLER_MAX = 3

_FILLERS: dict[str, tuple[str, ...]] = {
    "web_fetch": (
        "Still reading {target}, one moment.",
        "That page is slow to load. Still on it.",
        "Nearly there with {target}, hang on.",
    ),
    "web_search": (
        "Still searching for that, one moment.",
        "Still looking that up, hang on.",
        "Still digging, nearly there.",
    ),
}
_FILLER_ANY = (
    "Still working on that, one moment.",
    "Still at it, hang on.",
    "Nearly there, bear with me.",
)


def filler_line(tool: str, target: str, n: int) -> str:
    """The `n`th thing said while `tool` runs on: fitted to the look-up, and never the same twice
    in a row. Search-like tools (news, science, images) talk as a search does."""
    kind = (
        "web_fetch"
        if tool == "web_fetch"
        else "web_search"
        if "search" in tool or tool.startswith("news")
        else ""
    )
    lines = _FILLERS.get(kind, _FILLER_ANY)
    return lines[n % len(lines)].format(target=target or "it")


WRITING = "Writing the answer…"


@dataclass
class Progress:
    """Folds the agent's live SSE frames into status lines, saying each only when it changes."""

    said: str = ""
    tools: int = 0
    _wrote: bool = False
    _thinking_after_tool: bool = False
    lines: list[str] = field(default_factory=list)

    def feed(self, frame: bytes) -> str | None:
        event = _event(frame)
        if event is None:
            return None
        kind = event.get("type")
        line: str | None = None
        if kind == "tool_call":
            self.tools += 1
            args = event.get("arguments")
            line = progress_label(
                str(event.get("name", "")), args if isinstance(args, dict) else {}
            )
            self._thinking_after_tool = True
            self._wrote = False
        elif kind == "tool_progress" and isinstance(event.get("label"), str) and event["label"]:
            line = str(event["label"])
            if not line.endswith("…"):
                line += "…"
        elif kind == "reasoning_delta" and self._thinking_after_tool:
            self._thinking_after_tool = False
            line = THINKING
        elif kind == "text_delta" and not self._wrote:
            self._wrote = True
            line = WRITING
        if line is None or line == self.said:
            return None
        self.said = line
        self.lines.append(line)
        return line


@dataclass
class Steps:
    """The steps mode of `Progress`: each tool call a STEP_START, each result its STEP_DONE, and
    the phase between them (THINKING, WRITING) as STATUS, said only when it changes."""

    phase: str = THINKING
    tools: int = 0
    _ids: dict[str, int] = field(default_factory=dict)
    _labels: dict[int, str] = field(default_factory=dict)
    # The last progress line said per step: a streaming tool re-sends its label with every preview
    # frame, and the panel needs a record only when the line changes.
    _said: dict[int, str] = field(default_factory=dict)

    def feed(self, frame: bytes) -> list[bytes]:
        event = _event(frame)
        if event is None:
            return []
        kind = event.get("type")
        out: list[bytes] = []
        if kind == "tool_call":
            index = min(self.tools, STEP_MAX)
            self.tools += 1
            self._ids[str(event.get("id", ""))] = index
            args = event.get("arguments")
            label = step_label(str(event.get("name", "")), args if isinstance(args, dict) else {})
            self._labels[index] = label
            self._said.pop(index, None)  # past STEP_MAX a new call reuses the last index
            out.append(step_start_record(index, label))
            # Whatever the agent does after a tool, it thinks first: the phase line goes back.
            out.extend(self._phase(THINKING))
        elif kind == "tool_progress":
            index = self._ids.get(str(event.get("tool_call_id", "")))
            label = event.get("label")
            if index is not None and isinstance(label, str) and label.strip():
                line = f"{self._labels[index]} · {label}"
                if self._said.get(index) != line:
                    self._said[index] = line
                    out.append(step_start_record(index, line))
        elif kind == "tool_result":
            index = self._ids.pop(str(event.get("tool_call_id", "")), None)
            if index is not None:
                out.append(step_done_record(index, event.get("ok") is not False))
        elif kind == "text_delta":
            out.extend(self._phase(WRITING))
        return out

    def _phase(self, line: str) -> list[bytes]:
        if line == self.phase:
            return []
        self.phase = line
        return [status_record(line)]


def _event(frame: bytes) -> dict[str, Any] | None:
    if not frame.startswith(b"data:"):
        return None
    try:
        event = json.loads(frame[5:].strip())
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


# ---- the speech, a group of sentences at a time ---------------------------------------------


def sentences_of(text: str) -> list[str]:
    """`text` cut into its sentences (`sentence_ends`), each at most SENTENCE_CHARS: a longer one
    is split on words, because one synthesis call speaks at most that much."""
    out: list[str] = []
    at = 0
    for end in [*sentence_ends(text), len(text)]:
        sentence = " ".join(text[at:end].split())
        at = end
        while len(sentence) > SENTENCE_CHARS:
            head = sentence[:SENTENCE_CHARS]
            head = head.rsplit(" ", 1)[0] if " " in head else head
            out.append(head)
            sentence = sentence[len(head) :].strip()
        if sentence:
            out.append(sentence)
    return out


def speech_groups(text: str, *, first: bool = True) -> list[str]:
    """`text` as the groups it is synthesized in: with `first`, the first sentence alone (and of a
    long one only its first clause, `first_clause`), so the voice starts soon after the words;
    then whole sentences up to GROUP_CHARS."""
    sentences = sentences_of(text)
    if not sentences:
        return []
    if not first:
        sentences.insert(0, "")
    else:
        cut = first_clause(sentences[0] + " ")
        if cut and cut < len(sentences[0]):
            sentences[0:1] = [sentences[0][:cut].strip(), sentences[0][cut:].strip()]
    groups = [sentences[0]] if sentences[0] else []
    cur = ""
    for sentence in sentences[1:]:
        if cur and len(cur) + 1 + len(sentence) > GROUP_CHARS:
            groups.append(cur)
            cur = sentence
        else:
            cur = f"{cur} {sentence}".strip()
    if cur:
        groups.append(cur)
    return groups


Synth = Callable[[str, int], Awaitable[bytes]]


def group_marks(groups: list[str], span: tuple[int, int] = (0, 1000)) -> list[tuple[int, int]]:
    """Where each group starts and ends in the whole text, in thousandths: what a SPOKEN record
    says, so the panel's ring fills by how much of the answer has been said, not by time. `span`
    is the part of the answer these groups are: the rest once some was said while it was being
    written."""
    total = sum(len(g) for g in groups) or 1
    lo, hi = span
    out: list[tuple[int, int]] = []
    done = 0
    for g in groups:
        out.append((lo + done * (hi - lo) // total, lo + (done + len(g)) * (hi - lo) // total))
        done += len(g)
    return out


def speech_budget() -> int:
    """The most audio one answer is read aloud for, in bytes of the panel's PCM."""
    return int(SPEECH_CAP_S * PANEL_RATE * 2)


async def speech(
    text: str,
    synth: Synth,
    stats: dict[str, Any],
    *,
    budget: int | None = None,
    span: tuple[int, int] = (0, 1000),
    first: bool = True,
) -> AsyncGenerator[bytes, None]:
    """PCM records for all of `text`, one group synthesized ahead of the one being sent; ALIVE
    while a slow group is still coming. Each group's PCM follows a SPOKEN record saying which part
    of the text it says (a panel before 0.0.21 skips it). Stops at SPEECH_CAP_S of audio. A group
    that cannot be spoken ends the speech, not the answer. `budget`, `span` and `first` (whether
    the voice starts here) are for the rest of an answer that began while it was being written."""
    budget = speech_budget() if budget is None else budget
    groups = speech_groups(text, first=first)
    marks = group_marks(groups, span)
    nxt: asyncio.Task[bytes] | None = None
    try:
        for i, _group in enumerate(groups):
            if budget <= 0:
                stats["speech_capped"] = True
                break
            task = nxt or asyncio.ensure_future(synth(groups[i], budget))
            nxt = None
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=ALIVE_S)
                if not done:
                    yield record(ALIVE)
            try:
                pcm = task.result()
            except Exception as exc:  # noqa: BLE001 — the words already went
                log.warning("panel_stream.speech_failed", group=i, error=repr(exc))
                stats["speech_failed"] = True
                break
            pcm = pcm[:budget]
            budget -= len(pcm)
            if i + 1 < len(groups) and budget > 0:
                nxt = asyncio.ensure_future(synth(groups[i + 1], budget))
            stats["speech_bytes"] = stats.get("speech_bytes", 0) + len(pcm)
            stats["groups"] = i + 1
            stats.setdefault("voice_at", time.monotonic())
            pcm = pcm[: len(pcm) - len(pcm) % 2]
            yield spoken_record(*marks[i], len(pcm))
            for rec in pcm_records(pcm):
                yield rec
    finally:
        # The panel went away (or the speech ended early): nothing more is synthesized for it.
        if nxt is not None and not nxt.done():
            nxt.cancel()
            with contextlib.suppress(BaseException):
                await nxt


# ---- the turn ---------------------------------------------------------------------------------


@dataclass
class Turn:
    """What the endpoint hands the stream: the steps it cannot take itself."""

    transcribe: Callable[[], Awaitable[str]]
    start: Callable[[str], Awaitable[panel_agent.Started]]
    synth: Callable[[panel_agent.Started], Awaitable[Synth | None]]
    agent: panel_agent.SpokenAgent
    voice: bool
    cap_s: float = panel_agent.AGENT_STREAM_CAP_S
    #: What is said when `cap_s` passes with the turn still going: where its answer will land.
    still_working: str = panel_agent.STILL_WORKING_STREAM
    #: The panel asked for STEP records (`steps=1`, firmware-c6 0.0.14).
    steps: bool = False
    #: The question's and the answer's `seq` once the turn has filed them (IDS, 0.0.21).
    ids: Callable[[panel_agent.Started], Awaitable[tuple[int, int] | None]] | None = None
    #: Say a short "still checking" line while a look-up runs long (the watch; the desk panel's
    #: firmware takes no PCM before its ANSWER). Never kept in the chat: it is only in the stream.
    fillers: bool = False
    #: Records sent just before the ANSWER of a finished turn: the watch's reminder chips.
    extras: Callable[[panel_agent.Started], list[bytes]] | None = None
    #: Speak each sentence as it is written (`early=1`, firmware-c6 0.0.28): ANSWER flagged MORE
    #: and PCM before the turn is over. A panel that does not ask takes neither.
    early_speech: bool = False
    stats: dict[str, Any] = field(default_factory=dict)


async def _alive_until(task: asyncio.Future[Any]) -> AsyncIterator[bytes]:
    while not task.done():
        done, _ = await asyncio.wait({task}, timeout=ALIVE_S)
        if not done:
            yield record(ALIVE)


@dataclass
class _Filler:
    """The look-up running now, and the lines said over it. A line is synthesized off to the side
    and sent only once ready, so it never holds back a frame, and is dropped if the turn ends
    first: the answer is never delayed for it."""

    synth: Synth
    #: The calls running now, by id: (tool, target, when it began). Several run at once on a
    #: news look-up, and the slow one is what the owner is waiting on.
    running: dict[str, tuple[str, str, float]] = field(default_factory=dict)
    said: int = 0
    last: float = 0.0
    pending: asyncio.Task[bytes] | None = None

    def feed(self, frame: bytes, now: float) -> None:
        event = _event(frame)
        if event is None:
            return
        kind = event.get("type")
        if kind == "tool_call":
            args = event.get("arguments")
            target = _target(args if isinstance(args, dict) else {})
            self.running[str(event.get("id", ""))] = (str(event.get("name", "")), target, now)
        elif kind == "tool_result":
            self.running.pop(str(event.get("tool_call_id", "")), None)
        elif kind == "text_delta":
            self.running.clear()

    def due(self, now: float) -> bool:
        if not self.running or self.pending is not None or self.said >= FILLER_MAX:
            return False
        if now - min(began for _, _, began in self.running.values()) < FILLER_AFTER_S:
            return False
        return self.said == 0 or now - self.last >= FILLER_EVERY_S

    def start(self, now: float) -> None:
        tool, target, _ = max(self.running.values(), key=lambda call: call[2])
        line = filler_line(tool, target, self.said)
        self.said += 1
        self.last = now
        self.pending = asyncio.ensure_future(self.synth(line, FILLER_PCM_CAP))

    def ready(self) -> bytes | None:
        task = self.pending
        if task is None or not task.done():
            return None
        self.pending = None
        try:
            pcm = task.result()
        except Exception as exc:  # noqa: BLE001 — a filler is a nicety
            log.warning("panel_stream.filler_failed", error=repr(exc))
            return None
        # Ready only once the look-up is over: "still searching" would then just precede the answer.
        if not self.running:
            return None
        return pcm[: len(pcm) - len(pcm) % 2]

    async def drop(self) -> None:
        if self.pending is not None and not self.pending.done():
            self.pending.cancel()
            with contextlib.suppress(BaseException):
                await self.pending
        self.pending = None


@dataclass
class _Early:
    """The answer voiced while it is still being written (`Turn.early_speech`): GrowBot's way,
    sentence by sentence as the agent writes them, the next synthesized while one is sent. Fed
    the live frames, it keeps the answer's own text as the transcript does (`text_delta`, less a
    `reasoning_reclassify` tail), and `said` is how far into it the voice has been given."""

    synth: Synth
    stats: dict[str, Any]
    raw: str = ""
    said: int = 0
    #: What a tool call cut off: the words before it are said whole, punctuated or not.
    held: int = 0
    #: Each piece's words, its synthesis, and where in `raw` the words it was cut from began.
    pieces: deque[tuple[str, asyncio.Task[bytes], int]] = field(default_factory=deque)
    #: The plain words already sent as speech, which each MORE answer shows.
    voiced: str = ""
    budget: int = field(default_factory=speech_budget)
    mark: int = 0
    broken: bool = False

    @property
    def started(self) -> bool:
        return bool(self.voiced)

    def feed(self, frame: bytes) -> None:
        event = _event(frame)
        if event is None:
            return
        kind = event.get("type")
        text = event.get("text")
        if kind == "text_delta" and isinstance(text, str):
            self.raw += text
        elif kind == "reasoning_reclassify" and isinstance(text, str) and text:
            # Not answer after all (a looped or cut round): what is not yet said never will be.
            if self.raw.endswith(text):
                self.raw = self.raw[: len(self.raw) - len(text)]
            self.said = min(self.said, len(self.raw))
            self.held = min(self.held, len(self.raw))
        elif kind == "tool_call":
            self.held = len(self.raw)

    def _sayable(self) -> int:
        """How far the voice may go now: to the newest sentence's end, or what a tool call cut
        off; before anything is said, a long first sentence's first clause."""
        ends = sentence_ends(self.raw, self.said)
        end = max([self.said, *ends])
        if self.held > end and not self.raw.count(_FENCE, 0, self.held) % 2:
            end = self.held
        if end == self.said and not self.started and not self.pieces:
            cut = first_clause(self.raw[self.said :])
            if cut and not self.raw.count(_FENCE, 0, self.said + cut) % 2:
                end = self.said + cut
        return end

    def start(self) -> None:
        """The next words to synthesize, if any are ready: one piece sent and one ahead, as
        `speech` keeps it. A first piece is as short as it can be; a later one is every whole
        sentence ready, up to GROUP_CHARS, so there are few seams."""
        if self.broken or self.budget <= 0 or len(self.pieces) >= 2:
            return
        end = self._sayable()
        if end <= self.said:
            return
        if self.started or self.pieces:
            ends = [e for e in sentence_ends(self.raw, self.said) if e <= end]
            fits = [e for e in ends if e - self.said <= GROUP_CHARS]
            end = max(fits) if fits else (ends[0] if ends else end)
        else:
            ends = sentence_ends(self.raw, self.said)
            end = min(ends[0], end) if ends else end
        # A piece per sentence of `raw`, each knowing where it began, so a failed one rewinds
        # to its own words and never to ones already said.
        cuts = [e for e in sentence_ends(self.raw, self.said) if e < end]
        for began, upto in zip([self.said, *cuts], [*cuts, end], strict=True):
            for piece in sentences_of(speakable(self.raw[began:upto])):
                synth = asyncio.ensure_future(self.synth(piece, self.budget))
                self.pieces.append((piece, synth, began))
        self.said = end

    def busy(self) -> bool:
        return bool(self.pieces) and not self.broken

    def ready(self) -> list[bytes]:
        """The records for each piece whose speech is ready, in order: an ANSWER (MORE) showing
        all the words said so far, then the piece's SPOKEN mark and PCM."""
        out: list[bytes] = []
        while not self.broken and self.pieces and self.pieces[0][1].done():
            words, task, began = self.pieces.popleft()
            try:
                pcm = task.result()
            except Exception as exc:  # noqa: BLE001 — the words still go, at the end
                log.warning("panel_stream.early_speech_failed", error=repr(exc))
                self.stats["speech_failed"] = True
                # Nothing more is said early, and nothing after the failed words is said before
                # them: from them on, the rest is the speech owed once the turn is over.
                self.broken = True
                self.said = began
                for _, rest, _ in self.pieces:
                    rest.cancel()
                break
            out.extend(self._send(words, pcm))
        return out

    async def drain(self) -> AsyncIterator[bytes]:
        """Every piece still being synthesized, in order, once the turn is over."""
        while self.pieces and not self.broken:
            _, task, _ = self.pieces[0]
            async for rec in _alive_until(task):
                yield rec
            for rec in self.ready():
                yield rec
        await self.drop()

    def _send(self, words: str, pcm: bytes) -> list[bytes]:
        pcm = pcm[: self.budget]
        pcm = pcm[: len(pcm) - len(pcm) % 2]
        self.budget -= len(pcm)
        self.voiced = f"{self.voiced} {words}".strip()
        self.stats["early_pieces"] = self.stats.get("early_pieces", 0) + 1
        self.stats.setdefault("voice_at", time.monotonic())
        self.stats["speech_bytes"] = self.stats.get("speech_bytes", 0) + len(pcm)
        # The ring's fill is a guess while the end is unknown: as if as much again were to come
        # as is written but unsaid, so it never runs ahead of the answer's real end.
        rest = len(self.raw) - self.said
        lo = self.mark
        hi = lo + (1000 - lo) * len(words) // (2 * len(words) + rest)
        self.mark = hi
        text, cut = panel_agent.screen_text(self.voiced, TEXT_BYTES)
        return [
            answer_record(text, speech=True, cut=cut, more=True),
            spoken_record(lo, hi, len(pcm)),
            *pcm_records(pcm),
        ]

    def rest(self, final: str) -> str:
        """The part of the turn's final answer text not yet given to the voice."""
        if final.startswith(self.raw[: self.said]):
            return final[self.said :]
        # The answer was rewritten after some of it was said: what is owed is unknowable, and
        # saying it all again is worse than stopping.
        log.warning("panel_stream.early_text_moved", said=self.said, final=len(final))
        return ""

    async def drop(self) -> None:
        while self.pieces:
            _, task, _ = self.pieces.popleft()
            if not task.done():
                task.cancel()
            with contextlib.suppress(BaseException):
                await task


#: A filler line is a few seconds of speech; past this it is not one.
FILLER_PCM_CAP = 8 * PANEL_RATE * 2


async def _follow(
    started: panel_agent.Started,
    cap_s: float,
    stats: dict[str, Any],
    *,
    steps: bool = False,
    filler: _Filler | None = None,
    early: _Early | None = None,
) -> AsyncIterator[bytes]:
    """STATUS (or, with `steps`, STEP records and the phase) as the agent works, ALIVE when it
    is quiet, until the turn ends or `cap_s` passes. The live turn's frames are pumped into a
    queue by a task of our own, so a keep-alive wait never cancels the turn's own iterator."""
    live = started.live
    queue: asyncio.Queue[bytes | None] = asyncio.Queue()

    async def pump() -> None:
        try:
            async for frame in live.stream(0):
                queue.put_nowait(frame)
        finally:
            queue.put_nowait(None)

    pumper = asyncio.ensure_future(pump())
    progress = Progress()
    stepper = Steps() if steps else None
    deadline = time.monotonic() + cap_s
    # Measured from the last record SENT: frames that make no status line (reasoning, a
    # sub-agent's tokens) still arrive, and would otherwise starve the panel's idle timeout.
    last_sent = time.monotonic()
    try:
        while True:
            now = time.monotonic()
            left = deadline - now
            if left <= 0:
                stats["capped"] = True
                return
            if filler is not None:
                if filler.due(now):
                    filler.start(now)
                pcm = filler.ready()
                if pcm:
                    stats["fillers"] = stats.get("fillers", 0) + 1
                    for rec in pcm_records(pcm):
                        yield rec
                    last_sent = time.monotonic()
            if early is not None:
                early.start()
                recs = early.ready()
                if recs:
                    for rec in recs:
                        yield rec
                    last_sent = time.monotonic()
                    # Sending took as long as the speaker took to play it: take the frames
                    # that came meanwhile before waiting.
                    continue
            wait = max(0.0, min(ALIVE_S - (now - last_sent), left))
            if filler is not None:
                # Wake to say a line once one is due or ready, not only at the next frame.
                wait = min(wait, 0.25)
            if early is not None and early.busy():
                # A piece is being synthesized: send it the moment it is ready.
                wait = min(wait, 0.02)
            try:
                frame = await asyncio.wait_for(queue.get(), timeout=wait)
            except TimeoutError:
                if time.monotonic() - last_sent >= ALIVE_S:
                    yield record(ALIVE)
                    last_sent = time.monotonic()
                continue
            if filler is not None and frame is not None:
                filler.feed(frame, time.monotonic())
            if early is not None and frame is not None:
                early.feed(frame)
            if frame is None:
                return
            if stepper is not None:
                recs = stepper.feed(frame)
            else:
                line = progress.feed(frame)
                recs = [status_record(line)] if line else []
            if recs:
                for rec in recs:
                    yield rec
                last_sent = time.monotonic()
            elif time.monotonic() - last_sent >= ALIVE_S:
                yield record(ALIVE)
                last_sent = time.monotonic()
    finally:
        if filler is not None:
            await filler.drop()
        stats["statuses"] = len(progress.lines)
        stats["tools"] = stepper.tools if stepper is not None else progress.tools
        pumper.cancel()
        with contextlib.suppress(BaseException):
            await pumper


async def agent_turn(turn: Turn) -> AsyncGenerator[bytes, None]:
    """The whole JT2 response for one spoken agent turn. Every failure is a record, never a
    broken stream: the panel always has something to show."""
    stats = turn.stats
    t0 = time.monotonic()
    yield MAGIC
    stt = asyncio.ensure_future(turn.transcribe())
    async for rec in _alive_until(stt):
        yield rec
    try:
        heard = stt.result()
    except Exception as exc:  # noqa: BLE001 — "could not hear" is an answer too
        log.warning("panel_stream.stt_failed", error=repr(exc))
        yield end_record(END_FAILED, "the box could not hear")
        return
    stats["stt_ms"] = int((time.monotonic() - t0) * 1000)
    stats["heard"] = heard[:120]
    if not heard:
        yield end_record(END_NOTHING)
        return
    yield text_record(HEARD, heard)
    yield status_record(THINKING)

    starting = asyncio.ensure_future(turn.start(heard))
    async for rec in _alive_until(starting):
        yield rec
    try:
        started = starting.result()
    except Exception as exc:  # noqa: BLE001
        log.warning("panel_stream.start_failed", error=repr(exc))
        yield answer_record(panel_agent.FAILED, speech=False, cut=False)
        yield end_record(END_FAILED, "the agent did not start")
        return
    stats["session"] = started.session_id
    # Asked for up front only when fillers or early speech may be said, and then used for the
    # answer too.
    live_voice = turn.voice and (turn.fillers or turn.early_speech) and started.early is None
    filler_synth = await turn.synth(started) if live_voice else None
    early: _Early | None = None
    if started.early is not None:
        answer = started.early
    else:
        # The voice already speaking the answer is the only "still at it" a turn needs.
        if turn.early_speech and filler_synth is not None:
            early = _Early(filler_synth, stats)
            filler = None
        else:
            filler = _Filler(filler_synth) if filler_synth is not None else None
        try:
            async for rec in _follow(
                started, turn.cap_s, stats, steps=turn.steps, filler=filler, early=early
            ):
                yield rec
            if early is not None:
                async for rec in early.drain():
                    yield rec
        finally:
            if early is not None:
                await early.drop()
        if started.live.task.done():
            answer = panel_agent.settle(started, turn.agent)
        else:
            answer = started.answer(panel_agent.STILL_WORKING, "still_running")
            answer = panel_agent.Answer(
                answer.words,
                answer.stop_reason,
                answer.session_id,
                answer.waited_ms,
                turn.still_working,
            )
    stats["agent_ms"] = answer.waited_ms
    stats["stop_reason"] = answer.stop_reason
    full = answer.full or answer.words
    text, cut = panel_agent.screen_text(full, TEXT_BYTES)
    synth = filler_synth or (await turn.synth(started) if turn.voice else None)
    if turn.extras is not None and started.early is None and started.live.task.done():
        try:
            extra = turn.extras(started)
        except Exception as exc:  # noqa: BLE001 — a chip is a nicety, the answer is not
            log.warning("panel_stream.extras_failed", error=repr(exc))
            extra = []
        for rec in extra:
            yield rec
    yield answer_record(text, speech=synth is not None, cut=cut)
    if turn.ids is not None and answer.stop_reason != "still_running" and started.early is None:
        try:
            named = await turn.ids(started)
        except Exception as exc:  # noqa: BLE001 — Listen goes without, the answer does not
            log.warning("panel_stream.ids_failed", error=repr(exc))
            named = None
        if named is not None:
            yield ids_record(*named)
            stats["ids"] = list(named)
    stats["answer_bytes"] = len(full.encode("utf-8"))
    stats["cut"] = cut
    tts0 = time.monotonic()
    if synth is not None and early is not None and early.started:
        owed = _owed(early, started, turn.agent, answer, full)
        if owed:
            async for rec in speech(
                owed, synth, stats, budget=early.budget, span=(early.mark, 1000), first=False
            ):
                yield rec
        elif early.mark < 1000:
            # All of it was said while it was written: the ring fills the rest of the way.
            yield spoken_record(early.mark, 1000, 0)
    elif synth is not None:
        async for rec in speech(full, synth, stats):
            yield rec
    if synth is not None:
        stats["tts_ms"] = int((time.monotonic() - tts0) * 1000)
    if "voice_at" in stats:
        # From the end of the hold to the first sound sent: the wait the owner hears.
        stats["voice_ms"] = int((stats.pop("voice_at") - t0) * 1000)
    yield end_record(END_OK)


def _owed(
    early: _Early,
    started: panel_agent.Started,
    agent: panel_agent.SpokenAgent,
    answer: panel_agent.Answer,
    full: str,
) -> str:
    """What is still to be said once part of the answer was said while it was being written: the
    rest of its words, then what waits for the owner. A turn past its cap says where its answer
    will be instead."""
    acc = started.live.acc if started.live is not None else None
    if answer.stop_reason == "still_running" or acc is None:
        return full
    rest = speakable(early.rest(acc.answer_text))
    waits = panel_agent.waiting(acc, agent)
    return " ".join(x for x in (rest, waits) if x)


async def listen(text: str, synth: Synth, stats: dict[str, Any]) -> AsyncGenerator[bytes, None]:
    """A stored answer spoken again (Listen, firmware-c6 0.0.21): the whole of `text`, sentence by
    sentence, as the speech a live turn ends with — SPOKEN marks and PCM, ALIVE while a group is
    still being synthesized — then END. No HEARD, no ANSWER: the words are already on the glass."""
    t0 = time.monotonic()
    yield MAGIC
    async for rec in speech(text, synth, stats):
        yield rec
    stats["tts_ms"] = int((time.monotonic() - t0) * 1000)
    if "voice_at" in stats:
        stats["voice_ms"] = int((stats.pop("voice_at") - t0) * 1000)
    if stats.get("speech_failed") and not stats.get("speech_bytes"):
        yield end_record(END_FAILED, "the box could not speak")
    else:
        yield end_record(END_OK)
