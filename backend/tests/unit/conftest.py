"""Unit-test fixtures shared across modules."""

from typing import TYPE_CHECKING

import pytest

from jbrain.api import llm_settings
from jbrain.llm import local_catalog
from tests.unit.legacy_models import LEGACY

if TYPE_CHECKING:
    from collections.abc import Iterator

# Where each retired entry sat in the catalog before the cut, so order-sensitive assertions
# (the settings screen and install prompt list in catalog order) read as they did.
_ORDER = (
    "qwen3-vl-30b",
    "qwen3-vl-30b-q4",
    "llama-4-scout-int4",
    "gpt-oss-120b",
    "nemotron-3.5-lightning-30b",
    "qwen3.8-27b",
    "qwen3.8-27b-q4",
    "qwen3.8-27b-abliterated",
    "qwen3-coder-next",
    "qwen3-coder-next-q8",
    "glm-4.5-air",
    "qwen3-30b-a3b",
    "qwen3.5-0.8b",
    "qwen3.5-4b",
    "llama-3.3-70b",
)


@pytest.fixture
def legacy_models(monkeypatch: pytest.MonkeyPatch) -> "Iterator[None]":
    """The catalog as it stood before the 2026-12-05 cut (`legacy_models.py`): the retired
    standard-engine entries back in, and off the retired list, for tests of the machinery
    that still serves the standard engine. Every derived lookup is rebuilt with it."""
    live = {m.id: m for m in local_catalog.CATALOG}
    legacy = {m.id: m for m in LEGACY}
    both = {**legacy, **live}
    head = tuple(both[i] for i in _ORDER)
    catalog = head + tuple(m for m in local_catalog.CATALOG if m.id not in _ORDER)
    monkeypatch.setattr(local_catalog, "CATALOG", catalog)
    monkeypatch.setattr(local_catalog, "_BY_ID", {m.id: m for m in catalog})
    monkeypatch.setattr(local_catalog, "_BY_SERVED", {m.served_model: m for m in catalog})
    monkeypatch.setattr(
        local_catalog,
        "REASONING_SERVED_MODELS",
        frozenset(m.served_model for m in catalog if m.supports_reasoning),
    )
    monkeypatch.setattr(
        local_catalog,
        "RETIRED_IDS",
        tuple(r for r in local_catalog.RETIRED_IDS if r not in legacy),
    )
    monkeypatch.setattr(llm_settings, "_SERVED_TO_ID", {m.served_model: m.id for m in catalog})
    yield
