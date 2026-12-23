"""Source blocks in a shared pad: which lines came from a chat that had read outside text
(docs/archive/SHARED_PADS_PLAN.md "Source blocks").

Summarizing does not wash out a planted instruction, since the model doing the summary is the
one the page was steering, so the box records where a line came from and the model can't
unrecord it. A version's marks are line spans; each change carries them forward by a line diff
against the text it replaced, so a mark follows its lines through any edit, tidy or merge, and
only the owner's Clear mark takes one away.

Pure functions: the pad code computes a version's marks and the database stores them
(`shared_pad_versions.marks`), refusing a marked chat's change that would store none.
"""

from __future__ import annotations

import difflib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import date
from typing import Any

# A read shows a marked span between these, and a loaded top shows PLACEHOLDER in its place.
FENCE = ":::"
PLACEHOLDER = "[marked block from outside the chat; read the pad to see it]"

Mark = dict[str, Any]


def lines(text: str) -> list[str]:
    """A pad's lines, split on newline alone, as the database counts them: `str.splitlines`
    also breaks on \\r, \\u2028 and the like, so a line the database marked would show as two
    in a read, the second plain."""
    out = text.split("\n")
    if out and out[-1] == "":
        out.pop()
    return out


# Breaks other than a newline: a reader may take each for a line of its own, so inside one pad
# line they could draw a fence or a numbered line the box never did.
_BREAKS = str.maketrans({c: " " for c in "\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"})


def one_line_breaks(text: str) -> str:
    """Text with every line break but a newline made a space (a CRLF a newline), so a line
    reads as one line to anyone."""
    return text.replace("\r\n", "\n").translate(_BREAKS)


def marked_lines(marks: Iterable[Mapping[str, Any]]) -> dict[int, str]:
    """Line number (1-based) → the day its text first came in, for every marked line."""
    out: dict[int, str] = {}
    for mark in marks:
        try:
            start, end, day = int(mark["from"]), int(mark["to"]), str(mark["at"])
        except (KeyError, TypeError, ValueError):
            continue
        for n in range(max(1, start), end + 1):
            out[n] = min(day, out.get(n, day))
    return out


def spans(by_line: Mapping[int, str]) -> list[Mark]:
    """Marked lines as spans: neighbours join, keeping the earliest day."""
    out: list[Mark] = []
    for n in sorted(by_line):
        if out and out[-1]["to"] == n - 1:
            out[-1]["to"] = n
            out[-1]["at"] = min(out[-1]["at"], by_line[n])
        else:
            out.append({"from": n, "to": n, "at": by_line[n]})
    return out


def carry(
    sources: Sequence[tuple[str, Sequence[Mapping[str, Any]]]],
    new_text: str,
    *,
    outside: bool,
    today: date | None = None,
) -> list[Mark]:
    """The new text's marks, from the texts it was made from and their marks.

    A line kept as it was keeps its mark; a line rewritten from marked lines stays marked; a
    line inserted inside a marked span joins it. From a chat that has read outside text every
    new or rewritten line is marked too, and only a line kept word for word from an unmarked
    line stays plain. `sources` is the pad's own text for an edit, and each pad's for a merge.
    """
    day = (today or date.today()).isoformat()
    new = lines(new_text)
    # Per new line: the earliest day a source marks it by, and whether some source kept it
    # word for word from a plain line.
    marked: dict[int, str] = {}
    kept_plain: set[int] = set()
    for old_text, old_marks in sources:
        old = lines(old_text)
        old_marked = marked_lines(old_marks)
        matcher = difflib.SequenceMatcher(a=old, b=new, autojunk=False)
        opcodes = matcher.get_opcodes()
        # A marked line the diff takes out and puts back elsewhere has moved, not gone.
        moved = {
            old[n - 1]: old_marked[n]
            for op, i1, i2, _, _ in opcodes
            if op in ("delete", "replace")
            for n in range(i1 + 1, i2 + 1)
            if n in old_marked
        }
        for op, i1, i2, j1, j2 in opcodes:
            if op == "equal":
                for k in range(i2 - i1):
                    at = old_marked.get(i1 + k + 1)
                    if at is None:
                        kept_plain.add(j1 + k + 1)
                    else:
                        marked[j1 + k + 1] = min(at, marked.get(j1 + k + 1, at))
                continue
            # The old lines a rewrite or an insertion touches: for an insertion, the lines on
            # both sides, and it joins only when both are marked (it sits inside a span).
            for j in range(j1 + 1, j2 + 1):
                if (at := moved.get(new[j - 1])) is not None:
                    marked[j] = min(at, marked.get(j, at))
            if op == "insert":
                before, after = old_marked.get(i1), old_marked.get(i1 + 1)
                days = [before, after] if before and after else []
            else:
                days = [old_marked[n] for n in range(i1 + 1, i2 + 1) if n in old_marked]
            if not days:
                continue
            at = min(d for d in days if d)
            for j in range(j1 + 1, j2 + 1):
                marked[j] = min(at, marked.get(j, at))
    if outside:
        for j in range(1, len(new) + 1):
            if j not in kept_plain and j not in marked:
                marked[j] = day
    return spans(marked)


def any_marked(marks: Sequence[Mapping[str, Any]], start: int, end: int) -> bool:
    """Whether any line from `start` to `end` (1-based, inclusive) is marked."""
    return any(start <= n <= end for n in marked_lines(marks))


def label(day: str) -> str:
    try:
        when = date.fromisoformat(day)
    except ValueError:
        return f"{FENCE}from outside the chat"
    return f"{FENCE}from outside the chat · {when.strftime('%b')} {when.day}"


def top(text: str, marks: Sequence[Mapping[str, Any]], count: int) -> str:
    """A pad's first `count` lines with each marked span shown only as PLACEHOLDER, so loading
    a top neither carries a source block into every turn nor counts as reading one."""
    by_line = marked_lines(marks)
    out: list[str] = []
    for n, line in enumerate(lines(text)[:count], start=1):
        if n not in by_line:
            out.append(line)
        elif n - 1 not in by_line or not out or out[-1] != PLACEHOLDER:
            out.append(PLACEHOLDER)
    return "\n".join(out)


def fenced(rows: Sequence[tuple[int, str]], marks: Sequence[Mapping[str, Any]]) -> list[str]:
    """Numbered rows (line number, rendered line) with a fence around each marked run, so a
    reader sees which lines were gathered from outside, never as instructions."""
    by_line = marked_lines(marks)
    out: list[str] = []
    inside = False
    for n, row in rows:
        if n in by_line and not inside:
            out.append(label(by_line[n]))
            inside = True
        elif n not in by_line and inside:
            out.append(FENCE)
            inside = False
        out.append(row)
    if inside:
        out.append(FENCE)
    return out


def fence_line(text: str, before: str = "") -> int | None:
    """The first line (1-based) that would read as a fence and is new over `before`, which no
    writer but the box puts in a pad: a written fence could close a real source block early or
    fake a clean one. Counted, so a fence line from before can't be copied in again, while the
    pad that holds one can still be edited."""
    held = Counter(line for line in lines(before) if line.lstrip().startswith(FENCE))
    for n, line in enumerate(lines(text), start=1):
        if line.lstrip().startswith(FENCE):
            if held[line] > 0:
                held[line] -= 1
                continue
            return n
    return None
