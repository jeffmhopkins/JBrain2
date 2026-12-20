"""YuE2's music service as the box builds it (docs/plans/YUE2_MUSIC_PLAN.md Y0): its fence,
its lockdown, its image pin and its static llama-swap config, read from the files the box is
built from. Nothing here runs Docker; Y1 checks the live service on the box."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"


def _compose() -> dict[str, Any]:
    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def _service() -> dict[str, Any]:
    return _compose()["services"]["gufo-music"]


def test_only_the_api_shares_the_music_network_and_it_has_no_gateway() -> None:
    compose = _compose()
    assert compose["networks"]["music"]["internal"] is True
    members = {
        name
        for name, spec in compose["services"].items()
        if "music" in (spec.get("networks") or [])
    }
    assert members == {"gufo-music", "stems", "api"}
    assert _service()["networks"] == ["music"]


def test_the_service_runs_locked_down_with_the_weights_read_only() -> None:
    svc = _service()
    assert svc["profiles"] == ["gufo-music"]
    assert svc["cap_drop"] == ["ALL"]
    assert svc["read_only"] is True
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["volumes"] == ["./comfyui-models:/models:ro"]
    assert "ports" not in svc
    assert {t.split(":")[0] for t in svc["tmpfs"]} == {"/tmp", "/home/gufo", "/jobs"}


def test_the_api_finds_the_service_at_a_fixed_address() -> None:
    env = _compose()["services"]["api"]["environment"]
    assert env["JBRAIN_GUFO_MUSIC_URL"] == "http://gufo-music:8080"


def test_both_proxies_refuse_the_service_by_name() -> None:
    for conf in ("egress/squid.conf", "coder-egress/squid.conf"):
        denied = " ".join(
            line
            for line in (_DEPLOY / conf).read_text().splitlines()
            if line.startswith("acl compose_services")
        )
        assert "gufo-music" in denied.split(), conf


def test_the_runtime_is_the_digest_the_probe_measured() -> None:
    """One pinned Gufo runtime for the probe and the music service, never a tag."""
    dockerfile = (_DEPLOY / "Dockerfile.gufo-music").read_text()
    pinned = re.search(r"GUFO_MUSIC_RUNTIME_IMAGE=(\S+)", dockerfile)
    assert pinned is not None
    assert pinned[1] == _compose()["services"]["gufo-probe"]["image"]
    assert "@sha256:" in pinned[1]


def test_the_llama_swap_config_serves_yue2_with_no_idle_unload() -> None:
    """The render core owns the unload (keep-warm, the floor, Settings), so llama-swap never
    times the process out on its own, and the job root is the service's tmpfs."""
    config = yaml.safe_load((_DEPLOY / "gufo-music" / "llama-swap.yaml").read_text())
    assert list(config["models"]) == ["yue2-3b"]
    model = config["models"]["yue2-3b"]
    assert model["ttl"] == 0
    assert model["checkEndpoint"] == "/ready"
    assert model["proxy"] == "http://127.0.0.1:${PORT}"
    assert model["cmd"].split() == [
        "gufo",
        "serve",
        "--host",
        "127.0.0.1",
        "--port",
        "${PORT}",
        "audio-generation",
        "--model",
        "/models/gufo/YuE2-3B",
        "--served-model-name",
        "yue2-3b",
        "--root",
        "/jobs",
        "--ttl",
        "3600",
    ]


def test_the_config_names_the_catalogs_model_and_folder() -> None:
    from jbrain.image_gen import catalog

    config = yaml.safe_load((_DEPLOY / "gufo-music" / "llama-swap.yaml").read_text())
    (model_id,) = config["models"]
    entry = catalog.get(model_id)
    assert entry is not None and entry.backend == "gufo"
    assert f"--model /models/{catalog.YUE2_DIR}" in " ".join(
        config["models"][model_id]["cmd"].split()
    )


def test_the_stems_sidecar_is_stock_locked_down_and_on_the_fenced_network() -> None:
    """YUE2_MUSIC_PLAN §6b: up on every deploy with no profile (no terminal step), on the CPU
    with no device, and handed the owner's songs only over `music`."""
    svc = _compose()["services"]["stems"]
    assert "profiles" not in svc and "devices" not in svc and "ports" not in svc
    assert svc["networks"] == ["music"]
    assert svc["cap_drop"] == ["ALL"] and svc["read_only"] is True
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["build"]["dockerfile"] == "deploy/Dockerfile.stems"
    for conf in ("egress/squid.conf", "coder-egress/squid.conf"):
        denied = " ".join(
            line
            for line in (_DEPLOY / conf).read_text().splitlines()
            if line.startswith("acl compose_services")
        )
        assert "stems" in denied.split(), conf


def test_the_stems_weights_are_pinned_and_the_api_finds_the_service() -> None:
    from jbrain.config import Settings

    dockerfile = (_DEPLOY / "Dockerfile.stems").read_text()
    assert re.search(r"ADD --checksum=sha256:8726e21a[0-9a-f]{56}", dockerfile)
    assert "955717e8-8726e21a.th" in dockerfile
    assert Settings.model_fields["stems_url"].default == "http://stems:8000"


def test_the_stems_weights_are_readable_by_the_user_the_server_runs_as() -> None:
    """A URL ADD lands 0600 and root's; the server runs as nobody, so without the chmod every
    split died on "Permission denied" (owner's box, 2026-12-19). The chmod must come before
    the USER switch, which drops the right to make it."""
    dockerfile = (_DEPLOY / "Dockerfile.stems").read_text()
    chmod = dockerfile.find("chmod 0444 /app/models/*")
    user = dockerfile.find("USER 65534")
    assert 0 < chmod < user
