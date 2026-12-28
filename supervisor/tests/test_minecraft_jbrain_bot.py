"""The bot's pack, `deploy/minecraft/jbrain-bot` (docs/plans/MINECRAFT_BOT_PLAN.md §B0):
its manifest, its image copy, and its script run under node against the fake
@minecraft/server and a fake @minecraft/server-gametest, as the jbrain pack's are. The
wrapper's side (which world gets it) is in test_minecraft_sidecar.py."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

MC = Path(__file__).resolve().parents[2] / "deploy" / "minecraft"
PACK = MC / "jbrain-bot"
SIM = MC / "jbrain-sim"


def _json(path: Path) -> dict:
    return json.loads(path.read_text())


def test_the_bot_pack_is_its_own_pack_on_the_beta_modules() -> None:
    manifest = _json(PACK / "manifest.json")
    deps = {d["module_name"]: d["version"] for d in manifest["dependencies"]}
    # Which beta versions BDS 1.26.x takes is B0's on-box question 2; these are the
    # guess it confirms. Both must be betas: SimulatedPlayer is beta-only.
    assert set(deps) == {"@minecraft/server", "@minecraft/server-gametest"}
    assert all(re.fullmatch(r"\d+\.\d+\.\d+-beta", v) for v in deps.values())
    assert deps["@minecraft/server-gametest"] == "1.0.0-beta"
    [script] = manifest["modules"]
    assert script["type"] == "script" and script["entry"] == "scripts/bot.js"
    # Its own ids: sharing one with the stable pack would let a broken beta take the
    # jbrain pack down with it.
    stable = _json(MC / "jbrain-pack" / "manifest.json")
    ours = {manifest["header"]["uuid"], script["uuid"]}
    theirs = {stable["header"]["uuid"], *(m["uuid"] for m in stable["modules"])}
    assert len(ours) == 2 and not ours & theirs
    # And the stable pack never leans on the bot's betas.
    for dep in stable["dependencies"]:
        assert "gametest" not in dep.get("module_name", "")


def test_the_image_carries_the_pack_beside_the_others() -> None:
    dockerfile = (MC.parent / "Dockerfile.minecraft").read_text()
    assert "COPY deploy/minecraft/jbrain-bot ./jbrain-bot" in dockerfile


def test_the_pack_logs_only_through_emit() -> None:
    """Every console line is JSON.stringify'd, so player or model text can't forge a
    line (§2's security rules)."""
    for script in (PACK / "scripts").glob("*.js"):
        text = script.read_text()
        logs = re.findall(r"console\.log\(([^;]*)\);", text)
        if script.name == "bot.js":
            assert logs == ["`[jbrain] ${JSON.stringify(ev)}`"]
        else:
            assert logs == []


def _node_test(path: Path, cwd: Path | None = None) -> None:
    if shutil.which("node") is None:
        pytest.fail("node is needed to run the bot pack's script (dev-setup has it)")
    result = subprocess.run(
        ["node", "--test", str(path)], cwd=cwd, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]


def test_the_bot_rules_hold() -> None:
    _node_test(SIM / "bot_rules.test.mjs")


def test_the_bot_script_spawns_walks_and_observes(tmp_path: Path) -> None:
    root = tmp_path / "run"
    shutil.copytree(PACK, root / "bot")
    for module, source in (
        ("server", "fake_server.mjs"),
        ("server-gametest", "fake_server_gametest.mjs"),
    ):
        fake = root / "node_modules" / "@minecraft" / module
        fake.mkdir(parents=True)
        shutil.copy(SIM / source, fake / "index.mjs")
        (fake / "package.json").write_text(
            json.dumps(
                {
                    "name": f"@minecraft/{module}",
                    "type": "module",
                    "exports": "./index.mjs",
                }
            )
        )
    shutil.copy(SIM / "bot.test.mjs", root / "bot.test.mjs")
    _node_test(root / "bot.test.mjs", cwd=root)
