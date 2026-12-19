"""Selectable LLM providers for the runtime settings screen.

The router and env config speak raw "provider:model" specs (TASK_DEFAULTS,
JBRAIN_LLM_TASKS). The settings UI needs a smaller, stable vocabulary: a curated
set of choices with human labels, a "supports reasoning" flag, and a "supports
vision" flag, each mapping to one spec. This module is that mapping — the one
place that knows which specs the UI offers — so the API and the router stay
spec-native while the screen stays id-native. Unknown stored specs reverse-map to
id None so the API can still surface the raw spec rather than crashing.

Every choice is a model on the box (the cloud providers were removed, owner 2026-12-19).
They appear only when local hosting is enabled, and then the list is driven by the
operator's provisioned selection (jbrain.llm.local_catalog).
"""

from collections.abc import Mapping
from dataclasses import dataclass

from jbrain.config import Settings
from jbrain.llm import engine as engines
from jbrain.llm import local_catalog

# The local reasoning models (gpt-oss/GLM/Qwen) honor `reasoning_effort` via llama.cpp.
REASONING_EFFORTS: tuple[str, ...] = ("none", "low", "medium", "high")
# The level a reasoning task with no bucket and no stored pick shows and is activated with.
REASONING_DEFAULT = "low"


def active_local_override(model: local_catalog.LocalModel) -> dict[str, str]:
    """The agent.turn task-override entry that makes `model` the active local chat model:
    its `local:<served>` spec, plus a `reasoning_effort` ONLY when the model can think —
    the exact gating the settings-screen PUT applies (jbrain.api.llm_settings), so a model
    activated by the update one-shot ends up with the same stored shape as one picked in
    the UI. The update's `local-activate` writes this under `agent.turn` so a just-installed
    model becomes the box's active model and the WarmKeeper keeps it hot."""
    entry = {"spec": model.spec}
    if model.supports_reasoning:
        entry["reasoning_effort"] = REASONING_DEFAULT
    return entry


@dataclass(frozen=True)
class ProviderChoice:
    id: str
    label: str
    spec: str
    supports_reasoning: bool
    # The vision tasks only offer vision-capable choices; a text-only model is not one.
    # Required (no default) so a new choice must state its vision capability deliberately.
    supports_vision: bool


def _local_choices(settings: Settings, engine: engines.Engine) -> tuple[ProviderChoice, ...]:
    """The local-model choices for the settings screen, or () when local hosting
    is off. Driven by the operator's provisioned selection; an enabled-but-empty
    selection falls back to the single generic escape-hatch choice.

    Only `engine`'s models are offered: a pick of the other engine's model would route to a
    gateway that is down, so Flash-Next is never pickable while the standard engine is active
    (FLASH_NEXT_ENGINE_PLAN §6, F1) and vice versa."""
    if not settings.local_llm_enabled:
        return ()
    provisioned = local_catalog.selected(settings.local_models)
    if not provisioned:
        return (
            ProviderChoice(
                "local", "Local", f"local:{settings.local_llm_model}", False, supports_vision=True
            ),
        )
    models = (m for m in provisioned if engines.parse(m.engine) == engine)
    return tuple(
        ProviderChoice(
            m.id,
            m.label,
            m.spec,
            supports_reasoning=m.supports_reasoning,
            supports_vision=m.supports_vision,
        )
        for m in models
    )


def provider_choices(
    settings: Settings, engine: engines.Engine = engines.STANDARD
) -> tuple[ProviderChoice, ...]:
    """The selectable models in UI order: the local models the operator has enabled. A
    stored override to a model no longer offered (or to a removed cloud provider) reverse-
    maps to None via id_for_spec, so the screen surfaces its raw spec rather than crashing.

    `engine` is the active on-box engine (`settings_store.llm_local_engine_effective`), which
    the async caller reads; the default is the standard gateway every box runs unless switched."""
    return _local_choices(settings, engine)


def _every_choice(settings: Settings) -> tuple[ProviderChoice, ...]:
    """Every engine's choices. For REVERSE mapping a stored pick, which must keep naming its
    model whichever engine serves — the forward list (`provider_choices`) is what is pickable."""
    seen: dict[str, ProviderChoice] = {}
    for engine in engines.ENGINES:
        for choice in provider_choices(settings, engine):
            seen.setdefault(choice.id, choice)
    return tuple(seen.values())


def _by_id(settings: Settings) -> Mapping[str, ProviderChoice]:
    return {c.id: c for c in _every_choice(settings)}


def spec_for_id(settings: Settings, provider_id: str) -> str | None:
    """The "provider:model" spec a UI provider id maps to, or None if unknown."""
    choice = _by_id(settings).get(provider_id)
    return choice.spec if choice else None


def id_for_spec(settings: Settings, spec: str) -> str | None:
    """Reverse map a spec to its UI id; None when no curated choice matches
    (e.g. an env pin to an off-menu model) so callers surface the raw spec."""
    for choice in _every_choice(settings):
        if choice.spec == spec:
            return choice.id
    return None


def supports_reasoning(settings: Settings, provider_id: str) -> bool:
    choice = _by_id(settings).get(provider_id)
    return bool(choice and choice.supports_reasoning)


def supports_vision_for_spec(settings: Settings, spec: str, engine: engines.Engine) -> bool:
    """Whether the model behind a raw "provider:model" spec is vision-capable.

    Prefers a curated choice (the UI's authoritative flag); for an off-menu spec —
    an env pin or a local model not in the provisioned selection — falls back to the
    catalog. Unknown/malformed → False (fail closed: never claim a capability we can't
    confirm).

    `engine` is the active engine, explicit because this is module-level: a local spec of the
    other engine is judged as the model it is remapped onto (Flash-Next sees images even when
    the stored pick was text-only gpt-oss — plan §4c)."""
    provider, _, model = spec.partition(":")
    if provider == local_catalog.LOCAL_PROVIDER:
        spec = f"{provider}:{local_catalog.remap_for_engine(model, engine) or model}"
    for choice in _every_choice(settings):
        if choice.spec == spec:
            return choice.supports_vision
    provider, _, model = spec.partition(":")
    if provider == local_catalog.LOCAL_PROVIDER:
        cat = local_catalog.get(model)
        return bool(cat and cat.supports_vision)
    return False
