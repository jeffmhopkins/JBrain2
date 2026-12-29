"""The soundtrack's master out, as the audio data a page's reactions read.

The api analyzes each song once when it is gathered, and that analysis is in the song's own
time. A page that plays the soundtrack once from 0 s can read it as is. Any other page sounds
different from it: a second song after the first, a song played again to fill a longer video,
narration over it, a crossfade the mix moved. Read from the first song's data alone, the
spectrum froze on that song's last frame from the moment it ended (owner, 2026-12-29: two
takes of a song back to back, the bars dead through the second one).

So the build mixes every `<audio>` element the page plays, as the mix (`video.mix`) left it,
into one mono signal and analyzes that: one master out that every element feeds, which is what
the viewer hears. Beats, bars and sung lines are laid out from each song's own analysis rather
than found again in the mix, so a song keeps its exact grid through a join with another tempo.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import json
import math
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import structlog

from jbrain.storage import BlobStore
from jbrain.video import audio_data, mix, page_root

log = structlog.get_logger(__name__)

# The last few masters, by what went into them: check_video builds the same project again for
# each set of stills, and a 7-minute master is seconds of ffmpeg and numpy each time.
_CACHE: OrderedDict[str, bytes] = OrderedDict()
_CACHE_SIZE = 8
# Within this a play counts as starting at 0 s, or at its file's top.
_AT_ZERO_S = 0.05
_JS_PREFIX = b"window.__audio="


@dataclass(frozen=True)
class Play:
    """One `<audio>` element as the renderer plays it, in composition seconds."""

    src: str
    start: float
    length: float | None
    media_start: float
    rate: float
    volume: float
    lane: tuple[tuple[float, float], ...]  # (clip seconds, linear gain)
    fade_in: float
    fade_out: float

    def end(self, file_s: float) -> float:
        """Where it stops: its length, or as far as its file runs."""
        runs = max(0.0, file_s - self.media_start) / self.rate
        return self.start + (runs if self.length is None else min(self.length, runs))


def _float(value: object, default: float) -> float:
    try:
        out = float(str(value).strip()) if value is not None else default
    except ValueError:
        return default
    return out if math.isfinite(out) else default


def _lane(raw: str | None) -> tuple[tuple[float, float], ...]:
    """The volume lane of a `data-automation` chain, as `mix.lane_points` writes it."""
    if not raw:
        return ()
    try:
        chain = json.loads(raw)
        lanes = [la for la in chain.get("lanes", []) if la.get("target") == "volume"]
        points = lanes[0]["points"] if lanes else []
        return tuple((float(p["t"]), float(p["v"])) for p in points)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return ()


def plays(page: str) -> list[Play]:
    """Every `<audio>` element inside the page's root that plays at all."""
    out: list[Play] = []
    for a in mix.audio_attrs(page):
        src = a.get("src", "")
        length = _float(a.get("data-duration"), -1.0)
        volume = max(0.0, _float(a.get("data-volume"), 1.0))
        if not src or volume <= 0 or length == 0:
            continue
        out.append(
            Play(
                src=src,
                start=max(0.0, _float(a.get("data-start"), 0.0)),
                length=length if length > 0 else None,
                media_start=max(
                    0.0,
                    _float(a.get("data-media-start") or a.get("data-playback-start"), 0.0),
                ),
                rate=min(4.0, max(0.25, _float(a.get("data-playback-rate"), 1.0))),
                volume=volume,
                lane=_lane(a.get("data-automation")),
                fade_in=max(0.0, _float(a.get("data-fade-in"), 0.0)),
                fade_out=max(0.0, _float(a.get("data-fade-out"), 0.0)),
            )
        )
    return out


def is_plain(found: Sequence[Play], track_src: str) -> bool:
    """Whether the page plays the soundtrack once, from 0 s and from its top, and nothing
    else: then the song's own analysis already is the master, and is kept."""
    if len(found) != 1:
        return False
    p = found[0]
    return (
        p.src == track_src
        and p.start < _AT_ZERO_S
        and p.media_start < _AT_ZERO_S
        and abs(p.rate - 1.0) < 1e-6
    )


def _gain(p: Play, n: int) -> np.ndarray:
    """The gain over a play's `n` samples: its volume, its lane, and its fades."""
    t = np.arange(n, dtype=np.float64) / audio_data.RATE
    gain = np.full(n, p.volume, dtype=np.float64)
    if p.lane:
        times = np.array([pt[0] for pt in p.lane])
        values = np.array([pt[1] for pt in p.lane])
        gain *= np.interp(t, times, values)
    span = n / audio_data.RATE
    if p.fade_in > 0:
        gain *= np.clip(t / p.fade_in, 0.0, 1.0)
    if p.fade_out > 0:
        gain *= np.clip((span - t) / p.fade_out, 0.0, 1.0)
    return gain


def mixdown(found: Sequence[Play], pcm: Mapping[str, np.ndarray], seconds: float) -> np.ndarray:
    """The plays summed into one mono signal at `audio_data.RATE`, `seconds` long."""
    rate = audio_data.RATE
    total = max(1, round(min(seconds, audio_data.MAX_SECONDS) * rate))
    out = np.zeros(total, dtype=np.float64)
    for p in found:
        x = pcm.get(p.src)
        if x is None or not len(x):
            continue
        at = round(p.start * rate)
        if at >= total:
            continue
        end = round(p.end(len(x) / rate) * rate)
        n = min(end, total) - at
        if n <= 0:
            continue
        first = p.media_start * rate
        if abs(p.rate - 1.0) < 1e-6:
            a = round(first)
            seg = x[a : a + n].astype(np.float64)
        else:
            where = first + np.arange(n, dtype=np.float64) * p.rate
            seg = np.interp(where, np.arange(len(x), dtype=np.float64), x)
        n = len(seg)
        out[at : at + n] += seg * _gain(p, n)
    return out.astype(np.float32)


def _owned(found: Sequence[Play], lengths: Mapping[str, float]) -> list[tuple[Play, float, float]]:
    """Each play with the composition seconds it speaks for in the beat grid and the sung
    lines: all of itself, except that two overlapping plays (a crossfade) hand over halfway
    through the overlap, so a grid never doubles up across a join."""
    ordered = sorted((p for p in found if p.src in lengths), key=lambda p: (p.start, p.media_start))
    spans = [[p, p.start, p.end(lengths[p.src])] for p in ordered]
    for prev, nxt in zip(spans, spans[1:], strict=False):
        if nxt[1] < prev[2]:
            middle = (nxt[1] + prev[2]) / 2
            prev[2], nxt[1] = middle, max(nxt[1], middle)
    return [(s[0], s[1], s[2]) for s in spans if s[2] > s[1]]


def _placed(times: Sequence[float], p: Play, lo: float, hi: float) -> list[float]:
    """File-time marks moved to where `p` plays them, kept inside [lo, hi)."""
    out: list[float] = []
    for t in times:
        at = p.start + (float(t) - p.media_start) / p.rate
        if lo - 1e-6 <= at < hi - 1e-6:
            out.append(round(at, 4))
    return out


def _floats(value: object) -> list[float]:
    if not isinstance(value, list):
        return []
    out: list[float] = []
    for v in value:
        with contextlib.suppress(TypeError, ValueError):
            out.append(float(v))
    return out


def grid(
    owned: Sequence[tuple[Play, float, float]], songs: Mapping[str, Mapping[str, Any]]
) -> tuple[list[float], list[float], float]:
    """The beats, the bar starts and how sure the bars are, laid out from each song's own
    analysis as the page plays it. The bars are as sure as the least sure song."""
    beats: list[float] = []
    bars: list[float] = []
    sure: list[float] = []
    for p, lo, hi in owned:
        song = songs.get(p.src)
        if song is None:
            continue
        mine = _placed(_floats(song.get("beats")), p, lo, hi)
        if not mine:
            continue
        beats += mine
        bars += _placed(_floats(song.get("downbeats")), p, lo, hi)
        sure.append(_float(song.get("downbeat_confidence"), 0.0))
    return beats, bars, (min(sure) if sure else 0.0)


def lyrics_in(
    owned: Sequence[tuple[Play, float, float]], sung: Mapping[str, Sequence[Mapping[str, Any]]]
) -> list[dict[str, Any]]:
    """Each song's sung lines where the page plays them; a line belongs to the play its start
    falls in."""
    out: list[dict[str, Any]] = []
    for p, lo, hi in owned:
        for line in sung.get(p.src, ()):
            start, end = line.get("start"), line.get("end")
            if not isinstance(start, int | float) or not isinstance(end, int | float):
                continue
            placed = _placed([float(start)], p, lo, hi)
            if not placed:
                continue
            at = placed[0]
            out.append(
                {
                    **line,
                    "start": at,
                    "end": round(at + (float(end) - float(start)) / p.rate, 4),
                }
            )
    out.sort(key=lambda line: line["start"])
    return out


def read_lyrics(js: bytes) -> list[dict[str, Any]]:
    """The sung lines a song's `audio-data.js` carries (`audio_data.to_js`)."""
    text = js.strip()
    if not text.startswith(_JS_PREFIX):
        return []
    try:
        data = json.loads(text[len(_JS_PREFIX) :].rstrip(b";"))
    except ValueError:
        return []
    found = data.get("lyrics") if isinstance(data, dict) else None
    return [line for line in found if isinstance(line, dict)] if isinstance(found, list) else []


def _songs(manifest: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    """The chat's songs by the src a page plays them as."""
    out: dict[str, Mapping[str, Any]] = {}
    for song in [manifest.get("track"), *(manifest.get("more_tracks") or [])]:
        if isinstance(song, dict) and isinstance(song.get("name"), str):
            out[f"assets/{song['name']}"] = song
    return out


def _key(found: Sequence[Play], files: Mapping[str, bytes], songs: Mapping[str, Any]) -> str:
    h = hashlib.sha256()
    h.update(repr(sorted(found, key=repr)).encode())
    for src in sorted({p.src for p in found}):
        h.update(src.encode())
        h.update(hashlib.sha256(files[src]).digest())
    h.update(json.dumps(songs, sort_keys=True, default=str).encode())
    return h.hexdigest()


async def master_data(
    page: str,
    manifest: Mapping[str, Any] | None,
    files: Mapping[str, bytes],
    blobs: BlobStore,
    *,
    stored: Mapping[str, tuple[str, Path]] | None = None,
) -> bytes | None:
    """`audio/audio-data.js` for the page's master out, or None when the soundtrack's own
    analysis already is it (or the master could not be made, which keeps that analysis)."""
    track = (manifest or {}).get("track")
    if not isinstance(track, dict) or not isinstance(track.get("name"), str):
        return None
    found = [p for p in plays(page) if p.src in files]
    if not found or is_plain(found, f"assets/{track['name']}"):
        return None
    songs = _songs(manifest or {})
    key = _key(found, files, songs)
    if (hit := _CACHE.get(key)) is not None:
        _CACHE.move_to_end(key)
        return hit
    try:
        hint = _float(track.get("bpm"), 0.0) or None
        out = await _make(page, found, files, songs, blobs, stored or {}, hint)
    except audio_data.AudioDataError as exc:
        log.warning("video.master_failed", error=str(exc))
        return None
    _CACHE[key] = out
    while len(_CACHE) > _CACHE_SIZE:
        _CACHE.popitem(last=False)
    return out


async def _make(
    page: str,
    found: Sequence[Play],
    files: Mapping[str, bytes],
    songs: Mapping[str, Mapping[str, Any]],
    blobs: BlobStore,
    stored: Mapping[str, tuple[str, Path]],
    hint: float | None,
) -> bytes:
    pcm: dict[str, np.ndarray] = {}
    for src in dict.fromkeys(p.src for p in found):
        # ffmpeg reads a stored file in place rather than a copy staged from memory.
        source: bytes | Path = stored[src][1] if src in stored else files[src]
        pcm[src] = await audio_data.decode_async(source)
    lengths = {src: len(x) / audio_data.RATE for src, x in pcm.items()}
    root = page_root.find_root(page)
    seconds = (root.seconds() if root else None) or max(p.end(lengths[p.src]) for p in found)
    signal = mixdown(found, pcm, seconds)
    analysis = await asyncio.to_thread(audio_data.analyze_samples, signal, bpm_hint=hint)
    owned = _owned([p for p in found if p.src in songs], lengths)
    beats, bars, sure = grid(owned, songs)
    if len(beats) >= 2:
        # The tempo the songs play at, by their own beats: one figure for a page whose songs
        # differ only by a hair, and the middle one where they differ more.
        bpm = 60.0 / float(np.median(np.diff(beats)))
        analysis = dataclasses.replace(
            analysis,
            bpm=round(bpm, 3),
            beats=beats,
            downbeats=bars,
            downbeat_confidence=round(sure, 3),
        )
    sung: dict[str, list[dict[str, Any]]] = {}
    for src, song in songs.items():
        sha = song.get("audio_data_sha256")
        if isinstance(sha, str) and song.get("lyric_lines"):
            with contextlib.suppress(FileNotFoundError, OSError):
                sung[src] = read_lyrics(await blobs.get(sha))
    log.info(
        "video.master",
        plays=len(found),
        seconds=round(seconds, 1),
        beats=len(analysis.beats),
        sung=sum(len(v) for v in sung.values()),
    )
    return audio_data.to_js(analysis, lyrics_in(owned, sung) or None)
