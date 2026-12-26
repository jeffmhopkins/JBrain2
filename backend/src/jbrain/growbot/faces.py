"""Whose face is in the creature's newest look (docs/plans/FACE_ID_PLAN.md).

A person on the Voices tab may have a profile photo, and the box keeps SFace's print of the
face in it. When a creature's turn carries a picture, the lane finds the faces in the newest
one (`/faces/prints` in the rapidocr sidecar), scores each against every photo, and adds one
line to the turn saying whose they are, the way the voice line says who spoke. A face that is
only a maybe gets that person's photo after the line, so the creature can look at the two
itself, which is what a vision model is good for once it has been told whom to compare.

The step never holds a turn up for long and never fails one: no photos, no sidecar, a slow
sidecar or a picture it can't read all leave the turn as it came.
"""

from __future__ import annotations

import base64
import binascii
import io
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from PIL import Image, UnidentifiedImageError

from jbrain.growbot.voices import Match, best_face, near_face
from jbrain.vision.rapidocr import FacePrint

# The faces named in one look: a family photo of six is named by its three largest.
MAX_NAMED = 3
# A look is a phone frame of tens of KB; past this it isn't one.
LOOK_MAX_BYTES = 4 * 1024 * 1024
_DATA_URL = re.compile(r"data:image/(?:jpeg|jpg|png|webp);base64,(?P<b64>[A-Za-z0-9+/=\s]+)")

Prints = Callable[[bytes], Awaitable[Sequence[FacePrint]]]
Rank = Callable[[Sequence[float]], Awaitable[list[Match]]]
Photo = Callable[[str], Awaitable[bytes | None]]


@dataclass
class Seen:
    """What the step found, for the call log: names only, never a print or a picture."""

    faces: int = 0
    named: list[str] = field(default_factory=list)
    maybe: list[str] = field(default_factory=list)
    strangers: int = 0

    def row(self) -> dict[str, Any]:
        return {
            "faces": self.faces,
            "named": self.named,
            "maybe": self.maybe,
            "strangers": self.strangers,
        }


def newest_look(messages: list[Any]) -> tuple[int, bytes] | None:
    """The last picture in the last user message, as (that message's index, its bytes)."""
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            return None
        for part in reversed(content):
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            ref = part.get("image_url")
            url = ref.get("url") if isinstance(ref, dict) else ref
            got = _DATA_URL.fullmatch(url) if isinstance(url, str) else None
            if got is None or len(got["b64"]) > LOOK_MAX_BYTES * 4 // 3 + 4:
                return None
            try:
                return i, base64.b64decode(got["b64"], validate=False)
            except (binascii.Error, ValueError):
                return None
        return None
    return None


@dataclass(frozen=True)
class Spot:
    """One face for the line: who it is (a name, a maybe, or no one known) and where."""

    kind: Literal["named", "maybe", "stranger"]
    name: str = ""
    where: str = ""
    across: float = 0.5


def look_size(picture: bytes) -> tuple[int, int] | None:
    """The look's width and height, read from its header; None when it isn't a picture."""
    try:
        with Image.open(io.BytesIO(picture)) as img:
            w, h = img.size
            # The sidecar's decoder turns a picture upright by its orientation tag, so its
            # boxes are in the turned frame: a quarter turn swaps the sides here too.
            if img.getexif().get(0x0112) in (5, 6, 7, 8):
                w, h = h, w
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        return None
    return (w, h) if w > 0 and h > 0 else None


def where(box: tuple[int, int, int, int], size: tuple[int, int] | None) -> tuple[str, float]:
    """Where a face sits in the look, in words, and how far across it is (0 left, 1 right).
    Left and right are the picture's own, as the creature sees it: the page sends the camera's
    frame unflipped, so it agrees with what is in the image whichever eye took it."""
    if size is None:
        return "", 0.5
    w, h = size
    x1, y1, x2, y2 = box
    across = min(1.0, max(0.0, (x1 + x2) / 2 / w))
    tall = (y2 - y1) / h
    side = "on the left" if across < 0.36 else "on the right" if across > 0.64 else "in the middle"
    # A face a third of the frame tall is close to the phone; a tenth of it is across the room.
    depth = ", close up" if tall >= 0.33 else ", farther back" if tall < 0.12 else ""
    return f"{side}{depth}", across


def face_words(spots: list[Spot]) -> str:
    """The line the creature reads, faces left to right. A name comes from the owner's Voices
    tab, which allows letters, digits, spaces and ' - . only, so it carries no instruction."""
    spots = sorted(spots, key=lambda s: s.across)
    maybes = [s for s in spots if s.kind == "maybe"]
    order = ("first", "second", "third")
    bits: list[str] = []
    for s in spots:
        if s.kind == "named":
            bit = f"{s.name}'s face, one you know"
        elif s.kind == "maybe":
            photo = (
                "the next picture"
                if len(maybes) == 1
                else f"the {order[maybes.index(s)]} picture after this"
            )
            bit = f"a face that may be {s.name}'s (their photo is {photo})"
        else:
            bit = "a face you don't know"
        bits.append(f"{bit}, {s.where}" if s.where else bit)
    if not bits:
        return ""
    return (
        "the faces in your newest look: "
        + "; ".join(bits)
        + " (the box's match by face: usually right when it names someone, sometimes"
        + " wrong; a maybe is less sure)"
    )


async def annotate(
    messages: list[Any], *, prints: Prints, rank: Rank, photo: Photo
) -> tuple[list[Any], Seen | None]:
    """The messages with the face line (and any maybe's photo) on the newest look's message,
    and what was found. Unchanged, with None, when there is nothing to say."""
    look = newest_look(messages)
    if look is None:
        return messages, None
    at, picture = look
    faces = list(await prints(picture))[:MAX_NAMED]
    if not faces:
        return messages, None
    seen = Seen(faces=len(faces))
    size = look_size(picture)
    spots: list[Spot] = []
    photos: list[str] = []
    compared = False
    for face in faces:
        ranked = await rank(face.vector)
        if not ranked:
            # No photo taught yet: nobody was compared, so no face is a stranger.
            continue
        compared = True
        named = best_face(ranked)
        near = near_face(ranked)
        said, across = where(face.box, size)
        if named is not None and named.name not in seen.named:
            seen.named.append(named.name)
            spots.append(Spot("named", named.name, said, across))
        elif near is not None and near.name not in seen.maybe and near.name not in seen.named:
            seen.maybe.append(near.name)
            photos.append(near.voice_id)
            spots.append(Spot("maybe", near.name, said, across))
        elif named is None:
            seen.strangers += 1
            spots.append(Spot("stranger", "", said, across))
    if not compared:
        return messages, None
    # The maybes' photos follow the line in the order the line names them, left to right.
    by_name = dict(zip(seen.maybe, photos, strict=True))
    extra: list[dict[str, Any]] = []
    kept: list[str] = []
    for spot in sorted(spots, key=lambda s: s.across):
        if spot.kind != "maybe":
            continue
        jpeg = await photo(by_name[spot.name])
        if jpeg:
            kept.append(spot.name)
            b64 = base64.b64encode(jpeg).decode()
            extra.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            )
    # A maybe whose photo is gone is only a face it doesn't know.
    seen.strangers += len(seen.maybe) - len(kept)
    seen.maybe = [n for n in seen.maybe if n in kept]
    spots = [
        s if s.kind != "maybe" or s.name in kept else Spot("stranger", "", s.where, s.across)
        for s in spots
    ]
    words = face_words(spots)
    msg = messages[at]
    content = [*msg["content"], {"type": "text", "text": words}, *extra]
    out = [*messages[:at], {**msg, "content": content}, *messages[at + 1 :]]
    return out, seen
