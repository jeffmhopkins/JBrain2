"""Per-model recommended sampling defaults — the values a model's vendor publishes.

The gap this closes: without it every call inherits the engine default (llama.cpp's
temp 0.8 / top_p 0.95 / top_k 40 / min_p 0.1), which matches NO model's card.
`default_sampling` returns the vendor-recommended bundle for a resolved (provider, model),
which the router applies to every call (jbrain.llm.router) with a per-task `.prompt`
override on top. See docs/reference/MODEL_PROMPTING.md for the sourcing and the full
comparison table.

The values live on the catalog entry (jbrain.llm.local_catalog.LocalModel) as `sampling`
and, for a hybrid reasoner whose card splits thinking vs non-thinking, `sampling_thinking`
— the same single source of truth as the rest of the model's serving facts. The client
(jbrain.llm.openai_compat) maps the knobs onto llama.cpp's names.
"""

from __future__ import annotations

from jbrain.llm import local_catalog
from jbrain.llm.types import Sampling

_EMPTY = Sampling()


def _thinking_active(model: local_catalog.LocalModel, reasoning_effort: str | None) -> bool:
    """Whether this local model is generating a thinking trace for this call — which
    picks `sampling_thinking` over `sampling` for a hybrid whose card splits the two.

    A hybrid reasoner (enable_thinking toggle) thinks unless it was explicitly turned
    OFF (`reasoning_effort == "none"`): the medium bucket sends None to let the model
    use its native default, which for these Qwen hybrids is thinking-on. A non-hybrid
    reasoner (gpt-oss/GLM) only thinks when an effort level is actually set."""
    if model.hybrid_thinking:
        return reasoning_effort != "none"
    return reasoning_effort not in (None, "none")


def default_sampling(provider: str, model: str, reasoning_effort: str | None) -> Sampling:
    """The vendor-recommended sampling bundle for the resolved (provider, model).

    Empty for anything without a recommendation (a served name outside the catalog) — the caller
    then sends nothing and the engine default stands. `reasoning_effort` selects a hybrid reasoner's
    thinking-mode values when its card differs from its non-thinking ones."""
    if provider != local_catalog.LOCAL_PROVIDER:
        return _EMPTY
    entry = local_catalog.get_by_served(model)
    if entry is None:
        return _EMPTY
    if entry.sampling_thinking is not None and _thinking_active(entry, reasoning_effort):
        return entry.sampling_thinking
    return entry.sampling
