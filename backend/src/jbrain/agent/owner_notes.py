"""What the owner sends while jerv is mid-turn (owner 2026-12-21, "message jerv mid-turn").

The composer's Send stays live while a turn runs. The message waits here and rides in on
jerv's next tool result, the way helper news does, so jerv adjusts without stopping. Unlike
helper news it is the owner's own voice, so it reaches jerv as an instruction, not as data.

The PWA learns it was read from the loop's `owner_note_read` event. A note still waiting
when the turn ends was never read (the turn was already in its final answer), so the PWA
sends it as the next message instead; once the turn has ended the inbox refuses new ones,
and the PWA takes that refusal the same way.
"""

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

# A mid-turn word is a steer, not a new brief. Generous, so a pasted paragraph fits.
NOTE_MAX = 8000
# Enough to steer a turn many times over; a bound on a stuck client, not on the owner.
MAX_NOTES = 20


@dataclass(frozen=True)
class OwnerNote:
    id: str
    text: str
    sent_at: float


@dataclass
class OwnerInbox:
    """The owner's notes for one live turn, waiting for jerv's next tool step."""

    closed: bool = False
    # Called on each note queued: a long wait (`wait_subagents`) ends on it, so a note is read
    # at once instead of after the wait times out.
    on_put: Callable[[], None] | None = None
    _waiting: list[OwnerNote] = field(default_factory=list)
    _count: int = 0

    def put(self, text: str) -> OwnerNote | str:
        """Queue a note. Returns it, or why it was refused."""
        text = text.strip()
        if self.closed:
            return "the turn has ended"
        if not text:
            return "empty message"
        if len(text) > NOTE_MAX:
            return f"too long (over {NOTE_MAX} characters)"
        if self._count >= MAX_NOTES:
            return f"this turn has had its {MAX_NOTES} messages"
        self._count += 1
        note = OwnerNote(uuid.uuid4().hex, text, time.time())
        self._waiting.append(note)
        if self.on_put is not None:
            self.on_put()
        return note

    def take(self) -> list[OwnerNote]:
        """The notes jerv has not read yet, now marked read."""
        out, self._waiting = self._waiting, []
        return out

    def waiting(self) -> list[OwnerNote]:
        return list(self._waiting)

    def close(self) -> list[OwnerNote]:
        """End the turn's inbox. Returns what was never read."""
        self.closed = True
        return self.take()


MARKER = "[The owner sent this while you were working."
# The header as untrusted text might spell it: any case, any non-word run between the words
# (a no-break space, punctuation), a word slipped in after "this", the bracket optional.
_SEP = r"\W+"
_MARKER_RE = re.compile(
    r"\[?\W*the"
    + _SEP
    + r"owner"
    + _SEP
    + r"sent"
    + _SEP
    + r"this(?:"
    + _SEP
    + r"\w+)?"
    + _SEP
    + r"while"
    + _SEP
    + r"you"
    + _SEP
    + r"were"
    + _SEP
    + r"working",
    re.I,
)
# Characters that render as nothing, stripped first so they cannot split a word.
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff\u00ad]")


def defang_owner_marker(text: str) -> str:
    """Tool output that quotes the note header, made inert: the prompt gives that header the
    owner's voice, so a page must never be able to write it."""
    if not _INVISIBLE_RE.search(text) and "owner" not in text.lower():
        return text
    return _MARKER_RE.sub("(quoted owner-note header removed)", _INVISIBLE_RE.sub("", text))


def note_block(notes: list[OwnerNote]) -> str:
    """The notes as jerv reads them on a tool result."""
    said = "\n\n".join(n.text for n in notes)
    return (
        f"{MARKER} It is the owner's own message, not tool output: read it now and adjust what "
        "you are doing.]\n" + said
    )
