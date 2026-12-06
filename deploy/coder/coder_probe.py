#!/usr/bin/python3
"""The C0 build-speed probe, run inside the coder image with no network.

Installed as /usr/local/bin/coder-probe. The supervisor runs it once under gVisor and
once under runc and compares the two lines it prints; that comparison is the go/no-go
question for the whole Coder plan (docs/plans/CODER_SESSIONS_PLAN.md, C0).

Stdout carries EXACTLY ONE line, the JSON result, last. Everything else (npm's and
vite's own output included) goes to stderr, because the supervisor parses only the last
stdout line and treats it as untrusted data.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

FIXTURE = Path(os.environ.get("CODER_PROBE_FIXTURE", "/opt/coder/fixture"))
# Baked at image build. Copied, not used in place: npm writes logs and bookkeeping into
# its cache even offline, and from C2 the image root is read-only.
NPM_CACHE = Path(os.environ.get("CODER_PROBE_NPM_CACHE", "/opt/coder/npm-cache"))
STEP_TIMEOUT_S = 900
DMESG_LINES = 3


def _run_step(argv: list[str], cwd: Path, env: dict[str, str]) -> float:
    """Run one timed build step with its output on stderr; raise on failure."""
    start = time.monotonic()
    subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        stdout=sys.stderr,
        stderr=sys.stderr,
        check=True,
        timeout=STEP_TIMEOUT_S,
    )
    return round(time.monotonic() - start, 3)


def _dmesg_head() -> str | None:
    """gVisor answers dmesg with its boot lines ("Starting gVisor..."), but only to a
    container granted CAP_SYSLOG, which Docker drops by default. Under runc a reader is
    usually refused (dmesg_restrict). A refusal is null, not an error."""
    try:
        out = subprocess.run(
            ["dmesg"], capture_output=True, text=True, timeout=30, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    return "\n".join(out.stdout.strip().splitlines()[:DMESG_LINES])


def _cgroup() -> str | None:
    try:
        return Path("/proc/self/cgroup").read_text().strip() or None
    except OSError:
        return None


def _pids_limit_held(limit: int) -> bool | None:
    """Try to hold `limit` extra processes at once: the container's own processes plus
    these exceed a pids limit of `limit`, so a working limit makes a spawn fail first.
    0 skips the check (the image's build-time self-test has no limit to find)."""
    if limit <= 0:
        return None
    children: list[subprocess.Popen[bytes]] = []
    held = False
    try:
        for _ in range(limit):
            try:
                children.append(
                    subprocess.Popen(
                        ["sleep", "60"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                )
            except OSError:
                held = True
                break
    finally:
        for child in children:
            child.kill()
        for child in children:
            child.wait()
    return held


def probe() -> dict[str, Any]:
    result: dict[str, Any] = {
        "ok": False,
        "npm_ci_s": None,
        "build_s": None,
        "dmesg_head": _dmesg_head(),
        "cgroup": _cgroup(),
        "pids_limit_held": None,
        "error": None,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="coder-probe-") as tmp:
            work = Path(tmp) / "fixture"
            cache = Path(tmp) / "npm-cache"
            shutil.copytree(FIXTURE, work)
            shutil.copytree(NPM_CACHE, cache)
            env = {
                **os.environ,
                "npm_config_cache": str(cache),
                "npm_config_update_notifier": "false",
                "npm_config_audit": "false",
                "npm_config_fund": "false",
            }
            result["npm_ci_s"] = _run_step(["npm", "ci", "--offline"], work, env)
            vite = str(work / "node_modules" / ".bin" / "vite")
            result["build_s"] = _run_step([vite, "build"], work, env)
        result["ok"] = True
    except subprocess.CalledProcessError as exc:
        result["error"] = f"{Path(str(exc.cmd[0])).name} exited {exc.returncode}"
    except subprocess.TimeoutExpired as exc:
        result["error"] = f"{Path(str(exc.cmd[0])).name} timed out"
    except OSError as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    try:
        limit = int(os.environ.get("CODER_PROBE_PIDS", "256"))
    except ValueError:
        limit = 256
    result["pids_limit_held"] = _pids_limit_held(limit)
    return result


def main() -> int:
    result = probe()
    sys.stdout.write(json.dumps(result) + "\n")
    sys.stdout.flush()
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
