"""A card stack's narrated reel (docs/plans/CARD_VALUES_PLAN.md W4): the stack's best cards
counting down to the most valuable, one card a shot with its name and price, and a spoken line
for each, rendered by the box's video renderer from the slideshow recipe.

The renderer keeps every video, and the pictures and speech it is built from, in a chat. The
reel's chat is a real one, opened with a note saying what it holds, so asking jerv there for
music or a longer cut works on the same assets with the chat's own video tools.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

import structlog

from jbrain.agent.chat_images import (
    ImageTooLarge,
    UndecodableImage,
    image_dimensions,
    sniff_image_media_type,
)
from jbrain.cards.repo import Stack, StoredCard
from jbrain.video import narration as speech
from jbrain.video.recipes import build_recipe

log = structlog.get_logger(__name__)

# A countdown longer than this stops being a highlight reel; the share page lists the rest.
MAX_REEL_CARDS = 10
# Portrait, for a phone held up to show someone.
WIDTH, HEIGHT = 1080, 1920
# A shot outlasts its line by this much, so the price sits on screen after it is said.
_AIR_S = 1.4
# The renderer's shortest video.
_MIN_LENGTH_S = 5.0
# The shot length when there is no narration to time it by.
_SILENT_SHOT_S = 3.5

_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}


class ReelError(Exception):
    """The stack cannot make a reel; the message says why, in the owner's words."""


@dataclass(frozen=True)
class ReelPlan:
    cards: tuple[StoredCard, ...]  # in the order shown: the least valuable of them first
    captions: tuple[str, ...]
    lines: tuple[str, ...]
    title: str


Speak = Callable[[list[str]], Awaitable[list[dict[str, Any]]]]


class Blobs(Protocol):
    async def exists(self, sha256: str) -> bool: ...

    async def get(self, sha256: str) -> bytes: ...


def card_name(card: StoredCard) -> str:
    return (card.match.name if card.match else card.name) or "Unknown card"


def money(value: float | None, currency: str | None) -> str:
    if value is None:
        return "Not priced"
    symbol = {"USD": "$", "EUR": "€"}.get(currency or "", "")
    return f"{symbol}{value:,.2f}" if symbol else f"{value:,.2f} {currency}"


def spoken_money(value: float, currency: str | None) -> str:
    """A price the way it is said: whole dollars past ten, since "twelve dollars and forty
    cents" over a card is noise, and the caption shows the cents."""
    unit = "euro" if currency == "EUR" else "dollar"
    if value < 1:
        return f"under a {unit}"
    said = f"{value:.2f}".removesuffix(".00") if value < 10 else f"{round(value):,}"
    return f"about {said} {unit}{'' if said == '1' else 's'}"


def plan_reel(stack: Stack, has_crop: Callable[[StoredCard], bool]) -> ReelPlan:
    """The countdown: the stack's most valuable priced cards that have a picture, shown from
    the least of them up to the top card."""
    top = [c for c in stack.kept if c.value is not None and has_crop(c)][:MAX_REEL_CARDS]
    if not top:
        raise ReelError("No priced card in this stack has a picture to show yet.")
    shown = list(reversed(top))
    n = len(shown)
    # The intro leaves the stack's title out: an automatic one ("Gyarados and 3 more") said
    # aloud reads as a slip, and the title is on screen anyway.
    kept = len(stack.kept)
    if n == 1:
        intro = f"The best of {kept} cards." if kept > 1 else ""
    else:
        intro = f"The top {n} of {kept} cards" if kept > n else f"{n} cards"
        total = stack.total_value
        intro += f", worth {spoken_money(total, 'USD')} in all." if total else "."
    captions: list[str] = []
    lines: list[str] = []
    for i, card in enumerate(shown):
        rank = n - i
        name = card_name(card)
        price = money(card.value, card.currency)
        slab = f" · {card.grade[0]} {card.grade[1]}" if card.grade else ""
        captions.append(f"#{rank} · {name}{slab} · {price}")
        said = f"{name}, {spoken_money(card.value or 0.0, card.currency)}."
        if n == 1:
            line = said
        elif rank == 1:
            line = f"And the top card: {said}"
        else:
            line = f"Number {rank}: {said}"
        lines.append(f"{intro} {line}".strip() if i == 0 else line)
    return ReelPlan(tuple(shown), tuple(captions), tuple(lines), stack.title or "Card values")


async def gather(plan: ReelPlan, blobs: Blobs, speak: Speak | None) -> dict[str, Any]:
    """The renderer's asset manifest: each card's crop as a picture, and the narration spoken
    when there is a voice to speak it (a reel without one is still a reel)."""
    pictures: list[dict[str, Any]] = []
    for i, card in enumerate(plan.cards, 1):
        sha = card.crop_sha256 or ""
        data = await blobs.get(sha)
        media_type = sniff_image_media_type(data)
        if media_type not in _EXT:
            raise ReelError(f"The picture of {card_name(card)} could not be read.")
        try:
            width, height = image_dimensions(data)
        except (ImageTooLarge, UndecodableImage):
            raise ReelError(f"The picture of {card_name(card)} could not be read.") from None
        pictures.append(
            {
                "name": f"p{i}.{_EXT[media_type]}",
                "sha256": sha,
                "media_type": media_type,
                "width": width,
                "height": height,
            }
        )
    spoken: list[dict[str, Any]] = []
    if speak is not None:
        try:
            clips = await speak(list(plan.lines))
        except speech.NarrationError as exc:
            log.warning("cards.reel.narration_failed", error=str(exc))
            clips = []
        spoken = [{"name": f"n{i}.wav", **c} for i, c in enumerate(clips, 1)]
    return {"pictures": pictures, "clips": [], "track": None, "narration": spoken}


def shot_seconds(manifest: dict[str, Any]) -> float:
    """One shot per card, each as long as the longest line plus air, so every line lands on
    its own card (the recipe aims line i at the middle of the i-th of n equal shots)."""
    lines = manifest.get("narration") or []
    if not lines:
        return _SILENT_SHOT_S
    return max(float(n["duration_s"]) for n in lines) + _AIR_S


def reel_page(plan: ReelPlan, manifest: dict[str, Any]) -> tuple[str, float]:
    """The slideshow page and its length. A given length has the recipe place the lines again,
    each at the middle of its own of n equal shots, so line i plays over card i; the start
    written here is only what a line needs for the recipe to play it at all."""
    n = len(plan.cards)
    shot = max(shot_seconds(manifest), _MIN_LENGTH_S / n)
    for i, line in enumerate(manifest["narration"]):
        line["suggested_start_s"] = round(i * shot, 2)
    page = build_recipe(
        "slideshow",
        {
            "order": [p["name"] for p in manifest["pictures"]],
            "captions": list(plan.captions),
            "title": plan.title[:140],
            "fit": "contain",
            "motion": "gentle",
            "transition": "crossfade",
            "seconds": round(shot * n, 2),
            "narration": bool(manifest["narration"]),
        },
        manifest,
        width=WIDTH,
        height=HEIGHT,
    )
    return page.html, page.duration_s


def chat_note(plan: ReelPlan, length_s: float, *, narrated: bool) -> str:
    """The reel chat's opening note: what it holds and what can be asked of it there. It
    leaves the stack's title out (the chat's title names it): a title is often a card name
    read off a photo, and this note is the assistant's own words."""
    n = len(plan.cards)
    cards = "the stack's best card" if n == 1 else f"the stack's top {n} cards counting down"
    voice = "narrated" if narrated else "silent (the voice was not reachable)"
    return (
        f"This chat holds a card reel: {cards}, {round(length_s)} seconds, {voice}. It plays"
        " in Card values when it's done, and Update page there puts it on the stack's share"
        " page. Ask me here to change it: add music, slow it down, or try another look."
    )
