"""The growbot.dev layer: app files the site serves newer than the pinned GitHub commit.

GitHub trails the site by weeks, and the owner wants the site (docs/plans/
GROWBOT_UPSTREAM_CATCHUP_PLAN.md U1). The newer bytes are committed in patches/live/ and
pinned by SHA-256 in upstream.json's `live` block, so a rebuild never depends on growbot.dev:

    live.py lay --upstream DIR       lay the committed live/ files over a pinned checkout
    live.py refresh --upstream DIR   fetch growbot.dev, pin every file that differs, and record
                                     the checkout's app hashes (github_files, U5's baseline)

Only `refresh`, run in a catch-up PR, touches the network or writes the pin. `lay` checks the
checkout against the committed github_files, so a changed commit with live files taken against
the old one fails until `refresh` re-takes them.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.util
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIVE = HERE / "live"
PIN = HERE / "upstream.json"
BASE = "https://growbot.dev"
# The page the creature runs, the root the module walk starts from.
ENTRY = "v3/next.html"

# Served by growbot.dev but never taken: meSpeak (Kokoro replaces it) and Vercel's analytics.
# apply.py's EXCLUDED is skipped too, so nothing we don't serve is pinned.
NOT_TAKEN = {"v3/mespeak.js", "_vercel/insights/script.js"}

# Same-origin references a served page or module loads: script and module src, static and
# dynamic imports, module workers, and scripts the page injects itself (`s.src="/x.js"`). A
# scheme or a protocol-relative target is never ours.
_REFS = (
    re.compile(r"""\.src\s*=\s*["']([^"']+\.m?js(?:\?[^"']*)?)["']"""),
    re.compile(r"""<script[^>]*\ssrc\s*=\s*["']([^"']+)["']""", re.I),
    re.compile(r"""\bimport\s*(?:[\w*{}\s,]+\s*from\s*)?["']([^"']+)["']"""),
    re.compile(r"""\bimport\(\s*["']([^"']+)["']"""),
    re.compile(r"""new\s+Worker\(\s*(?:new\s+URL\(\s*)?["']([^"']+)["']"""),
)


class LiveError(Exception):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load() -> dict:
    return json.loads(PIN.read_text())


def _save(pin: dict) -> None:
    PIN.write_text(json.dumps(pin, indent=2) + "\n")


def _app_paths(upstream: Path) -> list[str]:
    app = upstream / "app"
    return sorted(
        p.relative_to(app).as_posix()
        for p in app.rglob("*")
        if p.is_file() and not p.is_symlink()
    )


def github_files(upstream: Path) -> list[dict[str, str]]:
    app = upstream / "app"
    return [{"path": rel, "sha256": _sha((app / rel).read_bytes())} for rel in _app_paths(upstream)]


def lay(upstream: Path) -> None:
    """Copy every pinned live file over the checkout's app/, refusing one off its hash."""
    pin = _load()
    app = upstream / "app"
    want = {e["path"]: e["sha256"] for e in pin.get("github_files", [])}
    have = {e["path"]: e["sha256"] for e in github_files(upstream)}
    if want != have:
        off = sorted(p for p in want.keys() | have.keys() if want.get(p) != have.get(p))
        raise LiveError(
            "github_files does not match the pinned checkout (a new commit needs"
            f" sync.sh --refresh-live): {', '.join(off[:8])}"
        )
    for entry in pin.get("live", {}).get("files", []):
        rel = entry["path"]
        src = LIVE / rel
        if not src.is_file():
            raise LiveError(f"live/{rel} is pinned but not committed")
        data = src.read_bytes()
        if _sha(data) != entry["sha256"]:
            raise LiveError(f"live/{rel}: sha256 {_sha(data)} != pinned {entry['sha256']}")
        dest = app / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


def _resolve(base_rel: str, ref: str) -> str | None:
    ref = ref.split("#", 1)[0].split("?", 1)[0]
    if not ref or re.match(r"^[a-z][a-z0-9+.-]*:|^//", ref, re.I):
        return None
    if ref.startswith("/"):
        parts: list[str] = []
        rest = ref[1:]
    else:
        parts = base_rel.split("/")[:-1]
        rest = ref
    for seg in rest.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    rel = "/".join(parts)
    return rel if re.search(r"\.(m?js|html)$", rel) else None


def referenced(rel: str, text: str) -> set[str]:
    found = set()
    for pattern in _REFS:
        for ref in pattern.findall(text):
            target = _resolve(rel, ref)
            if target:
                found.add(target)
    return found


def _excluded() -> set[str]:
    spec = importlib.util.spec_from_file_location("growbot_apply", HERE / "apply.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return set(mod.EXCLUDED) | NOT_TAKEN


def _get(rel: str) -> bytes | None:
    req = urllib.request.Request(f"{BASE}/{rel}", headers={"User-Agent": "growbot-sync"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed host
            return resp.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _served(rel: str, data: bytes | None) -> bytes | None:
    """A host that answers an unknown path with its app page would pin that page as the file."""
    if data is None or rel.endswith(".html"):
        return data
    head = data[:200].lstrip().lower()
    return None if head.startswith((b"<!doctype", b"<html")) else data


def refresh(upstream: Path, taken: str | None = None) -> list[str]:
    """Fetch the site, commit every file that differs from the pin, and re-pin them."""
    pin = _load()
    app = upstream / "app"
    paths = set(_app_paths(upstream))
    served: dict[str, bytes] = {}
    queue = sorted(paths | {ENTRY})
    seen: set[str] = set()
    while queue:
        rel = queue.pop()
        if rel in seen:
            continue
        seen.add(rel)
        data = _served(rel, _get(rel))
        if data is None:
            continue
        served[rel] = data
        if re.search(r"\.(m?js|html)$", rel):
            for ref in referenced(rel, data.decode("utf-8", "replace")):
                if ref not in seen:
                    queue.append(ref)
    pinned = [e["path"] for e in pin.get("live", {}).get("files", [])]
    gone = [rel for rel in pinned if rel not in served]
    if gone:
        raise LiveError(f"pinned live files no longer served: {', '.join(gone)}")
    skip = _excluded()
    newer = sorted(
        rel
        for rel, data in served.items()
        if rel not in skip and (not (app / rel).is_file() or (app / rel).read_bytes() != data)
    )
    if LIVE.exists():
        for old in sorted(LIVE.rglob("*"), reverse=True):
            if old.is_file():
                old.unlink()
            elif old.is_dir():
                old.rmdir()
    for rel in newer:
        dest = LIVE / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(served[rel])
    pin["live"] = {
        "base": BASE,
        "taken": taken or datetime.datetime.now(datetime.UTC).date().isoformat(),
        "files": [{"path": rel, "sha256": _sha(served[rel])} for rel in newer],
        # What the box never takes, so the api's read of the site (U5) skips it too.
        "not_taken": sorted(skip),
    }
    pin["github_files"] = github_files(upstream)
    _save(pin)
    return newer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("op", choices=("lay", "refresh"))
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--taken")
    args = parser.parse_args(argv)
    try:
        if args.op == "lay":
            lay(args.upstream)
        elif args.op == "refresh":
            for rel in refresh(args.upstream, args.taken):
                print(f"live: {rel}")
    except LiveError as e:
        print(f"live.py: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
