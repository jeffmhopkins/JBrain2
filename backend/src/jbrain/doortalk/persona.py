"""The door agent: not jerv, and holding no tools (DOOR_TALK_PLAN.md §6).

Each turn it is handed the conversation so far, the visitor's words fenced as untrusted
data, and answers with JSON: what to say, whether the conversation is over, and anything
the owner should hear now. The code does the speaking, the listening and the alerting, so
whatever a visitor talks it into, the most it can do is say a sentence back.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from jbrain import model_calls
from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.llm.promptfile import load_prompt

TASK = "door.reply"
_PROMPT = load_prompt(Path(__file__).parent / "prompts" / "door_reply.prompt")
_MAX_TOKENS = 400
MAX_SAY_CHARS = 300
MAX_TELL_CHARS = 200

# The first thing said at the door, fixed rather than generated: the recording notice must
# be said every time, in these words (owner, 2026-12-22; DOOR_TALK_PLAN.md §8).
GREETING = "Hi, I'm the house's assistant. This conversation is recorded. How can I help you?"
# Said when the agent fails, so the visitor is never left in silence.
FALLBACK_SAY = "Sorry, I didn't catch that. Could you say it again?"
GOODBYE = "Thanks for stopping by. Goodbye."

SCHEMA = {
    "type": "object",
    "properties": {
        "say": {"type": "string"},
        "end": {"type": "boolean"},
        "tell_owner": {"type": "string"},
    },
    "required": ["say", "end", "tell_owner"],
    "additionalProperties": False,
}

Who = Literal["jerv", "visitor", "owner"]


@dataclass(frozen=True)
class Line:
    who: Who
    text: str


@dataclass(frozen=True)
class DoorReply:
    say: str
    end: bool
    tell_owner: str


class Completer(Protocol):
    """The LLM adapter's one call the door agent makes (`LlmRouter.complete`)."""

    async def complete(
        self,
        task: str,
        *,
        system: str,
        user_text: str,
        json_schema: dict[str, Any] | None = None,
        max_tokens: int = ...,
        effort_override: str | None = None,
    ) -> Any: ...


def _clip(text: str, cap: int) -> str:
    words = " ".join(text.split())
    return words if len(words) <= cap else words[: cap - 1].rstrip() + "…"


def parse_reply(raw: str) -> DoorReply | None:
    """The agent's JSON, or None for anything else. Text around the object is tolerated."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        body = json.loads(raw[start : end + 1])
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    say, done, tell = body.get("say"), body.get("end"), body.get("tell_owner")
    if not isinstance(say, str):
        return None
    return DoorReply(
        say=_clip(say, MAX_SAY_CHARS),
        end=done is True,
        tell_owner=_clip(tell, MAX_TELL_CHARS) if isinstance(tell, str) else "",
    )


def render(lines: Sequence[Line]) -> str:
    """The conversation as the agent reads it. Only the visitor's words are fenced: the rest
    is what the house itself said."""
    out = []
    for line in lines:
        if line.who == "visitor":
            out.append(
                f'Visitor:\n<{FEED_TAG} source="door-visitor">\n'
                f"{neutralize_boundary(line.text)}\n</{FEED_TAG}>"
            )
        elif line.who == "owner":
            out.append(f"The owner (speaking themselves): {line.text}")
        else:
            out.append(f"You: {line.text}")
    out.append("Your answer, as JSON:")
    return "\n\n".join(out)


async def door_reply(router: Completer, lines: Sequence[Line], *, ref: str) -> DoorReply:
    with model_calls.about(
        activity=model_calls.ASSISTANT, kind="Door", ref=ref, purpose="Answering the door"
    ):
        result = await router.complete(
            TASK,
            system=_PROMPT.render(),
            user_text=render(lines),
            json_schema=SCHEMA,
            max_tokens=_MAX_TOKENS,
            # A visitor waits at the camera for one line of JSON, which needs no thought; at
            # the engine's one level a trace would fill the cap and every reply be the fallback.
            effort_override="none",
        )
    text = getattr(result, "text", "") or ""
    reply = parse_reply(text)
    return reply if reply is not None else DoorReply(FALLBACK_SAY, False, "")
