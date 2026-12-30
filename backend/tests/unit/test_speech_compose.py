"""Read-aloud's Qwen3-TTS service (`gufo-tts`) as the box builds it: its fence, its lockdown, the
NPU device rule, and the llama-swap config's entries, read from the files the box is built
from. Nothing here runs Docker."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from jbrain.image_gen import catalog

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"


def _compose() -> dict[str, Any]:
    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def _service() -> dict[str, Any]:
    return _compose()["services"]["gufo-tts"]


def _config() -> dict[str, Any]:
    return yaml.safe_load((_DEPLOY / "gufo-tts" / "llama-swap.yaml").read_text())


def test_only_tts_stt_shares_the_speech_network_and_it_has_no_gateway() -> None:
    compose = _compose()
    assert compose["networks"]["speech"]["internal"] is True
    members = {
        name
        for name, spec in compose["services"].items()
        if "speech" in (spec.get("networks") or [])
    }
    assert members == {"gufo-tts", "tts-stt"}
    assert _service()["networks"] == ["speech"]
    env = compose["services"]["tts-stt"]["environment"]
    assert env["BRAIN_QWEN_TTS_URL"] == "http://gufo-tts:8080"


def test_the_service_runs_locked_down_on_the_music_recipe_with_its_own_config() -> None:
    svc = _service()
    assert svc["profiles"] == ["gufo-tts"]
    music = _compose()["services"]["gufo-music"]
    # Its own tag: one shared tag would let whichever built last run both services.
    assert svc["image"] == "jbrain2-gufo-tts:local" != music["image"]
    assert svc["build"]["dockerfile"] == music["build"]["dockerfile"]
    runtime = svc["build"]["args"]["GUFO_MUSIC_RUNTIME_IMAGE"]
    assert runtime.startswith("ghcr.io/gufo-org/toolboxes/gufo-runtime@sha256:"), (
        "a runtime is pinned by digest, never a tag"
    )
    assert svc["command"][-1] == "/etc/gufo-tts/llama-swap.yaml"
    dockerfile = (_DEPLOY / "Dockerfile.gufo-music").read_text()
    assert "COPY deploy/gufo-tts/llama-swap.yaml /etc/gufo-tts/llama-swap.yaml" in dockerfile
    assert svc["cap_drop"] == ["ALL"]
    assert svc["read_only"] is True
    assert "no-new-privileges:true" in svc["security_opt"]
    assert "ports" not in svc
    assert "./comfyui-models:/models:ro" in svc["volumes"]


def test_the_npu_is_allowed_by_rule_so_a_box_without_it_still_starts() -> None:
    """Listing /dev/accel/accel0 under `devices` would fail the container on a kernel with no
    amdxdna; the bound directory and the char-major rule leave only the NPU voices failing."""
    svc = _service()
    assert all("accel" not in d for d in svc["devices"])
    assert svc["device_cgroup_rules"] == ["c 261:* rw"]
    assert "/dev/accel:/dev/accel" in svc["volumes"]


def test_gufo_output_reaches_the_container_log() -> None:
    # Without it, an NPU start that exits at once logs only llama-swap's "exited prematurely",
    # and the debug token reads nothing that says why.
    assert _config()["logToStdout"] == "both"


def test_both_proxies_refuse_the_service_by_name() -> None:
    for conf in ("egress/squid.conf", "coder-egress/squid.conf"):
        denied = " ".join(
            line
            for line in (_DEPLOY / conf).read_text().splitlines()
            if line.startswith("acl compose_services")
        )
        assert "gufo-tts" in denied.split(), conf


def test_the_config_serves_the_catalog_models_and_reading_ones_on_the_npu_too() -> None:
    models = _config()["models"]
    assert list(models) == [
        "qwen3-tts",
        "qwen3-tts-npu",
        "qwen3-tts-base",
        "qwen3-tts-base-npu",
        "qwen3-tts-design",
    ]
    for name, model in models.items():
        cmd = " ".join(model["cmd"].split())
        folder = (
            catalog.QWEN3_TTS_BASE_DIR
            if "-base" in name
            else catalog.QWEN3_TTS_DESIGN_DIR
            if "-design" in name
            else catalog.QWEN3_TTS_DIR
        )
        assert f"--model /models/{folder}" in cmd
        assert f"--served-model-name {name}" in cmd
        assert cmd.startswith("gufo serve --host 127.0.0.1 --port ${PORT} tts ")
        assert ("--npu" in cmd.split()) == name.endswith("-npu")
        assert model["checkEndpoint"] == "/ready"
        # Gufo's speech server never unloads on its own; the idle ttl returns its memory.
        assert model["ttl"] > 0
