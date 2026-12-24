"""jbrain.external_calls: which calls count as outside ones, what a row keeps (and never keeps),
and that the httpx hook sees async, sync, failed and pinned-transport calls."""

import asyncio
import threading
from collections.abc import AsyncIterator
from typing import Any, cast

import httpx
import pytest

from jbrain import external_calls
from jbrain.config import Settings
from jbrain.web.netguard import PinnedTransport


@pytest.fixture
async def wired(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[dict[str, Any]]]:
    # A writer that never flushes, so the rows stay where the test can read them.
    monkeypatch.setattr(external_calls, "_FLUSH_AFTER_SECONDS", 3600.0)
    # An app started by an earlier test in this process left its own writer wired.
    external_calls.reset()
    external_calls.configure(cast(Any, object()), source="api")
    yield external_calls._pending  # noqa: SLF001 - the buffer is what the hook fills
    external_calls.reset()


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


@pytest.mark.parametrize(
    ("host", "service"),
    [
        ("api.tavily.com", "tavily"),
        ("API.Search.Brave.com.", "brave"),
        ("geocoding-api.open-meteo.com", "open-meteo"),
        ("b.basemaps.cartocdn.com", "map-tiles"),
        ("feeds.npr.org", "feeds.npr.org"),
        ("searxng", None),
        ("host.docker.internal", None),
        ("jbrain.local", None),
        ("localhost", None),
        ("192.168.1.20", None),
        ("10.0.0.5", None),
        ("::1", None),
        ("8.8.8.8", "8.8.8.8"),
    ],
)
def test_which_hosts_are_outside_services(host: str, service: str | None) -> None:
    assert external_calls.service_for(host) == service


@pytest.mark.parametrize(
    ("path", "service", "shape"),
    [
        ("/search", "tavily", "/search"),
        ("/res/v1/web/search", "brave", "/res/v1/web/search"),
        ("/v1/forecast", "open-meteo", "/v1/forecast"),
        ("/dark_all/12/1130/1700.png", "map-tiles", "/dark_all/…"),
        ("/gmail/v1/users/me/messages/18c2f9a1b2", "gmail", "/gmail/v1/users/me/messages/…"),
        # A name, a repo, a place or a slug never survives, lowercase or not.
        ("/page/Jeff_Hopkins", "grokipedia", "/page/…"),
        ("/page/john_smith", "grokipedia", "/page/…"),
        ("/repos/torvalds/linux/issues/12", "github", "/…"),
        ("/gridpoints/TBW/56,98", "nws", "/gridpoints/…"),
        ("/api/v1/agents/dave/follow", "moltbook", "/api/v1/agents/…"),
        ("/Secret_Word", "feeds.npr.org", "/*"),
        ("/", "tavily", "/"),
    ],
)
def test_a_path_keeps_only_its_shape(path: str, service: str, shape: str) -> None:
    assert external_calls.path_shape(path, service) == shape


def test_every_configured_outside_api_has_a_name() -> None:
    # A new integration's default URL in config gets a stable service name here, so the
    # owner's "how often do we use X" reads X, not a hostname that changes with a shard.
    hosts = {
        httpx.URL(value).host
        for name, value in Settings().model_dump().items()
        if name.endswith("_url") and isinstance(value, str) and value.startswith("https://")
    }
    unnamed = {h for h in hosts if external_calls.service_for(h) == h}
    assert unnamed == set()


async def test_an_async_call_is_recorded_without_its_query(
    wired: list[dict[str, Any]],
) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        await client.post(
            "https://api.tavily.com/search?api_key=SECRET&q=private",
            json={"query": "private search"},
            headers={"Authorization": "Bearer SECRET"},
        )
    [row] = wired
    assert row["service"] == "tavily"
    assert row["host"] == "api.tavily.com"
    assert (row["method"], row["path"], row["status"], row["ok"]) == ("POST", "/search", 200, True)
    assert row["source"] == "api"
    assert "SECRET" not in repr(row) and "private" not in repr(row)


async def test_internal_calls_are_not_recorded(wired: list[dict[str, Any]]) -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        await client.get("http://searxng:8080/search")
        await client.get("http://host.docker.internal:19180/status")
    assert wired == []


async def test_a_failure_keeps_the_error_class_not_its_message(
    wired: list[dict[str, Any]],
) -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"could not reach {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(boom)) as client:
        with pytest.raises(httpx.ConnectError):
            await client.get("https://api.weather.gov/points/27.1,-80.2?key=SECRET")
    [row] = wired
    assert (row["service"], row["status"], row["ok"], row["error"]) == (
        "nws",
        None,
        False,
        "ConnectError",
    )
    assert row["path"] == "/points/…"
    assert "SECRET" not in repr(row)


async def test_an_error_status_is_recorded_as_not_ok(wired: list[dict[str, Any]]) -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(432))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.post("https://api.tavily.com/extract")
    assert [(r["status"], r["ok"]) for r in wired] == [(432, False)]


class _FakePinned(PinnedTransport):
    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        return httpx.Response(200)


async def test_a_page_read_for_the_owner_is_not_recorded_but_a_known_api_is(
    wired: list[dict[str, Any]],
) -> None:
    async with httpx.AsyncClient(transport=_FakePinned()) as client:
        await client.get("https://some-blog.example.org/a-post")
        await client.get("https://some-blog.example.org./a-post")  # a trailing dot too
        await client.get("https://github.com/someone/their-repo")  # a known site, still reading
        await client.get("https://www.moltbook.com/u/some_agent")  # a page, not the API
    async with httpx.AsyncClient(transport=external_calls.mark_api(_FakePinned())) as client:
        await client.get("https://www.moltbook.com/api/v1/posts")  # the Moltbook client's own
    assert [(r["service"], r["path"]) for r in wired] == [("moltbook", "/api/v1/posts")]


async def test_a_transport_marked_untracked_is_not_recorded(
    wired: list[dict[str, Any]],
) -> None:
    transport = external_calls.mark_untracked(httpx.MockTransport(_ok))
    async with httpx.AsyncClient(transport=transport) as client:
        await client.get("https://some-blog.example.org/a-post")
        await client.get("https://api.github.com/repos/x/y")
    assert wired == []


def test_the_coder_fetcher_is_untracked() -> None:
    from jbrain.coder.web_tools import egress_transport

    assert external_calls._untracked(egress_transport())  # noqa: SLF001


async def test_close_waits_for_a_write_under_way(monkeypatch: pytest.MonkeyPatch) -> None:
    written: list[int] = []
    started = asyncio.Event()

    async def slow_flush() -> None:
        with external_calls._lock:  # noqa: SLF001
            n = len(external_calls._pending)  # noqa: SLF001
            external_calls._pending.clear()  # noqa: SLF001
        if n:
            started.set()
            await asyncio.sleep(0.05)
        written.append(n)

    external_calls.reset()
    monkeypatch.setattr(external_calls, "_FLUSH_AFTER_SECONDS", 0.01)
    monkeypatch.setattr(external_calls, "flush", slow_flush)
    external_calls.configure(cast(Any, object()), source="api")
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        await client.get("https://api.tavily.com/search")
    await started.wait()  # the batch has left the buffer and is being written
    await external_calls.close()
    assert sum(written) == 1  # not cancelled half-way
    assert external_calls._maker is None  # noqa: SLF001


async def test_rows_that_arrive_during_a_write_are_written_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    written: list[int] = []
    gate = asyncio.Event()

    async def slow_flush() -> None:
        with external_calls._lock:  # noqa: SLF001
            n = len(external_calls._pending)  # noqa: SLF001
            external_calls._pending.clear()  # noqa: SLF001
        written.append(n)
        gate.set()
        await asyncio.sleep(0.05)

    external_calls.reset()
    monkeypatch.setattr(external_calls, "_FLUSH_AFTER_SECONDS", 0.01)
    monkeypatch.setattr(external_calls, "flush", slow_flush)
    external_calls.configure(cast(Any, object()), source="api")
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
            await client.get("https://api.tavily.com/search")
            await gate.wait()  # the first write is under way
            await client.get("https://api.tavily.com/search")
        for _ in range(100):
            if sum(written) == 2:
                break
            await asyncio.sleep(0.01)
        assert sum(written) == 2
    finally:
        external_calls.reset()


async def test_a_sync_call_from_a_thread_reaches_the_writer(
    wired: list[dict[str, Any]],
) -> None:
    def call() -> None:
        with httpx.Client(transport=httpx.MockTransport(_ok)) as client:
            client.get("https://api.github.com/repos/x/y")

    thread = threading.Thread(target=call)
    thread.start()
    await asyncio.to_thread(thread.join)
    await asyncio.sleep(0)  # the row is handed to this loop with call_soon_threadsafe
    assert [(r["service"], r["path"]) for r in wired] == [("github", "/…")]


async def test_nothing_is_recorded_before_the_writer_is_wired() -> None:
    external_calls.reset()
    external_calls.install()
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        await client.get("https://api.tavily.com/search")
    assert external_calls._pending == []  # noqa: SLF001


async def test_the_buffer_is_bounded(
    wired: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(external_calls, "_MAX_PENDING", 2)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok)) as client:
        for _ in range(4):
            await client.get("https://api.tavily.com/search")
    assert len(wired) == 2
    assert external_calls._dropped == 2  # noqa: SLF001
