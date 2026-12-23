"""The C parser must read every file the app hands it exactly as the Python one did."""

from pathlib import Path

import pytest
import yaml

import jbrain
from jbrain import fastyaml

_SRC = Path(jbrain.__file__).parent


def _sources() -> list[tuple[str, str]]:
    out = [(p.name, p.read_text(encoding="utf-8")) for p in sorted(_SRC.rglob("*.yaml"))]
    for pattern in ("*.tool", "*.prompt"):
        for path in sorted(_SRC.rglob(pattern)):
            _, front, _ = path.read_text(encoding="utf-8").split("---\n", 2)
            out.append((path.name, front))
    return out


def test_every_shipped_file_parses_the_same_on_both_parsers() -> None:
    sources = _sources()
    assert len(sources) > 100
    for name, text in sources:
        assert fastyaml.safe_load(text) == yaml.safe_load(text), name


def test_it_stays_a_safe_loader_with_the_same_errors() -> None:
    with pytest.raises(yaml.YAMLError):
        fastyaml.safe_load("!!python/object/apply:os.getcwd []")
    with pytest.raises(yaml.YAMLError):
        fastyaml.safe_load("a: [1")


def test_this_build_has_the_c_parser() -> None:
    """The fallback works but costs every start most of a second; say so if a wheel drops it."""
    assert issubclass(fastyaml._LOADER, yaml.CSafeLoader)
