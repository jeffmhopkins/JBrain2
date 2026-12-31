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


def test_the_routine_policy_holds() -> None:
    _node_test(SIM / "routine.test.mjs")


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


# ---- the betas for the running build (§B0 question 2), from fixture registry JSON ----


def _botapi():
    import importlib.util
    import sys

    if str(MC) not in sys.path:
        sys.path.insert(0, str(MC))
    if "botapi" in sys.modules:
        return sys.modules["botapi"]
    spec = importlib.util.spec_from_file_location("botapi", MC / "botapi.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["botapi"] = module
    spec.loader.exec_module(module)
    return module


SERVER_VERSIONS = [
    "2.0.0",
    "2.11.0-beta.1.26.52-stable",
    "2.12.0-beta.1.26.60-stable",
    "2.13.0-beta.1.26.71-stable",
    "2.12.5-beta.1.26.71-stable",
    "2.14.0-beta.1.26.80-preview.20",
    "2.15.0-beta.1.27.0-stable",
]
GAMETEST_VERSIONS = [
    "1.0.0-beta.1.26.52-stable",
    "1.0.0-beta.1.26.71-stable",
    "1.0.0-beta.1.27.0-stable",
]


def _registry(calls: list[str] | None = None, fail: str = ""):
    def fetch(url: str, timeout: float) -> bytes:
        assert timeout <= 30
        if calls is not None:
            calls.append(url)
        if fail and url.endswith(fail):
            raise OSError("registry down")
        listed = GAMETEST_VERSIONS if url.endswith("gametest") else SERVER_VERSIONS
        doc = {"name": "x", "versions": {v: {} for v in listed}}
        return json.dumps(doc).encode()

    return fetch


def test_a_builds_betas_are_its_own_or_the_nearest_lower_patch() -> None:
    botapi = _botapi()
    assert botapi.build_of("1.26.71.1") == (1, 26, 71)
    assert botapi.build_of("") is None
    assert botapi.pick(SERVER_VERSIONS, (1, 26, 71)) == ("2.13.0-beta", True)
    # A hotfix build borrows its own line's betas, and says so.
    assert botapi.pick(SERVER_VERSIONS, (1, 26, 75)) == ("2.13.0-beta", False)
    assert botapi.pick(SERVER_VERSIONS, (1, 26, 59)) == ("2.11.0-beta", False)
    assert botapi.pick(SERVER_VERSIONS, (1, 26, 40)) is None  # nothing that old
    assert botapi.pick(SERVER_VERSIONS, (1, 28, 0)) is None  # another minor
    assert botapi.pick(["2.14.0-beta.1.26.80-preview.20"], (1, 26, 80)) is None


def test_a_new_release_line_never_borrows_the_last_ones_betas() -> None:
    """1.26.80 with only 1.26.71's betas listed: a new line ships new modules, so the
    lookup is unverified and the shipped pins stay, rather than a guess."""
    botapi = _botapi()
    only_71 = [
        "2.13.0-beta.1.26.71-stable",
        "1.0.0-beta.1.26.71-stable",
    ]
    assert botapi.pick(only_71, (1, 26, 80)) is None

    def fetch(url: str, _timeout: float) -> bytes:
        return json.dumps({"versions": {v: {} for v in only_71}}).encode()

    got = botapi.Resolver(fetch=fetch).resolve("1.26.80.2")
    assert got["state"] == "unverified" and "no beta" in got["why"]


def test_a_borrowed_answer_is_a_fallback_and_asked_again_soon() -> None:
    botapi = _botapi()
    calls: list[str] = []
    now = [0.0]
    r = botapi.Resolver(fetch=_registry(calls), clock=lambda: now[0])
    got = r.resolve("1.26.75.1")
    assert got["state"] == "fallback"
    assert got["versions"]["@minecraft/server"] == "2.13.0-beta"
    now[0] += botapi.FAIL_TTL_S + 1
    r.resolve("1.26.75.1")
    assert len(calls) == 4


def test_the_whole_lookup_shares_one_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    botapi = _botapi()
    clock = [100.0]
    monkeypatch.setattr(botapi.time, "monotonic", lambda: clock[0])
    timeouts: list[float] = []

    def slow(url: str, timeout: float) -> bytes:
        timeouts.append(timeout)
        clock[0] += 9.0
        return _registry()(url, timeout)

    assert botapi.Resolver(fetch=slow).resolve("1.26.71.1")["state"] == "ok"
    assert timeouts == [botapi.DEADLINE_S, botapi.DEADLINE_S - 9.0]
    timeouts.clear()

    def stalled(url: str, timeout: float) -> bytes:
        timeouts.append(timeout)
        clock[0] += botapi.DEADLINE_S
        return _registry()(url, timeout)

    got = botapi.Resolver(fetch=stalled).resolve("1.26.71.1")
    assert got["state"] == "unverified" and "out of time" in got["why"]
    assert len(timeouts) == 1


def test_the_resolver_asks_npm_once_and_caches_the_answer() -> None:
    botapi = _botapi()
    calls: list[str] = []
    now = [1000.0]
    r = botapi.Resolver(fetch=_registry(calls), clock=lambda: now[0])
    got = r.resolve("1.26.71.1")
    assert got == {
        "state": "ok",
        "bds": "1.26.71.1",
        "versions": {
            "@minecraft/server": "2.13.0-beta",
            "@minecraft/server-gametest": "1.0.0-beta",
        },
    }
    assert calls == [
        "https://registry.npmjs.org/@minecraft%2Fserver",
        "https://registry.npmjs.org/@minecraft%2Fserver-gametest",
    ]
    assert r.resolve("1.26.71.1") == got and len(calls) == 2
    now[0] += botapi.OK_TTL_S + 1
    r.resolve("1.26.71.1")
    assert len(calls) == 4


def test_no_answer_is_unverified_and_retried_later() -> None:
    botapi = _botapi()
    calls: list[str] = []
    now = [0.0]
    r = botapi.Resolver(fetch=_registry(calls, fail="gametest"), clock=lambda: now[0])
    got = r.resolve("1.26.71.1")
    assert got["state"] == "unverified" and "server-gametest" in got["why"]
    r.resolve("1.26.71.1")
    assert len(calls) == 2  # the failure is cached too, not retried on every start
    now[0] += botapi.FAIL_TTL_S + 1
    r.resolve("1.26.71.1")
    assert len(calls) == 4
    assert botapi.Resolver(fetch=_registry()).resolve("1.25.0.1")["state"] == (
        "unverified"
    )
    assert botapi.Resolver(fetch=_registry()).resolve("")["state"] == "unverified"


def test_the_pin_is_written_into_a_copy_never_the_shipped_manifest(
    tmp_path: Path,
) -> None:
    botapi = _botapi()
    copy = tmp_path / "manifest.json"
    shutil.copy(PACK / "manifest.json", copy)
    botapi.apply(copy, {"@minecraft/server": "2.12.5-beta"})
    assert botapi.shipped(copy)["@minecraft/server"] == "2.12.5-beta"
    assert botapi.shipped(copy)["@minecraft/server-gametest"] == "1.0.0-beta"
    assert botapi.shipped(PACK / "manifest.json")["@minecraft/server"] == "2.13.0-beta"
