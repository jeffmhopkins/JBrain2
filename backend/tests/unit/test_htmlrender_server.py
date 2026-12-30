"""The htmlrender sidecar's page-level network lock, exercised on its real server code.

The sidecar's network is `internal: true`; inside it, every request a model-authored page
makes is aborted by a route on the browser CONTEXT, so a popup the page opens is covered
too, and the popup itself is closed. That route never sees a WebSocket (N5 in
SECURITY_REVIEW_FIXES_PLAN.md), so the page also carries `connect-src 'none'` and the
sockets are routed and closed. Playwright is not a backend dependency, so the module is
loaded with a stand-in for it and driven against a fake browser.
"""

from __future__ import annotations

import importlib.util
import struct
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

_SERVER = Path(__file__).resolve().parents[3] / "deploy" / "htmlrender" / "server.py"


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = types.ModuleType("playwright.async_api")
    fake.Browser = object  # type: ignore[attr-defined]
    fake.async_playwright = lambda: None  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake)
    spec = importlib.util.spec_from_file_location("htmlrender_server_under_test", _SERVER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Page:
    def __init__(self) -> None:
        self.content = ""
        self.closed = False

    async def set_content(self, html: str, **_: Any) -> None:
        self.content = html

    async def screenshot(self, **_: Any) -> bytes:
        return b"\x89PNG\r\n\x1a\n" + struct.pack(">I4sII", 13, b"IHDR", 10, 20) + b"\0" * 8

    async def close(self) -> None:
        self.closed = True


class _ClosedPage(_Page):
    """A popup that arrives after the context closed: its own close raises."""

    async def close(self) -> None:
        raise RuntimeError("Target page, context or browser has been closed")


class _Context:
    """Records what the server wires on the context, and fires its `page` listeners the way
    Playwright does: for the render's own page as it is created, and for any popup."""

    def __init__(self, page: _Page) -> None:
        self.page = page
        self.routes: list[Any] = []
        self.socket_routes: list[tuple[Any, Any]] = []
        self.page_listeners: list[Any] = []
        self.wired_before_page = False

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def route_web_socket(self, pattern: Any, handler: Any) -> None:
        self.socket_routes.append((pattern, handler))

    def on(self, event: str, handler: Any) -> None:
        assert event == "page"
        self.page_listeners.append(handler)

    async def new_page(self) -> _Page:
        self.wired_before_page = bool(self.routes and self.socket_routes)
        for listener in self.page_listeners:
            await listener(self.page)
        return self.page

    async def open_popup(self, popup: _Page | None = None) -> _Page:
        popup = popup or _Page()
        for listener in self.page_listeners:
            await listener(popup)
        return popup

    async def close(self) -> None:
        return None


class _Browser:
    def __init__(self, page: _Page) -> None:
        self.page = page
        self.connected = True
        self.context_kwargs: dict[str, Any] = {}

    def is_connected(self) -> bool:
        return self.connected

    async def new_context(self, **kwargs: Any) -> _Context:
        self.context_kwargs = kwargs
        self.context = _Context(self.page)
        return self.context


class _Socket:
    closed = False

    async def close(self) -> None:
        self.closed = True


def test_the_page_forbids_every_connection_before_the_callers_markup(server: Any) -> None:
    body = server.RenderRequest(html="<script>new WebSocket('ws://api:8000/x')</script>", width=10)
    doc = server._document(body)
    csp = '<meta http-equiv="Content-Security-Policy" content="connect-src \'none\'">'
    assert csp in doc
    # In the head, ahead of the fragment: a meta CSP in the body is ignored, and the caller's
    # markup comes after it, so it can only add a stricter policy, never a looser one.
    assert doc.index(csp) < doc.index("</head>") < doc.index("new WebSocket")


async def _render(server: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, _Browser]:
    page = _Page()
    fake = _Browser(page)

    async def browser() -> _Browser:
        return fake

    monkeypatch.setattr(server, "_get_browser", browser)
    out = await server.render(server.RenderRequest(html="<p>hi</p>", width=10, height=20))
    return out, fake


async def test_every_websocket_is_routed_and_closed(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    out, browser = await _render(server, monkeypatch)
    assert (out.width, out.height) == (10, 20)
    context = browser.context
    [(pattern, handler)] = context.socket_routes
    for url in ("ws://api:8000/internal/pet/say", "wss://example.com/", "ws://127.0.0.1:9/"):
        assert pattern.fullmatch(url)
    socket = _Socket()
    await handler(socket)
    assert socket.closed


class _Route:
    def __init__(self, url: str) -> None:
        self.request = types.SimpleNamespace(url=url)
        self.outcome = ""

    async def continue_(self) -> None:
        self.outcome = "continue"

    async def abort(self) -> None:
        self.outcome = "abort"


async def test_requests_are_blocked_for_every_page_in_the_context(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A page-scoped route never saw a `window.open` popup's requests; the route is on the
    # context, and in place before the render's own page exists.
    out, browser = await _render(server, monkeypatch)
    context = browser.context
    assert context.wired_before_page
    [(pattern, block)] = context.routes
    assert pattern == "**/*"
    for url, outcome in (
        ("http://api:8000/internal/x", "abort"),
        ("https://example.com/", "abort"),
        ("data:image/png;base64,AAAA", "continue"),
        ("about:blank", "continue"),
    ):
        route = _Route(url)
        await block(route)
        assert route.outcome == outcome
    # The render itself still produces the page's PNG.
    assert (out.width, out.height) == (10, 20) and out.png_base64


async def test_a_popup_is_closed_but_the_render_page_is_not(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, browser = await _render(server, monkeypatch)
    context = browser.context
    assert not browser.page.closed
    popup = await context.open_popup()
    assert popup.closed
    assert not browser.page.closed


async def test_a_popup_landing_after_close_is_swallowed(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The `page` handler is fire-and-forget; a late popup whose close fails must not raise
    # out of it (an unretrieved task exception is all it would produce).
    _, browser = await _render(server, monkeypatch)
    await browser.context.open_popup(_ClosedPage())


async def test_page_scripts_are_off(server: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    # The tool tells the model nothing it writes executes; the measure is Playwright's own
    # evaluate, which still runs with page scripts off.
    _, browser = await _render(server, monkeypatch)
    assert browser.context_kwargs["java_script_enabled"] is False


class _Playwright:
    def __init__(self) -> None:
        self.launched: list[_Browser] = []
        self.stopped = 0
        self.chromium = self

    async def start(self) -> _Playwright:
        return self

    async def launch(self, **_: Any) -> _Browser:
        self.launched.append(_Browser(_Page()))
        return self.launched[-1]

    async def stop(self) -> None:
        self.stopped += 1


async def test_a_crashed_browser_is_relaunched(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver = _Playwright()
    monkeypatch.setattr(server, "async_playwright", lambda: driver)
    first = await server._get_browser()
    assert await server._get_browser() is first
    first.connected = False
    assert (await server.healthz())["browser"] == "crashed"
    second = await server._get_browser()
    assert second is not first and len(driver.launched) == 2
    assert driver.stopped == 1
    assert (await server.healthz())["browser"] == "up"


async def test_a_browser_that_will_not_start_is_a_503(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken() -> Any:
        raise RuntimeError("chromium exited")

    monkeypatch.setattr(server, "_get_browser", broken)
    with pytest.raises(server.HTTPException) as caught:
        await server.render(server.RenderRequest(html="<p>hi</p>", width=10, height=20))
    assert caught.value.status_code == 503
    # Playwright's own words (call logs, paths) are logged, never sent on to the model.
    assert caught.value.detail == "the browser is unavailable"


class _CrashingPage(_Page):
    def __init__(self, browser: _Browser) -> None:
        super().__init__()
        self.browser = browser

    async def set_content(self, html: str, **_: Any) -> None:
        self.browser.connected = False
        raise RuntimeError("Target page, context or browser has been closed")


class _DeadContext(_Context):
    async def close(self) -> None:
        raise RuntimeError("browser has been closed")


async def test_a_browser_dying_mid_render_is_a_503_not_a_bad_page(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = _Browser(_Page())
    browser.page = _CrashingPage(browser)

    async def new_context(**_: Any) -> _Context:
        return _DeadContext(browser.page)

    browser.new_context = new_context  # type: ignore[method-assign]

    async def get() -> _Browser:
        return browser

    monkeypatch.setattr(server, "_get_browser", get)
    with pytest.raises(server.HTTPException) as caught:
        await server.render(server.RenderRequest(html="<p>hi</p>", width=10, height=20))
    assert caught.value.status_code == 503  # and the dead context's close didn't mask it
    assert caught.value.detail == "the browser crashed during the render"


async def test_the_reaper_survives_a_browser_that_will_not_close(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Unclosable(_Browser):
        async def close(self) -> None:
            raise RuntimeError("Browser has been closed")

    driver = _Playwright()
    monkeypatch.setattr(server, "_browser", _Unclosable(_Page()))
    monkeypatch.setattr(server, "_playwright", driver)
    # Idle by the reaper's own clock: monotonic time starts at boot, so 0.0 is not "long ago"
    # on a runner that booted minutes before the test.
    monkeypatch.setattr(server, "_last_used", time.monotonic() - server.IDLE_TTL_SECONDS - 1)
    await server._reap_once()
    assert server._browser is None and server._playwright is None
    assert driver.stopped == 1


async def test_renders_run_at_most_two_at_a_time(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    live = peak = 0

    class _SlowPage(_Page):
        async def set_content(self, html: str, **_: Any) -> None:
            nonlocal live, peak
            live += 1
            peak = max(peak, live)
            await asyncio.sleep(0.01)
            live -= 1

    async def get() -> _Browser:
        return _Browser(_SlowPage())

    monkeypatch.setattr(server, "_get_browser", get)
    request = server.RenderRequest(html="<p>hi</p>", width=10, height=20)
    await asyncio.gather(*(server.render(request) for _ in range(5)))
    assert peak == server.MAX_CONCURRENT_RENDERS == 2


def test_the_api_fans_out_no_wider_than_the_sidecar_renders(server: Any) -> None:
    # Past the sidecar's slots a block waits there on the client's clock and times out.
    from jbrain.draw.compose import MAX_CONCURRENT_BLOCKS

    assert MAX_CONCURRENT_BLOCKS <= server.MAX_CONCURRENT_RENDERS


@pytest.mark.parametrize("scale", [0, 0.01, 0.049])
def test_a_scale_near_zero_is_refused(server: Any, scale: float) -> None:
    with pytest.raises(ValidationError):
        server.RenderRequest(html="x", width=100, scale=scale)
    assert server.RenderRequest(html="x", width=100, scale=0.05).scale == 0.05


def test_a_wide_viewport_is_accepted_when_the_output_fits(server: Any) -> None:
    body = server.RenderRequest(html="x", width=8000, height=6000, scale=0.25)
    assert body.width == 8000
    assert server._max_css_height(8000, 0.25) >= 6000


class _EvalPage(_Page):
    def __init__(self) -> None:
        super().__init__()
        self.evaluated: list[str] = []

    async def evaluate(self, script: str) -> Any:
        self.evaluated.append(script)
        return 40


@pytest.mark.parametrize(
    ("bleed", "transparent", "pad", "asked"),
    [
        (True, False, 28, True),
        (False, False, 28, False),
        (True, True, 28, False),
        (True, False, 0, False),
    ],
)
async def test_bleed_drops_the_gutter_only_for_an_opaque_padded_render_that_asks(
    server: Any,
    monkeypatch: pytest.MonkeyPatch,
    bleed: bool,
    transparent: bool,
    pad: int,
    asked: bool,
) -> None:
    # The widget card's gutter read as a frame once its picture was opened full screen
    # (owner, 2026-12-29). The check runs before the measure, so the shot ends where the
    # card does.
    page = _EvalPage()
    fake = _Browser(page)

    async def browser() -> _Browser:
        return fake

    monkeypatch.setattr(server, "_get_browser", browser)
    body = server.RenderRequest(
        html="<div>x</div>", width=10, transparent=transparent, pad=pad, bleed=bleed
    )
    await server.render(body)
    assert (server._BLEED in page.evaluated) is asked
    assert page.evaluated[-1] == server._MEASURE
    if asked:
        assert page.evaluated.index(server._BLEED) < page.evaluated.index(server._MEASURE)


def test_bleed_defaults_off(server: Any) -> None:
    assert server.RenderRequest(html="x", width=10).bleed is False


# --- /pdf: the same locks as a render ------------------------------------------------------


class _PrintPage(_Page):
    def __init__(self, data: bytes = b"%PDF-1.7\n%fake") -> None:
        super().__init__()
        self.data = data
        self.pdf_kwargs: dict[str, Any] = {}

    async def pdf(self, **kwargs: Any) -> bytes:
        self.pdf_kwargs = kwargs
        return self.data


async def _print(
    server: Any, monkeypatch: pytest.MonkeyPatch, page: _PrintPage | None = None, **body: Any
) -> tuple[Any, _Browser, _PrintPage]:
    page = page or _PrintPage()
    fake = _Browser(page)

    async def browser() -> _Browser:
        return fake

    monkeypatch.setattr(server, "_get_browser", browser)
    out = await server.pdf(server.PdfRequest(html="<h1>hi</h1>", **body))
    return out, fake, page


async def test_a_print_runs_under_every_lock_a_render_has(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import base64

    out, browser, page = await _print(server, monkeypatch, paper="a4", landscape=True)
    assert base64.b64decode(out.pdf_base64) == page.data
    assert browser.context_kwargs["java_script_enabled"] is False
    context = browser.context
    assert context.wired_before_page
    [(pattern, block)] = context.routes
    assert pattern == "**/*"
    route = _Route("https://example.com/x.png")
    await block(route)
    assert route.outcome == "abort"
    [(socket_pattern, _)] = context.socket_routes
    assert socket_pattern.fullmatch("ws://api:8000/x")
    popup = await context.open_popup()
    assert popup.closed and not page.closed
    # Printed on the sheet asked for, with backgrounds, and the page's own @page wins.
    assert page.pdf_kwargs["format"] == "A4" and page.pdf_kwargs["landscape"] is True
    assert page.pdf_kwargs["print_background"] is True
    assert page.pdf_kwargs["prefer_css_page_size"] is True
    assert page.pdf_kwargs["margin"]["top"] == "0.6in"


def test_the_printed_page_forbids_every_connection_and_is_white_paper(server: Any) -> None:
    doc = server._print_document("<script>new WebSocket('ws://api:8000/x')</script>")
    csp = '<meta http-equiv="Content-Security-Policy" content="connect-src \'none\'">'
    assert csp in doc and doc.index(csp) < doc.index("</head>") < doc.index("new WebSocket")
    assert "background: #ffffff" in doc


async def test_an_unknown_paper_or_a_huge_page_is_refused(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(server.HTTPException) as bad:
        await server.pdf(server.PdfRequest(html="<p>x</p>", paper="tabloid"))
    assert bad.value.status_code == 400
    with pytest.raises(server.HTTPException) as big:
        await server.pdf(server.PdfRequest(html="x" * (server.MAX_HTML_BYTES + 1)))
    assert big.value.status_code == 413
    with pytest.raises(ValidationError):
        server.PdfRequest(html="<p>x</p>", margin_in=5)


async def test_a_print_that_comes_out_too_large_is_refused(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = _PrintPage(b"%PDF" + b"x" * server.MAX_PDF_BYTES)
    with pytest.raises(server.HTTPException) as err:
        await _print(server, monkeypatch, page)
    assert err.value.status_code == 413


async def test_a_bad_page_is_a_400_and_a_dead_browser_a_503(
    server: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _Broken(_PrintPage):
        async def pdf(self, **kwargs: Any) -> bytes:
            raise RuntimeError("Page.printToPDF failed")

    with pytest.raises(server.HTTPException) as bad:
        await _print(server, monkeypatch, _Broken())
    assert bad.value.status_code == 400

    class _Dies(_PrintPage):
        browser: _Browser | None = None

        async def pdf(self, **kwargs: Any) -> bytes:
            assert self.browser is not None
            self.browser.connected = False
            raise RuntimeError("Target closed")

    dying = _Dies()
    fake = _Browser(dying)
    dying.browser = fake

    async def browser() -> _Browser:
        return fake

    monkeypatch.setattr(server, "_get_browser", browser)
    with pytest.raises(server.HTTPException) as dead:
        await server.pdf(server.PdfRequest(html="<p>x</p>"))
    assert dead.value.status_code == 503

    async def no_browser() -> _Browser:
        raise RuntimeError("no chrome")

    monkeypatch.setattr(server, "_get_browser", no_browser)
    with pytest.raises(server.HTTPException) as down:
        await server.pdf(server.PdfRequest(html="<p>x</p>"))
    assert down.value.status_code == 503
