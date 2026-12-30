"""A second Gufo model for tests, since the box keeps one (owner, 2026-12-30).

The engine's model choice, the install queue and residency all still handle more than one Gufo
entry, and their tests need one that is not installed or not selected. This one is the Qwen4
entry under another id, standalone (no weights base), added to the catalog only while a test
asks for the `alt_gufo_model` fixture."""

from __future__ import annotations

import dataclasses

import pytest

from jbrain.api import llm_settings
from jbrain.llm import local_catalog

ALT_GUFO_ID = "test-gufo-alt"


def alt_entry() -> local_catalog.LocalModel:
    qwen4 = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert qwen4 is not None
    return dataclasses.replace(
        qwen4,
        id=ALT_GUFO_ID,
        served_model=ALT_GUFO_ID,
        label="Test alternate (Gufo engine)",
        weights_from="",
        own_size_gb=0.0,
    )


def install(monkeypatch: pytest.MonkeyPatch) -> local_catalog.LocalModel:
    alt = alt_entry()
    monkeypatch.setattr(local_catalog, "CATALOG", (*local_catalog.CATALOG, alt))
    monkeypatch.setattr(local_catalog, "_BY_ID", {**local_catalog._BY_ID, alt.id: alt})
    monkeypatch.setattr(
        local_catalog, "_BY_SERVED", {**local_catalog._BY_SERVED, alt.served_model: alt}
    )
    # Built from the catalog at import, so the drawer can report the entry loaded.
    monkeypatch.setitem(llm_settings._SERVED_TO_ID, alt.served_model, alt.id)
    monkeypatch.setattr(
        local_catalog,
        "REASONING_SERVED_MODELS",
        local_catalog.REASONING_SERVED_MODELS | {alt.served_model},
    )
    return alt
