"""Unit coverage for the operator CLI's local-model queue commands.

The print/clear branches are the update one-shot's read/clear surface; they run
inside the api container against the owner-scoped settings store. Here we stub the
engine/sessionmaker/store so the command logic is exercised without a real DB.
"""

from typing import Any, cast

import httpx
import pytest

from jbrain import cli
from tests.unit.fakes import FakeSettingsStore

pytestmark = pytest.mark.usefixtures("legacy_models")


def _overrides(store: FakeSettingsStore) -> dict[str, dict[str, str]]:
    """The stored llm_task_overrides, typed for indexing (values is dict[str, object])."""
    return cast(dict[str, dict[str, str]], store.values["llm_task_overrides"])


class _FakeEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture
def patched_store(monkeypatch: pytest.MonkeyPatch) -> FakeSettingsStore:
    """Wire cli's engine/sessionmaker/store seams to an in-memory FakeSettingsStore."""
    store = FakeSettingsStore()

    class _Settings:
        database_url = "postgresql+asyncpg://x/y"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(cli, "create_async_engine", lambda url: _FakeEngine())
    monkeypatch.setattr(cli, "async_sessionmaker", lambda engine, **kw: object())
    monkeypatch.setattr(cli, "SqlSettingsStore", lambda maker: store)
    return store


def test_smoketest_skips_when_hosting_off(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    # Hosting off or nothing installed → nothing to test, exit 0 (the update path keeps the
    # floated build). No gateway client is even constructed.
    class _Settings:
        local_llm_enabled = False
        local_models: list[str] = []
        local_llm_url = "http://local-llm:8080/v1"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    assert cli.main(["local-llm-smoketest"]) == 0
    assert "skipping" in capsys.readouterr().out


def test_smoketest_exit_code_follows_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    # The CLI maps run_smoketest's ok flag to the process exit code the update path reads:
    # 0 keeps the newest build, 1 triggers the rollback.
    import jbrain.llm.local_gateway as gateway_mod
    import jbrain.llm.smoketest as smoketest_mod

    class _Settings:
        local_llm_enabled = True
        local_models = ["gpt-oss-120b", "qwen3.5-0.8b"]
        local_llm_url = "http://local-llm:8080/v1"
        # The smoketest LOADS every installed model in turn, so it is the biggest single
        # producer of the `--no-mmap` page-cache copies; the gateway takes the weights dir
        # so each load can drop its own (jbrain.llm.local_weights).
        local_models_dir = "/data/local-models"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", lambda url, **_kw: object())

    async def _pass(models: object, gw: object, **_kw: object) -> tuple[bool, list[str]]:
        return True, ["load OK"]

    async def _fail(models: object, gw: object, **_kw: object) -> tuple[bool, list[str]]:
        return False, ["load FAILED"]

    monkeypatch.setattr(smoketest_mod, "run_smoketest", _pass)
    assert cli.main(["local-llm-smoketest"]) == 0
    monkeypatch.setattr(smoketest_mod, "run_smoketest", _fail)
    assert cli.main(["local-llm-smoketest"]) == 1


def test_patch_restore_checkpoint_exit_code_follows_the_setting(
    patched_store: FakeSettingsStore,
) -> None:
    # The CLI maps the stored Fast-Qwen-loads patch flag to the exit code the update script
    # reads: 0 when ON (build the patched engine), 1 when OFF (keep the stock binary).
    patched_store.values["local_llm_patch_restore_checkpoint"] = True
    assert cli.main(["local-llm-patch-restore-checkpoint"]) == 0
    patched_store.values["local_llm_patch_restore_checkpoint"] = False
    assert cli.main(["local-llm-patch-restore-checkpoint"]) == 1
    # Absent (never set) reads as OFF -> exit 1, the conservative default.
    del patched_store.values["local_llm_patch_restore_checkpoint"]
    assert cli.main(["local-llm-patch-restore-checkpoint"]) == 1


def test_base_image_refresh_exit_code_follows_the_setting(
    patched_store: FakeSettingsStore,
) -> None:
    # Never set reads as ON (exit 0): this is how OS security fixes reach the box.
    assert cli.main(["base-image-refresh"]) == 0
    patched_store.values["base_image_refresh"] = False
    assert cli.main(["base-image-refresh"]) == 3
    patched_store.values["base_image_refresh"] = True
    assert cli.main(["base-image-refresh"]) == 0


def test_base_image_refresh_reads_on_when_the_db_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Settings:
        database_url = "postgresql+asyncpg://x/y"

    def _boom(maker: object) -> object:
        raise RuntimeError("db down")

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(cli, "create_async_engine", lambda url: _FakeEngine())
    monkeypatch.setattr(cli, "async_sessionmaker", lambda engine, **kw: object())
    monkeypatch.setattr(cli, "SqlSettingsStore", _boom)
    assert cli.main(["base-image-refresh"]) == 0


def test_set_patch_restore_checkpoint_persists_on_and_off(
    patched_store: FakeSettingsStore,
) -> None:
    # The rollback path calls this with `off` so a failed patched build turns its own toggle
    # back off; `on` is here for symmetry with the setter contract.
    assert cli.main(["set-local-llm-patch-restore-checkpoint", "on"]) == 0
    assert patched_store.values["local_llm_patch_restore_checkpoint"] is True
    assert cli.main(["set-local-llm-patch-restore-checkpoint", "off"]) == 0
    assert patched_store.values["local_llm_patch_restore_checkpoint"] is False


def test_local_remove_ids_prints_queue(patched_store: FakeSettingsStore, capsys: Any) -> None:
    patched_store.values["llm_local_remove_requested"] = ["gpt-oss-120b", "glm-4.5-air"]
    assert cli.main(["local-remove-ids"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == ["gpt-oss-120b", "glm-4.5-air"]


def test_local_remove_clear_empties_queue(patched_store: FakeSettingsStore) -> None:
    patched_store.values["llm_local_remove_requested"] = ["gpt-oss-120b"]
    assert cli.main(["local-remove-clear"]) == 0
    assert patched_store.values["llm_local_remove_requested"] == []


def test_local_activate_points_agent_turn_at_a_reasoning_model(
    patched_store: FakeSettingsStore,
) -> None:
    # 'install a model' also makes it active: agent.turn is re-pointed at the just-installed
    # model, with a reasoning_effort because gpt-oss can think (same gating as the UI).
    assert cli.main(["local-activate", "gpt-oss-120b"]) == 0
    assert _overrides(patched_store)["agent.turn"] == {
        "spec": "local:gpt-oss-120b",
        "reasoning_effort": "low",
    }


def test_local_activate_drops_effort_for_a_non_reasoning_model(
    patched_store: FakeSettingsStore,
) -> None:
    # A non-thinking model (Qwen3-VL Instruct) stores spec only — no reasoning_effort.
    assert cli.main(["local-activate", "qwen3-vl-30b"]) == 0
    assert _overrides(patched_store)["agent.turn"] == {"spec": "local:qwen3-vl-30b-a3b"}


def test_local_activate_preserves_other_task_overrides(
    patched_store: FakeSettingsStore,
) -> None:
    # Re-pointing agent.turn must not clobber a stored override on another task.
    patched_store.values["llm_task_overrides"] = {"note.extract": {"spec": "local:test-model"}}
    assert cli.main(["local-activate", "gpt-oss-120b"]) == 0
    overrides = _overrides(patched_store)
    assert overrides["note.extract"] == {"spec": "local:test-model"}
    assert overrides["agent.turn"]["spec"] == "local:gpt-oss-120b"


def test_local_activate_is_a_no_op_for_an_unknown_id(patched_store: FakeSettingsStore) -> None:
    # An id not in the catalog writes nothing (agent.turn keeps whatever it had).
    assert cli.main(["local-activate", "not-a-model"]) == 0
    assert "llm_task_overrides" not in patched_store.values


def test_unload_releases_every_loaded_model(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run before an update stops the gateway. Killing the container alone leaves the
    kernel to reclaim tens of gigabytes exactly as the build starts allocating — the race
    that hard-locked this box. Releasing first makes that memory go away in a controlled
    way, before anything else needs it."""
    import jbrain.llm.local_gateway as gateway_mod

    released: list[str] = []

    class _Gateway:
        def __init__(self, _url: str, **_kw: object) -> None: ...

        async def running(self) -> set[str]:
            return {"gpt-oss-120b", "qwen3.5-0.8b"}

        async def unload(self, served: str) -> None:
            released.append(served)

    class _Settings:
        local_llm_enabled = True
        local_llm_url = "http://local-llm:8080/v1"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", _Gateway)

    assert cli.main(["local-llm-unload"]) == 0
    assert sorted(released) == ["gpt-oss-120b", "qwen3.5-0.8b"]


def test_unload_never_fails_the_update(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A gateway already down, unreachable, or holding nothing is a success. This runs
    inside `set -e` update scripts — it must never be the reason an update aborts."""
    import jbrain.llm.local_gateway as gateway_mod

    class _Unreachable:
        def __init__(self, _url: str, **_kw: object) -> None: ...

        async def running(self) -> set[str]:
            raise ConnectionError("gateway is already down")

    class _Settings:
        local_llm_enabled = True
        local_llm_url = "http://local-llm:8080/v1"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", _Unreachable)

    assert cli.main(["local-llm-unload"]) == 0
    assert "unreachable" in capsys.readouterr().out


def test_unload_keeps_going_when_one_model_refuses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Releasing three of four models is still most of the memory, and the container
    removal that follows is the backstop for the rest."""
    import jbrain.llm.local_gateway as gateway_mod

    released: list[str] = []

    class _Partial:
        def __init__(self, _url: str, **_kw: object) -> None: ...

        async def running(self) -> set[str]:
            return {"a-model", "b-model"}

        async def unload(self, served: str) -> None:
            if served == "a-model":
                raise RuntimeError("stuck")
            released.append(served)

    class _Settings:
        local_llm_enabled = True
        local_llm_url = "http://local-llm:8080/v1"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", _Partial)

    assert cli.main(["local-llm-unload"]) == 0
    assert released == ["b-model"]


def test_local_engine_prints_the_active_engine(
    patched_store: FakeSettingsStore, capsys: Any
) -> None:
    patched_store.values["llm_local_engine"] = "flash-next"
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "flash-next"


def test_local_engine_defaults_to_standard_when_unset_or_malformed(
    patched_store: FakeSettingsStore, capsys: Any
) -> None:
    # The update script starts whatever this prints, so anything unknown must name the engine
    # every box has rather than nothing.
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "standard"
    patched_store.values["llm_local_engine"] = "gpt-9"
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "standard"


def test_set_local_engine_effective_records_the_fallback_reason(
    patched_store: FakeSettingsStore,
) -> None:
    why = "the Pooled engine did not start"
    assert cli.main(["set-local-engine-effective", "standard", "--reason", why]) == 0
    assert patched_store.values["llm_local_engine_effective"] == "standard"
    meta = patched_store.values["llm_local_engine_effective_meta"]
    assert isinstance(meta, dict) and meta["reason"] == why and meta["since"]
    assert cli.main(["set-local-engine-effective", "flash-next"]) == 0
    meta = patched_store.values["llm_local_engine_effective_meta"]
    assert isinstance(meta, dict) and meta["reason"] is None


# --- Coder: an update's unload waits (bounded) for Coder completions (C3) ---------------


def _inflight(counts: list[object]) -> httpx.AsyncClient:
    def handler(_request: httpx.Request) -> httpx.Response:
        value = counts.pop(0) if len(counts) > 1 else counts[0]
        if isinstance(value, int):
            return httpx.Response(200, json={"streams": value})
        return httpx.Response(int(str(value)))

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_the_unload_waits_for_coder_streams_to_finish() -> None:
    client = _inflight([2, 1, 0])
    assert await cli.wait_for_coder_streams(client=client, poll_s=0) == 0


async def test_the_coder_wait_is_bounded(capsys: pytest.CaptureFixture[str]) -> None:
    client = _inflight([3])
    assert await cli.wait_for_coder_streams(client=client, deadline_s=0.05, poll_s=0.01) == 3
    assert "unloading anyway" in capsys.readouterr().out


async def test_an_api_that_does_not_answer_is_not_waited_on() -> None:
    assert await cli.wait_for_coder_streams(client=_inflight(["503"]), poll_s=0) == 0

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no api", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(down))
    assert await cli.wait_for_coder_streams(client=client) == 0
    # Its own client when none is given, closed after: an unresolvable host answers nothing.
    assert await cli.wait_for_coder_streams("http://coder-inflight.invalid/x") == 0


def test_the_coder_wait_asks_the_api_it_runs_in() -> None:
    # The count answers loopback only; the update runs this CLI inside the api container.
    assert httpx.URL(cli.CODER_INFLIGHT_URL).host == "127.0.0.1"


def test_unload_with_the_coder_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    waited: list[bool] = []

    async def wait() -> int:
        waited.append(True)
        return 0

    class _Settings:
        local_llm_enabled = False

    monkeypatch.setattr(cli, "wait_for_coder_streams", wait)
    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    assert cli.main(["local-llm-unload"]) == 0
    assert waited == []
    assert cli.main(["local-llm-unload", "--wait-for-coder"]) == 0
    assert waited == [True]
