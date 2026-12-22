from jbrain.llm import engine


def test_parse_reads_every_value_as_gufo() -> None:
    # A stored retired engine (or anything else) is Gufo: the only engine left.
    for value in ("gufo", "standard", "flash-next", None, "", "Flash-Next", 3, ["gufo"]):
        assert engine.parse(value) == engine.GUFO


def test_gufo_has_its_own_service_and_config_file() -> None:
    assert engine.SERVICE == {engine.GUFO: "gufo"}
    assert engine.config_path("/models", engine.GUFO) == "/models/llama-swap.gufo.yaml"


def test_models_for_leaves_out_an_entry_that_serves_nothing() -> None:
    models = [
        {"id": "qwen4-35b-a3b-q8e", "serves": False},  # a weights base
        {"id": "qwen4-35b-a3b-q8e-gufo", "engine": "gufo"},
        {"id": "an-older-manifest-row"},  # predates the field: it serves
    ]
    assert [m["id"] for m in engine.models_for(engine.GUFO, models)] == [
        "qwen4-35b-a3b-q8e-gufo",
        "an-older-manifest-row",
    ]
