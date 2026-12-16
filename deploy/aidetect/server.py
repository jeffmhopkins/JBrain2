"""aidetect sidecar: on-box "was this made by AI?" detectors, CPU only.

POST /detect/image takes the raw image bytes and POST /detect/text takes JSON {"text"};
both return one shared result shape:

    {"verdict": "likely_ai" | "likely_not_ai" | "uncertain",
     "models": [{"name", "probability", "flagged"}], "caveats": [str], ...}

(an image answer adds "width" and "height", a text answer "words" and "windows").

Two open image detectors run side by side, because no single open model is reliable on
the newest generators and their blind spots differ (docs/reference/SERVICES.md, `aidetect`):

- Smaug-AI-Image-Detector (Abacus.AI, Apache-2.0): an EmbeddingGemma-2 image encoder with
  a linear head, scored on three 528 px crops at native resolution.
- GPTTrace v7 (CC BY-SA 4.0 weights): a PE-Core-L/14 classifier, run as its fp16-weight
  ONNX export over a centre crop and the whole image squashed to 448 px.

The verdict only says "likely AI" or "likely not AI" when both agree; a split is
"uncertain". A score is evidence, not proof, and the tool that reports it says so.

One open text detector, Desklib AI Text Detector v1.01 (MIT): a DeBERTa-v3-large encoder
with a mean-pooled linear head. It led the 2026 open-detector benchmark
(github.com/monperrus/comparison-llm-detectors); the zero-shot perplexity methods
(Binoculars, Fast-DetectGPT) scored worse there and need two 7B models' full logits.

**Residency.** The box's LLMs share its RAM with everything else, and the residency
ledger reads free memory when it plans a model load, so this sidecar must stay small and
predictable. Each model is admitted, loaded, run and freed in turn: before a load the
sidecar reads the box's MemAvailable and loads only if the model's measured peak still
leaves the box's free-RAM floor untouched (the same "Free-RAM headroom" the LLM evictor
keeps, sent by the api with each request), so a check never squeezes a resident LLM or
makes the evictor's next plan see less room than it expects; a model that doesn't fit is
skipped and said so, never forced. One process-wide lock means at most ONE detector is
ever loaded: a check loads Smaug, scores, frees it, then does the same for GPTTrace, and
the freed heap is handed back to the OS (malloc_trim). Nothing stays loaded between
checks: keeping a model warm saved no load (the other model still has to be swapped in)
and left 3-5 GB resident. The measured figures live in SERVICES.md's `aidetect` row.
/healthz never touches a model.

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
import struct
import warnings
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

# A scorer takes the loaded model and its input: a decoded image here, a text's str for
# the text detector.
Scorer = Callable[[Any, Any], dict[str, Any]]

# The floor used when a caller sends none: the LLM evictor's own default headroom.
_DEFAULT_FREE_FRACTION = 0.15
_GIB = 1024**3


class NotEnoughMemory(RuntimeError):
    """A model was not loaded because the box can't spare its peak above the free-RAM floor."""

    def __init__(self, name: str, need: int, available: int, floor: int) -> None:
        super().__init__(f"{name} needs {need} bytes; {available} available, floor {floor}")
        self.name = name
        self.need = need
        self.available = available
        self.floor = floor


def meminfo() -> tuple[int, int]:
    """(MemTotal, MemAvailable) in bytes. /proc/meminfo is not namespaced, so inside the
    container this is the whole box's memory, which is the pool the LLMs share."""
    values: dict[str, int] = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(rest.split()[0]) * 1024
    return values["MemTotal"], values["MemAvailable"]


_CGROUP = "/sys/fs/cgroup"


def cgroup_headroom() -> int | None:
    """What the container's own memory limit still allows, or None when it has none.

    Counted against `anon` (memory.stat), not memory.current: current also holds the page
    cache of weights read on an earlier check, which the kernel reclaims before it would
    refuse a load, so counting it would refuse a model that fits."""
    try:
        with open(f"{_CGROUP}/memory.max") as f:
            raw = f.read().strip()
        if raw == "max":
            return None
        limit = int(raw)
        with open(f"{_CGROUP}/memory.stat") as f:
            anon = next(int(line.split()[1]) for line in f if line.startswith("anon "))
    except (OSError, ValueError, StopIteration):
        return None
    return limit - anon


def admit(name: str, need: int, free_fraction: float) -> None:
    """Raise NotEnoughMemory unless loading `need` bytes leaves the box's free-RAM floor
    untouched and fits under the container's own limit."""
    total, available = meminfo()
    floor = int(total * free_fraction)
    room = cgroup_headroom()
    if available - need < floor or (room is not None and room < need):
        raise NotEnoughMemory(name, need, available, floor)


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


# The formats a phone, a browser or a generator hands out. Pillow would otherwise sniff
# and parse dozens more, each one more parser for an untrusted upload to reach.
_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF")


def decode(data: bytes) -> Image.Image:
    """The image upright and in RGB, or ValueError for anything that isn't one.

    Pillow only WARNS between MAX_IMAGE_PIXELS and twice that; the warning is raised here,
    so an image past the cap is refused, never decoded into a few hundred MB first."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data), formats=_FORMATS)
            img.load()
            return ImageOps.exif_transpose(img).convert("RGB")
    except (
        OSError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        SyntaxError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        struct.error,
    ) as exc:
        raise ValueError("could not decode image") from exc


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
    # Image-only dependencies: the backend's pyright, which typechecks this file, has neither.
    import torch  # pyright: ignore[reportMissingImports]
    from sentence_transformers import SentenceTransformer  # pyright: ignore[reportMissingImports]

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
    import onnxruntime as ort  # pyright: ignore[reportMissingImports]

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


# Each detector's admission size: its measured process peak (2026-12-15, a 12 MP photo, 12
# cold checks: Smaug 3.0-3.15 GB while loading, GPTTrace 2.2 GB) plus a margin, since what
# matters is never being wrong on the low side.
_DETECTORS: tuple[tuple[str, int, Callable[[], Any], Scorer], ...] = (
    ("smaug", int(3.5 * _GIB), _load_smaug, _run_smaug),
    ("gpttrace", int(2.6 * _GIB), _load_gpttrace, _run_gpttrace),
)

# Every check runs under this one lock, so two detectors (or the text one) are
# never resident together: the peak is one model, never the sum.
_SERIAL = asyncio.Lock()


def _score_once(
    name: str,
    need: int,
    free_fraction: float,
    loader: Callable[[], Any],
    run: Scorer,
    item: Any,
) -> dict[str, Any]:
    """Admit, load, score and free one model inside a single worker-thread call. The memory
    check sits right before the load, after the previous model is freed, so it reads the box
    as this model will find it. Keeping the model a local of this frame is what makes the
    free deterministic: when the model object lived on the event-loop side, one cold check
    in five still held the first model while the second loaded (a measured 4.9 GB peak
    instead of 3.2)."""
    admit(name, need, free_fraction)
    model: Any = None
    try:
        # Inside the try: a load that fails halfway (a bad checkpoint) still hands the
        # weights it read back to the OS.
        model = loader()
        return run(model, item)
    finally:
        del model
        _release_heap()


async def detect_image(
    data: bytes, free_fraction: float = _DEFAULT_FREE_FRACTION
) -> dict[str, Any]:
    models: list[dict[str, Any]] = []
    short: list[NotEnoughMemory] = []
    # Decoding under the lock, off the event loop: a decoded 80 MP photo is ~240 MB, so a
    # burst of uploads decoded side by side outside it would be the residency spike the lock
    # exists to prevent, and a decode on the loop would stall /healthz meanwhile.
    async with _SERIAL:
        img = await asyncio.to_thread(decode, data)
        w, h = img.size
        caveats: list[str] = []
        if min(w, h) < _SMALL_SIDE:
            caveats.append(f"The image is small ({w}x{h}), so the scores are less reliable.")
        for name, need, loader, run in _DETECTORS:
            try:
                models.append(
                    await asyncio.to_thread(
                        _score_once, name, need, free_fraction, loader, run, img
                    )
                )
            except NotEnoughMemory as exc:
                short.append(exc)
                caveats.append(
                    f"The {name} detector was skipped: the box has"
                    f" {exc.available / _GIB:.1f} GB free and it needs {need / _GIB:.1f} GB"
                    " above the free-RAM floor."
                )
            except Exception as exc:  # noqa: BLE001 - one failing must not hide the other's answer
                _log.warning("aidetect model %s failed: %r", name, exc)
                caveats.append(f"The {name} detector failed; only the other one answered.")
    if not models:
        if short:
            raise short[0]
        raise RuntimeError("no detector could run")
    return {
        "verdict": combine(models),
        "models": models,
        "caveats": caveats,
        "width": w,
        "height": h,
    }


# Desklib's own window (its model card scores at 768 tokens), minus [CLS] and [SEP].
_DESKLIB_WINDOW = 766
# A long text is scored in windows, the first eight: ~4,500 words, ~30 s cold on the box.
_MAX_WINDOWS = 8
# Below this the classifier sees too little style to go on: every detector in the 2026
# benchmark degrades sharply on short passages, so the verdict is held at "uncertain".
_SHORT_WORDS = 50
_MAX_TEXT_CHARS = 200_000
# Desklib's operating points from the same benchmark: 0.943 is where 1% of human texts
# score higher, and the human median sits at 0.04. Its own 0.5 threshold flags far more
# human writing than that, so a score between the two is reported as "uncertain".
_FLAG_AT = 0.943
_CLEAR_BELOW = 0.5


def text_windows(ids: list[int], window: int = _DESKLIB_WINDOW) -> tuple[list[list[int]], bool]:
    """Token ids cut into consecutive windows, at most _MAX_WINDOWS; True when cut short."""
    windows = [ids[i : i + window] for i in range(0, len(ids), window)]
    return windows[:_MAX_WINDOWS], len(windows) > _MAX_WINDOWS


def pool_windows(scores: list[tuple[float, int]]) -> float:
    """The windows' probabilities averaged by token count, so a short tail window counts
    for what it holds rather than as much as a full one."""
    total = sum(n for _, n in scores)
    return sum(p * n for p, n in scores) / total if total else 0.0


def text_verdict(probability: float, words: int) -> str:
    """Flagged at the 1%-false-positive point, cleared under 0.5, uncertain between, and
    always uncertain on a passage too short to judge."""
    if words < _SHORT_WORDS or _CLEAR_BELOW <= probability < _FLAG_AT:
        return "uncertain"
    return "likely_ai" if probability >= _FLAG_AT else "likely_not_ai"


def _load_desklib() -> Any:
    import torch  # pyright: ignore[reportMissingImports]
    from safetensors.torch import load_file  # pyright: ignore[reportMissingImports]
    from transformers import (  # pyright: ignore[reportMissingImports]
        AutoConfig,
        AutoModel,
        AutoTokenizer,
    )

    torch.set_grad_enabled(False)
    base_dir = os.path.join(_MODELS_DIR, "desklib")
    tokenizer = AutoTokenizer.from_pretrained(base_dir, local_files_only=True)
    cfg = AutoConfig.from_pretrained(base_dir, local_files_only=True)
    # Built on the meta device and filled with assign=True, so the 1.7 GB of weights are
    # held once rather than beside a random init: a 2.0 GB peak instead of 3.7 (measured).
    with torch.device("meta"):
        encoder = AutoModel.from_config(cfg)
        head = torch.nn.Linear(cfg.hidden_size, 1)
    weights = load_file(os.path.join(base_dir, "model.safetensors"))
    head.load_state_dict(
        {"weight": weights.pop("classifier.weight"), "bias": weights.pop("classifier.bias")},
        assign=True,
    )
    encoder.load_state_dict(
        {k.removeprefix("model."): v for k, v in weights.items()}, strict=True, assign=True
    )
    del weights
    # The one non-persistent buffer is not in the checkpoint, so it is still on meta.
    encoder.embeddings.register_buffer(
        "position_ids",
        torch.arange(cfg.max_position_embeddings).expand((1, -1)),
        persistent=False,
    )
    encoder.eval()
    return tokenizer, encoder, head


def _run_desklib(loaded: Any, text: str) -> dict[str, Any]:
    import torch  # pyright: ignore[reportMissingImports]

    tokenizer, encoder, head = loaded
    ids = tokenizer(text, add_special_tokens=False)["input_ids"]
    windows, truncated = text_windows(ids)
    scores: list[tuple[float, int]] = []
    for window in windows:
        x = torch.tensor([[tokenizer.cls_token_id, *window, tokenizer.sep_token_id]])
        # One unpadded window at a time, so the mean pool is over real tokens only.
        hidden = encoder(input_ids=x, attention_mask=torch.ones_like(x))[0]
        scores.append((float(torch.sigmoid(head(hidden.mean(dim=1)))), len(window)))
    p = pool_windows(scores)
    return {
        "name": "desklib",
        "probability": round(p, 4),
        "flagged": p >= _FLAG_AT,
        "windows": len(windows),
        "truncated": truncated,
    }


# Measured peak 1.96-2.00 GB (2026-12-15, a 1,040-word text, cold checks) plus a margin.
_TEXT_DETECTOR: tuple[str, int, Callable[[], Any], Scorer] = (
    "desklib",
    int(2.3 * _GIB),
    _load_desklib,
    _run_desklib,
)


async def detect_text(text: str, free_fraction: float = _DEFAULT_FREE_FRACTION) -> dict[str, Any]:
    text = text.strip()
    if not text:
        raise ValueError("empty text")
    words = len(text.split())
    name, need, loader, run = _TEXT_DETECTOR
    async with _SERIAL:
        # The one text model not fitting raises NotEnoughMemory: there is nothing to report.
        scored = await asyncio.to_thread(_score_once, name, need, free_fraction, loader, run, text)
    windows, truncated = scored.pop("windows"), scored.pop("truncated")
    caveats: list[str] = []
    verdict = text_verdict(scored["probability"], words)
    if words < _SHORT_WORDS:
        # Not flagged either, so a short text never reads "uncertain" beside "flagged".
        scored["flagged"] = False
        caveats.append(
            f"The text is short ({words} words), so the score is not reliable enough for a verdict."
        )
    if truncated:
        caveats.append(f"The text is long, so only its first {windows} passages were scored.")
    return {
        "verdict": verdict,
        "models": [scored],
        "caveats": caveats,
        "words": words,
        "windows": windows,
    }


app = FastAPI()


def _error(status: int, message: str) -> Response:
    return Response(
        content=json.dumps({"error": message}), status_code=status, media_type="application/json"
    )


def _free_fraction(request: Request) -> float:
    """The box's free-RAM floor as the api sends it (the live Settings value), clamped to the
    range Settings offers; a missing or garbled header falls back to the evictor's default."""
    try:
        value = float(request.headers.get("x-free-ram-fraction", ""))
    except ValueError:
        return _DEFAULT_FREE_FRACTION
    return min(0.5, max(0.05, value)) if math.isfinite(value) else _DEFAULT_FREE_FRACTION


async def _capped_body(request: Request, cap: int | None = None) -> bytes | None:
    """The body, or None once it passes the cap (the image cap unless given): read in chunks,
    so an oversized upload is never held whole."""
    limit = _MAX_BYTES if cap is None else cap
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _memory_error(exc: NotEnoughMemory) -> Response:
    return Response(
        content=json.dumps(
            {
                "error": "not enough free memory",
                "reason": "memory",
                "available_bytes": exc.available,
                "need_bytes": exc.need,
                "floor_bytes": exc.floor,
            }
        ),
        status_code=503,
        media_type="application/json",
    )


def _busy() -> Response:
    """Answered when a check is already running, tested with no await before the check's own
    lock is taken, so two can't both pass. Refuse rather than queue: the api holds one memory
    reservation per check it is waiting on, so a queue here is reserved memory nobody holds,
    and a queued request whose caller timed out would still load a model with no reservation."""
    return Response(
        content=json.dumps({"error": "busy with another check", "reason": "busy"}),
        status_code=503,
        media_type="application/json",
    )


@app.post("/detect/image")
async def detect_image_route(request: Request) -> Response:
    data = await _capped_body(request)
    if data is None:
        return _error(413, "image too large")
    if not data:
        return _error(400, "empty body")
    if _SERIAL.locked():
        return _busy()
    try:
        result = await detect_image(data, _free_fraction(request))
    except ValueError as exc:
        return _error(400, str(exc))
    except NotEnoughMemory as exc:
        return _memory_error(exc)
    except RuntimeError as exc:
        return _error(503, str(exc))
    return Response(content=json.dumps(result), media_type="application/json")


@app.post("/detect/text")
async def detect_text_route(request: Request) -> Response:
    # Bounded before JSON parsing: 6 bytes a character covers any UTF-8 or \uXXXX escape mix
    # the api can send under the character cap, far under the image route's 40 MB.
    raw = await _capped_body(request, _MAX_TEXT_CHARS * 6)
    if raw is None:
        return _error(413, "text too large")
    try:
        body = json.loads(raw)
    except ValueError:
        return _error(400, "body is not JSON")
    text = body.get("text") if isinstance(body, dict) else None
    if not isinstance(text, str) or not text.strip():
        return _error(400, "empty text")
    if len(text) > _MAX_TEXT_CHARS:
        return _error(413, "text too large")
    if _SERIAL.locked():
        return _busy()
    try:
        result = await detect_text(text, _free_fraction(request))
    # No ValueError branch: the input is already checked above, so one from here is the
    # model's own failure (a 503), not a bad text.
    except NotEnoughMemory as exc:
        return _memory_error(exc)
    except Exception as exc:  # noqa: BLE001 - the one text model failing is a 503, not a 500
        _log.warning("aidetect text failed: %r", exc)
        return _error(503, "the text detector could not run")
    return Response(content=json.dumps(result), media_type="application/json")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    # Never touches a model: a probe must not load ~3 GB of weights.
    return {"status": "ok"}
