"""Compacting a long turn's context once, inside the turn (docs/plans/MINECRAFT_BOT_PLAN.md
§B2 "Context").

A turn's context is append-only so the prompt cache holds from step to step: rewriting an
older result would make every later step prefill again. A turn that runs long anyway (a
Minecraft goal of up to 80 verbs) is compacted exactly once, when the context passes
`at_tokens`: its opening message is kept as it was and everything after it is replaced by a
summary of what's done and what's left, merged into that opening message so the context
stays a well-formed conversation that ends on the user's side. After that it is
append-only again, and no second compaction runs: one prefill of the short context, then
the cache holds.

The loop asks `due` before each model call and calls `compact` when it says so
(`AgentLoop.allow_compaction`). What the summary says is the caller's (`summarize`).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace

from jbrain.llm.types import LlmMessage, UserMessage

Summarize = Callable[[Sequence[LlmMessage]], Awaitable[str]]


@dataclass
class InTurnCompaction:
    at_tokens: int
    summarize: Summarize
    done: bool = False

    def due(self, context_tokens: int) -> bool:
        return not self.done and context_tokens >= self.at_tokens

    async def compact(self, messages: Sequence[LlmMessage]) -> list[LlmMessage]:
        """The opening user messages, the last of them carrying the summary. A context
        with nothing after its opening is returned as it was."""
        self.done = True
        head = 0
        while head < len(messages) and isinstance(messages[head], UserMessage):
            head += 1
        if head == 0 or head == len(messages):
            return list(messages)
        summary = await self.summarize(messages)
        opening = messages[: head - 1]
        last = messages[head - 1]
        assert isinstance(last, UserMessage)
        return [*opening, replace(last, text=f"{last.text}\n\n{summary}")]
