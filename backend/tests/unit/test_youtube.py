"""The lightweight YouTube view behind web_fetch (jbrain.web.youtube). The yt-dlp resolver
and caption fetcher are injected, so these run with fakes — no yt-dlp, no network."""

from jbrain.captions import CaptionTrack
from jbrain.stream import ChannelVideo, ResolvedStream, StreamError
from jbrain.transcribe import Transcript
from jbrain.web.fetch import is_youtube_url
from jbrain.web.youtube import youtube_page


def _resolved(**over) -> ResolvedStream:  # type: ignore[no-untyped-def]
    base = dict(
        media_url="https://media.example/v.mp4",
        title="Rocket Launch Recap",
        is_live=False,
        duration_s=125.0,
        webpage_url="https://www.youtube.com/watch?v=abc123DEF45",
        channel_name="Space Channel",
        description="A recap of the launch.",
        caption=CaptionTrack(url="https://c.example/cc", ext="json3", kind="auto", lang="en"),
    )
    base.update(over)
    return ResolvedStream(**base)  # type: ignore[arg-type]


async def _run_blocking(fn, *args):  # type: ignore[no-untyped-def]
    return fn(*args)  # tests are sync; call the "blocking" resolver inline


async def test_is_youtube_url_matches_watch_and_short_links() -> None:
    assert is_youtube_url("https://www.youtube.com/watch?v=abc")
    assert is_youtube_url("https://youtu.be/abc")
    assert is_youtube_url("http://m.youtube.com/watch?v=abc")
    assert not is_youtube_url("https://en.wikipedia.org/wiki/YouTube")
    assert not is_youtube_url("https://notyoutube.com/watch")


async def test_youtube_page_composes_metadata_and_transcript() -> None:
    async def caption_fetcher(track, headers):  # type: ignore[no-untyped-def]
        assert track.ext == "json3"
        return Transcript(text="ten nine eight liftoff")

    out = await youtube_page(
        "https://youtu.be/abc123DEF45",
        resolver=lambda _url: _resolved(),
        caption_fetcher=caption_fetcher,
        run_blocking=_run_blocking,
    )
    assert out is not None
    title, md = out
    assert title == "Rocket Launch Recap"
    assert "Space Channel" in md
    assert "2:05" in md  # 125s rendered as duration
    assert "A recap of the launch." in md
    assert "## Transcript (captions)" in md
    assert "ten nine eight liftoff" in md


async def test_youtube_page_without_captions_points_at_analyze_video() -> None:
    out = await youtube_page(
        "https://youtu.be/abc123DEF45",
        resolver=lambda _url: _resolved(caption=None),
        caption_fetcher=None,  # never called when there's no track  # type: ignore[arg-type]
        run_blocking=_run_blocking,
    )
    assert out is not None
    _, md = out
    assert "No captions were available" in md
    assert "analyze_video" in md
    assert "A recap of the launch." in md  # description still present


async def test_youtube_page_returns_none_when_unresolvable() -> None:
    def boom(_url):  # type: ignore[no-untyped-def]
        raise StreamError("private video")

    out = await youtube_page(
        "https://youtu.be/goneGONE123",
        resolver=boom,
        caption_fetcher=None,  # type: ignore[arg-type]
        run_blocking=_run_blocking,
    )
    assert out is None  # the tool falls back to a normal HTML fetch


async def test_youtube_page_survives_a_caption_fetch_failure() -> None:
    async def caption_fetcher(track, headers):  # type: ignore[no-untyped-def]
        raise RuntimeError("caption host down")

    out = await youtube_page(
        "https://youtu.be/abc123DEF45",
        resolver=lambda _url: _resolved(),
        caption_fetcher=caption_fetcher,
        run_blocking=_run_blocking,
    )
    assert out is not None
    _, md = out
    # The transcript drops out but the metadata view still renders (best-effort).
    assert "No captions were available" in md
    assert "Space Channel" in md


def _never(_url):  # type: ignore[no-untyped-def]
    raise AssertionError("a page of videos must never be fully resolved")


def _streams(ref: str) -> list[ChannelVideo]:
    assert ref == "@NASA"
    return [
        ChannelVideo(
            "ISSlive0001",
            "Live from the ISS",
            "https://www.youtube.com/watch?v=ISSlive0001",
            "is_live",
        ),
        ChannelVideo(
            "Crew14laun1",
            "Crew-14 Launch",
            "https://www.youtube.com/watch?v=Crew14laun1",
            "is_upcoming",
        ),
        ChannelVideo(
            "MoonBase001",
            "Moon Base Update",
            "https://www.youtube.com/watch?v=MoonBase001",
            "was_live",
        ),
    ]


async def test_a_channel_page_lists_its_streams_and_never_resolves_them() -> None:
    # The streams tab a full resolve walked video by video for minutes (2026-12-23).
    for url in (
        "https://www.youtube.com/@NASA/streams",
        "https://www.youtube.com/@NASA/live",
        "https://www.youtube.com/@NASA",
    ):
        out = await youtube_page(
            url,
            resolver=_never,
            caption_fetcher=None,  # type: ignore[arg-type]
            run_blocking=_run_blocking,
            streams=_streams,
        )
        assert out is not None
        title, md = out
        assert title == "@NASA — streams"
        assert "Live now on @NASA:** 1 stream." in md
        assert "[LIVE NOW] Live from the ISS — https://www.youtube.com/watch?v=ISSlive0001" in md
        assert "[upcoming] Crew-14 Launch" in md and "[past stream] Moon Base Update" in md
        assert "cast_to_tv" in md


async def test_a_quiet_channel_says_nothing_is_live() -> None:
    out = await youtube_page(
        "https://www.youtube.com/@NASA/streams",
        resolver=_never,
        caption_fetcher=None,  # type: ignore[arg-type]
        run_blocking=_run_blocking,
        streams=lambda _ref: [],
    )
    assert out is not None
    assert "Nothing is live on @NASA right now." in out[1]


async def test_an_unlistable_channel_falls_back_to_html() -> None:
    def down(_ref):  # type: ignore[no-untyped-def]
        raise StreamError("that YouTube page couldn't be listed")

    out = await youtube_page(
        "https://www.youtube.com/@NASA/streams",
        resolver=_never,
        caption_fetcher=None,  # type: ignore[arg-type]
        run_blocking=_run_blocking,
        streams=down,
    )
    assert out is None


async def test_a_search_or_playlist_page_is_never_resolved() -> None:
    for url in (
        "https://www.youtube.com/results?search_query=nasa",
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/",
    ):
        out = await youtube_page(
            url,
            resolver=_never,
            caption_fetcher=None,  # type: ignore[arg-type]
            run_blocking=_run_blocking,
            streams=_never,
        )
        assert out is None
