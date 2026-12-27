"""The tool catalog (TOOL_CATALOG_PLAN.md T3): jerv's core in full, the rest as one line."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from jbrain.agent import tool_catalog as tc
from jbrain.agent.agents import JERV_TOOLS, agent_for_owner_reply
from jbrain.agent.loop import INSIDE_TOOLS, ToolContext
from jbrain.agent.priming import prime_inputs
from jbrain.agent.readtools import TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolguide import ExplainRef
from jbrain.agent.toolregistry import ToolRegistry, load_registry
from jbrain.db.session import SessionContext

# The ceiling on jerv's opening prompt, in characters of persona plus tool descriptions and
# schemas (~3.7 characters a token on Qwen4, so about 62k tokens). Measured at 2026-12-27:
# about 219k. A failure here means the prefix every chat starts from grew: brief the new
# tool (leave it out of CORE), trim, or raise this on purpose with a fresh eval run.
PREFIX_BUDGET_CHARS = 230_000


async def _noop(arguments: dict, ctx: ToolContext) -> str:
    return ""


def _registry() -> ToolRegistry:
    names = [load_tool(p).spec.name for p in TOOLS_DIR.glob("*.tool")]
    return load_registry(TOOLS_DIR, dict.fromkeys(names, _noop))


def _chars(tools: list[Any]) -> int:
    return sum(len(t.description) + len(json.dumps(t.input_schema)) for t in tools)


def _jerv(full: bool = False) -> tuple[str, list[Any]]:
    system, tools, _hidden = asyncio.run(prime_inputs(_registry(), full=full))
    return system, tools


def test_core_and_summaries_name_jerv_tools() -> None:
    assert tc.CORE <= JERV_TOOLS
    assert set(tc.AUTHORED) <= JERV_TOOLS
    assert tc.EXPLAIN in JERV_TOOLS
    # The compute tools stay in full so the model keeps reaching for them.
    assert {"calculate", "run_python"} <= tc.CORE


def test_jerv_is_sent_the_catalog() -> None:
    _system, tools = _jerv()
    _system, full = _jerv(full=True)
    by_name = {t.name: t for t in tools}
    assert tc.EXPLAIN in by_name
    assert tc.EXPLAIN not in {t.name for t in full}
    # Same tools in the same order, every schema exact: only descriptions change.
    assert [t.name for t in tools if t.name != tc.EXPLAIN] == [t.name for t in full]
    for tool in full:
        sent = by_name[tool.name]
        assert sent.input_schema == tool.input_schema
        if tool.name in tc.CORE | tc.CONSTRAINT_CARRIERS:
            assert sent.description == tool.description
        else:
            assert sent.description == tc.summarize(tool)
            assert len(sent.description) <= 200, tool.name
    assert _chars(tools) < _chars(full) * 0.8


def test_a_persona_without_the_explainer_keeps_every_description() -> None:
    registry = _registry()
    allow = (JERV_TOOLS - {tc.EXPLAIN}) & registry.names()
    full = registry.schemas_for((), allow)
    assert all(t.description == registry.get(t.name).as_llm_tool().description for t in full)


def test_a_wildcard_persona_never_gets_the_catalog() -> None:
    registry = _registry()
    curator = agent_for_owner_reply("curator")
    assert curator.tools is None
    for scopes in ((), ("general", "health", "finance", "location")):
        tools = registry.schemas_for(scopes, None, curator.extra_tools)
        assert tc.EXPLAIN not in {t.name for t in tools}
        assert all(t.description == registry.get(t.name).as_llm_tool().description for t in tools)


def test_the_catalog_is_built_the_same_on_every_call() -> None:
    # The keeper's prime, a re-read and the turn all build the list here; a byte of
    # difference costs the whole prefix on a recurrent model.
    assert _jerv() == _jerv()


def test_jervs_opening_prompt_stays_inside_its_budget() -> None:
    system, tools = _jerv()
    assert len(system) + _chars(tools) <= PREFIX_BUDGET_CHARS


def test_reading_a_guide_is_not_outside_text() -> None:
    # A guide is the box's own sidecar; counting it would gate future_task and widget,
    # which the catalog lists in one line, behind an ask card.
    assert tc.EXPLAIN in INSIDE_TOOLS


def test_read_video_says_it_is_the_way_to_change_a_video() -> None:
    # 2026-12-27: under its first sentence "change the caption at 0:42" went to
    # video_assets 3/3.
    assert "caption" in tc.AUTHORED["read_video"]


def _ctx(allowed: set[str]) -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_kind="owner"), scopes=(), agent_tools=frozenset(allowed)
    )


@pytest.fixture
def explain() -> ExplainRef:
    ref = ExplainRef()
    ref.registry = _registry()
    return ref


def test_explain_returns_the_full_text_and_schema(explain: ExplainRef) -> None:
    out = asyncio.run(explain({"name": "weather"}, _ctx({"weather", tc.EXPLAIN})))
    assert explain.registry is not None
    full = explain.registry.get("weather").as_llm_tool()
    assert full.description in out
    assert json.dumps(full.input_schema, ensure_ascii=False) in out


@pytest.mark.parametrize("name", ["weather", "no_such_tool", ""])
def test_explain_refuses_a_tool_this_turn_does_not_hold(explain: ExplainRef, name: str) -> None:
    out = asyncio.run(explain({"name": name}, _ctx({tc.EXPLAIN})))
    assert out.startswith("Refused")


def test_explain_unbound_refuses() -> None:
    out = asyncio.run(ExplainRef()({"name": "weather"}, _ctx({"weather"})))
    assert out.startswith("Refused")


def test_explain_of_itself_points_elsewhere(explain: ExplainRef) -> None:
    out = asyncio.run(explain({"name": tc.EXPLAIN}, _ctx({tc.EXPLAIN})))
    assert "name that tool" in out


def test_jerv_light_is_untouched() -> None:
    profile = agent_for_owner_reply("jerv_light")
    assert tc.EXPLAIN not in (profile.tools or frozenset())
