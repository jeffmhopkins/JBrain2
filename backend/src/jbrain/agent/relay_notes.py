"""What another chat sends a live turn, read at its next tool step (docs/plans/
CROSS_CHAT_MESSAGES_PLAN.md X2): a message for this chat, or the reply to one it sent.

The loop only knows this shape; `relay_turns.RelayInbox` fills it from the store. It rides the
tool result as data under its own header, never the owner's (`owner_notes.MARKER`), and the PWA
draws it with the mid-turn messages as a "From another chat" bubble.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any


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
