"""Stems sidecar: splits one take into vocals, drums, bass and other with Demucs `htdemucs`
on the CPU (docs/plans/YUE2_MUSIC_PLAN.md §6b, Y5).

POST /separate takes a WAV or FLAC and answers a ZIP of four FLACs (`vocals.flac`,
`drums.flac`, `bass.flac`, `other.flac`), each at the input's own rate, channel count and
length, so the api can subtract a stem from the very samples it sent. GET /progress reports
the split in flight, which the api relays to the song page while it waits.

On the CPU, not the GPU: a second ROCm process beside the render models is the pairing the
plan calls its real risk, and the render lock is shared by every song and picture. One split
runs at a time (a lock), the model lazy-loads and unloads after STEMS_IDLE_TTL_SECONDS, and
/healthz never touches it, so an idle box pays only the process. Internal-only: the api is the
sole caller, over a network with no route off the box.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import os
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf
from fastapi import FastAPI, Request, Response

_IDLE_TTL = float(os.environ.get("STEMS_IDLE_TTL_SECONDS", "300"))
_REAP_INTERVAL = 30.0
_MODELS = Path(os.environ.get("STEMS_MODEL_DIR", "/app/models"))
# Capped below the box's cores so the language model's host-side work keeps its share.
_THREADS = int(os.environ.get("STEMS_THREADS", "8"))
# YuE2's longest song plus room: a request past this is not a song.
_MAX_SECONDS = 9 * 60
# A 9 min 48 kHz stereo 24-bit FLAC is under 200 MB; refused before it is decoded.
_MAX_BYTES = 256 * 1024 * 1024
STEMS = ("vocals", "drums", "bass", "other")


class _Splitter:
    def __init__(self) -> None:
        self._model: Any = None
        self._last_used = 0.0
        self._lock = asyncio.Lock()
        self.busy = False
        self.done = 0.0

    async def run(self, data: bytes) -> bytes:
        async with self._lock:
            self.busy, self.done = True, 0.0
            try:
                return await asyncio.to_thread(self._split, data)
            finally:
                self.busy = False
                self._last_used = time.monotonic()

    def _split(self, data: bytes) -> bytes:
        import torch
        from demucs.apply import apply_model
        from demucs.audio import convert_audio
        from demucs.pretrained import get_model

        torch.set_num_threads(_THREADS)
        audio, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
        if len(audio) == 0 or len(audio) > _MAX_SECONDS * rate:
            raise ValueError("the audio is empty or longer than a song")
        if self._model is None:
            self._model = get_model("htdemucs", repo=_MODELS)
        model = self._model
        wav = torch.from_numpy(audio.T.copy())
        mix = convert_audio(wav, rate, model.samplerate, model.audio_channels)
        ref = mix.mean(0)
        mean, std = ref.mean(), ref.std() + 1e-8
        length = mix.shape[1]

        def progress(info: dict[str, Any]) -> None:
            if info.get("state") == "end":
                self.done = min(1.0, (info["segment_offset"] + 1) / max(1, length))

        with torch.no_grad():
            out = apply_model(
                model,
                ((mix - mean) / std)[None],
                shifts=1,
                split=True,
                overlap=0.25,
                progress=False,
                callback=progress,
            )[0]
        out = out * std + mean
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as archive:
            for name, stem in zip(model.sources, out, strict=True):
                back = convert_audio(stem, model.samplerate, rate, audio.shape[1])
                samples = back.numpy().T[: len(audio)]
                if len(samples) < len(audio):
                    samples = np.pad(samples, ((0, len(audio) - len(samples)), (0, 0)))
                flac = io.BytesIO()
                sf.write(flac, samples, rate, format="FLAC", subtype="PCM_24")
                archive.writestr(f"{name}.flac", flac.getvalue())
        self.done = 1.0
        return buf.getvalue()

    async def reap(self) -> None:
        async with self._lock:
            if self._model is not None and time.monotonic() - self._last_used > _IDLE_TTL > 0:
                self._model = None


_splitter = _Splitter()


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    async def reaper() -> None:
        while True:
            await asyncio.sleep(_REAP_INTERVAL)
            await _splitter.reap()

    task = asyncio.create_task(reaper())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(lifespan=_lifespan)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/progress")
async def progress() -> dict[str, Any]:
    return {"busy": _splitter.busy, "done": round(_splitter.done, 3)}


@app.post("/separate")
async def separate(request: Request) -> Response:
    if int(request.headers.get("content-length") or 0) > _MAX_BYTES:
        return Response(content="the audio is too large", status_code=413)
    data = await request.body()
    if len(data) > _MAX_BYTES:
        return Response(content="the audio is too large", status_code=413)
    try:
        archive = await _splitter.run(data)
    except (ValueError, RuntimeError, sf.LibsndfileError) as exc:
        return Response(content=str(exc), status_code=400, media_type="text/plain")
    return Response(content=archive, media_type="application/zip")
