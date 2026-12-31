"""The `deploy/minecraft` wrapper, loaded by path like the sdr and endpoint sidecars.

A fake BDS (a Python script speaking the same console lines) stands in for Mojang's
binary, so what is pinned is the wrapper's half of the contract: replies are collected
per command, players are tracked from the log, the console refuses what has a safer
route, a snapshot is a consistent `.mcworld` cut to the lengths `save query` reported
and always resumes saving, and an update never overwrites the world or the allowlist.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import os
import re
import struct
import subprocess
import sys
import textwrap
import threading
import time
import zipfile
import zlib
from pathlib import Path
from typing import Any

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _load(name: str, filename: str):
    mc_dir = str(DEPLOY / "minecraft")
    if mc_dir not in sys.path:
        sys.path.insert(0, mc_dir)
    spec = importlib.util.spec_from_file_location(
        name, DEPLOY / f"minecraft/{filename}"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


install = _load("install", "install.py")
worlds = _load("worlds", "worlds.py")
bds = _load("bds", "bds.py")
server = _load("mc_server", "server.py")
botverbs = sys.modules["botverbs"]


JBRAIN_PACK_ID = json.loads(
    (DEPLOY / "minecraft/jbrain-pack/manifest.json").read_text()
)["header"]["uuid"]


_JBRAIN_RP = json.loads((DEPLOY / "minecraft/jbrain-rp/manifest.json").read_text())
JBRAIN_RP_ID = _JBRAIN_RP["header"]["uuid"]
# Bumped whenever its textures change, so clients re-download it.
JBRAIN_RP_VERSION = _JBRAIN_RP["header"]["version"]
# The home-test kit's resource pack, retired when its icons moved to the jbrain one.
OLD_PROBE_RP_ID = "26d6c250-8ead-4bb8-9dd0-d3805e61d61e"


def test_no_test_reaches_the_live_data_dir(tmp_path: Path) -> None:
    """conftest's guard: every path the wrapper keeps is under this test's tmp dir, and
    the import-time default it falls back to is conftest's sentinel, never /data."""
    from tests.conftest import MC_DATA_PATHS, MC_SENTINEL, mc_server_modules

    assert Path(os.environ["MC_DATA_DIR"]) == MC_SENTINEL
    mods = mc_server_modules()
    assert server in mods
    for mod in mods:
        for name in MC_DATA_PATHS:
            path = getattr(mod, name)
            assert path.is_relative_to(tmp_path), (name, path)
            assert not path.is_relative_to("/data"), (name, path)


FAKE_BDS = textwrap.dedent(
    """
    import sys
    print("[2026-10-10 12:00:00:000 INFO] Version: 1.26.52.3", flush=True)
    print("[2026-10-10 12:00:00:001 INFO] Server started.", flush=True)
    queries = 0
    for line in sys.stdin:
        cmd = line.strip()
        if cmd == "list":
            print("There are 0/10 players online:", flush=True)
        elif cmd.startswith("join "):
            name = cmd[5:]
            print(f"[x INFO] Player connected: {name}, xuid: 2535", flush=True)
        elif cmd.startswith("leave "):
            name = cmd[6:]
            print(f"[x INFO] Player disconnected: {name}, xuid: 2535", flush=True)
        elif cmd == "save hold":
            print("[x INFO] Saving...", flush=True)
        elif cmd == "save query":
            queries += 1
            if queries == 1:
                print("[x INFO] A previous save has not been completed.", flush=True)
            else:
                ready = "Data saved. Files are now ready to be copied."
                print(f"[x INFO] {ready}", flush=True)
                print("world/db/000005.ldb:4, world/level.dat:3", flush=True)
        elif cmd == "save resume":
            # The marker first: the test waits for the log line, then reads the file.
            with open("resumed", "w") as fh:
                fh.write("yes")
            print("[x INFO] Changes to the level are resumed.", flush=True)
        elif cmd == "stop":
            print("[x INFO] Quit correctly", flush=True)
            sys.exit(0)
    """
)


@pytest.fixture
def running(tmp_path: Path):
    (tmp_path / "fake_bds.py").write_text(FAKE_BDS)

    def spawn(cwd: Path) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, "fake_bds.py"],
            cwd=cwd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    b = bds.Bds(tmp_path, spawn=spawn)
    b.start()
    b._wait_for(0, lambda t: "Server started." in t, 10)
    yield b
    b.stop(wait_s=5)


def test_the_server_reads_as_running_with_its_version(running) -> None:
    assert running.state == "running"
    assert running.version == "1.26.52.3"


def test_a_command_returns_the_lines_printed_in_reply(running) -> None:
    assert running.command("list", wait_s=3) == ["There are 0/10 players online:"]


def test_players_are_tracked_from_the_console(running) -> None:
    running.command("join Steve", wait_s=2)
    assert running.players["Steve"]["xuid"] == "2535"
    assert running.players["Steve"]["joined_at"] > 0
    running.command("leave Steve", wait_s=2)
    assert running.players == {}


@pytest.mark.parametrize("command", ["stop", "save hold", "/save resume", "list\nstop"])
def test_the_console_refuses_what_has_a_route_of_its_own(running, command: str) -> None:
    with pytest.raises(bds.ConsoleError):
        running.command(command)


def test_a_snapshot_is_cut_to_the_queried_lengths_and_resumes(
    running, tmp_path: Path
) -> None:
    world = tmp_path / "worlds" / "world"
    (world / "db").mkdir(parents=True)
    (world / "db" / "000005.ldb").write_bytes(b"abcdEXTRA")  # LevelDB kept writing
    (world / "level.dat").write_bytes(b"xyzMORE")

    data, files = running.snapshot(world, wait_s=20)

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        assert zf.read("db/000005.ldb") == b"abcd"
        assert zf.read("level.dat") == b"xyz"
    assert files == ["world/db/000005.ldb:4", "world/level.dat:3"]
    running._wait_for(0, lambda t: "resumed" in t, 5)
    assert (tmp_path / "resumed").read_text() == "yes"


def test_a_flush_holds_queries_and_always_resumes(running, tmp_path: Path) -> None:
    running.flush(wait_s=20)
    running._wait_for(0, lambda t: "resumed" in t, 5)
    assert (tmp_path / "resumed").read_text() == "yes"
    sent = [ln.text for ln in running.tail(50)]
    assert any("Data saved" in t for t in sent)


def test_a_snapshot_path_outside_the_world_is_refused(tmp_path: Path) -> None:
    world = tmp_path / "w"
    world.mkdir()
    (tmp_path / "secret").write_bytes(b"no")
    with pytest.raises(bds.ConsoleError):
        bds._mcworld(world, [("w/../secret", 2)])


def test_stop_is_graceful(running) -> None:
    running.stop(wait_s=5)
    assert not running.running
    assert running.exit_code == 0


def test_the_file_list_parses_names_with_spaces() -> None:
    got = bds.parse_file_list("Bedrock level/db/1.ldb:10, Bedrock level/level.dat:5")
    assert got == [("Bedrock level/db/1.ldb", 10), ("Bedrock level/level.dat", 5)]


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return buf.getvalue()


LINKS = {
    "result": {
        "links": [
            {"downloadType": "serverBedrockWindows", "downloadUrl": "https://x/w.zip"},
            {
                "downloadType": "serverBedrockLinux",
                "downloadUrl": "https://x/bin-linux/bedrock-server-1.26.52.3.zip",
            },
        ]
    }
}


def _fetcher(zip_bytes: bytes):
    def fetch(url: str, _timeout: float) -> bytes:
        return json.dumps(LINKS).encode() if url == install.LINKS_URL else zip_bytes

    return fetch


def test_latest_resolves_from_the_download_index() -> None:
    version, url = install.resolve("latest", _fetcher(b""))
    assert version == "1.26.52.3"
    assert url.endswith("bedrock-server-1.26.52.3.zip")


def test_a_pinned_version_needs_no_lookup() -> None:
    version, url = install.resolve("1.26.40.1", fetch=None)
    assert version == "1.26.40.1"
    assert url.endswith("bedrock-server-1.26.40.1.zip")


def test_an_update_never_overwrites_the_world_or_the_allowlist(tmp_path: Path) -> None:
    stock = {
        "bedrock_server": b"v1",
        "server.properties": b"level-name=world\n",
        "allowlist.json": b"[]",
        "worlds/world/level.dat": b"stock",
    }
    install.ensure(
        tmp_path, "1.26.40.1", fetch=lambda *_: _zip(stock), log=lambda _: None
    )
    (tmp_path / "allowlist.json").write_text('[{"name": "Steve"}]')
    (tmp_path / "worlds/world/level.dat").write_bytes(b"played")

    newer = {**stock, "bedrock_server": b"v2"}
    got = install.ensure(
        tmp_path, "latest", fetch=_fetcher(_zip(newer)), log=lambda _: None
    )

    assert got == "1.26.52.3"
    assert (tmp_path / "bedrock_server").read_bytes() == b"v2"
    assert "Steve" in (tmp_path / "allowlist.json").read_text()
    assert (tmp_path / "worlds/world/level.dat").read_bytes() == b"played"


def test_a_failed_lookup_keeps_the_installed_server(tmp_path: Path) -> None:
    (tmp_path / install.VERSION_FILE).write_text("1.26.40.1\n")

    def offline(*_a: object) -> bytes:
        raise OSError("no network")

    assert install.ensure(tmp_path, "latest", fetch=offline, log=lambda _: None) == (
        "1.26.40.1"
    )


def test_a_zip_member_escaping_the_server_dir_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        install.extract(_zip({"../evil": b"x"}), tmp_path / "s", first_install=True)


def test_properties_are_set_in_place_and_comments_survive(tmp_path: Path) -> None:
    props = tmp_path / "server.properties"
    props.write_text(
        "# doc\nlevel-name=Bedrock level\n# server-ip=\ntransport=nethernet\n"
    )
    install.apply_properties(
        props, {"level-name": "world", "transport": "raknet", "x": "1"}
    )
    assert props.read_text() == (
        "# doc\nlevel-name=world\n# server-ip=\ntransport=raknet\nx=1\n"
    )


def test_the_box_pins_nethernet_and_console_script_output() -> None:
    # BDS 1.26 refuses players on RakNet ("NetherNet is the only supported transport"),
    # measured on the box in M0b.
    got = install.env_overrides({})
    assert got["transport"] == "nethernet"
    assert got["content-log-console-output-enabled"] == "true"
    assert got["allow-list"] == "false"
    assert "level-seed" not in got
    assert install.env_overrides({"MC_LEVEL_SEED": "42"})["level-seed"] == "42"


def test_property_overrides_refuse_the_pinned_ports_and_line_breaks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    rig = server.Rig(env={})
    with pytest.raises(ValueError):
        rig.set_overrides({"server-port": "25565"})
    with pytest.raises(ValueError):
        rig.set_overrides({"motd": "a\nb"})
    rig.set_overrides({"transport": "raknet"})
    assert rig.properties()["transport"] == "raknet"
    rig.set_overrides({"transport": None})
    assert rig.properties()["transport"] == "nethernet"


def _serve(monkeypatch: pytest.MonkeyPatch, token: str):
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    monkeypatch.setattr(server, "TOKEN", token)
    monkeypatch.setattr(server, "RIG", server.Rig(env={}))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_port}"

    def get(path: str, auth: str | None = None) -> int:
        req = urllib.request.Request(base + path)
        if auth is not None:
            req.add_header("Authorization", auth)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            return exc.code

    return httpd, get


def test_the_control_port_needs_the_bearer_but_health_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Host-networked, so this port is on the LAN: anything but /healthz is the api's.
    httpd, get = _serve(monkeypatch, "s3cret")
    try:
        assert get("/healthz") == 200
        assert get("/properties") == 401
        assert get("/properties", "Bearer wrong") == 401
        assert get("/properties", "Bearer s3cret") == 200
    finally:
        httpd.shutdown()


def test_no_token_configured_refuses_rather_than_running_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    httpd, get = _serve(monkeypatch, "")
    try:
        assert get("/healthz") == 200
        assert get("/properties", "Bearer ") == 503
    finally:
        httpd.shutdown()


def test_joins_and_leaves_become_events_with_a_session_start(running) -> None:
    running.command("join Steve", wait_s=2)
    joined_at = running.players["Steve"]["joined_at"]
    running.command("leave Steve", wait_s=2)
    kinds = [(e["kind"], e["name"]) for e in running.events_after(0)]
    assert ("join", "Steve") in kinds and ("leave", "Steve") in kinds
    assert kinds[0] == ("server_start", "")
    assert joined_at > 0


def test_a_stopping_server_closes_every_open_session(running) -> None:
    # BDS logs no disconnects on shutdown; without these the play time would run on.
    running.command("join Steve", wait_s=2)
    mark = running.events_after(0)[-1]["id"]
    running.stop(wait_s=5)
    tail = [(e["kind"], e["name"]) for e in running.events_after(mark)]
    assert tail == [("leave", "Steve"), ("server_stop", "")]


def test_versions_compare_numerically_not_as_text() -> None:
    assert server.version_key("1.26.100.1") > server.version_key("1.26.52.3")


class _FakeBds:
    def __init__(self, version: str = "1.26.52.3", *, starts: bool = True) -> None:
        self.version = version
        self.running = True
        self.starts = starts
        self.state = "running"
        self.calls: list[str] = []
        self.players: dict[str, Any] = {}
        self.world = "world"
        self.replaced: list[str] = []

    def note_world_replaced(self, folder: str) -> None:
        self.replaced.append(folder)

    def wait_running(self, _timeout_s: float) -> bool:
        return self.starts

    def events_after(self, _after: int) -> list[dict[str, Any]]:
        return []  # a new world's first-start watch (§SW2) reads these

    def note_event(self, kind: str, name: str, xuid: str, **extra: Any) -> None:
        self.noted = [*getattr(self, "noted", []), (kind, name, xuid, extra)]

    def stop(self) -> None:
        self.calls.append("stop")
        self.running = False

    def start(self) -> None:
        self.calls.append("start")
        self.running = True

    def flush(self, _wait_s: float) -> None:
        self.calls.append("flush")
        if getattr(self, "flush_fails", False):
            raise bds.ConsoleError("save query never reported the files ready")


def _update_rig(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    snapshot_ok: bool,
    starts: bool = True,
    downloads: tuple[str, ...] = ("1.26.60.4", "1.26.52.3"),
):
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    installed: list[str] = []
    monkeypatch.setattr(server.install, "resolve", lambda want: ("1.26.60.4", "u"))

    def ensure(_d: Path, v: str) -> str:
        # Like the real one: a version that can't be fetched leaves what was there.
        if v in downloads:
            installed.append(v)
            return v
        return installed[-1] if installed else "1.26.52.3"

    monkeypatch.setattr(server.install, "ensure", ensure)
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = server.Rig(env={})
    rig.bds = _FakeBds(starts=starts)  # type: ignore[assignment]
    restored: list[str] = []
    monkeypatch.setattr(rig, "restore", restored.append)
    rig.restored = restored  # type: ignore[attr-defined]

    def snap(label: str) -> dict[str, str]:
        if not snapshot_ok:
            raise OSError("disk full")
        return {"name": f"{label}.mcworld"}

    monkeypatch.setattr(rig, "snapshot", snap)
    return rig, installed


def _wait_done(rig) -> dict:
    import time as _t

    for _ in range(100):
        if rig.update_state.get("finished_at"):
            return rig.update_state
        _t.sleep(0.05)
    raise AssertionError("update never finished")


def test_an_update_backs_up_first_then_installs_and_restarts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True)
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "done"
    assert st["backup"] == "pre-update-1.26.52.3.mcworld"
    assert installed == ["1.26.60.4"]
    assert rig.bds.calls == ["stop", "start"]


def test_a_failed_backup_installs_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=False)
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "failed" and "disk full" in st["error"]
    assert installed == []
    assert rig.bds.running  # never stopped


def test_a_packs_readme_stays_in_the_repo_and_out_of_the_world(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A world's packs are exported in its .mcworld and the resource pack is pushed to
    every client on join, so the repo's notes for developers never ride along."""
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    rig = server.Rig(env={})
    world = tmp_path / "server" / "worlds" / "world"
    world.mkdir(parents=True)
    packs = ((server.JBRAIN_PACK_SRC, "behavior"), (server.JBRAIN_RP_SRC, "resource"))
    for src, kind in packs:
        assert (src / "README.md").exists()
        rig.install_pack(src, server.JBRAIN_PACK_DIR, True, kind=kind)
        dest = world / f"{kind}_packs" / server.JBRAIN_PACK_DIR
        assert (dest / "manifest.json").exists()
        assert not list(dest.rglob("README.md"))


def test_an_up_to_date_server_is_not_restarted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True)
    rig.bds.version = "1.26.60.4"
    assert rig.start_update()["state"] == "current"
    assert installed == [] and rig.bds.calls == []


def test_the_probe_pack_is_listed_in_the_world_and_removable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    world = tmp_path / "server" / "worlds" / "world"
    world.mkdir(parents=True)

    out = rig.probe_pack(True)
    listed = json.loads((world / "world_behavior_packs.json").read_text())
    ids = {p["pack_id"] for p in listed}
    # Every start also (re)installs the box's own pack alongside the probe.
    assert ids == {out["pack_id"], JBRAIN_PACK_ID}
    assert (world / "behavior_packs" / "jbrain_probe" / "scripts" / "main.js").exists()
    assert rig.bds.calls == ["stop", "start"]

    # The kit has no resource pack of its own any more: the jbrain one is the only one.
    rp = json.loads((world / "world_resource_packs.json").read_text())
    assert [p["pack_id"] for p in rp] == [JBRAIN_RP_ID]

    rig.probe_pack(False)
    listed = json.loads((world / "world_behavior_packs.json").read_text())
    assert [p["pack_id"] for p in listed] == [JBRAIN_PACK_ID]
    assert not (world / "behavior_packs" / "jbrain_probe").exists()
    rp = json.loads((world / "world_resource_packs.json").read_text())
    assert [p["pack_id"] for p in rp] == [JBRAIN_RP_ID]  # the box's own stays


def test_a_new_version_that_will_not_start_is_rolled_back_with_the_world(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True, starts=False)
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "rolled_back"
    assert installed == ["1.26.60.4", "1.26.52.3"]  # the new one, then the old again
    assert rig.restored == ["pre-update-1.26.52.3.mcworld"]  # type: ignore[attr-defined]
    assert rig.bds.calls == ["stop", "start", "stop", "start"]


def test_updating_a_stopped_server_leaves_it_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True)
    rig.bds.running = False
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "done" and installed == ["1.26.60.4"]
    assert rig.bds.calls == []  # never started


def test_a_start_keeps_the_installed_version_unless_auto_update_is_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    (tmp_path / "server").mkdir()
    rig = server.Rig(env={})
    assert rig.wanted_version() == "latest"  # nothing installed yet
    (tmp_path / "server" / install.VERSION_FILE).write_text("1.26.52.3\n")
    assert rig.wanted_version() == "1.26.52.3"  # default: no silent update
    rig.set_settings({"auto_update": True})
    assert rig.wanted_version() == "latest"
    pinned = server.Rig(env={"MC_BDS_VERSION": "1.26.40.1"})
    assert pinned.wanted_version() == "1.26.40.1"  # a pin always wins


def test_a_stopped_world_is_backed_up_cold_and_restores_aside(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "SNAPSHOT_DIR", tmp_path / "snapshots")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    rig.bds.running = False
    world = tmp_path / "server" / "worlds" / "world"
    (world / "db").mkdir(parents=True)
    (world / "level.dat").write_bytes(b"v1")
    (world / "db" / "1.ldb").write_bytes(b"chunk")

    snap = rig.snapshot("before")
    (world / "level.dat").write_bytes(b"v2-broken")
    rig.restore(snap["name"])

    assert (world / "level.dat").read_bytes() == b"v1"
    assert (world / "db" / "1.ldb").read_bytes() == b"chunk"
    # The replaced folder is moved aside during the restore and removed once it worked.
    assert not [p for p in world.parent.iterdir() if ".replaced-" in p.name]
    with pytest.raises(ValueError):
        rig.restore("../../etc/passwd")


def test_stop_keeps_the_wrapper_up_and_is_remembered(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]

    rig.server_action("stop")
    assert rig.bds.calls == ["stop"] and rig.settings()["run"] is False
    rig.server_action("restart")
    assert rig.bds.calls == ["stop", "stop", "start"] and rig.settings()["run"] is True
    with pytest.raises(ValueError):
        rig.server_action("reboot")


def test_a_server_action_waits_for_a_running_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    rig = server.Rig(env={})
    rig._busy = "updating"
    with pytest.raises(RuntimeError):
        rig.server_action("stop")


def test_a_failed_download_is_failed_not_done(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # install.ensure keeps the old version when a download fails; that must not read
    # as "Done — players can rejoin" while the server is still behind.
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True, downloads=())
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "failed" and "still on 1.26.52.3" in st["error"]
    assert installed == [] and rig.bds.calls == ["stop", "start"]  # old one back up


def test_a_rollback_that_cannot_reinstall_leaves_the_server_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, _installed = _update_rig(
        monkeypatch, tmp_path, snapshot_ok=True, starts=False, downloads=("1.26.60.4",)
    )
    rig.start_update()
    st = _wait_done(rig)
    assert st["state"] == "failed" and "could not be reinstalled" in st["error"]
    assert rig.bds.calls == ["stop", "start", "stop"]  # the broken one isn't restarted
    assert rig.settings()["run"] is False  # so the watchdog doesn't crash-loop it
    assert rig.restored == []  # type: ignore[attr-defined]


def test_restart_with_auto_update_on_runs_the_backed_up_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True)
    rig.set_settings({"auto_update": True})
    out = rig.server_action("restart")
    assert out["update"]["to"] == "1.26.60.4"
    st = _wait_done(rig)
    assert st["state"] == "done" and st["backup"] and installed == ["1.26.60.4"]


def test_start_on_a_stopped_server_with_auto_update_starts_it_after(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, _installed = _update_rig(monkeypatch, tmp_path, snapshot_ok=True)
    rig.bds.running = False
    rig.set_settings({"auto_update": True})
    rig.server_action("start")
    assert _wait_done(rig)["state"] == "done"
    assert rig.bds.calls == ["start"]  # then_start: the owner pressed Start


def test_an_action_during_first_boot_install_is_deferred_to_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    rig = server.Rig(env={})
    rig._life.acquire()
    rig._busy = "installing"
    out = rig.server_action("stop")
    assert out == {"action": "stop", "deferred": True}
    assert rig.settings()["run"] is False  # first boot will honor it


def test_the_watchdog_only_exits_on_a_real_crash(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SETTINGS", tmp_path / "settings.json")
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    rig.bds.running = False
    rig.bds.exit_code = 1  # type: ignore[attr-defined]
    assert server.crashed(rig) is True
    rig.maintenance = True
    assert server.crashed(rig) is False  # a wrapper-driven stop
    rig.maintenance = False
    rig.set_settings({"run": False})
    assert server.crashed(rig) is False  # the owner stopped it


def test_a_fast_restart_keeps_the_new_process_state(running) -> None:
    # The old process's reader must not write "stopped" over its replacement.
    for _ in range(3):
        running.stop(wait_s=5)
        running.start()
        running._wait_for(0, lambda t: "Server started." in t, 10)
        assert running.wait_running(5)
    assert running.state == "running" and running.running


def test_retention_keeps_20_per_world_auto_first_pins_never(tmp_path: Path) -> None:
    import os

    snaps = tmp_path / "snaps"
    snaps.mkdir()
    index = worlds.SnapshotIndex(tmp_path / "index.json", snaps)
    for i in range(18):
        name = f"world-2026{i:02d}-pre-update.mcworld"
        (snaps / name).write_bytes(b"x")
        os.utime(snaps / name, (i, i))
        index.record(name, "world", "pre-update", auto=True)
    for i in range(18, 24):
        name = f"world-2026{i:02d}-mine.mcworld"
        (snaps / name).write_bytes(b"x")
        os.utime(snaps / name, (i, i))
        index.record(name, "world", "mine", auto=False)
    index.set_pinned("world-202600-pre-update.mcworld", True)  # oldest, but pinned
    (snaps / "slot2-202601-x.mcworld").write_bytes(b"x")  # another world: untouched
    index.record("slot2-202601-x.mcworld", "slot2", "x", auto=False)

    removed = index.prune("world")

    left = {s["name"] for s in index.listing("world")}
    assert len([n for n in left if n != "world-202600-pre-update.mcworld"]) == 20
    assert "world-202600-pre-update.mcworld" in left  # pinned is kept and not counted
    assert all("pre-update" in n for n in removed)  # automatic ones went first
    assert all(f"world-2026{i:02d}-mine.mcworld" in left for i in range(18, 24))
    assert index.listing("slot2")


def test_a_restore_refuses_a_zip_member_escaping_the_world(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "SNAPSHOT_DIR", tmp_path / "snapshots")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "evil.mcworld").write_bytes(_zip({"../../escape": b"x"}))
    rig = server.Rig(env={})
    with pytest.raises(ValueError):
        rig.restore("evil.mcworld")
    assert not (tmp_path / "escape").exists()


def _world_rig(running: bool = False):
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    rig.bds.running = running
    return rig


def _make_world(folder: str, content: bytes = b"lvl") -> Path:
    world = server.SERVER_DIR / "worlds" / folder
    (world / "db").mkdir(parents=True)
    (world / "level.dat").write_bytes(content)
    return world


def test_the_existing_world_is_slot_one_and_the_rest_are_empty() -> None:
    _make_world("world")
    view = _world_rig().worlds_view()
    assert [s["id"] for s in view["slots"]] == [f"slot{i}" for i in range(1, 6)]
    first = view["slots"][0]
    assert first["exists"] and first["active"] and first["name"] == "World"
    assert not any(s["exists"] for s in view["slots"][1:])


def test_create_then_load_switches_world_with_a_backup_of_the_old_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig(running=True)
    monkeypatch.setattr(rig, "snapshot", lambda label, **kw: {"name": label})
    rig.create_slot("slot2", {"name": "Creative", "gamemode": "creative", "seed": "42"})
    rig.load_slot("slot2")
    assert rig.active_folder() == "slot2"
    eff = rig.properties()
    assert (eff["gamemode"], eff["level-seed"]) == ("creative", "42")
    assert rig.bds.calls == ["stop", "start"]
    with pytest.raises(ValueError):
        rig.create_slot("slot1", {})  # occupied


def test_import_validates_backs_up_and_names_from_the_world(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("slot2", b"old")
    rig = _world_rig()
    rig.slots.update("slot2", name="Old")
    upload = tmp_path / "up.mcworld"
    upload.write_bytes(
        _zip(
            {
                "My World/level.dat": b"new",
                "My World/levelname.txt": b"Castle",
                "My World/db/1.ldb": b"c",
            }
        )
    )
    rec = rig.import_slot("slot2", upload)
    world = server.SERVER_DIR / "worlds" / "slot2"
    assert (world / "level.dat").read_bytes() == b"new"  # unwrapped from its folder
    assert rec["name"] == "Castle" and rec["origin"] == "imported"
    assert any("pre-import" in s["name"] for s in rig.index.listing("slot2"))
    bad = tmp_path / "bad.mcworld"
    bad.write_bytes(_zip({"readme.txt": b"hi"}))
    with pytest.raises(ValueError):
        rig.import_slot("slot3", bad)
    evil = tmp_path / "evil.mcworld"
    evil.write_bytes(_zip({"level.dat": b"x", "../escape": b"x"}))
    with pytest.raises(ValueError):
        rig.import_slot("slot3", evil)


def test_reset_rules_and_same_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    _make_world("slot2")
    rig = _world_rig()
    rig.slots.update("slot2", seed="777")
    with pytest.raises(ValueError):
        rig.reset_slot("slot1", "empty")  # the loaded world can't be emptied
    with pytest.raises(ValueError):
        rig.reset_slot("slot1", "same_seed")  # seed unknown
    rec = rig.reset_slot("slot2", "same_seed")
    assert rec["seed"] == "777" and not rec["exists"]  # regenerates on next load
    assert any("pre-reset" in s["name"] for s in rig.index.listing("slot2"))
    rig.reset_slot("slot2", "empty")
    assert rig.slots.get("slot2")["seed"] is None


def test_restore_into_another_slot_and_pinned_backups_resist_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world", b"v1")
    rig = _world_rig()
    snap = rig.snapshot("mine", auto=False)["name"]
    rig.restore_snapshot(snap, "slot3")
    assert (server.SERVER_DIR / "worlds" / "slot3" / "level.dat").read_bytes() == b"v1"
    rig.index.set_pinned(snap, True)
    with pytest.raises(ValueError):
        rig.delete_snapshot(snap)
    rig.index.set_pinned(snap, False)
    rig.delete_snapshot(snap)
    assert not (server.SNAPSHOT_DIR / snap).exists()


def test_world_operations_refuse_while_an_update_runs() -> None:
    rig = _world_rig()
    rig._life.acquire()
    rig._busy = "updating"
    with pytest.raises(RuntimeError):
        rig.load_slot("slot2")


def test_the_allowlist_edits_the_file_when_stopped_and_the_console_when_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (server.SERVER_DIR).mkdir(parents=True)
    rig = _world_rig()
    rig.change_allowlist({"add": "Steve42", "enabled": True})
    assert rig.allowlist() == {"enabled": True, "players": ["Steve42"]}
    sent: list[str] = []
    rig.bds.running = True
    rig.bds.command = lambda c, **k: sent.append(c) or []  # type: ignore[attr-defined]
    rig.change_allowlist({"remove": "Steve42"})
    assert sent == ['allowlist remove "Steve42"']
    with pytest.raises(ValueError):
        rig.change_allowlist({"add": 'x" op @a'})


LIVE_RULES_LINE = (
    "[2026-10-10 16:42:54:260 INFO] commandBlockOutput = true, doFireTick = true, "
    "keepInventory = false, playerWaypoints = everyone, randomTickSpeed = 1, "
    "spawnRadius = 10"
)


def test_the_live_gamerule_line_parses_into_typed_rules() -> None:
    got = worlds.parse_gamerules([LIVE_RULES_LINE])
    assert got == {
        "commandBlockOutput": True,
        "doFireTick": True,
        "keepInventory": False,
        "playerWaypoints": "everyone",
        "randomTickSpeed": 1,
        "spawnRadius": 10,
    }


def test_rule_changes_are_checked_by_name_and_type() -> None:
    known = worlds.DEFAULT_RULES
    assert worlds.check_rules({"doFireTick": "false", "spawnRadius": 3}, known) == {
        "doFireTick": False,
        "spawnRadius": 3,
    }
    for bad in (
        {"noSuchRule": True},
        {"doFireTick": 5},
        {"spawnRadius": "lots"},
        {"spawnRadius": -1},
        {"playerWaypoints": "a; op @a"},
    ):
        with pytest.raises(ValueError):
            worlds.check_rules(bad, known)


def test_rules_on_a_world_not_loaded_are_saved_and_pending() -> None:
    _make_world("world")
    rig = _world_rig()
    rig.create_slot("slot2", {"name": "Peaceful", "rules": {"doFireTick": False}})
    view = rig.set_rules("slot2", {"keepInventory": True})
    assert view["live"] is False
    assert (
        view["rules"]["doFireTick"] is False and view["rules"]["keepInventory"] is True
    )
    assert view["pending"] == ["doFireTick", "keepInventory"]


def test_rules_on_the_loaded_world_apply_live_and_are_remembered() -> None:
    _make_world("world")
    rig = _world_rig(running=True)
    rig.bds.state = "running"
    sent: list[str] = []

    def command(c: str, **_k: Any) -> list[str]:
        sent.append(c)
        return [LIVE_RULES_LINE] if c == "gamerule" else ["Game rule updated"]

    rig.bds.command = command  # type: ignore[attr-defined]
    view = rig.set_rules("slot1", {"doFireTick": False})
    assert "gamerule doFireTick false" in sent and view["live"] is True
    assert rig.slots.get("slot1")["rules"] == {
        "doFireTick": False
    }  # re-applied on load


def test_a_loaded_world_gets_its_saved_rules_once_it_is_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as _t

    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig(running=False)
    sent: list[str] = []
    rig.bds.command = lambda c, **k: sent.append(c) or []  # type: ignore[attr-defined]
    rig.create_slot("slot2", {"rules": {"keepInventory": True, "doFireTick": False}})
    rig.load_slot("slot2")
    for _ in range(50):
        if len(sent) == 3:
            break
        _t.sleep(0.02)
    assert sent == [
        "gamerule doFireTick false",
        "gamerule keepInventory true",
        # The jbrain pack's copy of the switch, last.
        'scriptevent jb:config {"power_pack_keep": false,'
        ' "power_pack_transport": true, "wreck": true}',
    ]


def test_a_manual_seed_is_any_text_on_one_line() -> None:
    assert worlds.check_seed("  glacier 42 ") == "glacier 42"
    with pytest.raises(ValueError):
        worlds.check_seed("a\nb")
    with pytest.raises(ValueError):
        worlds.check_seed("x" * 65)


def _level_dat(**tags: Any) -> bytes:
    """A Bedrock level.dat: the 8-byte header, then a little-endian NBT compound. A
    nested compound and a list are included so the reader has to walk past them."""

    def name(n: str) -> bytes:
        return struct.pack("<H", len(n)) + n.encode()

    body = b""
    for key, value in tags.items():
        if isinstance(value, str):
            body += b"\x08" + name(key) + name(value)
        elif key == "RandomSeed":
            body += b"\x04" + name(key) + struct.pack("<q", value)
        elif isinstance(value, bool) or key.islower():
            body += b"\x01" + name(key) + struct.pack("<b", int(value))
        else:
            body += b"\x03" + name(key) + struct.pack("<i", value)
    body += b"\x0a" + name("abilities") + b"\x05" + name("flySpeed")
    body += struct.pack("<f", 0.05) + b"\x00"
    body += b"\x09" + name("lastOpenedWithVersion") + b"\x03" + struct.pack("<i", 2)
    body += struct.pack("<ii", 1, 26)
    nbt = b"\x0a" + name("") + body + b"\x00"
    return struct.pack("<ii", 10, len(nbt)) + nbt


CASTLE = _level_dat(
    RandomSeed=-2794311108712645813,
    GameType=1,
    Difficulty=0,
    commandsEnabled=True,
    LevelName="Castle Hill",
    dofiretick=False,
    keepinventory=True,
    spawnradius=3,
)


def test_level_dat_tells_a_world_its_seed_settings_and_rules(tmp_path: Path) -> None:
    (tmp_path / "level.dat").write_bytes(CASTLE)
    facts = worlds.world_facts(tmp_path)
    assert facts["seed"] == "-2794311108712645813"
    assert (facts["gamemode"], facts["difficulty"], facts["cheats"]) == (
        "creative",
        "peaceful",
        True,
    )
    rules = facts["rules_known"]
    assert (rules["doFireTick"], rules["keepInventory"], rules["spawnRadius"]) == (
        False,
        True,
        3,
    )
    assert rules["mobGriefing"] is True  # absent from the file: the default
    for junk in (b"", b"\x00" * 8, CASTLE[:-5], b"x" * 40):
        (tmp_path / "level.dat").write_bytes(junk)
        assert worlds.world_facts(tmp_path) == {}


def test_the_first_world_learns_its_seed_from_level_dat() -> None:
    _make_world("world", CASTLE)
    first = _world_rig().worlds_view()["slots"][0]
    assert first["seed"] == "-2794311108712645813"


def test_an_import_takes_its_settings_from_the_file_not_the_old_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("slot2")
    rig = _world_rig()
    rig.slots.update("slot2", name="Creative test", seed="1", difficulty="hard")
    rig.set_rules("slot2", {"doDayLightCycle": False})
    upload = tmp_path / "up.mcworld"
    upload.write_bytes(_zip({"level.dat": CASTLE, "db/1.ldb": b"c"}))
    rec = rig.import_slot("slot2", upload)
    assert rec["seed"] == "-2794311108712645813" and rec["difficulty"] == "peaceful"
    assert rec["rules"] == {} and rec["rules_known"]["keepInventory"] is True
    upload.write_bytes(_zip({"level.dat": b"unreadable", "db/1.ldb": b"c"}))
    assert rig.import_slot("slot2", upload)["seed"] is None  # not the old world's


def test_another_worlds_backup_brings_its_seed_name_and_rules(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world", CASTLE)
    rig = _world_rig()
    rig.bds.state = "stopped"
    rig.slots.update("slot1", name="Castle Hill")
    rig.set_rules("slot1", {"keepInventory": True})
    snap = rig.snapshot("mine", auto=False)["name"]
    _make_world("slot3")
    rig.slots.update("slot3", name="Other", seed="5", gamemode="adventure")
    occupied = rig.restore_snapshot(snap, "slot3")
    assert occupied["seed"] == "-2794311108712645813" and occupied["name"] == "Other"
    assert occupied["gamemode"] == "creative" and occupied["rules"] == {
        "keepInventory": True
    }
    empty = rig.restore_snapshot(snap, "slot4")
    assert empty["name"].startswith("Castle Hill (") and empty["origin"] == "restored"


def test_players_get_a_chat_warning_before_the_server_stops_under_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    monkeypatch.setattr(server, "WARN_S", 0.0)
    _make_world("world")
    rig = _world_rig(running=True)
    sent: list[str] = []
    rig.bds.command = lambda c, **k: sent.append(c) or []  # type: ignore[attr-defined]
    rig.server_action("restart")
    assert not [c for c in sent if c.startswith("say ")]  # nobody on: no message
    rig.bds.players = {"Steve": {}}
    rig.server_action("stop")
    says = [c for c in sent if c.startswith("say ")]
    assert says and "stops in" in says[0]


def test_a_running_job_and_its_phase_show_in_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig()
    rig.bds.exit_code = None  # type: ignore[attr-defined]
    rig.bds.started_at = None  # type: ignore[attr-defined]
    rig.bds.version = "1.26.52.3"
    seen: list[Any] = []
    monkeypatch.setattr(
        rig, "restore", lambda name, folder: seen.append(rig.status()["job"])
    )
    snap = rig.snapshot("mine", auto=False)["name"]
    rig.restore_snapshot(snap, "slot1")
    assert seen[0]["what"] == "restoring a backup" and seen[0]["phase"] == "writing"
    assert seen[0]["started_at"] and rig.status()["job"] is None


def test_saved_rules_come_back_on_a_plain_start_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as _t

    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig(running=False)
    rig.bds.state = "stopped"
    sent: list[str] = []
    rig.bds.command = lambda c, **k: sent.append(c) or []  # type: ignore[attr-defined]
    rig.set_rules("slot1", {"doFireTick": False})
    assert sent == []  # stopped: saved, pending
    rig.server_action("start")
    for _ in range(50):
        if len(sent) == 2:
            break
        _t.sleep(0.02)
    assert sent == [
        "gamerule doFireTick false",
        'scriptevent jb:config {"power_pack_keep": false,'
        ' "power_pack_transport": true, "wreck": false}',
    ]


def test_a_download_is_recorded_on_the_backup_and_the_world() -> None:
    _make_world("world")
    rig = _world_rig()
    snap = rig.snapshot("mine", auto=False)["name"]
    assert rig.index.listing()[0]["downloaded_at"] is None
    rig.index.note_download(snap, "world")
    assert rig.index.listing()[0]["downloaded_at"] and rig.index.last_download("world")


def test_a_setting_saved_since_the_last_start_reads_as_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig(running=False)
    assert rig.pending_restart() == []  # never started: nothing to compare against
    rig.server_action("start")
    rig.bds.command = lambda c, **k: []  # type: ignore[attr-defined]
    rig.update_slot("slot1", {"gamemode": "creative", "difficulty": "hard"})
    rig.set_overrides({"max-players": "8"})
    # difficulty went live through the console, so only the others wait for a restart
    assert rig.pending_restart() == ["gamemode", "max-players"]
    rig.server_action("restart")
    assert rig.pending_restart() == []


def test_an_automatic_backup_says_what_it_was_taken_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    rig = _world_rig(running=False)
    rig.create_slot("slot2", {"name": "Creative test"})
    rig.bds.running = True
    monkeypatch.setattr(
        rig,
        "snapshot",
        lambda label, **kw: rig.cold_snapshot(label, None, True, kw.get("note", "")),
    )
    rig.load_slot("slot2")
    (snap,) = rig.index.listing("world")
    assert snap["note"] == "before loading Creative test" and snap["auto"]


def test_a_long_world_operation_answers_202_and_reports_its_end() -> None:
    import threading

    rig = _world_rig()
    gate = threading.Event()
    code, body = rig.run_job("loading a world", lambda: gate.wait(5), wait_s=0.05)
    assert (code, body["accepted"]) == (202, True)
    gate.set()
    for _ in range(100):
        if rig.last_job:
            break
        threading.Event().wait(0.01)
    assert rig.last_job["what"] == "loading a world" and rig.last_job["ok"] is True
    assert rig.run_job("quick", lambda: {"done": 1}) == (200, {"done": 1})

    def refuse() -> None:
        raise RuntimeError("busy: updating")

    with pytest.raises(RuntimeError):  # a refusal is immediate, so it stays a 409
        rig.run_job("loading a world", refuse)
    assert rig.last_job["ok"] is False and "busy" in rig.last_job["detail"]


def test_an_import_to_a_busy_server_is_refused_before_the_upload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error
    import urllib.request

    httpd, _get = _serve(monkeypatch, "t")
    try:
        rig = server.RIG
        rig._life.acquire()
        rig._busy = "updating"
        req = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/worlds/slot2/import",
            data=b"x" * 1024,
            method="POST",
            headers={"Authorization": "Bearer t"},
        )
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=5)
        assert err.value.code == 409
        assert not any(server.UPLOAD_DIR.glob("*"))  # nothing was read or kept
    finally:
        httpd.shutdown()


def test_quick_edits_wait_their_turn_and_seeds_stay_on_one_line() -> None:
    _make_world("world")
    _make_world("slot2")
    rig = _world_rig()
    rig._life.acquire()
    rig._busy = "importing a world"
    with pytest.raises(RuntimeError):
        rig.update_slot("slot2", {"name": "Mine"})  # an import may be rewriting it
    with pytest.raises(RuntimeError):
        rig.set_rules("slot2", {"pvp": False})
    rig._life.release()
    rig._busy = ""
    with pytest.raises(ValueError):
        rig.reset_slot("slot2", "new_seed", "1\nallow-cheats=true")


QT_LINE = (
    '[2026-10-10 20:01:02:003 INFO] [{"dimension":1,"id":-4294967295,'
    '"position":{"x":12.34,"y":64.0,"z":-80.56},"uniqueId":"-4294967295","yRot":91.2}]'
)


# Captured from the box's BDS 1.26.52.3 (2026-10-10, an armor stand at spawn): the reply
# is pretty-printed over many lines, and only the first carries the log prefix.
QT_REPLY_126 = [
    "[2026-10-10 20:25:06:737 INFO] Target data: [",
    "   {",
    '      "dimension" : 0,',
    '      "id" : -38654705663,',
    '      "position" : {',
    '         "x" : 0.50,',
    '         "y" : 113.4060516357422,',
    '         "z" : 0.50',
    "      },",
    '      "uniqueId" : "-38654705663",',
    '      "yRot" : 0.0',
    "   }",
    "]",
    "",
]


def test_the_real_multi_line_querytarget_reply_parses() -> None:
    assert server.parse_querytarget(QT_REPLY_126) == {
        "x": 0.5,
        "y": 113.4,
        "z": 0.5,
        "dim": "overworld",
        "yaw": 0.0,
    }
    assert server.parse_querytarget(["[x ERROR] No targets matched selector"]) is None


def test_a_querytarget_reply_becomes_a_position() -> None:
    assert server.parse_querytarget([QT_LINE]) == {
        "x": 12.3,
        "y": 64.0,
        "z": -80.6,
        "dim": "nether",
        "yaw": 91.2,
    }
    for junk in ([], ["No targets matched selector"], ["[{not json"], ["[{}]"]):
        assert server.parse_querytarget(junk) is None


def test_positions_are_kept_only_after_a_real_move() -> None:
    rig = _world_rig(running=True)
    rig.bds.state = "running"
    rig.bds.players = {"Steve42": {"xuid": "111"}}
    at = {"x": 0.0}

    def command(c: str, **_k: Any) -> list[str]:
        assert c == 'querytarget "Steve42"'
        return [
            '[x INFO] [{"dimension":0,"position":'
            f'{{"x":{at["x"]},"y":64,"z":0}},"yRot":0}}]'
        ]

    rig.bds.command = command  # type: ignore[attr-defined]
    assert rig.sample_positions() == 1
    at["x"] = 2.0  # under TRACK_MIN_MOVE: standing about costs nothing
    assert rig.sample_positions() == 0
    at["x"] = 9.0
    assert rig.sample_positions() == 1
    got = rig.track_after(0)
    assert [(t["x"], t["xuid"], t["world"], t["dim"]) for t in got] == [
        (0.0, "111", "world", "overworld"),
        (9.0, "111", "world", "overworld"),
    ]
    assert rig.track_after(got[0]["id"]) == [got[1]]
    rig.maintenance = True  # a world operation owns the console
    assert rig.sample_positions() == 0


def test_a_server_start_forgets_the_bots_body(tmp_path: Path) -> None:
    # A simulated player never outlives its server: no phantom JB-Bot after a restart.
    b = bds.Bds(tmp_path)
    s = b.bot.issue("spawn")
    b.bot.offer(json.dumps({"ev": "bot", "id": s, "status": "done", "entity": "-77"}))
    assert b.bot.entity == "-77"
    b._record("[x INFO] Server started.")
    assert b.bot.entity is None
    rig = _world_rig(running=True)
    rig.bds.state = "running"
    rig.bds.command = lambda c, **_k: []  # type: ignore[attr-defined]
    t = rig.bot.issue("spawn")
    rig.bot.offer(json.dumps({"ev": "bot", "id": t, "status": "done", "entity": "-9"}))
    rig.sample_positions()
    assert [p["name"] for p in rig._bot_player()] == [server.BOT_PLAYER]
    rig.bot.lost("the server restarted")
    rig.sample_positions()
    assert rig._bot_player() == []
    assert [k for k, *_ in rig.bds.noted] == ["join", "leave"]


def test_the_pack_reports_deaths_and_respawns_as_events(tmp_path: Path) -> None:
    b = bds.Bds(tmp_path)
    b.world = "slot2"
    b._record("[x INFO] Player connected: Steve42, xuid: 111")
    b._record(
        '[Scripting] [jbrain] {"ev":"death","name":"Steve42","dim":"overworld",'
        '"x":1.5,"y":64,"z":-3,"cause":"fall","killer":null}'
    )
    b._record(
        '[Scripting] [jbrain] {"ev":"respawn","name":"Steve42","x":0,"y":70,"z":0}'
    )
    b._record('[Scripting] [jbrain] {"ev":"op","name":"Steve42"}')  # unknown: ignored
    b._record("[Scripting] [jbrain] {not json")
    kinds = [(e["kind"], e["xuid"], e["world"]) for e in b.events_after(0)]
    assert kinds == [
        ("join", "111", "slot2"),
        ("death", "111", "slot2"),
        ("respawn", "111", "slot2"),
    ]
    death = b.events_after(1)[0]
    assert (death["cause"], death["x"], death["dim"]) == ("fall", 1.5, "overworld")
    assert "killer" not in death  # null is not a string: dropped, not "None"


def _pack(b: Any, ev: dict[str, Any]) -> None:
    b._record("[Scripting] [jbrain] " + json.dumps(ev))


def test_beacons_and_gates_become_events_type_checked_and_clamped(
    tmp_path: Path,
) -> None:
    """§M26: the map's markers ride the same pipe as deaths, under the world's folder,
    with no xuid (the names in them are matched to the roster by the api)."""
    b = bds.Bds(tmp_path)
    b.world = "slot2"
    beacon = {"ev": "beacon", "op": "on", "dim": "overworld", "x": 60, "y": 72}
    _pack(b, {**beacon, "z": -40, "by": "Mira_P" + "x" * 60})
    _pack(b, {**beacon, "z": -40, "op": "boom"})  # an op it doesn't know
    _pack(b, {**beacon, "z": True})  # a bool is not a coordinate
    _pack(b, {**beacon, "z": 1, "dim": "the_moon"})
    target = {"place": "Tree farm", "dim": "overworld", "x": -160, "y": 68, "z": -140}
    gate = {
        "ev": "gate",
        "op": "opened",
        "id": 1,
        "dim": "overworld",
        "x": 99_000_000,
        "y": 71,
        "z": 14,
        "axis": "x",
        "planter": "BlockyFox",
        "by": "BlockyFox",
        "target": target,
    }
    _pack(b, gate)
    _pack(b, {**gate, "op": "dormant", "target": {**target, "dim": "moon"}})
    _pack(b, {**gate, "axis": "y"})
    _pack(b, {**gate, "id": 0})
    got = b.events_after(0)
    assert [(e["kind"], e.get("op"), e["xuid"], e["world"]) for e in got] == [
        ("beacon", "on", "", "slot2"),
        ("gate", "opened", "", "slot2"),
        ("gate", "dormant", "", "slot2"),
    ]
    on, opened, dormant = got
    assert (on["x"], on["z"], on["dim"]) == (60, -40, "overworld")
    assert on["by"] == ("Mira_P" + "x" * 60)[: bds.MARKER_TEXT_MAX]
    assert opened["x"] == bds.COORD_MAX  # clamped to the world border
    assert opened["target"] == target
    assert dormant["target"] is None  # a target in no known dimension is no target


def test_snapshots_carry_every_valid_record_and_say_when_cut(tmp_path: Path) -> None:
    b = bds.Bds(tmp_path)
    good = {"dim": "nether", "x": -3, "y": 40, "z": 9, "by": ""}
    _pack(b, {"ev": "beacons", "all": [good, {"dim": "nether", "x": "1"}, 7]})
    many = [{**good, "x": i} for i in range(bds.SNAPSHOT_MAX + 5)]
    _pack(b, {"ev": "beacons", "all": many})
    _pack(b, {"ev": "gates", "all": "nope"})
    _pack(
        b,
        {
            "ev": "gates",
            "all": [
                {"id": 2, "dim": "overworld", "x": 1, "y": 2, "z": 3, "axis": "z"},
                {"id": 3, "dim": "overworld", "x": 1, "y": 2, "z": 3},
            ],
        },
    )
    first, cut, gates = b.events_after(0)
    assert first["all"] == [good] and first["truncated"] is False
    assert len(cut["all"]) == bds.SNAPSHOT_MAX and cut["truncated"] is True
    assert gates["kind"] == "gates"
    assert gates["all"] == [
        {
            "id": 2,
            "dim": "overworld",
            "x": 1,
            "y": 2,
            "z": 3,
            "axis": "z",
            "planter": "",
            "target": None,
        }
    ]


def test_spawn_points_become_events_under_the_connected_xuid(tmp_path: Path) -> None:
    """§M8, beds: a respawn point rides the death pipe — the kind and dimension from
    their lists, coordinates clamped, the name cut — filed under the xuid BDS logged
    when that name connected; `none` carries no place."""
    b = bds.Bds(tmp_path)
    b.world = "slot2"
    b._record("[x INFO] Player connected: BlockyFox, xuid: 111")
    bed = {"ev": "spawnpoint", "player": "BlockyFox", "kind": "bed", "dim": "overworld"}
    _pack(b, {**bed, "x": 70, "y": 64, "z": 40})
    _pack(b, {**bed, "kind": "anchor", "dim": "nether", "x": 9e12, "y": 71, "z": -40.7})
    _pack(b, {"ev": "spawnpoint", "player": "  BlockyFox ", "kind": "none", "x": 1})
    _pack(b, {**bed, "kind": "other", "player": "Q" * 80, "x": 1, "y": 2, "z": 3})
    _pack(b, {**bed, "kind": "sofa", "x": 1, "y": 2, "z": 3})  # a kind it doesn't know
    _pack(b, {**bed, "dim": "the_moon", "x": 1, "y": 2, "z": 3})
    _pack(b, {**bed, "x": 1, "y": 2})  # a bed needs a whole block
    _pack(b, {**bed, "x": True, "y": 2, "z": 3})
    _pack(b, {**bed, "player": "", "x": 1, "y": 2, "z": 3})
    _pack(b, {**bed, "player": 7, "x": 1, "y": 2, "z": 3})
    got = [e for e in b.events_after(0) if e["kind"] == "spawnpoint"]
    assert [(e["name"], e["xuid"], e["world"], e["spawn"]) for e in got] == [
        ("BlockyFox", "111", "slot2", "bed"),
        ("BlockyFox", "111", "slot2", "anchor"),
        ("BlockyFox", "111", "slot2", "none"),
        ("Q" * bds.PLAYER_MAX, "", "slot2", "other"),
    ]
    bed_, anchor, none, other = got
    assert (bed_["dim"], bed_["x"], bed_["y"], bed_["z"]) == ("overworld", 70, 64, 40)
    assert (anchor["dim"], anchor["x"], anchor["z"]) == ("nether", bds.COORD_MAX, -40)
    assert set(none) - {"id", "at", "kind", "name", "xuid", "world"} == {"spawn"}
    assert other["dim"] == "overworld" and "player" not in other


def test_an_unread_spawn_point_is_passed_on_as_unknown(tmp_path: Path) -> None:
    """The pack couldn't read the blocks at a point it hadn't seen this session (a join
    far from home): `unknown`, with its place, for the api to judge against its rows."""
    b = bds.Bds(tmp_path)
    b._record("[x INFO] Player connected: BlockyFox, xuid: 111")
    point = {"ev": "spawnpoint", "player": "BlockyFox", "dim": "overworld"}
    _pack(b, {**point, "kind": "unknown", "x": 70, "y": 64, "z": 40})
    _pack(b, {**point, "kind": "unknown", "x": 70, "y": 64})  # needs its whole block
    (got,) = [e for e in b.events_after(0) if e["kind"] == "spawnpoint"]
    assert (got["spawn"], got["x"], got["z"], got["xuid"]) == ("unknown", 70, 40, "111")


def test_scans_become_events_type_checked_and_clamped(tmp_path: Path) -> None:
    """§M25 on the map: a Tricorder scan's lines ride the M26 pipe — op and dimension
    from their lists, coordinates clamped, the label cut, at most eight block ids, and
    a `found` only with a whole block."""
    b = bds.Bds(tmp_path)
    b.world = "slot2"
    ids = ["minecraft:diamond_ore", "minecraft:deepslate_diamond_ore"]
    scan = {"ev": "scan", "player": "BlockyFox", "label": "diamond", "ids": ids}
    _pack(b, {**scan, "op": "set"})
    _pack(b, {**scan, "op": "found", "dim": "overworld", "x": 41, "y": -58, "z": -79})
    _pack(b, {**scan, "op": "found", "dim": "the_moon", "x": 1, "y": 2, "z": 3})
    _pack(b, {**scan, "op": "found", "dim": "overworld", "x": 1, "y": 2})
    _pack(b, {**scan, "op": "found", "dim": "nether", "x": -9e9, "y": 2, "z": 3})
    _pack(b, {**scan, "op": "boom"})  # an op it doesn't know
    _pack(b, {**scan, "op": "none", "player": ""})  # nobody's
    _pack(b, {**scan, "op": "none", "player": 7})
    _pack(
        b,
        {
            **scan,
            "op": "none",
            "label": "x" * 80,
            "player": "  Mira_P  ",
            "ids": [*(f"minecraft:b{i}" for i in range(12)), "bad id!", 3],
        },
    )
    _pack(b, {"ev": "scan", "op": "stop", "player": "BlockyFox", "label": "ignored"})
    got = b.events_after(0)
    assert [(e["kind"], e["op"], e["xuid"], e["world"]) for e in got] == [
        ("scan", "set", "", "slot2"),
        ("scan", "found", "", "slot2"),
        ("scan", "found", "", "slot2"),
        ("scan", "none", "", "slot2"),
        ("scan", "stop", "", "slot2"),
    ]
    set_, found, far, none, stop = got
    assert (set_["player"], set_["label"], set_["ids"]) == ("BlockyFox", "diamond", ids)
    assert "dim" not in set_
    assert (found["dim"], found["x"], found["y"], found["z"]) == (
        "overworld",
        41,
        -58,
        -79,
    )
    assert far["x"] == -bds.COORD_MAX
    assert none["player"] == "Mira_P"
    assert none["label"] == "x" * bds.MARKER_TEXT_MAX
    assert none["ids"] == [f"minecraft:b{i}" for i in range(bds.SCAN_IDS_MAX)]
    assert set(stop) - {"id", "at", "kind", "name", "xuid", "world"} == {"op", "player"}


def test_the_scans_snapshot_keeps_the_valid_ones_and_says_when_cut(
    tmp_path: Path,
) -> None:
    b = bds.Bds(tmp_path)
    good = {"player": "BlockyFox", "label": "diamond", "ids": ["minecraft:diamond_ore"]}
    _pack(b, {"ev": "scans", "all": [good, {"label": "no player"}, 7]})
    many = [{**good, "player": f"P{i}"} for i in range(bds.SNAPSHOT_MAX + 3)]
    _pack(b, {"ev": "scans", "all": many})
    _pack(b, {"ev": "scans", "all": "nope"})
    first, cut = b.events_after(0)
    assert first["kind"] == "scans"
    assert first["all"] == [good] and first["truncated"] is False
    assert len(cut["all"]) == bds.SNAPSHOT_MAX and cut["truncated"] is True


def test_a_dave_question_is_an_event_filed_under_the_connected_xuid(
    tmp_path: Path,
) -> None:
    """The in-game door (§M5): the pack's `dave` line becomes one event carrying the
    asker's place and bed, under the xuid BDS logged at connect, never the line's."""
    b = bds.Bds(tmp_path)
    b._record("[x INFO] Player connected: Steve 42, xuid: 111")
    b._record(
        '[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","xuid":"999",'
        '"text":"Dave, point me home","x":10.5,"y":64,"z":-3,"dim":"overworld",'
        '"spawn":{"x":1,"y":70,"z":2,"dim":"overworld"}}'
    )
    b._record(
        '[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","text":"'
        + "x" * 400
        + '","x":1,"y":2,"z":3,"dim":"nether","spawn":{"x":true}}'
    )
    # Nobody to answer: an empty question, and a name that never connected.
    b._record('[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","text":"  "}')
    b._record('[Scripting] [jbrain] {"ev":"dave","name":"Ghost","text":"hi"}')
    asks = [e for e in b.events_after(0) if e["kind"] == "dave"]
    assert len(asks) == 2
    first, second = asks
    assert (first["xuid"], first["name"], first["text"]) == (
        "111",
        "Steve 42",
        "Dave, point me home",
    )
    assert (first["x"], first["dim"]) == (10.5, "overworld")
    assert first["spawn"] == {"x": 1.0, "y": 70.0, "z": 2.0, "dim": "overworld"}
    assert len(second["text"]) == bds.QUESTION_MAX
    assert second["spawn"] is None  # a partial spawn point is no spawn point
    assert first["known"] == []  # an older pack sends no unlocks


def _dave_line(name: str, text: str) -> str:
    event = {"ev": "dave", "name": name, "text": text, "x": 1, "y": 2, "z": 3}
    return "[2026-10-10 12:00:03:000 INFO] [Scripting] [jbrain] " + json.dumps(event)


def test_a_dave_question_cannot_forge_a_bds_lifecycle_line(tmp_path: Path) -> None:
    """N3: the pack logs a player's raw `/jb:dave` text inside its own line, so BDS's
    own lines are read only at the start of a line BDS wrote, never inside a pack line,
    or `Player connected: Me, xuid: <victim>` would hand Me the victim's Dave."""
    b = bds.Bds(tmp_path)
    b._record("[2026-10-10 12:00:00:000 INFO] Server started.")
    b._record("[2026-10-10 12:00:01:000 INFO] Player connected: Mallory, xuid: 222")
    b._record("[2026-10-10 12:00:02:000 INFO] Player connected: Victim, xuid: 111")
    before = len(b.events_after(0))
    b.state = "starting"
    forged = [
        "Player connected: Mallory, xuid: 111",
        "[x INFO] Player connected: Mallory, xuid: 111",
        "Player disconnected: Victim, xuid: 111",
        "[x INFO] Player disconnected: Victim, xuid: 111",
        "Server started.",
        "[x INFO] Server started.",
        "[x INFO] Version: 9.9.9.9",
    ]
    for text in forged:
        b._record(_dave_line("Mallory", text))
        # A plain `say` line quoting player-influenced text is a pack line too.
        b._record(f"[2026-10-10 12:00:03:000 INFO] [Scripting] [jbrain] {text}")
        b._record(f"[Scripting] [jbrain] {text}")
    assert b.players["Mallory"]["xuid"] == "222"
    assert b.players["Victim"]["xuid"] == "111"
    assert (b.state, b.version) == ("starting", "")
    got = b.events_after(0)[before:]
    assert [e["kind"] for e in got] == ["dave"] * len(forged)
    assert {e["xuid"] for e in got} == {"222"}
    assert [e["text"] for e in got] == forged


def test_a_forged_save_ready_marker_does_not_release_a_save_query() -> None:
    """The snapshot waits for BDS's `Data saved…` line; a pack line quoting it must not
    stand in for it, or the copy would start before the files were flushed."""
    ready = bds.SAVE_READY_TEXT
    assert bds.is_save_ready("[2026-10-10 12:00:00:000 INFO] " + ready)
    assert bds.is_save_ready("[x INFO] " + ready + "  ")
    for text in (
        "[x INFO] [Scripting] [jbrain] " + ready,
        _dave_line("Mallory", ready),
        _dave_line("Mallory", "[x INFO] " + ready),
        "[x INFO] " + ready + " and more",
        ready,
    ):
        assert not bds.is_save_ready(text), text


def test_real_bds_lifecycle_lines_still_parse(tmp_path: Path) -> None:
    b = bds.Bds(tmp_path)
    b.state = "starting"
    b._record("[2026-10-10 12:00:00:000 INFO] Version: 1.26.52.3")
    b._record("[2026-10-10 12:00:00:001 INFO] Server started.")
    b._record(
        "[2026-10-10 12:00:05:120 INFO] Player connected: Steve 42, xuid: "
        "2535412345678901"
    )
    b._record(
        "[2026-10-10 12:00:09:400 INFO] Player Spawned: Steve 42 xuid: "
        "2535412345678901, pfid: 1a2b3c4d5e6f7a8b"
    )
    b._record(
        "[2026-10-10 12:05:00:000 INFO] Player disconnected: Steve 42, xuid: "
        "2535412345678901, pfid: 1a2b3c4d5e6f7a8b"
    )
    assert (b.state, b.version) == ("running", "1.26.52.3")
    assert [(e["kind"], e["name"], e["xuid"]) for e in b.events_after(0)] == [
        ("server_start", "", ""),
        ("join", "Steve 42", "2535412345678901"),
        ("leave", "Steve 42", "2535412345678901"),
    ]
    assert b.players == {}


def test_a_no_log_file_prefixed_lifecycle_line_still_parses(tmp_path: Path) -> None:
    # Some BDS builds prefix lines with "NO LOG FILE! - " when file logging is off.
    b = bds.Bds(tmp_path)
    b._record(
        "NO LOG FILE! - [2026-10-10 12:00:05:120 INFO] Player connected: Al, xuid: 7"
    )
    assert b.players["Al"]["xuid"] == "7"


def test_a_no_log_file_prefixed_pack_event_is_still_read(tmp_path: Path) -> None:
    b = bds.Bds(tmp_path)
    b._record("[x INFO] Player connected: Al, xuid: 7")
    b._record(
        "NO LOG FILE! - [2026-10-10 12:00:03:000 INFO] [Scripting] [jbrain] "
        '{"ev":"death","name":"Al","x":1,"y":2,"z":3,"dim":"overworld"}'
    )
    assert [e["kind"] for e in b.events_after(0)] == ["join", "death"]


def test_a_pack_say_quoting_an_event_is_not_an_event(tmp_path: Path) -> None:
    # The JSON must be the whole pack line: a `say` that ends in a quoted event (e.g. a
    # player-named waypoint) is not filed as that event.
    b = bds.Bds(tmp_path)
    b._record(
        '[x INFO] [Scripting] [jbrain] waypoint set: x [jbrain] {"ev":"dave",'
        '"name":"Victim","text":"hi","x":1,"y":2,"z":3,"dim":"overworld"}'
    )
    assert b.events_after(0) == []


def test_a_dave_question_carries_the_askers_unlocks_bounded(tmp_path: Path) -> None:
    """§M19: the pack's `known` list rides the event as plain short names only."""
    b = bds.Bds(tmp_path)
    b._record("[x INFO] Player connected: Steve 42, xuid: 111")
    junk = ["power_pack", "tricorder", "power_pack", 7, "Not Allowed", "x" * 40]
    b._record(
        '[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","text":"hi","x":1,"y":2,'
        '"z":3,"dim":"overworld","known":' + json.dumps(junk) + "}"
    )
    b._record(
        '[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","text":"hi","x":1,"y":2,'
        '"z":3,"dim":"overworld","known":"tricorder"}'
    )
    b._record(
        '[Scripting] [jbrain] {"ev":"dave","name":"Steve 42","text":"hi","x":1,"y":2,'
        '"z":3,"dim":"overworld","known":'
        + json.dumps([f"k{c}" for c in "abcdefghijklmnopqrst"])
        + "}"
    )
    first, second, third = (e for e in b.events_after(0) if e["kind"] == "dave")
    assert first["known"] == ["power_pack", "tricorder"]
    assert second["known"] == []
    assert len(third["known"]) == bds.KNOWN_MAX


def test_only_the_jbrain_pack_registers_the_dave_command() -> None:
    """Both packs can share a world, and two registrations of one command collide."""
    mc_dir = DEPLOY / "minecraft"
    door = (mc_dir / "jbrain-pack/scripts/main.js").read_text()
    probe = (mc_dir / "probe-pack/scripts/main.js").read_text()
    assert '"jb:dave", "jb:d", "jb:ai"' in door and "getSpawnPoint" in door
    assert "registerCommand" not in probe
    # The engine refuses the whole command past eight parameters (BDS 1.26.52), which
    # would leave players with no door at all.
    words = re.search(r"const WORDS = (\d+);", door)
    assert words is not None and int(words.group(1)) <= 8


def test_a_reset_or_import_marks_the_old_trail_as_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world")
    _make_world("slot2")
    rig = _world_rig()
    rig.slots.update("slot2", seed="777")
    rig.reset_slot("slot2", "same_seed")
    assert rig.bds.replaced == ["slot2"]
    real = bds.Bds(server.SERVER_DIR)
    real.note_world_replaced("slot3")
    (ev,) = real.events_after(0)
    assert (ev["kind"], ev["world"], real.world) == ("world_replaced", "slot3", "world")


def test_every_dimension_is_predicted_once_the_seed_is_known(tmp_path: Path) -> None:
    mapping = sys.modules.get("mapping") or __import__("mapping")
    _make_world("world", CASTLE)
    rig = _world_rig()
    binary = tmp_path / "jbrain-predict"
    binary.write_text("")
    rig._predictor = mapping.Predictor(binary)
    for dim in ("overworld", "nether", "the_end"):
        assert rig.map_info("slot1", dim)["predicted"] is True


def test_map_info_gives_the_overworld_its_world_spawn() -> None:
    _make_world("world", _level_dat(RandomSeed=7, SpawnX=32, SpawnY=32767, SpawnZ=-8))
    rig = _world_rig()
    assert rig.map_info("slot1", "overworld")["spawn"] == {"x": 32, "z": -8}
    # The spawn is an Overworld place.
    assert rig.map_info("slot1", "nether")["spawn"] is None


def test_map_routes_check_their_input_and_serve_a_png(tmp_path: Path) -> None:
    mapping = sys.modules.get("mapping") or __import__("mapping")
    _make_world("world")
    rig = _world_rig()
    with pytest.raises(ValueError):
        rig.map_info("slot2", "overworld")  # no world in that slot
    with pytest.raises(ValueError):
        rig.map_info("slot1", "aether")
    with pytest.raises(ValueError):
        rig.map_tile("slot1", "overworld", mapping.MAX_ZOOM + 1, 0, 0)
    with pytest.raises(ValueError):
        rig.map_tile("slot1", "overworld", 0, 0, 0, layer="height")
    info = rig.map_info("slot1", "overworld")
    assert info["extent"] is None and info["tile_blocks"] == 256  # empty db: all fog
    assert info["predicted"] is False  # no level.dat seed and no binary in the test rig
    assert info["spawn"] is None  # and no spawn either
    png = rig.map_tile("slot1", "overworld", 0, 0, 0)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert (
        rig.map_tile("slot1", "overworld", 0, 0, 0) is png
    )  # cached until files change
    # Each layer is its own tile: switching layers never serves the other's picture.
    assert rig.map_tile("slot1", "overworld", 0, 0, 0, layer="biomes") is not png
    # A true-color draw in progress never holds up the Biomes tile shown under it.
    with rig._surface_lock:
        under = rig.map_tile("slot1", "overworld", 0, 1, 0, layer="biomes")
    assert under[:8] == png[:8]
    # A true-color tile drawn from a world re-read meanwhile is served, not kept.
    index = rig._map_index["world"]
    # The module the sidecar loaded, whichever test file ran first.
    real_tile = server.mapping.tile

    def reread_meanwhile(*args: object) -> bytes:
        index._signature = ("moved",)
        return real_tile(*args)

    server.mapping.tile = reread_meanwhile
    try:
        drawn = rig.map_tile("slot1", "overworld", 0, 2, 0)
    finally:
        server.mapping.tile = real_tile
    assert drawn[:8] == png[:8]
    assert not any(k[3] == 2 for k in rig._tiles)


def test_a_tile_with_crossed_ground_is_its_own_tile() -> None:
    """The api sends the chunks players crossed (Bedrock may never have saved them):
    the same tile with more ground crossed is a different picture, never the cached
    one."""
    mapping = sys.modules.get("mapping") or __import__("mapping")
    _make_world("world")
    rig = _world_rig()
    bits = bytearray(32)
    bits[0] = 1  # chunk (0, 0)
    crossed = base64.urlsafe_b64encode(zlib.compress(bytes(bits))).decode()
    plain = rig.map_tile("slot1", "overworld", 0, 0, 0)
    marked = rig.map_tile("slot1", "overworld", 0, 0, 0, visited=crossed)
    assert marked is not plain
    assert rig.map_tile("slot1", "overworld", 0, 0, 0, visited=crossed) is marked
    assert rig.map_tile("slot1", "overworld", 0, 0, 0) is plain
    with pytest.raises(ValueError):  # a zoom-0 bitmap for a zoom-1 tile
        rig.map_tile("slot1", "overworld", 1, 0, 0, visited=crossed)
    with pytest.raises(ValueError):
        rig.map_tile("slot1", "overworld", 0, 0, 0, visited="garbage!")
    assert mapping.decode_visited(crossed, 16) == {(0, 0)}


def test_a_point_is_explored_ground_the_survey_or_unknown() -> None:
    mapping = sys.modules.get("mapping") or __import__("mapping")
    _make_world("world")
    rig = _world_rig()
    assert rig.map_point("slot1", "overworld", 5, 5)["source"] == "unknown"
    with pytest.raises(ValueError):
        rig.map_point("slot1", "aether", 0, 0)

    class Survey:
        def grid(self, seed: str, dim: int, x: int, z: int, n: int, step: int):
            assert (seed, dim, n, step) == ("42", 0, 1, 1)
            return {(x, z): (130, 192)}

    rig._predictor = Survey()
    rig._map_seed["world"] = "42"
    got = rig.map_point("slot1", "overworld", 100, -7)
    assert (got["source"], got["biome"], got["biome_id"]) == (
        "survey",
        "Cherry Grove",
        "minecraft:cherry_grove",
    )
    assert got["y"] == 130 + mapping.floor_of(0) - 1  # the top block, not the air above


def test_nearby_asks_the_running_server_for_each_structure_kind() -> None:
    rig = _world_rig()
    with pytest.raises(RuntimeError):
        rig.map_nearby("overworld", 0, 0)  # a stopped server has no world to search
    rig.bds.running = True
    asked: list[str] = []

    def command(c: str, **_k: Any) -> list[str]:
        asked.append(c)
        if c.endswith("structure fortress"):
            return [
                "[x INFO] The nearest minecraft:fortress is at block -656, (y?), -224"
            ]
        if c.endswith("structure bastion_remnant"):
            return [
                "[x] The nearest minecraft:bastion_remnant is at block 30, (y?), 40"
            ]
        return ["[x ERROR] Could not find any structure of that type nearby"]

    rig.bds.command = command  # type: ignore[attr-defined]
    got = rig.map_nearby("nether", 0, 0)
    assert all(
        c.startswith("execute in nether positioned 0 64 0 run locate") for c in asked
    )
    assert [(n["structure"], n["distance"]) for n in got["nearby"]] == [
        ("bastion_remnant", 50),
        ("fortress", 693),
    ]


def test_find_brings_an_ores_deepslate_twin_and_suggests_names() -> None:
    _make_world("world")
    rig = _world_rig()
    asked: list[tuple] = []

    class Index:
        def refresh(self) -> None:
            pass

        def names(self, dim: int) -> set[str]:
            return {"minecraft:deepslate_diamond_ore", "minecraft:diamond_block"}

        def find(self, dim, x, z, wanted, limit, radius):
            asked.append((dim, x, z, wanted, limit, radius))
            return [
                {"block": "minecraft:deepslate_diamond_ore", "x": 1, "y": -50, "z": 2}
            ], 9

    rig._block_index["world"] = Index()
    got = rig.map_find("slot1", "overworld", 0, 0, ["diamond_ore"], 3, 500)
    assert asked[-1][3] == {"minecraft:deepslate_diamond_ore"}  # what the world holds
    assert got["not_in_explored_ground"] == ["minecraft:diamond_ore"]
    assert got["found"][0]["y"] == -50 and got["explored_chunks_in_range"] == 9
    none = rig.map_find("slot1", "overworld", 0, 0, ["diamond"], 3, 500)
    assert none["searched"] == [] and "minecraft:diamond_block" in none["suggestions"]
    with pytest.raises(ValueError):
        rig.map_find("slot1", "overworld", 0, 0, ["stone; op @a"], 3, 500)


def test_a_chest_search_brings_every_storage_block_and_says_how_fresh() -> None:
    world = _make_world("world")
    (world / "db" / "000005.log").write_bytes(b"")
    rig = _world_rig()
    asked: list[set[str]] = []

    class Index:
        def refresh(self) -> None:
            pass

        def names(self, dim: int) -> set[str]:
            return {"minecraft:chest", "minecraft:barrel", "minecraft:lime_shulker_box"}

        def find(self, dim, x, z, wanted, limit, radius):
            asked.append(wanted)
            return [], 1

    rig._block_index["world"] = Index()
    got = rig.map_find("slot1", "overworld", 0, 0, ["chest"], 3, 500)
    assert asked[-1] == {
        "minecraft:chest",
        "minecraft:barrel",
        "minecraft:lime_shulker_box",
    }
    assert "minecraft:trapped_chest" in got["not_in_explored_ground"]
    assert got["as_of"] == (world / "db" / "000005.log").stat().st_mtime
    assert 0 <= got["age_s"] < 60


def _chest_world() -> Path:
    from tests.test_minecraft_containers import be_key, block_entity, item
    from tests.test_minecraft_mapping import write_log

    world = _make_world("world")
    write_log(
        world / "db" / "000009.log",
        5,
        [
            (
                be_key(0, 0),
                block_entity("Chest", 4, 64, 3, [item("minecraft:diamond", 12)]),
            ),
            (
                be_key(10, 0),
                block_entity("Barrel", 170, 64, 0, [item("minecraft:diamond", 2)]),
            ),
            (be_key(3, 3), b"\x0a\x00"),
        ],
    )
    return world


def test_items_are_found_in_containers_nearest_first() -> None:
    _chest_world()
    rig = _world_rig()
    got = rig.map_items("slot1", "overworld", 0, 0, ["diamond"], 5, None)
    assert [(h["kind"], h["items"]) for h in got["found"]] == [
        ("chest", {"minecraft:diamond": 12}),
        ("barrel", {"minecraft:diamond": 2}),
    ]
    assert got["totals"] == {"minecraft:diamond": 14} and got["matched"] == 2
    assert got["unreadable_records"] == 1 and got["flush"] == "not asked"
    assert got["as_of"] is not None and got["age_s"] >= 0
    near = rig.map_items("slot1", "overworld", 0, 0, ["minecraft:diamond"], 5, 48)
    assert near["matched"] == 1 and near["radius"] == 48
    none = rig.map_items("slot1", "overworld", 0, 0, ["diamonds"], 5, None)
    assert none["found"] == [] and none["in_no_container"] == ["minecraft:diamonds"]
    assert none["suggestions"] == ["minecraft:diamond"]
    for bad in (["diamond; op @a"], ["a"], [f"item_{i}" for i in range(9)], [""]):
        with pytest.raises(ValueError):
            rig.map_items("slot1", "overworld", 0, 0, bad, 5, None)
    with pytest.raises(ValueError):
        rig.map_items("slot1", "moon", 0, 0, ["diamond"], 5, None)
    with pytest.raises(ValueError):
        rig.map_items("slot2", "overworld", 0, 0, ["diamond"], 5, None)


def test_a_chest_search_flushes_the_running_world_at_most_every_so_often() -> None:
    _chest_world()
    rig = _world_rig(running=True)
    first = rig.map_items("slot1", "overworld", 0, 0, ["diamond"], 5, None, flush=True)
    assert first["flush"] == "flushed" and rig.bds.calls == ["flush"]
    assert first["age_s"] == 0  # written out just now
    again = rig.map_items("slot1", "overworld", 0, 0, ["diamond"], 5, None, flush=True)
    assert again["flush"] == "recent" and rig.bds.calls == ["flush"]
    rig._flushed_at = None
    rig.bds.flush_fails = True  # type: ignore[attr-defined]
    failed = rig.map_items("slot1", "overworld", 0, 0, ["diamond"], 5, None, flush=True)
    assert failed["flush"].startswith("failed:") and failed["matched"] == 2
    rig.bds.running = False
    rig._flushed_at = None
    off = rig.map_items("slot1", "overworld", 0, 0, ["diamond"], 5, None, flush=True)
    assert off["flush"] == "not running"


def test_the_items_route_checks_its_numbers_and_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    httpd, get = _serve(monkeypatch, "t")
    _chest_world()
    try:
        auth = "Bearer t"
        assert get("/map/items?x=0&z=0&items=diamond", auth) == 200
        assert get("/map/items?x=0&z=0&items=diamond&radius=48&limit=99", auth) == 200
        assert get("/map/items?x=a&z=0&items=diamond", auth) == 400
        assert get("/map/items?x=0&z=0&items=diamond&radius=far", auth) == 400
        assert get("/map/items?x=0&z=0&items=op%20@a", auth) == 400
        assert get("/map/items?x=0&z=0", auth) == 400
    finally:
        httpd.shutdown()


def test_a_stock_count_adds_up_the_containers_around_several_points() -> None:
    _chest_world()
    rig = _world_rig()
    got = rig.map_stock("slot1", "overworld", [(0, 0), (170, 0)], ["diamond"], 48)
    assert got["totals"] == {"minecraft:diamond": 14} and got["containers"] == 2
    assert [c["totals"] for c in got["centres"]] == [
        {"minecraft:diamond": 12},
        {"minecraft:diamond": 2},
    ]
    assert got["flush"] == "not asked" and got["age_s"] >= 0
    alone = rig.map_stock("slot1", "overworld", [(0, 0)], ["diamond"], 48)
    assert alone["totals"] == {"minecraft:diamond": 12}
    for bad in (
        ([], ["diamond"]),
        ([(0, 0)] * 102, ["diamond"]),
        ([(99_999_999, 0)], ["diamond"]),
        ([(0, 0)], ["op @a"]),
    ):
        with pytest.raises(ValueError):
            rig.map_stock("slot1", "overworld", bad[0], bad[1], 48)
    with pytest.raises(ValueError):
        rig.map_stock("slot1", "moon", [(0, 0)], ["diamond"], 48)


def test_the_stock_route_reads_its_points(monkeypatch: pytest.MonkeyPatch) -> None:
    httpd, get = _serve(monkeypatch, "t")
    _chest_world()
    try:
        auth = "Bearer t"
        assert get("/map/stock?centres=0,0;170,0&items=diamond", auth) == 200
        assert get("/map/stock?centres=0,0&items=diamond&radius=9999", auth) == 200
        assert get("/map/stock?centres=0&items=diamond", auth) == 400
        assert get("/map/stock?centres=a,b&items=diamond", auth) == 400
        assert get("/map/stock?items=diamond", auth) == 400
        assert get("/map/stock?centres=0,0", auth) == 400
    finally:
        httpd.shutdown()


def test_an_installed_test_kit_is_refreshed_on_every_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    monkeypatch.setattr(server, "OVERRIDES", tmp_path / "properties.json")
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    world = tmp_path / "server" / "worlds" / "world"
    world.mkdir(parents=True)
    rig._start()
    assert not (
        world / "behavior_packs" / "jbrain_probe"
    ).exists()  # never added unasked

    rig.probe_pack(True)
    stale = world / "behavior_packs" / "jbrain_probe" / "scripts" / "main.js"
    stale.write_text("// an older image's kit")
    rig._start()
    assert stale.read_text() != "// an older image's kit"  # the image's copy again
    rp = json.loads((world / "world_resource_packs.json").read_text())
    assert [p["pack_id"] for p in rp] == [JBRAIN_RP_ID]  # listed once, not appended


def test_every_world_gets_the_jbrain_resource_pack_and_clients_must_take_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """§3c rule 2: the items' icons go into every world the box loads, beside the
    behavior pack, and BDS pushes them on join; the kit's old copy comes out."""
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    rig = server.Rig(env={})
    rig.bds = _FakeBds()  # type: ignore[assignment]
    world = tmp_path / "server" / "worlds" / "world"
    old = world / "resource_packs" / "jbrain_probe"
    old.mkdir(parents=True)
    (world / "world_resource_packs.json").write_text(
        json.dumps([{"pack_id": OLD_PROBE_RP_ID, "version": [1, 0, 0]}])
    )
    monkeypatch.setattr(rig, "_apply_rules_when_up", lambda folder: None)
    rig._start()
    rp = json.loads((world / "world_resource_packs.json").read_text())
    assert rp == [{"pack_id": JBRAIN_RP_ID, "version": JBRAIN_RP_VERSION}]
    assert not old.exists()
    icons = world / "resource_packs" / "jbrain" / "textures" / "items"
    assert sorted(p.name for p in icons.iterdir()) == [
        "power_pack.png",
        "replicator.png",
        "replicator_programmed.png",
        "tricorder.png",
        "wormhole_seed.png",
    ]
    assert rig.properties()["texturepacks-required"] == "true"
    rig._start()  # a second start replaces, never duplicates
    assert len(json.loads((world / "world_resource_packs.json").read_text())) == 1


def _running_rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(server, "SERVER_DIR", tmp_path / "server")
    rig = server.Rig(env={})
    fake = _FakeBds()
    fake.state = "running"  # type: ignore[attr-defined]
    sent: list[str] = []

    def command(c: str, **_k: Any) -> list[str]:
        sent.append(c)
        return []

    fake.command = command  # type: ignore[method-assign]
    rig.bds = fake  # type: ignore[assignment]
    (tmp_path / "server" / "worlds" / "world").mkdir(parents=True)
    return rig, sent


def test_the_power_pack_switch_is_off_by_default_and_applies_live(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, sent = _running_rig(monkeypatch, tmp_path)
    assert rig.slots.get("slot1")["power_pack_keep"] is False  # a vanilla world
    out = rig.set_power_pack("slot1", True)
    assert out["power_pack_keep"] is True and out["applies"] == "now"
    assert sent == [
        "gamerule keepInventory true",
        'scriptevent jb:config {"power_pack_keep": true,'
        ' "power_pack_transport": true, "wreck": false}',
    ]
    sent.clear()
    out = rig.set_power_pack("slot1", False)
    # Off hands the rule back (the owner's choice, or vanilla's off), saved for later.
    assert sent == [
        "gamerule keepInventory false",
        'scriptevent jb:config {"power_pack_keep": false,'
        ' "power_pack_transport": true, "wreck": false}',
    ]
    assert rig.slots.get("slot1")["rules"] == {"keepInventory": False}
    with pytest.raises(ValueError):
        rig.set_power_pack("slot1", "yes")


def test_an_owners_saved_keep_inventory_survives_the_charm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, sent = _running_rig(monkeypatch, tmp_path)
    rig.slots.update("slot2", rules={"keepInventory": True, "pvp": False})
    out = rig.set_power_pack("slot2", True)
    assert out["applies"] == "next load" and sent == []  # not the loaded world
    rig.set_power_pack("slot2", False)
    assert rig.slots.get("slot2")["rules"] == {"keepInventory": True, "pvp": False}


def test_turning_the_charm_off_returns_to_the_value_it_was_turned_on_over(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An import whose file kept inventory has no saved choice, only what it last
    loaded with; the switch pins that on the way in, so off hands back On, not Off."""
    rig, _sent = _running_rig(monkeypatch, tmp_path)
    known = {**worlds.DEFAULT_RULES, "keepInventory": True}
    rig.slots.update("slot2", rules={}, rules_known=known)
    assert rig.rules_view("slot2")["rules"]["keepInventory"] is True
    rig.set_power_pack("slot2", True)
    assert rig.slots.get("slot2")["rules"] == {"keepInventory": True}
    rig.set_power_pack("slot2", True)  # again: the held value never becomes the choice
    rig.set_power_pack("slot2", False)
    assert rig.slots.get("slot2")["rules"] == {"keepInventory": True}
    assert rig.rules_view("slot2")["rules"]["keepInventory"] is True


def test_a_second_switch_on_does_not_overwrite_the_saved_choice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, _sent = _running_rig(monkeypatch, tmp_path)
    rig.slots.update("slot2", rules={})
    rig.set_power_pack("slot2", True)
    # The view now reads the held True; a repeat on must not capture it as the choice.
    rig.slots.update("slot2", rules={}, rules_known={"keepInventory": True})
    rig.set_power_pack("slot2", True)
    assert rig.slots.get("slot2")["rules"] == {}


def test_keep_inventory_is_managed_by_the_charm_while_it_is_on(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The rules editor can't contradict the switch: keepInventory reads as managed,
    shows on, and a change to it is refused; other rules still change."""
    rig, _sent = _running_rig(monkeypatch, tmp_path)
    rig.set_power_pack("slot2", True)
    view = rig.rules_view("slot2")
    assert view["managed"] == {"keepInventory": True}
    assert view["rules"]["keepInventory"] is True
    assert "keepInventory" in view["pending"]  # not loaded: applies on its next load
    with pytest.raises(ValueError, match="managed by the Power Pack charm"):
        rig.set_rules("slot2", {"keepInventory": False})
    rig.set_rules("slot2", {"pvp": False})
    rig.set_power_pack("slot2", False)
    assert rig.rules_view("slot2")["managed"] == {}
    rig.set_rules("slot2", {"keepInventory": True})


def test_every_start_tells_the_pack_the_switch_after_the_rules(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, sent = _running_rig(monkeypatch, tmp_path)
    started: list[threading.Thread] = []
    real = threading.Thread

    def thread(*a: Any, **k: Any) -> threading.Thread:
        t = real(*a, **k)
        started.append(t)
        return t

    monkeypatch.setattr(server.threading, "Thread", thread)
    rig.slots.update("slot1", rules={"pvp": False})
    rig._apply_rules_when_up("world")
    started[-1].join(5)
    assert sent == [
        "gamerule pvp false",
        'scriptevent jb:config {"power_pack_keep": false,'
        ' "power_pack_transport": true, "wreck": false}',
    ]
    sent.clear()
    rig.slots.update("slot1", power_pack_keep=True)
    rig._apply_rules_when_up("world")
    started[-1].join(5)
    assert sent == [
        "gamerule pvp false",
        "gamerule keepInventory true",
        'scriptevent jb:config {"power_pack_keep": true,'
        ' "power_pack_transport": true, "wreck": false}',
    ]


def test_an_imported_world_starts_with_the_switch_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig, _sent = _running_rig(monkeypatch, tmp_path)
    rig.slots.update("slot2", power_pack_keep=True)
    rig._adopt("slot2", power_pack_keep=False)
    assert rig.slots.get("slot2")["power_pack_keep"] is False
    with pytest.raises(ValueError):
        rig.slots.update("slot2", power_pack_keep="on")


def _locating_console(asked: list[str]):
    """A console whose `locate` answers depend on where it is asked from: a village
    per 1000-block cell (so a sweep finds several), one fortress, no End city."""

    def command(c: str, **_k: Any) -> list[str]:
        asked.append(c)
        words = c.split()
        x, z, kind = int(words[4]), int(words[6]), words[-1]
        if kind == "village":
            vx, vz = round(x / 1000) * 1000 + 40, round(z / 1000) * 1000 - 8
            return [
                f"[x INFO] The nearest minecraft:village is at block {vx}, (y?), {vz}"
            ]
        if kind == "fortress":
            return [
                "[x INFO] The nearest minecraft:fortress is at block -656, (y?), -224"
            ]
        return ["[x ERROR] Could not find any structure of that type nearby"]

    return command


def _wait_swept(rig) -> dict:
    # A wall-clock deadline, not a fixed number of polls: on a loaded runner the sweep's
    # thread can take seconds to get scheduled, and 200 short polls ran out first.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        view = rig.sweep_view()
        if view["state"] != "running":
            return view
        time.sleep(0.02)
    raise AssertionError("the sweep never finished")


def test_a_structure_sweep_is_saved_and_answers_with_the_server_stopped() -> None:
    _make_world("world")
    rig = _world_rig(running=True)
    asked: list[str] = []
    console, answered = _locating_console(asked), threading.Event()

    def held(*args: Any, **kwargs: Any) -> Any:
        # The sweep's own thread can finish before its start is even reported.
        assert answered.wait(30)
        return console(*args, **kwargs)

    rig.bds.command = held  # type: ignore[attr-defined]
    started = rig.sweep_structures("slot1")
    answered.set()
    assert started["state"] == "running" and started["total"] > 0
    done = _wait_swept(rig)
    assert done["state"] == "done"
    assert (
        asked[0]
        == "execute in overworld positioned 0 64 0 run locate structure village"
    )
    assert any(c.startswith("execute in the_end positioned") for c in asked)

    rig.bds.running = False
    over = rig.map_structures("slot1", "overworld")
    villages = {
        (s["x"], s["z"]) for s in over["structures"] if s["structure"] == "village"
    }
    assert (40, -8) in villages and len(villages) > 1  # one per cell, each kept once
    assert over["stale"] is None and over["swept_at"]
    nether = rig.map_structures("slot1", "nether")["structures"]
    assert nether == [{"structure": "fortress", "x": -656, "z": -224}]
    assert rig.map_structures("slot1", "the_end")["structures"] == []
    with pytest.raises(RuntimeError):
        rig.sweep_structures("slot1")  # a stopped server can't be asked


def test_only_the_loaded_world_is_swept_and_a_new_seed_forgets_the_old_sweep() -> None:
    _make_world("world")
    _make_world("slot2")
    rig = _world_rig(running=True)
    with pytest.raises(RuntimeError):
        rig.sweep_structures("slot2")
    with pytest.raises(ValueError):
        rig.map_structures("slot1", "aether")
    rig.bds.command = _locating_console([])  # type: ignore[attr-defined]
    rig.sweep_structures("slot1")
    assert _wait_swept(rig)["state"] == "done"
    rig.bds.running = False
    rig._map_seed["world"] = "a different seed"  # a reset to a new seed, say
    got = rig.map_structures("slot1", "overworld")
    assert got["structures"] == [] and got["stale"] == "the world changed"


def test_a_stale_sweep_restarts_itself_when_viewed_and_a_failure_backs_off() -> None:
    _make_world("world")
    rig = _world_rig(running=True)

    def broken(c: str, **_k: Any) -> list[str]:
        raise server.bds.ConsoleError("the server is not running")

    rig.bds.command = broken  # type: ignore[attr-defined]
    first = rig.map_structures("slot1", "overworld")
    assert first["stale"] == "never searched"
    failed = _wait_swept(rig)
    assert failed["state"] == "failed" and "not running" in failed["error"]
    asked: list[str] = []
    rig.bds.command = _locating_console(asked)  # type: ignore[attr-defined]
    rig.map_structures("slot1", "overworld")
    assert asked == []  # a fresh failure isn't retried on every view
    rig._sweep["failed_at"] = time.time() - server.SWEEP_RETRY_S - 1
    rig.map_structures("slot1", "overworld")
    assert _wait_swept(rig)["state"] == "done" and asked


def test_the_power_pack_switch_route(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error
    import urllib.request

    httpd, _get = _serve(monkeypatch, "s3cret")

    def post(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/worlds/slot2/power-pack",
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer s3cret"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        code, got = post({"on": True})
        assert code == 200 and got["power_pack_keep"] is True
        assert got["applies"] == "next load"
        assert post({"on": "yes"})[0] == 400
        assert post({})[0] == 400
    finally:
        httpd.shutdown()


# ---- the public address, for joining from outside ----


@pytest.mark.parametrize(
    ("body", "want"),
    [
        (b"fl=1\nh=1.1.1.1\nip=50.88.136.173\nts=1\n", "50.88.136.173"),
        # Answered from inside the home, or over IPv6: not an address to hand out.
        (b"ip=192.168.1.10\n", None),
        (b"ip=100.72.1.5\n", None),
        (b"ip=2603:9001:ff00:44::1\n", None),
        (b"ip=not-an-ip\n", None),
        (b"<html>captive portal</html>", None),
    ],
)
def test_only_a_public_ipv4_counts_as_the_public_address(
    body: bytes, want: str | None
) -> None:
    assert server.public_ip(lambda: body) == want


def test_a_failed_lookup_is_no_address() -> None:
    def down() -> bytes:
        raise OSError("network is unreachable")

    assert server.public_ip(down) is None


def test_the_watcher_keeps_the_last_address_through_a_failed_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "PUBLIC_IP_S", 0.0)
    rig = server.Rig(env={})
    answers = iter(["50.88.136.173", None])

    def lookup() -> str | None:
        ip = next(answers, None)
        if ip is None:
            rig.stopping = True
        return ip

    server.watch_public_ip(rig, lookup)
    assert rig.public_ip == "50.88.136.173"
    assert rig.status()["public_ip"] == "50.88.136.173"


# ---- Beta APIs in a test world, and the bot's switch (MINECRAFT_BOT_PLAN §B0) ----


def _every_tag() -> bytes:
    """A level.dat with every tag type the reader keeps, a nested list of compounds
    and a name that isn't UTF-8, built by the writer so the round trip is checked both
    ways."""
    root: dict[str, tuple[int, Any]] = {
        "b": (1, -3),
        "s": (2, 300),
        "i": (3, -70000),
        "l": (4, 2**40),
        "f": (5, 0.5),
        "d": (6, -1.25),
        "bytes": (7, [1, -2, 3]),
        "name": (8, "caf\udcc3"),
        "spawns": (9, (10, [{"x": (3, 1)}, {"x": (3, 2), "tag": (8, "a")}])),
        "empty": (9, (1, [])),
        "abilities": (10, {"flySpeed": (5, 0.25), "deep": (10, {"y": (2, 7)})}),
        "ints": (11, [5, -6]),
        "longs": (12, [2**50]),
    }
    return worlds.dump_level_dat(worlds.LevelDat(9, "", root))


def test_the_level_dat_writer_round_trips_byte_for_byte() -> None:
    for data in (CASTLE, _every_tag()):
        level = worlds.parse_level_dat(data)
        assert worlds.dump_level_dat(level) == data
    level = worlds.parse_level_dat(_every_tag())
    assert level.version == 9  # the header's storage version is kept, not assumed
    assert level.root["spawns"] == (
        9,
        (10, [{"x": (3, 1)}, {"x": (3, 2), "tag": (8, "a")}]),
    )
    assert level.root["abilities"][1]["deep"] == (10, {"y": (2, 7)})
    version, length = struct.unpack("<ii", _every_tag()[:8])
    assert (version, length) == (9, len(_every_tag()) - 8)


@pytest.mark.parametrize(
    "bad",
    [
        CASTLE[:-1],  # truncated
        CASTLE + b"\x00",  # trailing bytes
        struct.pack("<ii", 10, 99) + CASTLE[8:],  # header length lies
        b"",
    ],
)
def test_a_level_dat_the_writer_cant_read_whole_is_refused(bad: bytes) -> None:
    with pytest.raises(ValueError):
        worlds.parse_level_dat(bad)
    assert worlds.beta_apis_in(bad) is False


def test_turning_beta_apis_on_writes_the_games_three_tags_and_nothing_else(
    tmp_path: Path,
) -> None:
    (tmp_path / "level.dat").write_bytes(CASTLE)
    before = worlds.world_facts(tmp_path)
    assert worlds.beta_apis(tmp_path) is False
    worlds.set_beta_apis(tmp_path)
    assert worlds.beta_apis(tmp_path) is True
    level = worlds.parse_level_dat((tmp_path / "level.dat").read_bytes())
    assert level.version == 10
    assert level.root["experiments"] == (
        10,
        {
            "gametest": (1, 1),
            "experiments_ever_used": (1, 1),
            "saved_with_toggled_experiments": (1, 1),
        },
    )
    assert worlds.world_facts(tmp_path) == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["level.dat"]  # no .tmp left


def test_an_existing_experiments_compound_keeps_its_other_toggles(
    tmp_path: Path,
) -> None:
    level = worlds.parse_level_dat(CASTLE)
    level.root["experiments"] = (10, {"data_driven_items": (1, 1)})
    (tmp_path / "level.dat").write_bytes(worlds.dump_level_dat(level))
    worlds.set_beta_apis(tmp_path)
    got = worlds.parse_level_dat((tmp_path / "level.dat").read_bytes())
    assert got.root["experiments"][1]["data_driven_items"] == (1, 1)
    assert got.root["experiments"][1]["gametest"] == (1, 1)


def test_an_unreadable_level_dat_is_refused_not_rewritten(tmp_path: Path) -> None:
    (tmp_path / "level.dat").write_bytes(b"junk-not-nbt")
    with pytest.raises(ValueError):
        worlds.set_beta_apis(tmp_path)
    assert (tmp_path / "level.dat").read_bytes() == b"junk-not-nbt"


def _flagged() -> bytes:
    level = worlds.parse_level_dat(CASTLE)
    level.root["experiments"] = (10, {"gametest": (1, 1)})
    return worlds.dump_level_dat(level)


def _test_world(rig: Any, slot: str = "slot4") -> Path:
    rig.create_slot(slot, {"name": "Test 42", "seed": "42", "test": True})
    return _make_world(worlds.folder_of(slot), CASTLE)


def test_beta_apis_go_only_on_a_test_world_with_a_backup_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world", CASTLE)
    rig = _world_rig(running=True)
    with pytest.raises(ValueError, match="isn't a test world"):
        rig.set_experiments("slot1", {"beta_apis": True})
    rig.create_slot("slot3", {"name": "Fresh", "test": True})
    with pytest.raises(ValueError, match="isn't generated"):
        rig.set_experiments("slot3", {"beta_apis": True})
    world = _test_world(rig)
    for body in ({}, {"beta_apis": False}, {"beta_apis": "true"}):
        with pytest.raises(ValueError, match="can't be turned off"):
            rig.set_experiments("slot4", body)
    assert not worlds.beta_apis(world)
    got = rig.set_experiments("slot4", {"beta_apis": True})
    assert got["beta_apis"] is True and worlds.beta_apis(world)
    backups = rig.index.listing("slot4")
    assert [b["label"] for b in backups] == ["pre-experiments"]
    assert not worlds.beta_apis(Path("/nonexistent"))
    rig.set_experiments("slot4", {"beta_apis": True})  # already on: no second backup
    assert len(rig.index.listing("slot4")) == 1
    view = {s["id"]: s for s in rig.worlds_view()["slots"]}
    assert view["slot4"]["beta_apis"] is True and view["slot1"]["beta_apis"] is False
    assert view["slot2"]["beta_apis"] is False  # an empty slot has no level.dat to read


def test_the_loaded_test_world_takes_beta_apis_only_while_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=True)
    world = _test_world(rig, "slot1")
    with pytest.raises(RuntimeError, match="stop the server first"):
        rig.set_experiments("slot1", {"beta_apis": True})
    assert not worlds.beta_apis(world)
    rig.bds.running = False
    assert rig.set_experiments("slot1", {"beta_apis": True})["beta_apis"] is True


def test_a_flagged_world_stays_a_test_world_through_an_owner_edit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig()
    world = _test_world(rig)
    (world / "level.dat").write_bytes(_flagged())
    rig.slots.update("slot4", bot=True)
    rec = rig.update_slot("slot4", {"name": "Bot lab"})
    assert rec["test"] is True and rec["bot"] is True and rec["name"] == "Bot lab"
    (world / "level.dat").write_bytes(CASTLE)  # a plain world: the owner's now
    rec = rig.update_slot("slot4", {"name": "Ours"})
    assert rec["test"] is False and rec["bot"] is False


def test_the_flag_never_makes_an_owner_world_a_test_world(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The owner flagged their own world in-game: a rename keeps it theirs, out of the
    token's reach, and a restore of it is refused rather than marking it."""
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    world = _make_world("slot2", _flagged())
    rig = _world_rig(running=False)
    rig.slots.update("slot2", name="Castle Hill")
    rec = rig.update_slot("slot2", {"name": "Castle Hill 2"})
    assert rec["test"] is False and rec["bot"] is False
    assert worlds.beta_apis(world)
    snap = rig.snapshot("mine", folder="slot2", auto=False)["name"]
    with pytest.raises(ValueError, match="Beta APIs"):
        rig.restore_snapshot(snap, "slot2")
    assert rig.slots.get("slot2")["test"] is False


def test_beta_apis_recheck_the_mark_under_the_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=False)
    world = _test_world(rig)
    real = rig._exclusive

    def owner_edit_first(what: str):
        # The owner's rename lands between the route's check and the lock.
        rig.slots.update("slot4", test=False)
        return real(what)

    monkeypatch.setattr(rig, "_exclusive", owner_edit_first)
    with pytest.raises(ValueError, match="any more"):
        rig.set_experiments("slot4", {"beta_apis": True})
    assert not worlds.beta_apis(world)
    assert not rig.index.listing("slot4")


def test_a_flagged_world_never_imports_anywhere(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("slot2", b"old")
    rig = _world_rig()
    rig.slots.update("slot2", name="Castle Hill")
    upload = tmp_path / "up.mcworld"
    upload.write_bytes(_zip({"Lab/level.dat": _flagged(), "Lab/db/1.ldb": b"c"}))
    with pytest.raises(ValueError, match="Beta APIs"):
        rig.import_slot("slot2", upload)
    assert (server.SERVER_DIR / "worlds/slot2/level.dat").read_bytes() == b"old"
    assert not rig.index.listing("slot2")  # refused before the backup, nothing touched
    # A test slot too: an owner import never keeps the mark, so a flagged world there
    # would be an owner world stuck experimental.
    _test_world(rig)
    with pytest.raises(ValueError, match="Beta APIs"):
        rig.import_slot("slot4", upload)
    assert rig.slots.get("slot4")["test"] is True
    upload.write_bytes(_zip({"level.dat": CASTLE, "db/1.ldb": b"c"}))
    plain = rig.import_slot("slot4", upload)
    assert plain["test"] is False  # a plain import, as before


def test_a_flagged_backup_restores_only_into_a_test_slot_and_keeps_the_mark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world", CASTLE)
    rig = _world_rig(running=False)
    rig.bds.state = "stopped"
    world = _test_world(rig)
    rig.set_experiments("slot4", {"beta_apis": True})
    rig.set_bot("slot4", True)
    snap = rig.snapshot("lab", folder="slot4", auto=False)["name"]
    with pytest.raises(ValueError, match="Beta APIs"):
        rig.restore_snapshot(snap, "slot1")
    assert not worlds.beta_apis(server.SERVER_DIR / "worlds/world")
    with pytest.raises(ValueError, match="Beta APIs"):
        rig.restore_snapshot(snap, "slot3")  # an empty slot isn't a test slot either
    rec = rig.restore_snapshot(snap, "slot4")
    assert rec["test"] is True and rec["bot"] is True and worlds.beta_apis(world)
    plain = rig.snapshot("plain", folder="world", auto=False)["name"]
    rec = rig.restore_snapshot(plain, "slot4")
    assert rec["test"] is False and rec["bot"] is False


def test_the_bot_switch_needs_the_mark_and_the_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    _make_world("world", CASTLE)
    rig = _world_rig(running=False)
    with pytest.raises(ValueError, match="test world with Beta APIs"):
        rig.set_bot("slot1", True)  # the owner's world
    _test_world(rig)
    with pytest.raises(ValueError, match="test world with Beta APIs"):
        rig.set_bot("slot4", True)  # a test world without the flag
    with pytest.raises(ValueError, match="true or false"):
        rig.set_bot("slot4", "yes")
    rig.set_experiments("slot4", {"beta_apis": True})
    got = rig.set_bot("slot4", True)
    assert got["bot"] is True and got["applies"] == "next start"
    assert rig.set_bot("slot4", False)["bot"] is False  # off needs nothing


BOT_PACK_ID = json.loads((DEPLOY / "minecraft/jbrain-bot/manifest.json").read_text())[
    "header"
]["uuid"]


def _bot_packs(world: Path) -> list[str]:
    listing = world / "world_behavior_packs.json"
    return [p["pack_id"] for p in json.loads(listing.read_text())]


def test_the_bot_pack_goes_only_where_switch_mark_and_flag_all_hold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=False)
    monkeypatch.setattr(rig, "_apply_rules_when_up", lambda folder: None)
    world = _test_world(rig, "slot1")
    rig.set_experiments("slot1", {"beta_apis": True})
    rig._start()
    assert BOT_PACK_ID not in _bot_packs(world)  # the switch is off
    rig.set_bot("slot1", True)
    rig._start()
    assert BOT_PACK_ID in _bot_packs(world) and JBRAIN_PACK_ID in _bot_packs(world)
    assert (world / "behavior_packs/jbrain_bot/scripts/bot.js").is_file()
    assert not (world / "behavior_packs/jbrain_bot/README.md").exists()
    # The flag gone behind the record's back (a reset regenerates level.dat): the next
    # load takes the pack out and clears the switch.
    (world / "level.dat").write_bytes(CASTLE)
    rig._start()
    assert BOT_PACK_ID not in _bot_packs(world)
    assert not (world / "behavior_packs/jbrain_bot").exists()
    assert rig.slots.get("slot1")["bot"] is False


def test_a_mark_lost_also_takes_the_bot_pack_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=False)
    monkeypatch.setattr(rig, "_apply_rules_when_up", lambda folder: None)
    world = _test_world(rig, "slot1")
    rig.set_experiments("slot1", {"beta_apis": True})
    rig.set_bot("slot1", True)
    rig._start()
    assert BOT_PACK_ID in _bot_packs(world)
    rig.slots.update("slot1", test=False)
    rig._start()
    assert BOT_PACK_ID not in _bot_packs(world)
    assert rig.slots.get("slot1")["bot"] is False


def test_a_reset_test_world_drops_the_flag_and_the_switch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=False)
    _test_world(rig)
    rig.set_experiments("slot4", {"beta_apis": True})
    rig.set_bot("slot4", True)
    rec = rig.reset_slot("slot4", "same_seed", test=True)
    assert rec["test"] is True and rec["bot"] is False and not rec["exists"]


def test_the_experiments_and_bot_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error
    import urllib.request

    httpd, _get = _serve(monkeypatch, "s3cret")

    def post(path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}{path}",
            data=json.dumps(body).encode(),
            headers={"Authorization": "Bearer s3cret"},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        rig = server.RIG
        assert rig is not None
        _make_world("world", CASTLE)
        assert post("/worlds/slot1/experiments", {"beta_apis": True})[0] == 400
        _test_world(rig)
        assert post("/worlds/slot4/bot", {"on": True})[0] == 400
        code, got = post("/worlds/slot4/experiments", {"beta_apis": True})
        assert code == 200 and got["beta_apis"] is True
        code, got = post("/worlds/slot4/bot", {"on": True})
        assert code == 200 and got["bot"] is True
        assert post("/worlds/slot4/experiments", {"beta_apis": False})[0] == 400
    finally:
        httpd.shutdown()


def test_the_bot_pack_is_pinned_to_the_running_builds_betas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    botapi = server.botapi
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    monkeypatch.setattr(server.install, "installed_version", lambda d: "1.26.71.1")
    rig = _world_rig(running=False)
    monkeypatch.setattr(rig, "_apply_rules_when_up", lambda folder: None)
    world = _test_world(rig, "slot1")
    rig.set_experiments("slot1", {"beta_apis": True})
    rig.set_bot("slot1", True)
    asked: list[str] = []

    def registry(url: str, _timeout: float) -> bytes:
        asked.append(url)
        tag = "1.26.71-stable"
        v = "1.0.1" if url.endswith("gametest") else "2.13.0"
        return json.dumps({"versions": {f"{v}-beta.{tag}": {}}}).encode()

    rig.bot_resolver = botapi.Resolver(fetch=registry)
    rig._start()
    installed = world / "behavior_packs/jbrain_bot/manifest.json"
    assert botapi.shipped(installed) == {
        "@minecraft/server": "2.13.0-beta",
        "@minecraft/server-gametest": "1.0.1-beta",
    }
    status = rig.bot_api
    assert status is not None
    assert status["state"] == "ok" and status["bds"] == "1.26.71.1"
    # The registry down: the shipped pins stay, and status says they're a guess.
    rig.bot_resolver = botapi.Resolver()  # conftest's offline stub
    rig._start()
    assert botapi.shipped(installed) == botapi.shipped(
        DEPLOY / "minecraft/jbrain-bot/manifest.json"
    )
    status = rig.bot_api
    assert status is not None
    assert status["state"] == "unverified" and "OSError" in status["why"]
    assert status["versions"]["@minecraft/server"] == "2.13.0-beta"
    rig.set_bot("slot1", False)
    rig._start()
    assert rig.bot_api is None and asked
    rig.bds.exit_code = None  # type: ignore[attr-defined]
    rig.bds.started_at = None  # type: ignore[attr-defined]
    assert rig.status()["bot_api"] is None  # what GET /status (and the debug API) show


# ---- the bot's verbs and results (MINECRAFT_BOT_PLAN §B1a) -------------------------


def _bot_rig(monkeypatch: pytest.MonkeyPatch, on: bool = True):
    """A rig whose loaded world (slot1) is a flagged test world, its bot switch `on`,
    with a console that answers each scriptevent as the pack would (`replies`)."""
    monkeypatch.setattr(server.install, "apply_properties", lambda p, o: None)
    rig = _world_rig(running=False)
    _test_world(rig, "slot1")
    rig.set_experiments("slot1", {"beta_apis": True})
    if on:
        rig.set_bot("slot1", True)
    rig.bds.running = True
    rig.bds.state = "running"
    sent: list[str] = []
    replies: dict[str, Any] = {}

    def command(line: str, **_kw: Any) -> list[str]:
        sent.append(line)
        if line.startswith("scriptevent jb:bot "):
            msg = json.loads(line.removeprefix("scriptevent jb:bot "))
            answer = replies.get(msg["op"], {"status": "running"})
            raw = json.dumps({"ev": "bot", "id": msg["id"], **answer})
            rig.bot.offer(raw)
        if line.startswith("querytarget"):
            return replies.get("querytarget", [])
        return []

    rig.bds.command = command  # type: ignore[attr-defined]
    return rig, sent, replies


def test_a_verb_goes_only_to_the_loaded_bot_world_while_it_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, _ = _bot_rig(monkeypatch, on=False)
    with pytest.raises(RuntimeError, match="isn't on"):
        rig.bot_verb("observe", {})
    rig.set_bot("slot1", True)
    rig.bds.state = "stopped"
    with pytest.raises(RuntimeError, match="isn't running"):
        rig.bot_verb("observe", {})
    rig.bds.state = "running"
    rig.maintenance = True
    with pytest.raises(RuntimeError):
        rig.bot_protect([], {"dim": "overworld", "x": 0, "z": 0})
    assert sent == []


def test_a_verb_is_checked_given_a_fresh_id_and_sent_as_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, replies = _bot_rig(monkeypatch)
    with pytest.raises(ValueError):
        rig.bot_verb("collect", {"block": "oak_log", "count": 99})
    with pytest.raises(ValueError):
        rig.bot_verb("say", {"text": "/op Mallory"})
    assert sent == []
    got = rig.bot_verb("collect", {"block": "oak_log", "count": 5})
    assert re.fullmatch(r"v[0-9a-f]{16}", got["id"])
    assert got["result"]["status"] == "running"
    assert sent == [
        "scriptevent jb:bot "
        + json.dumps(
            {"op": "collect", "id": got["id"], "block": "oak_log", "count": 5},
            separators=(",", ":"),
        )
    ]
    assert rig.bot_view()["running"] == {"id": got["id"], "verb": "collect"}
    replies["say"] = {"status": "done", "said": "hi"}
    said = rig.bot_verb("say", {"text": "hi"})
    assert rig.bot_result(said["id"], 0)["said"] == "hi"
    # An id the model makes up, or one never issued, has no result.
    for vid in ("v0000000000000000", "../etc", "x" * 50):
        with pytest.raises(KeyError):
            rig.bot_result(vid, 0)


def test_a_verb_the_console_refused_waits_on_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, _, _ = _bot_rig(monkeypatch)

    def down(_line: str, **_kw: Any) -> list[str]:
        raise bds.ConsoleError("server is not running")

    rig.bds.command = down  # type: ignore[attr-defined]
    with pytest.raises(bds.ConsoleError):
        rig.bot_verb("observe", {})
    assert rig.bot.running() is None and rig.bot._entries == {}


def test_go_to_a_player_reads_where_they_are_from_the_server_never_the_bot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, replies = _bot_rig(monkeypatch)
    replies["spawn"] = {"status": "done", "entity": "-4294967297"}
    rig.bot_verb("spawn", {})
    with pytest.raises(ValueError, match="isn't online"):
        rig.bot_verb("go_to", {"player": "Steve42"})
    rig.bds.players = {"Steve42": {"xuid": "111"}}
    # The bot shares the name's selector reply here: it is passed over by its id.
    replies["querytarget"] = [
        '[x INFO] Target data: [{"dimension":0,"position":{"x":1,"y":64,"z":1},'
        '"uniqueId":"-4294967297"},{"dimension":0,"position":{"x":30.2,"y":70,'
        '"z":-8.4},"uniqueId":"-5"}]'
    ]
    got = rig.bot_verb("go_to", {"player": "steve42"})
    assert 'querytarget "Steve42"' in sent
    msg = json.loads(sent[-1].removeprefix("scriptevent jb:bot "))
    assert msg["id"] == got["id"]
    assert (msg["op"], msg["to"]) == ("go_to", {"x": 30.2, "y": 70, "z": -8.4})
    nether = '[x INFO] [{"dimension":1,"position":{"x":1,"y":2,"z":3}}]'
    replies["querytarget"] = [nether]
    with pytest.raises(ValueError, match="overworld"):
        rig.bot_verb("go_to", {"player": "Steve42"})


def test_follow_names_the_player_as_the_server_lists_them_and_only_when_online(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, replies = _bot_rig(monkeypatch)
    rig.bot_verb("spawn", {})
    with pytest.raises(ValueError, match="isn't online"):
        rig.bot_verb("follow", {"player": "Steve42"})
    rig.bds.players = {"Steve42": {"xuid": "111"}}
    replies["querytarget"] = [
        '[x INFO] Target data: [{"dimension":0,"position":{"x":3,"y":64,"z":1},'
        '"uniqueId":"-5"}]'
    ]
    got = rig.bot_verb("follow", {"player": "steve42"})
    msg = json.loads(sent[-1].removeprefix("scriptevent jb:bot "))
    # The pack tracks them itself: no position, and the name the server knows.
    assert msg == {"op": "follow", "id": got["id"], "player": "Steve42"}
    replies["querytarget"] = [
        '[x INFO] [{"dimension":2,"position":{"x":1,"y":2,"z":3},"uniqueId":"-5"}]'
    ]
    with pytest.raises(ValueError, match="overworld"):
        rig.bot_verb("follow", {"player": "Steve42"})


def test_protected_points_go_over_in_chunks_and_say_when_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, replies = _bot_rig(monkeypatch)
    replies["protect"] = {"status": "done", "loaded": True}
    points = [{"dim": "overworld", "x": i, "y": 64, "z": 0} for i in range(100)]
    here = {"dim": "overworld", "x": 5.2, "y": 64, "z": -7.9}
    got = rig.bot_protect(points, here)
    assert got == {"points": 100, "chunks": 2, "loaded": True}
    bodies = [json.loads(s.removeprefix("scriptevent jb:bot ")) for s in sent]
    assert [(b["op"], b["mode"], b["done"], b.get("center")) for b in bodies] == [
        ("protect", "replace", False, [5, -8, 0]),
        ("protect", "add", True, None),
    ]
    with pytest.raises(ValueError):
        rig.bot_protect([{"dim": "mars", "x": 0, "z": 0}], here)
    with pytest.raises(ValueError, match="center"):
        rig.bot_protect([], None)


def test_the_bot_view_shows_its_body_place_and_running_verb(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, _, replies = _bot_rig(monkeypatch)
    assert rig.bot_view() == {
        "on": True,
        "spawned": False,
        "entity": None,
        "position": None,
        "running": None,
        "bot_api": None,
        "pushed": None,
        "trial_verbs": [],
    }
    replies["spawn"] = {"status": "done", "entity": "-9"}
    rig.bot_verb("spawn", {})
    replies["observe"] = {"status": "done", "entity": "-9", "obs": {"pos": {"x": 4}}}
    rig.bot_verb("observe", {})
    view = rig.bot_view()
    assert (view["spawned"], view["entity"], view["position"]) == (True, "-9", {"x": 4})


def test_a_push_replaces_the_bot_packs_scripts_and_reloads_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, _ = _bot_rig(monkeypatch, on=False)
    with pytest.raises(RuntimeError, match="isn't on"):
        rig.bot_push({"scripts/bot.js": "x"}, None)
    rig.set_bot("slot1", True)
    with pytest.raises(RuntimeError, match="isn't installed"):
        rig.bot_push({"scripts/bot.js": "x"}, None)
    monkeypatch.setattr(rig, "_pin_bot_api", lambda: None)
    rig.install_pack(server.BOT_PACK_SRC, server.BOT_PACK_DIR, True)
    rig.bot.entity = "-9"
    walking = rig.bot_verb("go_to", {"x": 10, "z": 0})
    scripts = rig.world_dir() / "behavior_packs/jbrain_bot/scripts"
    shipped = (server.BOT_PACK_SRC / "scripts/bot.js").read_text()
    got = rig.bot_push(
        {"scripts/bot.js": "// new body", "scripts/extra.js": "export {}"}, None
    )
    assert (scripts / "bot.js").read_text() == "// new body"
    assert (scripts / "extra.js").read_text() == "export {}"
    assert sent[-1] == "reload"
    # The reload restarted the pack: the body and a running verb are gone.
    assert rig.bot_view()["spawned"] is False
    assert rig.bot_result(walking["id"], 0)["status"] == "failed"
    assert "reloaded" in rig.bot_result(walking["id"], 0)["why"]
    assert set(got["pushed"]) == {"scripts/bot.js", "scripts/extra.js"}
    assert rig.bot_view()["pushed"] == got["pushed"]
    assert not list(scripts.glob("*.tmp"))
    # Reset puts the shipped scripts back, and so does any install (a start, a load).
    assert rig.bot_push(None, True)["pushed"] is None
    assert (scripts / "bot.js").read_text() == shipped
    assert not (scripts / "extra.js").exists()
    rig.bot_push({"scripts/bot.js": "// again"}, None)
    rig._install_bot()
    assert (scripts / "bot.js").read_text() == shipped
    assert rig.bot_view()["pushed"] is None
    with pytest.raises(ValueError, match="not both"):
        rig.bot_push({"scripts/bot.js": "x"}, True)
    # Another world action holds the lock: the push writes nothing.
    with rig._locked(), pytest.raises(RuntimeError, match="busy"):
        rig.bot_push({"scripts/bot.js": "// late"}, None)
    assert (scripts / "bot.js").read_text() == shipped


def test_a_push_may_declare_its_new_verbs_until_the_shipped_pack_is_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig, sent, replies = _bot_rig(monkeypatch)
    monkeypatch.setattr(rig, "_pin_bot_api", lambda: None)
    rig.install_pack(server.BOT_PACK_SRC, server.BOT_PACK_DIR, True)
    verbs = {"dance": {"args": {"n": "int"}, "fields": {"spins": "int"}}}
    # Verbs alone need scripts pushed first: the shipped pack has none of them.
    with pytest.raises(RuntimeError, match="push the scripts"):
        rig.bot_push({}, None, verbs)
    got = rig.bot_push({"scripts/bot.js": "// dances"}, None, verbs)
    assert got["verbs"] == ["dance"] == rig.bot_view()["trial_verbs"]
    rig.bot.entity = "-9"
    replies["dance"] = {"status": "done", "spins": 3, "junk": 1}
    out = rig.bot_verb("dance", {"n": 2})
    assert json.loads(sent[-1].split(" ", 2)[2])["n"] == 2
    assert (out["result"]["spins"], "junk" in out["result"]) == (3, False)
    with pytest.raises(ValueError, match="isn't a int"):
        rig.bot_verb("dance", {"n": "two"})
    # Sent alone, the list changes and nothing reloads.
    reloads = sent.count("reload")
    assert rig.bot_push({}, None, {"twirl": {}})["verbs"] == ["twirl"]
    assert sent.count("reload") == reloads
    with pytest.raises(ValueError, match="unknown verb"):
        rig.bot_verb("dance", {})
    with pytest.raises(ValueError, match="not both"):
        rig.bot_push(None, True, verbs)
    # A reset, or any install, puts the shipped verbs alone back.
    rig.bot_push(None, True)
    assert rig.bot_view()["trial_verbs"] == []
    rig.bot_push({"scripts/bot.js": "// dances"}, None, verbs)
    rig._install_bot()
    assert rig.bot_view()["trial_verbs"] == []


@pytest.mark.parametrize(
    "files",
    [
        None,
        {},
        "scripts/bot.js",
        {"manifest.json": "{}"},
        {"scripts/../manifest.json": "{}"},
        {"scripts/sub/bot.js": "x"},
        {"/etc/passwd": "x"},
        {"scripts/Bot.js": "x"},
        {"scripts/bot.js": 3},
        {"scripts/bot.js": "x" * (server.BOT_PUSH_MAX_BYTES + 1)},
    ],
)
def test_a_push_takes_only_plain_scripts_within_the_cap(files: Any) -> None:
    with pytest.raises(ValueError):
        server.check_push(files)


def test_travel_sampling_skips_the_bot_by_its_id() -> None:
    reply = [
        '[x INFO] Target data: [{"dimension":0,"position":{"x":5,"y":64,"z":5},'
        '"uniqueId":"-77"}]'
    ]
    assert server.parse_querytarget(reply, skip=frozenset({"-77"})) is None
    assert server.parse_querytarget(reply)["x"] == 5.0
    rig = _world_rig(running=True)
    rig.bds.state = "running"
    rig.bds.players = {"Steve42": {"xuid": "111"}}
    rig.bds.command = lambda c, **_k: reply  # type: ignore[attr-defined]
    s = rig.bot.issue("spawn")
    rig.bot.offer(json.dumps({"ev": "bot", "id": s, "status": "done", "entity": "-77"}))
    # Not as Steve42: the body is sampled as itself, the bot.
    assert rig.sample_positions() == 1
    assert [t["name"] for t in rig.track_after(0)] == [server.BOT_PLAYER]


def test_the_bot_is_found_by_its_entity_id_beside_a_uuid() -> None:
    # As BDS 1.26 answers on the box: the pack's body id is `id`, `uniqueId` a UUID.
    reply = [
        "[x INFO] Target data: [",
        '{"dimension":0,"id":-176093659134,"position":{"x":-30.7,"y":64.6,"z":-5.6},',
        '"uniqueId":"e6383d27-0c54-4efe-96bc-d5315ea4b25f","yRot":153.2}',
        "]",
    ]
    assert server.parse_querytarget(reply, only="-176093659134")["x"] == -30.7
    assert server.parse_querytarget(reply, skip=frozenset({"-176093659134"})) is None
    assert server.parse_querytarget(reply, only="-5") is None
    both = [
        "[x INFO] Target data: [",
        '{"dimension":0,"id":-5,"position":{"x":1,"y":64,"z":1},"uniqueId":"aa-1"},',
        '{"dimension":0,"id":-176093659134,"position":{"x":9,"y":64,"z":9},"uniqueId":"bb-2"}',
        "]",
    ]
    assert server.parse_querytarget(both, only="-176093659134")["x"] == 9.0
    assert server.parse_querytarget(both, skip=frozenset({"-176093659134"}))["x"] == 1.0


def test_the_bot_is_a_player_on_the_map_and_in_the_sessions() -> None:
    rig = _world_rig(running=True)
    rig.bds.state = "running"
    rig.bds.players = {"Steve42": {"xuid": "111", "joined_at": 1.0}}
    reply = [
        '[x INFO] Target data: [{"dimension":0,"position":{"x":1,"y":64,"z":1},'
        '"uniqueId":"-5"},{"dimension":0,"position":{"x":40,"y":70,"z":-3},'
        '"uniqueId":"-77"}]'
    ]
    asked: list[str] = []

    def command(c: str, **_k: Any) -> list[str]:
        asked.append(c)
        return reply

    rig.bds.command = command  # type: ignore[attr-defined]
    rig.sample_positions()
    assert getattr(rig.bds, "noted", []) == []
    s = rig.bot.issue("spawn")
    rig.bot.offer(json.dumps({"ev": "bot", "id": s, "status": "done", "entity": "-77"}))
    asked.clear()
    rig.sample_positions()
    assert "querytarget @a" in asked
    bot = [t for t in rig.track_after(0) if t["name"] == server.BOT_PLAYER]
    assert [(t["x"], t["z"], t["xuid"]) for t in bot] == [(40.0, -3.0, "")]
    assert rig.bds.noted == [("join", server.BOT_PLAYER, "", {"bot": True})]
    listed = rig._bot_player()
    assert [(p["name"], p["bot"]) for p in listed] == [(server.BOT_PLAYER, True)]
    # Once only, and a leave when the body goes.
    rig.sample_positions()
    assert len(rig.bds.noted) == 1
    d = rig.bot.issue("despawn")
    rig.bot.offer(json.dumps({"ev": "bot", "id": d, "status": "done"}))
    rig.sample_positions()
    assert rig.bds.noted[-1] == ("leave", server.BOT_PLAYER, "", {"bot": True})
    assert rig._bot_player() == []


def test_the_bot_routes(monkeypatch: pytest.MonkeyPatch) -> None:
    import urllib.error
    import urllib.request

    httpd, _get = _serve(monkeypatch, "s3cret")
    base = f"http://127.0.0.1:{httpd.server_port}"

    def call(path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            base + path, data=data, headers={"Authorization": "Bearer s3cret"}
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        rig = server.RIG
        assert rig is not None
        code, got = call("/bot")
        assert code == 200 and got["on"] is False
        assert call("/bot/verb", {"verb": "observe"})[0] == 409  # no bot world loaded
        assert call("/bot/result/v0000000000000000?wait_s=0")[0] == 404
        vid = rig.bot.issue("observe")
        rig.bot.offer(json.dumps({"ev": "bot", "id": vid, "status": "done"}))
        code, got = call(f"/bot/result/{vid}?wait_s=1")
        assert code == 200 and got["status"] == "done"
        code, got = call(f"/bot/result/{vid}?wait_s=soon")
        assert code == 400
        # A look's view, with the flat colors the renderer draws when it has no
        # textures: None to see through.
        assert call("/bot/view/v0000000000000000")[0] == 404
        look = rig.bot.issue("look")
        view = {
            "o": [0, 60, 0],
            "s": [1, 1, 2],
            "p": ["stone", "glass"],
            "r": botverbs.PAL[0] + botverbs.PAL[1],
            "bot": {"x": 0, "y": 61, "z": 0, "d": [0, 0, 1]},
            "ents": [],
            "t": 100,
        }
        part = {"ev": "view", "id": look, "part": 0, "of": 1}
        rig.bot.offer_view(json.dumps({**part, "data": json.dumps(view)}))
        code, got = call(f"/bot/view/{look}")
        assert code == 200 and got["p"] == ["stone", "glass"]
        assert got["c"][0] is not None and got["c"][1] is None
        assert got["clear"] == [False, True]
        monkeypatch.setattr(rig, "_bot_ready", lambda: None)
        code, got = call("/bot/verb", {"verb": "collect", "args": {"count": 99}})
        assert code == 400 and "block" in got["detail"]
        assert call("/bot/protect", {"points": "everything"})[0] == 400
        assert call("/bot/protect", {"points": []})[0] == 400  # no center
        code, got = call("/bot/pack", {"files": {"scripts/bot.js": "x"}})
        assert code == 409 and "isn't installed" in got["detail"]
    finally:
        httpd.shutdown()


def test_the_texture_routes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import urllib.error
    import urllib.request

    textures = sys.modules["textures"]
    httpd, _get = _serve(monkeypatch, "s3cret")
    base = f"http://127.0.0.1:{httpd.server_port}"

    def call(path: str, body: dict[str, Any] | None = None) -> tuple[int, bytes]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(
            base + path, data=data, headers={"Authorization": "Bearer s3cret"}
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    try:
        rig = server.RIG
        assert rig is not None
        started: list[bool] = []
        rig.textures = textures.Textures(tmp_path / "textures")
        monkeypatch.setattr(rig.textures, "_fetch", lambda: started.append(True))
        code, body = call("/bot/textures")
        assert code == 404 and b"POST /bot/textures" in body
        assert json.loads(call("/status")[1])["textures"]["state"] == "missing"
        code, body = call("/bot/textures", {})
        assert code == 200 and json.loads(body)["state"] in ("fetching", "missing")
        for th in threading.enumerate():
            if th.name == "textures":
                th.join(5)
        assert started == [True]
        (tmp_path / "textures").mkdir()
        (tmp_path / "textures" / textures.BUNDLE).write_bytes(b"PK zip")
        (tmp_path / "textures" / textures.META).write_text(
            json.dumps({"tag": textures.TAG, "sha256": "ab", "files": 1})
        )
        code, body = call("/bot/textures")
        assert code == 200 and body == b"PK zip"
        assert json.loads(call("/status")[1])["textures"]["state"] == "ok"
    finally:
        httpd.shutdown()
