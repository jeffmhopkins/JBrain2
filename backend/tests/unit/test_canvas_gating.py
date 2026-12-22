"""Model gating for the figure tools (AGENT_CANVAS_PLAN §7, FIGURE_TOOL_PLAN §4).

Since FIGURE_TOOL_PLAN F2 `canvas` itself stays in every model's tool list (pages work
for any model) and its handler refuses photo figures and shape marks for an unqualified
one (tests/unit/test_canvas_pages.py); the tool list still hides `crop_regions`. The gate
exists because BOTH ungated failure modes are silent. A text-only model draws
blind — it can neither aim at a photo nor check what it drew. An unmeasured *vision*
model is worse: it answers confidently in whatever coordinate base it was trained on,
so every box lands wrong with no error anywhere.
"""

from __future__ import annotations

from typing import Any, cast

import pytest

from jbrain.agent.readtools import (
    CANVAS_MODELS,
    OPTIONAL_CANVAS_TOOLS,
    OPTIONAL_CROP_TOOLS,
    canvas_hidden_for_model,
    canvas_hidden_tools,
    compose_hidden_tools,
)

# Only the crop lane is hidden by the list now; `canvas` is the same tool for every model.
GATED = OPTIONAL_CROP_TOOLS
JERV_LIKE = OPTIONAL_CANVAS_TOOLS | GATED | {"web_search", "analyze_image"}


class _Router:
    def __init__(self, model: str, boom: bool = False):
        self._model = model
        self._boom = boom

    async def effective_spec(self, task: str, spec_override: str | None = None):
        if self._boom:
            raise RuntimeError("gateway unreachable")
        return "local", spec_override or self._model


# --- the pure gate ----------------------------------------------------------


@pytest.mark.parametrize("model", sorted(CANVAS_MODELS))
def test_qualified_models_keep_the_canvas(model: str) -> None:
    assert canvas_hidden_for_model(model, JERV_LIKE) == frozenset()


@pytest.mark.parametrize(
    "model",
    [
        "gpt-oss-120b",  # text-only: canvas tools are useless without vision
        "gpt-oss-120b",  # text-only
        "qwen3-vl-30b-a3b",  # vision, but its base has not been measured
        "local:test-model",  # cloud multimodal, different convention
        None,  # unresolvable
    ],
)
def test_unqualified_models_hide_the_canvas(model: str | None) -> None:
    assert canvas_hidden_for_model(model, JERV_LIKE) == GATED


def test_flash_next_keeps_the_canvas() -> None:
    # The sole engine while it serves: without it there is no photo markup at all.
    assert "qwen3.8-flash-next-gufo" in CANVAS_MODELS


def test_a_persona_without_the_canvas_hides_nothing() -> None:
    # curator never holds it, so its turn must not probe or hide on its behalf.
    assert canvas_hidden_for_model("gpt-oss-120b", frozenset({"search"})) == frozenset()


# --- the router-resolving form ----------------------------------------------


@pytest.mark.asyncio
async def test_resolves_through_the_router() -> None:
    router = _Router("qwen3.8-flash-next-gufo")
    assert await canvas_hidden_tools(cast(Any, router), None, JERV_LIKE) == frozenset()


@pytest.mark.asyncio
async def test_an_override_onto_a_text_model_hides_it() -> None:
    # The owner steering the conversation onto the fast MTP twin must not leave the
    # model drawing blind.
    router = _Router("qwen3.8-flash-next-gufo")
    hidden = await canvas_hidden_tools(cast(Any, router), "gpt-oss-120b", JERV_LIKE)
    assert hidden == GATED


@pytest.mark.asyncio
async def test_a_routing_failure_hides_rather_than_guesses() -> None:
    # Fail closed: an unknown route must not become "draw anyway".
    assert await canvas_hidden_tools(cast(Any, _Router("x", boom=True)), None, JERV_LIKE) == (GATED)


@pytest.mark.asyncio
async def test_no_router_hides_it() -> None:
    assert await canvas_hidden_tools(None, None, JERV_LIKE) == GATED


# --- composition into the per-turn provider ---------------------------------


@pytest.mark.asyncio
async def test_canvas_hiding_yields_a_provider() -> None:
    provider = compose_hidden_tools(GATED)
    assert provider is not None
    assert set(await provider()) == GATED


def test_nothing_to_hide_returns_none() -> None:
    # Keeps the common path allocation-free and byte-identical to before this feature.
    assert compose_hidden_tools(frozenset()) is None
