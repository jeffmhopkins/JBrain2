"""The picture prompt for a track's cover art (docs/plans/MUSIC_GEN_PLAN.md, "Covers").

Built from the track's own words, its style caption and the opening of its lyrics, with no
model call: the owner asked for a cover on demand, and a second model in the loop would only
spend memory the render itself needs.

FLUX.2 [klein] has no negative prompt, and it draws any sentence it is shown as lettering on the
picture: the first covers quoted lyric lines and came back with those lines scrawled across the
sky (owner, 2026-12-14: "cover art needs to say no text"). So the lyrics and title reach it only
as loose subject words, never as a quoted line, and the frame is a painting, not an "album
cover", which the model knows as a thing with a title on it."""

from __future__ import annotations

import re

# The klein render core's own cap on what reaches the text encoder is generous; this keeps the
# prompt about the picture, not the whole song.
_STYLE_CHARS = 300
_LYRIC_LINES = 4
_SUBJECT_WORDS = 14
# What the owner may type as a change to a cover, the RPG portrait edit's own cap.
COVER_EDIT_MAX = 600
_SECTION = re.compile(r"^\s*\[[^\]]*\]\s*$")
_WORD = re.compile(r"[a-z][a-z'-]{2,}")
# Words that name no thing to paint. Short ones (under three letters) never pass `_WORD`.
_FILLER_WORDS = """
    the and but for nor yet with without into onto upon from that this these those there
    their they them then than when where while what which who whom whose why how all any
    are was were been being have has had does did doing just only very really too also
    our ours your yours his her hers its it's i'm you're we're they're don't can't won't
    ain't gonna wanna gotta let let's over under down out off again ever never every
    each some such not now here more most much many like little make made can could
    will would shall should may might must one two get got going come came goes say
    said see saw know knew feel felt want need take took give gave keep kept tell told
    yeah ooh hey whoa la-la na-na
"""
_FILLER = frozenset(_FILLER_WORDS.split())


def _subjects(lyrics: str, title: str) -> list[str]:
    """The title's and opening lines' content words, deduplicated, in the order sung."""
    lines = [line for line in lyrics.splitlines() if line.strip() and not _SECTION.match(line)][
        :_LYRIC_LINES
    ]
    seen: list[str] = []
    for word in _WORD.findall(" ".join([title, *lines]).lower()):
        word = word.strip("'-")
        if word and word not in _FILLER and word not in seen:
            seen.append(word)
    return seen[:_SUBJECT_WORDS]


def cover_prompt(style: str, lyrics: str, title: str = "") -> str:
    """One paragraph: what the cover depicts, in the music's mood, with no text in it."""
    caption = " ".join(style.split())[:_STYLE_CHARS].strip(" ,")
    text = (
        "A square painted illustration with rich color and a clear focal point, a purely"
        " pictorial scene in the mood of this music"
    )
    text += f" ({caption})." if caption else "."
    subjects = _subjects(lyrics, title)
    if subjects:
        text += " The scene shows " + ", ".join(subjects) + "."
    elif lyrics.strip():
        text += " Show a place or a scene that fits the song."
    else:
        text += " An instrumental piece, so show a place or a scene rather than a singer."
    return (
        text + " Every surface is plain and unmarked: the sky, signs, banners, books and the edges"
        " of the picture carry no writing, lettering, captions, numbers, symbols or logos."
    )


def cover_edit_prompt(change: str) -> str:
    """The owner's typed change, held to the same rule: an edit must not add lettering either."""
    return f"{' '.join(change.split())}. Keep the picture free of any writing or lettering."
