#!/usr/bin/env python3
"""Record the tools the pinned OpenCode sends, for the coder route's allowlist.

Run by `scripts/coder-record-tools.sh` (which fetches and checks the pinned binary),
on a dev machine, never on the box. It starts `fake_upstream.py` on loopback, points the
image's own OpenCode config (`opencode.json`, with only `http://gw:8080` rewritten) and
start-up switches (the `ENV OPENCODE_*` lines of `Dockerfile.coder`) at it, drives one
ACP turn with `coder_smoke.AcpClient`, and writes every tool name with its `parameters`
schema to `backend/src/jbrain/coder/opencode_tools.json`
(docs/plans/CODER_SESSIONS_PLAN.md §3 step 8, C1). The file is reviewed and checked in
beside the version pin; a backend test fails if the pin moves without it.

`--desktop` records, the same way, only the tools a desktop session adds (C6b): the run
again with the relay's desktop overlay, its MCP server run from `deploy/coder/desktop/`,
diffed against the plain set, written to `opencode_desktop_tools.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import ModuleType
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DOCKERFILE = REPO / "deploy" / "Dockerfile.coder"
CONFIG = HERE / "opencode.json"
MCP_TOOLS = REPO / "backend" / "src" / "jbrain" / "coder" / "mcp_tools.json"
OUT = REPO / "backend" / "src" / "jbrain" / "coder" / "opencode_tools.json"
# A desktop session's extra tools (C6b): the relay hands OpenCode this overlay, whose MCP
# server is run here from its source rather than its installed path.
DESKTOP_OVERLAY = HERE / "desktop" / "opencode-desktop.json"
DESKTOP_MCP = HERE / "desktop" / "desktop_mcp.py"
# The background-command server (opencode.json's `shell`), likewise run from its source.
SHELL_MCP = HERE / "shell" / "shell_mcp.py"
DESKTOP_OUT = REPO / "backend" / "src" / "jbrain" / "coder" / "opencode_desktop_tools.json"
# Any name will do as long as it is shaped like the box's: OpenCode swaps edit/write for
# apply_patch on a model id containing "gpt-" (tool/registry.ts), so a box model named
# that way would need its own recording.
RECORD_MODEL = "qwen4-35b-a3b-q8e-gufo"
# What the plan agent (the Plan toggle) must not be sent: the tools that write a file, start a
# command, or hand the work to a subagent (whose own permissions are build's) — `agent.plan` in
# opencode.json denies them, which hides them from the model.
PLAN_HIDDEN = frozenset({"edit", "write", "apply_patch", "shell_start", "shell_send", "task"})


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def canonical(schema: Any) -> str:
    return json.dumps(schema, sort_keys=True, separators=(",", ":"))


def dockerfile_pin(text: str) -> str:
    m = re.search(r"^ARG OPENCODE_VERSION=(\S+)$", text, re.M)
    if not m:
        raise SystemExit("no OPENCODE_VERSION pin in Dockerfile.coder")
    return m.group(1)


def dockerfile_env(text: str) -> dict[str, str]:
    """The image's `ENV OPENCODE_*=value` lines: the recording must see the same
    switches the sandbox runs with, since some of them change the tool set."""
    env: dict[str, str] = {}
    for m in re.finditer(r"^ENV (OPENCODE_[A-Z0-9_]+)=(\S+)$", text, re.M):
        if m.group(1) != "OPENCODE_CONFIG":
            env[m.group(1)] = m.group(2)
    return env


def tools_of(bodies: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """Every tool any completion offered, by name. One name with two schemas is a
    recording error: the route would have to accept either, so it refuses to guess."""
    tools: dict[str, Any] = {}
    keys: set[str] = set()
    for body in bodies:
        for tool in body.get("tools") or []:
            fn = tool.get("function") or {}
            keys.update(fn)
            name, params = fn.get("name"), fn.get("parameters")
            if not isinstance(name, str):
                raise SystemExit(f"a tool was sent without a name: {fn}")
            if name in tools and canonical(tools[name]) != canonical(params):
                raise SystemExit(f"tool {name} was sent with two different schemas")
            tools[name] = params
    return tools, sorted(keys)


def _pinned(opencode: Path, dockerfile: str) -> str:
    version = dockerfile_pin(dockerfile)
    got = subprocess.run(
        [str(opencode), "--version"], capture_output=True, text=True, check=True
    ).stdout.strip()
    if got != version:
        raise SystemExit(f"binary is {got}, Dockerfile.coder pins {version}")
    return version


def config_for(base: str) -> str:
    """The image's config pointed at the fake upstream, its local MCP server run from
    this checkout rather than its installed path."""
    config = json.loads(CONFIG.read_text().replace("http://gw:8080", base))
    config["mcp"]["shell"]["command"] = [sys.executable, str(SHELL_MCP)]
    return json.dumps(config)


def desktop_overlay() -> str:
    """The relay's overlay with the MCP server run from this checkout."""
    overlay = json.loads(DESKTOP_OVERLAY.read_text())
    overlay["mcp"]["desktop"]["command"] = [sys.executable, str(DESKTOP_MCP)]
    return json.dumps(overlay)


def record_desktop(opencode: Path, out: Path) -> dict[str, Any]:
    """Only what the desktop overlay adds to the plain set: the route allows these on top
    of `opencode_tools.json` for a desktop session, never for any other."""
    fake = _load("fake_upstream")
    smoke = _load("coder_smoke")
    dockerfile = DOCKERFILE.read_text()
    version = _pinned(opencode, dockerfile)
    plain, _ = tools_of(_run_once(fake, smoke, opencode, dockerfile, extras=False))
    both, _ = tools_of(
        _run_once(fake, smoke, opencode, dockerfile, extras=False, desktop=True)
    )
    changed = [n for n in plain if n not in both or canonical(both[n]) != canonical(plain[n])]
    if changed:
        raise SystemExit(f"the desktop overlay changed the plain tools: {changed}")
    added = {n: s for n, s in both.items() if n not in plain}
    if not added or any(not n.startswith("desktop_") for n in added):
        raise SystemExit(f"the desktop overlay added unexpected tools: {sorted(added)}")
    result = {
        "opencode_version": version,
        "recorded_with": {
            "model": RECORD_MODEL,
            "overlay_sha256": hashlib.sha256(DESKTOP_OVERLAY.read_bytes()).hexdigest(),
            "mcp_server_sha256": hashlib.sha256(DESKTOP_MCP.read_bytes()).hexdigest(),
        },
        "tools": dict(sorted(added.items())),
    }
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def record(opencode: Path, out: Path) -> dict[str, Any]:
    fake = _load("fake_upstream")
    smoke = _load("coder_smoke")
    dockerfile = DOCKERFILE.read_text()
    version = _pinned(opencode, dockerfile)

    plain = _run_once(fake, smoke, opencode, dockerfile, extras=False)
    # The same again in a repo with skills and an agent of its own: those land in tool
    # DESCRIPTIONS, which the route does not match, and must not change any schema.
    extras = _run_once(fake, smoke, opencode, dockerfile, extras=True)
    if tools_of(plain)[0] != tools_of(extras)[0]:
        raise SystemExit("a repo's skills or agents changed the tool schemas")
    bodies = plain + extras
    tools, fn_keys = tools_of(bodies)
    # The Plan toggle's agent must send only tools already recorded, schemas unchanged (the
    # route matches both), and none that write: `agent.plan` in opencode.json hides them.
    plan_tools = tools_of(_run_once(fake, smoke, opencode, dockerfile, False, mode="plan"))[0]
    if any(tools.get(name) != schema for name, schema in plan_tools.items()):
        raise SystemExit("the plan agent sent a tool the build agent does not")
    if PLAN_HIDDEN & plan_tools.keys():
        raise SystemExit(f"the plan agent can write: {sorted(PLAN_HIDDEN & plan_tools.keys())}")
    mcp = json.loads(MCP_TOOLS.read_text())["tools"]
    missing = [t["name"] for t in mcp if not any(n.endswith(t["name"]) for n in tools)]
    if missing:
        raise SystemExit(f"the stub MCP tools never reached the model: {missing}")
    result = {
        "opencode_version": version,
        "recorded_with": {
            "model": RECORD_MODEL,
            "mcp_tools_sha256": hashlib.sha256(MCP_TOOLS.read_bytes()).hexdigest(),
            "config_sha256": hashlib.sha256(CONFIG.read_bytes()).hexdigest(),
            "shell_mcp_sha256": hashlib.sha256(SHELL_MCP.read_bytes()).hexdigest(),
            "env": dockerfile_env(dockerfile),
            "function_keys": fn_keys,
        },
        "tools": dict(sorted(tools.items())),
    }
    out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def _run_once(
    fake: ModuleType,
    smoke: ModuleType,
    opencode: Path,
    dockerfile: str,
    extras: bool,
    desktop: bool = False,
    mode: str | None = None,
) -> list[dict[str, Any]]:
    """One ACP turn in a fresh home and repo; the completion bodies OpenCode sent."""
    with tempfile.TemporaryDirectory(prefix="coder-record-") as tmp:
        root = Path(tmp)
        log = root / "requests.jsonl"
        server = fake.serve(MCP_TOOLS, log)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        (root / "opencode.json").write_text(config_for(base))
        repo = root / "repo"
        repo.mkdir()
        if extras:
            for rel, text in (
                (".claude/skills/greet/SKILL.md", smoke.SKILL),
                (".opencode/agent/reviewer.md", smoke.AGENT),
            ):
                (repo / rel).parent.mkdir(parents=True)
                (repo / rel).write_text(text)
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        home = root / "home"
        home.mkdir()
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "OPENCODE_CONFIG": str(root / "opencode.json"),
            "CODER_MODEL": RECORD_MODEL,
            **dockerfile_env(dockerfile),
        }
        if desktop:
            env["OPENCODE_CONFIG_CONTENT"] = desktop_overlay()
        client = smoke.AcpClient(
            [str(opencode), "acp", "--cwd", str(repo)],
            repo,
            smoke.opencode_env(env),
            lambda _d, _m: None,
        )
        try:
            smoke.initialize(client)
            new = client.request("session/new", {"cwd": str(repo), "mcpServers": []})
            if mode is not None:
                client.request("session/set_mode", {"sessionId": new["sessionId"], "modeId": mode})
            res = smoke.prompt(client, new["sessionId"], "Reply with OK.")
        finally:
            client.close()
            server.shutdown()
        if (res or {}).get("stopReason") != "end_turn":
            raise SystemExit(f"turn did not end cleanly: {res}")
        return [
            entry["body"]
            for entry in map(json.loads, log.read_text().splitlines())
            if entry["path"] == "/llm/v1/chat/completions"
        ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("opencode", type=Path, help="the pinned opencode binary")
    ap.add_argument("--out", type=Path)
    ap.add_argument(
        "--desktop", action="store_true", help="record the desktop session's extra tools"
    )
    args = ap.parse_args()
    if args.desktop:
        result = record_desktop(args.opencode, args.out or DESKTOP_OUT)
    else:
        result = record(args.opencode, args.out or OUT)
    print(f"recorded {len(result['tools'])} tools: {', '.join(result['tools'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
