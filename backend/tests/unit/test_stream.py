"""URL-sourced stream/video sampling (jbrain.stream): yt-dlp info selection, the
SSRF guard on a resolved media host, and ffmpeg frame/audio extraction over a
bounded window. Frame/audio tests run ffmpeg against a synthetic local clip (no
network, no real yt-dlp resolve) and skip when ffmpeg isn't on PATH; the
selection/guard tests are pure and always run."""

import subprocess
from datetime import UTC, datetime

import pytest

from jbrain import stream as stream_mod
from jbrain.media import ffmpeg_available
from jbrain.stream import (
    MAX_FRAMES,
    MAX_FULL_FRAMES,
    ResolvedStream,
    StreamError,
    _aspect_ratio,
    _full_frame_count,
    _header_args,
    _input_guard_args,
    _select_media,
    _video_published,
    _was_live,
    guard_public_host_or_stream,
    resolve_stream,
    sample_stream,
    sample_stream_full,
    ytdlp_available,
)


def test_video_published_prefers_unix_timestamp() -> None:
    dt = _video_published({"timestamp": 1_753_000_000, "upload_date": "20200101"})
    assert dt == datetime.fromtimestamp(1_753_000_000, UTC)


def test_video_published_falls_back_to_upload_date() -> None:
    assert _video_published({"upload_date": "20260720"}) == datetime(2026, 7, 20, tzinfo=UTC)


def test_video_published_none_when_absent_or_malformed() -> None:
    assert _video_published({}) is None
    assert _video_published({"timestamp": 0, "upload_date": "nope"}) is None


def test_was_live_reads_bool_or_live_status() -> None:
    assert _was_live({"was_live": True}) is True
    assert _was_live({"live_status": "was_live"}) is True
    assert _was_live({"live_status": "post_live"}) is True
    assert _was_live({"was_live": False, "live_status": "not_live"}) is False
    assert _was_live({"live_status": "is_upcoming"}) is False
    assert _was_live({}) is False


def test_aspect_ratio_prefers_field_then_derives() -> None:
    assert _aspect_ratio({"aspect_ratio": 1.78}) == 1.78
    assert _aspect_ratio({"width": 1080, "height": 1920}) == 1080 / 1920  # vertical Short
    assert _aspect_ratio({"width": 1920, "height": 0}) is None  # guard divide-by-zero
    assert _aspect_ratio({}) is None


def test_full_frame_count_uses_interval_density_when_given() -> None:
    # interval_s (> 0) → one frame every N seconds, scaling with the video's length,
    # bounded by MAX_FULL_FRAMES; a frame every 30 s of a 600 s video = 20.
    assert _full_frame_count(frames=16, interval_s=30.0, duration=600.0) == 20
    assert _full_frame_count(frames=16, interval_s=60.0, duration=600.0) == 10
    # A fine density on a normal-length video is HONORED, not silently coarsened to a
    # flat 60: a frame every 2 s of a ~15-min video is ~448, under the raised ceiling.
    assert _full_frame_count(frames=16, interval_s=2.0, duration=896.0) == 448
    # A dense interval on a very long video still clamps, so cost stays bounded.
    assert _full_frame_count(frames=16, interval_s=1.0, duration=100000.0) == MAX_FULL_FRAMES
    assert _full_frame_count(frames=16, interval_s=99999.0, duration=600.0) == 1  # ≥1 always


def test_full_frame_count_falls_back_to_flat_total_without_interval() -> None:
    # No interval → the flat `frames` total, clamped to the in-turn budget MAX_FRAMES.
    assert _full_frame_count(frames=8, interval_s=0.0, duration=600.0) == 8
    assert _full_frame_count(frames=1000, interval_s=0.0, duration=600.0) == MAX_FRAMES


# ---- pure selection + guard (no ffmpeg, no network) -------------------------


def test_ytdlp_available() -> None:
    assert ytdlp_available() is True  # a normal backend dependency


def test_select_media_direct_url() -> None:
    info = {
        "url": "https://cdn.example.com/v.m3u8",
        "title": "Launch",
        "is_live": True,
        "duration": None,
        "webpage_url": "https://youtube.com/live/abc",
        "extractor": "youtube",
        "id": "abc123",
    }
    r = _select_media(info, fallback_url="https://youtube.com/live/abc")
    assert r.media_url == "https://cdn.example.com/v.m3u8"
    assert r.title == "Launch" and r.is_live is True and r.duration_s is None
    # Provider + id are captured so a YouTube card can embed the synced player.
    assert r.provider == "youtube" and r.video_id == "abc123"


def test_select_media_wires_automatic_caption_track() -> None:
    # A YouTube info dict with only ASR (`automatic_captions`) yields a `caption` track on the
    # resolved stream (kind=auto) — the wiring the captions-first path depends on.
    info = {
        "url": "https://cdn/v.mp4",
        "title": "T",
        "id": "x",
        "extractor": "youtube",
        "automatic_captions": {
            "en": [{"url": "https://youtube.com/api/timedtext?x", "ext": "json3"}]
        },
    }
    r = _select_media(info, fallback_url="x")
    assert r.caption is not None and r.caption.kind == "auto" and r.caption.lang == "en"


def test_resolve_stream_requests_caption_tracks(monkeypatch: pytest.MonkeyPatch) -> None:
    # Regression for the whisper-always bug: the resolve opts MUST ask yt-dlp to surface caption
    # tracks, else the info dict comes back caption-less and every video falls through to whisper.
    import yt_dlp

    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def __enter__(self) -> "FakeYDL":
            return self

        def __exit__(self, *_a: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = False) -> dict:
            return {
                "url": "https://cdn.example.com/v.mp4",
                "title": "T",
                "id": "x",
                "webpage_url": url,
                "extractor": "youtube",
                "automatic_captions": {"en": [{"url": "https://x/timedtext", "ext": "json3"}]},
            }

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    r = resolve_stream("https://www.youtube.com/watch?v=x", skip_guard=True)
    assert captured.get("writesubtitles") is True
    assert captured.get("writeautomaticsub") is True
    assert "en" in captured.get("subtitleslangs", [])
    assert r.caption is not None and r.caption.kind == "auto"  # wired through to the stream
    # Without a JS runtime YouTube serves only a degraded client whose media URLs 403.
    assert "deno" in captured.get("js_runtimes", {})


def test_select_media_captures_http_headers() -> None:
    # yt-dlp's request headers ride along so ffmpeg fetches the signed URL as yt-dlp did
    # (else a windowed googlevideo read 403s).
    info = {"url": "https://cdn/v.mp4", "http_headers": {"User-Agent": "yt/1.0"}, "title": "T"}
    assert _select_media(info, fallback_url="x").http_headers == {"User-Agent": "yt/1.0"}
    # A merged A/V selection: prefer the chosen format's own headers over the top-level.
    info2 = {
        "requested_formats": [{"url": "https://cdn/v.mp4", "http_headers": {"User-Agent": "fmt"}}],
        "http_headers": {"User-Agent": "top"},
    }
    assert _select_media(info2, fallback_url="x").http_headers == {"User-Agent": "fmt"}


def test_header_args_sends_user_agent_and_extras_to_ffmpeg() -> None:
    args = _header_args({"User-Agent": "ANDROID_VR/1.0", "Accept": "*/*", "X-Foo": "bar"})
    assert args[args.index("-user_agent") + 1] == "ANDROID_VR/1.0"
    hdr = args[args.index("-headers") + 1]
    assert "Accept: */*\r\n" in hdr and "X-Foo: bar\r\n" in hdr
    assert "User-Agent" not in hdr  # UA goes via -user_agent, never duplicated
    assert _header_args({}) == []  # no headers → no args (a local file adds nothing)


def test_select_media_requested_formats_fallback() -> None:
    """A merged A/V selection carries no top-level url — take the video leg's url."""
    info = {
        "requested_formats": [{"url": "https://cdn.example.com/video.mp4"}, {"url": "a"}],
        "title": "Clip",
        "duration": 12,
    }
    r = _select_media(info, fallback_url="x")
    assert r.media_url == "https://cdn.example.com/video.mp4"
    assert r.duration_s == 12.0 and r.is_live is False


def test_select_media_keeps_the_audio_leg_of_a_split_pair() -> None:
    """YouTube VODs offer no combined format, so the pick is video-only + audio-only legs.
    The audio leg must be kept: reading audio off the video leg found no stream at all."""
    info = {
        "requested_formats": [
            {"url": "https://cdn/v.mp4", "acodec": "none", "http_headers": {"User-Agent": "v"}},
            {
                "url": "https://cdn/a.m4a",
                "acodec": "mp4a.40.2",
                "http_headers": {"User-Agent": "a"},
            },
        ],
        "title": "Clip",
    }
    r = _select_media(info, fallback_url="x")
    assert r.media_url == "https://cdn/v.mp4" and r.http_headers == {"User-Agent": "v"}
    assert r.audio_url == "https://cdn/a.m4a" and r.audio_headers == {"User-Agent": "a"}


def test_select_media_audio_leg_of_unknown_codec_takes_the_video_headers() -> None:
    # An HLS audio rendition can come with no acodec, and a leg with no headers of its own.
    info = {
        "requested_formats": [
            {"url": "https://cdn/v.m3u8", "acodec": "none", "http_headers": {"User-Agent": "v"}},
            {"url": "https://cdn/a.m3u8", "vcodec": "none"},
        ]
    }
    r = _select_media(info, fallback_url="x")
    assert r.audio_url == "https://cdn/a.m3u8" and r.audio_headers == {"User-Agent": "v"}


def test_signed_query_is_scrubbed_from_ffmpeg_errors() -> None:
    line = "https://rr1.googlevideo.com/videoplayback?expire=1&sig=AB12: Server returned 403"
    assert stream_mod._SIGNED_QUERY.sub("?…", line) == (
        "https://rr1.googlevideo.com/videoplayback?…: Server returned 403"
    )


def test_select_media_no_audio_leg_when_media_carries_audio() -> None:
    combined = {"url": "https://cdn/av.mp4", "acodec": "mp4a.40.2"}
    assert _select_media(combined, fallback_url="x").audio_url == ""
    # A first leg that already has audio is read for both, whatever follows it.
    info = {"requested_formats": [{"url": "https://cdn/av.mp4", "acodec": "opus"}, {"url": "a"}]}
    assert _select_media(info, fallback_url="x").audio_url == ""


def test_resolve_stream_asks_for_a_split_pair_and_guards_the_audio_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import yt_dlp

    captured: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            captured.update(opts)

        def __enter__(self) -> "FakeYDL":
            return self

        def __exit__(self, *_a: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = False) -> dict:
            return {
                "requested_formats": [
                    {"url": "https://cdn.example.com/v.mp4", "acodec": "none"},
                    {"url": "https://10.0.0.5/a.m4a", "acodec": "opus"},
                ],
                "title": "T",
            }

    guarded: list[str] = []

    def guard(url: str, *, skip_dns: bool) -> None:
        guarded.append(url)
        if "10.0.0.5" in url:
            raise StreamError("private host")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(stream_mod, "guard_public_host_or_stream", guard)
    with pytest.raises(StreamError):
        resolve_stream("https://www.youtube.com/watch?v=x", skip_guard=True)
    assert "+bestaudio" in captured["format"]
    assert guarded[-1] == "https://10.0.0.5/a.m4a"


def test_select_media_unwraps_playlist_entry() -> None:
    info = {"entries": [None, {"url": "https://cdn.example.com/e.mp4", "title": "E"}]}
    r = _select_media(info, fallback_url="x")
    assert r.media_url == "https://cdn.example.com/e.mp4"


def test_select_media_rejects_empty() -> None:
    for bad in (None, {}, {"entries": []}, {"title": "no media"}):
        with pytest.raises(StreamError):
            _select_media(bad, fallback_url="x")


def test_guard_refuses_private_resolved_host() -> None:
    # A resolved media URL pointing back at the box is an SSRF attempt — refused.
    with pytest.raises(StreamError):
        guard_public_host_or_stream("http://127.0.0.1:8080/live.m3u8", skip_dns=False)
    with pytest.raises(StreamError):
        guard_public_host_or_stream("ftp://example.com/x", skip_dns=False)
    # With skip_dns (test path, no resolution) a well-formed public URL passes.
    guard_public_host_or_stream("https://cdn.example.com/v.m3u8", skip_dns=True)


def test_jpeg_thumbnail_downscales_and_survives_garbage() -> None:
    import io

    from PIL import Image

    from jbrain.media import jpeg_thumbnail

    buf = io.BytesIO()
    Image.new("RGB", (800, 600), (10, 120, 200)).save(buf, format="JPEG")
    original = buf.getvalue()
    thumb = jpeg_thumbnail(original, max_edge=320)
    with Image.open(io.BytesIO(thumb)) as img:
        assert max(img.size) <= 320  # downscaled to the card size
    assert len(thumb) < len(original)  # and smaller on the wire
    # Undecodable bytes degrade to the input rather than raising.
    assert jpeg_thumbnail(b"not a jpeg") == b"not a jpeg"


def test_url_input_restricted_to_network_protocols() -> None:
    # A URL media input gets a protocol whitelist barring file:/pipe:/concat:/data:
    # (a crafted manifest can't make ffmpeg open a local-file/exfil target).
    args = _input_guard_args("https://cdn.example.com/live.m3u8")
    assert args[0] == "-protocol_whitelist"
    protos = args[1].split(",")
    assert "https" in protos and "hls" in protos
    assert "file" not in protos and "pipe" not in protos and "concat" not in protos
    # A local file path (tests) is left unrestricted so ffmpeg can read it.
    assert _input_guard_args("/tmp/clip.mp4") == []


# ---- ffmpeg extraction against a synthetic clip -----------------------------

pytestmark_ffmpeg = pytest.mark.skipif(
    not ffmpeg_available(), reason="ffmpeg/ffprobe not installed"
)


def _make_clip(tmp_path, *, seconds: int = 5, with_audio: bool = False) -> str:
    """A synthetic clip (moving testsrc, optional sine audio), written to disk. Its
    path stands in for a resolved media URL — ffmpeg reads a file path the same way
    it reads an http(s) media URL, so sampling is exercised end-to-end offline."""
    out = tmp_path / ("av.mp4" if with_audio else "v.mp4")
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={seconds}:size=320x240:rate=15",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    cmd += ["-pix_fmt", "yuv420p", "-shortest", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    return str(out)


def _resolved(url: str, *, is_live: bool = False, duration: float | None = 5.0) -> ResolvedStream:
    return ResolvedStream(
        media_url=url, title="t", is_live=is_live, duration_s=duration, webpage_url="w"
    )


@pytestmark_ffmpeg
async def test_single_grab_returns_one_frame(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path))
    sample = await sample_stream(r, frames=1, window_s=0)
    assert len(sample.frames) == 1
    assert sample.frames[0].timestamp_ms == 0
    assert sample.frames[0].jpeg[:2] == b"\xff\xd8"  # JPEG SOI
    assert sample.audio_wav == b""


def _make_black_intro_clip(tmp_path, *, black_s: int = 2, content_s: int = 3) -> str:
    """A clip that is fully BLACK for `black_s` seconds then testsrc content — the shape
    that made a single grab at t=0 return black while a seeked grab is fine. Reproduces
    the analyze_stream single-mode failure (a black intro/fade) offline."""
    out = tmp_path / "intro.mp4"
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:s=320x240:r=15:d={black_s}",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=320x240:rate=15:duration={content_s}",
        "-filter_complex",
        "[0:v][1:v]concat=n=2:v=1:a=0[v]",
        "-map",
        "[v]",
        "-pix_fmt",
        "yuv420p",
        str(out),
    ]
    subprocess.run(cmd, check=True, capture_output=True)
    return str(out)


def _mean_luma(jpeg: bytes) -> float:
    import io

    from PIL import Image, ImageStat

    with Image.open(io.BytesIO(jpeg)) as img:
        return ImageStat.Stat(img.convert("L")).mean[0]


@pytestmark_ffmpeg
async def test_single_grab_honors_seek_past_black_intro(tmp_path) -> None:
    # The reported bug: single mode grabbed t=0 (a black intro), so a seek to real
    # content still came back black. With seek honored, a grab past the intro is content.
    r = _resolved(_make_black_intro_clip(tmp_path, black_s=2, content_s=3), duration=5.0)
    at_start = await sample_stream(r, frames=1, window_s=0, seek_s=0.0)
    seeked = await sample_stream(r, frames=1, window_s=0, seek_s=3.0)
    assert at_start.frames and _mean_luma(at_start.frames[0].jpeg) <= 12.0  # intro is black
    assert seeked.frames and _mean_luma(seeked.frames[0].jpeg) > 12.0  # seek moved off it


@pytestmark_ffmpeg
async def test_black_grab_retries_to_content(tmp_path) -> None:
    # A grab landing inside the black intro retries a beat later and prefers the non-black
    # result, so a transient fade isn't reported as "the video is black." seek=1.0 lands in
    # the 2s black intro; the +1.0s retry reaches content at ~2s.
    r = _resolved(_make_black_intro_clip(tmp_path, black_s=2, content_s=3), duration=5.0)
    sample = await sample_stream(r, frames=1, window_s=0, seek_s=1.0)
    assert sample.frames and _mean_luma(sample.frames[0].jpeg) > 12.0


@pytestmark_ffmpeg
async def test_window_returns_multiple_stamped_frames(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=5))
    # dedup off here: testsrc is coarse enough that the dHash collapses it (dedup is
    # exercised by the media suite) — this test isolates window spacing + stamping.
    sample = await sample_stream(r, frames=4, window_s=4, dedup_distance=0)
    assert 3 <= len(sample.frames) <= 4  # ~1 fps across a 4s window
    stamps = [f.timestamp_ms for f in sample.frames]
    assert stamps == sorted(stamps) and stamps[0] == 0  # window-relative, ascending
    assert stamps[1] == pytest.approx(1000, abs=200)  # ≈1s apart at fps=1


@pytestmark_ffmpeg
async def test_frame_count_capped(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=6))
    sample = await sample_stream(r, frames=1000, window_s=6, dedup_distance=0)
    assert 0 < len(sample.frames) <= MAX_FRAMES  # frames param clamped to the budget


@pytestmark_ffmpeg
async def test_full_samples_across_whole_vod(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=6), duration=6.0)
    sample = await sample_stream_full(r, frames=4, dedup_distance=0)
    assert len(sample.frames) == 4  # one per even bucket, discrete seek-grabs
    stamps = [f.timestamp_ms for f in sample.frames]
    assert stamps == sorted(stamps)  # ascending true offsets
    assert stamps[0] > 0 and stamps[-1] < 6000  # midpoints, inside the clip
    assert all(f.jpeg[:2] == b"\xff\xd8" for f in sample.frames)


async def test_full_refuses_live_and_unknown_duration() -> None:
    # No ffmpeg needed: the refusal precedes any sampling.
    with pytest.raises(StreamError):
        await sample_stream_full(_resolved("x", is_live=True, duration=None), frames=4)
    with pytest.raises(StreamError):
        await sample_stream_full(_resolved("x", is_live=False, duration=None), frames=4)


@pytestmark_ffmpeg
async def test_full_audio_when_short_enough(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=4, with_audio=True), duration=4.0)
    sample = await sample_stream_full(r, frames=2, want_audio=True, dedup_distance=0)
    assert sample.audio_wav[:4] == b"RIFF"  # whole-track WAV under the in-turn cap


@pytestmark_ffmpeg
async def test_audio_extracted_when_requested(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=4, with_audio=True))
    sample = await sample_stream(r, frames=2, window_s=3, want_audio=True)
    assert sample.audio_wav[:4] == b"RIFF"  # a real WAV, not header-only
    assert len(sample.audio_wav) > 1000


@pytestmark_ffmpeg
async def test_audio_empty_when_media_has_no_track(tmp_path) -> None:
    r = _resolved(_make_clip(tmp_path, seconds=4, with_audio=False))
    sample = await sample_stream(r, frames=2, window_s=3, want_audio=True)
    assert sample.audio_wav == b""  # video-only media degrades to frames-only


def _make_audio(tmp_path, *, seconds: int = 4) -> str:
    out = tmp_path / "a.m4a"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return str(out)


@pytestmark_ffmpeg
async def test_audio_read_from_the_separate_audio_leg(tmp_path) -> None:
    video_only = _make_clip(tmp_path, seconds=4, with_audio=False)
    r = ResolvedStream(
        media_url=video_only,
        title="t",
        is_live=False,
        duration_s=4.0,
        webpage_url="w",
        audio_url=_make_audio(tmp_path),
    )
    window = await sample_stream(r, frames=2, window_s=3, want_audio=True)
    assert window.audio_wav[:4] == b"RIFF" and len(window.audio_wav) > 1000
    assert window.frames  # frames still come off the video leg
    full = await sample_stream_full(r, frames=2, want_audio=True, dedup_distance=0)
    assert full.audio_wav[:4] == b"RIFF" and len(full.audio_wav) > 1000


@pytestmark_ffmpeg
async def test_unreadable_media_returns_empty(tmp_path) -> None:
    bogus = tmp_path / "notavideo.mp4"
    bogus.write_bytes(b"this is not a video")
    sample = await sample_stream(_resolved(str(bogus)), frames=3, window_s=2)
    assert sample.frames == [] and sample.audio_wav == b""


async def test_window_audio_is_captured_alongside_the_frames(monkeypatch) -> None:
    # A live window is read in real time: run back to back, a 2-minute listen took 4 minutes
    # and its audio was the next two minutes. Both legs must be open at the same moment.
    import asyncio

    open_legs: list[str] = []
    overlap: list[bool] = []

    async def leg(name: str, result):
        open_legs.append(name)
        await asyncio.sleep(0.05)
        overlap.append(len(open_legs) == 2)
        return result

    async def frames(*_a, **_k):
        return await leg("frames", [])

    async def audio(*_a, **_k):
        return await leg("audio", b"RIFF" + b"\0" * 100)

    monkeypatch.setattr(stream_mod, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(stream_mod, "_extract_frames", frames)
    monkeypatch.setattr(stream_mod, "_extract_audio", audio)
    sample = await sample_stream(
        _resolved("x", is_live=True), frames=4, window_s=60, want_audio=True
    )
    assert sorted(open_legs) == ["audio", "frames"] and all(overlap)
    assert sample.audio_wav.startswith(b"RIFF")


async def test_a_cancelled_window_stops_its_audio_leg(monkeypatch) -> None:
    # A Stop mid-capture must not leave the audio ffmpeg reading into a removed temp dir.
    import asyncio

    audio_cancelled = asyncio.Event()

    async def frames(*_a, **_k):
        await asyncio.sleep(10)

    async def audio(*_a, **_k):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            audio_cancelled.set()
            raise

    monkeypatch.setattr(stream_mod, "ffmpeg_available", lambda: True)
    monkeypatch.setattr(stream_mod, "_extract_frames", frames)
    monkeypatch.setattr(stream_mod, "_extract_audio", audio)
    task = asyncio.ensure_future(
        sample_stream(_resolved("x", is_live=True), frames=4, window_s=60, want_audio=True)
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert audio_cancelled.is_set()


@pytest.mark.parametrize(
    ("link", "ref"),
    [
        ("@NASA", "@NASA"),
        ("https://www.youtube.com/@NASA", "@NASA"),
        ("youtube.com/@NASASpaceflight/live", "@NASASpaceflight"),
        ("https://m.youtube.com/@NASA/streams?app=desktop", "@NASA"),
        (
            "https://www.youtube.com/channel/UCLA_DiR1FfKNvjuUpBHmylQ/live",
            "UCLA_DiR1FfKNvjuUpBHmylQ",
        ),
        ("https://www.youtube.com/watch?v=-7rurBIgjgw", None),
        ("https://www.youtube.com/@NASA/nonsense", None),
        ("https://www.youtube.com/@NASA/videos", None),
        ("https://www.youtube.com/@NASA/about", None),
        ("@NASA/live", "@NASA"),
        ("@NASA/videos", None),
        ("https://www.youtube.com/results?search_query=nasa", None),
        ("https://evil.example/@NASA", None),
        ("@NASA/../x", None),
        ("NASA space flight", None),
    ],
)
def test_channel_ref_names_a_channel_and_nothing_else(link: str, ref: str | None) -> None:
    assert stream_mod.channel_ref(link) == ref


def _flat_ydl(monkeypatch: pytest.MonkeyPatch, entries: list[dict | None]) -> dict:
    import yt_dlp

    seen: dict = {}

    class FakeYDL:
        def __init__(self, opts: dict) -> None:
            seen["opts"] = opts

        def __enter__(self) -> "FakeYDL":
            return self

        def __exit__(self, *_a: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = False) -> dict:
            seen["url"] = url
            return {"_type": "playlist", "entries": entries}

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    return seen


def test_a_channels_streams_are_one_flat_listing(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _flat_ydl(
        monkeypatch,
        [
            {"id": "ISSlive0001", "title": "ISS", "live_status": "is_live"},
            None,
            {"id": "", "title": "no id"},
            {"id": "Past0000001", "title": "Old", "live_status": "was_live"},
        ],
    )
    got = stream_mod.list_channel_streams("@NASA", skip_guard=True)
    assert seen["url"] == "https://www.youtube.com/@NASA/streams"
    # Flat: the page alone, never a per-video resolve.
    assert seen["opts"]["extract_flat"] == "in_playlist"
    assert [(v.video_id, v.live_status) for v in got] == [
        ("ISSlive0001", "is_live"),
        ("Past0000001", "was_live"),
    ]
    assert got[0].url == "https://www.youtube.com/watch?v=ISSlive0001"


def test_search_live_asks_youtube_for_live_videos_only(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _flat_ydl(
        monkeypatch,
        [{"id": "Spacelive01", "title": "Starbase", "live_status": "is_live", "channel": "NSF"}],
    )
    got = stream_mod.search_live("  NASA   space flight ", skip_guard=True)
    assert seen["url"] == (
        "https://www.youtube.com/results?search_query=NASA+space+flight&sp=EgJAAQ%3D%3D"
    )
    assert got[0].channel == "NSF"
    with pytest.raises(StreamError):
        stream_mod.search_live("   ", skip_guard=True)


def test_a_listing_youtube_refuses_is_a_stream_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import yt_dlp

    class Boom:
        def __init__(self, _opts: dict) -> None:
            pass

        def __enter__(self) -> "Boom":
            return self

        def __exit__(self, *_a: object) -> bool:
            return False

        def extract_info(self, url: str, download: bool = False) -> dict:
            raise RuntimeError("bot check")

    monkeypatch.setattr(yt_dlp, "YoutubeDL", Boom)
    with pytest.raises(StreamError):
        stream_mod.list_channel_streams("@NASA", skip_guard=True)
    with pytest.raises(StreamError):
        stream_mod.list_channel_streams("not a/handle", skip_guard=True)
