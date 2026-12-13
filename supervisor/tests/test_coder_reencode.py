"""The screenshot re-encode (coder_reencode.py, CODER_SESSIONS_PLAN C6b).

Three layers: the job against a fake docker boundary that runs the real decoder script
in-process, the docker boundary against a fake client, and the route. What is pinned:
the container shape is fixed (gVisor, no network, no capabilities, the slice, the caps),
the PNG reaches it only as a file in a tar, the container is always removed, and what
comes back is a PNG built here from pixels of exactly the promised size.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import struct
import tarfile
import threading
import zlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from docker.errors import APIError, ImageNotFound
from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.coder_reencode import (
    CODER_DESKTOP_IMAGE,
    IN_NAME,
    MAX_PNG_BYTES,
    OUT_CAP,
    REENCODE_ENTRYPOINT,
    REENCODE_LABEL,
    CoderReencoder,
    ReencodeBusyError,
    ReencodeDockerOps,
    ReencodeRefusedError,
    ReencodeRun,
    ReencodeUnavailableError,
    encode_png,
    parse_output,
    png_header,
)
from supervisor.config import Settings
from supervisor.gateway import CODER_SLICE
from tests.conftest import AUTH, TOKEN, FakeGateway

_DECODER = (
    Path(__file__).resolve().parents[2]
    / "deploy"
    / "coder"
    / "desktop"
    / "png_decode.py"
)
_spec = importlib.util.spec_from_file_location("png_decode_for_reencode", _DECODER)
assert _spec is not None and _spec.loader is not None
png_decode: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(png_decode)


def _rgb(width: int, height: int) -> bytes:
    return bytes((i * 37) & 0xFF for i in range(width * height * 3))


def _decoded(png: bytes) -> ReencodeRun:
    """What the real decoder prints for `png`, as the container would."""
    try:
        width, height, rgb = png_decode.decode(png)
    except png_decode.BadImage as exc:
        return ReencodeRun(2, b"", False, f"refused: {exc}\n")
    out = f"{width} {height}\n".encode() + base64.b64encode(rgb) + b"\n"
    return ReencodeRun(0, out, False, "")


class FakeBoundary:
    def __init__(self, run: ReencodeRun | None = None) -> None:
        self.fixed = run
        self.seen: list[bytes] = []
        self.removed = 0
        self.gate: threading.Event | None = None

    def run(self, png: bytes, timeout_s: float) -> ReencodeRun:
        self.seen.append(png)
        if self.gate is not None:
            self.gate.wait(5)
        return self.fixed if self.fixed is not None else _decoded(png)

    def remove_leftovers(self) -> int:
        self.removed += 1
        return 1


# --- the job --------------------------------------------------------------------------


def test_a_screenshot_comes_back_as_our_own_png() -> None:
    source = encode_png(3, 2, _rgb(3, 2))
    out = CoderReencoder(FakeBoundary()).reencode(source)
    assert png_decode.decode(out) == (3, 2, _rgb(3, 2))


def test_an_rgba_source_comes_back_rgb() -> None:
    rgba = bytes(range(16))
    raw = b"\x00" + rgba[:8] + b"\x00" + rgba[8:]
    header = struct.pack(">IIBBBBB", 2, 2, 8, 6, 0, 0, 0)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body))
            + kind
            + body
            + struct.pack(">I", zlib.crc32(kind + body))
        )

    source = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    out = CoderReencoder(FakeBoundary()).reencode(source)
    w, h, rgb = png_decode.decode(out)
    assert out[25] == 2 and (w, h) == (2, 2) and len(rgb) == 12


_IHDR = b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"


@pytest.mark.parametrize(
    "data,reason",
    [
        (b"x" * (MAX_PNG_BYTES + 1), "over"),
        (b"GIF89a" + b"\x00" * 40, "not a PNG"),
        (encode_png(1, 1, b"abc")[:20], "not a PNG"),
        (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
            + struct.pack(">II", 4000, 10)
            + b"x" * 9,
            "over 1920x1200",
        ),
        (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
            + struct.pack(">II", 0, 10)
            + b"x" * 9,
            "over",
        ),
    ],
)
def test_the_header_is_checked_before_any_container(data: bytes, reason: str) -> None:
    boundary = FakeBoundary()
    with pytest.raises(ReencodeRefusedError, match=reason):
        CoderReencoder(boundary).reencode(data)
    assert boundary.seen == []


def test_the_decoders_refusal_is_passed_on() -> None:
    # A valid header over a stream the decoder will not inflate.
    good = encode_png(2, 2, _rgb(2, 2))
    broken = good[:41] + b"\x00" * 4 + good[45:]
    with pytest.raises(ReencodeRefusedError, match="CRC"):
        CoderReencoder(FakeBoundary()).reencode(broken)


@pytest.mark.parametrize(
    "run,reason",
    [
        (ReencodeRun(None, b"", False, ""), "past its time"),
        (ReencodeRun(137, b"", False, ""), "exited 137"),
        (ReencodeRun(0, b"2 2\n" + b"A" * 16, True, ""), "too much"),
    ],
)
def test_a_failed_run_is_refused(run: ReencodeRun, reason: str) -> None:
    with pytest.raises(ReencodeRefusedError, match=reason):
        CoderReencoder(FakeBoundary(run)).reencode(encode_png(2, 2, _rgb(2, 2)))


@pytest.mark.parametrize(
    "stdout,reason",
    [
        (b"3 2\nAAAA", "wrong size"),
        (b"two two\nAAAA", "wrong size"),
        (b"2 2\n!!!!", "not base64"),
        (b"2 2\nAAAA", "wrong length"),
    ],
)
def test_the_decoders_answer_must_be_exact(stdout: bytes, reason: str) -> None:
    with pytest.raises(ReencodeRefusedError, match=reason):
        parse_output(stdout, 2, 2)


def test_slots_bound_concurrency() -> None:
    boundary = FakeBoundary()
    boundary.gate = threading.Event()
    job = CoderReencoder(boundary, slots=1, wait_s=0.05)
    png = encode_png(1, 1, b"abc")
    worker = threading.Thread(target=job.reencode, args=(png,))
    worker.start()
    while not boundary.seen:
        pass
    with pytest.raises(ReencodeBusyError):
        job.reencode(png)
    boundary.gate.set()
    worker.join()
    # The slot is given back after a run, refused or not.
    assert job.reencode(png).startswith(b"\x89PNG")


def test_cleanup_goes_to_the_boundary() -> None:
    boundary = FakeBoundary()
    assert CoderReencoder(boundary).cleanup_leftovers() == 1


# --- the docker boundary --------------------------------------------------------------


class FakeContainer:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.archives: list[tuple[str, bytes]] = []
        self.started = False
        self.killed = False
        self.removed = False

    def put_archive(self, path: str, data: bytes) -> bool:
        if self.client.fail == "put":
            raise APIError("read-only")
        self.archives.append((path, data))
        return True

    def start(self) -> None:
        self.started = True

    def wait(self, timeout: float) -> dict[str, Any]:
        if self.client.fail == "wait":
            raise TimeoutError
        return {"StatusCode": 0}

    def kill(self) -> None:
        self.killed = True

    def logs(
        self, stdout: bool, stderr: bool, stream: bool, follow: bool
    ) -> Iterator[bytes]:
        return iter([self.client.stdout] if stdout else [b"oops"])

    def remove(self, force: bool) -> None:
        self.removed = True
        if self.client.fail == "remove":
            raise APIError("gone")


class FakeContainers:
    def __init__(self, client: FakeClient) -> None:
        self.client = client
        self.made: list[FakeContainer] = []
        self.kwargs: dict[str, Any] = {}
        self.stale: list[FakeContainer] = []

    def create(self, image: str, **kwargs: Any) -> FakeContainer:
        if self.client.fail == "image":
            raise ImageNotFound("no")
        if self.client.fail == "create":
            raise APIError("runsc missing")
        self.kwargs = {"image": image, **kwargs}
        made = FakeContainer(self.client)
        self.made.append(made)
        return made

    def list(self, all: bool, filters: dict[str, str]) -> list[FakeContainer]:
        assert all and filters == {"label": REENCODE_LABEL}
        return self.stale


class FakeClient:
    def __init__(self) -> None:
        self.fail = ""
        self.stdout = b"1 1\nYWJj\n"
        self.containers = FakeContainers(self)


def test_the_container_shape_is_fixed() -> None:
    client = FakeClient()
    run = ReencodeDockerOps(client).run(b"png-bytes", 30)  # type: ignore[arg-type]
    assert run == ReencodeRun(0, b"1 1\nYWJj\n", False, "oops")
    kw = client.containers.kwargs
    assert kw["image"] == CODER_DESKTOP_IMAGE
    assert kw["entrypoint"] == [REENCODE_ENTRYPOINT]
    assert kw["command"] == [f"/tmp/{IN_NAME}"]
    assert kw["runtime"] == "runsc" and kw["network_mode"] == "none"
    assert kw["cap_drop"] == ["ALL"] and kw["security_opt"] == ["no-new-privileges"]
    assert kw["cgroup_parent"] == CODER_SLICE and kw["user"] == "coder"
    assert kw["mem_limit"] == kw["memswap_limit"] == "512m"
    assert kw["labels"] == {REENCODE_LABEL: "1"}
    made = client.containers.made[0]
    assert made.started and made.removed
    path, data = made.archives[0]
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        member = tar.getmember(IN_NAME)
        extracted = tar.extractfile(member)
        assert extracted is not None and extracted.read() == b"png-bytes"
    assert path == "/tmp" and member.mode == 0o444


def test_a_hung_decoder_is_killed_and_removed() -> None:
    client = FakeClient()
    client.fail = "wait"
    run = ReencodeDockerOps(client).run(b"x", 30)  # type: ignore[arg-type]
    made = client.containers.made[0]
    assert run.exit_code is None and made.killed and made.removed


def test_output_past_the_cap_is_marked() -> None:
    client = FakeClient()
    client.stdout = b"A" * (OUT_CAP + 1)
    run = ReencodeDockerOps(client).run(b"x", 30)  # type: ignore[arg-type]
    assert run.truncated and len(run.stdout) == OUT_CAP


@pytest.mark.parametrize(
    "fail,reason", [("image", "not built"), ("create", "APIError"), ("put", "start")]
)
def test_docker_failures_are_unavailable(fail: str, reason: str) -> None:
    client = FakeClient()
    client.fail = fail
    with pytest.raises(ReencodeUnavailableError, match=reason):
        ReencodeDockerOps(client).run(b"x", 30)  # type: ignore[arg-type]
    assert all(c.removed for c in client.containers.made)


def test_a_failed_remove_is_swallowed() -> None:
    client = FakeClient()
    client.fail = "remove"
    assert ReencodeDockerOps(client).run(b"x", 30).exit_code == 0  # type: ignore[arg-type]


def test_leftovers_are_removed_by_label() -> None:
    client = FakeClient()
    ok, bad = FakeContainer(client), FakeContainer(client)
    client.containers.stale = [ok, bad]

    def boom(force: bool) -> None:
        raise APIError("busy")

    bad.remove = boom  # type: ignore[method-assign]
    assert ReencodeDockerOps(client).remove_leftovers() == 1  # type: ignore[arg-type]
    assert ok.removed


def test_png_header_reads_fixed_offsets() -> None:
    assert png_header(encode_png(7, 5, _rgb(7, 5))) == (7, 5)


Routed = tuple[TestClient, FakeBoundary]


# --- the route ------------------------------------------------------------------------


@pytest.fixture
def reencode_client(gateway: FakeGateway) -> Iterator[Routed]:
    boundary = FakeBoundary()
    app = create_app(
        Settings(supervisor_token=TOKEN),
        gateway,
        watch_api=False,
        reencoder=CoderReencoder(boundary),
    )
    with TestClient(app) as client:
        yield client, boundary


def test_route_needs_the_token(
    reencode_client: Routed,
) -> None:
    client, boundary = reencode_client
    assert client.post("/coder/reencode", content=b"x").status_code == 401
    assert boundary.removed == 1  # swept at start


def test_route_answers_a_png(reencode_client: Routed) -> None:
    client, _ = reencode_client
    resp = client.post(
        "/coder/reencode", headers=AUTH, content=encode_png(2, 2, _rgb(2, 2))
    )
    assert resp.status_code == 200 and resp.headers["content-type"] == "image/png"
    assert png_decode.decode(resp.content) == (2, 2, _rgb(2, 2))


def test_route_statuses(reencode_client: Routed) -> None:
    client, boundary = reencode_client
    big = client.post(
        "/coder/reencode", headers=AUTH, content=b"x" * (MAX_PNG_BYTES + 1)
    )
    assert big.status_code == 413
    bad = client.post("/coder/reencode", headers=AUTH, content=b"nope")
    assert bad.status_code == 422 and "not a PNG" in bad.json()["detail"]
    boundary.fixed = ReencodeRun(0, b"", False, "")

    def unavailable(png: bytes, timeout_s: float) -> ReencodeRun:
        raise ReencodeUnavailableError("not built")

    boundary.run = unavailable  # type: ignore[method-assign]
    down = client.post(
        "/coder/reencode", headers=AUTH, content=encode_png(1, 1, b"abc")
    )
    assert down.status_code == 503 and down.json()["detail"] == "not built"


def test_route_503_without_a_reencoder(gateway: FakeGateway) -> None:
    app = create_app(Settings(supervisor_token=TOKEN), gateway, watch_api=False)
    with TestClient(app) as client:
        resp = client.post("/coder/reencode", headers=AUTH, content=b"x")
    assert resp.status_code == 503
