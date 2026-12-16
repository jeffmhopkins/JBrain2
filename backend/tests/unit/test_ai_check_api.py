"""`POST /api/ai-check/image`: the viewer's check forwards the posted bytes to the aidetect
client and answers its verdict with the same summary jerv reads; an oversized, empty or
unreadable image is the caller's 4xx, an absent or failing sidecar a 503."""

from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import ai_check
from jbrain.vision import AiDetectClient, AiDetectError, AiDetectResult, ModelScore

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


class FakeDetect(AiDetectClient):
    def __init__(self, result: AiDetectResult | AiDetectError) -> None:
        super().__init__("http://aidetect:8000")
        self.result = result
        self.seen: list[tuple[bytes, str]] = []

    async def detect_image(self, data: bytes, media_type: str = "") -> AiDetectResult:
        self.seen.append((data, media_type))
        if isinstance(self.result, AiDetectError):
            raise self.result
        return self.result


class _Request:
    def __init__(self, client: object, body: bytes, headers: dict[str, str]) -> None:
        self.app = SimpleNamespace(state=SimpleNamespace(aidetect=client))
        self._body = body
        self.headers = headers

    async def stream(self):  # type: ignore[no-untyped-def]
        # Two chunks and no Content-Length: what a chunked upload looks like to the route.
        half = len(self._body) // 2
        for chunk in (self._body[:half], self._body[half:]):
            if chunk:
                yield chunk


RESULT = AiDetectResult("likely_ai", (ModelScore("smaug", 0.97, True),), ("small",))


async def test_forwards_the_bytes_and_returns_the_verdict() -> None:
    client = FakeDetect(RESULT)
    req = _Request(client, b"png", {"content-type": "image/png"})
    out = await ai_check.check_image(OWNER, req)  # type: ignore[arg-type]
    assert client.seen == [(b"png", "image/png")]
    assert out.verdict == "likely_ai"
    assert [m.model_dump() for m in out.models] == [
        {"name": "smaug", "probability": 0.97, "flagged": True}
    ]
    assert out.caveats == ["small"]
    assert out.summary.startswith("Likely AI-generated")


@pytest.mark.parametrize(
    ("client", "body", "headers", "status"),
    [
        (None, b"png", {}, 503),
        (AiDetectClient(""), b"png", {}, 503),
        ("fake", b"", {}, 400),
        ("fake", b"png", {"content-length": str(ai_check.MAX_IMAGE_BYTES + 1)}, 413),
        ("fake", b"x" * (ai_check.MAX_IMAGE_BYTES + 1), {}, 413),
    ],
)
async def test_refusals(client: object, body: bytes, headers: dict[str, str], status: int) -> None:
    fake = FakeDetect(RESULT)
    req = _Request(fake if client == "fake" else client, body, headers)
    with pytest.raises(HTTPException) as caught:
        await ai_check.check_image(OWNER, req)  # type: ignore[arg-type]
    assert caught.value.status_code == status
    assert fake.seen == []


@pytest.mark.parametrize(
    ("refused", "given", "status"), [(True, 400, 400), (True, 413, 413), (False, 400, 503)]
)
async def test_a_sidecar_error_maps_by_whose_fault(refused: bool, given: int, status: int) -> None:
    error = AiDetectError("x", user_message="said plainly", refused=refused, status=given)
    req = _Request(FakeDetect(error), b"png", {})
    with pytest.raises(HTTPException) as caught:
        await ai_check.check_image(OWNER, req)  # type: ignore[arg-type]
    assert caught.value.status_code == status
    assert caught.value.detail == "said plainly"
