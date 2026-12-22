"""Watch growbot.dev itself, not only GitHub (docs/plans/GROWBOT_UPSTREAM_CATCHUP_PLAN.md U5).

GitHub trails what growbot.dev serves by weeks, so the box's copy is built from both: the
pinned commit, and the newer files the site served when the pin was last taken (the `live`
block of `growbot/patches/upstream.json`, laid over the commit by `live.py`). This check reads
the site's public files the way `live.py refresh` does (the app's paths, plus every module the
served pages load) and says which differ from what the box was built from. It is a plain read
of public pages, never something the creature uses, and still an outward request, so the owner
turns it on (off by default). The box never pulls code from it: bringing a change in stays a
sync PR.

Only raw bytes through the shared SSRF-guarded fetcher's `fetch_bytes`, never `fetch`, whose
reader fallback is a cloud service. Nothing is asked of GitHub.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

SITE_BASE = "https://growbot.dev"
# The page the creature runs: the root of the module walk, as `live.py`'s.
ENTRY = "v3/next.html"
# The app is about a hundred files; a site that answers with many more is not being read right.
MAX_FILES = 400
# The biggest file (the creature's page) is under 3 MB.
MAX_FILE_BYTES = 6_000_000
# The whole read, so a site that trickles can't hold the upstream check (and its lock) for long.
READ_DEADLINE_S = 180.0
FILE_DEADLINE_S = 30.0
MAX_PATH = 200

SiteChange = Literal["changed", "new", "gone"]

# The same-origin references a served page or module loads (`live.py` `_REFS`): script and
# module src, static and dynamic imports, module workers, and scripts a page injects itself.
# A static import is matched at its `from "x"` (or a bare `import "x"`), never by spanning the
# import list: a span is quadratic on text like `import import ...`, and this is site text.
_REFS = (
    re.compile(r"""\.src\s*=\s*["']([^"']+\.m?js(?:\?[^"']*)?)["']"""),
    re.compile(r"""<script\b[^>]{0,400}?\ssrc\s*=\s*["']([^"']+)["']""", re.I),
    re.compile(r"""\b(?:import|from)\s*["']([^"']+)["']"""),
    re.compile(r"""\bimport\(\s*["']([^"']+)["']"""),
    re.compile(r"""new\s+Worker\(\s*(?:new\s+URL\(\s*)?["']([^"']+)["']"""),
)
_SAFE_PATH = re.compile(r"[A-Za-z0-9._/-]{1,200}")


class SiteFile(BaseModel):
    path: str
    change: SiteChange
    # What the site serves now ("" for a file gone), so a file that moves again is news again.
    sha256: str = ""


@dataclass(frozen=True)
class SitePin:
    """What the box's copy was built from, file by file: GitHub's hash, or the live one."""

    built: dict[str, str]
    # Live-pinned paths: the site served these, so one it no longer serves is news.
    live: frozenset[str]
    # Files the box never takes (`live.py` NOT_TAKEN and `apply.py` EXCLUDED).
    not_taken: frozenset[str]


def read_site_pin(patches_dir: str | Path) -> SitePin | None:
    """The built-from hashes in `upstream.json`, or None when it is missing or not that shape."""
    try:
        raw = json.loads((Path(patches_dir) / "upstream.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    github, live = raw.get("github_files"), raw.get("live")
    if not isinstance(github, list) or not isinstance(live, dict):
        return None
    files, skip = live.get("files"), live.get("not_taken")
    if not isinstance(files, list) or not isinstance(skip, list):
        return None
    built: dict[str, str] = {}
    live_paths: set[str] = set()
    for entry, is_live in [(e, False) for e in github] + [(e, True) for e in files]:
        if not isinstance(entry, dict):
            return None
        path, sha = entry.get("path"), entry.get("sha256")
        if not isinstance(path, str) or not isinstance(sha, str):
            return None
        built[path] = sha
        if is_live:
            live_paths.add(path)
    return SitePin(built, frozenset(live_paths), frozenset(s for s in skip if isinstance(s, str)))


def _resolve(base_rel: str, ref: str) -> str | None:
    """A reference as an app path, or None for one off the site (a scheme, `//host`)."""
    ref = ref.split("#", 1)[0].split("?", 1)[0]
    if not ref or re.match(r"^[a-z][a-z0-9+.-]*:|^//", ref, re.I):
        return None
    parts = [] if ref.startswith("/") else base_rel.split("/")[:-1]
    for seg in ref.lstrip("/").split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    rel = "/".join(parts)
    if not re.search(r"\.(m?js|html)$", rel) or not _SAFE_PATH.fullmatch(rel):
        return None
    return rel


def referenced(rel: str, text: str) -> set[str]:
    found: set[str] = set()
    for pattern in _REFS:
        for ref in pattern.findall(text):
            target = _resolve(rel, ref)
            if target:
                found.add(target)
    return found


def _served(rel: str, data: bytes | None) -> bytes | None:
    """A host that answers an unknown path with its app page would count that page as the
    file (`live.py` `_served`)."""
    if data is None or rel.endswith(".html"):
        return data
    head = data[:200].lstrip().lower()
    return None if head.startswith((b"<!doctype", b"<html")) else data


class SiteUnreadable(Exception):
    """growbot.dev did not answer in a way the check can trust."""


# A path's bytes, or None when the site does not serve it (404). Anything else raises.
FetchFile = Callable[[str], Awaitable[bytes | None]]


async def site_changes(pin: SitePin, fetch: FetchFile) -> list[SiteFile]:
    """Every file growbot.dev serves differently from what the box was built from, sorted."""
    queue = sorted(set(pin.built) | {ENTRY}, reverse=True)
    seen: set[str] = set()
    # Only each file's hash is kept: the bodies together could be hundreds of MB.
    served: dict[str, str] = {}
    while queue:
        rel = queue.pop()
        if rel in seen or rel in pin.not_taken:
            continue
        seen.add(rel)
        if len(seen) > MAX_FILES:
            raise SiteUnreadable("growbot.dev lists far more files than the app has")
        data = _served(rel, await fetch(f"{SITE_BASE}/{rel}"))
        if data is None:
            continue
        served[rel] = hashlib.sha256(data).hexdigest()
        if re.search(r"\.(m?js|html)$", rel):
            queue.extend(sorted(referenced(rel, data.decode("utf-8", "replace")) - seen))
    if ENTRY not in served:
        raise SiteUnreadable("growbot.dev didn't serve the creature's page")
    out: list[SiteFile] = []
    for rel, have in served.items():
        want = pin.built.get(rel)
        if want is None:
            out.append(SiteFile(path=rel, change="new", sha256=have))
        elif have != want:
            out.append(SiteFile(path=rel, change="changed", sha256=have))
    out += [SiteFile(path=rel, change="gone") for rel in pin.live if rel not in served]
    return sorted(out, key=lambda f: f.path)


def digest(files: list[SiteFile]) -> str:
    """One name for a set of moved files and their hashes, so each new set notifies once."""
    blob = json.dumps([[f.path, f.change, f.sha256] for f in files])
    return hashlib.sha256(blob.encode()).hexdigest()[:16]
