"""The `videorender` sidecar (deploy/videorender): its job API and the fence it sits behind.

Loaded by path like `test_pysandbox_server.py` loads the code sandbox: `deploy/` is not on
the backend's import path. The HyperFrames CLI is replaced by a small script that speaks
the same `@hf-progress` contract and writes the same files, so these tests pin the server's
own behaviour (one job at a time, cancellation, wiping, the child environment) without a
browser. The real CLI is exercised by the image's build-time smoke render, which CI runs.
"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import os
import shutil
import sys
import tarfile
import time
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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
    if "COPY" in page:
        import shutil
        shutil.copyfile(Path(os.environ["VR_TEST_OUT"], "source.mp4"), out)
        print("@hf-progress " + json.dumps({"code": "capture", "done": 3, "total": 3}))
        sys.exit(0)
    for done in range(1, 4):
        print("@hf-progress " + json.dumps({"code": "capture", "done": done, "total": 3}))
        print("  ████░░ 40%  Capturing", flush=True)
        if "SLOW" in page:
            time.sleep(0.5)
    out.write_bytes(b"\\x00\\x00\\x00\\x18ftypmp42fake-video")
    Path(os.environ["VR_TEST_OUT"], "env.json").write_text(json.dumps(dict(os.environ)))
    Path(os.environ["VR_TEST_OUT"], "argv.json").write_text(json.dumps(sys.argv))
    Path(os.environ["VR_TEST_OUT"], "page.html").write_text(page)
elif cmd == "lint" and "HANG" in page:
    time.sleep(60)
elif cmd == "lint":
    print(json.dumps({
        "ok": True, "errorCount": 0, "warningCount": 1,
        "findings": [{
            "code": "w", "severity": "warning", "file": str(project / "index.html"), "line": 3,
        }],
        "_meta": {"cwd": str(project)},
    }))
elif cmd == "check" and "CHECKSTALL" in page:
    time.sleep(60)
elif cmd == "check" and "CHECKFAIL" in page:
    print(json.dumps({"ok": False, "error": {"message": "Chrome did not start"}}))
    sys.exit(1)
elif cmd == "check":
    Path(os.environ["VR_TEST_OUT"], "check-argv.json").write_text(json.dumps(sys.argv))
    # check's own stop is an error too, but not the page's; its lint section has no lines.
    runtime = [
        {"code": "layout_w", "severity": "warning", "message": "noise"},
        {"code": "check_budget_reached", "severity": "error", "message": "budget"},
    ]
    if "THROWS" in page:
        runtime.append({
            "code": "page_error", "severity": "error", "message": "SyntaxError: '#cd1.5'",
            "sourceFile": str(project / "index.html"),
        })
    if "FXISSUE" in page:
        runtime.append({"code": "console_warning", "severity": "warning",
                        "message": 'JBFX issue: grade: unknown look "teal" (repeated 3 times)'})
        runtime.append({"code": "console_warning", "severity": "warning", "message": "other"})
    print("Checking...")
    print(json.dumps({
        "ok": False,
        "lint": {"ok": True, "errorCount": 0, "findings": [{"code": "w", "severity": "warning"}]},
        "runtime": {"ok": False, "findings": runtime},
    }))
    sys.exit(1)
elif cmd == "snapshot":
    Path(os.environ["VR_TEST_OUT"], "snapshot-files.json").write_text(
        json.dumps(sorted(p.name for p in project.iterdir()))
    )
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
    assert set(job["timings"]) == {"starting", "capture"}
    video = client.get(f"/jobs/{job['id']}/output")
    assert video.status_code == 200
    assert video.headers["content-type"] == "video/mp4"
    assert b"ftyp" in video.content
    # The uploaded project and the frame temp files go as soon as the render ends; only the
    # result waits to be fetched.
    job_dir = server.SCRATCH / job["id"]
    assert not (job_dir / "project").exists()
    assert not (job_dir / "tmp").exists()


def test_a_job_that_reads_done_has_already_dropped_its_files(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    wipe = server._wipe

    def slow_wipe(path: Path) -> None:
        time.sleep(0.2)
        wipe(path)

    monkeypatch.setattr(server, "_wipe", slow_wipe)
    job = _wait(client, client.post("/jobs", content=_project()).json()["id"])
    assert job["state"] == "done"
    left = {p.name for p in (server.SCRATCH / job["id"]).iterdir()}
    assert not left & {"project", "tmp", "home"}


def test_a_job_says_how_long_each_stage_took(server: types.ModuleType, tmp_path: Path) -> None:
    """Which part of a slow render was slow: capture and encode overlap, so a stage the CLI
    comes back to adds up, and a job that stops mid-stage still counts that stage."""
    job = server.Job(id="j", dir=tmp_path, fps=30, quality="standard")
    job.stage_since = 100.0
    clock = iter([101.0, 104.0, 105.0, 111.0])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.time, "monotonic", lambda: next(clock))
        for stage in ("capture", "encode", "capture", "deliver"):
            job.enter(stage)
    job.state, job.finished = "failed", 113.0
    assert server._out(job).timings == {
        "starting": 1.0, "capture": 9.0, "encode": 1.0, "deliver": 2.0,
    }  # fmt: skip


_SIZED = (
    '<div id="root" data-composition-id="v" data-start="0" data-duration="3"'
    ' data-width="{}" data-height="{}"><div class="k"></div></div>'
)


def test_a_draft_paints_the_untouched_page_at_a_third_the_scale(
    client: TestClient, tmp_path: Path
) -> None:
    """The owner reviews a long video as a quick draft before its full render, and the draft
    must lay out exactly as the final: the page goes to the CLI as written, and only the
    device scale the image's HyperFrames patch reads changes."""
    page = _SIZED.format(1920, 1080)
    job = _wait(
        client, client.post("/jobs?quality=draft", content=_tar({"index.html": page})).json()["id"]
    )
    assert job["state"] == "done"
    assert (tmp_path / "page.html").read_text() == page
    env = json.loads((tmp_path / "env.json").read_text())
    assert float(env["JB_DRAFT_SCALE"]) * 1920 == pytest.approx(640)
    # HyperFrames' HDR route refuses a scale under 1, so a draft is always SDR.
    assert "--sdr" in json.loads((tmp_path / "argv.json").read_text())


def test_a_standard_render_sets_no_draft_scale(client: TestClient, tmp_path: Path) -> None:
    project = _tar({"index.html": _SIZED.format(1920, 1080)})
    job = _wait(client, client.post("/jobs", content=project).json()["id"])
    assert job["state"] == "done"
    assert "JB_DRAFT_SCALE" not in json.loads((tmp_path / "env.json").read_text())
    assert "--sdr" not in json.loads((tmp_path / "argv.json").read_text())


@pytest.mark.parametrize(
    ("size", "frame"),
    [
        ((1920, 1080), (640, 360)),
        ((1080, 1920), (360, 640)),
        ((1080, 1080), (360, 360)),
        # x264 refuses an odd side; both sides land on the even ones the card shows.
        ((1280, 720), (426, 240)),
        ((640, 360), (214, 120)),
        # 723 / 6 is 40.5: half up, as the PWA's Math.round, not Python's half-to-even.
        ((723, 723), (242, 242)),
    ],
)
def test_a_draft_frame_is_a_third_with_even_sides(
    server: types.ModuleType, size: tuple[int, int], frame: tuple[int, int]
) -> None:
    from jbrain.videorender import draft_size

    scale = server.draft_scale(_SIZED.format(*size))
    # HyperFrames' own arithmetic: each side times the one scale, rounded.
    assert (round(size[0] * scale), round(size[1] * scale)) == frame
    assert draft_size(*size) == frame


def test_the_root_size_is_read_whatever_its_quoting(server: types.ModuleType) -> None:
    page = "<main data-height='1920' data-composition-id=\"p\" data-width=1080></main>"
    assert server.draft_scale(page) == pytest.approx(1 / 3)


@pytest.mark.parametrize(
    "html",
    [
        '<div data-composition-id="v" data-duration="3">no size</div>',
        "<div>no root</div>",
        _SIZED.format(4, 4),
    ],
)
def test_a_page_without_a_usable_size_renders_full_size(
    server: types.ModuleType, html: str
) -> None:
    assert server.draft_scale(html) is None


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


def test_spare_snapshots_leave_a_slot_for_checks(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_one_shots", server.MAX_ONE_SHOTS - 1)
    assert client.post("/snapshots?at=1&spare=1", content=_project()).status_code == 409
    assert client.post("/snapshots?at=1", content=_project()).status_code == 200
    monkeypatch.setattr(server, "_one_shots", 0)
    assert client.post("/snapshots?at=1&spare=1", content=_project()).status_code == 200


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


def test_lint_keeps_lints_lines_and_leaves_checks_own_stops_out(
    client: TestClient, tmp_path: Path
) -> None:
    report = client.post("/lint", content=_project()).json()
    assert report["ok"] is True
    assert [(f["code"], f["line"]) for f in report["findings"]] == [("w", 3)]
    argv = json.loads((tmp_path / "check-argv.json").read_text())
    assert argv[1] == "check" and "--json" in argv and "--no-cache" in argv


def test_a_page_whose_script_throws_lints_with_an_error(client: TestClient) -> None:
    report = client.post("/lint", content=_project("THROWS")).json()
    assert report["ok"] is False
    assert report["errorCount"] == 1
    thrown = report["findings"][-1]
    assert thrown["code"] == "page_error"
    assert thrown["sourceFile"] == "index.html"


@pytest.mark.parametrize(
    ("lint_out", "check_out"),
    [
        ("not json", "{}"),
        ('{"findings": []}', "not json"),
        ('{"findings": null}', "{}"),
        ("[]", "{}"),
    ],
)
def test_a_report_that_is_not_the_clis_json_is_refused(
    server: types.ModuleType, lint_out: str, check_out: str
) -> None:
    with pytest.raises(ValueError):
        server.lint_report(lint_out, check_out)


def test_a_check_that_hangs_times_out_and_frees_its_slot(
    client: TestClient, server: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "LINT_TIMEOUT_S", 0.5)
    assert client.post("/lint", content=_project("CHECKSTALL")).status_code == 504
    assert server._one_shots == 0
    assert client.post("/lint", content=_project()).status_code == 200


def test_jbfx_issues_come_back_apart_from_the_findings(client: TestClient) -> None:
    report = client.post("/lint", content=_project("FXISSUE")).json()
    assert report["jbfx_issues"] == ['grade: unknown look "teal"']
    assert report["ok"] is True and [f["code"] for f in report["findings"]] == ["w"]
    assert client.post("/lint", content=_project()).json()["jbfx_issues"] == []


def test_a_check_that_fails_whole_leaves_lints_report(client: TestClient) -> None:
    report = client.post("/lint", content=_project("CHECKFAIL")).json()
    assert report["ok"] is True
    assert [f["code"] for f in report["findings"]] == ["w"]


def test_a_check_without_a_runtime_section_adds_nothing(server: types.ModuleType) -> None:
    report = server.lint_report(
        '{"ok": true, "errorCount": 0, "findings": []}', '{"runtime": null}'
    )
    assert report["ok"] is True and report["findings"] == []


def test_snapshots_return_one_still_per_time(client: TestClient, server: types.ModuleType) -> None:
    stills = client.post("/snapshots?at=0.5,2", content=_project()).json()["stills"]
    assert [s["t"] for s in stills] == [0.5, 2.0]
    assert all(s["png_base64"] for s in stills)
    assert [p.name for p in server.SCRATCH.iterdir() if p.name.startswith("q-")] == []


def test_a_span_base_never_reaches_a_still_or_a_check(
    client: TestClient, server: types.ModuleType, tmp_path: Path
) -> None:
    # The earlier render rides in a span job's project for the splice; the page must not
    # fetch it, nor HyperFrames count it as the page's, while stills are taken.
    project = _tar(
        {"index.html": _PAGE.format(""), "img/a.png": b"\x89PNG", server.SPLICE_BASE: b"mp4"}
    )
    client.post("/snapshots?at=0.5", content=project).raise_for_status()
    seen = json.loads((tmp_path / "snapshot-files.json").read_text())
    assert server.SPLICE_BASE not in seen and "index.html" in seen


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
    # Bounded, and above what 8 workers and two checks need (compose says how it was measured).
    assert 1400 <= spec["pids_limit"] <= 4096
    assert any(mount.startswith("/tmp:") for mount in spec["tmpfs"])


def test_the_renderer_is_stock_stack_not_profile_gated() -> None:
    """CLAUDE.md #10: a profile would make the tool exist only after a CLI step."""
    assert "profiles" not in _compose()["services"]["videorender"]


def test_the_image_runs_as_a_non_root_user_with_telemetry_off() -> None:
    dockerfile = (_DEPLOY / "Dockerfile.videorender").read_text()
    assert "\nUSER videorender" in dockerfile
    server = _SERVER.read_text()
    assert '"PRODUCER_RESTRICT_PAGE_NETWORK": "true"' in server


def test_the_image_gives_each_capture_worker_its_own_mp4_encoder() -> None:
    """One FFmpeg decodes every worker's frames on one thread, so without this patch extra
    workers add nothing. The image build renders with it; this pins that it stays wired."""
    dockerfile = (_DEPLOY / "Dockerfile.videorender").read_text()
    assert 'args.outputFormat === "webm" || args.outputFormat === "mp4"' in dockerfile
    assert 'sceneCutKeyframes: args.extension === "mp4"' in dockerfile
    workers = _compose()["services"]["videorender"]["environment"]["VIDEORENDER_WORKERS"]
    assert workers == "${VIDEORENDER_WORKERS:-8}"


# --- The delivery pass ----------------------------------------------------------

needs_ffmpeg = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg not installed",
)


def _clip(path: Path, *, noisy: bool, faststart: bool) -> None:
    """A real 2 s, 320x180 MP4 with AAC sound: noise at CRF 0 is far over the scaled cap
    (about 390 kbps at this size), a test card at CRF 35 far under it."""
    import subprocess

    noise = "nullsrc=s=320x180:r=30,geq=random(1)*255:128:128"
    source = noise if noisy else "testsrc=s=320x180:r=30"
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i", source]
    cmd += ["-f", "lavfi", "-i", "sine=f=440:sample_rate=48000", "-t", "2"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "0" if noisy else "35"]
    cmd += ["-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"]
    cmd += ["-movflags", "+faststart"] if faststart else []
    subprocess.run([*cmd, str(path)], check=True)


@pytest.fixture(scope="module")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg not installed")
    root = tmp_path_factory.mktemp("clips")
    made = {}
    for name, noisy, faststart in (
        ("heavy", True, True),
        ("light", False, True),
        ("light_moov_last", False, False),
    ):
        made[name] = root / f"{name}.mp4"
        _clip(made[name], noisy=noisy, faststart=faststart)
    return made


def _render(client: TestClient, server: types.ModuleType, clip: Path) -> tuple[dict, bytes]:
    shutil.copyfile(clip, server.SCRATCH.parent / "source.mp4")
    job = _wait(client, client.post("/jobs", content=_project("COPY")).json()["id"])
    return job, client.get(f"/jobs/{job['id']}/output").content


def _probe(server: types.ModuleType, data: bytes, tmp_path: Path) -> Any:
    import asyncio

    path = tmp_path / "probe.mp4"
    path.write_bytes(data)
    return asyncio.run(server.probe_media(path))


@needs_ffmpeg
def test_a_render_too_heavy_to_stream_is_re_encoded_in_place(
    client: TestClient, server: types.ModuleType, clips: dict[str, Path], tmp_path: Path
) -> None:
    """The kaleidoscope's 65 Mbps would not play on the owner's phone. The render's own file
    stays beside it, for the download."""
    before = server.moov_first(clips["heavy"]), clips["heavy"].stat().st_size
    job, video = _render(client, server, clips["heavy"])
    assert job["state"] == "done" and job["stage"] == "done"
    assert job["source_bytes"] == before[1] and job["has_source"] is True
    original = client.get(f"/jobs/{job['id']}/source")
    assert original.status_code == 200
    assert original.content == clips["heavy"].read_bytes()
    assert job["size_bytes"] == len(video) < before[1] // 4
    info = _probe(server, video, tmp_path)
    assert info is not None
    assert (info.video_codec, info.audio_codec, info.width) == ("h264", "aac", 320)
    assert info.faststart
    assert not (server.SCRATCH / job["id"] / "deliver.mp4").exists()
    assert (server.SCRATCH / job["id"] / "poster.jpg").is_file()
    # The api's delete, once it has stored both, takes both.
    assert client.delete(f"/jobs/{job['id']}").status_code == 200
    assert not (server.SCRATCH / job["id"]).exists()


@needs_ffmpeg
def test_a_streamable_render_is_left_alone(
    client: TestClient, server: types.ModuleType, clips: dict[str, Path]
) -> None:
    job, video = _render(client, server, clips["light"])
    assert job["state"] == "done"
    assert video == clips["light"].read_bytes()
    assert job["source_bytes"] is None and job["has_source"] is False
    assert client.get(f"/jobs/{job['id']}/source").status_code == 404


@needs_ffmpeg
def test_a_light_render_with_its_index_last_is_only_remuxed(
    client: TestClient, server: types.ModuleType, clips: dict[str, Path], tmp_path: Path
) -> None:
    assert not server.moov_first(clips["light_moov_last"])
    job, video = _render(client, server, clips["light_moov_last"])
    assert job["state"] == "done" and job["source_bytes"] is None
    # A remux is the same picture: the one file is the stream and the download.
    assert not (server.SCRATCH / job["id"] / "source.mp4").exists()
    out = tmp_path / "out.mp4"
    out.write_bytes(video)
    assert server.moov_first(out)
    # Copied streams, not re-encoded: the same size give or take the container.
    assert abs(len(video) - clips["light_moov_last"].stat().st_size) < 4096


def _fake_ffmpeg(tmp_path: Path, body: str) -> str:
    stub = tmp_path / "fake-ffmpeg"
    stub.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}")
    stub.chmod(0o755)
    return str(stub)


def _dead(pid: int) -> bool:
    for _ in range(100):
        # Read, not checked then read: a process reaped between the two raises, and is dead.
        try:
            state = Path(f"/proc/{pid}/stat").read_text().split(")")[1].split()[0]
        except OSError:
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


def test_a_probe_that_hangs_is_killed_with_its_children(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ffprobe in its own group, so the timeout's kill reaches it and anything it started,
    and as the job's process, so a cancel reaches it too."""
    import asyncio

    pids = tmp_path / "pids"
    body = (
        "import subprocess\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pids)!r}, 'w').write(f'{{os.getpid()}} {{child.pid}}')\n"
        "time.sleep(60)\n"
    )
    monkeypatch.setattr(server, "FFPROBE", _fake_ffmpeg(tmp_path, body))
    monkeypatch.setattr(server, "PROBE_TIMEOUT_S", 1.0)
    video = tmp_path / "job" / "out.mp4"
    video.parent.mkdir()
    video.write_bytes(b"not a video")
    job = types.SimpleNamespace(dir=video.parent, proc=None, state="running")
    started = time.monotonic()
    assert asyncio.run(server.probe_media(video, job)) is None
    assert time.monotonic() - started < 15
    probe, child = (int(p) for p in pids.read_text().split())
    assert job.proc is not None and job.proc.pid == probe
    assert _dead(probe) and _dead(child), "the probe outlived its timeout"


@needs_ffmpeg
def test_a_failed_delivery_pass_keeps_the_render_and_says_why(
    client: TestClient,
    server: types.ModuleType,
    clips: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A working video beats none."""
    body = 'print("Error: encoder exploded", file=sys.stderr)\nsys.exit(1)\n'
    monkeypatch.setattr(server, "FFMPEG", _fake_ffmpeg(tmp_path, body))
    with caplog.at_level("WARNING", logger="videorender"):
        job, video = _render(client, server, clips["heavy"])
    assert job["state"] == "done" and job["error"] == ""
    assert video == clips["heavy"].read_bytes()
    assert job["source_bytes"] is None
    assert "encoder exploded" in caplog.text
    assert sorted(p.name for p in (server.SCRATCH / job["id"]).iterdir()) == [
        "out.mp4",
        "poster.jpg",
    ]


@needs_ffmpeg
def test_a_delivery_pass_that_runs_out_of_time_keeps_the_render(
    client: TestClient,
    server: types.ModuleType,
    clips: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(server, "FFMPEG", _fake_ffmpeg(tmp_path, "time.sleep(60)\n"))
    monkeypatch.setattr(server, "DELIVERY_MIN_S", 0.5)
    monkeypatch.setattr(server, "DELIVERY_GRACE_S", -10_000.0)
    job, video = _render(client, server, clips["heavy"])
    assert job["state"] == "done"
    assert video == clips["heavy"].read_bytes()


@needs_ffmpeg
def test_cancelling_during_the_delivery_pass_kills_it(
    client: TestClient,
    server: types.ModuleType,
    clips: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    pid_file = tmp_path / "ffmpeg.pid"
    body = f"open({str(pid_file)!r}, 'w').write(str(os.getpid()))\ntime.sleep(60)\n"
    monkeypatch.setattr(server, "FFMPEG", _fake_ffmpeg(tmp_path, body))
    shutil.copyfile(clips["heavy"], server.SCRATCH.parent / "source.mp4")
    job = client.post("/jobs", content=_project("COPY")).json()
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text():
            break
        time.sleep(0.05)
    assert client.get(f"/jobs/{job['id']}").json()["stage"] == "deliver"
    pid = int(pid_file.read_text())
    assert client.delete(f"/jobs/{job['id']}").json()["state"] == "cancelled"
    for _ in range(100):
        stat = Path(f"/proc/{pid}/stat")
        if not stat.exists() or stat.read_text().split(")")[1].split()[0] == "Z":
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the delivery pass outlived its job")
    assert not (server.SCRATCH / job["id"]).exists()


@needs_ffmpeg
def test_the_disk_guard_stops_a_delivery_pass_but_keeps_the_render(
    client: TestClient,
    server: types.ModuleType,
    clips: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_deliver = server._deliver

    async def deliver_on_a_full_disk(job: object, **kwargs: object) -> None:
        monkeypatch.setattr(server, "MIN_FREE_BYTES", 1 << 62)
        await real_deliver(job, **kwargs)

    monkeypatch.setattr(server, "FFMPEG", _fake_ffmpeg(tmp_path, "time.sleep(60)\n"))
    monkeypatch.setattr(server, "_deliver", deliver_on_a_full_disk)
    job, video = _render(client, server, clips["heavy"])
    assert job["state"] == "done" and job["error"] == ""
    assert video == clips["heavy"].read_bytes()


@needs_ffmpeg
def test_a_delivery_file_that_cannot_take_its_place_puts_the_render_back(
    client: TestClient,
    server: types.ModuleType,
    clips: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_replace = server.os.replace

    def replace(src: object, dst: object) -> None:
        if Path(str(src)).name == "deliver.mp4":
            raise OSError("no space left on device")
        real_replace(src, dst)

    monkeypatch.setattr(server.os, "replace", replace)
    job, video = _render(client, server, clips["heavy"])
    assert job["state"] == "done" and job["has_source"] is False
    assert video == clips["heavy"].read_bytes()
    assert not (server.SCRATCH / job["id"] / "source.mp4").exists()


@needs_ffmpeg
def test_the_poster_step_is_killable(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hung poster grab is the job's own process, so a cancel or its timeout ends it."""
    slow = tmp_path / "bin" / "ffmpeg"
    slow.parent.mkdir()
    slow.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    slow.chmod(0o755)
    monkeypatch.setenv("PATH", str(slow.parent), prepend=os.pathsep)
    job = server.Job(id="j", dir=tmp_path, fps=30, quality="standard")

    async def go() -> None:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(server._make_poster(job), timeout=1)
        assert job.proc is not None and job.proc.returncode is None
        await server._kill(job)
        assert job.proc.returncode is not None

    asyncio.run(go())


def test_the_default_worker_count_stays_within_the_cores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    monkeypatch.delenv("VIDEORENDER_WORKERS", raising=False)
    assert _load_server().WORKERS == 2


def test_the_disk_watch_ends_with_the_process_it_started_beside(
    server: types.ModuleType, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The render's watch must not follow the job into its delivery pass, which has its own."""
    monkeypatch.setattr(server, "DISK_CHECK_SECONDS", 0.01)
    monkeypatch.setattr(server, "MIN_FREE_BYTES", 0)
    job = server.Job(id="j", dir=tmp_path, fps=30, quality="standard")
    job.proc = types.SimpleNamespace(returncode=None)

    async def go() -> None:
        watch = asyncio.create_task(server._watch_disk(job))
        await asyncio.sleep(0.03)
        render, job.proc = job.proc, types.SimpleNamespace(returncode=None)
        render.returncode = 0
        await asyncio.wait_for(watch, timeout=2)

    asyncio.run(go())


def test_the_delivery_cap_scales_with_the_frame(server: types.ModuleType) -> None:
    def info(bitrate: int, width: int, height: int, **kw: object) -> object:
        fields = {"video_codec": "h264", "audio_codec": "aac", "faststart": True, **kw}
        return server.MediaInfo(bitrate=bitrate, width=width, height=height, **fields)

    src, dst = Path("in.mp4"), Path("out.mp4")
    assert server.delivery_command(info(13_000_000, 1920, 1080), src, dst) is None
    heavy = server.delivery_command(info(15_000_000, 1920, 1080), src, dst)
    assert heavy[heavy.index("-maxrate") + 1] == "12000000"
    assert heavy[heavy.index("-c:a") + 1] == "copy"
    # 720p has 4/9 of the pixels, so 8 Mbps is over its cap of about 6.2.
    small = server.delivery_command(info(8_000_000, 1280, 720, audio_codec="opus"), src, dst)
    assert small[small.index("-maxrate") + 1] == str(int(12_000_000 * 4 / 9))
    assert small[small.index("-c:a") + 1 : small.index("-c:a") + 4] == ["aac", "-b:a", "192k"]
    remux = server.delivery_command(info(1_000_000, 1920, 1080, faststart=False), src, dst)
    assert "libx264" not in remux and "+faststart" in remux


def test_the_index_position_is_read_from_the_top_level_boxes(
    server: types.ModuleType, tmp_path: Path
) -> None:
    def box(kind: bytes, body: bytes = b"") -> bytes:
        return (8 + len(body)).to_bytes(4, "big") + kind + body

    def big_box(kind: bytes, body: bytes) -> bytes:
        return (1).to_bytes(4, "big") + kind + (16 + len(body)).to_bytes(8, "big") + body

    cases = {
        "front": box(b"ftyp", b"isom") + box(b"moov") + box(b"mdat", b"x" * 64),
        "back": box(b"ftyp", b"isom") + box(b"mdat", b"x" * 64) + box(b"moov"),
        "after_big_free": box(b"ftyp") + big_box(b"free", b"y" * 32) + box(b"moov"),
        "truncated": box(b"ftyp")[:6],
    }
    found = {}
    for name, data in cases.items():
        (tmp_path / name).write_bytes(data)
        found[name] = server.moov_first(tmp_path / name)
    assert found == {"front": True, "back": False, "after_big_free": True, "truncated": False}
