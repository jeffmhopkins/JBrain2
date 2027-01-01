"""Boot-time gateway-config reconcile (jbrain.api.llm_settings.reconcile_gateway_config): re-stamp
Gufo's llama-swap config with the operator's SAVED pool-size, session and launch-flag overrides,
so a deploy that regenerated the config from the catalog (dropping the overrides) self-heals on
the next boot."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jbrain.api.llm_settings import (
    reconcile_gateway_config,
    reconcile_gateway_windows_on_boot,
)
from jbrain.db.session import SessionContext
from jbrain.llm import llama_swap_config, local_catalog
from jbrain.llm.local_gateway import LocalGatewayError
from tests.unit.test_gufo_engine import _lay_down, _manifest

CTX = SessionContext(principal_kind="owner")
Q4 = local_catalog.GUFO_QWEN4_ID
CONFIG = "llama-swap.gufo.yaml"
# A pool size the catalog offers above the default, and a flag on Gufo's allowlist.
POOL = {Q4: 1572864}
FLAG = {Q4: ["--log-level", "debug"]}


class _FakeGateway:
    def state_of(self, served_model: str) -> str:
        """No state known — this fake serves a path that never reads it. `""` is the
        honest answer and is never treated as ready."""
        return ""

    """Records unloads and reports a resident set; can simulate a down gateway on running()."""

    def __init__(self, running: set[str], *, running_raises: bool = False) -> None:
        self._running = set(running)
        self._running_raises = running_raises
        self.unloaded: list[str] = []

    async def running(self) -> set[str]:
        if self._running_raises:
            raise LocalGatewayError("gateway down")
        return set(self._running)

    async def unload(self, served_model: str) -> None:
        self.unloaded.append(served_model)
        self._running.discard(served_model)

    async def load(self, served_model: str) -> None:  # satisfies the LocalGateway protocol
        self._running.add(served_model)


async def test_reconcile_rewrites_a_catalog_stamped_config_and_evicts_the_resident_model(
    tmp_path: Path,
) -> None:
    _lay_down(tmp_path)
    manifest = _manifest()
    # Simulate the DEPLOY re-stamp: catalog config on disk, no override applied.
    llama_swap_config.write(str(tmp_path), manifest)
    assert "--shared-state-tokens 1572864" not in (tmp_path / CONFIG).read_text()
    gw = _FakeGateway({Q4})  # loaded at the catalog pool size
    changed = await reconcile_gateway_config(
        str(tmp_path), manifest, windows=POOL, slots={}, gateway=gw
    )
    assert changed is True
    # The saved override is now stamped, and the resident model was evicted so it reloads at it.
    assert "--shared-state-tokens 1572864" in (tmp_path / CONFIG).read_text()
    assert gw.unloaded == [Q4]


async def test_reconcile_preserves_an_operator_flag(tmp_path: Path) -> None:
    """The boot reconcile must not re-stamp AWAY an override kind it wasn't told about: a config
    carrying an operator launch flag could otherwise never match, so every boot would strip it
    and then evict the resident model to "correct" the config it had just made wrong."""
    _lay_down(tmp_path)
    manifest = _manifest()
    llama_swap_config.write(str(tmp_path), manifest, windows=POOL, extra_args=FLAG)
    gw = _FakeGateway({Q4})
    changed = await reconcile_gateway_config(
        str(tmp_path), manifest, windows=POOL, slots={}, gateway=gw, extra_args=FLAG
    )
    assert "--log-level debug" in (tmp_path / CONFIG).read_text()
    # And because it now matches, this is the no-op path: no needless eviction of a warm model.
    assert changed is False
    assert gw.unloaded == []


async def test_reconcile_restores_a_flag_a_deploy_stamped_away(tmp_path: Path) -> None:
    """The other direction, and the reason the reconcile exists at all: a deploy re-stamps from
    the catalog, so a saved flag is missing from disk and must be put back."""
    _lay_down(tmp_path)
    manifest = _manifest()
    llama_swap_config.write(str(tmp_path), manifest)
    assert "--log-level debug" not in (tmp_path / CONFIG).read_text()
    changed = await reconcile_gateway_config(
        str(tmp_path), manifest, windows={}, slots={}, gateway=_FakeGateway(set()), extra_args=FLAG
    )
    assert changed is True
    assert "--log-level debug" in (tmp_path / CONFIG).read_text()


async def test_reconcile_is_a_noop_when_the_config_already_matches(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    manifest = _manifest()
    llama_swap_config.write(str(tmp_path), manifest, windows=POOL)  # already correct
    gw = _FakeGateway({Q4})
    changed = await reconcile_gateway_config(
        str(tmp_path), manifest, windows=POOL, slots={}, gateway=gw
    )
    # No rewrite, and crucially NO eviction — a plain restart keeps its warm model resident.
    assert changed is False
    assert gw.unloaded == []


async def test_reconcile_writes_when_no_config_exists_yet(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    gw = _FakeGateway(set())  # fresh post-deploy boot: gateway is empty
    changed = await reconcile_gateway_config(
        str(tmp_path), _manifest(), windows=POOL, slots={}, gateway=gw
    )
    assert changed is True
    assert "--shared-state-tokens 1572864" in (tmp_path / CONFIG).read_text()
    assert gw.unloaded == []  # nothing resident to evict on a fresh boot


async def test_reconcile_survives_a_down_gateway_still_rewriting_the_config(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    manifest = _manifest()
    llama_swap_config.write(str(tmp_path), manifest)
    gw = _FakeGateway({Q4}, running_raises=True)
    changed = await reconcile_gateway_config(
        str(tmp_path), manifest, windows=POOL, slots={}, gateway=gw
    )
    # The config is corrected regardless; a down gateway just means the stale process lingers
    # until it next restarts (no eviction was possible).
    assert changed is True
    assert "--shared-state-tokens 1572864" in (tmp_path / CONFIG).read_text()
    assert gw.unloaded == []


async def test_reconcile_is_best_effort_when_weights_are_missing(tmp_path: Path) -> None:
    # No weights on disk → resolve_weight raises inside render → reconcile returns False, never
    # raising into boot (a partial/absent weights dir must not wedge startup).
    changed = await reconcile_gateway_config(
        str(tmp_path), _manifest(), windows={}, slots={}, gateway=_FakeGateway(set())
    )
    assert changed is False
    assert not (tmp_path / CONFIG).exists()


async def test_on_boot_reconcile_is_inert_when_local_hosting_is_off(tmp_path: Path) -> None:
    settings = SimpleNamespace(
        local_llm_enabled=False, local_models=[], local_models_dir=str(tmp_path)
    )
    # store is never touched when hosting is off — pass a bare object to prove it.
    changed = await reconcile_gateway_windows_on_boot(
        settings,  # type: ignore[arg-type]  # SimpleNamespace stands in for Settings
        object(),  # type: ignore[arg-type]  # store is untouched on the hosting-off path
        _FakeGateway(set()),
        CTX,
    )
    assert changed is False


async def test_on_boot_reconcile_carries_every_override_kind_through(tmp_path: Path) -> None:
    """The boot wiring itself, end to end — not just `reconcile_gateway_config` called directly:
    a regression in what this function loads would otherwise strip a saved override on every
    restart unnoticed."""
    _lay_down(tmp_path)

    class _Store:
        async def llm_local_context_windows(self, _ctx: object) -> dict[str, int]:
            return dict(POOL)

        async def llm_local_parallel_slots(self, _ctx: object) -> dict[str, int]:
            return {}

        async def llm_local_extra_args(self, _ctx: object) -> dict[str, list[str]]:
            return {k: list(v) for k, v in FLAG.items()}

        async def llm_local_image_min_tokens(self, _ctx: object) -> dict[str, int]:
            return {}

        async def llm_local_gufo_model(self, _ctx: object) -> str:
            return Q4

        async def llm_local_gufo_build(self, _ctx: object) -> str:
            return "current"

        async def llm_local_engine_effective(self, _ctx: object) -> str:
            return "gufo"

    settings = SimpleNamespace(
        local_llm_enabled=True, local_models=[Q4], local_models_dir=str(tmp_path)
    )
    changed = await reconcile_gateway_windows_on_boot(
        settings,  # type: ignore[arg-type]
        _Store(),  # type: ignore[arg-type]
        _FakeGateway(set()),
        CTX,
    )
    assert changed is True
    text = (tmp_path / CONFIG).read_text()
    assert "--shared-state-tokens 1572864" in text
    assert "--log-level debug" in text
