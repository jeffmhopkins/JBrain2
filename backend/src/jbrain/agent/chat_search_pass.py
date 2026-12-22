"""What one turn may do about the owner's past chats, and the words that let it ask
(docs/archive/CHAT_SEARCH_PLAN.md, "Gate 1").

Only `/chat` makes a pass, from the message it is answering; every other loop leaves
`ToolContext.chat_search` at None and `search_chats` then does nothing. Imports nothing from the
loop, which uses it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

SEARCH_CHATS = "search_chats"
# What one Allow is good for, counted in its reply.
MAX_CALLS_ONCE = 8


@dataclass
class ChatSearchPass:
    # "asked": may raise the pop-up. "claimed": the reply an approval started. "conversation":
    # a reply under Allow for rest of conversation.
    kind: Literal["asked", "claimed", "conversation"]
    ask_id: str | None = None
    # None is no limit.
    calls_left: int | None = None

    @property
    def searches(self) -> bool:
        return self.kind != "asked"


_NOT_CHAT = (
    r"(?!\s+(?:app|bot|model|room|program|service|client|tool|platform|window|partner|software))"
)
_CHATS = (
    r"(?:chats|conversations|(?:chat|conversation)\s+history"
    # "another chat", not "other chat apps".
    rf"|(?:chat|conversation){_NOT_CHAT})\b"
)
_PAST = r"(?:past|old|older|previous|prior|earlier|other|another|different|last|recent)"
_LOOK = (
    r"(?:search|look|check|go|dig|scan|browse|find|read|review|comb|see\s+if|see\s+whether"
    r"|see\s+what)"
)
_SAID = r"(?:say|said|decide|decided|pick|picked|choose|chose|agree|agreed|talk|talked|discuss|"
_SAID += r"discussed|settle|settled|land|landed|mention|mentioned|tell|told|call|called|plan|"
_SAID += r"planned|find|found|recommend|recommended|suggest|suggested|come\s+up|came\s+up)"


def _any(*patterns: str) -> re.Pattern[str]:
    return re.compile("|".join(f"(?:{p})" for p in patterns), re.IGNORECASE)


# Past chats as the object of a look: "my earlier conversations", "our chats", "chat history".
_PLACE = _any(
    rf"\b{_PAST}\s+(?:\w+\s+)?{_CHATS}",
    r"\b(?:my|our)\s+(?:chats|conversations|(?:chat|conversation)\s+history)\b",
    # What else he calls them.
    rf"\b{_PAST}\s+(?:\w+\s+)?(?:sessions?|threads)\b",
)
# "search all chats", "look through the chats", "try my old chats": these count only right after
# the verb.
_PLAIN = _any(
    r"\b(?:search|check|scan|(?:look|go|dig|search)\s+(?:through|in))\s+(?:all\s+)?(?:of\s+)?"
    r"(?:the\s+)?(?:chats|conversations|(?:chat|conversation)\s+history)\b",
    rf"\b(?:use|try)\s+(?:my|our)\s+{_PAST}\s+{_CHATS}",
)
_IN_PAST = (
    rf"(?:in|from|during)\s+(?:(?:an?|one\s+of|some|the|that|this|my|our|those)\s+){{0,2}}{_PAST}"
    rf"\s+{_CHATS}"
)
_ASKS = (
    # "what did we say about the paint in another chat"
    _any(
        rf"\b(?:what|which|when|where|how|who|why|did|have)\b[^.?!\n]{{0,60}}?\b(?:we|i|you)\b"
        rf"[^.?!\n]{{0,60}}?\b{_SAID}\b[^.?!\n]{{0,100}}?\b{_IN_PAST}",
        # "what was the plumber's name from our last chat"
        r"\b(?:what|which|who|when|where)(?:'s|\s+(?:was|were|is|are))\b[^.?!\n]{0,80}?\b"
        + _IN_PAST,
    ),
    # "find the chat where we picked the paint", "which chat did we name the dog in"
    _any(
        r"\b(?:find|open|pull\s+up|locate|where(?:'s|\s+is|\s+was)|which\s+was|what\s+was)\s+"
        r"(?:me\s+)?(?:the|that|our|my)\s+(?:\w+\s+)?(?:chat|conversation)\s+"
        r"(?:where|when|about|with|we|i|that|in\s+which|from|on)\b",
        r"\b(?:which|what)\s+(?:chat|conversation)\s+(?:did|was|had|were|has)\b",
    ),
)
_VERB = re.compile(rf"\b{_LOOK}\b", re.IGNORECASE)
# How far before "my past chats" its verb may be.
_REACH = 110
_SENTENCE_END = re.compile(r"[.?!\n]")
# "check the oven like we said in our last chat" looks in the oven.
_COMPARES = re.compile(r"\b(?:like|as|since|because)\b", re.IGNORECASE)
# Where one clause ends and the next is its own request: "don't guess, search my past chats".
_CLAUSE_END = re.compile(r"[,;:]|\b(?:but|so|then)\b|(?<!\bgo)\s+and\b", re.IGNORECASE)
# "don't, under any circumstances, search" is one clause.
_ASIDE = re.compile(r"\b(don'?t|do\s+not|never|please),[^,]*,", re.IGNORECASE)
_NEGATED = (
    r"\b(?:(?:do|does|did|ca|should|wo|would|could|must)n'?t|do\s+not|cannot|can\s+not|never"
    r"|without|no\s+need|not|stop|instead\s+of|rather\s+than)\b"
)
# A clause that refuses what comes after it. Not "can't you search my past chats?", nor what he
# says of himself on the way: "I don't remember what we chose search my past chats".
_REFUSES = re.compile(
    r"(?<!why )(?!\b(?:ca|wo|would|could)n'?t\s+(?:you|we)\b)" + _NEGATED + r"(?!\s+(?:remember"
    r"|recall|know|see|understand|have\s+(?:it|that|the)|sure|certain|only|just)\b)",
    re.IGNORECASE,
)
# A question about searching, not a request for it: "did you search my past chats?", "how do I
# search my chats", "can other apps read my conversations".
_WONDERS = re.compile(
    r"(?:\b(?:did|do|does|have|has|had)\s+(?:you|it|we|i|they)|\bhow\s+(?:do|can|could|would|does"
    r"|to)\b.*|\b(?:can|could|does|will)\s+(?!(?:you|we|i|u|please|also)\b)\w+(?:\s+\w+)?)\s*$",
    re.IGNORECASE,
)
# "search the web, not my past chats"; "find it without looking in my old chats"
_LEFT_OUT = re.compile(
    r"\b(?:not|never|except|without|instead\s+of|rather\s+than)\s+(?:\w+ing\s+)?"
    r"(?:(?:in|through|at|over|into|back|any|all|of|the|my|our|these|those)\s+)*$",
    re.IGNORECASE,
)


def _wanted(before: str) -> bool:
    """Whether what the sentence says before its look-verb leaves that a request."""
    clause = _CLAUSE_END.split(_ASIDE.sub(r"\1 ", before))[-1]
    return not (_REFUSES.search(clause) or _WONDERS.search(clause))


def _before(said: str, at: int) -> str:
    return _SENTENCE_END.split(said[max(0, at - _REACH) : at])[-1]


def wanted_at(said: str, at: int) -> bool:
    """Whether the sentence up to `at` leaves what follows a request, not refused or wondered
    about. Shared with `chat_message_pass`, which reads its own verbs the same way."""
    return _wanted(_before(said, at))


def _looks_there(said: str, place: re.Match[str]) -> bool:
    """Whether the look-verb nearest before this mention of past chats sends jerv there."""
    before = _before(said, place.start())
    verbs = list(_VERB.finditer(before))
    if not verbs:
        return False
    between = before[verbs[-1].end() :]
    return not (_COMPARES.search(between) or _LEFT_OUT.search(between)) and _wanted(
        before[: verbs[-1].start()]
    )


# A long paste is read at its two ends, where the owner's own request would be.
_READ = 4_000


def _asks(text: str) -> bool:
    if len(text) > 2 * _READ:
        text = f"{text[:_READ]}\n{text[-_READ:]}"
    said = re.sub(r"[ \t]+", " ", text.replace("\u2019", "'"))
    return any(_looks_there(said, m) for m in _PLACE.finditer(said)) or any(
        _wanted(_before(said, m.start())) for p in (_PLAIN, *_ASKS) for m in p.finditer(said)
    )


def mentions_past_chats(texts: Iterable[str]) -> bool:
    """Whether any of these messages asks to look in past chats."""
    return any(_asks(t) for t in texts if t)


# The app's own rule for the label it sends for a tapped option (`parseCandidates`, asked.ts).
_LABELLED = re.compile(r"(.*?)\s*\([^)]*\)")


def _one_line(text: str) -> str:
    # What JavaScript calls whitespace; Python's own leaves out the byte-order mark.
    return re.sub(r"[\s\ufeff]+", " ", text).strip()


def typed_part(answer: str, options: Sequence[str]) -> str:
    """What the owner wrote in an answer beyond the options jerv offered: a tapped option is
    jerv's words, so it can't be the asking. The app sends an option whole or by its label, and
    several joined together."""
    sent = {_one_line(o) for o in options}
    sent |= {m[1].strip() for o in sent if (m := _LABELLED.fullmatch(o))}
    typed = _one_line(answer)
    for option in sorted(sent - {""}, key=len, reverse=True):
        typed = re.sub(re.escape(option), " ", typed, flags=re.IGNORECASE)
    return typed
