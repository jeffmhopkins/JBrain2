"""Masking personal details in every line of the report that quotes a conversation.

The report is written to be pasted into a cloud model, so anything that quotes a logged
conversation passes through here first: email addresses, phone numbers, card and account
numbers, street addresses, coordinates, IP addresses, secrets (keys, tokens, passwords) and
long opaque strings become placeholders, every link is cut to its host, and so does
every name of a person the knowledge graph knows (each Person entity's name and aliases,
and every person subject). Firewalled conversations are never quoted at all
(`report.py`); this covers the rest, where a name or a number turns up in ordinary chat.

Pattern masking is best effort, not a guarantee: a name the graph has never seen passes
through. It errs toward masking, since a report missing a phone number loses nothing.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

_PATTERNS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    # A link keeps only its host: paths and queries carry capability tokens (intake and share
    # links), signed URLs and search terms, and a bare host is not a link a reader follows.
    (
        re.compile(r"\b(?:https?|ftp)://([^\s/?#)\]>\"']+)[^\s)\]>\"']*", re.IGNORECASE),
        r"[link to \1]",
    ),
    (
        re.compile(
            r"\b(bearer|token|api[_-]?key|password|passwd|secret|authorization|cookie)"
            r"(\s*[:=]\s*|\s+)(?:(?:bearer|basic|token)\s+)?[\"']?[^\s\"',;]{6,}",
            re.IGNORECASE,
        ),
        r"\1=[secret]",
    ),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "[secret]"),
    # Long mixed letter-and-digit strings: keys, tokens, hashes, ids.
    (
        re.compile(r"(?<![\w-])(?=[\w+-]*\d)(?=[\w+-]*[A-Za-z])[\w+-]{32,}={0,2}(?![\w-])"),
        "[token]",
    ),
    # Before the number patterns, which would otherwise eat a longitude's digits. A lone
    # high-precision decimal is masked too: tool args carry "lat" and "lon" as separate keys.
    (re.compile(r"-?\b\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}\b"), "[coordinates]"),
    (re.compile(r"-?\b\d{1,3}\.\d{4,}\b"), "[coordinate]"),
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*"), "[email]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[ssn]"),
    (re.compile(r"(?<![\w+])\+\d[\d ().-]{7,}\d"), "[phone]"),
    # Card numbers and the like: 13-19 digits, optionally grouped by spaces or dashes.
    (re.compile(r"\b(?:\d[ -]?){12,18}\d\b"), "[number]"),
    (
        re.compile(r"(?<![\w.])(?:\+?1[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?![\w])"),
        "[phone]",
    ),
    (
        re.compile(
            r"\b\d{1,6}\s+(?:[A-Z][\w.'-]*\s+){1,4}"
            r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Ct|Court"
            r"|Cir|Circle|Pl|Place|Pkwy|Parkway|Hwy|Highway|Ter|Terrace|Trl|Trail)\b\.?",
            re.IGNORECASE,
        ),
        "[address]",
    ),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "[ip]"),
    # Any other long run of digits: account, member and tracking numbers.
    (re.compile(r"\b\d{9,}\b"), "[number]"),
)
# A name shorter than this is too likely to be a common word or initials to mask safely.
_MIN_NAME: Final = 3
_PERSON: Final = "[person]"


class Scrubber:
    """Masks the patterns above plus the given person names (whole words, any case)."""

    def __init__(self, names: Iterable[str] = ()):
        cleaned = {" ".join(n.split()) for n in names if n and len(n.strip()) >= _MIN_NAME}
        # Whole names first, then each word of a multi-word name, so "Jane Doe" masks as one
        # placeholder and a later bare "Jane" still masks.
        words = {w for n in cleaned for w in n.split() if len(w) >= _MIN_NAME}
        terms = sorted(cleaned | words, key=len, reverse=True)
        self._names = (
            re.compile(
                r"(?<!\w)(?:" + "|".join(re.escape(t) for t in terms) + r")(?!\w)", re.IGNORECASE
            )
            if terms
            else None
        )

    def __call__(self, text: str) -> str:
        if not text:
            return text
        for pattern, placeholder in _PATTERNS:
            text = pattern.sub(placeholder, text)
        if self._names is not None:
            text = self._names.sub(_PERSON, text)
        return text
