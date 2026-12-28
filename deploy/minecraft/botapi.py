"""The bot pack's beta script-module versions, learned per BDS build
(docs/plans/MINECRAFT_BOT_PLAN.md §B0 question 2).

A beta module exists only in the BDS build it shipped with, and a BDS update is one tap
in the PWA, so a version pinned in the repo would break the bot on every update until a
PR. npm lists each build's betas as `X.Y.Z-beta.<build>-stable` (the build without its
revision: 1.26.71.1 is 1.26.71), and a manifest names the part before the build
(`X.Y.Z-beta`). So the wrapper looks the running build up there and writes that into the
installed copy of the manifest. A build with no betas listed borrows the nearest lower
patch of its own release line (1.26.7x), reported as a fallback, never as verified.
Stdlib only, like install.py.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import install

REGISTRY = "https://registry.npmjs.org/"
MODULES = ("@minecraft/server", "@minecraft/server-gametest")
# The whole lookup, both modules, holds a start for at most this long.
DEADLINE_S = 15.0
# npm's abbreviated document for these modules is well under this; more is not the
# registry answering.
MAX_BYTES = 8 * 1024 * 1024
# A build's betas never change once published, so an answer holds for a long time; a
# failed lookup is retried sooner, but not on every start of a flapping network.
OK_TTL_S = 24 * 3600.0
FAIL_TTL_S = 600.0
_BETA = re.compile(r"^(\d+)\.(\d+)\.(\d+)-beta\.(\d+)\.(\d+)\.(\d+)-stable$")

Fetch = Callable[[str, float], bytes]


def _get(url: str, timeout: float) -> bytes:
    # The abbreviated document npm serves to installers: the version list, a fraction
    # of the full one's size.
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": install.USER_AGENT,
            "Accept": "application/vnd.npm.install-v1+json",
        },
    )
    # urlopen's timeout is per socket read, so a slow trickle is cut off here instead.
    end = time.monotonic() + timeout
    chunks: list[bytes] = []
    size = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        while chunk := resp.read(1 << 16):
            size += len(chunk)
            if size > MAX_BYTES:
                raise ValueError("the registry's answer is too big")
            if time.monotonic() > end:
                raise TimeoutError("the registry answered too slowly")
            chunks.append(chunk)
    return b"".join(chunks)


def build_of(bds_version: str) -> tuple[int, int, int] | None:
    """1.26.71.1 -> (1, 26, 71): npm names the build without its revision."""
    parts = bds_version.strip().split(".")
    if len(parts) < 3 or not all(p.isdigit() for p in parts[:3]):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def pick(
    versions: Iterable[str], build: tuple[int, int, int]
) -> tuple[str, bool] | None:
    """(manifest version, exact) for a build: the newest beta published for it, else
    for the nearest lower patch of its release line (1.26.71 for a 1.26.75 hotfix, never
    1.26.6x for 1.26.80: a new line ships new modules). Not exact means borrowed."""
    best: tuple[tuple[int, ...], str] | None = None
    for v in versions:
        m = _BETA.match(v)
        if not m:
            continue
        mod = tuple(int(x) for x in m.groups()[:3])
        bds = tuple(int(x) for x in m.groups()[3:])
        if bds[:2] != build[:2] or bds[2] > build[2]:
            continue
        if bds[2] // 10 != build[2] // 10:
            continue
        key = (bds[2], *mod)
        if best is None or key > best[0]:
            best = (key, f"{mod[0]}.{mod[1]}.{mod[2]}-beta")
    return (best[1], best[0][0] == build[2]) if best else None


def shipped(manifest: Path) -> dict[str, str]:
    deps = json.loads(manifest.read_text())["dependencies"]
    return {
        str(d["module_name"]): str(d["version"])
        for d in deps
        if d.get("module_name") in MODULES
    }


class Resolver:
    def __init__(
        self, fetch: Fetch | None = None, clock: Callable[[], float] = time.time
    ) -> None:
        # None reads the module's _get at each lookup, so a test can stub the network
        # for every Rig at once.
        self.fetch, self.clock = fetch, clock
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def resolve(self, bds_version: str) -> dict[str, Any]:
        """{"state": "ok", "bds": …, "versions": {module: version}} for a build the
        registry lists betas for; "fallback" with the same fields when they were
        borrowed from a lower patch; otherwise {"state": "unverified", "why": …}, and
        the caller keeps the shipped manifest."""
        with self._lock:
            hit = self._cache.get(bds_version)
            if hit and self.clock() < hit[0]:
                return hit[1]
            got = self._lookup(bds_version)
            # A fallback is asked again soon: the build's own betas may be published.
            ttl = OK_TTL_S if got["state"] == "ok" else FAIL_TTL_S
            self._cache[bds_version] = (self.clock() + ttl, got)
            return got

    def _lookup(self, bds_version: str) -> dict[str, Any]:
        build = build_of(bds_version)
        if build is None:
            return _unverified(bds_version, "the BDS version isn't known yet")
        versions: dict[str, str] = {}
        exact = True
        end = time.monotonic() + DEADLINE_S
        for module in MODULES:
            url = REGISTRY + urllib.parse.quote(module, safe="@")
            left = end - time.monotonic()
            if left <= 0:
                return _unverified(bds_version, f"{module}: out of time")
            try:
                doc = json.loads((self.fetch or _get)(url, left))
                listed = doc.get("versions") or {}
            except Exception as exc:  # any failure leaves the shipped pin in place
                return _unverified(bds_version, f"{module}: {type(exc).__name__}")
            found = pick(listed if isinstance(listed, dict) else (), build)
            if not found:
                return _unverified(bds_version, f"{module}: no beta for this build")
            versions[module], hit = found
            exact = exact and hit
        state = "ok" if exact else "fallback"
        return {"state": state, "bds": bds_version, "versions": versions}


def _unverified(bds_version: str, why: str) -> dict[str, Any]:
    return {"state": "unverified", "bds": bds_version or None, "why": why}


def apply(manifest: Path, versions: dict[str, str]) -> None:
    """Point an installed copy's manifest at the build's betas."""
    raw = json.loads(manifest.read_text())
    for dep in raw["dependencies"]:
        if dep.get("module_name") in versions:
            dep["version"] = versions[dep["module_name"]]
    manifest.write_text(json.dumps(raw, indent=2))
