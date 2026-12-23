"""The `deploy/jcontrol` sidecar, loaded by path like `cast`.

What is pinned: the binary it runs is the newest release's headless build, and only once
its SHA-256 matches; one `jcontrol mcp --remote` process per PC, spoken to over real
stdio pipes, whose MCP handshake is what makes it ask to pair; only the tools that look
pass, here as well as in the api; and every control route fails closed without a token.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str, filename: str):
    folder = str(DEPLOY / "jcontrol")
    if folder not in sys.path:
        sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location(name, DEPLOY / f"jcontrol/{filename}")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# Bare names: server.py imports `agents` and `release`; these must be the same modules.
release = _load("release", "release.py")
agents = _load("agents", "agents.py")
server = _load("jcontrol_server", "server.py")

# A stand-in for `jcontrol mcp --remote <pc> --name JBrain`: MCP on stdio, and the steps
# of its ask to pair on stderr in JControl's words. A PC called "Silent" never answers.
FAKE = r"""
import json, sys
pc = sys.argv[sys.argv.index("--remote") + 1]
def say(line):
    sys.stderr.write("jcontrol mcp: " + line + "\n"); sys.stderr.flush()
for raw in sys.stdin:
    msg = json.loads(raw)
    method = msg.get("method")
    if method == "initialize":
        info = {"serverInfo": {"name": "jcontrol"}}
        out = {"jsonrpc": "2.0", "id": msg["id"], "result": info}
    elif method == "notifications/initialized":
        say('asking ' + pc + ' to pair "JBrain"...')
        say('"JBrain" (fingerprint AB12, squares red) is paired with ' + pc + '.')
        continue
    elif method == "tools/call" and pc == "Silent":
        continue
    elif method == "tools/call" and pc == "Dies":
        sys.exit(3)
    elif method == "tools/call" and msg["params"]["name"] == "boom":
        err = {"message": "no such tool"}
        out = {"jsonrpc": "2.0", "id": msg["id"], "error": err}
    elif method == "tools/call":
        out = {"jsonrpc": "2.0", "id": msg["id"], "result": {"content": [
            {"type": "text", "text": json.dumps(msg["params"])}]}}
    else:
        continue
    sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()
"""


@pytest.fixture
def fake_binary(tmp_path: Path) -> Path:
    script = tmp_path / "fake_jcontrol.py"
    script.write_text(FAKE)
    return script


def _spawn(argv: list[str], env: dict[str, str]) -> Any:
    assert env["JCONTROL_KEY_DIR"].endswith("/keys")
    return agents.Child([sys.executable, *argv], env)


def _wait(predicate, timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


@pytest.fixture
def pool(tmp_path: Path, fake_binary: Path):
    pool = agents.Agents(tmp_path / "data", lambda: fake_binary, spawn=_spawn)
    yield pool
    for pc in pool.targets():
        pool.forget(pc)


# --- release.py -----------------------------------------------------------------------


def _release(version: str, *, draft: bool = False, sha: bool = True) -> dict[str, Any]:
    name = f"jcontrol-headless-{version}-x86_64-linux"
    assets = [{"name": name, "browser_download_url": f"https://gh/{name}"}]
    if sha:
        assets.append(
            {
                "name": f"{name}.sha256",
                "browser_download_url": f"https://gh/{name}.sha256",
            }
        )
    assets.append(
        {
            "name": f"JControl-{version}-setup.exe",
            "browser_download_url": "https://gh/x",
        }
    )
    return {"tag_name": f"v{version}", "draft": draft, "assets": assets}


def test_the_newest_release_with_the_headless_build_wins() -> None:
    picked = release.newest(
        [
            _release("0.1.5"),
            _release("0.1.10"),
            _release("0.2.0", draft=True),
            _release("0.1.11", sha=False),
            _release("0.1.10-rc.1"),
            {"draft": False, "assets": [{"name": "jcontrol_0.3.0-1_amd64.deb"}]},
        ]
    )
    assert picked is not None and picked.version == "0.1.10"
    assert release.newest([]) is None


def test_a_sha_file_must_hold_a_sha() -> None:
    digest = "a" * 64
    assert release.expected_sha(f"{digest.upper()}  jcontrol-headless\n") == digest
    for bad in ("", "nothex  x", "abc"):
        with pytest.raises(release.ReleaseError):
            release.expected_sha(bad)


def _getter(
    body: bytes, *, sha: str | None = None, listing: list[dict[str, Any]] | None = None
):
    got: list[str] = []
    name = "jcontrol-headless-0.1.5-x86_64-linux"

    def get(url: str, limit: int) -> bytes:
        got.append(url)
        if url == release.RELEASES_URL:
            return json.dumps(
                listing if listing is not None else [_release("0.1.5")]
            ).encode()
        if url.endswith(".sha256"):
            return f"{sha or hashlib.sha256(body).hexdigest()}  {name}\n".encode()
        return body

    return get, got


def test_install_keeps_the_binary_only_when_its_sha_matches(tmp_path: Path) -> None:
    get, got = _getter(b"\x7fELF binary")
    kept = release.install(tmp_path, get)
    assert kept.version == "0.1.5" and kept.path.read_bytes() == b"\x7fELF binary"
    assert kept.path.stat().st_mode & 0o111
    assert release.installed(tmp_path) == kept
    # Kept already: nothing is downloaded again.
    get2, got2 = _getter(b"other")
    assert release.install(tmp_path, get2) == kept
    assert got2 == [release.RELEASES_URL]
    assert len(got) == 3


def test_a_download_that_does_not_match_is_never_kept(tmp_path: Path) -> None:
    get, _ = _getter(b"tampered", sha="0" * 64)
    with pytest.raises(release.ReleaseError, match="didn't match its SHA-256"):
        release.install(tmp_path, get)
    assert release.installed(tmp_path) is None
    assert not list(tmp_path.rglob("*.part"))


def test_no_release_with_the_build_says_so(tmp_path: Path) -> None:
    get, _ = _getter(b"", listing=[_release("0.1.4", sha=False)])
    with pytest.raises(
        release.ReleaseError, match=r"no .* release has the headless build"
    ):
        release.install(tmp_path, get)


def test_installed_picks_the_newest_kept_version(tmp_path: Path) -> None:
    for version in ("0.1.5", "0.1.12", "junk"):
        (tmp_path / version).mkdir()
        (tmp_path / version / "jcontrol").write_bytes(b"x")
    kept = release.installed(tmp_path)
    assert kept is not None and kept.version == "0.1.12"
    assert release.installed(tmp_path / "missing") is None


# --- agents.py ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "ok"),
    [
        ("Desk PC", "Desk PC"),
        ("  Office  ", "Office"),
        ("", None),
        ("--list", None),
        ("x" * 64, None),
        ("tab\there", None),
        (7, None),
    ],
)
def test_a_pc_name_must_be_safe_on_a_command_line(name: Any, ok: str | None) -> None:
    assert agents.valid_pc(name) == ok


@pytest.mark.parametrize(
    ("lines", "state"),
    [
        (['"JBrain" (fingerprint X) is paired with Desk PC.'], "paired"),
        (["asked Desk PC to pair. Approve it in JControl's prompt there"], "waiting"),
        (['pairing "JBrain" (fingerprint X) was declined on Desk PC.'], "declined"),
        (["couldn't ask Desk PC to pair: no PC named"], "failed"),
        (["Desk PC runs protocol 4 and this machine 5: update this machine"], "failed"),
        (["something else"], "unknown"),
        (
            ["Approve it in JControl's prompt", '"JBrain" is paired with Desk PC.'],
            "paired",
        ),
    ],
)
def test_where_a_pairing_stands_is_read_from_the_newest_line(
    lines: list[str], state: str
) -> None:
    assert agents.pairing_of(lines) == state


def test_pairing_starts_the_agent_whose_handshake_asks_the_pc(pool) -> None:
    state = pool.pair("Desk PC")
    assert state["running"] and pool.targets() == ["Desk PC"]
    assert (pool.key_dir.stat().st_mode & 0o777) == 0o700
    _wait(lambda: pool.state()[0]["pairing"] == "paired")
    lines = [e["line"] for e in pool.state()[0]["log"]]
    assert lines[0] == 'asking Desk PC to pair "JBrain"...'


def test_a_call_goes_over_stdio_and_only_an_allowed_tool_passes(pool) -> None:
    pool.pair("Desk PC")
    result = pool.call("Desk PC", "screenshot", {"pc": "Desk PC", "monitor": 0})
    assert json.loads(result["content"][0]["text"]) == {
        "name": "screenshot",
        "arguments": {"pc": "Desk PC", "monitor": 0},
    }
    with pytest.raises(agents.AgentError, match="isn't allowed"):
        pool.call("Desk PC", "send_file", {"pc": "Desk PC", "path": "/etc/passwd"})
    with pytest.raises(agents.AgentError, match="never pressed"):
        pool.call("Desk PC", "key_press", {"pc": "Desk PC", "keys": "CTRL+ALT+DEL"})
    with pytest.raises(agents.AgentError, match="doesn't serve a PC named"):
        pool.call("Laptop", "list_pcs", {})


def test_a_json_rpc_error_and_a_silent_agent_are_errors(pool, monkeypatch) -> None:
    pool.allowed = frozenset({"boom", "list_pcs"})
    pool.pair("Desk PC")
    with pytest.raises(agents.AgentError, match="no such tool"):
        pool.call("Desk PC", "boom", {})
    monkeypatch.setattr(agents, "CALL_TIMEOUT_S", 0.3)
    pool.pair("Silent")
    with pytest.raises(agents.AgentError, match="didn't answer tools/call in time"):
        pool.call("Silent", "list_pcs", {})


def test_pairing_again_restarts_and_forget_stops(pool) -> None:
    pool.pair("Desk PC")
    first = pool._agents["Desk PC"]
    pool.pair("Desk PC")
    _wait(lambda: not first.running)
    assert pool.targets() == ["Desk PC"]
    assert pool.forget("Desk PC") is True
    assert pool.targets() == [] and pool.state() == []
    assert pool.forget("Desk PC") is False


def test_forget_drops_jcontrols_own_record_of_the_pc(pool) -> None:
    # Kept, a stale pin is all a fresh pairing looks at: the PC's offer goes unseen.
    pool.pair("Desk PC")
    pin = agents.pin_file(pool.key_dir, "Desk PC")
    pin.parent.mkdir(parents=True, exist_ok=True)
    pin.write_text("jcontrol-pinned-pc-v1\n")
    other = agents.pin_file(pool.key_dir, "Laptop")
    other.write_text("jcontrol-pinned-pc-v1\n")
    assert pool.forget("Desk PC") is True
    assert not pin.exists() and other.exists()


def test_the_pin_file_is_named_as_jcontrol_names_it(tmp_path: Path) -> None:
    # keys.rs file_for: non-alphanumerics to "-", then 4 bytes of sha256.
    import hashlib

    want = hashlib.sha256(b"pinned-pc:desk pc").hexdigest()[:8]
    assert agents.pin_file(tmp_path, " Desk PC ") == (
        tmp_path / f"pinned-pc-desk-pc.{want}.key"
    )


def test_a_stopped_agent_refuses_and_resume_starts_it_again(pool) -> None:
    pool.pair("Desk PC")
    agent = pool._agents["Desk PC"]
    agent.stop()
    _wait(lambda: not agent.running)
    with pytest.raises(agents.AgentError, match="isn't running"):
        pool.call("Desk PC", "list_pcs", {})
    # The stop is noted after `running` drops, so the log can still be empty.
    _wait(lambda: bool(agent.log) and "stopped" in agent.log[-1][1])
    pool.resume()
    assert pool._agents["Desk PC"].running
    pool.restart_all()
    assert pool._agents["Desk PC"] is not agent and pool._agents["Desk PC"].running


def test_saved_pcs_are_listed_before_their_agents_run(
    tmp_path: Path, fake_binary: Path
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "targets.json").write_text(json.dumps(["Desk PC", "", 3, "--x"]))
    pool = agents.Agents(data, lambda: None, spawn=_spawn)
    assert pool.state() == [
        {
            "pc": "Desk PC",
            "running": False,
            "exit_code": None,
            "pairing": "unknown",
            "log": [],
        }
    ]
    pool.resume()
    with pytest.raises(agents.AgentError, match="isn't installed yet"):
        pool.pair("Desk PC")
    (data / "targets.json").write_text("not json")
    assert pool.targets() == []


def test_a_handshake_that_fails_is_logged_not_raised(
    tmp_path: Path, monkeypatch
) -> None:
    script = tmp_path / "mute.py"
    script.write_text("import sys\nfor _ in sys.stdin: pass\n")
    monkeypatch.setattr(agents, "INIT_TIMEOUT_S", 0.2)
    pool = agents.Agents(tmp_path / "data", lambda: script, spawn=_spawn)
    state = pool.pair("Desk PC")
    assert "couldn't start the MCP session" in state["log"][-1]["line"]
    pool.forget("Desk PC")


def test_the_list_is_parsed_from_jcontrols_lines() -> None:
    text = (
        "Desk PC\tfingerprint AB12 CD34, squares red, blue, green, gold"
        "\t192.168.1.9:47000 [fe80::1]:47000\n"
        "garbage line\n"
    )
    assert agents.parse_list(text) == [
        {
            "name": "Desk PC",
            "fingerprint": "AB12 CD34",
            "squares": ["red", "blue", "green", "gold"],
            "addresses": ["192.168.1.9:47000", "[fe80::1]:47000"],
        }
    ]


def test_discover_runs_the_list_and_keeps_its_words(tmp_path: Path) -> None:
    script = tmp_path / "list.sh"
    script.write_text(
        "#!/bin/sh\necho 'Desk PC\tfingerprint AB12, squares red\t10.0.0.2:47000' >&2\n"
    )
    script.chmod(0o755)
    found = agents.discover(script, tmp_path / "keys")
    assert found["pcs"][0]["name"] == "Desk PC" and "Desk PC" in found["said"]


# --- server.py ------------------------------------------------------------------------

TOKEN = b"t0ken"
AUTH = "Bearer t0ken"


class FakeBinary:
    def __init__(self, path: Path | None) -> None:
        self._path = path
        self.error = None if path else "no release has the headless build yet"
        self.refreshed = 0

    def path(self) -> Path | None:
        return self._path

    def refresh(self) -> None:
        self.refreshed += 1

    def state(self) -> dict[str, Any]:
        return {"version": "0.1.5" if self._path else None, "error": self.error}


def _route(
    method: str,
    path: str,
    body: Any = None,
    *,
    auth: str = AUTH,
    pool=None,
    binary=None,
):
    raw = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
    code, out = server.route(
        method,
        path,
        auth,
        raw,
        pool,
        binary or FakeBinary(Path("/bin/true")),
        token=lambda: TOKEN,
        discover=lambda exe, keys: {"pcs": [], "said": f"listened with {exe.name}"},
    )
    return code, json.loads(out)


def test_health_is_open_and_everything_else_needs_the_token(pool) -> None:
    assert _route("GET", "/healthz", auth="")[0] == 200
    for method, path in [
        ("GET", "/state"),
        ("POST", "/pair"),
        ("POST", "/call"),
        ("POST", "/discover"),
        ("POST", "/update"),
        ("POST", "/forget"),
    ]:
        assert _route(method, path, auth="Bearer wrong", pool=pool)[0] == 401, path
        assert _route(method, path, auth="", pool=pool)[0] == 401, path
    code, _ = server.route(
        "GET", "/state", AUTH, b"", pool, FakeBinary(None), token=lambda: None
    )
    assert code == 401


def test_state_pair_call_and_forget_over_the_routes(pool) -> None:
    code, state = _route("POST", "/pair", {"pc": "Desk PC"}, pool=pool)
    assert code == 200 and state["pc"] == "Desk PC"
    code, out = _route("GET", "/state", pool=pool)
    assert out["binary"]["version"] == "0.1.5" and out["pcs"][0]["pc"] == "Desk PC"
    code, out = _route(
        "POST",
        "/call",
        {"pc": "Desk PC", "tool": "list_monitors", "arguments": {"pc": "Desk PC"}},
        pool=pool,
    )
    assert code == 200 and "list_monitors" in out["content"][0]["text"]
    assert (
        _route("POST", "/call", {"pc": "Desk PC", "tool": "send_file"}, pool=pool)[0]
        == 403
    )
    assert (
        _route("POST", "/call", {"pc": "Laptop", "tool": "list_pcs"}, pool=pool)[0]
        == 409
    )
    assert _route("POST", "/forget", {"pc": "Desk PC"}, pool=pool) == (
        200,
        {"pc": "Desk PC", "forgot": True},
    )


@pytest.mark.parametrize(
    ("path", "body", "code"),
    [
        ("/pair", {"pc": ""}, 400),
        ("/pair", {"pc": "--list"}, 400),
        ("/call", {"pc": "Desk PC", "tool": 3}, 400),
        ("/call", {"pc": "Desk PC", "tool": "list_pcs", "arguments": []}, 400),
        ("/pair", b"not json", 400),
        ("/pair", b"[1]", 400),
        ("/nowhere", {}, 404),
    ],
)
def test_bad_requests_are_refused(pool, path: str, body: Any, code: int) -> None:
    assert _route("POST", path, body, pool=pool)[0] == code
    assert _route("GET", "/pair", pool=pool)[0] == 404


def test_without_the_binary_pair_call_and_discover_say_why(pool) -> None:
    missing = FakeBinary(None)
    for path in ("/pair", "/call", "/discover"):
        code, out = _route(
            "POST",
            path,
            {"pc": "Desk PC", "tool": "list_pcs"},
            pool=pool,
            binary=missing,
        )
        assert code == 503 and "headless build" in out["error"], path
    # Forgetting needs no binary.
    assert (
        _route("POST", "/forget", {"pc": "Desk PC"}, pool=pool, binary=missing)[0]
        == 200
    )


def test_discover_and_update(pool) -> None:
    binary = FakeBinary(Path("/opt/jcontrol"))
    assert (
        _route("POST", "/discover", pool=pool, binary=binary)[1]["said"]
        == "listened with jcontrol"
    )
    assert _route("POST", "/update", pool=pool, binary=binary)[0] == 200
    assert binary.refreshed == 1


def test_the_binary_follows_new_releases_and_keeps_the_last_error(
    tmp_path: Path,
) -> None:
    versions = iter(["0.1.5", "0.1.5", "0.1.6"])
    news: list[int] = []

    def install(root: Path):
        version = next(versions, None)
        if version is None:
            raise release.ReleaseError("GitHub is down")
        return release.Installed(version, root / version / "jcontrol")

    binary = server.Binary(tmp_path, install=install, on_new=lambda: news.append(1))
    assert binary.path() is None
    binary.refresh()
    binary.refresh()
    assert binary.state()["version"] == "0.1.5" and news == [1]
    binary.refresh()
    assert binary.state()["version"] == "0.1.6" and news == [1, 1]
    binary.refresh()
    assert binary.state() == {
        "version": "0.1.6",
        "error": "GitHub is down",
        "checked_at": binary.checked_at,
    }


def test_the_control_port_binds_the_bridge_never_every_address(monkeypatch) -> None:
    monkeypatch.setenv("JCONTROL_BIND", "172.17.0.1")
    assert server.bridge_address() == "172.17.0.1"
    monkeypatch.delenv("JCONTROL_BIND")
    assert server.bridge_address("no-such-if0") is None
    assert server.read_token("/nonexistent/jcontrol.token") is None


# --- review fixes ---------------------------------------------------------------------


def test_prerelease_numbers_compare_as_numbers() -> None:
    # alpha.10 after alpha.9, or the box sticks on .9 while the PCs move on.
    picked = release.newest([_release("0.2.0-alpha.9"), _release("0.2.0-alpha.10")])
    assert picked is not None and picked.version == "0.2.0-alpha.10"
    assert release._version_key("0.2.0") > release._version_key("0.2.0-alpha.10")
    assert release._version_key("0.2.0-alpha.2") < release._version_key("0.2.0-beta.1")


def test_a_paired_agent_stays_paired_after_its_log_scrolls(pool) -> None:
    pool.pair("Desk PC")
    agent = pool._agents["Desk PC"]
    _wait(lambda: agent.pairing == "paired")
    for i in range(agents.LOG_LINES + 5):
        agent._note(f"link {i} opened")
    assert agent.state()["pairing"] == "paired"


def test_a_binary_that_cannot_start_is_an_error_not_a_crash(tmp_path: Path) -> None:
    def broken(argv: list[str], env: dict[str, str]) -> Any:
        raise OSError(8, "Exec format error")

    pool = agents.Agents(tmp_path / "data", lambda: tmp_path / "jcontrol", spawn=broken)
    with pytest.raises(agents.AgentError, match="Exec format error"):
        pool.pair("Desk PC")
    pool._save(["Desk PC"])
    pool.resume()
    pool.restart_all()


def test_a_process_that_dies_says_so_rather_than_timing_out(pool) -> None:
    pool.pair("Dies")
    with pytest.raises(agents.AgentError, match="stopped"):
        pool.call("Dies", "list_pcs", {})


def test_only_eight_pcs_are_served(pool, monkeypatch) -> None:
    monkeypatch.setattr(agents, "MAX_PCS", 2)
    pool.pair("A")
    pool.pair("B")
    with pytest.raises(agents.AgentError, match="already serves 2"):
        pool.pair("C")
    pool.pair("A")  # pairing one already served again is not a new one


def test_a_malformed_targets_file_reads_as_none(tmp_path: Path) -> None:
    pool = agents.Agents(tmp_path, lambda: None)
    for junk in ("null", "3", '{"a": 1}'):
        (tmp_path / "targets.json").write_text(junk)
        assert pool.targets() == []


def test_state_answers_while_a_pair_is_starting(
    tmp_path: Path, fake_binary: Path
) -> None:
    import threading

    gate = threading.Event()

    def slow(argv: list[str], env: dict[str, str]) -> Any:
        gate.wait(5)
        return _spawn(argv, env)

    pool = agents.Agents(tmp_path / "data", lambda: fake_binary, spawn=slow)
    worker = threading.Thread(target=pool.pair, args=("Desk PC",))
    worker.start()
    time.sleep(0.1)
    started = time.monotonic()
    pool.state()
    assert time.monotonic() - started < 1.0
    gate.set()
    worker.join(10)
    pool.forget("Desk PC")


def test_discover_that_cannot_run_is_a_503(pool) -> None:
    def broken(exe: Path, keys: Path) -> dict[str, Any]:
        raise agents.AgentError("couldn't list the PCs offering to pair: boom")

    code, out = server.route(
        "POST",
        "/discover",
        AUTH,
        b"{}",
        pool,
        FakeBinary(Path("/bin/true")),
        token=lambda: TOKEN,
        discover=broken,
    )
    assert code == 503 and "boom" in json.loads(out)["error"]


@pytest.mark.parametrize(
    ("header", "length"),
    [(None, 0), ("12", 12), ("-1", None), ("junk", None), ("99999999", None)],
)
def test_a_body_length_must_be_a_small_non_negative_number(
    header: str | None, length: int | None
) -> None:
    assert server.body_length(header) == length


def test_only_docker_bridge_peers_are_served(tmp_path: Path) -> None:
    table = tmp_path / "route"
    table.write_text(
        "Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
        "eth0\t0001A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"  # 192.168.1.0/24, the LAN
        "docker0\t000011AC\t00000000\t0001\t0\t0\t0\t0000FFFF\n"  # 172.17.0.0/16
        "br-lan\t0001A8C0\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"  # a host bridge
        "br-1a2b3c4d5e6f\t0000E60A\t00000000\t0001\t0\t0\t0\t00FFFFFF\n"  # 10.230/24
    )
    nets = server.bridge_networks(str(table))
    assert [str(n) for n in nets] == ["172.17.0.0/16", "10.230.0.0/24"]
    assert server.peer_allowed("172.17.0.5", lambda: nets)
    assert server.peer_allowed("10.230.0.3", lambda: nets)
    assert server.peer_allowed("127.0.0.1", lambda: nets)
    assert not server.peer_allowed("192.168.1.20", lambda: nets)
    assert not server.peer_allowed("not an ip", lambda: nets)
    assert server.bridge_networks(str(tmp_path / "missing")) == []


def test_the_box_itself_is_served_even_with_no_bridge_route() -> None:
    # The healthcheck shares the host's network and arrives from the address it
    # dialed; a docker0 with nothing attached must not leave it refused (and the
    # container unhealthy).
    assert server.peer_allowed("172.17.0.1", lambda: [], own="172.17.0.1")
    assert not server.peer_allowed("172.17.0.2", lambda: [], own="172.17.0.1")
    assert not server.peer_allowed("192.168.1.20", lambda: [], own="172.17.0.1")


def test_health_answers_any_peer_and_the_filter_guards_the_rest() -> None:
    # On the box Docker's probe arrived from a source the filter refused (403 in the
    # health log) while the api's calls worked: /healthz must not depend on the filter.
    tok = lambda: TOKEN  # noqa: E731
    assert server.gate("GET", "/healthz", "10.9.9.9", False, "", tok) == (
        200,
        b'{"ok": true}',
    )
    code, raw = server.gate("GET", "/state", "10.9.9.9", False, AUTH, tok)
    assert code == 403 and b"10.9.9.9" in raw
    assert server.gate("POST", "/healthz", "10.9.9.9", False, AUTH, tok)[0] == 403
    assert server.gate("GET", "/state", "172.17.0.2", True, "", tok)[0] == 401
    assert server.gate("GET", "/state", "172.17.0.2", True, AUTH, tok) is None


# health.py imports `server` by its bare name, which another sidecar's suite may hold.
sys.modules["server"] = server
health = _load("jcontrol_health", "health.py")


def test_the_healthcheck_passes_against_a_live_server(monkeypatch) -> None:
    import http.server
    import threading

    class Ok(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            self.send_response(200 if self.path == "/healthz" else 404)
            self.end_headers()

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("JCONTROL_BIND", "127.0.0.1")
    monkeypatch.setenv("JCONTROL_PORT", str(httpd.server_address[1]))
    # A proxy in the environment is never asked: the probe is a local call.
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    try:
        assert health.main() == 0
    finally:
        httpd.shutdown()


def test_the_healthcheck_says_why_it_failed(monkeypatch, capsys) -> None:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("JCONTROL_BIND", "127.0.0.1")
    monkeypatch.setenv("JCONTROL_PORT", str(port))
    assert health.main() == 1
    assert f"127.0.0.1:{port}/healthz" in capsys.readouterr().out


def test_the_healthcheck_prints_a_refusal_body(monkeypatch, capsys) -> None:
    import http.server
    import threading

    class No(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            raw = b'{"error": "not from a docker bridge: 10.9.9.9"}'
            self.send_response(403)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), No)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("JCONTROL_BIND", "127.0.0.1")
    monkeypatch.setenv("JCONTROL_PORT", str(httpd.server_address[1]))
    try:
        assert health.main() == 1
    finally:
        httpd.shutdown()
    assert "answered 403" in (out := capsys.readouterr().out) and "10.9.9.9" in out


def test_a_release_check_that_raises_never_ends_the_checks(
    tmp_path: Path, monkeypatch
) -> None:
    calls: list[int] = []

    class Boom:
        def refresh(self) -> None:
            calls.append(1)
            if len(calls) >= 2:
                raise SystemExit  # ends the loop for the test
            raise RuntimeError("restart failed")

    monkeypatch.setattr(server.time, "sleep", lambda _s: None)
    with pytest.raises(SystemExit):
        server.keep_current(Boom())  # type: ignore[arg-type]
    assert calls == [1, 1]


@pytest.mark.parametrize(
    ("tool", "arguments", "refused"),
    [
        ("key_press", {"keys": "win+x"}, False),
        ("key_press", {"keys": "ctrl+alt+delete"}, True),
        ("key_press", {"keys": "ctrl + shift + esc"}, True),
        ("key_press", {"keys": "rwin+r"}, False),
        ("key_press", {"keys": "command+x"}, False),
        ("key_press", {"keys": "control+alt+del"}, True),
        ("key_press", {"keys": "rctrl+shift+escape"}, True),
        ("key_press", {"keys": "ctrl+esc"}, False),
        ("key_press", {"keys": "lctrl+altgr+del"}, True),
        ("key_press", {"keys": "ctrl+rshift+esc"}, True),
        ("key_press", {"keys": "ctrl+s"}, False),
        ("set_clipboard", {"image_png_base64": "aGk="}, True),
        ("set_clipboard", {"text": "hi"}, False),
        ("mouse_click", {"x": 1, "y": 1}, False),
    ],
)
def test_the_sidecar_has_a_floor_under_the_api(
    tool: str, arguments: dict[str, Any], refused: bool
) -> None:
    assert (agents.refused(tool, arguments) is not None) is refused
    assert "send_file" not in agents.LOOK_TOOLS | agents.ACT_TOOLS


def test_the_0_1_6_window_tools_pass() -> None:
    # screenshot_window only looks; focus_window acts (JControl's Mouse switch).
    assert "screenshot_window" in agents.LOOK_TOOLS
    assert "focus_window" in agents.ACT_TOOLS
    assert agents.refused("focus_window", {"pc": "Desk", "window": 5}) is None


def test_a_resume_that_raises_is_said_not_fatal(capsys) -> None:
    # main() resumes in the background so /healthz answers at once; a failure there
    # must not end the thread silently.
    class Boom:
        def resume(self) -> None:
            raise RuntimeError("disk")

    server.resume(Boom())  # type: ignore[arg-type]
    assert "couldn't resume the saved PCs" in capsys.readouterr().out
