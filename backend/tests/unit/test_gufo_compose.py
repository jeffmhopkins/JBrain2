"""The on-box engine's deploy guarantees, asserted on the compose file.

Gufo is the only on-box engine (docs/plans/GUFO_ONLY_ENGINE_PLAN.md): the standard `local-llm`
gateway and the Pooled `flash-next` service are retired, so neither may come back as a compose
service a plain `up -d` could start beside Gufo (both up was ~170 GiB on a 128 GB box). What
keeps Gufo interchangeable for every client is that it answers at the `local-llm` alias."""

from pathlib import Path

import yaml

from jbrain.llm import engine

_REPO = Path(__file__).resolve().parents[3]
_COMPOSE = _REPO / "deploy" / "docker-compose.yml"


def _services() -> dict:
    return yaml.safe_load(_COMPOSE.read_text())["services"]


def test_each_selectable_engine_is_the_service_the_engine_module_names() -> None:
    services = _services()
    for name in engine.SELECTABLE:
        assert engine.SERVICE[name] in services, name


def test_the_retired_engines_have_no_service() -> None:
    services = _services()
    for name in set(engine.ENGINES) - engine.SELECTABLE:
        assert engine.SERVICE[name] not in services, name


def test_gufo_starts_only_on_the_engine_aware_paths() -> None:
    """Profile-gated, its own image and config, and reached at the one `local-llm` alias every
    client already uses (GUFO_ENGINE_PLAN G2)."""
    svc = _services()["gufo"]
    assert svc["profiles"] == ["gufo"]
    assert svc["build"]["dockerfile"] == "deploy/Dockerfile.gufo"
    assert svc["image"] == "jbrain2-gufo:local"
    command = svc["command"]
    assert command[command.index("--config") + 1] == "/models/" + engine.CONFIG_FILE[engine.GUFO]
    assert svc["networks"]["internal"]["aliases"] == ["local-llm"]
    assert svc["restart"] == "unless-stopped"


def test_gufo_gets_rocm_access_and_nothing_more() -> None:
    svc = _services()["gufo"]
    assert sorted(svc["devices"]) == ["/dev/dri:/dev/dri", "/dev/kfd:/dev/kfd"]
    assert svc["ulimits"] == {"memlock": -1}
    assert svc["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert "privileged" not in svc and "ports" not in svc
    # The iGPU's device nodes are opened through these groups; the setup script writes the GIDs.
    assert svc["group_add"] == ["${VIDEO_GID:-video}", "${RENDER_GID:-render}"]


def test_the_service_builds_the_current_engine_alone() -> None:
    """The file's last stage adds the next Gufo; deploy/local-engine.sh builds that after, so
    one that fails leaves this image."""
    assert _services()["gufo"]["build"]["target"] == "runtime"


def test_gufo_mounts_the_weights_read_only_and_its_cache_home() -> None:
    vols = _services()["gufo"]["volumes"]
    assert "./local-models:/models:ro" in vols
    assert not any(".kvslots" in v for v in vols), "Gufo saves no slots"
    assert "gufo_cache:/home/gufo/.cache" in vols
    svc = _services()["gufo"]
    assert svc["read_only"] is True
    assert any(t.startswith("/tmp:") for t in svc["tmpfs"])
    assert any(t.startswith("/home/gufo:") and "uid=10001" in t for t in svc["tmpfs"])
    assert "gufo_cache" in yaml.safe_load(_COMPOSE.read_text())["volumes"]
