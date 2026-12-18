"""Gufo's page-cache keep rule and load readiness (GUFO_ENGINE_PLAN G2).

The gufo entry reads its base's Q8 engram from the SSD on every token, so while it is up the
base's folder is in use: no drop site may evict the engram, and its unload drops it."""

import os
import pathlib

import httpx
import pytest

from jbrain.llm import llama_swap_config, local_catalog, local_weights
from jbrain.llm.local_gateway import LocalGatewayClient

GUFO = "qwen4-35b-a3b-q8e-gufo"
BASE = "qwen4-35b-a3b-q8e"


def _gufo() -> local_catalog.LocalModel:
    m = local_catalog.get(GUFO)
    assert m is not None
    return m


def _gw(tmp_path: pathlib.Path, handler: object = None) -> LocalGatewayClient:
    return LocalGatewayClient(
        "http://gw:8080/v1",
        transport=httpx.MockTransport(handler or (lambda r: httpx.Response(200, json={}))),  # type: ignore[arg-type]
        models_dir=str(tmp_path),
    )


def _record(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    for name in (
        "drop_weights_page_cache",
        "drop_weights_page_cache_except_mapped",
        "drop_base_page_cache_keeping_engram",
        "drop_kvslot_page_cache",
    ):
        monkeypatch.setattr(
            local_weights, name, lambda _d, mid, _n=name: calls.append((_n, mid)) or 1.0
        )
    return calls


def test_an_entry_serves_from_its_own_folder_and_its_base() -> None:
    assert local_catalog.served_folders(_gufo()) == (GUFO, BASE)
    base = local_catalog.get(BASE)
    assert base is not None and local_catalog.served_folders(base) == (BASE,)
    assert local_catalog.linked_bases([GUFO, "gpt-oss-120b"]) == {BASE}
    assert local_catalog.linked_bases([BASE]) == set()


def test_the_base_drop_keeps_only_the_engram(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = local_catalog.get(BASE)
    assert base is not None and base.ple_include
    folder = tmp_path / BASE / "UD-Q4_K_XL"
    folder.mkdir(parents=True)
    engram = folder / base.ple_include.replace("*", "Qwen4-35B-A3B-")
    shard = folder / "Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf"
    for f in (engram, shard):
        f.write_bytes(b"\0" * 16)
    opened: list[str] = []
    real_open = os.open
    monkeypatch.setattr(
        local_weights.os, "open", lambda p, *a, **k: opened.append(str(p)) or real_open(p, *a, **k)
    )
    local_weights.drop_base_page_cache_keeping_engram(str(tmp_path), BASE)
    assert opened == [str(shard)]


async def test_the_drop_lever_keeps_the_engram_while_gufo_serves(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    gw = _gw(tmp_path)
    gw._seen_resident.add(_gufo().served_model)
    gw.drop_page_cache([BASE, GUFO])
    assert ("drop_base_page_cache_keeping_engram", BASE) in calls
    assert ("drop_weights_page_cache", BASE) not in calls
    # Gufo's own folder (its shard 2 and the link to shard 1) is load residue.
    assert ("drop_weights_page_cache_except_mapped", GUFO) in calls


async def test_the_drop_lever_drops_the_whole_base_when_gufo_is_down(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    _gw(tmp_path).drop_page_cache([BASE])
    assert ("drop_weights_page_cache", BASE) in calls


async def test_admission_relief_spares_the_engram_of_a_resident_gufo(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    gw = _gw(tmp_path)
    assert await gw._relieve_before_admission("other", {_gufo().served_model})
    assert ("drop_base_page_cache_keeping_engram", BASE) in calls
    assert ("drop_weights_page_cache", BASE) not in calls
    assert ("drop_weights_page_cache", GUFO) not in calls  # resident: its cache may serve


async def test_admission_relief_drops_the_whole_base_when_gufo_is_down(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    assert await _gw(tmp_path)._relieve_before_admission("other", set())
    assert ("drop_weights_page_cache", BASE) in calls


def test_unloading_gufo_drops_the_engram_too(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    _gw(tmp_path)._drop_mapped_residue(_gufo().served_model)
    assert calls == [("drop_weights_page_cache", GUFO), ("drop_weights_page_cache", BASE)]


async def test_a_gufo_load_waits_on_ready_long_enough_for_a_cold_start(
    tmp_path: pathlib.Path,
) -> None:
    seen: list[tuple[str, float | None]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        seen.append((req.url.path, req.extensions.get("timeout", {}).get("read")))
        return httpx.Response(200, json={"choices": [{"message": {"content": ""}}]})

    await _gw(tmp_path, handle).load(_gufo().served_model)
    probes = [(p, t) for p, t in seen if p.endswith(("/health", "/ready"))]
    assert probes == [
        (
            f"/upstream/{_gufo().served_model}/ready",
            llama_swap_config.GUFO_HEALTH_CHECK_TIMEOUT_S + 60.0,
        )
    ]


def test_unloading_the_base_keeps_the_engram_while_gufo_is_up(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _record(monkeypatch)
    gw = _gw(tmp_path)
    gw._seen_resident.add(_gufo().served_model)
    base = local_catalog.get(BASE)
    assert base is not None
    gw._drop_mapped_residue(base.served_model)
    assert calls == [("drop_base_page_cache_keeping_engram", BASE)]


def test_a_gufo_cold_start_is_not_swept_as_abandoned() -> None:
    # The ledger's STARTING backstop must outlast the load's own wait, or a slow first start
    # loses its charge while it is still taking memory.
    from datetime import timedelta

    from jbrain.llm.admission import TTL, Phase

    wait = timedelta(seconds=llama_swap_config.GUFO_HEALTH_CHECK_TIMEOUT_S + 60.0)
    assert TTL[Phase.STARTING] > wait
