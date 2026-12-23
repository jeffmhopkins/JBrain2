"""Stray foreign-script words in an answer: caught as they stream, put back into the answer's
language before the owner sees them.

The local Qwen models occasionally emit a token from the wrong language in the middle of an
English sentence — "I can make it a圣诞-scarfed penguin" (owner, 2026-12-15). The model meant
"Christmas"; the Chinese token simply won the sampling. Nothing upstream can rule it out, so
the answer stream is watched instead: from the first such character the text is held back
until the stretch it sits in ends, then one small one-shot (`script_repair.prompt`, the
`agent.script_repair` task, which follows the chat model in the small slot) says what the
marked words should have been, and the repaired stretch streams on. The owner sees a pause of
a second or so where the slip was, never the slip.

A run is left alone when it is plainly meant: the owner wrote that script themselves, the run
is quoted from something a tool returned, it sits inside a code fence, or the repair model
answers that it was intentional (a translation the owner asked for, a name). Any failure of
the repair keeps the original text: this never breaks or blanks an answer.

Only the text the owner is shown (the streamed answer, and so the persisted one) is repaired.
The round text the next round is sent stays the model's own, as with `loop._ProseBreaks`, so
the engine's cached prefix still matches what it generated."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt
from jbrain.llm.slot_roles import SlotRole

log = structlog.get_logger()

TASK = "agent.script_repair"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "script_repair.prompt")
# A few words of JSON; thinking is off for this call (below).
_MAX_TOKENS = 1024
# The answer is stalled while this runs, so a busy slot must not hold it for long.
_TIMEOUT_S = 8.0
# Slips are rare; a turn that needs more repairs than this is writing that script on purpose,
# and each one is a stall the owner sits through.
_MAX_CALLS = 3
# A held stretch closes once this much clean text follows its last foreign character (or a
# line ends): enough for the repair to see what the slip was part of.
_CLOSE_AFTER = 32
# A stretch that never closes (a whole paragraph in the wrong script) is resolved anyway, so
# the stream never stalls for long.
_HOLD_MAX = 800
# How much already-streamed answer the repair is shown before the stretch.
_CONTEXT_BEFORE = 300
_QUESTION_CAP = 600
_FENCE = "```"
_OPEN, _CLOSE = "⟦", "⟧"

# The scripts Qwen has been seen to slip into, by code-point range. The CJK symbol and
# fullwidth blocks count as the family of whichever CJK script the owner wrote.
_RANGES: tuple[tuple[int, int, str], ...] = (
    (0x0400, 0x052F, "cyrillic"),
    (0x0E00, 0x0E7F, "thai"),
    (0x1100, 0x11FF, "hangul"),
    (0x2E80, 0x2FDF, "han"),
    (0x3000, 0x303F, "cjk"),
    (0x3040, 0x30FF, "kana"),
    (0x3100, 0x312F, "han"),
    (0x3130, 0x318F, "hangul"),
    (0x31A0, 0x31BF, "han"),
    (0x31F0, 0x31FF, "kana"),
    (0x3400, 0x4DBF, "han"),
    (0x4E00, 0x9FFF, "han"),
    (0xA960, 0xA97F, "hangul"),
    (0xAC00, 0xD7FF, "hangul"),
    (0xF900, 0xFAFF, "han"),
    (0xFF00, 0xFFEF, "cjk"),
    (0x20000, 0x3FFFF, "han"),
)
_CJK_FAMILY = frozenset({"han", "kana", "hangul"})

_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"replacements": {"type": "array", "items": {"type": "string"}}},
    "required": ["replacements"],
}

# (passage with the runs marked, how many runs, the owner's question) -> one replacement per
# run in order, or None when the repair gave nothing usable.
Repairer = Callable[[str, int, str], Awaitable[list[str] | None]]


def script_of(ch: str) -> str | None:
    """The watched script `ch` belongs to, or None for anything else (Latin, digits, emoji)."""
    cp = ord(ch)
    if cp < 0x0400:
        return None
    for lo, hi, name in _RANGES:
        if lo <= cp <= hi:
            return name
    return None


def has_foreign(text: str) -> bool:
    return any(script_of(ch) for ch in text)


def scripts_in(text: str) -> frozenset[str]:
    found = {s for s in map(script_of, text) if s}
    if found & _CJK_FAMILY:
        found.add("cjk")
    return frozenset(found)


def foreign_runs(text: str) -> list[tuple[int, int]]:
    """[start, end) spans of consecutive watched-script characters."""
    runs: list[tuple[int, int]] = []
    start = -1
    for i, ch in enumerate(text):
        if script_of(ch):
            if start < 0:
                start = i
        elif start >= 0:
            runs.append((start, i))
            start = -1
    if start >= 0:
        runs.append((start, len(text)))
    return runs


def _merge_runs(text: str, runs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Runs separated only by spaces or punctuation are one phrase: "圣诞 快乐" is one slip,
    and a foreign sentence asks one question of the repair, not one per word."""
    merged: list[tuple[int, int]] = []
    for a, b in runs:
        if merged and not any(ch.isalnum() for ch in text[merged[-1][1] : a]):
            merged[-1] = (merged[-1][0], b)
        else:
            merged.append((a, b))
    return merged


def _mostly_foreign(text: str) -> bool:
    """A stretch written mostly in a watched script is a reply in that language, not a slip."""
    letters = [ch for ch in text if ch.isalpha()]
    return bool(letters) and sum(1 for ch in letters if script_of(ch)) * 2 > len(letters)


def _last_foreign(text: str) -> int:
    for i in range(len(text) - 1, -1, -1):
        if script_of(text[i]):
            return i
    return -1


def make_repairer(
    router: LlmRouter, *, task: str = TASK, spec_override: str | None = None
) -> Repairer:
    """The one-shot that names what each marked run should have said, through the router."""

    async def repair(passage: str, count: int, question: str) -> list[str] | None:
        user_text = (
            f"The owner asked:\n{question[:_QUESTION_CAP]}\n\n"
            f"The reply, with {count} marked run{'s' if count != 1 else ''}:\n{passage}"
        )
        with model_calls.about(
            activity=model_calls.CHAT,
            kind="Answer",
            purpose="Fixing a word in the wrong language",
        ):
            result = await router.complete(
                task,
                system=_PROMPT.render(),
                user_text=user_text,
                json_schema=_SCHEMA,
                max_tokens=_MAX_TOKENS,
                spec_override=spec_override,
                slot_role=SlotRole.SMALL,
                # The answer waits on this inside an 8 s cap, and a word swap needs no thought:
                # it keeps thinking off rather than run at the engine's one level.
                effort_override="none",
            )
        parsed = result.parsed
        if not isinstance(parsed, dict):
            return None
        out = parsed.get("replacements")
        if not isinstance(out, list) or not all(isinstance(r, str) for r in out):
            return None
        return out

    return repair


class ScriptGuard:
    """Watches one turn's streamed answer. `feed` each chunk and send on what it returns;
    `flush` at the end of every model round (the loop's reclassification needs a round's
    streamed text to be exactly that round's)."""

    def __init__(
        self,
        repair: Repairer,
        *,
        owner_text: str,
        question: str,
        sources: Sequence[str] = (),
        enabled: bool = True,
    ):
        self._repair = repair
        # Off, the guard passes every chunk straight through: a hosted model does not slip.
        self._enabled = enabled
        self._calls = 0
        self._allowed = set(scripts_in(owner_text))
        self._question = question
        # Live view of what the turn's tools returned: a run quoted from them is meant.
        self._sources = sources
        self._emitted = ""
        self._held = ""

    async def feed(self, chunk: str) -> str:
        if not self._enabled:
            return chunk
        if self._held:
            self._held += chunk
            if not self._closed():
                return ""
            return await self._release()
        start = self._first_watched(chunk)
        if start < 0:
            self._emitted += chunk
            return chunk
        head, self._held = chunk[:start], chunk[start:]
        self._emitted += head
        if self._closed():
            return head + await self._release()
        return head

    async def flush(self) -> str:
        return await self._release() if self._held else ""

    def _first_watched(self, chunk: str) -> int:
        """The first character outside a code fence in a script the owner has not written, or
        -1. A script the owner writes streams live: holding it would only stall a reply in
        their own language a line at a time."""
        for i, ch in enumerate(chunk):
            script = script_of(ch)
            if (
                script
                and script not in self._allowed
                and (self._emitted + chunk[:i]).count(_FENCE) % 2 == 0
            ):
                return i
        return -1

    def _closed(self) -> bool:
        if len(self._held) >= _HOLD_MAX:
            return True
        after = self._held[_last_foreign(self._held) + 1 :]
        return len(after) >= _CLOSE_AFTER or "\n" in after

    async def _release(self) -> str:
        held, self._held = self._held, ""
        fixed = await self.repair_text(
            held,
            before=self._emitted[-_CONTEXT_BEFORE:],
            in_fence=self._emitted.count(_FENCE) % 2 == 1,
        )
        self._emitted += fixed
        return fixed

    def _meant(self, text: str, a: int, b: int, in_fence: bool) -> bool:
        run = text[a:b]
        if (in_fence + text[:a].count(_FENCE)) % 2 == 1:
            return True
        if scripts_in(run) <= self._allowed:
            return True
        return any(run in source for source in self._sources)

    async def repair_text(self, text: str, *, before: str = "", in_fence: bool = False) -> str:
        """`text` with each unintended foreign run replaced. Never raises; on any failure the
        text comes back unchanged. `in_fence`: `text` starts inside a code fence."""
        if not self._enabled or self._calls >= _MAX_CALLS or _mostly_foreign(before + text):
            return text
        runs = [
            (a, b)
            for a, b in _merge_runs(text, foreign_runs(text))
            if not self._meant(text, a, b, in_fence)
        ]
        if not runs:
            return text
        self._calls += 1
        marked, last = [], 0
        for a, b in runs:
            marked += [text[last:a], _OPEN, text[a:b], _CLOSE]
            last = b
        marked.append(text[last:])
        try:
            replacements = await asyncio.wait_for(
                self._repair(before + "".join(marked), len(runs), self._question),
                timeout=_TIMEOUT_S,
            )
        except Exception:  # noqa: BLE001 — a failed repair keeps the original, never the turn
            log.warning("agent.script_repair_failed", runs=len(runs), exc_info=True)
            # A slot too busy to answer now is busy for the next slip too: stop stalling.
            self._calls = _MAX_CALLS
            return text
        if replacements is None or len(replacements) != len(runs):
            log.warning("agent.script_repair_unusable", runs=len(runs))
            return text
        out, fixed = text, 0
        for (a, b), new in reversed(list(zip(runs, replacements, strict=True))):
            run = text[a:b]
            if new == run:
                # Said to be meant: that script is the turn's to use, so it streams from now on.
                self._allowed |= scripts_in(run)
                continue
            # Still foreign is the model slipping again; long or multi-line is a rewrite, not
            # the word that was meant. Either way keep what was there.
            if has_foreign(new) or "\n" in new or len(new) > 4 * len(run) + 16:
                continue
            out = out[:a] + new + out[b:]
            fixed += 1
        log.info("agent.script_repair", runs=len(runs), fixed=fixed)
        return out
