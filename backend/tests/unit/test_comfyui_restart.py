"""`SupervisorComfyUi`: ComfyUI's container memory read off the supervisor's `/metrics` and its
GPU pool off ComfyUI, and its restart through `/restart`, waited out until ComfyUI answers.
httpx's mock transport stands in for both the supervisor and ComfyUI."""

import json

import httpx

from jbrain.image_gen.comfyui_restart import SupervisorComfyUi
from jbrain.image_gen.gateway import ComfyUiGatewayClient

_TOKEN = "sup-token"


async def _no_wait(_: float) -> None:
    return None


def _comfyui(answers: list[bool], pool_bytes: float | None = None) -> ComfyUiGatewayClient:
    """A ComfyUI that answers `/system_stats` per `answers` in turn, then as the last."""
    device: dict[str, float] = {"vram_total": 1, "vram_free": 1}
    if pool_bytes is not None:
        device["torch_vram_total"] = pool_bytes

    def handle(_: httpx.Request) -> httpx.Response:
        up = answers.pop(0) if len(answers) > 1 else answers[0]
        if not up:
            return httpx.Response(502)
        return httpx.Response(200, json={"devices": [device]})

    return ComfyUiGatewayClient("http://comfyui:8188", transport=httpx.MockTransport(handle))


def _supervisor(handle: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url="http://supervisor:9000",
        transport=httpx.MockTransport(handle),  # type: ignore[arg-type]
    )


def _metrics(containers: list[dict]) -> object:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/metrics"
        assert request.headers["Authorization"] == f"Bearer {_TOKEN}"
        return httpx.Response(200, json={"containers": containers})

    return handle


async def test_held_reads_comfyuis_container_from_the_metrics() -> None:
    client = _supervisor(
        _metrics(
            [{"service": "gufo", "mem_bytes": 4e9}, {"service": "comfyui", "mem_bytes": 8.8e9}]
        )
    )
    proc = SupervisorComfyUi(lambda: client, _TOKEN, _comfyui([True]))
    assert await proc.held_gb() == 8.8


async def test_held_reads_what_comfyui_kept_in_gpu_memory() -> None:
    """The container's figure leaves GPU memory out, so weights a free left there show only in
    ComfyUI's own pool."""
    client = _supervisor(_metrics([{"service": "comfyui", "mem_bytes": 1.5e9}]))
    kept = _comfyui([True], pool_bytes=8 * 1024**3)
    assert await SupervisorComfyUi(lambda: client, _TOKEN, kept).held_gb() == 8.0
    empty = _comfyui([True], pool_bytes=0)
    assert await SupervisorComfyUi(lambda: client, _TOKEN, empty).held_gb() == 1.5
    unreadable = _supervisor(_metrics([{"service": "comfyui", "mem_bytes": "lots"}]))
    assert await SupervisorComfyUi(lambda: unreadable, _TOKEN, kept).held_gb() == 8.0
    down = _comfyui([False])
    assert await SupervisorComfyUi(lambda: client, _TOKEN, down).held_gb() == 1.5


async def test_held_is_unknown_without_a_comfyui_container_or_a_supervisor() -> None:
    """A stopped ComfyUI has no row, and the restart must never start one."""
    client = _supervisor(_metrics([{"service": "gufo", "mem_bytes": 4e9}]))
    assert await SupervisorComfyUi(lambda: client, _TOKEN, _comfyui([True])).held_gb() is None
    assert await SupervisorComfyUi(lambda: None, _TOKEN, _comfyui([True])).held_gb() is None
    assert await SupervisorComfyUi(lambda: client, "", _comfyui([True])).held_gb() is None
    broken = _supervisor(_metrics([{"service": "comfyui", "mem_bytes": "lots"}]))
    assert await SupervisorComfyUi(lambda: broken, _TOKEN, _comfyui([True])).held_gb() is None


async def test_held_is_unknown_when_the_supervisor_fails() -> None:
    client = _supervisor(lambda _: httpx.Response(500))
    assert await SupervisorComfyUi(lambda: client, _TOKEN, _comfyui([True])).held_gb() is None


async def test_restart_asks_the_supervisor_and_waits_for_comfyui_to_answer() -> None:
    posted: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/restart"
        assert request.headers["Authorization"] == f"Bearer {_TOKEN}"
        posted.append(json.loads(request.content))
        return httpx.Response(202, json={"restarting": ["comfyui"]})

    comfyui = _comfyui([False, False, True])
    proc = SupervisorComfyUi(lambda: _supervisor(handle), _TOKEN, comfyui, sleep=_no_wait)
    assert await proc.restart() is True
    assert posted == [{"service": "comfyui", "only_if_running": True}]


async def test_a_refused_restart_is_reported_not_raised() -> None:
    proc = SupervisorComfyUi(
        lambda: _supervisor(lambda _: httpx.Response(409)), _TOKEN, _comfyui([True])
    )
    assert await proc.restart() is False
    assert await SupervisorComfyUi(lambda: None, _TOKEN, _comfyui([True])).restart() is False


async def test_a_comfyui_that_never_comes_back_gives_up_at_the_timeout() -> None:
    proc = SupervisorComfyUi(
        lambda: _supervisor(lambda _: httpx.Response(202, json={})),
        _TOKEN,
        _comfyui([False]),
        ready_timeout_s=0.05,
        ready_poll_s=0.01,
    )
    assert await proc.restart() is False


async def test_an_unanswered_restart_is_still_waited_out() -> None:
    """A timed-out POST can be a restart still under way: the render waits for ComfyUI."""

    def handle(_: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow stop")

    comfyui = _comfyui([False, True])
    proc = SupervisorComfyUi(lambda: _supervisor(handle), _TOKEN, comfyui, sleep=_no_wait)
    assert await proc.restart() is True


async def test_a_restart_never_sent_is_not_waited_out() -> None:
    """Supervisor unreachable: nothing restarted, so the old ComfyUI answering proves nothing."""

    def handle(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("supervisor down")

    proc = SupervisorComfyUi(lambda: _supervisor(handle), _TOKEN, _comfyui([True]))
    assert await proc.restart() is False
