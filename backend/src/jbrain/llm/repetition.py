"""Spot a streamed generation stuck repeating itself.

The owner's chat on a pooled local model runs past the base budget (`fill_slot`, to its
slot's room), so a model caught in a loop would otherwise generate until the slot is full,
with the stuck-turn watchdog never firing because tokens keep arriving. This watch is the only
thing besides the owner's Stop that ends one. Two signs of a loop are watched.

An exact loop: the tail of the stream equals itself shifted by one period. Output that IS one
block repeated is stopped whatever the intent: a blank base64 image, a table of identical empty
rows, "write this line 500 times".

A near loop: the same few sentences coming round again with small changes between them, in a
different order, with different punctuation or spacing, or with a short new aside wedged in.
That is how a thinking trace that keeps reconsidering looks, and it is never periodic character
for character, so the exact check alone let it run to the end of the slot (2026-12-11). Sentences
are compared after case, punctuation and spacing are dropped; a sentence must hold a few words
and read as prose, so markup and data rows never count, and digits are kept, so numbered cases
whose numbers differ stay distinct. Only prose lines are read: a list item, heading, table row or
quote is skipped whole, because a templated answer (a plan whose every day has the same bullets,
a task list whose items share their "Status:" lines) repeats those on purpose. Nothing is judged
until half the window has streamed, so a short answer is never cut on a few sentences.

Repetitive output whose lines differ (an SVG's shapes at changing coordinates, numbered cases,
real data) passes both. The trade is accepted; only the owner's chat is watched, and the owner can
ask again. Tool-call arguments stream as parts and get their own exact-loop watch (escaped JSON
defeats the near check's structure skip): a call whose arguments became one block repeated is
stopped before it runs (2026-12-15, a 30k-token argument
that decoded unseen until the owner pressed Stop).
"""

from __future__ import annotations

import re
from typing import Final

# How much of the stream's tail must be periodic. Long enough that real prose or markup never
# matches by chance; short enough to stop a loop within a few hundred tokens.
WINDOW_CHARS: Final = 6_000
# The longest repeated block looked for; the window holds at least three of them.
MAX_PERIOD: Final = WINDOW_CHARS // 3
MIN_PERIOD: Final = 1
# How often the tail is checked, in characters streamed since the last check.
CHECK_EVERY: Final = 1_000

# The near-loop check reads this much of the tail (~3k tokens).
NEAR_WINDOW_CHARS: Final = 12_000
# It judges only once the tail holds this much, so a short templated answer is never cut...
NEAR_MIN_CHARS: Final = NEAR_WINDOW_CHARS // 2
# ...and needs at least this many counted sentences before it judges at all...
NEAR_MIN_SENTENCES: Final = 30
# ...and calls a loop when the distinct ones are at most this share of them: each one said four
# times over on average. Real prose repeats a sentence now and then, never most of them.
NEAR_MAX_DISTINCT: Final = 0.25
# A sentence counts only with this many words, so "Wait." or "Hmm." alone never decides it.
NEAR_MIN_WORDS: Final = 4
# ...and only when this share of its characters are letters and it holds none of the symbols code
# and markup are built from: prose, not markup, code or data rows. A test file says
# `assert resp.status_code == 200` dozens of times and is not a loop.
NEAR_MIN_LETTERS: Final = 0.6
_CODE_CHARS: Final = frozenset("=(){}[]<>;|`\\/_$@")

_TAIL_CHARS: Final = max(WINDOW_CHARS + MAX_PERIOD, NEAR_WINDOW_CHARS)
# A sentence ends at . ! or ? and a space, but not after a digit, so "Step 3. Then" stays whole.
_SENTENCE_END = re.compile(r"(?<![0-9][.!?])(?<=[.!?])\s+")
# A line that opens as a list item, heading, table row, quote or bold label is structure, not
# prose: "- Status: not started", "### Day 3", "| a | b |", "> quoted", "**Owner:** none", "2) Go".
_STRUCTURE_LINE = re.compile(r"\s*(?:[-*+#|>]|[0-9]+[.)]|[a-zA-Z][.)]\s)")
_NOT_WORD = re.compile(r"[^\w]+")


class RepetitionWatch:
    """Feed it every streamed slice; `looping` turns True once the tail is one block repeated,
    or the same few sentences over and over."""

    def __init__(self, *, near: bool = True) -> None:
        # `near=False` watches only for an exact loop: tool-call arguments arrive JSON-escaped,
        # one "line" with literal \n in it, so the near check's skip of list items and
        # headings never applies and a templated note body would read as a loop.
        self._near = near
        self._tail = ""
        self._since = 0
        self.looping = False

    def feed(self, text: str) -> bool:
        if self.looping or not text:
            return self.looping
        self._tail = (self._tail + text)[-_TAIL_CHARS:]
        self._since += len(text)
        if self._since >= CHECK_EVERY:
            self._since = 0
            exact = len(self._tail) >= WINDOW_CHARS + MIN_PERIOD and periodic(self._tail)
            self.looping = exact or (self._near and _near_repeat(self._tail))
        return self.looping


def periodic(tail: str, window_chars: int = WINDOW_CHARS) -> bool:
    """Whether the last `window_chars` of `tail` equal themselves shifted by one period of at
    most a third of the window."""
    window = tail[-window_chars:]
    for period in range(MIN_PERIOD, min(window_chars // 3, len(tail) - window_chars) + 1):
        if tail[-window_chars - period : -period] == window:
            return True
    return False


def _sentence_key(sentence: str) -> str | None:
    """The sentence with case, punctuation and spacing dropped, or None when it does not count:
    too few words, or not prose."""
    text = sentence.strip()
    if not text or sum(c.isalpha() for c in text) < NEAR_MIN_LETTERS * len(text):
        return None
    if any(c in _CODE_CHARS for c in text):
        return None
    words = _NOT_WORD.sub(" ", text.lower()).split()
    return " ".join(words) if len(words) >= NEAR_MIN_WORDS else None


def _near_repeat(tail: str) -> bool:
    if len(tail) < NEAR_MIN_CHARS:
        return False
    keys: list[str] = []
    for i, line in enumerate(tail[-NEAR_WINDOW_CHARS:].split("\n")):
        pieces = _SENTENCE_END.split(line)
        if i == 0:
            # The window opens mid-sentence most likely, so that piece, and a list item or
            # heading that may be cut, is not counted.
            pieces = pieces[1:]
        elif _STRUCTURE_LINE.match(line):
            continue
        keys += [key for piece in pieces if (key := _sentence_key(piece)) is not None]
    if len(keys) < NEAR_MIN_SENTENCES:
        return False
    return len(set(keys)) <= NEAR_MAX_DISTINCT * len(keys)
