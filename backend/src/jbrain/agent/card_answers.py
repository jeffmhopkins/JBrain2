"""An approval card's tap, carried into the chat as the turn it starts.

A tap on Just once, All chat or Allow answers the card on the box first (the pass, the switch,
the widget's approval); then the PWA starts the turn so Dave carries on. That turn used to post
words in the owner's voice ("Go ahead and read my health statistics in this chat."), a bubble he
never typed (owner, 2026-12-28: "Components that do approvals like this shouldn't actually show
it as a response from me"). Now the PWA names only what was tapped (`card_answer`, a fixed kind,
and for a widget its slug) and the box writes the words, so no client text rides along. The turn
is still the owner's own (the tap is his: `owner_turn` and the gates that read it hold), and the
model still reads the words as his reply. The stored turn is marked `card_answer`, so the chat
draws no bubble for it; the card shows what was chosen instead.
"""

from __future__ import annotations

from typing import Final, Literal

from jbrain.agent.widgets import NAME_RE

CardAnswer = Literal[
    "health_once",
    "health_chat",
    "location_once",
    "location_chat",
    "widget_allow",
    "widget_kept",
    "widget_declined",
    "widget_fix",
]

# The words the turn carries, as the PWA sent them before (so a chat's earlier answers and new
# ones read alike to the model). `{name}` is the widget's slug, never its title: a title may be
# written by a turn that read outside text, and these words count as the owner's.
_WORDS: Final[dict[str, str]] = {
    "health_once": "Go ahead and read my health statistics, just this once.",
    "health_chat": "Go ahead and read my health statistics in this chat.",
    "location_once": "Go ahead and read my location history, just this once.",
    "location_chat": "Go ahead and read my location history in this chat.",
    "widget_allow": "I allowed the widget {name}. Run it.",
    "widget_kept": "Don’t change the widget {name}. Keep what it fetched before.",
    "widget_declined": "Don’t add the widget {name}.",
    # A failed card's *Ask Dave to fix it* (WIDGET_HELPERS_PLAN.md §4.2): `{why}` is the box's
    # own words for the failure (`watchlane.error_words`), never the run's text, which can carry
    # a feed's words.
    "widget_fix": "Fix the widget {name}: {why}.",
}

META_KEY: Final = "card_answer"


class CardAnswerError(ValueError):
    pass


def card_words(kind: str, name: str | None, why: str | None = None) -> str:
    """The turn's words for a tap. A widget's answer needs its slug; nothing else takes one. A
    fix's `why` is the box's, which the caller reads from the widget's last run."""
    words = _WORDS.get(kind)
    if words is None:
        raise CardAnswerError(f"unknown card answer {kind!r}")
    if "{name}" not in words:
        return words
    if name is None or NAME_RE.fullmatch(name) is None:
        raise CardAnswerError("a widget's answer names the widget by its slug")
    return words.format(name=name, why=why or "it isn't drawing right")
