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
from jbrain.agent.session import AgentSessionRepo, is_unnamed
from jbrain.db.session import SessionContext
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

TASK = "session.title"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "session_title.prompt")
# A short title plus a low-tier model's thinking trace.
_MAX_TOKENS = 400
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


async def suggest_title(router: LlmRouter, message: str, *, ref: str) -> str:
    """A title for a chat that opened with `message`, or "" when the model gave nothing."""
    text = message.strip()[:_MESSAGE_CAP]
    if not text:
        return ""
    with model_calls.about(
        activity=model_calls.CHAT, kind="Chat", ref=ref, purpose="Naming a chat"
    ):
        result = await router.complete(
            TASK, system=_PROMPT.render(), user_text=text, max_tokens=_MAX_TOKENS
        )
    return clean_title(result.text or "")


async def title_chat(
    router: LlmRouter,
    sessions: AgentSessionRepo,
    ctx: SessionContext,
    session_id: str,
    message: str,
) -> str:
    """Name the chat from its opening message; "" when it got no name. The rename happens only
    if the chat is still unnamed when the title lands: an owner who named it meanwhile wins,
    the same one-way door the old tool's handler kept."""
    title = await suggest_title(router, message, ref=session_id)
    if not title:
        return ""
    current = await sessions.get(ctx, session_id)
    if current is None or not is_unnamed(current):
        return ""
    await sessions.rename(ctx, session_id, title)
    return title


def start_title_job(
    job: Awaitable[str], on_titled: Callable[[str], None] | None = None
) -> asyncio.Task[None]:
    """Run a `title_chat` beside the turn and return its task, which the turn may wait on
    briefly so the PWA hears the title before the stream closes. Never raises: a failed
    title only leaves the chat unnamed for the next turn to retry."""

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
