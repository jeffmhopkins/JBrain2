"""Spot a streamed generation stuck repeating itself.

The owner's chat on a pooled local model runs to its slot's room (`fill_slot`), so a model
caught in a loop would otherwise generate until the slot is full: hours on a 1M slot, with the
stuck-turn watchdog never firing because tokens keep arriving. Two signs of a loop are watched.

An exact loop: the tail of the stream equals itself shifted by one period. Output that IS one
block repeated is stopped whatever the intent: a blank base64 image, a table of identical empty
rows, "write this line 500 times".

A near loop: the same few sentences coming round again with small changes between them, in a
different order, with different punctuation or spacing, or with a short new aside wedged in.
That is how a thinking trace that keeps reconsidering looks, and it is never periodic character
for character, so the exact check alone let it run to the end of the slot (2026-12-11). Sentences
are compared after case, punctuation and spacing are dropped; a sentence must hold a few words
and read as prose, so markup and data rows never count, and digits are kept, so numbered cases
whose numbers differ stay distinct.

Repetitive output whose lines differ (an SVG's shapes at changing coordinates, numbered cases,
real data) passes both. The trade is accepted; only the owner's chat is watched, and the owner can
ask again. Tool-call arguments are not streamed as parts, so a loop inside one is not seen here;
it runs until the call's arguments end, the slot fills, or the owner presses Stop.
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
# It needs at least this many counted sentences before it judges at all...
NEAR_MIN_SENTENCES: Final = 12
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
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")
_NOT_WORD = re.compile(r"[^\w]+")


class RepetitionWatch:
    """Feed it every streamed slice; `looping` turns True once the tail is one block repeated,
    or the same few sentences over and over."""

    def __init__(self) -> None:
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
            exact = len(self._tail) >= WINDOW_CHARS + MIN_PERIOD and _periodic(self._tail)
            self.looping = exact or _near_repeat(self._tail)
        return self.looping


def _periodic(tail: str) -> bool:
    window = tail[-WINDOW_CHARS:]
    for period in range(MIN_PERIOD, min(MAX_PERIOD, len(tail) - WINDOW_CHARS) + 1):
        if tail[-WINDOW_CHARS - period : -period] == window:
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
    # The window's first piece is most likely cut mid-sentence, so it is not counted.
    pieces = _SENTENCE_END.split(tail[-NEAR_WINDOW_CHARS:])[1:]
    keys = [key for piece in pieces if (key := _sentence_key(piece)) is not None]
    if len(keys) < NEAR_MIN_SENTENCES:
        return False
    return len(set(keys)) <= NEAR_MAX_DISTINCT * len(keys)
