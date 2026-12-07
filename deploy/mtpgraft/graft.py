"""Bring the MTP head inside GGUF shards already on disk up to the pinned release.

Unsloth re-publishes a quant when only its multi-token-prediction layer changes (Qwen4's
official MTP update, 2026-12-07: shard 1 gets new `blk.40.*` bytes, same size, nothing
else). The model sync never re-hashes a weight that is already on disk, so without this
a box keeps the old head forever while a fresh install pulls the new one. Re-downloading
the 25 GB shard for ~0.6 GB of changed bytes is the cost this avoids.

For each catalog model with `mtp_graft_from` (the release the box may hold) and
`hf_revision` (the release it should hold), every local file under the model's
`gguf_include` whose LFS sha256 differs between the two is patched in place: only the
MTP layer's byte range is fetched, and nothing is written unless the file is
byte-for-byte the old release and the result byte-for-byte the new one. A crash
mid-write is recoverable: the fetched bytes are journalled first and re-applied by the
next run.

Stdlib only, because it runs in a throwaway python:3.11-slim container and
huggingface_hub's HTTP client changed under Unsloth's own script the day it shipped
(their discussion #68).

    MANIFEST='[...]' python -I graft.py /models
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import struct
import sys
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

HF = "https://huggingface.co"
CHUNK = 16 << 20
# A GGUF header (metadata + tensor index) fits well inside this; the tokenizer is the
# bulk.
HEADER_READ = 64 << 20
STATE_DIR = ".mtp-graft"
TIMEOUT = 60

# GGUF metadata value types with a fixed width; 8 is a string, 9 an array.
_FIXED = {0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8}

Fetch = Callable[[str, str, str, int, int], bytes]
RemoteInfo = Callable[[str, str, str], "tuple[int, str] | None"]


class GraftError(Exception):
    pass


@dataclass(frozen=True)
class Layout:
    header_end: int
    lo: int
    hi: int


def parse_layout(head: bytes, size: int) -> Layout:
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


def hf_fetch(repo: str, rev: str, path: str, a: int, b: int) -> bytes:
    url = f"{HF}/{repo}/resolve/{rev}/{urllib.parse.quote(path)}"
    with _open(
        url, headers={"Range": f"bytes={a}-{b - 1}", "Accept-Encoding": "identity"}
    ) as r:
        cr = r.headers.get("Content-Range", "")
        if r.status != 206 or not cr.startswith(f"bytes {a}-{b - 1}/"):
            raise GraftError(f"bad range reply: {r.status} {cr!r}")
        out = r.read()
    if len(out) != b - a:
        raise GraftError(f"short range read: {len(out)} of {b - a} bytes")
    return out


def _hash_range(fh, a: int, b: int, *hashes) -> None:
    fh.seek(a)
    while a < b:
        c = fh.read(min(CHUNK, b - a))
        if not c:
            raise GraftError("file shorter than expected")
        for h in hashes:
            h.update(c)
        a += len(c)


def _sha_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        _hash_range(fh, 0, path.stat().st_size, h)
    return h.hexdigest()


def _write(path: Path, lo: int, payload: bytes) -> None:
    with path.open("r+b") as fh:
        fh.seek(lo)
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())


def _stamp(path: Path) -> dict[str, int]:
    st = path.stat()
    return {"size": st.st_size, "mtime_ns": st.st_mtime_ns}


class State:
    """Files already verified at a sha, per model, so a no-op update hashes nothing."""

    def __init__(self, model_dir: Path) -> None:
        self.dir = model_dir / STATE_DIR
        self.file = self.dir / "verified.json"
        try:
            self.data: dict[str, dict] = json.loads(self.file.read_text())
        except (OSError, ValueError):
            self.data = {}

    def verified(self, rel: str, sha: str, path: Path) -> bool:
        row = self.data.get(rel)
        return (
            bool(row) and row.get("sha256") == sha and row.get("stat") == _stamp(path)
        )

    def mark(self, rel: str, sha: str, path: Path) -> None:
        self.data[rel] = {"sha256": sha, "stat": _stamp(path)}
        self.dir.mkdir(exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, sort_keys=True))
        tmp.replace(self.file)

    def journal(self, rel: str, new: str) -> tuple[Path, Path]:
        stem = f"{rel.replace('/', '__')}.{new[:16]}"
        return self.dir / f"{stem}.part", self.dir / f"{stem}.json"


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
    """Bring one file to `new_rev`. Returns the outcome; raises GraftError to refuse."""
    old_i = remote_info(repo, old_rev, rel)
    new_i = remote_info(repo, new_rev, rel)
    if not old_i or not new_i:
        return "not-in-repo"
    (old_size, old), (new_size, new) = old_i, new_i
    if old == new:
        return "unchanged"
    if state.verified(rel, new, path):
        return "current"
    size = path.stat().st_size
    if size != new_size or old_size != new_size:
        raise GraftError(
            f"size {size}, releases {old_size} -> {new_size}: not a graftable update"
        )

    part, meta = state.journal(rel, new)
    if part.exists() and meta.exists():
        # A previous run died between journalling and verifying: its bytes are the new
        # release's, so laying them down again is safe whatever the file now holds.
        lo = json.loads(meta.read_text())["lo"]
        _write(path, lo, part.read_bytes())
        if _sha_of(path) != new:
            raise GraftError("journalled bytes re-applied but sha256 still differs")
        state.mark(rel, new, path)
        part.unlink()
        meta.unlink()
        return "recovered"

    with path.open("rb") as fh:
        head = fh.read(HEADER_READ)
    lay = parse_layout(head, size)
    if fetch(repo, new_rev, rel, 0, lay.header_end) != head[: lay.header_end]:
        raise GraftError("header differs from the new release; re-download this file")

    # One pass hashes the file as it is; the hash state at `lo` is kept so the patched
    # file's hash needs only the new range and the tail, not a second full read.
    ho = hashlib.sha256()
    with path.open("rb") as fh:
        _hash_range(fh, 0, lay.lo, ho)
        prefix = ho.copy()
        _hash_range(fh, lay.lo, size, ho)
    if ho.hexdigest() == new:
        state.mark(rel, new, path)
        return "current"
    if ho.hexdigest() != old:
        raise GraftError("file matches neither release; left untouched")

    log(f"fetching {(lay.hi - lay.lo) / 1e9:.2f} GB of MTP bytes for {rel}")
    payload = fetch(repo, new_rev, rel, lay.lo, lay.hi)
    hn = prefix
    hn.update(payload)
    with path.open("rb") as fh:
        _hash_range(fh, lay.hi, size, hn)
    if hn.hexdigest() != new:
        raise GraftError(
            "patched sha256 would not match the new release; left untouched"
        )

    state.dir.mkdir(exist_ok=True)
    part.write_bytes(payload)
    meta.write_text(json.dumps({"lo": lay.lo, "hi": lay.hi, "sha256": new}))
    _write(path, lay.lo, payload)
    back = hashlib.sha256()
    with path.open("rb") as fh:
        _hash_range(fh, lay.lo, lay.hi, back)
    if back.digest() != hashlib.sha256(payload).digest():
        raise GraftError(
            "read-back differs after the write; the journal re-applies next run"
        )
    state.mark(rel, new, path)
    part.unlink()
    meta.unlink()
    return "grafted"


def candidates(model_dir: Path, pattern: str) -> Iterable[tuple[Path, str]]:
    for p in sorted(model_dir.rglob("*")):
        rel = p.relative_to(model_dir).as_posix()
        if rel.startswith((".cache/", f"{STATE_DIR}/")) or not p.is_file():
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
        state = State(model_dir)
        for path, rel in candidates(model_dir, m["gguf_include"]):
            try:
                outcome = graft_file(
                    path, rel, m["hf_repo"], old_rev, new_rev, state, **kw
                )
            except (GraftError, OSError) as e:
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
