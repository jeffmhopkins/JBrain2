"""Prime spec for the interactive `jerv` agent — the (system, tools) a warm-up sends so its
KV prefix matches a real jerv turn's, letting the gateway's `--cache-reuse` make the first
message after a (re)load instant instead of paying the cold persona+tools prefill (the
tens-of-seconds "slow first token" on a big local model).

The shape MUST track a real turn (`jbrain.agent.loop.run_stream`, invoked from
`jbrain.api.agent`): `system` = jerv's persona prompt, `tools` = `schemas_for` over jerv's
allowlist + extra grant with the SAME runtime `hidden` set. Any drift — a tool present in
one and not the other — breaks the leading-prefix match, because under the gateway's
`--jinja` the chat template renders the tool definitions into the prompt's leading tokens.
So both build the tool list the same way, through the same `registry.schemas_for`.

The `hidden` set (the model-gated canvas pair today) is returned alongside so a caller can
detect a FLIP and re-prime: a prime taken with a different hidden set than a later real
turn's silently defeats the reuse. `jerv_prime_inputs` is the raw form the WarmKeeper primes
with via the router (`LlmTool` objects); `jerv_prime_spec` serializes to the OpenAI tool
JSON the gateway warm-up path (`local_gateway`) sends.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection
from typing import Any, Protocol

from jbrain.agent import tool_catalog
from jbrain.agent.agents import (
    AGENTS,
    JERV_LIGHT_AGENT,
    MINECRAFT_DAVE_AGENT,
    OWNER_AGENTS,
    SUBAGENT_PERSONAS,
    TRAVELLER_RULES_AGENT,
    agent_for_owner_reply,
    runs_in_agent_loop,
)
from jbrain.agent.readtools import canvas_hidden_for_model
from jbrain.agent.rpgtools import RulesPrompt, traveller_rules_prompt
from jbrain.agent.toolregistry import ON_REQUEST, ToolRegistry, video_hidden, vision_hidden
from jbrain.db.session import SessionContext
from jbrain.llm import local_catalog
from jbrain.llm.openai_compat import openai_tools
from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import LlmTool

# The interactive persona whose turn-one latency this prewarm targets (the only agent an
# owner sends a cold first message to right after a restart).
JERV = "jerv"

# Personas a new chat opens with but whose prefix no saved file could match, each with why.
# Every other persona the owner can pick is primed and saved (`DISK_PRIMED_PERSONAS`), so a
# persona added later is covered without anyone remembering a list: the rules persona was
# missed by the named list this replaced, and each of its new chats re-read the whole book
# (owner, 2026-12-12). `test_priming` holds every owner persona to one side or the other.
NOT_DISK_PRIMED: dict[str, str] = {
    JERV: "kept warm in its own slot and saved by the keeper's main path",
    "curator": "its tools follow the session's domain scopes, so no one prefix fits a chat",
    MINECRAFT_DAVE_AGENT: "its system prompt carries the chat's player, memory and goals",
    "jmolt": "runs once a night on its own lane, never opened as a chat",
}

# Chat personas whose prefix the keeper also primes ONCE and saves to disk, so a new chat with
# one restores it into the chat slot (~2 s) instead of re-reading it there: the warm slot holds
# jerv's prefix, which another persona's prompt leaves at its first token. Each is sent exactly
# as `prime_inputs` builds it: a profile prompt and tool set fixed at turn assembly, no read
# scope, so the files hold only that prompt and those schemas. Derived: every persona the owner
# can pick that runs in the agent loop and reads no knowledge base (a KB persona's tools follow
# its scopes), minus `NOT_DISK_PRIMED` and the spawnable sub-agents, which run as a research
# fan's children in the research role, so a chat-slot file would never match. The note persona
# is engine-opened and carries the owner's standing instructions. The Traveller rules persona's
# prompt ends with the rulebook, the same for every chat on one model (`PersonaPrompt` adds it);
# its file holds the owner's rulebook text, on the box's own disk beside the chats' files.
DISK_PRIMED_PERSONAS: tuple[str, ...] = tuple(
    sorted(
        name
        for name in OWNER_AGENTS
        if name not in NOT_DISK_PRIMED
        and name not in SUBAGENT_PERSONAS
        and runs_in_agent_loop(name)
        and not AGENTS[name].reads_knowledge_base
    )
)
# The personas whose prompt every chat with them repeats, so a chat turn may keep its start on
# Gufo's SSD (`gufo_cache.fixed_prompt`): never one in `NOT_DISK_PRIMED` but jerv.
FIXED_PROMPT_PERSONAS: frozenset[str] = frozenset({JERV, *DISK_PRIMED_PERSONAS})
# Of those, the ones whose prompt only `PersonaPrompt` can build: with no hook wired the keeper
# skips them, since the bare profile prompt would save a file no chat ever matches.
RUNTIME_PROMPT_PERSONAS: frozenset[str] = frozenset({TRAVELLER_RULES_AGENT})

PersonaPrompt = Callable[[str, str], Awaitable[str | None]]
"""(agent, its profile prompt) -> the system prompt a chat turn of it sends, or None when it
can't be built now (the keeper tries again next tick)."""


class _Windows(Protocol):
    async def context_window(self, task: str, *, slot_role: SlotRole | None = None) -> int: ...


async def jerv_prime_inputs(
    registry: ToolRegistry,
    served_model: str | None = None,
) -> tuple[str, list[LlmTool], frozenset[str]]:
    """The (system prompt, tool objects, hidden set) a warm-up primes jerv's turn-one prefix
    with."""
    return await prime_inputs(registry, served_model, JERV)


async def prime_inputs(
    registry: ToolRegistry,
    served_model: str | None = None,
    agent: str = JERV,
    *,
    on_request: Collection[str] = (),
    full: bool = False,
) -> tuple[str, list[LlmTool], frozenset[str]]:
    """`agent`'s prime prefix: (system prompt, tool objects, hidden set). Mirrors
    `api.agent`'s turn assembly for a persona that reads no knowledge base: an empty read
    scope and the tools of a turn the owner typed (`agent_for_owner_reply`), which is the turn
    a new chat opens with. A prompt that needs runtime text is `PersonaPrompt`'s. `on_request` is
    what a chat already under way was offered besides. `full` is the tool-selection eval's
    baseline: every description in full and no `tool_explain`, a list no turn is sent."""
    profile = agent_for_owner_reply(agent)
    # crop_regions is model-gated (readtools.canvas_hidden_for_model), and this prefix
    # must match the turn's tool block exactly or the KV prefix it primed is useless from
    # the tools block onward. The warm path knows WHICH model it is loading, so the gate
    # is answered exactly rather than guessed; `hidden` is returned so the keeper
    # re-primes if the answer ever flips.
    # ON_REQUEST tools (jstream) are hidden until a turn names them, exactly as
    # AgentLoop._hidden() does, so the primed prefix matches an ordinary turn's.
    # The video tools follow `toolregistry.video_hidden`, as /chat decides it
    # (`AgentLoop.see_tool_videos`): watch_video only for a model that watches video, and
    # analyze_video only for one that does not. Left in here, every turn on a model without
    # video sent one tool fewer than the prime, so no turn ever matched it (2026-12-15: each
    # new chat and each plan step re-read the whole ~50k prefix).
    # The picture tools follow `toolregistry.vision_hidden` the same way.
    sees_images = served_model is not None and local_catalog.supports_vision(served_model)
    watches_video = (
        served_model is not None and sees_images and local_catalog.watches_video(served_model)
    )
    hidden = (
        canvas_hidden_for_model(served_model, profile.tools or frozenset())
        | (ON_REQUEST - frozenset(on_request))
        | video_hidden(watches_video)
        | vision_hidden(sees_images)
    )
    if full:
        hidden |= {tool_catalog.EXPLAIN}
    tools = registry.schemas_for((), profile.tools, profile.extra_tools, hidden)
    return profile.prompt, tools, hidden


async def voice_prime_inputs(
    registry: ToolRegistry,
    served_model: str | None = None,
) -> tuple[str, list[LlmTool], frozenset[str]]:
    """jerv light's prefix, as its spoken turn sends it: its own prompt and three tools. Engine-
    opened, so `DISK_PRIMED_PERSONAS` never lists it; the keeper primes it in its own role."""
    return await prime_inputs(registry, served_model, JERV_LIGHT_AGENT)


async def jerv_prime_spec(
    registry: ToolRegistry,
    served_model: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """The (system prompt, OpenAI tools JSON) the gateway warm-up path sends. The JSON form
    of `jerv_prime_inputs`, serialized through the same `openai_tools` a real turn's payload
    uses so the two shapes can't drift."""
    system, tools, _ = await jerv_prime_inputs(registry, served_model)
    return system, openai_tools(tools)


def persona_prompts(
    *,
    router: _Windows,
    rules: RulesPrompt | None,
    owner_id: Callable[[], Awaitable[str | None]],
) -> PersonaPrompt:
    """The keeper's `PersonaPrompt`: the Traveller rules persona's prompt with the rulebook
    block a chat turn on the default route would get (`api.agent`, the same `RulesPrompt`, the
    same window), every other persona's unchanged. None when the books can't be read, so a
    fallback line is never saved as the persona's prefix."""

    async def prompt(agent: str, persona: str) -> str | None:
        if agent != TRAVELLER_RULES_AGENT:
            return persona
        owner = await owner_id()
        if rules is None or owner is None:
            return None
        window = await router.context_window("agent.turn", slot_role=SlotRole.INTERACTIVE)
        ctx = SessionContext(principal_id=owner, principal_kind="owner")
        return traveller_rules_prompt(persona, await rules.block(ctx, window))

    return prompt
