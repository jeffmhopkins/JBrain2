"""AiDetectClient: POST image bytes to the pinned aidetect sidecar, parse its shared result
shape, and map every failure to AiDetectError, telling a refused input from an unavailable
service. HTTP is faked with MockTransport, so no network."""

import httpx
import pytest

from jbrain.vision import AiDetectClient, AiDetectError, AiDetectResult, ModelScore

_OK = {
    "verdict": "likely_ai",
    "models": [
        {"name": "smaug", "probability": 0.97, "flagged": True},
        {"name": "gpttrace", "probability": 0.81, "flagged": True},
    ],
    "caveats": ["small"],
    "width": 10,
    "height": 10,
}


def _client(handler) -> AiDetectClient:  # type: ignore[no-untyped-def]
    return AiDetectClient("http://aidetect:8000/", transport=httpx.MockTransport(handler))


async def test_posts_the_bytes_and_parses_the_shared_shape() -> None:
    seen: dict[str, object] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = request.content
        seen["type"] = request.headers["content-type"]
        return httpx.Response(200, json=_OK)

    result = await _client(handle).detect_image(b"\x89PNG", "image/png")
    assert result == AiDetectResult(
        verdict="likely_ai",
        models=(ModelScore("smaug", 0.97, True), ModelScore("gpttrace", 0.81, True)),
        caveats=("small",),
    )
    assert seen == {
        "url": "http://aidetect:8000/detect/image",
        "body": b"\x89PNG",
        "type": "image/png",
    }


async def test_a_probability_outside_zero_one_is_clamped() -> None:
    body = {**_OK, "models": [{"name": "smaug", "probability": 1.5, "flagged": True}]}
    result = await _client(lambda _: httpx.Response(200, json=body)).detect_image(b"x")
    assert result.models[0].probability == 1.0


@pytest.mark.parametrize(
    ("status", "says"),
    [(400, "couldn't be read as an image"), (413, "too large")],
)
async def test_a_refused_image_is_refused_not_unavailable(status: int, says: str) -> None:
    client = _client(lambda _: httpx.Response(status, json={"error": "x"}))
    with pytest.raises(AiDetectError) as caught:
        await client.detect_image(b"x")
    assert caught.value.refused
    assert says in caught.value.user_message


async def test_a_server_error_reads_as_unavailable() -> None:
    client = _client(lambda _: httpx.Response(503, json={"error": "no detector could run"}))
    with pytest.raises(AiDetectError) as caught:
        await client.detect_image(b"x")
    assert not caught.value.refused
    assert "isn't available" in caught.value.user_message


async def test_an_unreachable_sidecar_reads_as_unavailable() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(AiDetectError) as caught:
        await _client(handle).detect_image(b"x")
    assert not caught.value.refused


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"verdict": "probably", "models": _OK["models"]},
        {"verdict": "likely_ai", "models": []},
        {"verdict": "likely_ai", "models": [{"name": "smaug"}]},
        {**_OK, "caveats": "not a list"},
    ],
)
async def test_a_malformed_answer_is_an_error_not_a_guess(body: object) -> None:
    with pytest.raises(AiDetectError):
        await _client(lambda _: httpx.Response(200, json=body)).detect_image(b"x")


async def test_unconfigured_and_empty_input_never_reach_the_network() -> None:
    def handle(_: httpx.Request) -> httpx.Response:
        raise AssertionError("no request expected")

    with pytest.raises(AiDetectError):
        await AiDetectClient("", transport=httpx.MockTransport(handle)).detect_image(b"x")
    with pytest.raises(AiDetectError) as caught:
        await _client(handle).detect_image(b"")
    assert caught.value.refused
    assert not AiDetectClient("").configured


async def test_sends_the_live_free_ram_floor_else_the_default() -> None:
    sent: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request.headers["x-free-ram-fraction"])
        return httpx.Response(200, json=_OK)

    async def live() -> float | None:
        return 0.25

    async def unset() -> float | None:
        return None

    async def broken() -> float | None:
        raise RuntimeError("db down")

    for loader in (live, unset, broken):
        client = AiDetectClient(
            "http://aidetect:8000",
            transport=httpx.MockTransport(handle),
            default_fraction=0.15,
            fraction_loader=loader,
        )
        await client.detect_image(b"x")
    assert sent == ["0.25", "0.15", "0.15"]


async def test_a_memory_refusal_says_the_box_is_short_on_memory() -> None:
    body = {"error": "not enough free memory", "reason": "memory", "available_bytes": 16 * 2**30}
    client = _client(lambda _: httpx.Response(503, json=body))
    with pytest.raises(AiDetectError) as caught:
        await client.detect_image(b"x")
    assert not caught.value.refused
    assert "short on memory" in caught.value.user_message
    assert "16.0 GB free" in caught.value.user_message
