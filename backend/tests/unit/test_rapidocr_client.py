"""RapidOcrClient: POST image bytes to the pinned sidecar, parse the transcription, and map
every failure to OcrServiceError. HTTP is faked via MockTransport — no live network, like
the SearxngClient tests (docs/plans/RAPIDOCR_PLAN.md)."""

import httpx
import pytest

from jbrain.vision import OcrResult, OcrServiceError, RapidOcrClient, rapidocr
from jbrain.vision.rapidocr import DepthUnavailable, depth_map


def _client(handler) -> RapidOcrClient:  # type: ignore[no-untyped-def]
    return RapidOcrClient("http://rapidocr:8000", transport=httpx.MockTransport(handler))


async def test_ocr_posts_bytes_and_parses_result() -> None:
    seen: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(
            200,
            json={
                "text": "hello\nworld",
                "mean_score": 0.91,
                "lines": [{"text": "hello", "box": [], "score": 0.9}],
            },
        )

    result = await _client(handle).ocr(b"\x89PNGdata", media_type="image/png")
    assert isinstance(result, OcrResult)
    assert result.text == "hello\nworld"
    assert result.mean_score == pytest.approx(0.91)
    assert len(result.lines) == 1
    assert str(seen["url"]).endswith("/ocr")
    assert seen["body"] == b"\x89PNGdata"


async def test_ocr_empty_transcription() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "", "mean_score": 0.0, "lines": []})

    result = await _client(handle).ocr(b"img")
    assert result.text == "" and result.lines == ()


async def test_ocr_non_2xx_raises() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with pytest.raises(OcrServiceError):
        await _client(handle).ocr(b"img")


async def test_ocr_unreachable_raises() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope")

    with pytest.raises(OcrServiceError):
        await _client(handle).ocr(b"img")


async def test_ocr_malformed_body_raises() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=["not", "a", "dict"])

    with pytest.raises(OcrServiceError):
        await _client(handle).ocr(b"img")


async def test_ocr_unconfigured_raises() -> None:
    with pytest.raises(OcrServiceError):
        await RapidOcrClient("").ocr(b"img")


async def test_ocr_empty_input_raises() -> None:
    with pytest.raises(OcrServiceError):
        await RapidOcrClient("http://rapidocr:8000").ocr(b"")


async def test_depth_map_posts_once_per_picture_and_checks_it_got_a_png(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rapidocr, "_DEPTH_CACHE", rapidocr.OrderedDict())
    monkeypatch.setattr(rapidocr, "_DEPTH_CACHE_MAX", 2)
    calls: list[bytes] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url).endswith("/depth")
        calls.append(request.content)
        return httpx.Response(200, content=b"\x89PNG" + request.content)

    client = _client(handle)
    assert await depth_map(client, b"a") == b"\x89PNGa"
    assert await depth_map(client, b"a") == b"\x89PNGa"
    await depth_map(client, b"b")
    await depth_map(client, b"c")
    # "a" was the least recently used of three with room for two, so it is asked again.
    await depth_map(client, b"a")
    assert calls == [b"a", b"b", b"c", b"a"]


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(400, json={"error": "no model"}), httpx.Response(200, content=b"{}")],
)
async def test_depth_map_failures_are_depth_unavailable(answer: httpx.Response) -> None:
    with pytest.raises(DepthUnavailable):
        await depth_map(_client(lambda _: answer), b"img-" + answer.content)


async def test_depth_map_unconfigured_or_unreachable() -> None:
    with pytest.raises(DepthUnavailable, match="not configured"):
        await depth_map(RapidOcrClient(""), b"img-x")

    def down(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("nope")

    with pytest.raises(DepthUnavailable):
        await depth_map(_client(down), b"img-y")
    with pytest.raises(DepthUnavailable, match="non-empty"):
        await depth_map(_client(down), b"")
