"""A second Gufo model for tests, since the box keeps one (owner, 2026-12-30).

The engine's model choice, the install queue and residency all still handle more than one Gufo
entry, and their tests need one that is not installed or not selected. This one is the Qwen4
entry under another id, standalone (no weights base), added to the catalog only while a test
asks for the `alt_gufo_model` fixture."""

from __future__ import annotations

import dataclasses

import pytest

from jbrain.api import llm_settings
from jbrain.llm import local_catalog, slot_roles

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
    add(monkeypatch, alt)
    return alt


# A Flash-Next-shaped pair: the shape both Flash-Next Gufo builds had before they were retired
# (owner, 2026-12-30), kept for the multi-model machinery they exercised. A standalone model on a
# smaller F16-only pool with its own effort levels, MTP head file and engram, and an overlay that
# serves that model's folder with its own Q8 table. Every unit test sees them (`conftest.py`), so
# the engine's model choice, install queues and residency keep the coverage they had; no box
# serves them.
FLASH_ID = "test-gufo-flash"
FLASH_Q8E_ID = "test-gufo-flash-q8e"
FLASH_CTX = 262_144
QWEN38_EFFORT_LEVELS: dict[str, str] = {"low": "low", "medium": "medium", "high": "xhigh"}
QWEN38_TEMPLATE_DEFAULT_EFFORT = "xhigh"
FLASH_POOL = dataclasses.replace(
    slot_roles.FLASH_NEXT_POOL,
    n_ctx=FLASH_CTX,
    cell_choices=(262_144, 393_216, 524_288),
    trial_cells=(),
    slot_choices=(),
)
_FLASH_KV_GB_PER_128K = round(27.5 * local_catalog._KV_REFERENCE_TOKENS / 1024**2, 3)
_FLASH_SIZE_GB = 107.13
_FLASH_FILE_BACKED_GB = 26.82
_FLASH_Q8E_TABLE_GB = 50.67


def flash_entries() -> tuple[local_catalog.LocalModel, local_catalog.LocalModel]:
    qwen4 = local_catalog.get(local_catalog.GUFO_QWEN4_ID)
    assert qwen4 is not None
    flash = dataclasses.replace(
        qwen4,
        id=FLASH_ID,
        label="Test Flash-Next shape (Gufo engine)",
        cache_disk_gb=0.0,
        served_model=FLASH_ID,
        hf_repo="unsloth/Qwen3.8-Flash-Next-GGUF",
        hf_revision="d96201194f103c906994f283f504209dc8d2a10c",
        gguf_include="*UD-Q4_K_XL*.gguf",
        mtp_include="MTP/mtp-Qwen3.8-Flash-Next-shared-Q8_0.gguf",
        engram_include="*UD-Q4_K_XL*-00004-of-00004.gguf",
        quant="UD-Q4_K_XL",
        variant="",
        size_gb=_FLASH_SIZE_GB,
        note="A test-only Gufo entry shaped like Flash-Next.",
        thinking_effort_map=dict(QWEN38_EFFORT_LEVELS),
        template_default_effort=QWEN38_TEMPLATE_DEFAULT_EFFORT,
        context_window=FLASH_CTX,
        native_context_window=FLASH_CTX,
        default_slots=FLASH_POOL.n_slots,
        kv_pool=FLASH_POOL,
        weights_from="",
        own_size_gb=0.0,
        kv_gb_per_128k=_FLASH_KV_GB_PER_128K,
        kv_gb_per_128k_by_type={},
        default_kv_type="",
        runtime_overhead_gb=4.0,
        cache_ram_gb=4.0,
        cache_ram_choices=(),
        file_backed_gb=_FLASH_FILE_BACKED_GB,
        gguf_context_length=FLASH_CTX,
    )
    overlay = dataclasses.replace(
        flash,
        id=FLASH_Q8E_ID,
        label="Test Flash-Next shape · Q8 engram (Gufo engine)",
        served_model=FLASH_Q8E_ID,
        engram_include="",
        ngram_table_include="*engram-Q8_0.gguf_file",
        variant="Q8 engram",
        size_gb=round(_FLASH_SIZE_GB + _FLASH_Q8E_TABLE_GB, 2),
        weights_from=FLASH_ID,
        own_size_gb=_FLASH_Q8E_TABLE_GB,
        file_backed_gb=round(_FLASH_FILE_BACKED_GB + _FLASH_Q8E_TABLE_GB, 2),
    )
    return flash, overlay


def add(monkeypatch: pytest.MonkeyPatch, *models: local_catalog.LocalModel) -> None:
    monkeypatch.setattr(local_catalog, "CATALOG", (*local_catalog.CATALOG, *models))
    monkeypatch.setattr(
        local_catalog, "_BY_ID", {**local_catalog._BY_ID, **{m.id: m for m in models}}
    )
    monkeypatch.setattr(
        local_catalog,
        "_BY_SERVED",
        {**local_catalog._BY_SERVED, **{m.served_model: m for m in models}},
    )
    for m in models:
        # Built from the catalog at import, so the drawer can report the entry loaded.
        monkeypatch.setitem(llm_settings._SERVED_TO_ID, m.served_model, m.id)
    monkeypatch.setattr(
        local_catalog,
        "REASONING_SERVED_MODELS",
        local_catalog.REASONING_SERVED_MODELS
        | {m.served_model for m in models if m.supports_reasoning},
    )
