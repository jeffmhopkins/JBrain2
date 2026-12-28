"""A chat's title, named by the server after its first message (TOOL_CATALOG_PLAN.md, T1).

jerv used to name its own chat mid-turn with a `name_session` tool. That replaced a separate
`session.title` completion that followed the interactive model and, on a one-slot local box,
evicted jerv's primed prefix for a ~100 s cold prefill. The slot pool now gives one-shots like
this their own small slot (`SlotRole.SMALL`, as `music.title` runs), so the second call no
longer costs the turn anything, and the tool's place in every turn's catalog is freed.

It runs beside the turn, not before it: the reply never waits on a title. A failure leaves the
chat unnamed, which the next turn retries.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import structlog

from jbrain import model_calls
from jbrain.agent.session import AgentSessionRepo
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

TASK = "session.title"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "session_title.prompt")
# A short title plus the model's thinking trace, at the engine's one level, which is Qwen's own
# full thinking unless the owner set it lighter. A cap the trace fills returns no title.
_MAX_TOKENS = 4096
# The subject is in the opening; a pasted document is wasted prefill.
_MESSAGE_CAP = 1500
# A chat title is a short label: longer is clamped, so a flourish still makes a tidy card.
_MAX_LEN = 60
# Held so the loop does not collect a title job before it lands.
_TASKS: set[asyncio.Task[None]] = set()


def clean_title(raw: str) -> str:
    """First line only, any "Title:" label and surrounding quotes and trailing periods peeled
    in either order (`"Roof Quotes".`), capped."""
    head = next((line for line in raw.splitlines() if line.strip()), "")
    if head.strip()[:6].lower() == "title:":
        head = head.strip()[6:]
    for _ in range(len(head) or 1):  # bounded: each pass removes at least one char, or stops
        peeled = head.strip().strip("\"'“”*").rstrip(".")
        if peeled == head:
            break
        head = peeled
    head = " ".join("".join(ch for ch in head if ch.isprintable()).split())
    return head[:_MAX_LEN].strip()


async def suggest_title(
    router: LlmRouter,
    message: str,
    *,
    ref: str,
    spec_override: str | None = None,
    local_only: bool = False,
) -> str:
    """A title for a chat that opened with `message`, or "" when the model gave nothing. A
    chat pinned to a model is titled by that model, so its words never leave for the default
    route (a local-only chat stays on the box)."""
    text = message.strip()[:_MESSAGE_CAP]
    if not text:
        return ""
    with model_calls.about(
        activity=model_calls.CHAT, kind="Chat", ref=f"chat:{ref}", purpose="Naming a chat"
    ):
        result = await router.complete(
            TASK,
            system=_PROMPT.render(),
            user_text=text,
            max_tokens=_MAX_TOKENS,
            spec_override=spec_override,
            # A Brain chat holding a firewalled domain is named on the box, as its turns run.
            local_only=local_only,
        )
    return clean_title(result.text or "")


async def title_chat(
    router: LlmRouter,
    sessions: AgentSessionRepo,
    ctx: SessionContext,
    session_id: str,
    message: str,
    *,
    spec_override: str | None = None,
    local_only: bool = False,
) -> str:
    """Name the chat from its opening message; "" when it got no name. The rename is one
    conditional write that lands only while the chat is still unnamed, so an owner who named
    it while the title was being written wins: the same one-way door the old tool kept."""
    title = await suggest_title(
        router, message, ref=session_id, spec_override=spec_override, local_only=local_only
    )
    if not title:
        return ""
    if not await sessions.rename_if_unnamed(ctx, session_id, title):
        return ""
    return title


def start_title_job(
    job: Awaitable[str], on_titled: Callable[[str], None] | None = None
) -> asyncio.Task[None]:
    """Run a `title_chat` beside the turn. The turn never waits on it: a title that lands
    after the stream closed reaches the PWA through its own delayed reload. Never raises: a
    failed title only leaves the chat unnamed for the next turn to retry."""

    async def run() -> None:
        try:
            title = await job
        except Exception as exc:  # noqa: BLE001 - a title is never worth failing a chat.
            log.info("chat_title.failed", error=repr(exc))
            return
        if title and on_titled is not None:
            on_titled(title)

    task = asyncio.get_running_loop().create_task(run())
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return task
