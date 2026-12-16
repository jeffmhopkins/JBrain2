"""The aidetect sidecar's own code, loaded by path (deploy/aidetect/server.py): the verdict
rule, the image decode and crop geometry the model cards specify, the routes' refusals, and
the residency rule that only ever one detector is loaded. torch and onnxruntime are not
backend dependencies, so the real loaders are swapped for fakes; the scoring geometry and
everything around the models is the real code. Plus the compose service's fence."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from PIL import Image

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_SERVER = _DEPLOY / "aidetect" / "server.py"


@pytest.fixture
def server() -> Any:
    spec = importlib.util.spec_from_file_location("aidetect_server_under_test", _SERVER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _jpeg(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def _flag(flagged: bool) -> dict[str, Any]:
    return {"name": "m", "probability": 0.9 if flagged else 0.1, "flagged": flagged}


def test_the_verdict_needs_both_detectors_to_agree(server: Any) -> None:
    assert server.combine([_flag(True), _flag(True)]) == "likely_ai"
    assert server.combine([_flag(False), _flag(False)]) == "likely_not_ai"
    assert server.combine([_flag(True), _flag(False)]) == "uncertain"
    assert server.combine([]) == "uncertain"


def test_decode_refuses_what_is_not_an_image(server: Any) -> None:
    with pytest.raises(ValueError):
        server.decode(b"not an image")
    img = server.decode(_jpeg(40, 30))
    assert img.mode == "RGB" and img.size == (40, 30)


def test_decode_refuses_a_bomb_and_a_format_it_does_not_parse(server: Any) -> None:
    # Between the cap and twice it, Pillow only warns; the sidecar refuses there too.
    server.Image.MAX_IMAGE_PIXELS = 1_000
    with pytest.raises(ValueError):
        server.decode(_jpeg(40, 30))
    server.Image.MAX_IMAGE_PIXELS = server._MAX_PIXELS
    buf = io.BytesIO()
    Image.new("RGB", (8, 8)).save(buf, format="ICO")
    with pytest.raises(ValueError):
        server.decode(buf.getvalue())


def test_a_chunked_upload_past_the_cap_is_refused(server: Any) -> None:
    server._MAX_BYTES = 10
    client = TestClient(server.app)

    def chunks() -> Any:
        yield b"x" * 8
        yield b"x" * 8

    assert client.post("/detect/image", content=chunks()).status_code == 413


def test_smaug_views_are_three_528_crops_along_the_long_side(server: Any) -> None:
    views = server.smaug_views(Image.new("RGB", (4032, 3024)))
    assert [v.size for v in views] == [(528, 528)] * 3
    # A small image is upscaled to the crop size first, never scored at a smaller size.
    assert [v.size for v in server.smaug_views(Image.new("RGB", (100, 300)))] == [(528, 528)] * 3


def test_gpttrace_views_are_a_centre_crop_and_the_squashed_frame(server: Any) -> None:
    views = server.gpttrace_views(Image.new("RGB", (1600, 900)), 448)
    assert [v.size for v in views] == [(448, 448), (448, 448)]


def _fake_detectors(server: Any, log: list[str], *, fail: str = "") -> None:
    resident: set[str] = set()

    def loader(name: str) -> Any:
        def load() -> Any:
            # The residency rule: nothing else may be loaded when a model loads.
            assert not resident, f"{name} loaded while {resident} was resident"
            resident.add(name)
            log.append(f"load {name}")
            if name == fail:
                resident.discard(name)
                raise RuntimeError("weights missing")
            return name

        return load

    def scorer(name: str, flagged: bool) -> Any:
        def run(model: Any, img: Image.Image) -> dict[str, Any]:
            log.append(f"score {name} {img.size[0]}x{img.size[1]}")
            return {"name": name, "probability": 0.9 if flagged else 0.1, "flagged": flagged}

        return run

    real_release = server._release_heap

    def release() -> None:
        resident.clear()
        log.append("free")
        real_release()

    server._release_heap = release
    # Plenty of room unless a test says otherwise.
    server.meminfo = lambda: (100 * server._GIB, 60 * server._GIB)
    server.cgroup_headroom = lambda: None
    server._DETECTORS = (
        ("smaug", 3 * server._GIB, loader("smaug"), scorer("smaug", True)),
        ("gpttrace", 2 * server._GIB, loader("gpttrace"), scorer("gpttrace", False)),
    )


async def test_one_model_at_a_time_and_freed_after_each(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    result = await server.detect_image(_jpeg(800, 600))
    assert log == [
        "load smaug",
        "score smaug 800x600",
        "free",
        "load gpttrace",
        "score gpttrace 800x600",
        "free",
    ]
    assert result["verdict"] == "uncertain"
    assert [m["name"] for m in result["models"]] == ["smaug", "gpttrace"]
    assert result["caveats"] == []


async def test_concurrent_checks_never_overlap(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    # The fake loader asserts nothing is resident, so an overlap would fail here.
    await asyncio.gather(*(server.detect_image(_jpeg(300, 300)) for _ in range(3)))
    assert log.count("free") == 6


async def test_one_failing_detector_leaves_the_other_answer(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log, fail="smaug")
    result = await server.detect_image(_jpeg(64, 64))
    assert [m["name"] for m in result["models"]] == ["gpttrace"]
    assert result["verdict"] == "likely_not_ai"
    assert any("smaug detector failed" in c for c in result["caveats"])
    assert any("small (64x64)" in c for c in result["caveats"])


def test_routes(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    client = TestClient(server.app)
    assert client.get("/healthz").json() == {"status": "ok"}
    assert log == [], "a health probe must never load a model"
    assert client.post("/detect/image", content=b"").status_code == 400
    assert client.post("/detect/image", content=b"junk").status_code == 400
    too_big = b"x" * (server._MAX_BYTES + 1)
    assert client.post("/detect/image", content=too_big).status_code == 413
    ok = client.post("/detect/image", content=_jpeg(400, 300))
    assert ok.status_code == 200
    assert ok.json()["width"] == 400


def test_no_detector_running_is_a_503(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log, fail="smaug")
    server._DETECTORS = server._DETECTORS[:1]
    client = TestClient(server.app)
    assert client.post("/detect/image", content=_jpeg(400, 300)).status_code == 503


async def test_a_model_that_would_cut_into_the_floor_is_never_loaded(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    # 100 GB box, 17.5 GB free, 15% floor (15 GB): GPTTrace's 2 GB fits, Smaug's 3 GB doesn't.
    server.meminfo = lambda: (100 * server._GIB, int(17.5 * server._GIB))
    result = await server.detect_image(_jpeg(400, 300), 0.15)
    assert "load smaug" not in log
    assert [m["name"] for m in result["models"]] == ["gpttrace"]
    assert any("smaug detector was skipped" in c and "17.5 GB free" in c for c in result["caveats"])


async def test_the_container_limit_is_checked_too(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    server.cgroup_headroom = lambda: int(2.5 * server._GIB)
    result = await server.detect_image(_jpeg(400, 300))
    assert [m["name"] for m in result["models"]] == ["gpttrace"]


def test_no_room_for_any_model_is_a_memory_503(server: Any) -> None:
    log: list[str] = []
    _fake_detectors(server, log)
    server.meminfo = lambda: (100 * server._GIB, 16 * server._GIB)
    client = TestClient(server.app)
    resp = client.post(
        "/detect/image", content=_jpeg(400, 300), headers={"X-Free-Ram-Fraction": "0.15"}
    )
    assert resp.status_code == 503
    body = resp.json()
    assert body["reason"] == "memory"
    assert body["available_bytes"] == 16 * server._GIB
    assert body["floor_bytes"] == 15 * server._GIB
    assert log == [], "nothing may load when nothing fits"


def test_the_floor_header_is_clamped_and_defaulted(server: Any) -> None:
    seen: list[float] = []

    async def fake(data: bytes, fraction: float) -> dict[str, Any]:
        seen.append(fraction)
        return {"verdict": "uncertain", "models": [], "caveats": [], "width": 1, "height": 1}

    server.detect_image = fake
    client = TestClient(server.app)
    for header in ("0.25", "0.9", "0", "nan", "garbage"):
        client.post("/detect/image", content=b"x", headers={"X-Free-Ram-Fraction": header})
    client.post("/detect/image", content=b"x")
    assert seen == [0.25, 0.5, 0.05, 0.15, 0.15, 0.15]


def test_cgroup_headroom_counts_anon_not_page_cache(server: Any, tmp_path: Path) -> None:
    (tmp_path / "memory.max").write_text(str(5 * server._GIB))
    (tmp_path / "memory.stat").write_text(f"anon {server._GIB}\nfile {3 * server._GIB}\n")
    server._CGROUP = str(tmp_path)
    assert server.cgroup_headroom() == 4 * server._GIB
    (tmp_path / "memory.max").write_text("max")
    assert server.cgroup_headroom() is None


def test_meminfo_reads_total_and_available(server: Any) -> None:
    total, available = server.meminfo()
    assert total > 0 and 0 <= available <= total


def test_compose_fences_the_sidecar() -> None:
    compose = yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())
    svc = compose["services"]["aidetect"]
    assert svc["networks"] == ["aidetect"]
    assert compose["networks"]["aidetect"] == {"internal": True}
    members = [
        name
        for name, other in compose["services"].items()
        if "aidetect" in (other.get("networks") or [])
    ]
    assert sorted(members) == ["aidetect", "api"], "only the api may reach the detectors"
    assert "ports" not in svc
    assert svc["read_only"] is True
    assert svc["cap_drop"] == ["ALL"]
    assert svc["mem_limit"].endswith("5g}")
    assert "profiles" not in svc, "stock stack: Ops -> Update must bring it up"
    api_env = compose["services"]["api"].get("environment", {})
    assert "JBRAIN_AIDETECT_URL" not in api_env or "aidetect" in str(api_env)


def test_the_image_pins_every_weight_by_checksum() -> None:
    dockerfile = (_DEPLOY / "Dockerfile.aidetect").read_text()
    adds = [line for line in dockerfile.splitlines() if line.startswith("ADD ")]
    assert adds and all("--checksum=sha256:" in line for line in adds)
    bases = [line for line in dockerfile.splitlines() if line.startswith("ARG ")]
    assert bases and all(re.search(r"/resolve/[0-9a-f]{40}$", line) for line in bases), (
        "weights must come from a pinned revision, never a branch"
    )
    assert "HF_HUB_OFFLINE=1" in dockerfile


async def test_a_check_arriving_mid_check_is_refused_busy_not_queued(server: Any) -> None:
    _fake_detectors(server, [])
    client = TestClient(server.app)
    await server._SERIAL.acquire()
    try:
        busy = client.post("/detect/image", content=_jpeg(400, 300))
    finally:
        server._SERIAL.release()
    assert busy.status_code == 503 and busy.json()["reason"] == "busy"
