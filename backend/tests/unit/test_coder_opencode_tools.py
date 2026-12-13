"""The Coder route's recorded tool set matches what the sandbox image ships.

`opencode_tools.json` is what `scripts/coder-record-tools.sh` captured from the OpenCode
binary pinned in `deploy/Dockerfile.coder`, run with the image's config, its OPENCODE_*
switches and the stub MCP tools in `mcp_tools.json` (CODER_SESSIONS_PLAN §3 step 8). If
any of those inputs moves without a re-record, the allowlist would refuse every
completion (or accept a set the box never sends), so these tests fail first.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[3]
_CODER = _ROOT / "backend" / "src" / "jbrain" / "coder"
_DOCKERFILE = _ROOT / "deploy" / "Dockerfile.coder"
_CONFIG = _ROOT / "deploy" / "coder" / "opencode.json"
_RERECORD = "re-run scripts/coder-record-tools.sh and commit opencode_tools.json"


def _recorded() -> dict[str, Any]:
    return json.loads((_CODER / "opencode_tools.json").read_text())


def _canonical(schema: Any) -> str:
    return json.dumps(schema, sort_keys=True, separators=(",", ":"))


def test_recorded_version_matches_the_pin() -> None:
    pin = re.search(r"^ARG OPENCODE_VERSION=(\S+)$", _DOCKERFILE.read_text(), re.M)
    assert pin is not None
    assert _recorded()["opencode_version"] == pin.group(1), _RERECORD


def test_recorded_with_the_image_config_and_switches() -> None:
    rec = _recorded()["recorded_with"]
    assert rec["config_sha256"] == hashlib.sha256(_CONFIG.read_bytes()).hexdigest(), _RERECORD
    env = {
        m.group(1): m.group(2)
        for m in re.finditer(r"^ENV (OPENCODE_[A-Z0-9_]+)=(\S+)$", _DOCKERFILE.read_text(), re.M)
        if m.group(1) != "OPENCODE_CONFIG"
    }
    assert rec["env"] == env, _RERECORD


def test_recorded_with_the_served_mcp_tools() -> None:
    mcp = _CODER / "mcp_tools.json"
    rec = _recorded()
    assert rec["recorded_with"]["mcp_tools_sha256"] == hashlib.sha256(mcp.read_bytes()).hexdigest()
    tools = rec["tools"]
    for tool in json.loads(mcp.read_text())["tools"]:
        sent = tools.get(f"jbrain_{tool['name']}")
        assert sent is not None, tool["name"]
        assert _canonical(sent) == _canonical(tool["inputSchema"])


def test_recorded_set_is_within_the_route_caps() -> None:
    tools = _recorded()["tools"]
    assert 0 < len(tools) <= 64
    assert all(isinstance(s, dict) and s.get("type") == "object" for s in tools.values())
    assert len(_canonical(tools).encode()) <= 256 * 1024
    # The core tools a coding session cannot work without; a re-record that lost one
    # means the config or the switches broke OpenCode, not that the set changed.
    assert {"bash", "read", "edit", "write", "glob", "grep"} <= set(tools)


def test_recorded_with_the_shipped_shell_server() -> None:
    # The background-command server's tools reach the model as `shell_*` (opencode.json's
    # local MCP server `shell`); its schemas are its own, so editing it is a re-record.
    server = _ROOT / "deploy" / "coder" / "shell" / "shell_mcp.py"
    rec = _recorded()
    sha = hashlib.sha256(server.read_bytes()).hexdigest()
    assert rec["recorded_with"]["shell_mcp_sha256"] == sha, _RERECORD
    shell = {n for n in rec["tools"] if n.startswith("shell_")}
    assert shell == {f"shell_{n}" for n in ("start", "read", "send", "stop", "list")}


# --- C6b: what a desktop session adds ---------------------------------------------------------

_DESKTOP = _ROOT / "deploy" / "coder" / "desktop"
_REDESKTOP = "re-run scripts/coder-record-tools.sh and commit opencode_desktop_tools.json"


def _desktop() -> dict[str, Any]:
    return json.loads((_CODER / "opencode_desktop_tools.json").read_text())


def test_desktop_recording_matches_the_pin_the_overlay_and_the_server() -> None:
    rec = _desktop()
    assert rec["opencode_version"] == _recorded()["opencode_version"], _REDESKTOP
    with_ = rec["recorded_with"]
    overlay = (_DESKTOP / "opencode-desktop.json").read_bytes()
    server = (_DESKTOP / "desktop_mcp.py").read_bytes()
    assert with_["overlay_sha256"] == hashlib.sha256(overlay).hexdigest(), _REDESKTOP
    assert with_["mcp_server_sha256"] == hashlib.sha256(server).hexdigest(), _REDESKTOP


def test_desktop_tools_are_the_servers_own_and_within_the_caps() -> None:
    tools = _desktop()["tools"]
    assert set(tools) == {
        f"desktop_{n}" for n in ("screenshot", "click", "drag", "scroll", "type", "key")
    }
    both = {**_recorded()["tools"], **tools}
    assert len(both) <= 64 and len(_canonical(both).encode()) <= 256 * 1024
    assert all(s.get("type") == "object" for s in tools.values())
