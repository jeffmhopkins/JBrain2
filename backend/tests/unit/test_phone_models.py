"""The speech model the phone runs itself: fetched once by the box, every file checked."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest

from jbrain import phone_models
from jbrain.storage import FsBlobStore


def _bundle(**files: bytes) -> phone_models.Bundle:
    return phone_models.Bundle(
        "m",
        "https://models.example/",
        tuple(
            phone_models.ModelFile(n, hashlib.sha256(b).hexdigest(), len(b))
            for n, b in files.items()
        ),
    )


def _serving(files: dict[str, bytes], asked: list[str]) -> phone_models.Getter:
    async def get(url: str) -> AsyncGenerator[bytes]:
        asked.append(url)
        yield files[url.rsplit("/", 1)[1]]

    return get


def test_only_what_is_missing_is_fetched(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    bundle = _bundle(a=b"one", b=b"two")
    asked: list[str] = []
    asyncio.run(blobs.put(b"one"))
    asyncio.run(phone_models.fetch(blobs, bundle, _serving({"a": b"one", "b": b"two"}, asked)))
    assert asked == ["https://models.example/b"]
    assert asyncio.run(phone_models.missing(blobs, bundle)) == []


def test_a_file_that_is_not_the_pinned_one_is_thrown_away(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    bundle = _bundle(a=b"one")
    with pytest.raises(phone_models.Mismatch):
        asyncio.run(phone_models.fetch(blobs, bundle, _serving({"a": b"bad"}, [])))
    assert not asyncio.run(blobs.exists(hashlib.sha256(b"bad").hexdigest()))


def test_a_source_sending_more_than_the_pin_is_cut_off(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    sent: list[int] = []

    async def endless(url: str) -> AsyncGenerator[bytes]:
        while True:
            sent.append(1)
            yield b"xx"

    with pytest.raises(phone_models.Mismatch):
        asyncio.run(phone_models.fetch(blobs, _bundle(a=b"one"), endless))
    assert len(sent) == 2
    assert not list(p for p in tmp_path.rglob("*") if p.is_file())


def test_another_pins_bytes_served_by_mistake_keep_that_file(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    bundle = _bundle(a=b"one", b=b"two")
    asyncio.run(blobs.put(b"one"))
    with pytest.raises(phone_models.Mismatch):
        asyncio.run(phone_models.fetch(blobs, bundle, _serving({"b": b"one"}, [])))
    assert asyncio.run(blobs.exists(hashlib.sha256(b"one").hexdigest()))


def test_a_disk_without_room_is_refused_before_anything_is_fetched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blobs = FsBlobStore(tmp_path)
    monkeypatch.setattr(blobs, "free_bytes", lambda: 5)
    asked: list[str] = []
    with pytest.raises(OSError):
        asyncio.run(phone_models.fetch(blobs, _bundle(a=b"one"), _serving({"a": b"one"}, asked)))
    assert asked == []


def test_one_fetch_at_a_time_and_its_failure_kept_by_kind(tmp_path: Path) -> None:
    blobs = FsBlobStore(tmp_path)
    bundle = _bundle(a=b"one")
    gate = asyncio.Event()

    async def slow(url: str) -> AsyncGenerator[bytes]:
        await gate.wait()
        raise ConnectionError("gone")
        yield b""  # an async generator, never reached

    async def go() -> None:
        fetches = phone_models.Fetches(get=slow)
        fetches.start(blobs, bundle)
        first = fetches.running["m"]
        fetches.start(blobs, bundle)
        assert fetches.running["m"] is first and fetches.busy(bundle)
        gate.set()
        await first
        assert not fetches.busy(bundle)
        assert fetches.failed["m"] == "ConnectionError"

    asyncio.run(go())


def test_the_pinned_parakeet_files_are_whole() -> None:
    # Every pin is a sha256, and the encoder is the big one the phone must have room for.
    p = phone_models.PARAKEET
    assert all(len(f.sha256) == 64 for f in p.files)
    assert p.size > 600_000_000 and p.file("tokens.txt") is not None
    assert p.base_url.startswith("https://") and "/resolve/" in p.base_url


def test_the_phone_app_pins_the_same_files() -> None:
    # The phone checks each file against its own copy of the pins (android dictate/PhoneEar.kt);
    # the two drifting apart would refuse every download.
    kotlin = (
        Path(__file__).resolve().parents[3]
        / "android/app/src/main/java/com/jbrain/app/dictate/PhoneEar.kt"
    ).read_text()
    for f in phone_models.PARAKEET.files:
        assert f'Part("{f.name}", "{f.sha256}", {f.size:_})' in kotlin
