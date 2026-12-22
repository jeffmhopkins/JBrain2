"""What one turn may do about messaging another chat, and the words that let it
(docs/archive/CROSS_CHAT_MESSAGES_PLAN.md, "Gate 1").

Only `/chat` makes a pass, on a message the owner sent or his Allow for a past-chat search; every
other loop, a turn a message from another chat started included, leaves `ToolContext.chat_message`
at None and `message_chat` does nothing. Imports nothing from the loop, which uses it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from jbrain.agent.chat_search_pass import wanted_at

if TYPE_CHECKING:
    from jbrain.agent.chat_relays import ItemIn

MESSAGE_CHAT = "message_chat"
ASK_BACK = "ask_back"
# A new version of a document another chat lent this one to edit (X5b).
EDIT_LINKED = "edit_linked"
# Something this chat already has, handed back with the reply to the chat that asked.
LINK_BACK = "link_back"
# What one turn may send in all, card or grant, so a page jerv read can't fan a turn out.
MAX_SENDS_PER_TURN = 2


@dataclass
class ChatMessagePass:
    # A turn spoken at the desk panel, which can't tell who is talking, always shows the card.
    card_only: bool = False
    sends: int = 0
    # The turn read something another chat sent: it may not message one now (one hop).
    closed: bool = False

    @property
    def spent(self) -> bool:
        return self.closed or self.sends >= MAX_SENDS_PER_TURN


@dataclass
class AskBackPass:
    """A turn the runner opened to read a message from another chat (X4): it may ask the owner
    one question about it, which shows in the chat that sent it. No other loop makes one, so a
    message a live turn picks up at its next step can't halt the owner's own work there."""

    relay_id: str
    run_id: str  # the run reading it, which the database holds the question to
    asked: bool = False
    # What `link_back` named, linked to the chat that asked with the reply.
    back: list[ItemIn] = field(default_factory=list)


# Read only to let a standing OK skip the card, so it stays strict: a miss costs a tap, while
# "session" would match "text Bob about the gym session".
_VERB = r"(?:ask|tell|message|msg|text|ping|send|forward)"
# Not "chat gpt", "chatbot": another product, not one of the owner's chats.
_CHAT = r"(?:chat|conversation|thread)\b(?!\s*-?\s*gpt)"
_WORDS = r"(?:[\w'\"’.:-]+\s+)"
# Not "send me a chat summary": the one sent to is the owner. And not "a chat", "a
# conversation": "send a chat summary", "have a chat about it" name no chat of his.
_NOT_TO_US = r"(?!(?:me|us|you|him|her|them|it|an?|one|some)\b)"
_DET = r"(?:the|that|this|my|our)"
# "ask that chat to", "tell the launch card chat", "send the other conversation a note",
# "message chat 7f0c…". Up to six words name the chat.
_ADDRESSED = re.compile(
    rf"\b{_VERB}\s+{_NOT_TO_US}(?:{_DET}\s+)?{_WORDS}{{0,6}}?{_CHAT}",
    re.IGNORECASE,
)
# "have that chat build", "have the SpaceX chat make": a named chat, never "have the
# conversation", which is the owner talking.
_HAVE = re.compile(
    rf"\bhave\s+(?:that\s+{_WORDS}{{0,6}}?|(?:the|my)\s+{_WORDS}{{1,6}}?){_CHAT}",
    re.IGNORECASE,
)
# "let the other chat know", "get that chat to redo it": only with the chat named and the ask
# that follows, never "let the conversation continue" or "get a chat going".
_LET_GET = re.compile(
    rf"\b(?:let\s+{_DET}\s+{_WORDS}{{0,6}}?{_CHAT}\s+know"
    rf"|get\s+{_DET}\s+{_WORDS}{{0,6}}?{_CHAT}\s+to)\b",
    re.IGNORECASE,
)
# "have the chat from yesterday redo it": "the chat" then a word that places it.
_HAVE_THE = re.compile(
    rf"\bhave\s+(?:the|my)\s+{_CHAT}\s+(?:from|where|that)\b",
    re.IGNORECASE,
)
# "ask in that chat", "send it to the other chat", "pass this along to that conversation".
_TO = re.compile(
    rf"\b(?:{_VERB}|pass|hand|give)\b[^.?!\n]{{0,60}}?\b(?:to|in|into)\s+"
    rf"(?:{_DET}\s+)?{_NOT_TO_US}{_WORDS}{{0,6}}?{_CHAT}",
    re.IGNORECASE,
)
# The chat this message is in is not another chat: "send me a chat summary", "tell this chat".
_HERE = re.compile(r"\b(?:this|current|our)\s+(?:chat|conversation|thread)\s*$", re.IGNORECASE)
_READ = 4_000


def _asks(text: str) -> bool:
    if len(text) > 2 * _READ:
        text = f"{text[:_READ]}\n{text[-_READ:]}"
    said = re.sub(r"[ \t]+", " ", text.replace("\u2019", "'"))
    for pattern in (_ADDRESSED, _HAVE, _HAVE_THE, _LET_GET, _TO):
        for m in pattern.finditer(said):
            if _HERE.search(m.group(0)):
                continue
            if wanted_at(said, m.start()):
                return True
    return False


def asks_to_message_chat(texts: Iterable[str]) -> bool:
    """Whether any of these messages asks jerv to send another chat something."""
    return any(_asks(t) for t in texts if t)
