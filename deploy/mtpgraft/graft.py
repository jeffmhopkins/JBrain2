"""Bring the MTP head inside GGUF shards already on disk up to the pinned release.

Unsloth re-publishes a quant when only its multi-token-prediction layer changes (Qwen4's
official MTP update, 2026-12-07: shard 1 gets new `blk.40.*` bytes, same size, nothing
else). The model sync never re-hashes a weight that is already on disk, so without this
a box keeps the old head forever while a fresh install pulls the new one. Re-downloading
the 25 GB shard for ~0.6 GB of changed bytes is the cost this avoids.

For each catalog model with `mtp_graft_from` (the release the box may hold) and
`hf_revision` (the release it should hold), every local file under the model's
`gguf_include` whose LFS sha256 differs between the two is patched in place: only the
MTP layer's byte range is fetched, and nothing is written unless the patched file's
sha256 equals the new release's. A graft interrupted mid-write heals on the next run.

Stdlib only, because it runs in a throwaway python:3.11-slim container and
huggingface_hub's HTTP client changed under Unsloth's own script the day it shipped
(their discussion #68).

    MANIFEST='[...]' python -I graft.py /models
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import os
import shutil
import stat
import struct
import sys
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, BinaryIO

if TYPE_CHECKING:
    from hashlib import _Hash

HF = "https://huggingface.co"
CHUNK = 16 << 20
# A GGUF header (metadata + tensor index) fits well inside this; the tokenizer is the
# bulk.
HEADER_READ = 64 << 20
STATE_DIR = ".mtp-graft"
TIMEOUT = 60

# GGUF metadata value types with a fixed width; 8 is a string, 9 an array.
_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

Fetch = Callable[[str, str, str, int, int, BinaryIO], None]
RemoteInfo = Callable[[str, str, str], "tuple[int, str] | None"]


class GraftError(Exception):
    pass


@dataclass(frozen=True)
class Layout:
    header_end: int
    lo: int
    hi: int


def parse_layout(head: bytes, size: int) -> Layout:
    try:
        return _parse_layout(head, size)
    except (struct.error, UnicodeDecodeError, IndexError) as e:
        raise GraftError(f"unreadable GGUF header: {e}") from e


def _parse_layout(head: bytes, size: int) -> Layout:
    """The header's end and the byte range holding the MTP layer's tensors.

    The MTP blocks are the last `nextn_predict_layers` of `block_count`. The range
    runs from the first MTP tensor's data to the next tensor after the last one (or
    the end of file), so padding between them travels with it; the sha256 checks catch
    any wider difference.
    """
    if head[:4] != b"GGUF":
        raise GraftError("not a GGUF file")
    _ver, n_tensors, n_kv = struct.unpack_from("<IQQ", head, 4)
    p = 24
    meta: dict[str, int] = {}

    def skip(p: int, t: int) -> int:
        if t in _FIXED:
            return p + _FIXED[t]
        if t == 8:
            return p + 8 + struct.unpack_from("<Q", head, p)[0]
        if t != 9:
            raise GraftError(f"unknown GGUF value type {t}")
        et, n = struct.unpack_from("<IQ", head, p)
        p += 12
        if et in _FIXED:
            return p + n * _FIXED[et]
        for _ in range(n):
            p = skip(p, et)
        return p

    for _ in range(n_kv):
        (kl,) = struct.unpack_from("<Q", head, p)
        key = head[p + 8 : p + 8 + kl].decode()
        (t,) = struct.unpack_from("<I", head, p + 8 + kl)
        p += 12 + kl
        if t in (4, 5) and (
            key == "general.alignment"
            or key.endswith(".block_count")
            or key.endswith(".nextn_predict_layers")
        ):
            meta[key] = struct.unpack_from("<I", head, p)[0]
        p = skip(p, t)

    tensors: list[tuple[int, str]] = []
    for _ in range(n_tensors):
        (nl,) = struct.unpack_from("<Q", head, p)
        name = head[p + 8 : p + 8 + nl].decode()
        p += 8 + nl
        (nd,) = struct.unpack_from("<I", head, p)
        p += 8 + 8 * nd
        tensors.append((struct.unpack_from("<Q", head, p)[0], name))
        p += 8
    if p > len(head):
        raise GraftError("header larger than the bytes read")

    blocks = next((v for k, v in meta.items() if k.endswith(".block_count")), None)
    nextn = next(
        (v for k, v in meta.items() if k.endswith(".nextn_predict_layers")), None
    )
    if not blocks or not nextn:
        raise GraftError("no MTP layer declared (block_count / nextn_predict_layers)")
    prefixes = tuple(f"blk.{i}." for i in range(blocks - nextn, blocks))

    align = meta.get("general.alignment", 32)
    data = p + (-p) % align
    tensors.sort()
    idx = [i for i, (_, n) in enumerate(tensors) if n.startswith(prefixes)]
    if not idx:
        raise GraftError("no MTP tensors in this file")
    lo = data + tensors[idx[0]][0]
    hi = data + tensors[idx[-1] + 1][0] if idx[-1] + 1 < len(tensors) else size
    return Layout(header_end=p, lo=lo, hi=hi)


def _open(url: str, headers: dict[str, str] | None = None, data: bytes | None = None):
    req = urllib.request.Request(
        url, data=data, headers={"User-Agent": "mtp-graft", **(headers or {})}
    )
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def hf_remote_info(repo: str, rev: str, path: str) -> tuple[int, str] | None:
    """(size, LFS sha256) of one file at one revision, or None when it is not there."""
    body = urllib.parse.urlencode({"paths": path, "expand": "true"}).encode()
    with _open(f"{HF}/api/models/{repo}/paths-info/{rev}", data=body) as r:
        rows = json.load(r)
    for row in rows:
        if row.get("path") == path and row.get("lfs"):
            return int(row["size"]), str(row["lfs"]["oid"])
    return None


def hf_fetch(repo: str, rev: str, path: str, a: int, b: int, out: BinaryIO) -> None:
    """Stream bytes [a, b) of one file at one revision into `out`."""
    url = f"{HF}/{repo}/resolve/{rev}/{urllib.parse.quote(path)}"
    with _open(
        url, headers={"Range": f"bytes={a}-{b - 1}", "Accept-Encoding": "identity"}
    ) as r:
        cr = r.headers.get("Content-Range", "")
        if r.status != 206 or not cr.startswith(f"bytes {a}-{b - 1}/"):
            raise GraftError(f"bad range reply: {r.status} {cr!r}")
        n = 0
        while c := r.read(CHUNK):
            out.write(c)
            n += len(c)
    if n != b - a:
        raise GraftError(f"short range read: {n} of {b - a} bytes")


def _hash_range(fh: BinaryIO, a: int, b: int, *hashes: _Hash) -> None:
    fh.seek(a)
    while a < b:
        c = fh.read(min(CHUNK, b - a))
        if not c:
            raise GraftError("file shorter than expected")
        for h in hashes:
            h.update(c)
        a += len(c)


def _stamp(path: Path) -> dict[str, int]:
    st = path.lstat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


class State:
    """Files already verified at a release, per model, so a no-op update costs nothing.

    Keyed by revision as well as stat, so a verified file needs no network call either:
    an offline box's routine update must not log a refusal it has no reason for.
    """

    def __init__(self, model_dir: Path) -> None:
        self.dir = model_dir / STATE_DIR
        if self.dir.is_symlink():
            raise GraftError(f"{self.dir} is a symlink")
        self.file = self.dir / "verified.json"
        try:
            data = json.loads(self.file.read_text())
        except (OSError, ValueError):
            data = {}
        # Anything but a map of rows is a record to start over, not a reason to refuse.
        self.data: dict[str, dict] = (
            {k: v for k, v in data.items() if isinstance(v, dict)}
            if isinstance(data, dict)
            else {}
        )

    def verified(self, rel: str, rev: str, path: Path) -> bool:
        row = self.data.get(rel)
        return bool(row) and row.get("rev") == rev and row.get("stat") == _stamp(path)

    def mark(self, rel: str, rev: str, path: Path) -> None:
        self.data[rel] = {"rev": rev, "stat": _stamp(path)}
        self.dir.mkdir(exist_ok=True)
        tmp = self.dir / "verified.json.tmp"
        tmp.unlink(missing_ok=True)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        with os.fdopen(os.open(tmp, flags, 0o644), "w") as fh:
            fh.write(json.dumps(self.data, indent=1, sort_keys=True))
        tmp.replace(self.file)


def graft_file(
    path: Path,
    rel: str,
    repo: str,
    old_rev: str,
    new_rev: str,
    state: State,
    *,
    remote_info: RemoteInfo = hf_remote_info,
    fetch: Fetch = hf_fetch,
    log: Callable[[str], None] = print,
) -> str:
    """Bring one file to `new_rev`. Returns the outcome; raises GraftError to refuse.

    Only the range is ever written, and only once the hash of (bytes before it, the new
    range, bytes after it) equals the new release's sha256. That proof does not need the
    file to be the old release, so a graft interrupted mid-write heals on the next run:
    the bytes outside the range were never touched.
    """
    if state.verified(rel, new_rev, path):
        return "current"
    old_i = remote_info(repo, old_rev, rel)
    new_i = remote_info(repo, new_rev, rel)
    if not old_i or not new_i:
        return "not-in-repo"
    (old_size, old), (new_size, new) = old_i, new_i
    if old == new:
        state.mark(rel, new_rev, path)
        return "unchanged"
    # One descriptor for the header read, the hashes and the write, opened without
    # following a link: the tree is the api user's, and this runs as root.
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW)
    except OSError as e:
        raise GraftError(f"cannot open without following links: {e}") from e
    with os.fdopen(fd, "r+b") as fh:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise GraftError("not a regular file")
        size = st.st_size
        if size != new_size or old_size != new_size:
            raise GraftError(
                f"size {size}, releases {old_size} -> {new_size}: not graftable"
            )
        head = fh.read(HEADER_READ)
        lay = parse_layout(head, size)
        remote_head = io.BytesIO()
        fetch(repo, new_rev, rel, 0, lay.header_end, remote_head)
        if remote_head.getvalue() != head[: lay.header_end]:
            raise GraftError("header differs from the new release; re-download it")

        # One pass hashes the file as it is; the hash state at `lo` is kept so the
        # patched file's hash needs only the new range and the tail, not a second read.
        ho = hashlib.sha256()
        _hash_range(fh, 0, lay.lo, ho)
        hn = ho.copy()
        _hash_range(fh, lay.lo, size, ho)
        if ho.hexdigest() == new:
            state.mark(rel, new_rev, path)
            return "current"
        if ho.hexdigest() != old:
            log(f"{rel} is neither release (an interrupted graft?); checking the patch")

        log(f"fetching {(lay.hi - lay.lo) / 1e9:.2f} GB of MTP bytes for {rel}")
        state.dir.mkdir(exist_ok=True)
        with tempfile.TemporaryFile(dir=state.dir) as part:
            fetch(repo, new_rev, rel, lay.lo, lay.hi, part)
            _hash_range(part, 0, lay.hi - lay.lo, hn)
            _hash_range(fh, lay.hi, size, hn)
            if hn.hexdigest() != new:
                raise GraftError(
                    "patched sha256 would not match the new release; untouched"
                )
            part.seek(0)
            fh.seek(lay.lo)
            shutil.copyfileobj(part, fh, CHUNK)
            fh.flush()
            os.fsync(fd)
    state.mark(rel, new_rev, path)
    # hf's local-dir record still names the old commit and mtime; without it hf
    # re-hashes the file instead of trusting a stale record on a later download.
    meta = state.dir.parent / ".cache/huggingface/download" / f"{rel}.metadata"
    meta.unlink(missing_ok=True)
    return "grafted"


def candidates(model_dir: Path, pattern: str) -> Iterable[tuple[Path, str]]:
    # The container runs as root on a tree the api user can write, so a planted link
    # must not steer a write outside the model's own directory.
    root = model_dir.resolve()
    for p in sorted(model_dir.rglob("*")):
        rel = p.relative_to(model_dir).as_posix()
        if rel.startswith((".cache/", f"{STATE_DIR}/")) or p.is_symlink():
            continue
        if not p.is_file() or not p.resolve().is_relative_to(root):
            continue
        if fnmatch.fnmatch(p.name, pattern) or fnmatch.fnmatch(rel, pattern):
            yield p, rel


def run(models_root: Path, manifest: list[dict], **kw) -> int:
    """Graft every eligible file; returns how many were refused (0 is a clean run)."""
    log = kw.get("log", print)
    refused = 0
    for m in manifest:
        old_rev, new_rev = m.get("mtp_graft_from") or "", m.get("hf_revision") or ""
        model_dir = models_root / m["id"]
        if not old_rev or not new_rev or not model_dir.is_dir():
            continue
        if model_dir.is_symlink():
            log(f"MTP GRAFT REFUSED {m['id']}: the model directory is a symlink")
            refused += 1
            continue
        try:
            state = State(model_dir)
        except GraftError as e:
            log(f"MTP GRAFT REFUSED {m['id']}: {e}")
            refused += 1
            continue
        for path, rel in candidates(model_dir, m["gguf_include"]):
            try:
                outcome = graft_file(
                    path, rel, m["hf_repo"], old_rev, new_rev, state, **kw
                )
            except Exception as e:  # one bad file must not stop the rest
                refused += 1
                log(f"MTP GRAFT REFUSED {m['id']}/{rel}: {e}")
                continue
            log(f"{m['id']}/{rel}: {outcome}")
    return refused


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    manifest = json.loads(os.environ["MANIFEST"])
    return (
        1
        if run(
            Path(argv[1]), manifest, log=lambda s: print(f"[mtp-graft] {s}", flush=True)
        )
        else 0
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv))
