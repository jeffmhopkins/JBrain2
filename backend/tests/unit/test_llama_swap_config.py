"""llama-swap config generation for Gufo: filename resolution, the required-file check the
provisioning scripts filter downloads by, the no-op write, and the deploy CLI's handling of
the operator's saved overrides."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from jbrain.llm import engine, llama_swap_config, local_catalog
from tests.unit.test_gufo_engine import _lay_down, _manifest

_GUFO_FILE = "llama-swap.gufo.yaml"


@pytest.fixture(autouse=True)
def _no_saved_selections() -> None:
    local_catalog.set_kv_type_selection({})
    local_catalog.set_cache_ram_selection({})


def _plain() -> list[dict[str, object]]:
    # Two bare manifest entries: what `unresolved_ids` and `resolve_weight` read, engine aside.
    return [
        {"id": "model-a", "served_model": "model-a", "gguf_include": "*Q8_0*.gguf",
         "mmproj_include": "mmproj*.gguf", "context_window": 32768},
        {"id": "model-b", "served_model": "model-b", "gguf_include": "*mxfp4*.gguf",
         "mmproj_include": None, "context_window": 131072},
    ]  # fmt: skip


def _lay_down_plain(root: Path) -> None:
    (root / "model-a").mkdir()
    (root / "model-a" / "model-Q8_0.gguf").write_bytes(b"\0")
    (root / "model-a" / "mmproj-f16.gguf").write_bytes(b"\0")
    (root / "model-b").mkdir()
    (root / "model-b" / "model-mxfp4.gguf").write_bytes(b"\0")


def _no_overrides() -> tuple[dict[str, int], dict[str, int], dict[str, list[str]]]:
    return {}, {}, {}


def test_resolve_weight_requires_a_complete_shard_set(tmp_path: Path) -> None:
    d = tmp_path / "m"
    d.mkdir()
    (d / "w-00001-of-00002.gguf").write_bytes(b"\0")  # missing shard 2 of 2
    with pytest.raises(FileNotFoundError):
        llama_swap_config.resolve_weight(str(tmp_path), "m", "*.gguf")


def test_resolve_weight_missing_file_raises(tmp_path: Path) -> None:
    (tmp_path / "m").mkdir()
    with pytest.raises(FileNotFoundError):
        llama_swap_config.resolve_weight(str(tmp_path), "m", "*.gguf")


def test_resolve_weight_finds_shards_nested_in_a_quant_subdir(tmp_path: Path) -> None:
    # Unsloth's UD-Q* repos nest the shards in a quant subdir, so hf saves them under
    # <id>/<quant>/. The resolver must find them recursively and return the path RELATIVE to
    # the model dir (so the gateway's /models/<id>/<rel> resolves).
    sub = tmp_path / "big-model" / "UD-Q4_K_XL"
    sub.mkdir(parents=True)
    for i in (1, 2, 3):
        (sub / f"Big-UD-Q4_K_XL-0000{i}-of-00003.gguf").write_bytes(b"\0")
    # An hf .cache staging dir alongside must be ignored.
    cache = tmp_path / "big-model" / ".cache" / "huggingface" / "download"
    cache.mkdir(parents=True)
    (cache / "Big-UD-Q4_K_XL-00001-of-00003.gguf").write_bytes(b"\0")
    rel = llama_swap_config.resolve_weight(str(tmp_path), "big-model", "*UD-Q4_K_XL*.gguf")
    assert rel == "UD-Q4_K_XL/Big-UD-Q4_K_XL-00001-of-00003.gguf"


def test_unresolved_ids_is_empty_when_every_required_file_is_present(tmp_path: Path) -> None:
    _lay_down_plain(tmp_path)
    assert llama_swap_config.unresolved_ids(str(tmp_path), _plain()) == ()


def test_unresolved_ids_catches_a_model_that_gained_a_required_file(tmp_path: Path) -> None:
    # A model's required file set changes between releases (an entry gains a projector). Its
    # directory still holds last release's weights, so a `*.gguf` presence check would read it
    # as complete and skip the download, and the render would then fail on the missing file.
    _lay_down_plain(tmp_path)
    manifest = _plain()
    manifest[1]["mmproj_include"] = "mmproj-F16.gguf"  # newly required, not on disk
    assert llama_swap_config.unresolved_ids(str(tmp_path), manifest) == ("model-b",)
    (tmp_path / "model-b" / "mmproj-F16.gguf").write_bytes(b"\0")
    assert llama_swap_config.unresolved_ids(str(tmp_path), manifest) == ()


def test_unresolved_ids_catches_missing_weights_and_incomplete_shards(tmp_path: Path) -> None:
    _lay_down_plain(tmp_path)
    (tmp_path / "nothing-here").mkdir()
    manifest = _plain()
    manifest.append({**manifest[0], "id": "nothing-here", "served_model": "nothing-here"})
    assert "nothing-here" in llama_swap_config.unresolved_ids(str(tmp_path), manifest)
    # A shard set claiming 2 parts but holding 1 resolves as incomplete, not as "present".
    shard_dir = tmp_path / "sharded"
    shard_dir.mkdir()
    (shard_dir / "model-Q8_0-00001-of-00002.gguf").write_bytes(b"\0")
    manifest.append({**manifest[0], "id": "sharded", "served_model": "sharded"})
    assert "sharded" in llama_swap_config.unresolved_ids(str(tmp_path), manifest)


def test_check_cli_prints_the_incomplete_ids(tmp_path: Path) -> None:
    """The provisioning scripts' download filter runs through this CLI, so its contract (ids one
    per line on stdout, exit 0, empty when everything resolves) is what the shell parses. Run as
    they run it: read in-process, another test's app logging from its own thread lands in the
    same captured stdout."""
    _lay_down_plain(tmp_path)

    def check(manifest: list[dict[str, object]]) -> str:
        return subprocess.run(
            [sys.executable, "-m", "jbrain.llm.llama_swap_config", "--check", str(tmp_path)],
            env={**os.environ, "MANIFEST": json.dumps(manifest)},
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    manifest = _plain()
    manifest[1]["mmproj_include"] = "mmproj-F16.gguf"
    assert check(manifest).splitlines() == ["model-b"]
    assert check(_plain()) == ""


def test_dropping_an_overridden_flag_never_swallows_the_flag_after_it() -> None:
    """A boolean flag has no value to consume, so overriding one must not eat what follows."""
    got = llama_swap_config._drop_operator_overridden(
        ["--enable-yarn", "--context", "32768"], ["--enable-yarn"]
    )
    assert got == ["--context", "32768"]
    # A valued flag still takes its value with it, and only its own.
    got2 = llama_swap_config._drop_operator_overridden(
        ["--speculative", "mtp", "--sessions", "4"], ["--speculative"]
    )
    assert got2 == ["--sessions", "4"]
    assert llama_swap_config._drop_operator_overridden(["--sessions", "4"], []) == [
        "--sessions",
        "4",
    ]


def test_an_empty_roster_renders_no_models(tmp_path: Path) -> None:
    assert "models: {}" in llama_swap_config.render([], str(tmp_path))


def test_write_is_atomic_and_lands_in_gufos_file(tmp_path: Path) -> None:
    _lay_down(tmp_path)
    path = llama_swap_config.write(str(tmp_path), _manifest())
    assert Path(path).name == _GUFO_FILE == engine.CONFIG_FILE[engine.GUFO]
    assert local_catalog.GUFO_QWEN4_ID in Path(path).read_text()
    # No leftover temp file from the atomic rename.
    assert not list(tmp_path.glob("*.tmp"))


def test_an_unchanged_config_is_not_rewritten(tmp_path: Path) -> None:
    """Rewriting the config makes llama-swap's `--watch-config` reload, which stops the engine,
    so an unchanged render must not touch the file at all. mtime is the assertion: content
    equality alone would still pass while the file was being replaced underneath."""
    _lay_down(tmp_path)
    path = Path(llama_swap_config.write(str(tmp_path), _manifest()))
    first = path.stat().st_mtime_ns
    before = path.read_text()
    assert Path(llama_swap_config.write(str(tmp_path), _manifest())) == path
    assert path.stat().st_mtime_ns == first
    assert path.read_text() == before


def test_a_real_change_still_rewrites(tmp_path: Path) -> None:
    """The other half: a change to the served command MUST write, so Gufo relaunches on it."""
    _lay_down(tmp_path)
    path = Path(llama_swap_config.write(str(tmp_path), _manifest()))
    first = path.stat().st_mtime_ns
    llama_swap_config.write(
        str(tmp_path),
        _manifest(),
        extra_args={local_catalog.GUFO_QWEN4_ID: ["--log-level", "debug"]},
    )
    assert path.stat().st_mtime_ns != first, "a real config change did not reach the gateway"
    assert "--log-level debug" in path.read_text()


def test_one_models_bad_stored_flag_is_dropped_and_reported(tmp_path: Path) -> None:
    """A stored flag off Gufo's allowlist (a llama-server one saved before the cut) is not
    served; the model keeps its catalog flags and the reason is reported."""
    _lay_down(tmp_path)
    rejected: dict[str, str] = {}
    text = llama_swap_config.render(
        _manifest(),
        str(tmp_path),
        extra_args={local_catalog.GUFO_QWEN4_ID: ["--cache-ram", "8192"]},
        rejected=rejected,
    )
    assert "--cache-ram 8192" not in text
    assert list(rejected) == [local_catalog.GUFO_QWEN4_ID]
    assert "extra-args" in rejected[local_catalog.GUFO_QWEN4_ID]


def test_main_writes_gufos_file_with_or_without_the_engine_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The deploy sync passes `--engine gufo`; the flag is optional since Gufo is the only one.
    monkeypatch.setattr(llama_swap_config, "_saved_overrides", _no_overrides)
    _lay_down(tmp_path)
    monkeypatch.setenv("MANIFEST", json.dumps(_manifest()))
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert local_catalog.GUFO_QWEN4_ID in (tmp_path / _GUFO_FILE).read_text()
    (tmp_path / _GUFO_FILE).unlink()
    assert llama_swap_config._main(["--engine", "gufo", str(tmp_path)]) == 0
    assert (tmp_path / _GUFO_FILE).exists()
    assert not (tmp_path / "llama-swap.yaml").exists()


def test_cli_rejects_an_unknown_engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANIFEST", "[]")
    assert llama_swap_config._main(["--engine", "nope", str(tmp_path)]) == 2
    assert llama_swap_config._main(["--engine", "standard", str(tmp_path)]) == 2
    assert llama_swap_config._main([str(tmp_path), "--engine"]) == 2


def test_main_applies_saved_extra_args_so_an_update_keeps_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The deploy re-stamp must carry the saved flag overrides, or an Ops → Update silently
    drops a flag the operator set remotely."""
    _lay_down(tmp_path)
    saved = {local_catalog.GUFO_QWEN4_ID: ["--log-level", "debug"]}
    monkeypatch.setattr(llama_swap_config, "_saved_overrides", lambda: ({}, {}, saved))
    monkeypatch.setenv("MANIFEST", json.dumps(_manifest()))
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert "--log-level debug" in (tmp_path / _GUFO_FILE).read_text()


def test_main_serves_the_rest_and_says_why_when_a_stored_flag_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _lay_down(tmp_path)
    saved = {local_catalog.GUFO_QWEN4_ID: ["--cache-ram", "8192"]}
    monkeypatch.setattr(llama_swap_config, "_saved_overrides", lambda: ({}, {}, saved))
    monkeypatch.setenv("MANIFEST", json.dumps(_manifest()))
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert "--cache-ram 8192" not in (tmp_path / _GUFO_FILE).read_text()
    err = capsys.readouterr().err
    assert f"{local_catalog.GUFO_QWEN4_ID}: its saved launch flags were NOT applied" in err


def test_main_leaves_the_file_and_exits_zero_when_a_render_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal the renderer cannot drop per model (a catalog or generated token) must not
    fail the model sync, which runs under `set -eu`."""
    _lay_down(tmp_path)
    existing = tmp_path / _GUFO_FILE
    existing.write_text("models: {}\n")
    monkeypatch.setattr(llama_swap_config, "_saved_overrides", _no_overrides)
    manifest = _manifest()
    manifest[0]["served_model"] = "qwen 4"  # whitespace: refused by the hard wall
    monkeypatch.setenv("MANIFEST", json.dumps(manifest))
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert existing.read_text() == "models: {}\n"


def test_a_settings_read_that_fails_leaves_the_existing_config_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A DB blink during a sync must NOT re-stamp the config without the operator's overrides:
    the api would rewrite it back on its next load, and each rewrite reloads llama-swap, which
    stops the engine. Exit 0 all the same, since the sync runs under `set -eu`."""
    _lay_down(tmp_path)
    saved = {local_catalog.GUFO_QWEN4_ID: ["--log-level", "debug"]}
    monkeypatch.setattr(llama_swap_config, "_saved_overrides", lambda: ({}, {}, saved))
    monkeypatch.setenv("MANIFEST", json.dumps(_manifest()))
    assert llama_swap_config._main([str(tmp_path)]) == 0
    good = (tmp_path / _GUFO_FILE).read_text()

    def _blink() -> None:
        raise llama_swap_config.OverridesUnavailable("connection refused")

    monkeypatch.setattr(llama_swap_config, "_saved_overrides", _blink)
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert (tmp_path / _GUFO_FILE).read_text() == good


def test_a_settings_read_that_fails_still_writes_a_first_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no config yet there is nothing to protect and the gateway cannot start, so catalog
    defaults beat refusing. Pinned so "refuse to overwrite" cannot widen into "never write"."""
    _lay_down(tmp_path)

    def _blink() -> None:
        raise llama_swap_config.OverridesUnavailable("connection refused")

    monkeypatch.setattr(llama_swap_config, "_saved_overrides", _blink)
    monkeypatch.setenv("MANIFEST", json.dumps(_manifest()))
    assert not (tmp_path / _GUFO_FILE).exists()
    assert llama_swap_config._main([str(tmp_path)]) == 0
    assert (tmp_path / _GUFO_FILE).exists()
