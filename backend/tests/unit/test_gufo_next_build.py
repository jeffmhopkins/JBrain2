"""The engine image's two Gufo builds (GUFO_ENGINE_PLAN G8): which one the config launches, and
the switch between them, which must never leave the box without a serving engine."""

from pathlib import Path
from typing import Any

import pytest

from jbrain.llm import engine as engines
from jbrain.llm import llama_swap_config, local_catalog
from jbrain.llm.engine_switch import EngineSwitcher, SwitchRefused, reset_after_restart
from tests.unit.fakes import FakeLocalGateway, FakeSettingsStore
from tests.unit.test_engine_switch import (  # noqa: F401 - fixtures
    _FAST,
    FN,
    _deps,
    _poll,
    _run,
    _Sup,
    owner_box,
    recorded,
)
from tests.unit.test_gufo_models import Q4E, _lay_down_qwen4, _manifest

_SOURCE = "c887aed9 perf(qwen4): speed up decoding"


def _command(root: Path, **kw: Any) -> list[str]:
    text = llama_swap_config.render(_manifest(Q4E), str(root), engine=engines.GUFO, **kw)
    (root / engines.CONFIG_FILE[engines.GUFO]).write_text(text)
    return next(line for line in text.splitlines() if " serve " in line).split()


def test_the_next_build_is_launched_only_when_the_image_holds_it(tmp_path: Path) -> None:
    _lay_down_qwen4(tmp_path)
    current = _command(tmp_path)
    assert current[0] == "gufo"
    # Chosen but not built (or its last build failed): the current engine keeps serving.
    assert _command(tmp_path, gufo_build="next") == current
    assert llama_swap_config.served_gufo_build_from_config(str(tmp_path)) == "current"

    (tmp_path / engines.GUFO_NEXT_MARKER).write_text(_SOURCE + "\n")
    chosen = _command(tmp_path, gufo_build="next")
    assert chosen[0] == "gufo-next"
    assert llama_swap_config.served_gufo_build_from_config(str(tmp_path)) == "next"
    # The same model on the same terms: only the program and its own prompt cache differ.
    moved = [
        a.replace("/prompt-next/", "/prompt/") if "/prompt-next/" in a else a for a in chosen[1:]
    ]
    assert moved == current[1:] and chosen[1:] != current[1:]
    # Built but not chosen changes nothing.
    assert _command(tmp_path) == current


def test_the_render_defaults_to_this_processs_build(tmp_path: Path) -> None:
    _lay_down_qwen4(tmp_path)
    (tmp_path / engines.GUFO_NEXT_MARKER).write_text(_SOURCE)
    local_catalog.set_gufo_build("next")
    assert _command(tmp_path)[0] == "gufo-next"
    assert _command(tmp_path, gufo_build="current")[0] == "gufo"


@pytest.mark.parametrize("content", [None, b"", b"  \n", b"\xff\xfe"])
def test_an_absent_or_unreadable_marker_is_no_build(tmp_path: Path, content: bytes | None) -> None:
    if content is not None:
        (tmp_path / engines.GUFO_NEXT_MARKER).write_bytes(content)
    assert engines.gufo_next_source(str(tmp_path)) is None
    assert engines.served_gufo_build(str(tmp_path), "next") == "current"


def test_no_config_names_no_build(tmp_path: Path) -> None:
    assert llama_swap_config.served_gufo_build_from_config(str(tmp_path)) is None


async def test_a_build_change_reloads_the_same_model(recorded: list) -> None:  # noqa: F811
    sup = _Sup({"gufo": "running"})
    gw = FakeLocalGateway(running={FN})
    store = FakeSettingsStore()
    deps = _deps(sup, gw, store, next_build=True)
    status = await _run(EngineSwitcher(_FAST), deps, engines.GUFO, build="next")

    assert status["stage"] == "done"
    assert sup.events == []  # the container stays up; only the model process is replaced
    assert gw.unloaded == [FN] and gw.loaded == [FN]
    assert store.values["llm_local_gufo_build"] == "next"
    assert store.values["llm_local_gufo_model"] == FN
    assert (status["gufo_build"], status["gufo_build_previous"]) == ("next", "current")
    assert recorded[-1][2] == f"switched from gufo ({FN}, current build) to gufo ({FN}, next build)"

    # Asking again for what already serves touches nothing.
    again = await _run(EngineSwitcher(_FAST), deps, engines.GUFO, build="next")
    assert again["stage"] == "done" and gw.unloaded == [FN]


@pytest.mark.parametrize("state", ["running", "exited"])
async def test_a_next_build_that_fails_its_smoke_puts_the_current_one_back(state: str) -> None:
    sup = _Sup({"gufo": state})
    gw = FakeLocalGateway(running={FN} if state == "running" else set())
    gw.fail_probes = {"tool"}  # type: ignore[attr-defined]
    store = FakeSettingsStore()
    deps = _deps(sup, gw, store, next_build=True)
    status = await _run(EngineSwitcher(_FAST), deps, engines.GUFO, build="next")

    assert status["stage"] == "rolled_back"
    assert store.values["llm_local_gufo_build"] == "current"
    assert "Gufo build put back to current" in status["notes"]


async def test_a_switch_that_crashes_puts_the_untried_build_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = FakeSettingsStore()
    sw = EngineSwitcher(_FAST)

    async def boom(*a: object, **k: object) -> None:
        assert store.values["llm_local_gufo_build"] == "next"
        raise RuntimeError("boom")

    monkeypatch.setattr(sw, "_smoke", boom)
    gw = FakeLocalGateway(running={FN})
    deps = _deps(_Sup({"gufo": "running"}), gw, store, next_build=True)
    status = await _run(sw, deps, engines.GUFO, build="next")
    assert status["stage"] in ("failed", "rolled_back")
    assert store.values["llm_local_gufo_build"] == "current"


async def test_a_restart_mid_switch_puts_the_untried_build_back() -> None:
    """It never passed its smoke test, so nothing may leave it as the one that serves."""
    store = FakeSettingsStore()
    await store.set_llm_local_gufo_build(None, "next")
    switch: dict[str, Any] = {"id": "a", "stage": "loading"}
    switch |= {"gufo_build": "next", "gufo_build_previous": "current"}
    await store.set_llm_local_engine_switch(None, switch)
    await reset_after_restart(store, None)  # type: ignore[arg-type]
    assert store.values["llm_local_gufo_build"] == "current"


async def test_the_next_build_is_refused_until_the_image_holds_it() -> None:
    store = FakeSettingsStore()
    gw = FakeLocalGateway(running={FN})
    deps = _deps(_Sup({"gufo": "running"}), gw, store)
    with pytest.raises(SwitchRefused) as refused:
        await EngineSwitcher(_FAST).begin(deps, engines.GUFO, source="debug", build="next")
    assert refused.value.status == 409 and "Ops → Update" in refused.value.detail
    assert gw.unloaded == [] and "llm_local_gufo_build" not in store.values


def test_the_owner_route_reports_and_switches_the_build(
    owner_box: tuple[Any, Any],  # noqa: F811
) -> None:
    client, app = owner_box
    before = client.get("/api/settings/llm/engine").json()
    assert before["gufo_next_source"] is None
    body = {"engine": "gufo", "build": "next"}
    assert client.post("/api/settings/llm/engine", json=body).status_code == 409

    root = Path(app.state.settings.local_models_dir)
    (root / engines.GUFO_NEXT_MARKER).write_text(_SOURCE)
    resp = client.post("/api/settings/llm/engine", json=body)
    assert resp.status_code == 202
    done = _poll(client, resp.json()["id"])
    assert done["switch"]["stage"] == "done" and done["switch"]["gufo_build"] == "next"
    assert done["gufo_next_source"] == _SOURCE
    bad = {"engine": "gufo", "build": "newest"}
    assert client.post("/api/settings/llm/engine", json=bad).status_code == 422
