import os
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

import pytest

# Off for the WHOLE suite, before any Settings is constructed. The vitals sampler writes a
# reading into the ring once a second for the life of the process, so any test that seeds
# the ring and then asserts on it is racing a tick that overwrites the seed with whatever an
# absent gauge reads (None). Set here rather than in 64 individual Settings(...) calls, and
# as an env var because that is what Settings reads.
os.environ.setdefault("JBRAIN_VITALS_SAMPLER_ENABLED", "false")
# Every app the suite starts mints its /internal caller tokens on start-up; keep them in a
# throwaway directory rather than the production mount point (/run/jbrain-internal).
os.environ.setdefault(
    "JBRAIN_INTERNAL_SECRETS_DIR", tempfile.mkdtemp(prefix="jbrain-internal-secrets-")
)
os.environ.setdefault(
    "JBRAIN_ENROLL_SECRETS_DIR", tempfile.mkdtemp(prefix="jbrain-enroll-secrets-")
)
os.environ.setdefault(
    "JBRAIN_GROWBOT_SECRETS_DIR", tempfile.mkdtemp(prefix="jbrain-growbot-secrets-")
)
os.environ.setdefault(
    "JBRAIN_JCONTROL_SECRETS_DIR", tempfile.mkdtemp(prefix="jbrain-jcontrol-secrets-")
)


if TYPE_CHECKING:
    from collections.abc import Iterator

    from testcontainers.postgres import PostgresContainer

    from jbrain.llm.local_catalog import LocalModel


def docker_available() -> bool:
    """Integration tests need a daemon; Claude Code web sessions lack one."""
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True, check=False).returncode == 0


def _free_host_postgres_port() -> None:
    """Remove any project container still holding host port 5432.

    Under host networking the container's port IS the host port, unmapped — so Postgres on
    5432 is a process-wide singleton for the whole box. A container left behind by an
    interrupted run makes the next one fail to bind and exit(1), while the admin connection
    to 127.0.0.1:5432 quietly lands on the SURVIVOR — which already has the `jbrain_app`
    role, so provisioning dies with a baffling "role already exists" that has nothing to do
    with the code under test. (This cost a full suite run twice before it was understood.)

    Only ever removes containers of THIS image, so it cannot touch a developer's own
    Postgres. Best-effort: on a normal bridged daemon this never runs at all."""
    result = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "ancestor=timescale/timescaledb-ha:pg17"],
        capture_output=True,
        text=True,
        check=False,
    )
    stale = [line for line in result.stdout.split() if line]
    if stale:
        subprocess.run(["docker", "rm", "-f", *stale], capture_output=True, check=False)


def pgvector_container() -> "PostgresContainer":
    """The production Postgres image, which also runs on bridge-less daemons.

    Uses `timescale/timescaledb-ha:pg17` — the same image production runs — so the
    integration suite exercises the real engine set: pgvector (migration 0003),
    plus TimescaleDB hypertables and PostGIS (Phase 7 location). The plain alpine
    or pgvector-only images ship none of the latter, so the location migrations
    would fail to even apply.

    Sandboxed dev environments run dockerd with --bridge=none --iptables=false,
    so published ports never materialize and the Ryuk reaper cannot start.
    There we fall back to host networking and talk to Postgres on its
    in-container port directly; CI and normal daemons keep the standard
    mapped-port path.
    """
    from testcontainers.postgres import PostgresContainer

    image = "timescale/timescaledb-ha:pg17"
    has_bridge = (
        subprocess.run(
            ["docker", "network", "inspect", "bridge"], capture_output=True, check=False
        ).returncode
        == 0
    )
    if has_bridge:
        return PostgresContainer(image)

    # Ryuk needs a published port; leak protection is moot in a throwaway
    # sandbox. The context manager still stops the container on exit.
    os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

    class HostNetworkPostgres(PostgresContainer):
        def get_container_host_ip(self) -> str:
            return "127.0.0.1"

        def get_exposed_port(self, port: int) -> int:
            # Host networking: container ports ARE host ports, unmapped.
            return int(port)

    container = HostNetworkPostgres(image).with_kwargs(network_mode="host")
    # Port bindings are rejected outright under host networking.
    container.ports.clear()
    _free_host_postgres_port()
    return container


@pytest.fixture(autouse=True)
def _reset_gufo_owner_clock() -> "Iterator[None]":
    """When the owner last asked Gufo something is process-global, and it holds the keeper's
    persona primes back, so one test's chat turn must not hold back the next test's primes."""
    from jbrain.llm import gufo_cache

    gufo_cache._owner_at.clear()  # noqa: SLF001
    yield
    gufo_cache._owner_at.clear()  # noqa: SLF001


@pytest.fixture(autouse=True)
def _fresh_regen_lock() -> None:
    """The gateway re-stamp lock is process-global, and an app torn down while waiting on it
    leaves its waiter behind: the next test to take it, on another event loop, then failed with
    "bound to a different event loop". Only once the module is loaded, so the suites that never
    touch the api don't pay for importing it."""
    import asyncio

    if (llm_settings := sys.modules.get("jbrain.api.llm_settings")) is not None:
        llm_settings._REGEN_LOCK = asyncio.Lock()  # type: ignore[attr-defined]  # noqa: SLF001


@pytest.fixture(autouse=True)
def _reset_flash_selection() -> "Iterator[None]":
    """The Pooled engine's model selection is process-global (a settings read stamps it), so one
    test's switch to Qwen4 must not reroute the next test's flash calls."""
    from jbrain.llm import local_catalog

    local_catalog.set_flash_selection(None)
    local_catalog.set_flash_installed(())
    yield
    local_catalog.set_flash_selection(None)
    local_catalog.set_flash_installed(())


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
    "qwen3.8-flash-next",
    "qwen4-35b-a3b",
)


@pytest.fixture
def legacy_models(monkeypatch: pytest.MonkeyPatch) -> "Iterator[None]":
    """The catalog as it stood before the 2026-12-05 cut (`legacy_models.py`): the retired
    standard-engine entries back in, and off the retired list, for tests of the machinery
    that still serves the standard engine. Every derived lookup is rebuilt with it.
    Imported lazily so the suites that never ask for it don't pay for the api import."""
    from jbrain.api import llm_settings
    from jbrain.llm import local_catalog
    from tests.unit.legacy_models import LEGACY

    live = {m.id: m for m in local_catalog.CATALOG}
    legacy = {m.id: m for m in LEGACY}
    both = {**legacy, **live}
    head = tuple(both[i] for i in _ORDER)
    catalog = head + tuple(m for m in local_catalog.CATALOG if m.id not in _ORDER)
    monkeypatch.setattr(local_catalog, "CATALOG", catalog)
    monkeypatch.setattr(local_catalog, "_BY_ID", {m.id: m for m in catalog})
    monkeypatch.setattr(
        local_catalog,
        "_BY_SERVED",
        {**{m.served_model: m for m in catalog}, **{m.served_model: m for m in _fake_models()}},
    )
    monkeypatch.setattr(
        local_catalog,
        "REASONING_SERVED_MODELS",
        frozenset(m.served_model for m in catalog if m.supports_reasoning) | FAKE_SERVED_MODELS,
    )
    monkeypatch.setattr(
        local_catalog,
        "RETIRED_IDS",
        tuple(r for r in local_catalog.RETIRED_IDS if r not in legacy),
    )
    monkeypatch.setattr(llm_settings, "_SERVED_TO_ID", {m.served_model: m.id for m in catalog})
    yield


@pytest.fixture
def legacy_engines(monkeypatch: pytest.MonkeyPatch) -> "Iterator[None]":
    """The engines as they stood before the Gufo-only cut (2026-12-21): all three selectable and
    the standard gateway the default, for tests of the llama.cpp machinery (slot pinning, the
    Pooled engine's remap and roles, the standard gateway's roster) that a later wave deletes.
    Production never sees this: `engine.SELECTABLE` is Gufo alone. Pair with `legacy_models`
    for the retired catalog entries those tests name."""
    from jbrain.llm import engine as engines

    monkeypatch.setattr(engines, "SELECTABLE", frozenset(engines.ENGINES))
    monkeypatch.setattr(engines, "DEFAULT_ENGINE", engines.STANDARD)
    yield


# The served names the suite's fake routes use (`local:test-model`): a multimodal reasoning model
# that splits its thinking, with a 256k window and no shared pool, known by served name only, so it
# is never offered as a settings choice. A routed effort and an image reach the fake the way they
# reach a real model on the box; a test of those gates names a catalog model, or one outside this
# set.
FAKE_SERVED_MODELS = frozenset({"test-model", "test-other"})


def _fake_models() -> "tuple[LocalModel, ...]":
    from jbrain.llm.local_catalog import LocalModel

    return tuple(
        LocalModel(
            id=name,
            label=name,
            served_model=name,
            tiers=("high", "low", "vision"),
            supports_vision=True,
            supports_tools=True,
            recommended=False,
            hf_repo="",
            gguf_include="",
            mmproj_include=None,
            quant="",
            size_gb=0.0,
            supports_reasoning=True,
            # Its thinking comes back on its own channel, so a tool round's text is narration.
            reasoning_format="deepseek",
            context_window=256_000,
        )
        for name in sorted(FAKE_SERVED_MODELS)
    )


@pytest.fixture(autouse=True)
def _fake_served_models(monkeypatch: pytest.MonkeyPatch) -> None:
    from jbrain.llm import local_catalog

    by_served = {**local_catalog._BY_SERVED, **{m.served_model: m for m in _fake_models()}}
    monkeypatch.setattr(local_catalog, "_BY_SERVED", by_served)
    monkeypatch.setattr(
        local_catalog,
        "REASONING_SERVED_MODELS",
        local_catalog.REASONING_SERVED_MODELS | FAKE_SERVED_MODELS,
    )


@pytest.fixture(autouse=True)
def _no_stt_route() -> "Iterator[None]":
    """An app built by one test installs a process-wide speech-to-text route (Parakeet first);
    a test whose app was never shut down would otherwise send the next test's whisper requests
    to Parakeet. Every test starts and ends with none."""
    from jbrain.transcribe import install_stt_route

    install_stt_route(None)
    yield
    install_stt_route(None)


@pytest.fixture
def yue2_probe_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """YuE2 as it stood before YUE2_MUSIC_PLAN Y1 measured it: probe-only. The gate stays for
    the next model measured the same way, and these tests keep it covered."""
    import dataclasses

    from jbrain.image_gen import catalog

    yue2 = catalog.get("yue2-3b")
    assert yue2 is not None
    monkeypatch.setitem(catalog._BY_ID, "yue2-3b", dataclasses.replace(yue2, probe_only=True))  # pyright: ignore[reportPrivateUsage]
