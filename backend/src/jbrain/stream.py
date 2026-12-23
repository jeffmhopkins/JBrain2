"""URL-sourced video/stream sampling for the `analyze_stream` tool
(docs/archive/STREAM_ANALYSIS_PLAN.md, Wave 1).

The URL sibling of `jbrain.media` (which samples an attachment's bytes): resolve a
model-supplied video URL — a live stream or an on-demand video — to its direct
media URL with **yt-dlp**, then pull a bounded set of downscaled, deduped frames
(and optionally a short audio segment for whisper) with **ffmpeg**, WITHOUT ever
downloading the whole file. Two subprocess legs, both bounded:

  RESOLVE  yt-dlp turns a watch/live page URL into a direct media URL (an HLS
           manifest for a live stream, a progressive file for a VOD), plus the
           title / is_live / duration the tool needs. Run as the yt-dlp Python
           API off the event loop by the caller.
  SAMPLE   ffmpeg reads a bounded WINDOW of that media URL (`-ss`/`-t`) and writes
           ≤ N downscaled JPEG frames; an optional second ffmpeg run pulls the
           same window's audio as 16 kHz mono WAV for whisper. Frames reuse
           `jbrain.media`'s perceptual dedup so a static stretch collapses to one.

This is a **second sanctioned direct outbound leg for the jerv sandbox** (the
first is `web_fetch`), so it carries the same egress discipline (ASSISTANT.md,
invariant #9): the URL is untrusted, so the **resolved media host is run through
the shared SSRF guard** (`jbrain.web.fetch.guard_public_host`) before ffmpeg
opens it — a resolved private/loopback/link-local target is refused, so a crafted
URL can't turn ffmpeg into a read primitive against the box's own services. Every
subprocess is argv-list (never a shell string — the URL is data), bounded by a
wall-clock timeout, and yt-dlp is constrained to https, no playlist, no cookies,
no post-processors.

Pure media + subprocess work — no LLM, no DB, no storage. The caller runs it off
the event loop and hands the frames/audio to the shared caption→fuse→reduce core.
"""

from __future__ import annotations

import asyncio
import io
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlsplit

import structlog
from PIL import Image, ImageStat

from jbrain.captions import CaptionTrack, select_caption
from jbrain.media import (
    DEFAULT_DEDUP_DISTANCE,
    DEFAULT_LONGEST_EDGE,
    SampledFrame,
    _sorted_jpegs,
    dedup_frames,
    ffmpeg_available,
    run_media_proc,
    transcode_for_native_video,
)
from jbrain.web.fetch import WebFetchError, guard_public_host

log = structlog.get_logger()

# Bounds (owner decisions, docs/archive/STREAM_ANALYSIS_PLAN.md). A live stream is
# unbounded, so every knob that could let ffmpeg read forever is capped here.
MAX_FRAMES = 24  # the analyze_video budget — flat VLM cost regardless of stream length
MAX_WINDOW_S = 120.0  # the longest slice we sample/transcribe in one call
DEFAULT_WINDOW_S = 10.0
DEFAULT_WINDOW_FRAMES = 8  # frames for a window-mode grab
DEFAULT_FULL_FRAMES = 16  # frames spread across a whole VOD in full mode
# In full mode the owner can instead ask for a sampling DENSITY — one frame every
# `interval_s` seconds (i.e. frames-per-minute) — so a long video gets proportionally
# more coverage than a flat total would (the analyze_video "cover the clip" idea, but
# rate-controlled). Bounded by this higher cap: each frame is one vision caption, so
# cost scales with count, but the full-mode job runs off-turn where a heavier budget is
# acceptable. Without an interval the flat `frames` total (≤ MAX_FRAMES) still applies.
# Sized so an explicit fine density is HONORED, not silently coarsened: a frame every
# 2 s of a ~16-min video is ~480, so the owner who asks for "frames every 2s" gets them
# (captioning is sequential, so this is minutes of off-turn vision work — the accepted
# cost). Still a ceiling: an extreme ask (a multi-hour VOD at a few seconds) clamps here
# rather than queuing thousands of captions.
MAX_FULL_FRAMES = 500
# In full (whole-VOD) mode we transcribe the audio track up to this length — the whisper
# FALLBACK ceiling only (a captioned video is uncapped: provider captions cover the whole
# video with no transcription, #879). Whisper is chunked (transcribe_audio_chunked), so a
# 90-min clip is segmented rather than one giant pass. Longer still samples frames across
# the whole video but skips the whisper transcript. Corpus ingestion prefers captions:auto,
# so this ceiling bites only on the rare uncaptioned upload.
MAX_FULL_AUDIO_S = 90 * 60.0
DEFAULT_MAX_HEIGHT = 720  # cap the resolved format so ffmpeg reads bounded bytes
AUDIO_SAMPLE_RATE = 16_000  # whisper's native rate; mono keeps the WAV small
# A precise single grab seeks in two legs: a fast input seek to this many seconds
# BEFORE the target (jumps to the prior keyframe cheaply), then an accurate output
# seek that decodes the short runway up to the target — so the grabbed frame is fully
# decoded rather than a pre-keyframe/black artifact, without ever decoding from t=0.
_SINGLE_SEEK_PREROLL_S = 0.5
# When a single grab lands on a near-black transitional/fade frame, retry once this
# many seconds later so a scene cut isn't mistaken for "the video is black." Bounded
# to one extra grab, so single-mode cost stays flat.
_BLACK_RETRY_DELTA_S = 1.0
_BLACK_LUMA_THRESHOLD = 12.0  # mean luma (0–255) at/under which a frame reads as black
_RESOLVE_TIMEOUT_S = 30
# A flat listing is one page fetch; a socket that stalls longer than this is a dead one.
_LIST_TIMEOUT_S = 15
# ffmpeg gets the window plus generous slack for network + decode, then is killed —
# a slow-loris media host cannot hang the turn.
_FFMPEG_SLACK_S = 60
_RW_TIMEOUT_US = 20_000_000  # per-read socket timeout ffmpeg honors on a stalled host
# ffmpeg opens whatever a (possibly crafted) HLS/DASH manifest references. Restrict a
# URL input to network protocols only, so a malicious manifest cannot make ffmpeg open
# a `file:`, `pipe:`, `concat:`, `data:`, or `subfile:` target — the local-file /
# process exfil vectors. http stays (the residual same-family segment-host SSRF is
# bounded by the SSRF guard on the resolved host, the read timeouts, and the fact that
# no fetched-response bytes reach the model — only decoded pixels of valid video do).
_URL_PROTOCOLS = "https,http,tls,tcp,crypto,hls,httpproxy"

# Prefer a single combined (audio+video) format at or below the height cap — one URL
# ffmpeg reads for both frames and audio (live HLS variants). YouTube VODs offer no combined
# format, so next comes a video + audio pair: a video-only leg leaves the audio pass nothing.
# The non-strict `<=?` never fails the match; the final `/best` is the last resort.
_FORMAT = "best[height<=?{h}]/bestvideo[height<=?{h}]+bestaudio/bestvideo[height<=?{h}]/best"


# ffmpeg prefixes a network error with its input URL, whose query is a signed media token.
_SIGNED_QUERY = re.compile(r"\?[^\s:]*")


class StreamError(RuntimeError):
    """A stream URL could not be resolved or sampled — an unsupported/blocked URL,
    a resolved non-public target, or a media the tools couldn't read. Surfaced to
    the model as a recoverable tool error, never an unhandled exception."""


@dataclass(frozen=True)
class ResolvedStream:
    """What yt-dlp resolved a page URL into: the direct media URL ffmpeg reads, plus
    the metadata the tool needs to pick a sampling mode and label the card."""

    media_url: str
    title: str
    is_live: bool
    duration_s: float | None
    webpage_url: str
    # yt-dlp's extractor name (e.g. "youtube") and the source's own id — surfaced so
    # the card can embed the provider's player (YouTube today) synced to the analysis,
    # instead of only a still. Empty for a provider we don't embed.
    provider: str = ""
    video_id: str = ""
    # The HTTP headers yt-dlp used to fetch this format (User-Agent, etc.). ffmpeg MUST
    # send these or a signed googlevideo URL — issued for a specific player client like
    # ANDROID_VR — returns 403 Forbidden on the larger windowed/audio reads (a single
    # frame's tiny read often slips through, which is why single mode worked and window
    # didn't). Empty for a source that needs no special headers.
    http_headers: dict[str, str] = field(default_factory=dict)
    # The audio leg when the selected format is a separate video + audio pair, with its own
    # headers; empty when `media_url` carries the audio itself.
    audio_url: str = ""
    audio_headers: dict[str, str] = field(default_factory=dict)
    # The best provider caption track yt-dlp surfaced in the SAME info dict (human
    # `subtitles` or the provider's ASR `automatic_captions`), or None when the source
    # carries none. When present the pipeline can fetch + parse it as the transcript and
    # skip whisper entirely — instant, whole-video, and (for json3) drift-free. Selected
    # at no extra resolve cost; USED only when the caption preference allows (jbrain.captions).
    caption: CaptionTrack | None = None
    # Channel/publish metadata yt-dlp already carries in the same single-video info dict,
    # kept for the external-source corpus row (the write-through) and its search results.
    # Dropped by the card path; empty/None for a source that omits them or a flat listing.
    channel_id: str = ""
    channel_name: str = ""
    upload_date: str = ""  # yt-dlp's YYYYMMDD string; parsed to published_at at persist time
    description: str = ""


@dataclass(frozen=True)
class StreamSample:
    """The sampled product handed to the shared caption→fuse→reduce core: the
    downscaled deduped frames (window-relative timestamps) and, best-effort, the
    window's audio as WAV bytes for whisper (empty when the media had no audio track
    or audio wasn't requested)."""

    frames: list[SampledFrame]
    audio_wav: bytes = b""


# The resolve_stream shape, injectable so the analyze_stream handler can be tested
# without yt-dlp or a real network (a fake resolver returns a ResolvedStream pointing
# at a local clip).
Resolver = Callable[..., ResolvedStream]


def ytdlp_available() -> bool:
    """Whether yt-dlp can be imported. It is a normal backend dependency, so this is
    effectively always true in a synced env — but the tool gates on it the same way
    it gates on ffmpeg, so a stripped deployment degrades gracefully (the sidecar is
    dropped from the registry) rather than erroring at call time."""
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        return False
    return True


def _js_runtimes() -> dict[str, dict[str, str]]:
    """yt-dlp's JS runtime config: the deno binary the `deno` wheel ships. YouTube gates
    its normal clients behind a JS challenge; without a runtime yt-dlp falls back to a
    degraded client whose media URLs googlevideo now answers 403 — the resolve still
    returns a title, so every analysis failed as "couldn't read anything" (2026-09-26).
    Pinning the path keeps it working off-PATH (tests, a bare `uv run`)."""
    try:
        from deno import find_deno_bin

        return {"deno": {"path": find_deno_bin()}}
    except Exception:  # noqa: BLE001 - no wheel/binary: yt-dlp's own PATH lookup is the fallback
        return {"deno": {}}


def resolve_stream(
    url: str, *, max_height: int = DEFAULT_MAX_HEIGHT, skip_guard: bool = False
) -> ResolvedStream:
    """Resolve a page/watch/live URL to a direct media URL with yt-dlp, then SSRF-guard
    the resolved host. Blocking (yt-dlp does network I/O) — the caller runs it off the
    event loop. `skip_guard` bypasses the host check for tests with no real network.
    Raises `StreamError` on an unresolvable URL or a non-public resolved target."""
    guard_public_host_or_stream(url, skip_dns=skip_guard)  # the INPUT URL must be public too
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover - env without the dep
        raise StreamError("stream resolution is unavailable (yt-dlp not installed)") from exc

    opts: Any = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "format": _FORMAT.format(h=max_height),
        "socket_timeout": _RESOLVE_TIMEOUT_S,
        "retries": 1,
        "extractor_retries": 1,
        "cachedir": False,
        "js_runtimes": _js_runtimes(),
        # Ask the extractor to surface caption tracks in the info dict (captions-first, #879).
        # We never download subtitle FILES (download=False), but recent yt-dlp only populates
        # `subtitles`/`automatic_captions` when they're requested — without these the info dict
        # came back caption-less on real YouTube and every video fell through to whisper.
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["en", "en-orig", "en-US", "en-GB"],
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - yt-dlp raises a wide, unstable set
        log.warning("stream.resolve_failed", error=repr(exc))
        raise StreamError("that URL couldn't be opened as a video stream") from exc

    resolved = _select_media(info, fallback_url=url)
    guard_public_host_or_stream(resolved.media_url, skip_dns=skip_guard)
    if resolved.audio_url:
        guard_public_host_or_stream(resolved.audio_url, skip_dns=skip_guard)
    return resolved


def guard_public_host_or_stream(url: str, *, skip_dns: bool) -> None:
    """Apply the shared SSRF guard, translating its `WebFetchError` into a
    `StreamError` so callers handle one error type. Kept a named function so the
    guard is unit-testable without a real resolve."""
    try:
        guard_public_host(url, skip_dns=skip_dns)
    except WebFetchError as exc:
        raise StreamError(str(exc)) from exc


@dataclass(frozen=True)
class ChannelVideo:
    """One video from a flat listing (a channel tab or a search) — ids + title only, no
    per-video resolve. The watch URL is derived from the id so it matches what a later
    `resolve_stream`/persist would key on. `live_status` is yt-dlp's (`is_live`,
    `is_upcoming`, `was_live`, or "" for a plain upload); `channel` is "" on a channel's own
    tab, where every entry is that channel's."""

    video_id: str
    title: str
    url: str
    live_status: str = ""
    channel: str = ""


# The channel-uploads lister, injectable so `check_channel` is testable without yt-dlp or a
# real network (a fake returns canned ChannelVideos).
ChannelLister = Callable[..., list["ChannelVideo"]]

#: YouTube's own "Live" search filter (the `sp` a results page carries once Live is picked).
_LIVE_FILTER = "EgJAAQ%3D%3D"
#: The channel pages that read as "what does it stream": its home, /live and /streams. Its
#: other tabs (videos, about, …) are not channel refs, so a fetch of one reads that page.
_CHANNEL_TABS = frozenset({"live", "streams", "featured"})
_YOUTUBE_SITE = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})


def valid_channel_id(channel_id: str) -> bool:
    """A yt-dlp channel id (`UC…`) or an `@handle` — never a URL. Whitelisted chars only, so
    it can't smuggle a path/scheme into the constructed listing URL."""
    cid = channel_id.strip()
    if not cid or len(cid) > 128:
        return False
    return all(c.isalnum() or c in "_-.@" for c in cid)


def channel_ref(link: str) -> str | None:
    """The channel a link or handle names, as `@handle` or a `UC…` id: `@NASA`,
    youtube.com/@NASA, its /live or /streams page, youtube.com/channel/UC…. None for anything
    else (a video, a search, another site), so a caller can tell a channel from a video."""
    link = link.strip()
    if link.startswith("@"):
        handle, _, tab = link.partition("/")
        if tab.strip("/") and tab.strip("/") not in _CHANNEL_TABS:
            return None
        return handle if valid_channel_id(handle) else None
    parsed = urlsplit(link if "//" in link else f"https://{link}")
    if (parsed.hostname or "").lower() not in _YOUTUBE_SITE:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    rest: list[str] = []
    if parts and parts[0].startswith("@"):
        ref, rest = parts[0], parts[1:]
    elif len(parts) >= 2 and parts[0] == "channel" and parts[1].startswith("UC"):
        ref, rest = parts[1], parts[2:]
    else:
        return None
    if rest and rest[0] not in _CHANNEL_TABS:
        return None
    return ref if valid_channel_id(ref) else None


def _channel_url(channel_id: str, tab: str) -> str:
    cid = channel_id.strip()
    if not valid_channel_id(cid):
        raise StreamError("that doesn't look like a channel id (expected a UC… id or @handle)")
    path = cid if cid.startswith("@") else f"channel/{cid}"
    return f"https://www.youtube.com/{path}/{tab}"


def flat_list(url: str, *, limit: int, skip_guard: bool = False) -> list[ChannelVideo]:
    """A YouTube listing page (a channel tab, a search) as its videos, by yt-dlp flat
    extraction: one page fetch, no per-video resolve, so it answers in about a second where a
    full resolve of the same page resolves every video on it. Blocking (yt-dlp does network
    I/O) — the caller runs it off the event loop. Raises `StreamError` when it can't be read."""
    guard_public_host_or_stream(url, skip_dns=skip_guard)
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover - env without the dep
        raise StreamError("YouTube listing is unavailable (yt-dlp not installed)") from exc

    opts: Any = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlistend": max(1, limit),
        "socket_timeout": _LIST_TIMEOUT_S,
        "retries": 1,
        "extractor_retries": 1,
        "cachedir": False,
        "js_runtimes": _js_runtimes(),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - yt-dlp raises a wide, unstable set
        log.warning("stream.list_failed", url=url, error=repr(exc))
        raise StreamError("that YouTube page couldn't be listed") from exc

    out: list[ChannelVideo] = []
    for entry in (info or {}).get("entries") or []:
        vid = str((entry or {}).get("id") or "")
        if not vid:
            continue
        out.append(
            ChannelVideo(
                video_id=vid,
                title=str(entry.get("title") or ""),
                url=f"https://www.youtube.com/watch?v={vid}",
                live_status=str(entry.get("live_status") or ""),
                channel=str(entry.get("channel") or entry.get("uploader") or ""),
            )
        )
        if len(out) >= limit:
            break
    return out


def list_channel_uploads(
    channel_id: str, *, limit: int = 10, skip_guard: bool = False
) -> list[ChannelVideo]:
    """A channel's most recent uploads. `channel_id` is a validated id/@handle, never a URL.
    Blocking; raises `StreamError` on an invalid id or an unlistable channel."""
    return flat_list(_channel_url(channel_id, "videos"), limit=limit, skip_guard=skip_guard)


def list_channel_streams(
    channel_id: str, *, limit: int = 15, skip_guard: bool = False
) -> list[ChannelVideo]:
    """A channel's streams tab, newest first: what is live now and upcoming, then its past
    broadcasts, each marked by `live_status`. Blocking; raises `StreamError`."""
    return flat_list(_channel_url(channel_id, "streams"), limit=limit, skip_guard=skip_guard)


def search_live(query: str, *, limit: int = 10, skip_guard: bool = False) -> list[ChannelVideo]:
    """Videos live now that match `query`, from YouTube's search with its Live filter, each
    with its channel's name, so a name that fits more than one channel ("NASA space flight":
    NASA, NASASpaceflight) shows both. Blocking; raises `StreamError`."""
    words = " ".join(query.split())[:200]
    if not words:
        raise StreamError("nothing to search for")
    url = f"https://www.youtube.com/results?search_query={quote_plus(words)}&sp={_LIVE_FILTER}"
    return flat_list(url, limit=limit, skip_guard=skip_guard)


@dataclass(frozen=True)
class VideoMeta:
    """One upload's listing metadata — enough to judge whether it's worth analyzing (style,
    length, recency, format) WITHOUT resolving media formats or downloading anything. Every
    field is best-effort: a captionless/private/geoblocked upload may resolve none of them.

    `was_live` flags a finished livestream VOD (a broadcast re-upload, often multi-hour) vs a
    produced upload. `aspect_ratio` (width/height) distinguishes a vertical Short (< 1) from a
    landscape 16:9 episode (~1.78) — there is no dedicated is-short flag in yt-dlp's info."""

    duration_s: int | None = None
    published_at: datetime | None = None
    description: str = ""
    was_live: bool = False
    aspect_ratio: float | None = None


# The per-video metadata resolver, injectable so `check_channel` is testable without yt-dlp
# or a real network (a fake maps a video id to a canned VideoMeta or None).
VideoMetaResolver = Callable[..., "VideoMeta | None"]


def _video_published(info: Any) -> datetime | None:
    """A tz-aware UTC publish time from yt-dlp's `timestamp` (unix, precise) or, failing that,
    its date-only `upload_date` (YYYYMMDD). None when neither is present."""
    ts = info.get("timestamp")
    if isinstance(ts, (int, float)) and ts > 0:
        return datetime.fromtimestamp(float(ts), UTC)
    ud = str(info.get("upload_date") or "")
    if len(ud) == 8 and ud.isdigit():
        return datetime(int(ud[:4]), int(ud[4:6]), int(ud[6:8]), tzinfo=UTC)
    return None


def _was_live(info: Any) -> bool:
    """Whether an upload was originally a livestream (now a VOD). Prefers the explicit
    `was_live` bool, else reads `live_status` (`was_live`/`post_live` = a finished broadcast)."""
    if info.get("was_live"):
        return True
    return str(info.get("live_status") or "") in {"was_live", "post_live"}


def _aspect_ratio(info: Any) -> float | None:
    """width/height for the upload — yt-dlp's `aspect_ratio` when present, else derived from
    `width`/`height`. < 1 is a vertical (Short-shaped) video; ~1.78 is landscape 16:9."""
    ar = info.get("aspect_ratio")
    if isinstance(ar, (int, float)) and ar > 0:
        return float(ar)
    w, h = info.get("width"), info.get("height")
    if isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0:
        return w / h
    return None


def resolve_channel_video_meta(video_id: str, *, skip_guard: bool = False) -> VideoMeta | None:
    """Resolve ONE upload's duration/publish-time/description via yt-dlp, without selecting a
    media format (metadata only — far cheaper than a full `resolve_stream`, no download). The
    constructed watch URL is SSRF-guarded like every other outbound leg. Best-effort: returns
    None if the video can't be resolved, so one bad upload never sinks a whole channel listing.
    Blocking (yt-dlp does network I/O) — the caller runs it off the event loop."""
    url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        guard_public_host_or_stream(url, skip_dns=skip_guard)
    except StreamError:
        return None
    try:
        import yt_dlp
    except ImportError:  # pragma: no cover - env without the dep
        return None

    opts: Any = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
        "socket_timeout": _RESOLVE_TIMEOUT_S,
        "retries": 1,
        "extractor_retries": 1,
        "cachedir": False,
        "js_runtimes": _js_runtimes(),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 - yt-dlp raises a wide, unstable set
        log.warning("stream.video_meta_failed", video_id=video_id, error=repr(exc))
        return None
    if not info:
        return None
    dur = info.get("duration")
    return VideoMeta(
        duration_s=int(dur) if isinstance(dur, (int, float)) and dur > 0 else None,
        published_at=_video_published(info),
        description=str(info.get("description") or ""),
        was_live=_was_live(info),
        aspect_ratio=_aspect_ratio(info),
    )


def _select_media(info: Any, *, fallback_url: str) -> ResolvedStream:
    """Turn yt-dlp's info dict into a `ResolvedStream`. With `noplaylist` a single
    video is expected, but a URL that still resolves to a playlist yields `entries`;
    take the first playable one. The direct media URL is the selected format's
    top-level `url`, or the first `requested_formats` entry (the video leg) when the
    selection merged separate A/V tracks. `info` is yt-dlp's untyped `_InfoDict`."""
    if not info:
        raise StreamError("that URL didn't resolve to any playable video")
    entries = info.get("entries")
    if entries:
        playable = [e for e in entries if e]
        if not playable:
            raise StreamError("that URL resolved to an empty playlist")
        info = playable[0]

    media_url = info.get("url")
    headers = info.get("http_headers") or {}
    audio_url, audio_headers = "", {}
    if not media_url:
        formats = info.get("requested_formats") or []
        if formats and formats[0].get("url"):
            media_url = formats[0]["url"]
            # Prefer the selected format's own headers over the top-level ones.
            headers = formats[0].get("http_headers") or headers
            audio = next((f for f in formats[1:] if f.get("url")), None)
            if audio is not None and formats[0].get("acodec") == "none":
                audio_url = str(audio["url"])
                audio_headers = audio.get("http_headers") or headers
    if not media_url:
        raise StreamError("that video had no directly-readable media URL")

    duration = info.get("duration")
    caption = select_caption(info)
    # Diagnostic breadcrumb for the captions-first path: records what the extractor surfaced vs
    # what got picked, so a "why did this whisper?" question is answerable from one log line
    # (no track surfaced → extractor/opts problem; surfaced-but-unpicked → select_caption bug).
    log.info(
        "stream.caption_select",
        subs=sorted((info.get("subtitles") or {}).keys())[:6],
        auto=sorted((info.get("automatic_captions") or {}).keys())[:6],
        picked=(f"{caption.kind}:{caption.lang}" if caption else None),
    )
    return ResolvedStream(
        media_url=str(media_url),
        title=str(info.get("title") or info.get("webpage_url") or fallback_url),
        is_live=bool(info.get("is_live")),
        duration_s=float(duration) if isinstance(duration, (int, float)) and duration > 0 else None,
        webpage_url=str(info.get("webpage_url") or fallback_url),
        provider=str(info.get("extractor") or "").lower(),
        video_id=str(info.get("id") or ""),
        http_headers={str(k): str(v) for k, v in dict(headers).items()},
        audio_url=audio_url,
        audio_headers={str(k): str(v) for k, v in dict(audio_headers).items()},
        caption=caption,
        channel_id=str(info.get("channel_id") or info.get("uploader_id") or ""),
        channel_name=str(info.get("channel") or info.get("uploader") or ""),
        upload_date=str(info.get("upload_date") or ""),
        description=str(info.get("description") or ""),
    )


def _looks_black(frames: list[SampledFrame]) -> bool:
    """Whether a single grab is effectively black (a fade/scene-cut artifact). Empty is
    NOT black — a decode miss is a different failure and must not trigger a retry that
    replaces a good frame with nothing. Best-effort: an unmeasurable JPEG reads as
    not-black (a real frame we simply couldn't score)."""
    if not frames:
        return False
    try:
        with Image.open(io.BytesIO(frames[0].jpeg)) as img:
            mean = ImageStat.Stat(img.convert("L")).mean[0]
    except Exception:  # noqa: BLE001 - a measurement failure is not "black"
        return False
    return mean <= _BLACK_LUMA_THRESHOLD


async def sample_stream(
    resolved: ResolvedStream,
    *,
    frames: int = 8,
    window_s: float = DEFAULT_WINDOW_S,
    seek_s: float = 0.0,
    want_audio: bool = False,
    longest_edge: int = DEFAULT_LONGEST_EDGE,
    dedup_distance: int = DEFAULT_DEDUP_DISTANCE,
) -> StreamSample:
    """Sample ≤ `frames` downscaled, deduped JPEG frames from a bounded window of the
    resolved media, plus (best-effort) that window's audio as WAV when `want_audio`.

    `frames <= 1` is the single-grab fast path (one still, no fps filter). For a VOD
    the window starts at `seek_s`; a live stream ignores `seek_s` and reads from the
    live edge. Timestamps are window-relative (ms from the window start) so frames and
    the transcript segment align on one timeline. Returns empty frames (never raises)
    when ffmpeg reads nothing decodable; audio is empty when the media had no audio
    track or the audio leg failed — the caller degrades to frames-only, exactly like
    the attachment path without whisper."""
    if not ffmpeg_available():
        log.info("stream.sample_skipped", reason="ffmpeg unavailable")
        return StreamSample(frames=[])

    frames = max(1, min(frames, MAX_FRAMES))
    window = max(0.0, min(window_s, MAX_WINDOW_S))
    seek = 0.0 if resolved.is_live else max(0.0, seek_s)

    with tempfile.TemporaryDirectory(prefix="jbrain-stream-") as tmp:
        tmpdir = Path(tmp)
        # The audio leg reads the same window ALONGSIDE the frames, not after them. A live
        # window is read in real time, so back to back a 2-minute listen took 4 minutes of
        # capture, and its audio was the next two minutes rather than the ones the frames
        # show (owner, 2026-12-22).
        audio_leg = (
            asyncio.ensure_future(
                _extract_audio(*_audio_source(resolved), tmpdir, window=window, seek=seek)
            )
            if want_audio
            else None
        )
        try:
            sampled = await _extract_frames(
                resolved.media_url,
                tmpdir,
                frames=frames,
                window=window,
                seek=seek,
                longest_edge=longest_edge,
                headers=resolved.http_headers,
            )
            # Single-grab hardening: a precise grab can land on a black fade/scene-cut frame;
            # retry once a beat later and prefer a non-black result, so a transient artifact
            # isn't reported as "the video is black." One extra grab at most (single mode only).
            if frames <= 1 and _looks_black(sampled):
                retry = await _extract_frames(
                    resolved.media_url,
                    tmpdir,
                    frames=1,
                    window=window,
                    seek=seek + _BLACK_RETRY_DELTA_S,
                    longest_edge=longest_edge,
                    headers=resolved.http_headers,
                )
                if retry and not _looks_black(retry):
                    sampled = retry
            deduped = dedup_frames(sampled, distance=dedup_distance)
            audio = await audio_leg if audio_leg is not None else b""
        finally:
            # A Stop (cancel) or a frames-leg crash must not leave the audio ffmpeg running
            # against a temp dir that is about to be removed.
            if audio_leg is not None and not audio_leg.done():
                audio_leg.cancel()
                await asyncio.gather(audio_leg, return_exceptions=True)
    return StreamSample(frames=deduped, audio_wav=audio)


def _full_frame_count(frames: int, interval_s: float, duration: float) -> int:
    """How many stills to grab across a whole VOD. With `interval_s` (> 0) the owner asked
    for a DENSITY — one frame every `interval_s` seconds — so the count scales with the
    video's length (a frame every 30 s of a 20-min video ≈ 40; a frame every 2 s of a
    15-min video ≈ 448), bounded by MAX_FULL_FRAMES so a fine density is honored on a
    normal-length video rather than silently coarsened. Without it, the flat `frames`
    total applies (bounded by MAX_FRAMES)."""
    if interval_s > 0:
        return max(1, min(round(duration / interval_s), MAX_FULL_FRAMES))
    return max(1, min(frames, MAX_FRAMES))


async def sample_stream_full(
    resolved: ResolvedStream,
    *,
    frames: int = DEFAULT_FULL_FRAMES,
    interval_s: float = 0.0,
    want_audio: bool = False,
    longest_edge: int = DEFAULT_LONGEST_EDGE,
    dedup_distance: int = DEFAULT_DEDUP_DISTANCE,
) -> StreamSample:
    """Sample stills spread evenly across a whole finite video — the analyze_video "cover
    the clip" shape, for the "analyze this YouTube video" case. Count is either a flat
    `frames` total OR, when `interval_s` (> 0) is given, a density — one frame every
    `interval_s` seconds (frames-per-minute), so a long video gets proportional coverage
    (bounded by MAX_FULL_FRAMES).

    Each frame is a fast discrete `-ss` seek-grab at the midpoint of its even bucket,
    stamped at its true offset; the set is then deduped. Audio (when `want_audio`) is
    the whole track as WAV, but only when the video is short enough to transcribe
    in-turn (`MAX_FULL_AUDIO_S`) — a longer video returns frames-only. Refuses a live
    stream or a video of unknown duration (use window mode there). Returns empty
    frames (never raises for a decode miss)."""
    if resolved.is_live or not resolved.duration_s:
        raise StreamError("full analysis needs a finite video — use window mode for a live stream")
    if not ffmpeg_available():
        log.info("stream.sample_skipped", reason="ffmpeg unavailable")
        return StreamSample(frames=[])

    duration = resolved.duration_s
    count = _full_frame_count(frames, interval_s, duration)
    with tempfile.TemporaryDirectory(prefix="jbrain-stream-") as tmp:
        tmpdir = Path(tmp)
        sampled: list[SampledFrame] = []
        for i in range(count):
            at = duration * (i + 0.5) / count  # midpoint of each even bucket
            jpeg = await _grab_one(
                resolved.media_url,
                tmpdir,
                at=at,
                longest_edge=longest_edge,
                headers=resolved.http_headers,
            )
            if jpeg is not None:
                sampled.append(SampledFrame(timestamp_ms=int(at * 1000), jpeg=jpeg))
        deduped = dedup_frames(sampled, distance=dedup_distance)
        audio = b""
        if want_audio and duration <= MAX_FULL_AUDIO_S:
            audio = await _extract_audio(
                *_audio_source(resolved), tmpdir, window=duration, seek=0.0
            )
    return StreamSample(frames=deduped, audio_wav=audio)


async def native_stream_clip(resolved: ResolvedStream, *, max_seconds: float, fps: float) -> bytes:
    """The first `max_seconds` of a finite resolved video, transcoded for the native video path
    with the same input guard, headers and stall timeout as every other read of it. Raises
    `TranscodeError` (ffmpeg failure, stall, nothing produced)."""
    input_args = [
        "-rw_timeout",
        str(_RW_TIMEOUT_US),
        *_input_guard_args(resolved.media_url),
        *_header_args(resolved.http_headers),
    ]
    return await transcode_for_native_video(
        resolved.media_url, max_seconds=max_seconds, fps=fps, input_args=input_args
    )


def _input_guard_args(media_url: str) -> list[str]:
    """ffmpeg input args restricting a URL to network protocols only (`_URL_PROTOCOLS`),
    so a crafted manifest can't reach a `file:`/`pipe:`/`concat:`/`data:` target. A
    local file path (tests pass one as the media URL) is left unrestricted — the
    whitelist would otherwise bar the `file` protocol it needs."""
    if media_url.startswith(("http://", "https://")):
        return ["-protocol_whitelist", _URL_PROTOCOLS]
    return []


def _header_args(headers: dict[str, str]) -> list[str]:
    """ffmpeg input args carrying yt-dlp's request headers — the User-Agent via
    `-user_agent` and the rest as CRLF-joined `-headers` — so ffmpeg fetches a signed
    googlevideo URL with the same identity yt-dlp resolved it under. Without this a
    windowed/audio read of an ANDROID_VR-client URL 403s. Empty (a local file / no
    headers) adds nothing."""
    if not headers:
        return []
    args: list[str] = []
    ua = next((v for k, v in headers.items() if k.lower() == "user-agent"), "")
    extra = "".join(f"{k}: {v}\r\n" for k, v in headers.items() if k.lower() != "user-agent")
    if ua:
        args += ["-user_agent", ua]
    if extra:
        args += ["-headers", extra]
    return args


async def _grab_one(
    media_url: str, tmpdir: Path, *, at: float, longest_edge: int, headers: dict[str, str]
) -> bytes | None:
    """One fast frame at offset `at` via input seek (`-ss` before `-i`), or None on a
    decode miss. Bounded by the same per-read and wall-clock timeouts as the window
    pass, so a stalled host can't hang the grab; the ffmpeg leg is cancel-safe."""
    out = tmpdir / f"grab_{int(at * 1000):09d}.jpg"
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-rw_timeout",
        str(_RW_TIMEOUT_US),
        *_input_guard_args(media_url),
        *_header_args(headers),
        "-ss",
        f"{at:.3f}",
        "-i",
        media_url,
        "-frames:v",
        "1",
        "-vf",
        f"scale='min({longest_edge},iw)':-2",
        "-q:v",
        "3",
        str(out),
    ]
    try:
        rc, _, _ = await run_media_proc(cmd, timeout_s=_FFMPEG_SLACK_S)
    except (OSError, TimeoutError) as exc:
        log.info("stream.grab_failed", at=round(at, 2), error=str(exc))
        return None
    if rc != 0:
        log.info("stream.grab_failed", at=round(at, 2), rc=rc)
        return None
    try:
        return out.read_bytes()
    except OSError:
        return None


async def _extract_frames(
    media_url: str,
    tmpdir: Path,
    *,
    frames: int,
    window: float,
    seek: float,
    longest_edge: int,
    headers: dict[str, str],
) -> list[SampledFrame]:
    """Run one bounded ffmpeg pass over the media window, returning window-relative
    stamped JPEGs. A single frame skips the fps filter (grab one still); a multi-frame
    window spreads `frames` evenly across it via `fps = frames / window`."""
    pattern = tmpdir / "frame_%05d.jpg"
    scale = f"scale='min({longest_edge},iw)':-2"  # never upscale; codec-safe even height
    single = frames <= 1 or window <= 0
    fps = 1.0 if single else max(frames / window, 0.02)
    vf = scale if single else f"fps={fps:.6f},{scale}"

    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-rw_timeout", str(_RW_TIMEOUT_US)]
    cmd += _input_guard_args(media_url)
    cmd += _header_args(headers)
    if single:
        # Hybrid seek (see _SINGLE_SEEK_PREROLL_S): a fast input seek to just before the
        # target, then a short accurate output seek that decodes the runway to it — so a
        # precise grab lands a fully-decoded frame, never a pre-keyframe/black artifact,
        # while staying fast (it never decodes from t=0).
        fast = max(0.0, seek - _SINGLE_SEEK_PREROLL_S)
        if fast > 0:
            cmd += ["-ss", f"{fast:.3f}"]  # input seek (before -i): jump to prior keyframe
        cmd += ["-i", media_url]
        if seek > fast:
            cmd += ["-ss", f"{seek - fast:.3f}"]  # output seek (after -i): decode runway
        cmd += ["-vf", vf, "-frames:v", "1", "-q:v", "3", str(pattern)]
    else:
        if seek > 0:
            cmd += ["-ss", f"{seek:.3f}"]  # input seek (before -i): fast, VOD only
        cmd += ["-i", media_url]
        if window > 0:
            cmd += ["-t", f"{window:.3f}"]
        cmd += ["-vf", vf, "-vsync", "vfr", "-frames:v", str(frames), "-q:v", "3", str(pattern)]

    timeout = int(window + _FFMPEG_SLACK_S) if not single else _FFMPEG_SLACK_S
    try:
        rc, _, stderr = await run_media_proc(cmd, timeout_s=timeout)
    except (OSError, TimeoutError) as exc:  # timeout / spawn failure
        log.warning("stream.frames_failed", error=str(exc))
        return []
    if rc != 0:
        log.warning("stream.frames_failed", stderr=stderr.decode("utf-8", "replace")[-500:])
        return []

    paths = _sorted_jpegs(tmpdir)
    out: list[SampledFrame] = []
    for i, p in enumerate(paths):
        seconds = 0.0 if single else i / fps
        out.append(SampledFrame(timestamp_ms=int(seconds * 1000), jpeg=p.read_bytes()))
    return out


def _audio_source(resolved: ResolvedStream) -> tuple[str, dict[str, str]]:
    """The URL and headers the audio pass reads: the separate audio leg when there is one."""
    if resolved.audio_url:
        return resolved.audio_url, resolved.audio_headers
    return resolved.media_url, resolved.http_headers


async def _extract_audio(
    media_url: str, headers: dict[str, str], tmpdir: Path, *, window: float, seek: float
) -> bytes:
    """Best-effort: pull the window's audio as 16 kHz mono WAV (whisper's native shape)
    with a second bounded ffmpeg pass. Returns b"" when the media has no audio track or
    the pass fails — the caller then runs frames-only. A window of 0 grabs nothing."""
    if window <= 0:
        return b""
    out = tmpdir / "audio.wav"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-rw_timeout", str(_RW_TIMEOUT_US)]
    cmd += _input_guard_args(media_url)
    cmd += _header_args(headers)
    if seek > 0:
        cmd += ["-ss", f"{seek:.3f}"]
    cmd += [
        "-i",
        media_url,
        "-t",
        f"{window:.3f}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-f",
        "wav",
        str(out),
    ]
    try:
        rc, _, stderr = await run_media_proc(cmd, timeout_s=int(window + _FFMPEG_SLACK_S))
    except (OSError, TimeoutError) as exc:
        log.info("stream.audio_failed", error=str(exc))
        return b""
    if rc != 0:
        # The code alone (234, EINVAL) does not say the input had no audio stream; stderr does.
        tail = _SIGNED_QUERY.sub("?…", stderr.decode("utf-8", "replace"))[-500:]
        log.info("stream.audio_failed", rc=rc, stderr=tail)
        return b""
    try:
        data = out.read_bytes()
    except OSError:
        return b""
    # A header-only WAV (no samples) is ~44 bytes — treat as "no audio", not a clip.
    return data if len(data) > 44 else b""
