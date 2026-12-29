"""The sidecar's copy of Bedrock's block textures for the bot's camera,
`deploy/minecraft/textures.py` (MINECRAFT_BOT_PLAN §B3). The tarball comes from the
internet, so what is kept from it is a security path: only plain names under the block
textures folder and the two JSON files, nothing kept before the pinned digest matches,
and caps on what one member or the whole set may weigh. Tarballs here are synthetic,
never Mojang's."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

MC = Path(__file__).resolve().parents[2] / "deploy" / "minecraft"


def _load(name: str):
    if str(MC) not in sys.path:
        sys.path.insert(0, str(MC))
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, MC / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tx = _load("textures")

TOP = "bedrock-samples-1.0.0"


def _tarball(members: dict[str, bytes], links: tuple[str, ...] = ()) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name in links:
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return buf.getvalue()


GOOD = {
    f"{TOP}/resource_pack/blocks.json": b'{"stone": {"textures": "stone"}}',
    f"{TOP}/resource_pack/textures/terrain_texture.json": b'{"texture_data": {}}',
    f"{TOP}/resource_pack/textures/blocks/stone.png": b"png",
    f"{TOP}/resource_pack/textures/blocks/deepslate/deepslate.png": b"png2",
    f"{TOP}/resource_pack/textures/blocks/leaves_oak.tga": b"tga",
    f"{TOP}/resource_pack/textures/blocks/stone_mers.tga": b"pbr",
    f"{TOP}/resource_pack/textures/blocks/stone.texture_set.json": b"{}",
    f"{TOP}/resource_pack/textures/entity/cow.png": b"cow",
    f"{TOP}/behavior_pack/blocks.json": b"{}",
    f"{TOP}/README.md": b"hi",
}


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        (f"{TOP}/resource_pack/blocks.json", "blocks.json"),
        (f"{TOP}/resource_pack/textures/terrain_texture.json", "terrain_texture.json"),
        (f"{TOP}/resource_pack/textures/blocks/stone.png", "blocks/stone.png"),
        (f"{TOP}/resource_pack/textures/blocks/a/b.tga", "blocks/a/b.tga"),
        (f"{TOP}/resource_pack/textures/blocks/stone_mers.tga", None),
        # A plain color picture despite its name: sandstone's side.
        (
            f"{TOP}/resource_pack/textures/blocks/sandstone_normal.png",
            "blocks/sandstone_normal.png",
        ),
        (f"{TOP}/resource_pack/textures/blocks/stone_heightmap.png", None),
        (f"{TOP}/resource_pack/textures/blocks/stone.texture_set.json", None),
        (f"{TOP}/resource_pack/textures/blocks/../../../../etc/x.png", None),
        (f"{TOP}/resource_pack/textures/blocks//x.png", None),
        (f"{TOP}/resource_pack/textures/blocks/Stone.png", None),
        (f"{TOP}/resource_pack/textures/entity/cow.png", None),
        (f"{TOP}/behavior_pack/blocks.json", None),
        ("/resource_pack/blocks.json", None),
        ("blocks.json", None),
    ],
)
def test_only_block_textures_and_json_are_kept(name: str, kept: str | None) -> None:
    assert tx.kept_name(name) == kept


def test_a_tarball_keeps_only_what_the_camera_draws_and_hashes_the_whole_file() -> None:
    raw = _tarball(GOOD, links=(f"{TOP}/resource_pack/textures/blocks/link.png",))
    kept, digest = tx.read_tarball(io.BytesIO(raw))
    assert digest == hashlib.sha256(raw).hexdigest()
    assert sorted(kept) == [
        "blocks.json",
        "blocks/deepslate/deepslate.png",
        "blocks/leaves_oak.tga",
        "blocks/stone.png",
        "terrain_texture.json",
    ]


def test_oversized_members_and_sets_are_refused(monkeypatch) -> None:
    big = {**GOOD, f"{TOP}/resource_pack/textures/blocks/big.png": b"x" * 2000}
    monkeypatch.setattr(tx, "MEMBER_MAX_BYTES", 1000)
    with pytest.raises(ValueError, match="bytes"):
        tx.read_tarball(io.BytesIO(_tarball(big)))
    monkeypatch.setattr(tx, "MEMBER_MAX_BYTES", 10_000)
    monkeypatch.setattr(tx, "KEPT_MAX_BYTES", 30)
    with pytest.raises(ValueError, match="more kept"):
        tx.read_tarball(io.BytesIO(_tarball(GOOD)))
    monkeypatch.setattr(tx, "KEPT_MAX_BYTES", 10_000)
    monkeypatch.setattr(tx, "KEPT_MAX_FILES", 2)
    with pytest.raises(ValueError, match="more kept"):
        tx.read_tarball(io.BytesIO(_tarball(GOOD)))


def test_the_bundle_is_the_same_bytes_every_time_and_needs_both_json_files() -> None:
    kept, _ = tx.read_tarball(io.BytesIO(_tarball(GOOD)))
    a, b = tx.bundle(kept), tx.bundle(dict(reversed(list(kept.items()))))
    assert a == b
    with zipfile.ZipFile(io.BytesIO(a)) as zf:
        assert zf.read("blocks/stone.png") == b"png"
    del kept["terrain_texture.json"]
    with pytest.raises(ValueError, match=r"terrain_texture\.json"):
        tx.bundle(kept)


def _rig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, raw: bytes, pin: str | None = None
):
    monkeypatch.setattr(tx, "SHA256", pin or hashlib.sha256(raw).hexdigest())
    opened: list[str] = []

    def opener(url: str):
        opened.append(url)
        return io.BytesIO(raw)

    return tx.Textures(tmp_path / "textures", opener=opener), opened


def test_a_fetch_keeps_the_pinned_set_once(tmp_path: Path, monkeypatch) -> None:
    raw = _tarball(GOOD)
    t, opened = _rig(tmp_path, monkeypatch, raw)
    assert t.status()["state"] == "missing"
    with pytest.raises(FileNotFoundError):
        t.data()
    t.ensure()
    st = t.status()
    assert st["state"] == "ok" and st["tag"] == tx.TAG and st["files"] == 5
    assert st["sha256"] == hashlib.sha256(t.data()).hexdigest()
    assert opened == [tx.URL.format(tag=tx.TAG)]
    t.ensure()  # kept already: no second download
    assert len(opened) == 1
    t.ensure(force=True)
    assert len(opened) == 2 and t.status()["state"] == "ok"


def test_a_tarball_off_the_pin_keeps_nothing(tmp_path: Path, monkeypatch) -> None:
    t, _ = _rig(tmp_path, monkeypatch, _tarball(GOOD), pin="0" * 64)
    t.ensure()
    st = t.status()
    assert st["state"] == "failed" and "sha256" in st["error"]
    assert st["sha256"] is None
    assert not (tmp_path / "textures").exists()


def test_a_new_pin_reads_as_missing_until_fetched(tmp_path: Path, monkeypatch) -> None:
    raw = _tarball(GOOD)
    t, _ = _rig(tmp_path, monkeypatch, raw)
    t.ensure()
    monkeypatch.setattr(tx, "TAG", "v9.9.9.9")
    assert t.status()["state"] == "missing"
    with pytest.raises(FileNotFoundError):
        t.data()


def test_a_broken_download_fails_cleanly(tmp_path: Path, monkeypatch) -> None:
    t, _ = _rig(tmp_path, monkeypatch, b"not a tarball")
    t.ensure()
    assert t.status()["state"] == "failed"
    meta = tmp_path / "textures" / tx.META
    assert not meta.exists()


def test_start_fetches_in_the_background(tmp_path: Path, monkeypatch) -> None:
    raw = _tarball(GOOD)
    t, _ = _rig(tmp_path, monkeypatch, raw)
    got = t.start()
    assert got["state"] == "fetching"
    for th in list(__import__("threading").enumerate()):
        if th.name == "textures":
            th.join(5)
    assert t.status()["state"] == "ok"
    t.fetching = True
    assert t.start()["state"] == "fetching"
    assert json.loads((tmp_path / "textures" / tx.META).read_text())["tag"] == tx.TAG


def test_the_stream_is_bounded_before_the_pin_is_checked(monkeypatch) -> None:
    monkeypatch.setattr(tx, "DOWNLOAD_MAX_BYTES", 100)
    with pytest.raises(ValueError, match="bigger"):
        tx.read_tarball(io.BytesIO(_tarball(GOOD)))
    monkeypatch.setattr(tx, "DOWNLOAD_MAX_BYTES", 10**9)
    monkeypatch.setattr(tx, "FETCH_MAX_S", -1.0)
    with pytest.raises(TimeoutError):
        tx.read_tarball(io.BytesIO(_tarball(GOOD)))


def test_posts_arriving_together_start_one_fetch(tmp_path: Path, monkeypatch) -> None:
    import threading

    gate = threading.Event()
    calls: list[int] = []
    t = tx.Textures(tmp_path / "textures")

    def slow() -> None:
        calls.append(1)
        gate.wait(5)

    monkeypatch.setattr(t, "_fetch", slow)
    for _ in range(5):
        assert t.start(force=True)["state"] == "fetching"
    t.ensure(force=True)  # a fetch is running: nothing more
    gate.set()
    for th in threading.enumerate():
        if th.name == "textures":
            th.join(5)
    assert calls == [1] and not t.fetching
