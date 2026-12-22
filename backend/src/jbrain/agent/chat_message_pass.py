"""What one turn may do about messaging another chat, and the words that let it
(docs/plans/CROSS_CHAT_MESSAGES_PLAN.md, "Gate 1").

Only `/chat` makes a pass, from the message the owner sent; every other loop, a turn a message
from another chat started included, leaves `ToolContext.chat_message` at None and `message_chat`
does nothing. Imports nothing from the loop, which uses it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from jbrain.agent.chat_search_pass import wanted_at

MESSAGE_CHAT = "message_chat"
# What one turn may send in all, card or grant, so a page jerv read can't fan a turn out.
MAX_SENDS_PER_TURN = 2


@dataclass
class ChatMessagePass:
    # A turn spoken at the desk panel, which can't tell who is talking, always shows the card.
    card_only: bool = False
    sends: int = 0

    @property
    def spent(self) -> bool:
        return self.sends >= MAX_SENDS_PER_TURN


_VERB = r"(?:ask|tell|message|msg|text|ping|send|have|get|let|request|forward)"
_CHAT = r"(?:chat|conversation|thread)"
# "ask that chat to", "tell the launch card chat", "send the other conversation a note", "have
# the SpaceX chat build", "message chat 7f0c…". Up to six words name the chat.
# Not "send me a chat summary": the one sent to is the owner.
_NOT_TO_US = r"(?!(?:me|us|you|him|her|them|it)\b)"
_ADDRESSED = re.compile(
    rf"\b{_VERB}\s+{_NOT_TO_US}(?:(?:the|that|this|my|our|an?|one)\s+)?"
    rf"(?:[\w'\"’.:-]+\s+){{0,6}}?{_CHAT}\b",
    re.IGNORECASE,
)
# "ask in that chat", "send it to the other chat", "pass this along to that conversation".
_TO = re.compile(
    rf"\b(?:{_VERB}|pass|hand|give)\b[^.?!\n]{{0,60}}?\b(?:to|in|into)\s+"
    rf"(?:(?:the|that|this|my|our|an?)\s+)?(?:[\w'\"’.:-]+\s+){{0,6}}?{_CHAT}\b",
    re.IGNORECASE,
)
# The chat this message is in is not another chat: "send me a chat summary", "tell this chat".
_HERE = re.compile(r"\b(?:this|current|our)\s+(?:chat|conversation|thread)\s*$", re.IGNORECASE)
_READ = 4_000


def _asks(text: str) -> bool:
    if len(text) > 2 * _READ:
        text = f"{text[:_READ]}\n{text[-_READ:]}"
    said = re.sub(r"[ \t]+", " ", text.replace("\u2019", "'"))
    for pattern in (_ADDRESSED, _TO):
        for m in pattern.finditer(said):
            if _HERE.search(m.group(0)):
                continue
            if wanted_at(said, m.start()):
                return True
    return False


def asks_to_message_chat(texts: Iterable[str]) -> bool:
    """Whether any of these messages asks jerv to send another chat something."""
    return any(_asks(t) for t in texts if t)
