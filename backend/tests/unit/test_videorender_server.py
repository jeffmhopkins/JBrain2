"""The `videorender` sidecar (deploy/videorender): its job API and the fence it sits behind.

Loaded by path like `test_pysandbox_server.py` loads the code sandbox: `deploy/` is not on
the backend's import path. The HyperFrames CLI is replaced by a small script that speaks
the same `@hf-progress` contract and writes the same files, so these tests pin the server's
own behaviour (one job at a time, cancellation, wiping, the child environment) without a
browser. The real CLI is exercised by the image's build-time smoke render, which CI runs.
"""

from __future__ import annotations

import importlib.util
import io
import json
import shutil
import sys
import tarfile
import time
import types
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_SERVER = _DEPLOY / "videorender" / "server.py"

# Speaks the CLI's machine contract. The page's text steers it: SLOW sleeps (so a second
# job can find the first running), BROKEN fails the render.
_FAKE_CLI = """\
import json, os, sys, time
from pathlib import Path

cmd, project = sys.argv[1], Path(sys.argv[2])
args = sys.argv[3:]
page = (project / "index.html").read_text()
Path(os.environ["TMPDIR"], "frame-0001.png").write_bytes(b"frame")
if cmd == "render":
    out = Path(args[args.index("-o") + 1])
    if "BROKEN" in page:
        print("Error: composition has zero duration", flush=True)
        sys.exit(1)
    if "ORPHAN" in page:
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        Path(os.environ["VR_TEST_OUT"], "child.pid").write_text(str(child.pid))
        time.sleep(60)
    if "NOISY" in page:
        sys.stdout.write("bar\\r" * 50_000)
    for done in range(1, 4):
        print("@hf-progress " + json.dumps({"code": "capture", "done": done, "total": 3}))
        print("  ████░░ 40%  Capturing", flush=True)
        if "SLOW" in page:
            time.sleep(0.5)
    out.write_bytes(b"\\x00\\x00\\x00\\x18ftypmp42fake-video")
    Path(os.environ["VR_TEST_OUT"], "env.json").write_text(json.dumps(dict(os.environ)))
    Path(os.environ["VR_TEST_OUT"], "argv.json").write_text(json.dumps(sys.argv))
elif cmd == "lint" and "HANG" in page:
    time.sleep(60)
elif cmd == "lint":
    print(json.dumps({
        "ok": True, "errorCount": 0, "warningCount": 1,
        "findings": [{"code": "w", "severity": "warning", "file": str(project / "index.html")}],
        "_meta": {"cwd": str(project)},
    }))
elif cmd == "snapshot":
    times = args[args.index("--at") + 1].split(",")
    shots = Path(args[args.index("-o") + 1])
    shots.mkdir(parents=True, exist_ok=True)
    for t in times:
        (shots / f"at-{float(t):g}s.png").write_bytes(b"\\x89PNG" + t.encode())
"""


def _load_server() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("videorender_server", _SERVER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    # Its dataclasses resolve their string annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> types.ModuleType:
    module = _load_server()
    modules = tmp_path / "node_modules"
    cli = modules / ".bin" / "hyperframes"
    cli.parent.mkdir(parents=True)
    vendored = modules / "hyperframes/dist/vendor/npm/gsap@3.15.0/dist/gsap.min.js"
    vendored.parent.mkdir(parents=True)
    vendored.write_text("/* hyperframes' gsap */")
    # Our own pins: GSAP with two of its plugins, and d3.
    for package, version, files in (
        ("gsap", "3.14.2", ("gsap", "SplitText", "CustomEase")),
        ("d3", "7.9.2", ("d3",)),
    ):
        (modules / package / "dist").mkdir(parents=True)
        (modules / package / "package.json").write_text(json.dumps({"version": version}))
        for name in files:
            (modules / package / "dist" / f"{name}.min.js").write_text(f"/* {name} */")
    cli.write_text(f"#!{sys.executable}\n{_FAKE_CLI}")
    cli.chmod(0o755)
    monkeypatch.setattr(module, "SCRATCH", tmp_path / "scratch")
    monkeypatch.setattr(module, "CLI", str(cli))
    monkeypatch.setattr(module, "_CHILD_ENV_KEEP", (*module._CHILD_ENV_KEEP, "VR_TEST_OUT"))
    monkeypatch.setenv("VR_TEST_OUT", str(tmp_path))
    return module


@pytest.fixture
def client(server: types.ModuleType) -> Iterator[TestClient]:
    with TestClient(server.app) as c:
        yield c


def _tar(files: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, body in files.items():
            data = body.encode() if isinstance(body, str) else body
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


_PAGE = '<div data-composition-id="v" data-start="0" data-duration="3">{}</div>'


def _project(marker: str = "") -> bytes:
    return _tar({"index.html": _PAGE.format(marker), "img/a.png": b"\x89PNG"})


def _wait(client: TestClient, job_id: str, *, deadline: float = 20) -> dict:
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        state = client.get(f"/jobs/{job_id}").json()
        if state["state"] != "running":
            return state
        time.sleep(0.05)
    raise AssertionError("job never finished")


# --- The job API ----------------------------------------------------------------


def test_a_job_renders_reports_progress_and_serves_the_video(
    client: TestClient, server: types.ModuleType
) -> None:
    started = client.post("/jobs?fps=30&quality=draft", content=_project())
    assert started.status_code == 202
    job = _wait(client, started.json()["id"])
    assert job["state"] == "done"
    assert (job["done"], job["total"]) == (3, 3)
    assert job["size_bytes"] and job["size_bytes"] > 0
    video = client.get(f"/jobs/{job['id']}/output")
    assert video.status_code == 200
    assert video.headers["content-type"] == "video/mp4"
    assert b"ftyp" in video.content
    # The uploaded project and the frame temp files go as soon as the render ends; only the
    # result waits to be fetched.
    job_dir = server.SCRATCH / job["id"]
    assert not (job_dir / "project").exists()
    assert not (job_dir / "tmp").exists()


def test_only_one_render_runs_at_a_time(client: TestClient) -> None:
    """A 1080p render takes every core it is given; two at once would starve the box's
    models for no gain."""
    first = client.post("/jobs", content=_project("SLOW")).json()
    second = client.post("/jobs", content=_project())
    assert second.status_code == 409
    assert _wait(client, first["id"])["state"] == "done"
    assert client.post("/jobs", content=_project()).status_code == 202


def test_a_failed_render_says_why(client: TestClient) -> None:
    job = _wait(client, client.post("/jobs", content=_project("BROKEN")).json()["id"])
    assert job["state"] == "failed"
    assert "zero duration" in job["error"]
    assert client.get(f"/jobs/{job['id']}/output").status_code == 409


def test_deleting_a_running_job_stops_it_and_forgets_its_files(
    client: TestClient, server: types.ModuleType
) -> None:
    job = client.post("/jobs", content=_project("SLOW")).json()
    gone = client.delete(f"/jobs/{job['id']}")
    assert gone.json()["state"] == "cancelled"
    assert not (server.SCRATCH / job["id"]).exists()
    assert client.get(f"/jobs/{job['id']}").status_code == 404
    assert client.post("/jobs", content=_project()).status_code == 202


def test_a_new_job_forgets_the_finished_ones(client: TestClient, server: types.ModuleType) -> None:
    """One job's pictures at a time: the sidecar is not a store."""
    first = _wait(client, client.post("/jobs", content=_project()).json()["id"])
    client.post("/jobs", content=_project())
    assert not (server.SCRATCH / first["id"]).exists()
    assert client.get(f"/jobs/{first['id']}").status_code == 404


def test_startup_wipes_whatever_the_last_container_left(
    tmp_path: Path, server: types.ModuleType
) -> None:
    leftover = server.SCRATCH / "old-job"
    leftover.mkdir(parents=True)
    (leftover / "frame.png").write_bytes(b"owner picture")
    (server.SCRATCH / "stray.tar").write_bytes(b"x")
    with TestClient(server.app):
        assert list(server.SCRATCH.iterdir()) == []


def test_a_job_may_ask_for_its_own_worker_count(
    client: TestClient, server: types.ModuleType
) -> None:
    _wait(client, client.post("/jobs?workers=2", content=_project()).json()["id"])
    argv = json.loads((server.SCRATCH.parent / "argv.json").read_text())
    assert argv[argv.index("--workers") + 1] == "2"
    _wait(client, client.post("/jobs", content=_project()).json()["id"])
    argv = json.loads((server.SCRATCH.parent / "argv.json").read_text())
    assert argv[argv.index("--workers") + 1] == str(server.WORKERS)


@pytest.mark.parametrize("query", ["quality=best", "fps=0", "fps=120", "workers=0", "workers=99"])
def test_render_parameters_are_bounded(client: TestClient, query: str) -> None:
    assert client.post(f"/jobs?{query}", content=_project()).status_code == 422


def test_the_child_sees_only_the_environment_it_needs(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing of ours leaks into a page's process, and the network restriction and the
    telemetry kill switches are always on, whatever the container was started with."""
    monkeypatch.setenv("JBRAIN_DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("PRODUCER_RESTRICT_PAGE_NETWORK", "false")
    _wait(client, client.post("/jobs", content=_project()).json()["id"])
    env = json.loads((server.SCRATCH.parent / "env.json").read_text())
    assert "JBRAIN_DATABASE_URL" not in env
    assert env["PRODUCER_RESTRICT_PAGE_NETWORK"] == "true"
    assert env["HYPERFRAMES_NO_TELEMETRY"] == "1"
    assert env["DO_NOT_TRACK"] == "1"
    assert env["TMPDIR"].startswith(str(server.SCRATCH))


def test_cancelling_kills_the_whole_process_group(
    client: TestClient, server: types.ModuleType
) -> None:
    """The CLI starts Chrome workers and ffmpeg; killing only node would leave them running
    into a deleted directory."""
    import os

    job = client.post("/jobs", content=_project("ORPHAN")).json()
    pid_file = server.SCRATCH.parent / "child.pid"
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.05)
    child = int(pid_file.read_text())
    client.delete(f"/jobs/{job['id']}")
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        # A killed child stays a zombie until reaped; its state says it is dead. It can be
        # reaped between the check and the read, which /proc reports as ESRCH (CI saw it).
        try:
            state = Path(f"/proc/{child}/stat").read_text().split(")")[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            break
        if state == "Z":
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the grandchild outlived its job")


def test_carriage_return_progress_does_not_break_a_render(client: TestClient) -> None:
    job = _wait(client, client.post("/jobs", content=_project("NOISY")).json()["id"])
    assert job["state"] == "done"


def test_a_render_that_would_fill_the_disk_is_stopped(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MIN_FREE_BYTES", 1 << 62)
    job = _wait(client, client.post("/jobs", content=_project()).json()["id"])
    assert job["state"] == "failed" and "disk" in job["error"]


def test_a_dropped_upload_leaves_nothing_behind(server: types.ModuleType) -> None:
    async def broken() -> None:
        class _Request:
            async def stream(self):  # type: ignore[no-untyped-def]
                yield b"partial"
                raise ConnectionResetError("client went away")

        with pytest.raises(ConnectionResetError):
            await server.start_job(_Request(), fps=30, quality="draft")  # type: ignore[arg-type]

    import asyncio

    asyncio.run(broken())
    assert [p for p in server.SCRATCH.iterdir() if p.name not in ("home",)] == []


def test_checks_beside_a_render_are_capped(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_one_shots", server.MAX_ONE_SHOTS)
    assert client.post("/lint", content=_project()).status_code == 409


def test_the_check_counter_comes_back_after_refusals_and_timeouts(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert client.post("/lint", content=b"not a tar").status_code == 400
    monkeypatch.setattr(server, "LINT_TIMEOUT_S", 0.5)
    assert client.post("/lint", content=_project("HANG")).status_code == 504
    assert server._one_shots == 0
    assert [p.name for p in server.SCRATCH.iterdir() if p.name.startswith("q-")] == []
    monkeypatch.setattr(server, "LINT_TIMEOUT_S", 120.0)
    assert client.post("/lint", content=_project()).status_code == 200


def test_a_cancel_while_the_cli_starts_still_stops_it(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Deleted between the job being registered and its process existing: the process
    found afterwards is killed rather than left rendering unwatched."""
    import asyncio

    real_spawn = server._spawn

    async def spawn_then_cancel(*args: object, **kwargs: object) -> object:
        proc = await real_spawn(*args, **kwargs)
        job.state = "cancelled"
        return proc

    monkeypatch.setattr(server, "_spawn", spawn_then_cancel)
    job = server.Job(id="j", dir=server.SCRATCH / "j", fps=30, quality="draft")
    tar_path = tmp_path / "p.tar"
    tar_path.write_bytes(_project("SLOW"))
    server.unpack(tar_path, job.dir / "project")
    asyncio.run(server._run_job(job))
    assert job.state == "cancelled"
    assert job.proc is not None and job.proc.returncode is not None
    assert not job.output.exists()
    assert not job.dir.exists()


def test_health_names_the_busy_job(client: TestClient) -> None:
    job = client.post("/jobs", content=_project("SLOW")).json()
    assert client.get("/healthz").json()["busy_job"] == job["id"]
    _wait(client, job["id"])


# --- Unpacking an untrusted project ---------------------------------------------


def _unpack_error(server: types.ModuleType, tmp_path: Path, body: bytes) -> str:
    tar_path = tmp_path / "p.tar"
    tar_path.write_bytes(body)
    with pytest.raises(server.HTTPException) as caught:
        server.unpack(tar_path, tmp_path / "out")
    return str(caught.value.detail)


def test_a_project_without_a_page_is_refused(server: types.ModuleType, tmp_path: Path) -> None:
    assert "index.html" in _unpack_error(server, tmp_path, _tar({"a.png": b"x"}))


def test_a_link_in_a_project_is_refused(server: types.ModuleType, tmp_path: Path) -> None:
    """A symlink to /etc/passwd would let a page read the container's files as an image."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        page = _PAGE.format("").encode()
        info = tarfile.TarInfo("index.html")
        info.size = len(page)
        tar.addfile(info, io.BytesIO(page))
        link = tarfile.TarInfo("secret.png")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tar.addfile(link)
    assert "not a file" in _unpack_error(server, tmp_path, buf.getvalue())


def test_a_path_out_of_the_project_is_refused(server: types.ModuleType, tmp_path: Path) -> None:
    body = _tar({"index.html": _PAGE.format(""), "../escape.txt": "x"})
    assert "tarball" in _unpack_error(server, tmp_path, body)
    assert not (tmp_path / "escape.txt").exists()


def test_an_overlong_video_is_refused(server: types.ModuleType, tmp_path: Path) -> None:
    """The page declares its own length, and the timeout and disk use follow it."""
    page = '<div data-composition-id="v" data-start="0" data-duration="36000"></div>'
    assert "most" in _unpack_error(server, tmp_path, _tar({"index.html": page}))


def test_a_project_that_blocks_the_gsap_path_is_refused(
    server: types.ModuleType, tmp_path: Path
) -> None:
    body = _tar({"index.html": _PAGE.format(""), "vendor": "a file where a directory goes"})
    assert "cannot be replaced" in _unpack_error(server, tmp_path, body)


def test_too_many_files_are_refused(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MAX_PROJECT_FILES", 2)
    body = _tar({"index.html": _PAGE.format(""), "a": "1", "b": "2"})
    assert "files" in _unpack_error(server, tmp_path, body)


def test_garbage_is_not_a_project(server: types.ModuleType, tmp_path: Path) -> None:
    assert "tarball" in _unpack_error(server, tmp_path, b"not a tar at all" * 64)


def test_an_oversize_upload_is_refused_while_streaming(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "MAX_PROJECT_BYTES", 1024)
    assert client.post("/jobs", content=b"x" * 4096).status_code == 413
    assert client.post("/jobs", content=b"").status_code == 400


def test_every_project_gets_the_bundled_libraries(server: types.ModuleType, tmp_path: Path) -> None:
    """Pages load GSAP, its plugins and d3 from fixed paths; the copies are the image's own
    pins, replacing any file a project put there."""
    tar_path = tmp_path / "p.tar"
    tar_path.write_bytes(
        _tar(
            {
                "index.html": _PAGE.format(""),
                "vendor/gsap.min.js": "evil",
                "vendor/gsap/SplitText.min.js": "evil",
                "vendor/d3.min.js": "evil",
            }
        )
    )
    server.unpack(tar_path, tmp_path / "out")
    vendor = tmp_path / "out" / "vendor"
    assert (vendor / "gsap.min.js").read_text() == "/* gsap */"
    assert (vendor / "gsap" / "SplitText.min.js").read_text() == "/* SplitText */"
    assert (vendor / "gsap" / "CustomEase.min.js").read_text() == "/* CustomEase */"
    assert (vendor / "d3.min.js").read_text() == "/* d3 */"
    # Only plugins the image has; none is made up.
    assert sorted(p.name for p in (vendor / "gsap").iterdir()) == [
        "CustomEase.min.js",
        "SplitText.min.js",
    ]


def test_a_project_that_blocks_the_plugin_directory_is_refused(
    server: types.ModuleType, tmp_path: Path
) -> None:
    body = _tar({"index.html": _PAGE.format(""), "vendor/gsap": "a file where plugins go"})
    assert "vendor/gsap/" in _unpack_error(server, tmp_path, body)


def test_without_our_gsap_the_clis_vendored_copy_is_used(
    server: types.ModuleType, tmp_path: Path
) -> None:
    """A fallback, and core and plugins never mix versions: plugins come from beside the
    core that was found, and HyperFrames' copy here has none."""
    shutil.rmtree(Path(server.CLI).parent.parent / "gsap")
    tar_path = tmp_path / "p.tar"
    tar_path.write_bytes(_tar({"index.html": _PAGE.format("")}))
    server.unpack(tar_path, tmp_path / "out")
    vendor = tmp_path / "out" / "vendor"
    assert (vendor / "gsap.min.js").read_text() == "/* hyperframes' gsap */"
    assert not (vendor / "gsap").exists()
    assert server.bundled_libs() == {"gsap": "3.15.0", "d3": "7.9.2", "plugins": []}


def test_health_reports_the_cli_and_the_bundled_libraries(client: TestClient) -> None:
    assert client.get("/healthz").json() == {
        "ok": True,
        "cli": True,
        "gsap": True,
        "libs": {"gsap": "3.14.2", "d3": "7.9.2", "plugins": ["SplitText", "CustomEase"]},
        "busy": False,
        "busy_job": None,
    }


# --- Lint and snapshots ---------------------------------------------------------


def test_lint_answers_findings_without_sidecar_paths(client: TestClient) -> None:
    report = client.post("/lint", content=_project()).json()
    assert report["ok"] is True
    assert "_meta" not in report
    assert report["findings"][0]["file"] == "index.html"


def test_snapshots_return_one_still_per_time(client: TestClient, server: types.ModuleType) -> None:
    stills = client.post("/snapshots?at=0.5,2", content=_project()).json()["stills"]
    assert [s["t"] for s in stills] == [0.5, 2.0]
    assert all(s["png_base64"] for s in stills)
    assert [p.name for p in server.SCRATCH.iterdir() if p.name.startswith("q-")] == []


@pytest.mark.parametrize("at", ["", "a,b", "-1", ",".join(["1"] * 9)])
def test_snapshot_times_are_bounded(client: TestClient, at: str) -> None:
    assert client.post(f"/snapshots?at={at}", content=_project()).status_code == 422


# --- Parsing the CLI ------------------------------------------------------------


def test_progress_is_read_from_the_machine_lines_only(server: types.ModuleType) -> None:
    line = '@hf-progress {"code":"capture","done":27,"total":240,"pct":12}'
    assert server.parse_progress(line) == ("capture", 27, 240)
    assert server.parse_progress("  ████░░ 40%  Capturing") is None
    assert server.parse_progress("@hf-progress {broken") is None


def test_the_job_counts_frames_not_the_assemble_stages_seconds(server: types.ModuleType) -> None:
    # On the box a 40 s render ended "assemble 40/40" and its row read 40 frames, 1.3 s long.
    job = server.Job(id="j", dir=server.SCRATCH / "j", fps=30, quality="draft")
    steps = (("capture", 600, 1200), ("encode", 0, 0), ("encode", 1200, 1200), ("assemble", 40, 40))
    for code, done, total in steps:
        line = f'@hf-progress {{"code":"{code}","done":{done},"total":{total},"pct":95}}'
        server._take_line(job, line)
    assert (job.stage, job.done, job.total) == ("assemble", 1200, 1200)


def test_the_timeout_follows_the_declared_length(server: types.ModuleType) -> None:
    assert server.video_seconds('<div data-composition-id="v" data-duration="42.5">') == 42.5
    assert server.video_seconds('<div data-duration="12" data-composition-id="v">') == 12.0
    assert server.video_seconds("<div></div>") == 60.0


# --- The compose fence the sidecar rests on -------------------------------------


def _compose() -> dict:
    import yaml

    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def test_the_video_network_is_declared_egress_free() -> None:
    assert _compose()["networks"]["video"]["internal"] is True


def test_only_the_api_shares_the_video_network() -> None:
    """A network with no gateway still reaches everything ON it, so membership is the
    claim: a third service here would hand model-authored pages a route to it."""
    services = _compose()["services"]
    on_video = {name for name, spec in services.items() if "video" in (spec.get("networks") or [])}
    assert on_video == {"videorender", "api"}
    assert services["videorender"]["networks"] == ["video"]


def test_the_renderer_holds_no_credentials_and_only_its_scratch() -> None:
    spec = _compose()["services"]["videorender"]
    assert spec["volumes"] == ["videorender_scratch:/scratch"]
    for key, value in (spec.get("environment") or {}).items():
        assert key.startswith("VIDEORENDER_"), f"unexpected env on the renderer: {key}"
        assert "PASSWORD" not in str(value).upper() and "TOKEN" not in str(value).upper()


def test_the_renderer_is_locked_down_at_the_container_level() -> None:
    spec = _compose()["services"]["videorender"]
    assert spec["read_only"] is True
    assert spec["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in spec["security_opt"]
    assert spec["pids_limit"] > 0
    assert any(mount.startswith("/tmp:") for mount in spec["tmpfs"])


def test_the_renderer_is_stock_stack_not_profile_gated() -> None:
    """CLAUDE.md #10: a profile would make the tool exist only after a CLI step."""
    assert "profiles" not in _compose()["services"]["videorender"]


def test_the_image_runs_as_a_non_root_user_with_telemetry_off() -> None:
    dockerfile = (_DEPLOY / "Dockerfile.videorender").read_text()
    assert "\nUSER videorender" in dockerfile
    server = _SERVER.read_text()
    assert '"PRODUCER_RESTRICT_PAGE_NETWORK": "true"' in server
