"""check_ai_text end to end over fakes: the sidecar's pure text helpers and route guards
(loaded by path, no model), AiDetectClient.detect_text over a mock transport, and the
tool's source resolution. RLS is modeled by membership, as in the ocr tool's tests."""

import importlib.util
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from jbrain.agent.aidetecttools import build_aidetect_handlers
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.db.session import SessionContext
from jbrain.llm.admission import KIND_SIDECAR
from jbrain.vision import AiDetectClient, AiDetectError, AiDetectResult, ModelScore
from jbrain.vision.aidetect import TEXT_PEAK_GB

SESSION = "11111111-1111-1111-1111-111111111111"
ATT = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
CTX = ToolContext(
    session=SessionContext(principal_kind="owner"), scopes=(), agent_session_id=SESSION
)
_SERVER = Path(__file__).resolve().parents[3] / "deploy" / "aidetect" / "server.py"


def _load_server():
    spec = importlib.util.spec_from_file_location("aidetect_server", _SERVER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


server = _load_server()


# --- sidecar helpers -------------------------------------------------------------------


def test_text_windows_cuts_and_caps() -> None:
    windows, truncated = server.text_windows(list(range(10)), window=4)
    assert windows == [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9]] and not truncated
    many, cut = server.text_windows(list(range(4 * 9)), window=4)
    assert len(many) == server._MAX_WINDOWS and cut


def test_pool_windows_weights_by_tokens() -> None:
    assert server.pool_windows([(1.0, 3), (0.0, 1)]) == pytest.approx(0.75)
    assert server.pool_windows([]) == 0.0


@pytest.mark.parametrize(
    ("p", "words", "verdict"),
    [
        (0.99, 300, "likely_ai"),
        (0.943, 300, "likely_ai"),
        (0.9, 300, "uncertain"),
        (0.5, 300, "uncertain"),
        (0.1, 300, "likely_not_ai"),
        (0.99, 49, "uncertain"),
        (0.01, 10, "uncertain"),
    ],
)
def test_text_verdict_bands(p: float, words: int, verdict: str) -> None:
    assert server.text_verdict(p, words) == verdict


def _fake_score(probability: float, *, truncated: bool = False):
    def loader() -> object:
        return object()

    def run(_model: object, _text: str) -> dict:
        return {
            "name": "desklib",
            "probability": probability,
            "flagged": probability >= server._FLAG_AT,
            "windows": 8 if truncated else 1,
            "truncated": truncated,
        }

    return ("desklib", 1, loader, run)


@pytest.fixture(autouse=True)
def _roomy(monkeypatch: pytest.MonkeyPatch) -> None:
    # The memory gate reads this machine's /proc; the route tests are about the text path.
    monkeypatch.setattr(server, "admit", lambda name, need, fraction: None)


def test_detect_text_route(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(server.app)
    monkeypatch.setattr(server, "_TEXT_DETECTOR", _fake_score(0.99, truncated=True))
    body = client.post("/detect/text", json={"text": "word " * 400}).json()
    assert body["verdict"] == "likely_ai" and body["words"] == 400
    assert body["models"] == [{"name": "desklib", "probability": 0.99, "flagged": True}]
    assert any("first 8 passages" in c for c in body["caveats"])

    short = client.post("/detect/text", json={"text": "too short to judge"}).json()
    assert short["verdict"] == "uncertain" and "short (4 words)" in short["caveats"][0]
    # A high score on a short text is not shown as flagged beside an uncertain verdict.
    assert short["models"][0]["flagged"] is False


def test_detect_text_route_refuses_bad_input(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(server.app)
    assert client.post("/detect/text", content=b"not json").status_code == 400
    assert client.post("/detect/text", json={"text": "   "}).status_code == 400
    assert client.post("/detect/text", json=["text"]).status_code == 400
    big = "a" * (server._MAX_TEXT_CHARS + 1)
    assert client.post("/detect/text", json={"text": big}).status_code == 413

    def broken() -> object:
        raise RuntimeError("weights missing")

    monkeypatch.setattr(server, "_TEXT_DETECTOR", ("desklib", 1, broken, lambda m, t: {}))
    assert client.post("/detect/text", json={"text": "word " * 60}).status_code == 503

    def bad_checkpoint() -> object:
        raise ValueError("size mismatch for classifier.weight")

    # A ValueError from inside the model is the detector failing, not a bad input.
    monkeypatch.setattr(server, "_TEXT_DETECTOR", ("desklib", 1, bad_checkpoint, lambda m, t: {}))
    assert client.post("/detect/text", json={"text": "word " * 60}).status_code == 503


def test_a_failed_load_still_frees_the_heap(monkeypatch: pytest.MonkeyPatch) -> None:
    freed: list[bool] = []
    monkeypatch.setattr(server, "_release_heap", lambda: freed.append(True))

    def broken() -> object:
        raise RuntimeError("corrupt checkpoint")

    with pytest.raises(RuntimeError):
        server._score_once("desklib", 1, 0.15, broken, lambda m, t: {}, "text")
    assert freed == [True]


def test_detect_text_route_reports_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[float] = []

    def short(name: str, need: int, fraction: float) -> None:
        seen.append(fraction)
        raise server.NotEnoughMemory(name, need, 1 << 30, 2 << 30)

    monkeypatch.setattr(server, "admit", short)
    monkeypatch.setattr(server, "_TEXT_DETECTOR", _fake_score(0.99))
    resp = TestClient(server.app).post(
        "/detect/text", json={"text": "word " * 60}, headers={"X-Free-Ram-Fraction": "0.2"}
    )
    assert resp.status_code == 503 and resp.json()["reason"] == "memory"
    assert resp.json()["need_bytes"] == 1 and seen == [0.2]


async def test_detect_text_route_refuses_while_busy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "_TEXT_DETECTOR", _fake_score(0.99))
    await server._SERIAL.acquire()
    try:
        resp = TestClient(server.app).post("/detect/text", json={"text": "word " * 60})
    finally:
        server._SERIAL.release()
    assert resp.status_code == 503 and resp.json()["reason"] == "busy"


# --- client ----------------------------------------------------------------------------

_OK = {
    "verdict": "uncertain",
    "models": [{"name": "desklib", "probability": 0.8, "flagged": False}],
    "caveats": [],
    "words": 120,
    "windows": 1,
}


def _client(handler) -> AiDetectClient:
    return AiDetectClient("http://aidetect:8000", transport=httpx.MockTransport(handler))


async def test_client_detect_text_posts_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_OK)

    result = await _client(handler).detect_text("some writing")
    assert seen[0].url.path == "/detect/text"
    assert seen[0].headers["x-free-ram-fraction"]
    assert json.loads(seen[0].content) == {"text": "some writing"}
    assert result.verdict == "uncertain" and result.models[0].name == "desklib"


async def test_client_detect_text_short_on_memory() -> None:
    body = {"error": "x", "reason": "memory", "available_bytes": 3 * 1024**3}
    with pytest.raises(AiDetectError) as exc:
        await _client(lambda r: httpx.Response(503, json=body)).detect_text("some writing")
    assert "short on memory" in exc.value.user_message and "3.0 GB" in exc.value.user_message
    assert not exc.value.refused


@pytest.mark.parametrize(("status", "refused"), [(400, True), (413, True), (503, False)])
async def test_client_detect_text_errors(status: int, refused: bool) -> None:
    client = _client(lambda r: httpx.Response(status, json={"error": "x"}))
    with pytest.raises(AiDetectError) as exc:
        await client.detect_text("some writing")
    assert exc.value.refused is refused


async def test_client_detect_text_unreachable_malformed_and_unconfigured() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(AiDetectError):
        await _client(down).detect_text("x")
    with pytest.raises(AiDetectError, match="malformed"):
        await _client(lambda r: httpx.Response(200, json={"verdict": "nope"})).detect_text("x")
    with pytest.raises(AiDetectError, match="not configured"):
        await AiDetectClient("").detect_text("x")
    with pytest.raises(AiDetectError) as empty:
        await _client(lambda r: httpx.Response(200, json=_OK)).detect_text("  ")
    assert empty.value.refused


# --- tool ------------------------------------------------------------------------------


class FakeBlobs:
    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}

    async def get(self, sha256: str) -> bytes:
        try:
            return self.data[sha256]
        except KeyError as exc:
            raise FileNotFoundError(sha256) from exc


class FakeAttachments:
    def __init__(self) -> None:
        self.rows: dict[str, AttachmentInfo] = {}

    def add(self, attachment_id: str, *, media_type: str, sha: str) -> None:
        self.rows[attachment_id] = AttachmentInfo(
            id=attachment_id,
            filename="essay",
            media_type=media_type,
            size_bytes=10,
            sha256=sha,
            domain_code="general",
        )

    async def session_read_context(
        self, ctx: SessionContext, agent_session_id: str
    ) -> SessionContext | None:
        return ctx if agent_session_id == SESSION else None

    async def get(self, ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)


class FakeDetect:
    def __init__(self, verdict: str = "likely_ai", error: AiDetectError | None = None) -> None:
        self.texts: list[str] = []
        self.verdict = verdict
        self.error = error

    async def detect_text(self, text: str) -> AiDetectResult:
        self.texts.append(text)
        if self.error:
            raise self.error
        return AiDetectResult(
            verdict=self.verdict,  # type: ignore[arg-type]
            models=(ModelScore(name="desklib", probability=0.97, flagged=True),),
            caveats=("A caveat from the sidecar.",),
        )


def _tool(detect: FakeDetect, blobs: FakeBlobs | None = None, atts: FakeAttachments | None = None):
    handlers = build_aidetect_handlers(
        detect,  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        blobs or FakeBlobs(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        atts or FakeAttachments(),  # type: ignore[arg-type]
    )
    return handlers["check_ai_text"]


async def test_tool_checks_pasted_text() -> None:
    detect = FakeDetect()
    out = await _tool(detect)({"text": "An essay."}, CTX)
    assert isinstance(out, ToolOutput) and out.result_brief == "likely AI"
    assert "Likely AI-written" in str(out) and "Desklib: 97% likely AI (flagged)" in str(out)
    assert "A caveat from the sidecar." in str(out) and "evidence, not proof" in str(out)
    assert detect.texts == ["An essay."]


@pytest.mark.parametrize("args", [{}, {"text": "  "}, {"text": "x", "source_attachment_id": ATT}])
async def test_tool_needs_exactly_one_source(args: dict) -> None:
    assert "exactly one" in await _tool(FakeDetect())(args, CTX)


async def test_tool_reads_a_text_attachment() -> None:
    blobs, atts, detect = FakeBlobs(), FakeAttachments(), FakeDetect("likely_not_ai")
    blobs.data["s"] = b"Written by hand."
    atts.add(ATT, media_type="text/markdown", sha="s")
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert detect.texts == ["Written by hand."]
    assert isinstance(out, ToolOutput) and "Likely human-written" in str(out)


async def test_tool_reads_a_pdf_text_layer() -> None:
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "page one words")
    doc.new_page().insert_text((72, 72), "page two words")
    blobs, atts, detect = FakeBlobs(), FakeAttachments(), FakeDetect()
    blobs.data["p"] = doc.tobytes()
    atts.add(ATT, media_type="application/pdf", sha="p")
    await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert "page one words" in detect.texts[0] and "page two words" in detect.texts[0]


async def test_tool_scanned_or_corrupt_pdf_has_no_text() -> None:
    blobs, atts, detect = FakeBlobs(), FakeAttachments(), FakeDetect()
    blobs.data["p"] = b"%PDF-1.4 not really"
    atts.add(ATT, media_type="application/pdf", sha="p")
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert "no text to check" in out and detect.texts == []


async def test_tool_refuses_another_chats_file() -> None:
    blobs, atts, detect = FakeBlobs(), FakeAttachments(), FakeDetect()
    blobs.data["s"] = b"Another chat's essay."
    atts.add(ATT, media_type="text/plain", sha="s")
    atts.rows[ATT] = replace(atts.rows[ATT], session_id="22222222-2222-2222-2222-222222222222")
    out = await _tool(detect, blobs, atts)({"source_attachment_id": ATT}, CTX)
    assert "No attached" in out and detect.texts == []


async def test_tool_misses_are_clean() -> None:
    blobs, atts = FakeBlobs(), FakeAttachments()
    atts.add(ATT, media_type="image/png", sha="i")
    tool = _tool(FakeDetect(), blobs, atts)
    # An image, a bad id, an unknown id, a foreign session, and a vanished blob all miss.
    assert (
        await tool({"source_attachment_id": ATT}, CTX)
        == "No attached text file or PDF with that id is in this chat."
    )
    assert "No attached" in await tool({"source_attachment_id": "not-a-uuid"}, CTX)
    other = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
    assert "No attached" in await tool({"source_attachment_id": other}, CTX)
    foreign = ToolContext(session=CTX.session, scopes=(), agent_session_id=other)
    assert "No attached" in await tool({"source_attachment_id": ATT}, foreign)
    no_session = ToolContext(session=CTX.session, scopes=())
    assert "No attached" in await tool({"source_attachment_id": ATT}, no_session)
    atts.add(ATT, media_type="text/plain", sha="gone")
    assert "No attached" in await tool({"source_attachment_id": ATT}, CTX)


async def test_tool_reports_the_sidecar_error() -> None:
    err = AiDetectError("down", user_message="The on-box AI detector isn't available right now.")
    out = await _tool(FakeDetect(error=err))({"text": "An essay."}, CTX)
    assert out == "The on-box AI detector isn't available right now."


async def test_tool_caps_what_it_sends() -> None:
    detect = FakeDetect()
    await _tool(detect)({"text": "a" * 100_000}, CTX)
    assert len(detect.texts[0]) == 60_000


async def test_client_detect_text_holds_a_text_sized_ledger_row() -> None:
    charged: list[tuple[str, float, str]] = []
    discharged: list[str | None] = []

    class Ledger:
        async def charge(
            self, served_model: str, *, host_gb: float, device_gb: float, kind: str = ""
        ) -> object:
            charged.append((served_model, host_gb, kind))
            return SimpleNamespace(
                decision=SimpleNamespace(admitted=True, reason=""), instance_id="row-1"
            )

        async def discharge(self, instance_id: str | None) -> None:
            discharged.append(instance_id)

    client = AiDetectClient(
        "http://aidetect:8000",
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=_OK)),
        ledger=Ledger(),
    )
    await client.detect_text("some writing")
    assert charged == [("aidetect", TEXT_PEAK_GB, KIND_SIDECAR)]
    assert discharged == ["row-1"]
