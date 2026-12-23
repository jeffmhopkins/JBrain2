"""The real YOLOX-nano on the committed public-domain test picture (tests/fixtures/cameras):
it must find the person, and nothing a rule could mistake for one in an empty frame.

Skipped unless onnxruntime is importable and the weights are on disk: they live in the
rapidocr image (deploy/Dockerfile.rapidocr bakes them, pinned by sha256, and its build runs
the same check), never in git. `scripts/dev-setup.sh` fetches them to the path below; run
with `uv run --with onnxruntime==1.20.1 pytest tests/unit/test_object_detector_model.py`.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import types
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

_ROOT = Path(__file__).resolve().parents[3]
_SIDECAR = _ROOT / "deploy" / "rapidocr" / "objects.py"
PERSON_JPG = _ROOT / "backend" / "tests" / "fixtures" / "cameras" / "person.jpg"
WEIGHTS = Path(
    os.environ.get(
        "JBRAIN_YOLOX_NANO", Path.home() / ".cache" / "jbrain" / "models" / "yolox_nano.onnx"
    )
)


def sidecar_objects() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("rapidocr_objects_model", _SIDECAR)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["rapidocr_objects_model"] = mod
    spec.loader.exec_module(mod)
    return mod


def pil_resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    return np.asarray(Image.fromarray(image).resize((width, height), Image.Resampling.BILINEAR))


def real_session() -> object:
    """The model on one CPU thread, as the sidecar runs it; skips when it can't be had."""
    ort = pytest.importorskip("onnxruntime")
    if not WEIGHTS.is_file():
        pytest.skip(f"no YOLOX-nano weights at {WEIGHTS} (scripts/dev-setup.sh fetches them)")
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.inter_op_num_threads = 1
    return ort.InferenceSession(str(WEIGHTS), options, providers=["CPUExecutionProvider"])


def bgr(path: Path) -> np.ndarray:
    return np.ascontiguousarray(np.asarray(Image.open(path).convert("RGB"))[..., ::-1])


def test_the_model_finds_the_person() -> None:
    session = real_session()
    mod = sidecar_objects()
    found = mod.detect(session, bgr(PERSON_JPG), pil_resize)
    assert found and found[0].cls == "person" and found[0].score > 0.6
    box = found[0]
    # Most of the picture is her.
    assert (box.x2 - box.x1) * (box.y2 - box.y1) > 0.4 * 192 * 192


def test_the_model_finds_the_person_small_in_a_frame_and_in_a_crop() -> None:
    session = real_session()
    mod = sidecar_objects()
    frame = np.full((360, 640, 3), 90, np.uint8)
    frame[160:352, 400:592] = bgr(PERSON_JPG)
    whole = mod.detect(session, frame, pil_resize)
    assert whole and whole[0].cls == "person"
    assert 380 < whole[0].x1 < 420 and whole[0].y2 > 330
    cropped = mod.detect(session, frame, pil_resize, crop=[55, 30, 45, 70])
    assert cropped and cropped[0].cls == "person"
    assert abs(cropped[0].x1 - whole[0].x1) < 12


def test_an_empty_frame_has_nothing_in_it() -> None:
    session = real_session()
    mod = sidecar_objects()
    assert mod.detect(session, np.full((360, 640, 3), 90, np.uint8), pil_resize) == []
