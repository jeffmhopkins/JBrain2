"""Moving off a host that rate-limits the box (agent/host_throttle.py), in fetch_image and
save_file. The fetchers are faked: a 429 is raised before any image is stored, so neither
tool reaches its database here."""

from typing import Any

from jbrain.agent import host_throttle
from jbrain.agent.fetchtools import build_fetch_image_handlers
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.savetools import build_save_file_handlers
from jbrain.db.session import SessionContext
from jbrain.web.fetch import FetchedFile, WebFetchError

COMMONS = "https://upload.wikimedia.org/wikipedia/commons/a/ab/Sheepshead.jpg"
COMMONS_2 = "https://upload.wikimedia.org/wikipedia/commons/c/cd/Sheepshead_2.jpg"
FLICKR = "https://live.staticflickr.com/65535/sheepshead.jpg"


class ThrottlingFetcher:
    """Answers every request with `status` and records what was asked."""

    def __init__(self, status: int | None) -> None:
        self.status = status
        self.calls: list[str] = []

    def _fail(self, url: str) -> None:
        self.calls.append(url)
        raise WebFetchError(
            f"that URL could not be fetched right now (HTTP {self.status})", status=self.status
        )

    async def fetch_bytes(self, url: str, **_kw: object) -> tuple[str, bytes]:
        self._fail(url)
        return "", b""

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile:
        self._fail(url)
        raise AssertionError


def _ctx() -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_kind="owner"),
        scopes=(),
        agent_session_id="11111111-1111-1111-1111-111111111111",
    )


def _fetch_image(fetcher: ThrottlingFetcher) -> Any:
    none: Any = None
    return build_fetch_image_handlers(fetcher, none, none, none)["fetch_image"]  # type: ignore[arg-type]


def _save_file(fetcher: ThrottlingFetcher) -> Any:
    none: Any = None
    return build_save_file_handlers(fetcher, none, none, none, maker=none)["save_file"]  # type: ignore[arg-type]


async def test_a_429_points_at_another_site_and_benches_the_host_for_the_turn() -> None:
    fetcher = ThrottlingFetcher(429)
    tool, ctx = _fetch_image(fetcher), _ctx()
    first = str(await tool({"url": COMMONS}, ctx))
    assert "upload.wikimedia.org is rate-limiting this box (HTTP 429)" in first
    assert 'exclude_sites ["wikimedia.org"]' in first and "image_search" in first
    # The next file on the same host is not even asked for: it would fail the same way.
    second = await tool({"url": COMMONS_2}, ctx)
    assert isinstance(second, ToolOutput)
    assert str(second).startswith("Skipped: upload.wikimedia.org is rate-limiting")
    assert second.result_brief == host_throttle.REFUSAL_BRIEF
    assert fetcher.calls == [COMMONS]
    # Another site is still tried.
    await tool({"url": FLICKR}, ctx)
    assert fetcher.calls == [COMMONS, FLICKR]


async def test_the_bench_lasts_one_turn() -> None:
    fetcher = ThrottlingFetcher(429)
    tool = _fetch_image(fetcher)
    await tool({"url": COMMONS}, _ctx())
    await tool({"url": COMMONS_2}, _ctx())
    assert fetcher.calls == [COMMONS, COMMONS_2]


async def test_other_failures_do_not_bench_the_host() -> None:
    for status in (403, 404, 500, None):
        fetcher = ThrottlingFetcher(status)
        tool, ctx = _fetch_image(fetcher), _ctx()
        out = str(await tool({"url": COMMONS}, ctx))
        assert "rate-limiting" not in out
        await tool({"url": COMMONS_2}, ctx)
        assert fetcher.calls == [COMMONS, COMMONS_2] and not ctx.throttled_hosts


async def test_save_file_shares_the_bench_with_fetch_image() -> None:
    fetcher = ThrottlingFetcher(429)
    ctx = _ctx()
    out = await _save_file(fetcher)({"url": COMMONS}, ctx)
    assert isinstance(out, ToolOutput) and out.failed
    assert "rate-limiting this box (HTTP 429)" in str(out)
    skipped = await _fetch_image(fetcher)({"url": COMMONS_2}, ctx)
    assert str(skipped).startswith("Skipped:")
    again = await _save_file(fetcher)({"url": COMMONS_2}, ctx)
    assert isinstance(again, ToolOutput) and again.failed
    assert again.result_brief == host_throttle.REFUSAL_BRIEF
    assert fetcher.calls == [COMMONS]


def test_a_junk_url_is_never_benched() -> None:
    ctx = _ctx()
    assert host_throttle.refusal("not a url", ctx) is None
    msg = host_throttle.failure("http://[bad", WebFetchError("x", status=429), ctx)
    assert msg.startswith("That site is rate-limiting") and not ctx.throttled_hosts


async def test_both_tools_fetch_an_instagram_post_as_its_picture() -> None:
    post = "https://www.instagram.com/p/DhQN_swFOLw/"
    fetcher = ThrottlingFetcher(500)
    await _fetch_image(fetcher)({"url": post}, _ctx())
    await _save_file(fetcher)({"url": post}, _ctx())
    media = "https://www.instagram.com/p/DhQN_swFOLw/media/?size=l"
    assert fetcher.calls == [media, media]
