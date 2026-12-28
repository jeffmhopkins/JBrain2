"""jerv_prime_spec: the (system, tools) a gateway warm-up sends to prime jerv's turn-one
prefix, and the openai_tools serialization it shares with a real turn's payload. The
invariant under test is that the primed shape tracks a real turn (empty read scope, jerv's
allowlist + extra grant, the same hidden set), so the gateway's --cache-reuse can reuse it.
"""

import ast
import pathlib
from collections.abc import Collection
from typing import Any, cast

from jbrain.agent.agents import AGENTS
from jbrain.agent.priming import jerv_prime_spec
from jbrain.agent.readtools import OPTIONAL_CROP_TOOLS
from jbrain.agent.toolregistry import (
    ON_REQUEST,
    VIDEO_ONLY,
    VIDEO_REPLACED,
    VISION_ONLY,
    VISION_REPLACED,
    ToolRegistry,
)
from jbrain.llm.openai_compat import openai_tools
from jbrain.llm.types import LlmTool

# Both canvas tools and the crop tool ride the same model gate.
# `canvas` is the same tool for every model since FIGURE_TOOL_PLAN F2; crop stays gated.
GATED = OPTIONAL_CROP_TOOLS


class _RecordingRegistry:
    """Records the schemas_for arguments and returns a fixed tool list, so a test can assert
    the prime asks for exactly what a real jerv turn does without building the real registry."""

    def __init__(self, tools: list[LlmTool]):
        self._tools = tools
        self.calls: list[tuple[Any, ...]] = []

    def schemas_for(
        self,
        scopes: Collection[str],
        allow: Collection[str] | None = None,
        extra: Collection[str] = (),
        hidden: Collection[str] = (),
    ) -> list[LlmTool]:
        self.calls.append((tuple(scopes), allow, tuple(extra), tuple(sorted(hidden))))
        return self._tools


def test_openai_tools_serializes_to_the_openai_function_shape() -> None:
    tools = [
        LlmTool(name="web_search", description="Search the web.", input_schema={"type": "object"})
    ]
    assert openai_tools(tools) == [
        {
            "type": "function",
            "function": {
                "name": "web_search",
                "description": "Search the web.",
                "parameters": {"type": "object"},
            },
        }
    ]


async def test_jerv_prime_spec_uses_the_persona_and_a_real_turns_tool_query() -> None:
    tools = [LlmTool(name="web_search", description="d", input_schema={})]
    reg = _RecordingRegistry(tools)
    system, primed = await jerv_prime_spec(cast(ToolRegistry, reg))

    profile = AGENTS["jerv"]
    assert system == profile.prompt
    # Same query a real turn makes (api.agent): empty read scope, jerv's allowlist + extra
    # grant. The canvas pair is hidden, because it is model-gated and no served model was
    # named for this prime.
    (scopes, allow, extra, hidden) = reg.calls[0]
    assert scopes == () and allow == profile.tools and extra == tuple(profile.extra_tools)
    assert set(hidden) == GATED | ON_REQUEST | VIDEO_ONLY | VISION_ONLY
    assert primed == openai_tools(tools)


async def test_jerv_prime_spec_shows_the_canvas_pair_on_a_qualified_model() -> None:
    # A served model on the canvas allowlist hides nothing — the primed tool block matches
    # the turn a real canvas-capable route would send.
    reg = _RecordingRegistry([])
    await jerv_prime_spec(cast(ToolRegistry, reg), "qwen3.8-flash-next-gufo")
    # Only the on-request tools (jstream), which a real turn hides too until named, and
    # analyze_video, analyze_image and compare_images, which a model that watches video and
    # sees pictures itself does not get.
    assert set(reg.calls[0][3]) == set(ON_REQUEST) | VIDEO_REPLACED | VISION_REPLACED


async def test_jerv_prime_spec_hides_the_canvas_pair_on_an_unqualified_model() -> None:
    # An unqualified (or unknown) served model keeps the model-gated pair hidden, exactly
    # as a turn routed to it would.
    reg = _RecordingRegistry([])
    await jerv_prime_spec(cast(ToolRegistry, reg), "gpt-oss-120b")
    assert set(reg.calls[0][3]) == GATED | ON_REQUEST | VIDEO_ONLY | VISION_ONLY


async def test_the_prime_hides_exactly_what_a_chat_turn_on_that_model_hides() -> None:
    # 2026-12-15: watch_video was hidden on every turn of a model without video but primed
    # anyway, so no turn matched the prime: each new chat and each plan step re-read the whole
    # ~50k prefix ("identity_drift: tools" on every turn).
    from jbrain.agent.loop import AgentLoop
    from jbrain.agent.readtools import canvas_hidden_for_model
    from jbrain.llm import local_catalog

    profile = AGENTS["jerv"]
    for served in [*sorted(local_catalog._BY_SERVED), "gpt-oss-120b"]:
        reg = _RecordingRegistry([])
        await jerv_prime_spec(cast(ToolRegistry, reg), served)
        gated = canvas_hidden_for_model(served, profile.tools or frozenset())

        async def provider(gated: frozenset[str] = gated) -> frozenset[str]:
            return gated

        loop = AgentLoop(cast(Any, None), cast(Any, None), hidden_tools_provider=provider)
        # As /chat resolves it (api.agent): a clip only for a model that sees and takes video,
        # watch_video for that one and for a picture-only one that watches as pictures.
        sees = local_catalog.supports_vision(served)
        loop.see_tool_images(sees)
        takes_video = sees and local_catalog.supports_video(served)
        watches = sees and local_catalog.watches_video(served)
        loop.see_tool_videos(takes_video, stills=watches and not takes_video)
        assert set(reg.calls[0][3]) == set(await loop._hidden()), served


# ---- every agent.turn caller must hide what the prime hides -------------------------------
#
# The prime's shape only buys anything if REAL turns send it. `run_stream` builds its tool
# array from `hidden_tools_provider`, so a caller that wires none hides nothing and sends a
# longer array than the prime did — and because `schemas_for` emits alphabetically, `canvas`
# sorts fourth, so the divergence lands ~40 tokens into a ~21k-token tool block. That is not
# one slow turn: the diverged ~30k prompt satisfies `KvPrefixStore`'s prefix-sized guard, so
# the store declines to restore the real prefix, while the WarmKeeper's memo still reads
# primed and declines to re-prime it. The correct prefix is then absent from RAM and
# unrestorable from disk until an eviction or a restart.
#
# `tasks/runner.py` was exactly that caller — every scheduled task and plan continuation.
# A behavioral test would have covered only the caller it was written against, so this is an
# AST scan: the next one fails here until it is wired deliberately.

_SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "jbrain"

# Loops whose persona's allowlist holds NONE of the model-gated trio, so the provider would
# resolve to `None` and change nothing. Exempt by name rather than by inference, because the
# thing that makes them safe is the persona — give one of these a canvas tool and it silently
# becomes the bug this test exists to catch, which is why the reason is written down here
# rather than left to whoever reads the call site next.
_NO_GATED_TOOLS = {
    "wiki/editor.py",  # the wiki editor's own tools; not an agent.turn persona
    "api/intake.py",  # INTAKE_TOOLS, fail-closed to the intake persona
}


def _agent_loop_constructions() -> list[tuple[pathlib.Path, ast.Call]]:
    found: list[tuple[pathlib.Path, ast.Call]] = []
    for path in _SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else func.id
                if isinstance(func, ast.Name)
                else ""
            )
            if name == "AgentLoop":
                found.append((path, node))
    return found


def test_every_agent_loop_is_given_a_hidden_tools_provider() -> None:
    """Omitting it is silent, costs a full prefill on the owner's next turn, and leaves the
    prefix unrecoverable until a restart — so it is not a default anyone should get by
    forgetting. Passing an explicitly-None provider is fine and visible; leaving the keyword
    off entirely is what this catches."""
    calls = _agent_loop_constructions()
    assert calls, "the AST scan found no AgentLoop constructions — the check has rotted"
    missing = [
        f"{path.relative_to(_SRC)}:{call.lineno}"
        for path, call in calls
        if not any(kw.arg == "hidden_tools_provider" for kw in call.keywords)
        and str(path.relative_to(_SRC)) not in _NO_GATED_TOOLS
    ]
    assert not missing, (
        "these build an agent turn that hides nothing, so its tool array diverges from the "
        "primed prefix and re-prefills ~21k tokens: " + ", ".join(missing)
    )


async def test_the_rules_persona_primes_with_its_chat_tools_and_rulebook() -> None:
    from jbrain.agent.agents import TRAVELLER_RULES_ON_REPLY_TOOLS
    from jbrain.agent.priming import DISK_PRIMED_PERSONAS, persona_prompts, prime_inputs
    from jbrain.agent.rpgtools import traveller_rules_prompt

    assert "traveller_rules" in DISK_PRIMED_PERSONAS
    # A misspelled entry would quietly prime the default persona: every one must be a real one.
    assert all(name in AGENTS for name in DISK_PRIMED_PERSONAS)
    reg = _RecordingRegistry([])
    system, _tools, _hidden = await prime_inputs(
        cast(ToolRegistry, reg), "gpt-oss-120b", "traveller_rules"
    )
    assert system == AGENTS["traveller_rules"].prompt
    # The tools of a chat the owner types in, the write included: a new chat opens with those.
    assert reg.calls[0][1] == TRAVELLER_RULES_ON_REPLY_TOOLS

    class _Router:
        def __init__(self) -> None:
            self.asked: list[tuple[str, dict[str, Any]]] = []

        async def context_window(self, task: str, *, slot_role: Any = None) -> int:
            self.asked.append((task, {"slot_role": slot_role}))
            return 262_144

    class _Rules:
        def __init__(self) -> None:
            self.asked: list[tuple[Any, int]] = []

        async def block(self, ctx: Any, window: int) -> str:
            self.asked.append((ctx, window))
            return "## The rulebook, whole"

    async def owner() -> str | None:
        return "o1"

    router, rules = _Router(), _Rules()
    prompt = persona_prompts(router=router, rules=cast(Any, rules), owner_id=owner)
    assert await prompt("archivist", "A") == "A"
    assert await prompt("traveller_rules", "P") == traveller_rules_prompt(
        "P", "## The rulebook, whole"
    )
    assert router.asked[0][0] == "agent.turn"
    assert rules.asked[0][0].principal_id == "o1" and rules.asked[0][1] == 262_144

    async def nobody() -> str | None:
        return None

    unowned = persona_prompts(router=router, rules=cast(Any, rules), owner_id=nobody)
    assert await unowned("traveller_rules", "P") is None
    bookless = persona_prompts(router=router, rules=None, owner_id=owner)
    assert await bookless("traveller_rules", "P") is None


def test_every_chat_persona_is_saved_or_named_as_not_saved_with_a_reason() -> None:
    # The named list this replaced missed the rules persona, and every new rules chat re-read
    # the whole book. Now a persona the owner can pick is saved unless it is named here.
    from jbrain.agent.agents import OWNER_AGENTS, SUBAGENT_PERSONAS
    from jbrain.agent.priming import DISK_PRIMED_PERSONAS, NOT_DISK_PRIMED

    assert {"archivist", "traveller_rules", "teacher"} <= set(DISK_PRIMED_PERSONAS)
    assert all(name in AGENTS for name in NOT_DISK_PRIMED), "a stale exception"
    assert all(reason.strip() for reason in NOT_DISK_PRIMED.values())
    assert not set(DISK_PRIMED_PERSONAS) & set(NOT_DISK_PRIMED)
    for name in OWNER_AGENTS - SUBAGENT_PERSONAS:
        saved = name in DISK_PRIMED_PERSONAS
        assert saved or name in NOT_DISK_PRIMED or AGENTS[name].reads_knowledge_base, name
    assert not set(DISK_PRIMED_PERSONAS) & SUBAGENT_PERSONAS


async def test_jerv_lights_prime_asks_for_its_own_prompt_and_tools() -> None:
    """The watch's prefix (WATCH_APP_PLAN.md W1): jerv light's prompt and its closed list, with
    no read scope, as its spoken turn will send them."""
    from jbrain.agent.agents import JERV_LIGHT_AGENT, JERV_LIGHT_TOOLS
    from jbrain.agent.priming import DISK_PRIMED_PERSONAS, voice_prime_inputs

    tools = [LlmTool(name="web_search", description="d", input_schema={})]
    registry = _RecordingRegistry(tools)
    system, got, _hidden = await voice_prime_inputs(cast(ToolRegistry, registry), None)
    assert system == AGENTS[JERV_LIGHT_AGENT].prompt
    assert got == tools
    [(scopes, allow, extra, _h)] = registry.calls
    assert scopes == () and allow == JERV_LIGHT_TOOLS and extra == ()
    # Engine-opened: primed in its own role by the keeper, never as a chat persona's file.
    assert JERV_LIGHT_AGENT not in DISK_PRIMED_PERSONAS
