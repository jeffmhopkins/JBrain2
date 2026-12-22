"""Reading the served shape back out of the config we wrote.

The update smoketest runs under `docker compose run --rm --no-deps`, so it cannot read the
operator's overrides from the settings table, and once sized its pre-flight off the CATALOG
window while the engine served the operator's — an abort that rolled the engine back for the
wrong reason. Reading the config closes the gap without a database, and cannot drift from the
served command because it IS the served command.
"""

import pathlib

from jbrain.llm import llama_swap_config, local_catalog
from tests.unit.test_gufo_engine import _lay_down, _manifest

Q4 = local_catalog.GUFO_QWEN4_ID


def _q4() -> local_catalog.LocalModel:
    model = local_catalog.get(Q4)
    assert model is not None and model.kv_pool is not None
    return model


def test_the_catalog_default_round_trips(tmp_path: pathlib.Path) -> None:
    _lay_down(tmp_path)
    llama_swap_config.write(str(tmp_path), _manifest())
    model = _q4()
    shapes = llama_swap_config.served_shape_from_config(str(tmp_path))
    assert shapes[model.served_model] == (model.context_window, model.default_slots)
    cells = llama_swap_config.served_pool_cells_from_config(str(tmp_path))
    assert cells[model.served_model] == model.kv_pool.n_ctx  # type: ignore[union-attr]


def test_an_operator_pool_override_is_what_comes_back(tmp_path: pathlib.Path) -> None:
    """The whole point: the smoketest must see the pool the operator chose, not the catalog's."""
    _lay_down(tmp_path)
    llama_swap_config.write(str(tmp_path), _manifest(), windows={Q4: 1572864})
    cells = llama_swap_config.served_pool_cells_from_config(str(tmp_path))
    assert cells[_q4().served_model] == 1572864


def test_a_missing_config_falls_back_rather_than_raising(tmp_path: pathlib.Path) -> None:
    """Best-effort by design: a box mid-provision has no config yet."""
    assert llama_swap_config.served_shape_from_config(str(tmp_path)) == {}
    assert llama_swap_config.served_pool_cells_from_config(str(tmp_path)) == {}


def test_a_corrupt_config_falls_back_rather_than_raising(tmp_path: pathlib.Path) -> None:
    (tmp_path / "llama-swap.gufo.yaml").write_text("models: [this is not: valid: yaml")
    assert llama_swap_config.served_shape_from_config(str(tmp_path)) == {}
