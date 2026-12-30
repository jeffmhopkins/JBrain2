"""Pyright must type-check against the Python the api image runs, not CI's newer venv:
typing.TypeIs (3.13) passed CI on 3.13 and crash-looped the box's 3.12 api at import."""

import re
import tomllib
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]


def test_pyright_targets_the_api_image_python() -> None:
    dockerfile = (BACKEND / "Dockerfile").read_text()
    match = re.search(r"^FROM python:(\d+\.\d+)", dockerfile, re.MULTILINE)
    assert match, "backend/Dockerfile no longer starts FROM python:X.Y"
    pyproject = tomllib.loads((BACKEND / "pyproject.toml").read_text())
    assert pyproject["tool"]["pyright"]["pythonVersion"] == match.group(1)
