"""Markdown as plain prose, for the places that draw no Markdown: the desk panel and its voice,
and the phone's notifications."""

import re

_FENCE = re.compile(r"```.*?```", re.DOTALL)
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_FOOTNOTE = re.compile(r"\[\^\d+(?:[ \t][^\]\n]{1,40})?\]|\[\d+\]|\[=\d+\]")
_LINE_MARK = re.compile(r"^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s?)", re.MULTILINE)
_INLINE = re.compile(r"[*_`~|]+")
_URL = re.compile(r"https?://\S+")


def speakable(markdown: str, *, stops: bool = True) -> str:
    """An answer as plain prose: what the panel shows and says, and what a phone notification
    shows. Code blocks, links' targets, citation markers and Markdown marks go; a list's items
    become sentences (or, with `stops` off, stay as they are: a reminder's own short words)."""
    s = _FENCE.sub(" ", markdown)
    s = _LINK.sub(r"\1", s)
    s = _FOOTNOTE.sub("", s)
    s = _URL.sub("", s)
    s = _LINE_MARK.sub("", s)
    s = _INLINE.sub("", s)
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    s = " ".join(ln if not stops or ln[-1] in ".!?:;," else f"{ln}." for ln in lines)
    return re.sub(r"\s+", " ", s).strip()
