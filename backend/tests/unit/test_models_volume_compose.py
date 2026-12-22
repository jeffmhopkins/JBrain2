"""The models volume's deploy guarantees, asserted on the compose file: the engine reads the
weights read-only, and the api, which installs them and writes the engine's config, mounts the
same volume read-write."""

from pathlib import Path

import yaml

_COMPOSE = Path(__file__).resolve().parents[3] / "deploy" / "docker-compose.yml"


def _volumes(service: str) -> list[str]:
    spec = yaml.safe_load(_COMPOSE.read_text())
    return [str(v) for v in spec["services"][service].get("volumes", ())]


def test_the_engine_cannot_write_the_weights() -> None:
    """Gufo, the only on-box engine, keeps its prompt cache in its own volume and saves no slot
    files, so it needs no writable carve-out of the weights: the inference process gets the
    weights read-only and nothing under them it can write."""
    volumes = _volumes("gufo")
    assert "./local-models:/models:ro" in volumes, (
        "the weights mount must stay READ-ONLY — the inference process must never be able to "
        "touch a weight file"
    )
    assert not [v for v in volumes if ":/models/" in v and not v.endswith(":ro")], (
        "a writable bind under /models gives the inference process a write path into the weights"
    )


def test_the_api_can_write_the_models_volume() -> None:
    # Installs, removals and the config re-stamp run in the api against its own mount of the
    # same volume; an :ro there would turn every write into a failure.
    volumes = _volumes("api")
    assert "./local-models:/data/local-models" in volumes, (
        "the api must mount local-models READ-WRITE — it installs and removes weights and "
        "writes the engine's llama-swap config"
    )
