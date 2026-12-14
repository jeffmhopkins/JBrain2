"""The picture prompt for a track's cover art (docs/plans/MUSIC_GEN_PLAN.md, "Covers").

Built from the track's own words, its style caption and the opening of its lyrics, with no
model call: the owner asked for a cover on demand, and a second model in the loop would only
spend memory the render itself needs. FLUX.2 [klein] reads plain prose, and is told to draw no
lettering, since a picture model's text comes out garbled."""

from __future__ import annotations

import re

# The klein render core's own cap on what reaches the text encoder is generous; this keeps the
# prompt about the picture, not the whole song.
_STYLE_CHARS = 300
_LYRIC_LINES = 4
_SECTION = re.compile(r"^\s*\[[^\]]*\]\s*$")


def cover_prompt(style: str, lyrics: str, title: str = "") -> str:
    """One paragraph: what the cover depicts, in the music's mood, with no text in it."""
    caption = " ".join(style.split())[:_STYLE_CHARS].strip(" ,")
    lines = [
        " ".join(line.split())
        for line in lyrics.splitlines()
        if line.strip() and not _SECTION.match(line)
    ][:_LYRIC_LINES]
    parts = [
        "Square album cover art, a single striking illustration with rich color and a clear"
        " focal point, in the mood of this music"
    ]
    if title:
        parts.append(f'for a song called "{" ".join(title.split())}"')
    text = " ".join(parts) + (f": {caption}." if caption else ".")
    if lines:
        text += " Its imagery draws on these lyrics: " + " / ".join(lines) + "."
    else:
        text += " An instrumental piece, so show a place or a scene rather than a singer."
    return text + " No text, no letters, no words, no logos anywhere in the image."
