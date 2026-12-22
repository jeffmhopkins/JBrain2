"""What another chat sends a live turn, read at its next tool step (docs/plans/
CROSS_CHAT_MESSAGES_PLAN.md X2): a message for this chat, or the reply to one it sent.

The loop only knows this shape; `relay_turns.RelayInbox` fills it from the store. It rides the
tool result as data under its own header, never the owner's (`owner_notes.MARKER`), and the PWA
draws it with the mid-turn messages as a "From another chat" bubble.
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

# Every header a relay note opens with. A page or file that spells it, or the feed source a
# note's data sits under, could pass for another chat's message, which jerv is told to act on;
# so only the loop's own fold may write it.
HEADER = "[System event, not the owner's words"
_HEADER_RE = re.compile(r"\[?\W*system\W+event\W+not\W+the\W+owner\W*s\W+words", re.I)
_SOURCE_RE = re.compile(r"source\W*another\W*chat", re.I)
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff\u00ad]")


def defang_relay_header(text: str) -> str:
    """Untrusted text that quotes a relay note's header or its feed source, made inert."""
    low = text.lower()
    if "another" not in low and "system" not in low and not _INVISIBLE_RE.search(text):
        return text
    bare = _INVISIBLE_RE.sub("", text)
    bare = _HEADER_RE.sub("(quoted relay header removed)", bare)
    return _SOURCE_RE.sub("source (quoted)", bare)


@dataclass(frozen=True)
class RelayRead:
    id: str
    # What jerv reads on the tool result, framed and defanged.
    note: str
    # What the bubble shows: the message, or the reply.
    text: str
    sent_at: float
    # The bubble's facts: {"kind": "message" | "reply", "from": {id, title}, "sent_by"}.
    relay: dict[str, Any]


RelayTake = Callable[[], Awaitable[list[RelayRead]]]
