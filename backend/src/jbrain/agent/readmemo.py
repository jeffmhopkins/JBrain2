"""Answer an exact repeat of a read from the turn's memo (`ToolContext.read_memo`).

A model that loses track of what it already read re-runs the same call, so the repeat is
answered with the same result (nothing it needed is withheld) behind a note that says the call
was made and cannot return anything new this turn. Gmail's reads came first (an archivist turn
made 74 Gmail calls, a quarter of them exact repeats); the Traveller rules persona re-read the
same character sheets up to four times in one chat (tool-use review, 2026-12-07).
"""

from __future__ import annotations

import json

from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput


def memoized(name: str, handler: ToolHandler, *, hint: str) -> ToolHandler:
    """`hint` is what to do instead, in the tool's own terms. Only a ToolOutput is kept: a bare
    string is a usage message or an error, and a transient error must stay retryable."""

    async def run(arguments: dict, ctx: ToolContext) -> str:
        key = name + json.dumps(arguments, sort_keys=True, default=str)
        if (prior := ctx.read_memo.get(key)) is not None:
            return ToolOutput(
                f"[REPEAT: you already made this exact {name} call this turn, and it cannot"
                f" return anything different now. Do not run it again. {hint}]\n\n" + prior,
                result_brief="repeat of an earlier call",
            )
        out = await handler(arguments, ctx)
        if isinstance(out, ToolOutput):
            ctx.read_memo[key] = str(out)
        return out

    return run


def clears_memo(handler: ToolHandler) -> ToolHandler:
    """A write can change what a read returns, so the turn's memo is dropped whenever one
    runs."""

    async def run(arguments: dict, ctx: ToolContext) -> str:
        ctx.read_memo.clear()
        return await handler(arguments, ctx)

    return run
