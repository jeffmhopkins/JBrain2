"""The api's side of the video renderer: the sidecar client, the project packer, the probe
project, and the debug routes that measure the renderer on the box. The sidecar itself is
`test_videorender_server.py`; here it is an httpx MockTransport."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import tarfile
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import HTTPException

from jbrain.api import debug_video
from jbrain.video_probe import build_project, slide_starts
from jbrain.videorender import (
    VideoRenderClient,
    VideoRenderError,
    _job,
    pack_project,
    remote_references,
)

PRINCIPAL: Any = SimpleNamespace(id="x", label="l", kind="capability_token")


class _Sidecar:
    """Just enough of the sidecar: a job that runs for `polls` status reads, then ends."""

    def __init__(self, *, polls: int = 1, end: str = "done", busy: bool = False) -> None:
        self.polls, self.end, self.busy = polls, end, busy
        self.projects: list[bytes] = []
        self.params: list[dict[str, str]] = []
        self.deleted = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/healthz":
            busy = "j1" if self.polls > 0 and self.projects else None
            return httpx.Response(200, json={"ok": True, "cli": True, "busy_job": busy})
        if path == "/jobs" and request.method == "POST":
            if self.busy:
                return httpx.Response(409, json={"detail": "a render is already running"})
            self.projects.append(request.content)
            self.params.append(dict(request.url.params))
            return httpx.Response(202, json=self._job("running"))
        if path == "/jobs/j1" and request.method == "GET":
            self.polls -= 1
            state = "running" if self.polls > 0 else self.end
            return httpx.Response(200, json=self._job(state))
        if path == "/jobs/j1/output":
            return httpx.Response(200, content=b"ftyp" + b"v" * 70_000)
        if path == "/jobs/j1/source":
            return httpx.Response(200, content=b"ftyp" + b"o" * 90_000)
        if path == "/jobs/j1/poster":
            return httpx.Response(200, content=b"jpeg")
        if path == "/jobs/j1" and request.method == "DELETE":
            self.deleted += 1
            self.polls = 0
            return httpx.Response(200, json=self._job("cancelled"))
        if path == "/lint":
            return httpx.Response(200, json={"ok": True, "findings": []})
        if path == "/snapshots":
            times = request.url.params["at"].split(",")
            stills = [
                {"t": float(t), "png_base64": base64.b64encode(b"png").decode()} for t in times
            ]
            return httpx.Response(200, json={"stills": stills})
        return httpx.Response(404, json={"detail": "no such job"})

    def _job(self, state: str) -> dict[str, object]:
        return {
            "id": "j1",
            "state": state,
            "stage": "capture",
            "done": 3,
            "total": 9,
            "error": "boom" if state == "failed" else "",
            "elapsed_s": 1.0,
            "timings": {"starting": 0.4, "capture": 0.6},
            "size_bytes": 70_004 if state == "done" else None,
            "source_bytes": 90_004 if state == "done" else None,
            "has_source": state == "done",
        }


def _client(sidecar: _Sidecar) -> VideoRenderClient:
    return VideoRenderClient("http://videorender:8000", transport=httpx.MockTransport(sidecar))


# --- The packer and the page rule ------------------------------------------------


def test_a_project_packs_into_a_tar_with_its_page() -> None:
    packed = pack_project({"index.html": b"<p>", "assets/a.png": b"png"})
    with tarfile.open(fileobj=io.BytesIO(packed)) as tar:
        assert sorted(tar.getnames()) == ["assets/a.png", "index.html"]


@pytest.mark.parametrize(
    "files",
    [{"a.png": b"x"}, {"index.html": b"", "../x": b""}, {"index.html": b"", "/etc/x": b""}],
)
def test_a_bad_project_is_refused_before_it_is_sent(files: dict[str, bytes]) -> None:
    with pytest.raises(VideoRenderError):
        pack_project(files)


def test_remote_references_are_found_and_namespaces_are_not() -> None:
    page = (
        '<img src="https://evil.example/x.png"><script src="//cdn.example/g.js"></script>'
        '<div style="background:url(//cdn.example/bg.jpg)"></div>'
        '<svg xmlns="http://www.w3.org/2000/svg"></svg><img src="assets/p0.jpg">'
    )
    found = remote_references(page)
    assert any("evil.example" in r for r in found)
    assert any("cdn.example/g.js" in r for r in found)
    assert any("bg.jpg" in r for r in found)
    assert not any("w3.org" in r for r in found)
    assert remote_references('<img src="assets/p0.jpg">') == []


# --- The client -------------------------------------------------------------------


def test_the_client_speaks_the_sidecar_api() -> None:
    sidecar = _Sidecar(polls=1)
    client = _client(sidecar)

    async def go() -> None:
        assert (await client.health())["ok"] is True
        job = await client.start(b"tar", fps=24, quality="draft")
        assert (job.id, job.state) == ("j1", "running")
        assert sidecar.params[0] == {"fps": "24", "quality": "draft"}
        await client.start(b"tar", workers=8)
        assert sidecar.params[1]["workers"] == "8"
        sidecar.polls = 1
        done = await client.status("j1")
        assert done.state == "done" and done.size_bytes == 70_004
        assert done.source_bytes == 90_004
        assert len(b"".join([c async for c in client.stream_source("j1")])) == 90_004
        assert (await client.output("j1")).startswith(b"ftyp")
        assert b"".join([c async for c in client.stream_output("j1")]).startswith(b"ftyp")
        assert await client.poster("j1") == b"jpeg"
        await client.delete("j1")
        assert (await client.lint(b"tar"))["ok"] is True
        assert await client.snapshots(b"tar", [0.5, 2]) == [(0.5, b"png"), (2.0, b"png")]

    asyncio.run(go())


def test_a_span_job_sends_its_seconds_and_reads_what_it_came_to() -> None:
    sidecar = _Sidecar(polls=1)
    client = _client(sidecar)
    job = asyncio.run(client.start(b"tar", span=(20.0, 30.0)))
    assert (sidecar.params[0]["start_s"], sidecar.params[0]["end_s"]) == ("20.0", "30.0")
    assert (job.span, job.spliced, job.span_note) == (None, False, "")
    spliced = _job({"id": "j", "state": "done", "span": [15, 30], "spliced": True})
    assert (spliced.span, spliced.spliced) == ((15.0, 30.0), True)
    whole = _job({"id": "j", "state": "done", "span": None, "span_note": "rendered whole: x"})
    assert (whole.span, whole.span_note) == (None, "rendered whole: x")


def test_the_client_reports_refusals_with_their_status() -> None:
    client = _client(_Sidecar(busy=True))
    with pytest.raises(VideoRenderError) as caught:
        asyncio.run(client.start(b"tar"))
    assert caught.value.status == 409
    assert "already running" in str(caught.value)
    with pytest.raises(VideoRenderError) as missing:
        asyncio.run(client.status("nope"))
    assert missing.value.status == 404


def test_the_client_bounds_its_own_arguments() -> None:
    client = _client(_Sidecar())
    with pytest.raises(VideoRenderError):
        asyncio.run(client.start(b"tar", quality="best"))
    with pytest.raises(VideoRenderError):
        asyncio.run(client.snapshots(b"tar", []))


def test_an_unconfigured_or_unreachable_renderer_is_an_error() -> None:
    assert not VideoRenderClient("").enabled
    with pytest.raises(VideoRenderError, match="not configured"):
        asyncio.run(VideoRenderClient("").health())

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    dead = VideoRenderClient("http://videorender:8000", transport=httpx.MockTransport(down))
    with pytest.raises(VideoRenderError, match="unreachable"):
        asyncio.run(dead.health())
    with pytest.raises(VideoRenderError, match="unreachable"):
        asyncio.run(_drain(dead))


async def _drain(client: VideoRenderClient) -> None:
    async for _ in client.stream_output("j1"):
        pass


# --- The probe project ------------------------------------------------------------


def test_the_probe_project_is_self_contained_and_sized_to_order() -> None:
    files = build_project(14, width=640, height=360, title="Hello")
    page = files["index.html"].decode()
    assert 'data-duration="14"' in page and 'data-width="640"' in page
    assert "Hello" in page and 'src="vendor/gsap.min.js"' in page
    assert remote_references(page) == []
    assert files["assets/track.wav"][:4] == b"RIFF"
    assert all(files[f"assets/p{i}.jpg"][:2] == b"\xff\xd8" for i in range(4))
    for start in slide_starts(14):
        assert f'data-start="{start}"' in page


def test_slides_tile_the_whole_length() -> None:
    assert slide_starts(3) == [0.0]
    starts = slide_starts(600)
    assert starts[0] == 0.0
    assert starts[-1] + 6.0 >= 600


# --- The debug routes -------------------------------------------------------------


def _request(client: VideoRenderClient | None) -> Any:
    state = SimpleNamespace(videorender=client)
    return SimpleNamespace(app=SimpleNamespace(state=state), state=SimpleNamespace())


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    debug_video._PROBES.clear()
    monkeypatch.setattr(debug_video, "_POLL_SECONDS", 0.0)
    monkeypatch.setattr(debug_video, "read_memory_gb", lambda: (121.0, 100.0))


async def _finish(probe_id: str) -> debug_video.ProbeJob:
    for _ in range(200):
        probe = await debug_video.probe_status(probe_id, PRINCIPAL)
        if probe.state not in ("building", "running"):
            return probe
        await asyncio.sleep(0.01)
    raise AssertionError("probe never finished")


def test_a_probe_renders_the_synthetic_project_and_reports_its_cost() -> None:
    sidecar = _Sidecar(polls=3)
    request = _request(_client(sidecar))

    async def go() -> None:
        body = debug_video.ProbeRequest(
            seconds=4, width=320, height=180, quality="draft", workers=6
        )
        started = await debug_video.start_probe(body, request, PRINCIPAL)
        assert started.state == "building"
        done = await _finish(started.id)
        assert done.state == "done"
        assert sidecar.params[0]["workers"] == "6" and done.workers == 6
        assert (done.size_bytes, done.source_bytes) == (70_004, 90_004)
        assert done.timings == {"starting": 0.4, "capture": 0.6}
        assert done.free_before_gb == 21.0 and done.min_free_gb == 21.0
        assert done.realtime_factor is not None and done.render_s is not None
        with tarfile.open(fileobj=io.BytesIO(sidecar.projects[0])) as tar:
            assert "index.html" in tar.getnames() and "assets/track.wav" in tar.getnames()
        video = await debug_video.probe_video(started.id, request, PRINCIPAL)
        body_bytes = b"".join([c async for c in video.body_iterator])  # type: ignore[misc]
        assert body_bytes.startswith(b"ftyp")

    asyncio.run(go())


def test_a_failed_render_reads_as_failed_with_the_reason() -> None:
    request = _request(_client(_Sidecar(polls=1, end="failed")))

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180)
        probe = await _finish((await debug_video.start_probe(body, request, PRINCIPAL)).id)
        assert (probe.state, probe.error) == ("failed", "boom")
        with pytest.raises(HTTPException) as caught:
            await debug_video.probe_video(probe.id, request, PRINCIPAL)
        assert caught.value.status_code == 409

    asyncio.run(go())


def test_a_page_that_reaches_for_the_internet_fails_the_probe() -> None:
    sidecar = _Sidecar()
    request = _request(_client(sidecar))
    page = '<img src="https://evil.example/x.png">'

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180, html=page)
        probe = await _finish((await debug_video.start_probe(body, request, PRINCIPAL)).id)
        assert probe.state == "failed" and "internet" in (probe.error or "")
        assert sidecar.projects == []
        with pytest.raises(HTTPException) as caught:
            await debug_video.lint_page(debug_video.PageRequest(html=page), request, PRINCIPAL)
        assert caught.value.status_code == 400

    asyncio.run(go())


def test_one_probe_at_a_time_and_unknown_ids_are_404() -> None:
    request = _request(_client(_Sidecar(polls=50)))

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180)
        first = await debug_video.start_probe(body, request, PRINCIPAL)
        with pytest.raises(HTTPException) as caught:
            await debug_video.start_probe(body, request, PRINCIPAL)
        assert caught.value.status_code == 409
        await _finish(first.id)
        with pytest.raises(HTTPException) as missing:
            await debug_video.probe_status("nope", PRINCIPAL)
        assert missing.value.status_code == 404

    asyncio.run(go())


def test_stop_ends_a_running_probe_and_its_render() -> None:
    sidecar = _Sidecar(polls=10_000)
    request = _request(_client(sidecar))

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180)
        started = await debug_video.start_probe(body, request, PRINCIPAL)
        for _ in range(200):
            if (await debug_video.probe_status(started.id, PRINCIPAL)).state == "running":
                break
            await asyncio.sleep(0.01)
        assert await debug_video.stop_render(request, PRINCIPAL) == {"stopped": "j1"}
        probe = await _finish(started.id)
        assert (probe.state, probe.error) == ("failed", "stopped")
        assert sidecar.deleted == 1
        assert await debug_video.stop_render(request, PRINCIPAL) == {"stopped": None}

    asyncio.run(go())


def test_a_stop_during_the_upload_deletes_the_job_it_started() -> None:
    sidecar = _Sidecar(polls=10_000)
    client = _client(sidecar)
    request = _request(client)
    real_start = client.start

    async def start_then_stop(*args: Any, **kwargs: Any) -> Any:
        job = await real_start(*args, **kwargs)
        await debug_video.stop_render(request, PRINCIPAL)
        return job

    client.start = start_then_stop  # type: ignore[method-assign]

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180)
        probe = await _finish((await debug_video.start_probe(body, request, PRINCIPAL)).id)
        assert (probe.state, probe.error) == ("failed", "stopped")
        assert sidecar.deleted >= 1

    asyncio.run(go())


def test_the_sidecar_refusing_a_job_fails_the_probe() -> None:
    request = _request(_client(_Sidecar(busy=True)))

    async def go() -> None:
        body = debug_video.ProbeRequest(seconds=2, width=320, height=180)
        probe = await _finish((await debug_video.start_probe(body, request, PRINCIPAL)).id)
        assert probe.state == "failed" and "already running" in (probe.error or "")

    asyncio.run(go())


def test_status_lint_and_snapshots_pass_through() -> None:
    request = _request(_client(_Sidecar()))

    async def go() -> None:
        status = await debug_video.video_status(request, PRINCIPAL)
        assert status["configured"] is True and status["ok"] is True
        page = debug_video.PageRequest(seconds=2, width=320, height=180, at=[0.5, 1.5])
        assert (await debug_video.lint_page(page, request, PRINCIPAL))["ok"] is True
        shots = await debug_video.snapshot_page(page, request, PRINCIPAL)
        assert [s["t"] for s in shots["stills"]] == [0.5, 1.5]  # type: ignore[index]

    asyncio.run(go())


def test_an_unconfigured_renderer_is_a_409_and_a_down_one_is_reported() -> None:
    with pytest.raises(HTTPException) as caught:
        asyncio.run(debug_video.video_status(_request(VideoRenderClient("")), PRINCIPAL))
    assert caught.value.status_code == 409

    def down(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    dead = VideoRenderClient("http://videorender:8000", transport=httpx.MockTransport(down))
    status = asyncio.run(debug_video.video_status(_request(dead), PRINCIPAL))
    assert status["ok"] is False


def test_probe_requests_are_bounded() -> None:
    with pytest.raises(ValueError):
        debug_video.ProbeRequest(seconds=0)
    with pytest.raises(ValueError):
        debug_video.ProbeRequest(width=8000)
    assert json.loads(debug_video.ProbeRequest().model_dump_json())["seconds"] == 30.0


def test_a_probe_building_or_running_may_hold_the_sidecar() -> None:
    """The render service's orphan sweep leaves the sidecar's busy job alone while one does."""
    debug_video._PROBES.clear()
    assert debug_video.probe_running() is False
    probe = debug_video.ProbeJob(id="p", state="building", seconds=1, width=2, height=2, fps=1)
    debug_video._PROBES["p"] = probe
    assert debug_video.probe_running() is True
    probe.state = "done"
    assert debug_video.probe_running() is False
    debug_video._PROBES.clear()
