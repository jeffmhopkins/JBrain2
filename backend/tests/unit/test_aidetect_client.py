"""AiDetectClient: POST image bytes to the pinned aidetect sidecar, parse its shared result
shape, and map every failure to AiDetectError, telling a refused input from an unavailable
service. HTTP is faked with MockTransport, so no network."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from jbrain.llm.admission import KIND_SIDECAR
from jbrain.llm.gpu_guard import GpuBudgetError
from jbrain.vision import AiDetectClient, AiDetectError, AiDetectResult, ModelScore
from jbrain.vision.aidetect import PEAK_GB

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
    assert caught.value.status == status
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


class _Ledger:
    """A fake reservation ledger: records the charge, admits or refuses as told."""

    def __init__(self, *, admit: bool = True, busy: bool = False) -> None:
        self.admit, self.busy = admit, busy
        self.charged: list[tuple[str, float, str]] = []
        self.discharged: list[str | None] = []

    async def charge(self, served_model: str, *, host_gb: float, device_gb: float, kind: str = ""):  # type: ignore[no-untyped-def]
        if self.busy:
            raise GpuBudgetError("lock timeout")
        self.charged.append((served_model, host_gb, kind))
        return SimpleNamespace(
            decision=SimpleNamespace(admitted=self.admit, reason="no room"),
            instance_id="row-1",
        )

    async def discharge(self, instance_id: str | None) -> None:
        self.discharged.append(instance_id)


def _ledgered(handler, ledger: _Ledger) -> AiDetectClient:  # type: ignore[no-untyped-def]
    return AiDetectClient(
        "http://aidetect:8000", transport=httpx.MockTransport(handler), ledger=ledger
    )


async def test_a_check_holds_a_ledger_row_for_its_whole_life() -> None:
    ledger = _Ledger()
    held: list[list[str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        held.append(list(ledger.discharged))
        return httpx.Response(200, json=_OK)

    await _ledgered(handle, ledger).detect_image(b"img", "image/png")
    assert ledger.charged == [("aidetect", PEAK_GB, KIND_SIDECAR)]
    assert held == [[]], "the row must still be held while the sidecar scores"
    assert ledger.discharged == ["row-1"]


async def test_the_row_is_released_when_the_sidecar_fails() -> None:
    ledger = _Ledger()
    with pytest.raises(AiDetectError):
        await _ledgered(lambda r: httpx.Response(500), ledger).detect_image(b"img")
    assert ledger.discharged == ["row-1"]


async def test_a_ledger_refusal_never_reaches_the_sidecar() -> None:
    ledger = _Ledger(admit=False)
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=_OK)

    with pytest.raises(AiDetectError) as err:
        await _ledgered(handle, ledger).detect_image(b"img")
    assert calls == []
    assert "short on memory" in err.value.user_message
    assert ledger.discharged == ["row-1"], "a shadow ledger's refused row is dropped too"


async def test_a_busy_box_lock_reads_as_busy() -> None:
    with pytest.raises(AiDetectError) as err:
        await _ledgered(lambda r: httpx.Response(200, json=_OK), _Ledger(busy=True)).detect_image(
            b"img"
        )
    assert "busy" in err.value.user_message


async def test_a_busy_sidecar_says_so() -> None:
    client = _client(lambda r: httpx.Response(503, json={"reason": "busy"}))
    with pytest.raises(AiDetectError) as err:
        await client.detect_image(b"img")
    assert "busy with another check" in err.value.user_message


async def test_a_ledger_outage_reads_as_unavailable() -> None:
    class Down(_Ledger):
        async def charge(self, served_model: str, **_: object):  # type: ignore[override,no-untyped-def]
            raise OSError("db down")

    with pytest.raises(AiDetectError):
        await _ledgered(lambda r: httpx.Response(200, json=_OK), Down()).detect_image(b"img")


async def test_a_failed_discharge_never_loses_the_answer() -> None:
    class Sticky(_Ledger):
        async def discharge(self, instance_id: str | None) -> None:
            raise OSError("db down")

    result = await _ledgered(lambda r: httpx.Response(200, json=_OK), Sticky()).detect_image(b"img")
    assert result.verdict == "likely_ai"


async def test_checks_from_this_process_hold_one_row_at_a_time() -> None:
    ledger = _Ledger()
    live: list[int] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        live.append(len(ledger.charged) - len(ledger.discharged))
        await asyncio.sleep(0.01)
        return httpx.Response(200, json=_OK)

    client = _ledgered(handle, ledger)
    await asyncio.gather(*(client.detect_image(b"img") for _ in range(3)))
    assert live == [1, 1, 1]
