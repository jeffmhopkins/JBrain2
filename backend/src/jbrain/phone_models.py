"""Speech models the phone runs itself, so its voice typing needs nothing but the phone.

The owner's rule is that nothing they say or type goes to anyone but their own box. A model run
on the phone keeps that, but the phone still has to get the model from somewhere, so the box
fetches it once, checks every file against the hash pinned here, and hands it to the phone. The
phone never reaches past the box, and a file that doesn't match is never served.

The files sit in the blob store under their own sha256, which is what the pin already is.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from dataclasses import dataclass, field

import httpx
import structlog

from jbrain.storage import BlobStore

log = structlog.get_logger()


@dataclass(frozen=True)
class ModelFile:
    name: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Bundle:
    id: str
    # Pinned to one revision: the hashes below are that revision's files.
    base_url: str
    files: tuple[ModelFile, ...]

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)

    def file(self, name: str) -> ModelFile | None:
        return next((f for f in self.files if f.name == name), None)


# NVIDIA's Parakeet TDT 0.6B v2 (English; the family the box's own speech service runs), as
# sherpa-onnx's int8 export: what the phone app's on-phone hearing loads.
PARAKEET = Bundle(
    id="parakeet",
    base_url=(
        "https://huggingface.co/csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8/resolve/"
        "c71fb9dd741f3f98f5149db796c59affd29341f3/"
    ),
    files=(
        ModelFile(
            "encoder.int8.onnx",
            "928beda4b0aeebed5f577a60d7047a798228073fc3d32782ed3e7526f5760353",
            652282309,
        ),
        ModelFile(
            "decoder.int8.onnx",
            "4d097bae3bac5c96018d5293ba39f1b657296102b142affda40378f38b020f41",
            7257753,
        ),
        ModelFile(
            "joiner.int8.onnx",
            "77a29f3e5ac7d37074e0af465391b80f314015d5b97f0f90c6c7767f1d56f428",
            1739080,
        ),
        ModelFile(
            "tokens.txt", "ec182b70dd42113aff6c5372c75cac58c952443eb22322f57bbd7f53977d497d", 9384
        ),
    ),
)
BUNDLES = {b.id: b for b in (PARAKEET,)}

FETCH_S = 40 * 60

# The bytes of one file, as they arrive.
Getter = Callable[[str], AsyncGenerator[bytes]]


class Mismatch(Exception):
    """A fetched file is not the one pinned: it is thrown away, never served."""


async def _capped(chunks: AsyncIterator[bytes], f: ModelFile) -> AsyncIterator[bytes]:
    # The hash is only known at the end, so a source sending more than the pin says (broken, or
    # endless) would otherwise fill the disk before the mismatch shows.
    total = 0
    async for chunk in chunks:
        total += len(chunk)
        if total > f.size:
            raise Mismatch(f"{f.name}: longer than {f.size} bytes")
        yield chunk


async def _http_get(url: str) -> AsyncGenerator[bytes]:
    async with (
        httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(60.0)) as client,
        client.stream("GET", url) as reply,
    ):
        reply.raise_for_status()
        async for chunk in reply.aiter_bytes(1 << 20):
            yield chunk


async def missing(blobs: BlobStore, bundle: Bundle) -> list[ModelFile]:
    return [f for f in bundle.files if not await blobs.exists(f.sha256)]


async def fetch(blobs: BlobStore, bundle: Bundle, get: Getter = _http_get) -> None:
    """Every file the box doesn't hold yet, each checked against its pin."""
    todo = await missing(blobs, bundle)
    need = sum(f.size for f in todo)
    # Room for the files plus their spool: a full disk would fail every other write too.
    if need and blobs.free_bytes() < need * 2:
        raise OSError(f"needs {need * 2} bytes free, has {blobs.free_bytes()}")
    held = {f.sha256 for f in bundle.files} - {f.sha256 for f in todo}
    for f in todo:
        # Closed as soon as the cap trips, not whenever the generator is collected.
        async with contextlib.aclosing(get(bundle.base_url + f.name)) as source:
            got = await blobs.put_stream(_capped(source, f))
        if got != f.sha256:
            # Unless it is a file the box holds (another pin's bytes): that one stays.
            if got not in held:
                await blobs.delete(got)
            raise Mismatch(f"{f.name}: got {got}")
        held.add(got)


@dataclass
class Fetches:
    """One fetch at a time for each bundle, and what the last one ended in."""

    running: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    get: Getter = _http_get
    failed: dict[str, str] = field(default_factory=dict)

    def busy(self, bundle: Bundle) -> bool:
        task = self.running.get(bundle.id)
        return task is not None and not task.done()

    def start(self, blobs: BlobStore, bundle: Bundle) -> None:
        if self.busy(bundle):
            return
        self.failed.pop(bundle.id, None)

        async def run() -> None:
            try:
                # 660 MB at even a slow line's pace; a source that drips past this is given up on.
                async with asyncio.timeout(FETCH_S):
                    await fetch(blobs, bundle, self.get)
                log.info("phone_models.fetched", bundle=bundle.id)
            except Exception as exc:
                self.failed[bundle.id] = type(exc).__name__
                log.warning("phone_models.fetch_failed", bundle=bundle.id, error=repr(exc))

        self.running[bundle.id] = asyncio.create_task(run())
