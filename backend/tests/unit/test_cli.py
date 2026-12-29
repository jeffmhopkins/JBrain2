"""Unit coverage for the operator CLI's local-model queue commands.

The print/clear branches are the update one-shot's read/clear surface; they run
inside the api container against the owner-scoped settings store. Here we stub the
engine/sessionmaker/store so the command logic is exercised without a real DB.
"""

import sys
from dataclasses import replace
from typing import Any, cast

import httpx
import pytest
import structlog

from jbrain import cli
from jbrain.llm import local_catalog
from jbrain.llm.local_catalog import GUFO_FLASH_NEXT_ID, GUFO_QWEN4_ID
from tests.unit.fakes import FakeSettingsStore


def _overrides(store: FakeSettingsStore) -> dict[str, dict[str, str]]:
    """The stored llm_task_overrides, typed for indexing (values is dict[str, object])."""
    return cast(dict[str, dict[str, str]], store.values["llm_task_overrides"])


class _FakeEngine:
    async def dispose(self) -> None:
        return None


@pytest.fixture(autouse=True)
def _logs_off_stdout() -> Any:
    """The CLI's stdout is data a script reads (the update script starts whatever
    local-engine prints). A log line from a loop another test on this worker left running
    landed in it and failed these tests by test order, so logs go to stderr meanwhile."""
    before = structlog.get_config()
    structlog.configure(logger_factory=lambda *_: structlog.PrintLogger(sys.stderr))
    yield
    structlog.configure(**before)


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


# The standard gateway's update gates, gone with that engine (owner, 2026-12-21, Gufo-only).
@pytest.mark.parametrize(
    "argv",
    [
        ["local-llm-smoketest"],
        ["local-llm-auto-update"],
        ["local-llm-patch-restore-checkpoint"],
        ["set-local-llm-patch-restore-checkpoint", "off"],
    ],
)
def test_the_retired_standard_gateway_subcommands_are_gone(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == 2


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
    # model, with a reasoning_effort because it can think (same gating as the UI).
    assert cli.main(["local-activate", GUFO_FLASH_NEXT_ID]) == 0
    assert _overrides(patched_store)["agent.turn"] == {
        "spec": f"local:{GUFO_FLASH_NEXT_ID}",
        "reasoning_effort": "low",
    }


def test_local_activate_drops_effort_for_a_non_reasoning_model(
    patched_store: FakeSettingsStore,
) -> None:
    # Every served model thinks, so a non-thinking one is stood in for: spec only.
    flash = local_catalog.get(GUFO_FLASH_NEXT_ID)
    assert flash is not None
    plain = replace(flash, id="plain", supports_reasoning=False)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(local_catalog, "get", lambda mid: plain if mid == "plain" else None)
        assert cli.main(["local-activate", "plain"]) == 0
    assert _overrides(patched_store)["agent.turn"] == {"spec": plain.spec}


def test_local_activate_preserves_other_task_overrides(
    patched_store: FakeSettingsStore,
) -> None:
    # Re-pointing agent.turn must not clobber a stored override on another task.
    patched_store.values["llm_task_overrides"] = {"note.extract": {"spec": "local:test-model"}}
    assert cli.main(["local-activate", GUFO_QWEN4_ID]) == 0
    overrides = _overrides(patched_store)
    assert overrides["note.extract"] == {"spec": "local:test-model"}
    assert overrides["agent.turn"]["spec"] == f"local:{GUFO_QWEN4_ID}"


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
            return {"gufo-a", "gufo-b"}

        async def unload(self, served: str) -> None:
            released.append(served)

    class _Settings:
        local_llm_enabled = True
        local_llm_url = "http://local-llm:8080/v1"

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", _Gateway)

    assert cli.main(["local-llm-unload"]) == 0
    assert sorted(released) == ["gufo-a", "gufo-b"]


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


class _KeepSettings:
    local_llm_enabled = True
    local_llm_url = "http://local-llm:8080/v1"
    database_url = "postgresql+asyncpg://u:p@db/x"


@pytest.mark.parametrize(
    ("states", "answers", "queued", "says"),
    [
        ({"gufo-a": "ready"}, True, {}, None),
        ({"gufo-a": "ready"}, True, {"llm_local_provision_requested": ["m"]}, "queued"),
        ({"gufo-a": "ready"}, True, {"llm_local_remove_requested": ["m"]}, "queued"),
        # An Update is how a stuck engine is recovered with no terminal, so it is not kept.
        ({"gufo-a": "ready"}, False, {}, "not answering"),
        ({"gufo-a": "starting"}, True, {}, "not answering"),
        ({}, True, {}, "no model"),
        (None, True, {}, "no model"),
    ],
)
def test_an_update_keeps_only_an_engine_that_is_ready_and_has_nothing_queued(
    states: dict[str, str] | None,
    answers: bool,
    queued: dict[str, list[str]],
    says: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    patched_store: FakeSettingsStore,
) -> None:
    import jbrain.llm.local_gateway as gateway_mod

    class _Gateway:
        def __init__(self, _url: str, **_kw: object) -> None: ...

        async def running_states(self) -> dict[str, str] | None:
            return states

        async def answers(self, _served: str) -> bool:
            assert states is not None and states[_served] == "ready", "it would load the model"
            return answers

    waited: list[bool] = []

    async def wait() -> int:
        waited.append(True)
        return 0

    monkeypatch.setattr(cli, "get_settings", lambda: _KeepSettings())
    monkeypatch.setattr(gateway_mod, "LocalGatewayClient", _Gateway)
    monkeypatch.setattr(cli, "wait_for_coder_streams", wait)
    patched_store.values.update(queued)

    code = cli.main(["local-llm-keep"])
    out = capsys.readouterr().out
    if says is None:
        # The api is recreated either way, which cuts a Coder completion mid-stream.
        assert code == 0 and waited == [True]
    else:
        assert code == cli.KEEP_ENGINE_REFUSED_EXIT and waited == []
        assert says in out


def test_local_engine_prints_gufo_whatever_is_stored(
    patched_store: FakeSettingsStore, capsys: Any
) -> None:
    # The update script starts whatever this prints, and Gufo is the only engine left: unset,
    # a retired engine's name and anything malformed all print gufo.
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "gufo"
    for stored in ("standard", "flash-next", "gpt-9", "gufo"):
        patched_store.values["llm_local_engine"] = stored
        assert cli.main(["local-engine"]) == 0
        assert capsys.readouterr().out.strip() == "gufo"


def test_local_engine_prints_gufo_when_the_db_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    class _Settings:
        database_url = "postgresql+asyncpg://x/y"

    def _boom(maker: object) -> object:
        raise RuntimeError("db down")

    monkeypatch.setattr(cli, "get_settings", lambda: _Settings())
    monkeypatch.setattr(cli, "create_async_engine", lambda url: _FakeEngine())
    monkeypatch.setattr(cli, "async_sessionmaker", lambda engine, **kw: object())
    monkeypatch.setattr(cli, "SqlSettingsStore", _boom)
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "gufo"


def test_set_local_engine_effective_records_gufo_and_the_reason(
    patched_store: FakeSettingsStore,
) -> None:
    # An older update script may still name a retired engine: it is accepted, never fatal to
    # the update, and recorded as gufo.
    why = "the Pooled engine did not start"
    assert cli.main(["set-local-engine-effective", "standard", "--reason", why]) == 0
    assert patched_store.values["llm_local_engine_effective"] == "gufo"
    meta = patched_store.values["llm_local_engine_effective_meta"]
    assert isinstance(meta, dict) and meta["reason"] == why and meta["since"]
    assert cli.main(["set-local-engine-effective", "flash-next"]) == 0
    assert patched_store.values["llm_local_engine_effective"] == "gufo"
    assert cli.main(["set-local-engine-effective", "gufo"]) == 0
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


def test_a_stray_log_line_stays_out_of_the_printed_answer(
    patched_store: FakeSettingsStore, capsys: Any
) -> None:
    structlog.get_logger().info("lan.fast_error", error="a loop another test left running")
    assert cli.main(["local-engine"]) == 0
    assert capsys.readouterr().out.strip() == "gufo"
