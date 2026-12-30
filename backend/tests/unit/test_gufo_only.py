"""Gufo is the only on-box engine (owner, 2026-12-21): the standard gateway and the Pooled
(Flash-Next) engine are retired. What every surface relies on — the engine names, the stored
settings, the catalog cut, the switch's refusal and the engine card's report."""

import dataclasses
import runpy
import sys
from typing import Any

import pytest

from jbrain.config import JCODE_DEFAULT_MODEL
from jbrain.llm import engine as engines
from jbrain.llm import local_catalog
from jbrain.llm.engine_switch import EngineSwitcher, SwitchRefused
from tests.alt_gufo import ALT_GUFO_ID, FLASH_ID
from tests.unit.fakes import FakeSettingsStore
from tests.unit.test_engine_switch import _FAST, _deps, _Sup
from tests.unit.test_llm_settings_api import _authed_client, _settings

RETIRED = ("qwen3.5-0.8b", "qwen3.5-4b", "qwen3.8-flash-next", "qwen4-35b-a3b")
GUFO_Q4, BASE = local_catalog.GUFO_QWEN4_ID, "qwen4-35b-a3b-q8e"


# --- the engine names ------------------------------------------------------------------------


def test_gufo_is_the_only_selectable_engine_and_the_default() -> None:
    assert frozenset({engines.GUFO}) == engines.SELECTABLE
    assert engines.GUFO == engines.DEFAULT_ENGINE


@pytest.mark.parametrize("value", ["standard", "flash-next", "gpt-9", None, 3, "gufo"])
def test_any_stored_engine_reads_as_gufo(value: object) -> None:
    assert engines.selectable(value) == engines.GUFO


@pytest.mark.parametrize("value", ["standard", "flash-next", None])
def test_a_retired_name_parses_as_gufo(value: object) -> None:
    assert engines.parse(value) == engines.GUFO


async def test_the_active_engine_cache_reads_a_retired_engine_as_gufo() -> None:
    async def _stale() -> object:
        return "standard"

    assert await engines.ActiveEngine(_stale).get() == engines.GUFO


async def test_the_settings_store_reads_and_writes_gufo_only() -> None:
    store = FakeSettingsStore()
    assert await store.llm_local_engine(None) == engines.GUFO
    assert await store.set_llm_local_engine(None, "standard") == engines.GUFO
    assert await store.set_llm_local_engine_effective(None, "flash-next") == engines.GUFO
    store.values["llm_local_engine_effective"] = "standard"
    assert await store.llm_local_engine_effective(None) == engines.GUFO


# --- the catalog cut -------------------------------------------------------------------------


def test_the_retired_models_are_out_of_the_catalog_and_pruned() -> None:
    ids = {m.id for m in local_catalog.CATALOG}
    for model_id in RETIRED:
        assert model_id not in ids
        assert model_id in local_catalog.retired_ids()
        assert local_catalog.live_pick(model_id) == ""


@pytest.mark.usefixtures("alt_gufo_model")
def test_q8e_is_a_hidden_base_kept_with_the_gufo_qwen4() -> None:
    base = local_catalog.get(BASE)
    assert base is not None
    # It serves nothing, so every engine-filtered reader skips it ...
    assert not base.serves and not local_catalog.listed(base)
    assert base not in local_catalog.engine_models(engines.GUFO)
    assert "Gufo" in base.label
    assert local_catalog.load_blocked_reason(base, engines.GUFO) is not None
    # ... and it still installs and stays with the entry that reads it.
    gufo = local_catalog.get(GUFO_Q4)
    assert gufo is not None and gufo.weights_from == BASE
    assert local_catalog.with_bases([GUFO_Q4]) == [BASE, GUFO_Q4]
    assert local_catalog.linked_bases([GUFO_Q4]) == {BASE}
    assert BASE not in local_catalog.retired_ids()


@pytest.mark.parametrize(
    ("readers", "orphaned"),
    [
        ([], (BASE,)),
        ([BASE], (BASE,)),
        ([ALT_GUFO_ID, FLASH_ID], (BASE,)),
        ([GUFO_Q4], ()),
        ([BASE, GUFO_Q4], ()),
    ],
    ids=["nothing", "base-alone", "other-gufo-models", "reader", "reader-and-base"],
)
def test_a_hidden_base_with_no_reader_is_orphaned(
    readers: list[str], orphaned: tuple[str, ...]
) -> None:
    # A box that ran q8e as the Pooled model and never installed the Gufo Qwen4 holds ~44 GiB
    # that nothing serves and the PWA does not list; the sync retires it.
    assert local_catalog.orphaned_bases(readers) == orphaned


def test_a_listed_base_is_never_orphaned() -> None:
    # The Gufo Flash-Next Q4 is read by its q8e overlay but is a model of its own.
    assert FLASH_ID not in local_catalog.orphaned_bases([])


# runpy re-runs a module already imported, which it warns about.
@pytest.mark.filterwarnings("ignore::RuntimeWarning")
def test_the_orphaned_bases_cli_prints_one_line(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # deploy/local-models-sync.sh reads the prefixed line, space-separated.
    for args, want in (([], BASE), ([GUFO_Q4], "")):
        monkeypatch.setattr(sys, "argv", ["local_catalog", "--orphaned-bases", *args])
        runpy.run_module("jbrain.llm.local_catalog", run_name="__main__")
        assert capsys.readouterr().out == f"orphaned-bases:{want}\n"


def test_every_other_entry_is_a_listed_gufo_model() -> None:
    for m in local_catalog.CATALOG:
        assert m.engine == engines.GUFO, m.id
        if m.id != BASE:
            assert m.serves and local_catalog.listed(m), m.id


def test_code_mode_defaults_to_the_gufo_qwen4() -> None:
    model = local_catalog.get(JCODE_DEFAULT_MODEL)
    assert model is not None and model.engine == engines.GUFO and model.supports_tools
    assert JCODE_DEFAULT_MODEL not in local_catalog.retired_ids()


# --- the on-box models list and its install / uninstall --------------------------------------


def test_the_models_list_leaves_the_hidden_base_out() -> None:
    c, _ = _authed_client(_settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4]))
    ids = [m["id"] for m in c.get("/api/settings/llm").json()["local_models"]]
    assert BASE not in ids and GUFO_Q4 in ids
    assert all(i not in ids for i in RETIRED)


def test_the_hidden_base_cannot_be_installed_on_its_own() -> None:
    c, store = _authed_client(_settings(local_llm_enabled=True, local_models=[]))
    resp = c.post(f"/api/settings/llm/local-models/{BASE}/install")
    assert resp.status_code == 409 and GUFO_Q4 in resp.json()["detail"]
    assert store.values.get("llm_local_provision_requested", []) == []


def test_uninstalling_the_gufo_qwen4_takes_its_hidden_base_with_it() -> None:
    c, store = _authed_client(_settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4]))
    assert c.post(f"/api/settings/llm/local-models/{GUFO_Q4}/uninstall").status_code == 200
    assert store.values["llm_local_remove_requested"] == [GUFO_Q4, BASE]
    # Canceling the removal keeps the base as well.
    c.delete(f"/api/settings/llm/local-models/{GUFO_Q4}/uninstall")
    assert store.values["llm_local_remove_requested"] == []


def test_the_hidden_base_stays_while_another_entry_reads_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sibling = dataclasses.replace(
        local_catalog._BY_ID[GUFO_Q4],  # noqa: SLF001
        id="qwen4-sibling-gufo",
        served_model="qwen4-sibling-gufo",
    )
    catalog = (*local_catalog.CATALOG, sibling)
    monkeypatch.setattr(local_catalog, "CATALOG", catalog)
    monkeypatch.setattr(local_catalog, "_BY_ID", {m.id: m for m in catalog})
    c, store = _authed_client(
        _settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4, sibling.id])
    )
    assert c.post(f"/api/settings/llm/local-models/{GUFO_Q4}/uninstall").status_code == 200
    assert store.values["llm_local_remove_requested"] == [GUFO_Q4]


def test_a_base_with_nothing_installed_is_not_queued() -> None:
    # The Gufo entry's weights linger with the base already gone: nothing to queue for it.
    c, store = _authed_client(_settings(local_llm_enabled=True, local_models=[GUFO_Q4]))
    assert c.post(f"/api/settings/llm/local-models/{GUFO_Q4}/uninstall").status_code == 200
    assert store.values["llm_local_remove_requested"] == [GUFO_Q4]


# --- the switch and the engine card ----------------------------------------------------------


@pytest.mark.parametrize("target", ["standard", "flash-next"])
async def test_the_switch_refuses_a_retired_engine(target: Any) -> None:
    sup = _Sup({"gufo": "running"})
    store = FakeSettingsStore()
    with pytest.raises(SwitchRefused) as exc:
        await EngineSwitcher(_FAST).begin(
            _deps(sup, None, store, local_models=[BASE, GUFO_Q4]), target, source="owner"
        )
    assert exc.value.status == 409 and "retired" in exc.value.detail
    assert sup.events == [] and "llm_local_engine_switch" not in store.values


def test_the_engine_card_reports_gufo_only(monkeypatch: pytest.MonkeyPatch) -> None:
    from jbrain.api import engine as engine_api

    async def _states(self: Any) -> dict[str, str]:
        return {"local-llm": "running", "flash-next": "exited", "gufo": "running"}

    async def _oneshot(self: Any) -> None:
        return None

    monkeypatch.setattr(engine_api.HttpSupervisor, "states", _states)
    monkeypatch.setattr(engine_api.HttpSupervisor, "oneshot", _oneshot)
    c, _ = _authed_client(_settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4]))
    body = c.get("/api/settings/llm/engine").json()
    assert set(body["services"]) == {"gufo"} and set(body["installed"]) == {"gufo"}
    assert body["running"] == ["gufo"] and body["consistent"] is True
    assert body["installed"]["gufo"] is True
    # The Pooled engine's fields went with it.
    assert not {"flash_model", "flash_models", "perplexity_running"} & body.keys()
    assert body["desired"] == body["effective"] == "gufo"
    assert [m["id"] for m in body["gufo_models"]] == [
        m.id for m in local_catalog.engine_models(engines.GUFO)
    ]


def test_a_switched_off_model_is_marked_and_a_switch_to_it_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The Settings model list's switch keeps an installed model out of Change."""
    from jbrain.api import engine as engine_api

    async def _states(self: Any) -> dict[str, str]:
        return {"gufo": "running"}

    async def _oneshot(self: Any) -> None:
        return None

    monkeypatch.setattr(engine_api.HttpSupervisor, "states", _states)
    monkeypatch.setattr(engine_api.HttpSupervisor, "oneshot", _oneshot)
    flash = FLASH_ID
    c, store = _authed_client(
        _settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4, flash])
    )
    store.values["llm_local_unavailable"] = [flash]
    body = c.get("/api/settings/llm/engine").json()
    off = {m["id"]: m["switched_off"] for m in body["gufo_models"]}
    assert off[flash] is True and off[GUFO_Q4] is False
    resp = c.post("/api/settings/llm/engine", json={"engine": "gufo", "model": flash})
    assert resp.status_code == 409 and "switched off in Settings" in resp.json()["detail"]
    assert "llm_local_engine_switch" not in store.values


def test_the_served_model_switched_off_can_still_be_changed_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A model switched off while a switch to it was draining is the one serving: a
    re-Change of it (a new pool) must not be refused, or only another model gets it back."""
    from jbrain.api import engine as engine_api

    async def _states(self: Any) -> dict[str, str]:
        return {"gufo": "running"}

    async def _oneshot(self: Any) -> None:
        return None

    monkeypatch.setattr(engine_api.HttpSupervisor, "states", _states)
    monkeypatch.setattr(engine_api.HttpSupervisor, "oneshot", _oneshot)
    flash = FLASH_ID
    c, store = _authed_client(
        _settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4, flash])
    )
    store.values["llm_local_unavailable"] = [flash]
    store.values["llm_local_gufo_model"] = flash
    resp = c.post("/api/settings/llm/engine", json={"engine": "gufo", "model": flash})
    # Past the switched-off refusal; a quiet guard here may still say why it waits.
    assert "switched off in Settings" not in resp.json().get("detail", "")


def test_a_switch_record_from_a_retired_engine_still_reads() -> None:
    """The owner's box keeps its last switch record, written while the Pooled or standard
    engine served; the engine read must not fail on it."""
    from jbrain.api.engine import SwitchStatusOut

    record = {
        "id": "s1",
        "source": "owner",
        "target": "flash-next",
        "previous": "standard",
        "force": False,
        "stage": "done",
        "reason": None,
        "started_at": "2026-12-20T00:00:00+00:00",
        "updated_at": "2026-12-20T00:01:00+00:00",
        "ended_at": "2026-12-20T00:01:00+00:00",
        "stages": [],
        "model": None,
        "smoke": [],
        "notes": [],
        "was_up": ["flash-next", "standard"],
    }
    out = SwitchStatusOut.model_validate(record)
    assert (out.target, out.previous, out.was_up) == ("gufo", "gufo", ["gufo", "gufo"])


def test_a_weights_base_is_not_a_model_choice_or_the_default() -> None:
    from jbrain.config import Settings
    from jbrain.llm import providers, router

    settings = Settings(local_llm_enabled=True, local_models=[BASE, GUFO_Q4])
    ids = [c.id for c in providers._local_choices(settings, engines.GUFO)]
    assert BASE not in ids and GUFO_Q4 in ids
    base = local_catalog.get(BASE)
    assert base is not None
    assert router._strongest_served(settings, vision=False) not in (base.id, base.spec)


def test_the_catalog_as_shipped_serves_qwen4_alone() -> None:
    # Every test adds two Flash-Next-shaped entries (`tests/alt_gufo.py`); the box sees none.
    from tests import alt_gufo

    test_ids = {alt_gufo.FLASH_ID, alt_gufo.FLASH_Q8E_ID, alt_gufo.ALT_GUFO_ID}
    shipped = [m.id for m in local_catalog.engine_models(engines.GUFO) if m.id not in test_ids]
    assert shipped == [local_catalog.GUFO_QWEN4_ID]
    for retired in ("qwen3.8-flash-next-gufo", "qwen3.8-flash-next-q8e-gufo"):
        assert retired in local_catalog.retired_ids() and local_catalog.get(retired) is None
