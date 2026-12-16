"""aidetect sidecar: on-box "was this made by AI?" detectors, CPU only.

POST /detect/image takes the raw image bytes and returns one shared result shape:

    {"verdict": "likely_ai" | "likely_not_ai" | "uncertain",
     "models": [{"name", "probability", "flagged"}], "caveats": [str], "width", "height"}

Two open image detectors run side by side, because no single open model is reliable on
the newest generators and their blind spots differ (docs/reference/SERVICES.md, `aidetect`):

- Smaug-AI-Image-Detector (Abacus.AI, Apache-2.0): an EmbeddingGemma-2 image encoder with
  a linear head, scored on three 528 px crops at native resolution.
- GPTTrace v7 (CC BY-SA 4.0 weights): a PE-Core-L/14 classifier, run as its fp16-weight
  ONNX export over a centre crop and the whole image squashed to 448 px.

The verdict only says "likely AI" or "likely not AI" when both agree; a split is
"uncertain". A score is evidence, not proof, and the tool that reports it says so.

**Residency.** The box's LLMs share its RAM with everything else, and the residency
ledger reads free memory when it plans a model load, so this sidecar must stay small and
predictable. One process-wide lock means at most ONE detector is ever loaded: a check loads
Smaug, scores, frees it, then does the same for GPTTrace, and the freed heap is handed back
to the OS (malloc_trim). Nothing stays loaded between checks: keeping a model warm saved no
load (the other model still has to be swapped in) and left 3-5 GB resident. The measured
figures live in SERVICES.md's `aidetect` row. /healthz never touches a model.

Internal-only: the api is the sole caller, and nothing it is shown is kept.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import math
import os
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request, Response
from PIL import Image, ImageOps

_MODELS_DIR = os.environ.get("AIDETECT_MODELS_DIR", "/app/models")
# Far above any phone photo, far below a decompression bomb's worth of RGB in memory.
_MAX_PIXELS = 80_000_000
_MAX_BYTES = 40 * 1024 * 1024
# Below this the detectors see upscaled pixels, not the generator's own, and both model
# cards say their scores weaken.
_SMALL_SIDE = 256

Image.MAX_IMAGE_PIXELS = _MAX_PIXELS
_log = logging.getLogger("aidetect")

Scorer = Callable[[Any, Image.Image], dict[str, Any]]


def _sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x)) if x >= 0 else math.exp(x) / (1.0 + math.exp(x))


def combine(models: list[dict[str, Any]]) -> str:
    """One verdict from the models that ran: unanimous flags decide, a split is uncertain.

    Unanimity rather than an average because the two models are calibrated differently
    (GPTTrace's threshold sits at a 3% false-positive point, Smaug's at 0.5), so a mean
    of their probabilities would be a number neither model stands behind."""
    if not models:
        return "uncertain"
    flags = [bool(m["flagged"]) for m in models]
    if all(flags):
        return "likely_ai"
    if not any(flags):
        return "likely_not_ai"
    return "uncertain"


def decode(data: bytes) -> Image.Image:
    """The image upright and in RGB, or ValueError for anything that isn't one."""
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("could not decode image") from exc
    return ImageOps.exif_transpose(img).convert("RGB")


# Smaug's training geometry: shorter side to 576 (or up to 528), then 528 px crops.
_SMAUG_CROP, _SMAUG_SIDE, _SMAUG_TOKENS = 528, 576, 140


def smaug_views(img: Image.Image) -> list[Image.Image]:
    """Start, centre and end crops along the long side, as the model card scores them."""
    w, h = img.size
    if min(w, h) > _SMAUG_SIDE:
        s = _SMAUG_SIDE / min(w, h)
        img = img.resize((round(w * s), round(h * s)), Image.Resampling.LANCZOS)
    elif min(w, h) < _SMAUG_CROP:
        s = _SMAUG_CROP / min(w, h)
        img = img.resize((math.ceil(w * s), math.ceil(h * s)), Image.Resampling.BICUBIC)
    w, h = img.size
    c = _SMAUG_CROP
    cx, cy = (w - c) // 2, (h - c) // 2
    if w >= h:
        return [img.crop((x, cy, x + c, cy + c)) for x in (0, cx, w - c)]
    return [img.crop((cx, y, cx + c, y + c)) for y in (0, cy, h - c)]


def gpttrace_views(img: Image.Image, res: int) -> list[Image.Image]:
    """A centre crop after a short-side resize, and the whole frame squashed square."""
    w, h = img.size
    s = res / min(w, h)
    r = img.resize((max(res, round(w * s)), max(res, round(h * s))), Image.Resampling.BICUBIC)
    cx, cy = (r.width - res) // 2, (r.height - res) // 2
    return [
        r.crop((cx, cy, cx + res, cy + res)),
        img.resize((res, res), Image.Resampling.BICUBIC),
    ]


def _release_heap() -> None:
    """Hand freed memory back to the OS. Without it glibc keeps torch's and onnxruntime's
    freed arenas mapped, and an "unloaded" model still holds 1-2 GB of RSS (measured)."""
    import ctypes
    import gc

    gc.collect()
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL("libc.so.6").malloc_trim(0)


def _load_smaug() -> Any:
    import torch
    from sentence_transformers import SentenceTransformer

    torch.set_grad_enabled(False)
    # float32: the model card notes it is unstable in fp16, and CPU bf16 buys little.
    st = SentenceTransformer(
        os.path.join(_MODELS_DIR, "smaug"),
        device="cpu",
        local_files_only=True,
        config_kwargs={"audio_config": None},
        model_kwargs={"torch_dtype": torch.float32},
    )
    ip = st[0].processor.image_processor
    ip.max_soft_tokens = ip.image_seq_length = _SMAUG_TOKENS
    return st


def _run_smaug(st: Any, img: Image.Image) -> dict[str, Any]:
    views = smaug_views(img)
    logits = st.encode([{"image": v} for v in views], batch_size=len(views), convert_to_tensor=True)
    # Average the crops' logits, then squash: the card's own scoring.
    p = _sigmoid(float(logits.float().view(-1).mean()))
    return {"name": "smaug", "probability": round(p, 4), "flagged": p >= 0.5}


def _load_gpttrace() -> Any:
    import onnxruntime as ort

    base = os.path.join(_MODELS_DIR, "gpttrace")
    with open(os.path.join(base, "config.json")) as f:
        cfg = json.load(f)
    opts = ort.SessionOptions()
    opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    session = ort.InferenceSession(
        os.path.join(base, "model.onnx"), opts, providers=["CPUExecutionProvider"]
    )
    return session, cfg


def _run_gpttrace(loaded: Any, img: Image.Image) -> dict[str, Any]:
    import numpy as np

    session, cfg = loaded
    res = int(cfg["res"])
    mean = np.array(cfg["mean"], np.float32)
    std = np.array(cfg["std"], np.float32)
    x = np.stack(
        [(np.asarray(v, np.float32) / 255 - mean) / std for v in gpttrace_views(img, res)]
    ).transpose(0, 3, 1, 2)
    out = session.run(None, {session.get_inputs()[0].name: x})[0]
    # The offset moves logit 0 to the operating point where 3% of real photos flag.
    logit = float(np.asarray(out, np.float32).reshape(-1).mean()) - float(cfg.get("offset", 0.0))
    p = _sigmoid(logit)
    return {"name": "gpttrace", "probability": round(p, 4), "flagged": logit > 0}


_DETECTORS: tuple[tuple[str, Callable[[], Any], Scorer], ...] = (
    ("smaug", _load_smaug, _run_smaug),
    ("gpttrace", _load_gpttrace, _run_gpttrace),
)

# Every check runs under this one lock, so two detectors (or, later, a text detector) are
# never resident together: the peak is one model, never the sum.
_SERIAL = asyncio.Lock()


def _score_once(loader: Callable[[], Any], run: Scorer, img: Image.Image) -> dict[str, Any]:
    """Load, score and free one model inside a single worker-thread call. Keeping the model
    a local of this frame is what makes the free deterministic: when the model object lived
    on the event-loop side, one cold check in five still held the first model while the
    second loaded (a measured 4.9 GB peak instead of 3.2)."""
    model = loader()
    try:
        return run(model, img)
    finally:
        del model
        _release_heap()


async def detect_image(data: bytes) -> dict[str, Any]:
    img = decode(data)
    w, h = img.size
    caveats: list[str] = []
    if min(w, h) < _SMALL_SIDE:
        caveats.append(f"The image is small ({w}x{h}), so the scores are less reliable.")
    models: list[dict[str, Any]] = []
    async with _SERIAL:
        for name, loader, run in _DETECTORS:
            try:
                models.append(await asyncio.to_thread(_score_once, loader, run, img))
            except Exception as exc:  # noqa: BLE001 - one failing must not hide the other's answer
                _log.warning("aidetect model %s failed: %r", name, exc)
                caveats.append(f"The {name} detector failed; only the other one answered.")
    if not models:
        raise RuntimeError("no detector could run")
    return {
        "verdict": combine(models),
        "models": models,
        "caveats": caveats,
        "width": w,
        "height": h,
    }


app = FastAPI()


def _error(status: int, message: str) -> Response:
    return Response(
        content=json.dumps({"error": message}), status_code=status, media_type="application/json"
    )


@app.post("/detect/image")
async def detect_image_route(request: Request) -> Response:
    data = await request.body()
    if not data:
        return _error(400, "empty body")
    if len(data) > _MAX_BYTES:
        return _error(413, "image too large")
    try:
        result = await detect_image(data)
    except ValueError as exc:
        return _error(400, str(exc))
    except RuntimeError as exc:
        return _error(503, str(exc))
    return Response(content=json.dumps(result), media_type="application/json")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    # Never touches a model: a probe must not load ~3 GB of weights.
    return {"status": "ok"}
