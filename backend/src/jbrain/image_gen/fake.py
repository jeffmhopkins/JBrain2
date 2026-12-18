"""In-memory ImageGen for tests — the only image-gen tests may call.

Returns a tiny but VALID 1x1 PNG (real magic bytes) so the blob store + serving
sniff path exercise the real code, and records the last spec for assertions. No
network, no ComfyUI (rule #5)."""

from __future__ import annotations

import base64
from collections.abc import Sequence

from jbrain.image_gen.comfyui import (
    EditSpec,
    GenSpec,
    ImageGenInterrupted,
    MusicSpec,
    OnProgress,
)
from jbrain.image_gen.gufo_music import GufoMusicResult, GufoMusicSpec

# A known-good 1x1 truecolor PNG — real \x89PNG\r\n\x1a\n magic + IHDR/IDAT/IEND.
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4//8/AAX+Av4N70a4AAAAAElFTkSuQmCC"
)
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# An edit has no requested dims (the graph keeps the source aspect), so the fake answers with a
# fixed ~1 MP size unless a test overrides it.
_EDIT_DIMS = (1024, 1024)
# An ID3v2 header and one MPEG-1 Layer III frame header: enough for the audio sniff to call it
# an MP3, which is all the store and serve paths look at.
FAKE_MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x64" + b"\x00" * 64


def _png_with_dims(width: int, height: int) -> bytes:
    """A PNG whose IHDR declares (width, height) — the handlers read dims back from the
    header (not the pixels), so the fake's output carries the size a real render would."""
    return (
        _PNG_SIGNATURE
        + (13).to_bytes(4, "big")
        + b"IHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
        + b"\x08\x06\x00\x00\x00"
    )


class FakeImageGen:
    """Records the last call and returns a PNG carrying the requested (or overridden)
    dimensions, so the handler's read-back-the-real-size path is exercised."""

    def __init__(self, out_dims: tuple[int, int] | None = None) -> None:
        # When set, generate/edit return a PNG of THESE dims regardless of the spec —
        # used to model an edit whose source-scaled output differs from the preset.
        self.out_dims = out_dims
        self.last_gen: GenSpec | None = None
        self.last_edit: EditSpec | None = None
        self.last_source: bytes | None = None
        # The full ordered image list of the last edit (primary first, then references) —
        # lets a multi-image test assert every source reached the adapter.
        self.last_sources: list[bytes] = []
        # (step, total, preview) ticks the last call emitted — lets a test assert the
        # handler wired its progress callback through.
        self.progress: list[tuple[int, int, bytes | None]] = []
        self.last_music: MusicSpec | None = None

    def _emit(self, on_progress: OnProgress | None, steps: int) -> None:
        """Simulate a 50% then 100% tick (with a tiny preview) when a callback is given."""
        if on_progress is None:
            return
        for step in (max(steps // 2, 1), steps):
            self.progress.append((step, steps, _PNG_1X1))
            on_progress(step, steps, _PNG_1X1)

    async def generate(self, spec: GenSpec, on_progress: OnProgress | None = None) -> bytes:
        self.last_gen = spec
        self._emit(on_progress, spec.steps)
        return _png_with_dims(*(self.out_dims or (spec.width, spec.height)))

    async def edit(
        self,
        spec: EditSpec,
        source: bytes,
        on_progress: OnProgress | None = None,
        *,
        extra_sources: Sequence[bytes] = (),
    ) -> bytes:
        self.last_edit = spec
        self.last_source = source
        self.last_sources = [source, *extra_sources]
        self._emit(on_progress, spec.steps)
        return _png_with_dims(*(self.out_dims or _EDIT_DIMS))

    async def generate_music(self, spec: MusicSpec, on_progress: OnProgress | None = None) -> bytes:
        self.last_music = spec
        self._emit(on_progress, spec.steps)
        return FAKE_MP3


class FakeGufoMusic:
    """Stands in for the YuE2 driver (`gufo_music.GufoMusicGen`): records the spec, and returns
    a fixed song unless `fail` or a `stop()` says otherwise."""

    def __init__(self, *, duration_s: float = 42.0, score: str = "", finish: str = "complete"):
        self.duration_s = duration_s
        self.score = score or "X:1\nQ:1/4=88\nM:4/4\nK:Dm\nV:1\nD2 F2 A2 d2|\n"
        self.finish = finish
        self.fail: Exception | None = None
        self.last: GufoMusicSpec | None = None
        self.calls = 0
        self.stopped = False
        self.arms = 0

    def arm(self) -> None:
        self.arms += 1
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True

    async def generate(
        self, spec: GufoMusicSpec, on_progress: OnProgress | None = None
    ) -> GufoMusicResult:
        self.last = spec
        self.calls += 1
        if self.stopped:
            raise ImageGenInterrupted("The song was stopped. Nothing was saved.")
        if self.fail is not None:
            raise self.fail
        if on_progress is not None:
            on_progress(100, 100, None)
        return GufoMusicResult(
            audio=b"" if spec.plan_only else FAKE_MP3,
            duration_s=0.0 if spec.plan_only else self.duration_s,
            score=self.score,
            finish=self.finish,
            seed=spec.seed,
            phase_seconds={"plan": 1.0, "semantic": 2.0, "acoustic": 3.0, "decode": 0.5},
        )
