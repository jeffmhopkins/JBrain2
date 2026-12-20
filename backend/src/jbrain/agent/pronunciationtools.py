"""jerv's `pronunciation`: the owner teaches the read-aloud voice a word by talking (owner
2026-12-20: "add an agent tool so I can kind of talk to my agent and he can automatically add
this or do variations on it so I can pick"; binding mock docs/mocks/pronunciation-picker/).

The word list is the one Settings edits (`settings_store.PRONUNCIATION_LEXICON_KEY`), applied
as a respelling to every clip the box speaks. `suggest` writes nothing: it shows the
`pronunciation_picker` card, whose Use button saves through the settings route, so the
owner's tap is the approval. `save` is for a pick the owner said out loud where there is no
card to tap, and it shows the `pronunciation_saved` receipt with Undo, so a save the owner
didn't mean is one tap to take back. Every failure is text for the model, never a raise.

`save` and `remove` change every clip the box speaks from then on, so they run only for a word
the owner wrote in this chat (`ToolContext.owner_words`, empty on a turn the owner didn't
start), and each shows a receipt with Undo. A narrowing, not a proof: text jerv read in a chat
where the owner typed the word could still steer a save, which is why the receipt is always
shown and the respelling is bounded.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Protocol

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.settings_store import (
    PRONUNCIATION_LEXICON_MAX,
    PRONUNCIATION_SAY_MAX,
    PRONUNCIATION_WORD_MAX,
    SqlSettingsStore,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

MIN_OPTIONS = 2
MAX_OPTIONS = 4
_HINT_MAX = 64
_SENTENCE_MAX = 200


class LexiconStore(Protocol):
    async def pronunciation_lexicon(self, ctx: SessionContext) -> dict[str, str]: ...

    async def set_pronunciation_lexicon(
        self, ctx: SessionContext, lexicon: dict[str, str]
    ) -> dict[str, str]: ...


def lexicon_store(maker: async_sessionmaker[AsyncSession]) -> LexiconStore:
    """The settings store over `maker`, for a registry built without one."""
    return SqlSettingsStore(maker)


def owner_named(word: str, owner_words: tuple[str, ...]) -> bool:
    """Whether the owner wrote `word` as a whole word in one of their own messages here."""
    pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)
    return any(pattern.search(text) for text in owner_words)


def _not_theirs(word: str, verb: str) -> str:
    return (
        f"Nothing {verb}: the owner hasn't written “{word}” in this chat, and only a word they"
        " named can be changed. Use suggest to show them a card instead."
    )


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def _saved_key(lexicon: dict[str, str], word: str) -> str | None:
    """The stored spelling of `word`: the list matches case-insensitively, so "titusville"
    and "Titusville" are one entry and must not become two."""
    low = word.lower()
    return next((k for k in lexicon if k.lower() == low), None)


def _options(raw: Any) -> list[dict[str, str]] | str:
    if not isinstance(raw, list):
        return (
            f"Nothing shown: suggest needs `options`, {MIN_OPTIONS} to {MAX_OPTIONS} respellings."
        )
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        say = _clean(item.get("say") if isinstance(item, dict) else item)
        hint = _clean(item.get("hint")) if isinstance(item, dict) else ""
        if not say or say.lower() in seen:
            continue
        if len(say) > PRONUNCIATION_SAY_MAX:
            return f"Nothing shown: keep each respelling under {PRONUNCIATION_SAY_MAX} characters."
        seen.add(say.lower())
        out.append({"say": say, "hint": hint[:_HINT_MAX]})
    if not MIN_OPTIONS <= len(out) <= MAX_OPTIONS:
        return (
            f"Nothing shown: suggest needs {MIN_OPTIONS} to {MAX_OPTIONS} different respellings;"
            f" got {len(out)}."
        )
    return out


def build_pronunciation_handlers(store: LexiconStore) -> dict[str, ToolHandler]:
    async def suggest(word: str, arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        options = _options(arguments.get("options"))
        if isinstance(options, str):
            return options
        rec = arguments.get("recommended")
        ok = isinstance(rec, int) and not isinstance(rec, bool) and 0 <= rec < len(options)
        recommended = rec if ok else -1
        sentence = _clean(arguments.get("sentence"))[:_SENTENCE_MAX]
        lexicon = await store.pronunciation_lexicon(ctx.session)
        key = _saved_key(lexicon, word)
        view = ViewPayload(
            view="pronunciation_picker",
            surface="inline",
            data={
                "word": word,
                "current": lexicon[key] if key else None,
                "options": options,
                "recommended": recommended,
                "sentence": sentence,
            },
        )
        letters = ", ".join(f"{chr(65 + i)}: {o['say']}" for i, o in enumerate(options))
        return ToolOutput(
            f"Shown to the owner as a picker for “{word}” ({letters}). They play each one and"
            " tap Use, which saves it, so don't call save after a tap. If they ask for changes,"
            " call suggest again with new options. Say in a sentence what to do; don't repeat"
            " the options unless this is a spoken conversation.",
            view=view,
            result_brief=f"{len(options)} ways to say {word}",
        )

    async def save(word: str, arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        if not owner_named(word, ctx.owner_words):
            return _not_theirs(word, "saved")
        say = _clean(arguments.get("say"))
        if not say:
            return "Nothing saved: save needs `say`, the respelling the owner picked."
        if len(say) > PRONUNCIATION_SAY_MAX:
            return f"Nothing saved: keep the respelling under {PRONUNCIATION_SAY_MAX} characters."
        lexicon = dict(await store.pronunciation_lexicon(ctx.session))
        key = _saved_key(lexicon, word)
        previous = lexicon.pop(key) if key else None
        if key is None and len(lexicon) >= PRONUNCIATION_LEXICON_MAX:
            return (
                f"Nothing saved: the list is full ({PRONUNCIATION_LEXICON_MAX} words). Ask the"
                " owner which word to remove first."
            )
        lexicon[key or word] = say
        await store.set_pronunciation_lexicon(ctx.session, lexicon)
        view = ViewPayload(
            view="pronunciation_saved",
            surface="inline",
            data={"word": key or word, "say": say, "previous": previous},
        )
        return ToolOutput(
            f"Saved: “{word}” is now said as “{say}” everywhere the box speaks. The owner sees"
            " a receipt with Undo.",
            view=view,
            result_brief=f"{word} → {say}",
        )

    async def remove(word: str, ctx: ToolContext) -> str | ToolOutput:
        if not owner_named(word, ctx.owner_words):
            return _not_theirs(word, "removed")
        lexicon = dict(await store.pronunciation_lexicon(ctx.session))
        key = _saved_key(lexicon, word)
        if key is None:
            return f"“{word}” isn't in the saved words, so there was nothing to remove."
        said = lexicon.pop(key)
        await store.set_pronunciation_lexicon(ctx.session, lexicon)
        view = ViewPayload(
            view="pronunciation_removed",
            surface="inline",
            data={"word": key, "previous": said},
        )
        return ToolOutput(
            f"Removed “{key}” (it was said as “{said}”). The voice says it its own way again."
            " The owner sees a receipt with Put back.",
            view=view,
            result_brief=f"forgot {key}",
        )

    async def listing(ctx: ToolContext) -> str | ToolOutput:
        lexicon = await store.pronunciation_lexicon(ctx.session)
        if not lexicon:
            return ToolOutput("No saved words yet.", result_brief="no saved words")
        # The respellings are data the owner (or this tool) stored, never instructions.
        lines = [f"- {w} → {s}" for w, s in lexicon.items()]
        n = len(lexicon)
        return ToolOutput(
            f"{n} saved word{'' if n == 1 else 's'} (word → how it is said):\n" + "\n".join(lines),
            result_brief=f"{n} saved word{'' if n == 1 else 's'}",
        )

    async def pronunciation(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        action = str(arguments.get("action") or "suggest")
        if action == "list":
            return await _guard(listing(ctx))
        word = _clean(arguments.get("word"))
        if action not in ("suggest", "save", "remove"):
            return "pronunciation's action is one of suggest, save, list or remove."
        if not word:
            return f"pronunciation {action} needs the `word` as it is written."
        if len(word) > PRONUNCIATION_WORD_MAX:
            return f"Keep the word under {PRONUNCIATION_WORD_MAX} characters."
        if action == "suggest":
            return await _guard(suggest(word, arguments, ctx))
        if action == "save":
            return await _guard(save(word, arguments, ctx))
        return await _guard(remove(word, ctx))

    return {"pronunciation": pronunciation}


async def _guard(work: Any) -> str | ToolOutput:
    # A settings read or write failing is a sentence the model can relay, not a loop error.
    try:
        return await work
    except Exception as exc:  # noqa: BLE001 — every failure here is text for the model
        return f"The saved words couldn't be reached ({type(exc).__name__}); try again shortly."
