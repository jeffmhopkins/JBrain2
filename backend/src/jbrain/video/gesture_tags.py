"""Arm gestures scripted into a puppet's lines (docs/plans/PUPPET_GESTURES_PLAN.md G3).

A line carries its gestures as tags before the word they land on, "[wave] Hello there", so the
arms are part of the delivery the way the owner asked ("that movement of the arms and all that
was somehow scripted into the delivery", 2027-01-01). The tags are taken out before the line is
spoken or lip-read, and each is timed to its word's start: by the speech-to-text service's word
times when it answers and its words line up with the script, else by how far into the line's
letters the word falls, which is close enough for an arm that holds for a couple of seconds.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

# The poses `puppet_body` paints. A tag naming anything else is left in the line as written.
NAMES = ("wave", "explain", "point", "shrug", "together")
_TAG = re.compile(r"\[\s*([A-Za-z]+)\s*\]")
_WORD = re.compile(r"[^\w']+")

# (word, start in seconds) as the speech-to-text service heard the line.
HeardWords = Sequence[tuple[str, float]]
WordsFetch = Callable[[bytes], Awaitable[HeardWords]]


@dataclass(frozen=True)
class Scripted:
    """A line with its tags taken out: what is spoken, and each gesture with the index of the
    spoken word it lands on."""

    text: str
    marks: tuple[tuple[int, str], ...] = ()


def split(line: str) -> Scripted:
    """`line` without its gesture tags, and where each one was."""
    marks: list[tuple[int, str]] = []
    out: list[str] = []
    at = 0
    for m in _TAG.finditer(line):
        name = m.group(1).lower()
        if name not in NAMES:
            continue
        # A space where the tag was, so "Hello[wave]there" is still two words, but none
        # before punctuation, which belongs to the word ahead of it.
        after = line[m.end() : m.end() + 1]
        out.append(line[at : m.start()] + ("" if after in ".,!?;:" else " "))
        at = m.end()
        marks.append((len("".join(out).split()), name))
    out.append(line[at:])
    text = " ".join("".join(out).split())
    words = len(text.split())
    # A tag after the last word lands on that word: a gesture after the line is over never shows.
    return Scripted(text, tuple((min(i, max(0, words - 1)), n) for i, n in marks))


def _norm(word: str) -> str:
    return _WORD.sub("", word.lower())


def _by_letters(text: str, index: int, duration_s: float) -> float:
    words = text.split()
    if not words or not text:
        return 0.0
    before = len(" ".join(words[:index])) + (1 if index else 0)
    return duration_s * before / len(text)


def _heard_index(spoken: list[str], heard: list[str]) -> dict[int, int]:
    """Each spoken word that matches a heard one, to its heard index."""
    blocks = SequenceMatcher(a=spoken, b=heard, autojunk=False).get_matching_blocks()
    return {b.a + k: b.b + k for b in blocks for k in range(b.size)}


def timed(
    scripted: Scripted, duration_s: float, heard: HeardWords | None
) -> list[dict[str, object]]:
    """The line's gestures as `[{start, gesture}]`, seconds from the line's start, in order."""
    if not scripted.marks:
        return []
    spoken = [_norm(w) for w in scripted.text.split()]
    heard_words = [(_norm(w), float(s)) for w, s in heard or ()]
    match = _heard_index(spoken, [w for w, _ in heard_words]) if heard_words else {}
    times: list[tuple[float, str]] = []
    for index, name in scripted.marks:
        # A word the service misheard takes the next one it heard right, close by, else the
        # letters.
        near = next((i for i in range(index, min(index + 3, len(spoken))) if i in match), None)
        start = (
            heard_words[match[near]][1]
            if near is not None
            else _by_letters(scripted.text, index, duration_s)
        )
        # Never before the gesture scripted ahead of it: a heard time and a letters guess can
        # cross, and the arms would play out of the script's order.
        floor = times[-1][0] if times else 0.0
        start = round(min(max(floor, start), max(0.0, duration_s)), 3)
        # Two tags on one word: the later one is the gesture.
        times = [t for t in times if t[0] != start] + [(start, name)]
    return [{"start": s, "gesture": n} for s, n in times]
