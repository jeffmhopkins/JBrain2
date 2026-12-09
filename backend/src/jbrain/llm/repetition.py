"""Spot a streamed generation stuck repeating itself.

The owner's chat on a pooled local model runs to its slot's room (`fill_slot`), so a model
caught in a loop would otherwise generate until the slot is full: hours on a 1M slot, with the
stuck-turn watchdog never firing because tokens keep arriving. A loop is exact: the tail of the
stream equals itself shifted by one period. Repetitive output whose lines differ (an SVG's shapes
at changing coordinates, numbered cases, real data) is not periodic character for character over
thousands of characters and passes. Output that IS one block repeated is stopped whatever the
intent: a blank base64 image, a table of identical empty rows, "write this line 500 times".
That trade is accepted; only the owner's chat is watched, and the owner can ask again. Tool-call
arguments are not streamed as parts, so a loop inside one is not seen here; it runs until the
call's arguments end, the slot fills, or the owner presses Stop.
"""

from __future__ import annotations

from typing import Final

# How much of the stream's tail must be periodic. Long enough that real prose or markup never
# matches by chance; short enough to stop a loop within a few hundred tokens.
WINDOW_CHARS: Final = 6_000
# The longest repeated block looked for; the window holds at least three of them.
MAX_PERIOD: Final = WINDOW_CHARS // 3
MIN_PERIOD: Final = 1
# How often the tail is checked, in characters streamed since the last check.
CHECK_EVERY: Final = 1_000


class RepetitionWatch:
    """Feed it every streamed slice; `looping` turns True once the tail is one block repeated."""

    def __init__(self) -> None:
        self._tail = ""
        self._since = 0
        self.looping = False

    def feed(self, text: str) -> bool:
        if self.looping or not text:
            return self.looping
        self._tail = (self._tail + text)[-(WINDOW_CHARS + MAX_PERIOD) :]
        self._since += len(text)
        if self._since >= CHECK_EVERY and len(self._tail) >= WINDOW_CHARS + MIN_PERIOD:
            self._since = 0
            self.looping = _periodic(self._tail)
        return self.looping


def _periodic(tail: str) -> bool:
    window = tail[-WINDOW_CHARS:]
    for period in range(MIN_PERIOD, min(MAX_PERIOD, len(tail) - WINDOW_CHARS) + 1):
        if tail[-WINDOW_CHARS - period : -period] == window:
            return True
    return False
