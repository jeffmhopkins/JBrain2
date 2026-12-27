"""The head-math nudge: a note on jerv's next tool result when a step of a long turn worked out
figures in its thinking and called no compute tool.

Measured on the box (2026-12-27, the owner's "less and less likely to use the compute tools"):
through November every turn whose thinking held long arithmetic also called `calculate` or
`run_python`; after the move to Qwen 4 a third to a half of them did not, and most of those
were build turns (canvas, video, widget) placing pixels and timings by hand. A fresh question
was unaffected — 26 probes of the real prompt and tools called a tool on every sum, 7×8
included — so the prompt's rule is read; it fades deep in a long turn. A rewording tested no
better, so this reminds the model at the moment it drifts instead, on a step that already has
a next round. A one-step answer never has one, so a simple question is never slowed.

Pure: the loop decides where the note goes and records it as the result's model-only suffix,
so a reopened chat replays what jerv read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from jbrain.agent.agents import MATH_TOOLS

# A worked multiplication, division or power with its answer written out: "1797/1444 = 1.244",
# "0.07*3072≈215", "3.986e14 / 2.593e20 = 1.537e-6", "2**16 = 65536". At least one operand needs
# two significant digits, so "2*3 = 6", "800/2 = 400" and a "1/2 = 0.5" aside never count:
# that much mental math is what the prompt allows.
_NUM: Final = r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?"
_WORKED: Final = re.compile(
    # One `\s*` on each side of an optional bracket: two adjacent ones split a long blank run
    # every possible way and go quadratic.
    rf"(?<![\w.,])({_NUM})\s*(?:\*\*|[*/×÷^])\s*(?:\(\s*)?({_NUM})(?:\s*\))?\s*(?:=|≈|~=)\s*-?{_NUM}",
    re.IGNORECASE,
)
#: Worked figures in one step's thinking before it counts as working by hand.
MIN_WORKED: Final = 3
#: Notes in one turn: a reminder that repeats every step is noise the model learns to skip.
MAX_NUDGES: Final = 2
#: Thinking read per step: the newest stretch is where the step decided what to call.
MAX_SCAN_CHARS: Final = 40_000
_EXAMPLE_CHARS: Final = 60


def _counts(operand: str) -> bool:
    mantissa = operand.lower().split("e")[0].replace(",", "")
    # Trailing zeros of a whole number carry no work: 800 is as easy as 8.
    digits = mantissa.replace(".", "") if "." in mantissa else mantissa.rstrip("0")
    return len(digits.lstrip("0")) >= 2


def worked_figures(reasoning: str) -> list[str]:
    """The worked multi-digit products, quotients and powers in a step's thinking."""
    return [
        m.group(0)
        for m in _WORKED.finditer(reasoning)
        if _counts(m.group(1)) or _counts(m.group(2))
    ]


def nudge(reasoning: str, called: Iterable[str], allowed: Iterable[str]) -> str | None:
    """The note for the next tool result, or None: when the step worked `MIN_WORKED` figures by
    hand, called neither compute tool, and this turn holds one of them."""
    if MATH_TOOLS.isdisjoint(allowed) or not MATH_TOOLS.isdisjoint(called):
        return None
    worked = worked_figures(reasoning[-MAX_SCAN_CHARS:])
    if len(worked) < MIN_WORKED:
        return None
    example = " ".join(worked[0].split())[:_EXAMPLE_CHARS]
    return (
        f"[A note from the box: your last step worked out {len(worked)} figures in your"
        f' thinking (such as "{example}"). Put that arithmetic in one run_python call (or'
        " calculate for a single expression) before you use those numbers, and use what it"
        " returns: a figure worked out by hand is the kind that comes out wrong.]"
    )
