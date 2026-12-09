"""Which `jcontrol` binary the sidecar runs: the newest JControl release's headless build.

JControl's headless agent (ADR-0024 in jeffmhopkins/JControl) ships on each GitHub
release as `jcontrol-headless-<version>-x86_64-linux` with a `.sha256` beside it. Before
1.0 a PC refuses an agent on another protocol version, and the owner's PCs update
themselves with JControl's own one-click updater, so the box follows the newest release
rather than a pin that would drift behind them (owner, 2026-12-08). The checksum is
checked before the binary is kept, as JControl's updater checks its own downloads: it
proves the file is the one the release lists, which is the same trust the PCs give it.

Prereleases count: every JControl release so far is an alpha. Drafts never do.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO = os.environ.get("JCONTROL_REPO", "jeffmhopkins/JControl")
RELEASES_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
ASSET = re.compile(r"^jcontrol-headless-(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)-x86_64-linux$")
# The binary is a few MB; the listing a few hundred KB. Anything far past is not them.
MAX_BINARY_BYTES = 200 * 1024 * 1024
MAX_LISTING_BYTES = 4 * 1024 * 1024
TIMEOUT_S = 60

Fetch = Callable[[str, int], bytes]


class ReleaseError(RuntimeError):
    """No usable release, or one whose download didn't match its checksum."""


@dataclass(frozen=True)
class Asset:
    version: str
    binary_url: str
    sha_url: str


@dataclass(frozen=True)
class Installed:
    version: str
    path: Path


def fetch(url: str, limit: int) -> bytes:
    """GET `url`, refusing more than `limit` bytes."""
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "jbrain-jcontrol"},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 - https only
        body = resp.read(limit + 1)
    if len(body) > limit:
        raise ReleaseError(f"{url} sent more than {limit} bytes")
    return body


def _version_key(
    version: str,
) -> tuple[tuple[int, int, int], int, tuple[tuple[int, int, str], ...]]:
    core, _, pre = version.partition("-")
    major, minor, patch = (int(p) for p in core.split("."))
    # Semver: a final release sorts after its own prereleases, and a prerelease's numeric
    # parts compare as numbers (alpha.10 after alpha.9), below any word part.
    parts = tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in pre.split(".") if p)
    return (major, minor, patch), 0 if pre else 1, parts


def newest(releases: list[dict[str, Any]]) -> Asset | None:
    """The newest non-draft release that carries the headless build and its checksum."""
    found: list[Asset] = []
    for release in releases:
        if not isinstance(release, dict) or release.get("draft"):
            continue
        urls = {
            str(a.get("name")): str(a.get("browser_download_url") or "")
            for a in release.get("assets") or []
            if isinstance(a, dict)
        }
        for name, url in urls.items():
            m = ASSET.match(name)
            sha = urls.get(f"{name}.sha256", "")
            if m and url.startswith("https://") and sha.startswith("https://"):
                found.append(Asset(m.group(1), url, sha))
    return max(found, key=lambda a: _version_key(a.version), default=None)


def expected_sha(text: str) -> str:
    """The hex digest from a `sha256sum` line (`<hex>  <name>`)."""
    digest = text.strip().split()[0].lower() if text.strip() else ""
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ReleaseError("the release's .sha256 file holds no SHA-256")
    return digest


def installed(root: Path) -> Installed | None:
    """The newest binary already kept under `root/<version>/jcontrol`."""
    best: Installed | None = None
    for child in root.glob("*/jcontrol") if root.is_dir() else ():
        version = child.parent.name
        try:
            key = _version_key(version)
        except ValueError:
            continue
        if best is None or key > _version_key(best.version):
            best = Installed(version, child)
    return best


def install(root: Path, get: Fetch = fetch) -> Installed:
    """Make sure the newest release's headless build is kept under `root`, and return it.

    A version already kept is not downloaded again. A download is written beside its final
    place and renamed only once its checksum matches, so a half-written file never runs."""
    listing = json.loads(get(RELEASES_URL, MAX_LISTING_BYTES))
    asset = newest(listing if isinstance(listing, list) else [])
    if asset is None:
        raise ReleaseError(
            f"no {REPO} release has the headless build yet (jcontrol-headless-*-x86_64-linux)"
        )
    target = root / asset.version / "jcontrol"
    if target.is_file():
        return Installed(asset.version, target)
    digest = expected_sha(get(asset.sha_url, 4096).decode("ascii", "replace"))
    body = get(asset.binary_url, MAX_BINARY_BYTES)
    if hashlib.sha256(body).hexdigest() != digest:
        raise ReleaseError(f"jcontrol {asset.version} didn't match its SHA-256; not kept")
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    partial.write_bytes(body)
    partial.chmod(stat.S_IRWXU | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH)
    partial.replace(target)
    return Installed(asset.version, target)
