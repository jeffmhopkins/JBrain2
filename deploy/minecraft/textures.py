"""Bedrock's own block textures for the bot's camera (docs/plans/MINECRAFT_BOT_PLAN.md §B3).

Mojang publishes them in `Mojang/bedrock-samples` under the Minecraft EULA, so they are
never committed to the repo: the sidecar fetches one pinned tag into its data volume, the
way it fetches BDS itself. The tarball is about 160 MB, almost all of it things the camera
never draws (PBR maps, entities, UI, sounds), so it is streamed through `tarfile` and only
the block textures and the two JSON files that name them are kept, about a megabyte.
Nothing is written until the whole stream has matched the pinned sha256, and what is
written is one zip, replaced in one rename, so the backend never reads half a set.

The backend renders; this side only fetches, keeps and serves (`GET /bot/textures`).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile
import threading
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import IO, Any

# The newest release tag (not a preview) when B3b landed, for BDS 1.26.70. A newer tag
# is a code change: its sha256 is checked here before a byte of it is trusted.
TAG = "v1.26.70.3"
SHA256 = "e3d60ae6bc1730d70f59a4c943b443d97d31b077662ddc5bba2642a46b90596f"
URL = "https://github.com/Mojang/bedrock-samples/archive/refs/tags/{tag}.tar.gz"
USER_AGENT = "jbrain-minecraft"
TIMEOUT_S = 60.0
BUNDLE = "textures.zip"
META = "textures.json"
# Generous for what is kept (about 1 MB, 1,300 files): past these a tarball is not the
# one this was written against, and none of it is kept.
MEMBER_MAX_BYTES = 512 * 1024
KEPT_MAX_BYTES = 16 * 1024 * 1024
KEPT_MAX_FILES = 4000
# PBR maps and the texture-set files that name them: the camera draws color only.
_SKIP = re.compile(r"(_mers|_mer|_normal|_heightmap)\.(png|tga)$")
_BLOCK = re.compile(r"^textures/blocks/((?:[a-z0-9_]+/)*[a-z0-9_]+\.(?:png|tga))$")
_JSON = {
    "blocks.json": "blocks.json",
    "textures/terrain_texture.json": "terrain_texture.json",
}


class _Hashing:
    """A read-through file that hashes every byte the tar reader takes."""

    def __init__(self, raw: IO[bytes]) -> None:
        self.raw = raw
        self.sha = hashlib.sha256()

    def read(self, n: int = -1) -> bytes:
        data = self.raw.read(n)
        self.sha.update(data)
        return data


def kept_name(name: str) -> str | None:
    """Where a tarball member goes in the bundle, or None to skip it. Only
    `<top>/resource_pack/...` paths, plain names, no `..`: nothing kept can name a place
    outside the bundle's own few folders."""
    parts = name.split("/", 2)
    if len(parts) != 3 or parts[0] in ("", ".", "..") or parts[1] != "resource_pack":
        return None
    rest = parts[2]
    if rest in _JSON:
        return _JSON[rest]
    m = _BLOCK.match(rest)
    if not m or _SKIP.search(rest):
        return None
    return "blocks/" + m.group(1)


def read_tarball(stream: IO[bytes]) -> tuple[dict[str, bytes], str]:
    """The kept members by bundle name, and the sha256 of the whole stream. Raises on a
    member too big or too many kept; the caller checks the digest."""
    hashing = _Hashing(stream)
    kept: dict[str, bytes] = {}
    total = 0
    with tarfile.open(fileobj=hashing, mode="r|gz") as tar:  # type: ignore[call-overload]
        for member in tar:
            dest = kept_name(member.name)
            if dest is None or not member.isfile():
                continue
            if member.size > MEMBER_MAX_BYTES:
                raise ValueError(f"{member.name} is {member.size} bytes")
            f = tar.extractfile(member)
            if f is None:
                continue
            data = f.read()
            total += len(data)
            kept[dest] = data
            if total > KEPT_MAX_BYTES or len(kept) > KEPT_MAX_FILES:
                raise ValueError("more kept than any bedrock-samples tag holds")
    # The gzip reader stops at the end of the archive; the digest covers the whole file.
    while hashing.read(1 << 16):
        pass
    return kept, hashing.sha.hexdigest()


def bundle(kept: dict[str, bytes]) -> bytes:
    """One zip of what was kept, stored (PNGs are compressed already)."""
    missing = {"blocks.json", "terrain_texture.json"} - kept.keys()
    if missing:
        raise ValueError(f"the tarball has no {', '.join(sorted(missing))}")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        for name in sorted(kept):
            # A fixed date: the same tag always makes the same bytes, so the same digest.
            zf.writestr(zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0)), kept[name])
    return buf.getvalue()


def _open(url: str) -> IO[bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=TIMEOUT_S)


class Textures:
    """The kept set in `root`, and its fetch: at most one at a time, in the background."""

    def __init__(self, root: Path, opener=_open) -> None:
        self.root = root
        self._open = opener
        self._lock = threading.Lock()
        self.fetching = False
        self.error = ""

    def meta(self) -> dict[str, Any]:
        try:
            return json.loads((self.root / META).read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def status(self) -> dict[str, Any]:
        """`ok` (the pinned tag is kept), `fetching`, `failed` (the last fetch didn't
        keep it) or `missing`."""
        m = self.meta()
        have = m.get("tag") == TAG and (self.root / BUNDLE).exists()
        if self.fetching:
            state = "fetching"
        elif have:
            state = "ok"
        elif self.error:
            state = "failed"
        else:
            state = "missing"
        return {
            "state": state,
            "tag": m.get("tag"),
            "sha256": m.get("sha256") if have else None,
            "files": m.get("files") if have else None,
            "fetched_at": m.get("fetched_at"),
            "error": self.error or None,
        }

    def data(self) -> bytes:
        """The bundle's bytes, for `GET /bot/textures`. FileNotFoundError when none is
        kept for the pinned tag."""
        if self.meta().get("tag") != TAG:
            raise FileNotFoundError(BUNDLE)
        return (self.root / BUNDLE).read_bytes()

    def ensure(self, force: bool = False) -> None:
        """Fetch the pinned tag unless it is kept already (or `force`). Blocking; callers
        that must not wait use `start`."""
        with self._lock:
            if not force and self.status()["state"] == "ok":
                return
            self.fetching = True
            try:
                self._fetch()
                self.error = ""
            except Exception as exc:  # noqa: BLE001 — a missing set only means flat colors
                self.error = f"{type(exc).__name__}: {exc}"
                print(f"[textures] fetch failed: {self.error}", flush=True)
            finally:
                self.fetching = False

    def start(self, force: bool = False) -> dict[str, Any]:
        if self.fetching:
            return self.status()
        threading.Thread(
            target=self.ensure, args=(force,), name="textures", daemon=True
        ).start()
        return {**self.status(), "state": "fetching"}

    def _fetch(self) -> None:
        with self._open(URL.format(tag=TAG)) as resp:
            kept, digest = read_tarball(resp)
        if digest != SHA256:
            raise ValueError(
                f"the {TAG} tarball's sha256 is {digest}, not the pinned one"
            )
        data = bundle(kept)
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / f"{BUNDLE}.tmp"
        tmp.write_bytes(data)
        tmp.replace(self.root / BUNDLE)
        meta = {
            "tag": TAG,
            "sha256": hashlib.sha256(data).hexdigest(),
            "files": len(kept),
            "fetched_at": time.time(),
        }
        tmp = self.root / f"{META}.tmp"
        tmp.write_text(json.dumps(meta))
        tmp.replace(self.root / META)
