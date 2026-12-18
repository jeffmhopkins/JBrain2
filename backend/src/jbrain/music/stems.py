"""Stems: one instrument out of the exact take, and a mixer (docs/plans/YUE2_MUSIC_PLAN.md §6b,
Y5; owner, 2026-12-18: "Both: prompt edit and stems").

A take is split once, by the `stems` sidecar (Demucs `htdemucs` on the CPU), into vocals,
drums, bass and other. A mix is the original minus what the owner turned down:
`original + Σ (gain − 1) × stem`. With every gain at 1 that is the original sample for sample,
and dropping the drums subtracts only the drums, so whatever the four stems missed stays in the
take rather than vanishing with a re-summed four.

The split goes to the sidecar as the api's own decode of the track, and comes back at the same
rate and length, so a stem lines up with the samples it is subtracted from; an MP3 decoded by
two different libraries can disagree on its start by its encoder delay, which would turn a
subtraction into a flam. Bytes go through the `BlobStore` (rule 2); the row writes run on the
caller's RLS-scoped session (rule 3). No LLM call.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import zipfile
from collections.abc import Callable, Mapping
from typing import Any, Final

import httpx
import numpy as np
import soundfile as sf
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music.loop import LoopError, decode
from jbrain.storage import BlobStore

log = structlog.get_logger()

STEMS: Final = ("vocals", "drums", "bass", "other")
# A level past the take's own is allowed a little: "bring the vocals up".
GAIN_MAX: Final = 1.5
MIX_MEDIA_TYPE: Final = "audio/mpeg"
# A split of a six-minute song on the box's CPU, with room; the sidecar refuses longer audio.
_SPLIT_TIMEOUT = httpx.Timeout(900.0, connect=10.0)
_POLL_S = 2.0

OnSplit = Callable[[float], None]


class StemsError(Exception):
    """A split or a mix that can't be done as asked, in words the owner can act on."""


class StemsUnavailable(StemsError):
    """The sidecar is unconfigured, unreachable or failed: the box, not the ask."""


def gains_for(
    *, remove: list[str] | None = None, keep: list[str] | None = None
) -> dict[str, float]:
    """The four gains for "remove these" or "keep only these" (one of the two)."""
    if bool(remove) == bool(keep):
        raise StemsError("Name the stems to remove, or the ones to keep, not both or neither.")
    named = [str(s).strip().lower() for s in (remove or keep or [])]
    unknown = [s for s in named if s not in STEMS]
    if unknown:
        raise StemsError(f"No stem {unknown[0]!r}: the stems are {', '.join(STEMS)}.")
    if remove:
        if set(named) == set(STEMS):
            raise StemsError("Removing every stem leaves silence.")
        return {s: 0.0 if s in named else 1.0 for s in STEMS}
    return {s: 1.0 if s in named else 0.0 for s in STEMS}


def check_gains(gains: Mapping[str, float]) -> dict[str, float]:
    """All four gains, each in [0, GAIN_MAX]; an unnamed stem stays at its own level."""
    unknown = [s for s in gains if s not in STEMS]
    if unknown:
        raise StemsError(f"No stem {unknown[0]!r}: the stems are {', '.join(STEMS)}.")
    out = {s: float(gains.get(s, 1.0)) for s in STEMS}
    if any(not (0.0 <= g <= GAIN_MAX) for g in out.values()):
        raise StemsError(f"A stem's level runs from 0 to {GAIN_MAX:g}.")
    if all(g == 1.0 for g in out.values()):
        raise StemsError("That mix is the song as it is; change a stem's level first.")
    if all(g == 0.0 for g in out.values()):
        raise StemsError("Every stem is off, which leaves silence.")
    return out


def mix_label(gains: Mapping[str, float]) -> str:
    """The mix in the words the song page and jerv show: "karaoke", "no drums, bass 70%"."""
    if gains["vocals"] == 1.0 and all(gains[s] == 0.0 for s in STEMS if s != "vocals"):
        return "vocals only"
    if gains["vocals"] == 0.0 and all(gains[s] == 1.0 for s in STEMS if s != "vocals"):
        return "karaoke"
    parts = [
        f"no {s}" if g == 0.0 else f"{s} {round(g * 100)}%" for s, g in gains.items() if g != 1.0
    ]
    return ", ".join(parts)


def to_flac(original: bytes) -> tuple[bytes, int]:
    """The api's decode of a track, as the lossless file the sidecar splits, and its frames."""
    try:
        audio, rate = decode(original)
    except LoopError as exc:
        raise StemsError(str(exc)) from exc
    buf = io.BytesIO()
    sf.write(buf, np.clip(audio, -1.0, 1.0), rate, format="FLAC", subtype="PCM_24")
    return buf.getvalue(), len(audio)


def unpack(archive: bytes, frames: int) -> dict[str, bytes]:
    """The sidecar's ZIP as one FLAC per stem, each checked to be a whole take."""
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as found:
            stems = {s: found.read(f"{s}.flac") for s in STEMS}
    except (zipfile.BadZipFile, KeyError) as exc:
        raise StemsUnavailable("The stems service sent back something unreadable.") from exc
    for name, data in stems.items():
        info = sf.info(io.BytesIO(data))
        if info.frames != frames:
            raise StemsUnavailable(f"The {name} stem came back the wrong length.")
    return stems


def preview(stem: bytes) -> bytes:
    """A stem as the MP3 the song page plays in its live mix (four FLACs would be ~70 MB)."""
    audio, rate = decode(stem)
    buf = io.BytesIO()
    sf.write(buf, audio, rate, format="MP3")
    return buf.getvalue()


def mix(
    original: bytes, stems: Mapping[str, bytes], gains: Mapping[str, float]
) -> tuple[bytes, float]:
    """The take with each stem moved to its gain, as MP3, and its length in seconds."""
    try:
        audio, rate = decode(original)
    except LoopError as exc:
        raise StemsError(str(exc)) from exc
    out = audio.copy()
    for name, gain in gains.items():
        if gain == 1.0:
            continue
        stem, stem_rate = decode(stems[name])
        if stem_rate != rate:
            raise StemsError("The stems don't match the take; split the song again.")
        frames, channels = min(len(stem), len(out)), min(stem.shape[1], out.shape[1])
        out[:frames, :channels] += (gain - 1.0) * stem[:frames, :channels]
    buf = io.BytesIO()
    sf.write(buf, np.clip(out, -1.0, 1.0), rate, format="MP3")
    return buf.getvalue(), round(len(out) / rate, 2)


class StemsClient:
    """The `stems` sidecar at a pinned base URL (config, never model-supplied). `transport` is
    injectable so tests run with no network."""

    def __init__(self, base_url: str, transport: httpx.AsyncBaseTransport | None = None):
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self._base_url)

    async def separate(self, flac: bytes, on_split: OnSplit | None = None) -> bytes:
        """The sidecar's ZIP of four stems. While it splits, its progress is polled and passed
        on, since a song takes a minute or more."""
        if not self._base_url:
            raise StemsUnavailable("Stems aren't set up on this box.")
        try:
            async with httpx.AsyncClient(
                timeout=_SPLIT_TIMEOUT, transport=self._transport
            ) as client:
                poll = asyncio.create_task(self._poll(client, on_split)) if on_split else None
                try:
                    resp = await client.post(
                        f"{self._base_url}/separate",
                        content=flac,
                        headers={"Content-Type": "audio/flac"},
                    )
                finally:
                    if poll is not None:
                        poll.cancel()
                        with contextlib.suppress(asyncio.CancelledError):
                            await poll
        except httpx.HTTPError as exc:
            log.warning("stems.unreachable", error=repr(exc))
            raise StemsUnavailable("The stems service isn't answering; try again shortly.") from exc
        if resp.status_code == 400:
            raise StemsError(resp.text.strip() or "That audio can't be split.")
        if resp.status_code != 200:
            log.warning("stems.failed", status=resp.status_code)
            raise StemsUnavailable("The stems service failed on that song.")
        return resp.content

    async def _poll(self, client: httpx.AsyncClient, on_split: OnSplit) -> None:
        while True:
            await asyncio.sleep(_POLL_S)
            try:
                body = (await client.get(f"{self._base_url}/progress")).json()
                on_split(float(body.get("done") or 0.0))
            except (httpx.HTTPError, ValueError, TypeError, AttributeError):
                continue


async def split_track(
    source: GeneratedMusic,
    *,
    ctx: SessionContext,
    client: StemsClient,
    blob_store: BlobStore,
    repo: GeneratedMusicRepo,
    maker: async_sessionmaker[AsyncSession],
    on_split: OnSplit | None = None,
) -> GeneratedMusic:
    """The track with its four stems stored, splitting it only if it has none yet."""
    if source.stems:
        return source
    if source.loop_bars is not None:
        raise StemsError("A loop can't be split: split the song it came from, then loop the mix.")
    try:
        original = await blob_store.get(source.blob_sha256)
    except FileNotFoundError as exc:
        raise StemsError("That track's audio is missing from the box.") from exc
    flac, frames = await asyncio.to_thread(to_flac, original)
    stems = await asyncio.to_thread(unpack, await client.separate(flac, on_split), frames)
    stored: dict[str, Any] = {}
    for name, data in stems.items():
        listen = await asyncio.to_thread(preview, data)
        stored[name] = {"flac": await blob_store.put(data), "mp3": await blob_store.put(listen)}
    async with scoped_session(maker, ctx) as session:
        row = await repo.set_stems(session, str(source.id), stored)
    if row is None:
        raise StemsError("The track was deleted while it was being split.")
    return row


async def store_mix(
    source: GeneratedMusic,
    gains: Mapping[str, float],
    *,
    ctx: SessionContext,
    blob_store: BlobStore,
    repo: GeneratedMusicRepo,
    maker: async_sessionmaker[AsyncSession],
    in_library: bool = True,
) -> GeneratedMusic:
    """A new row holding the mix, linked to the take by `source_id` as a loop is, with the
    take's model, seed, frame and score, so a version list reads it like any other version."""
    if not source.stems:
        raise StemsError("Split the song into stems first.")
    levels = check_gains(gains)
    try:
        original = await blob_store.get(source.blob_sha256)
        needed = {
            s: await blob_store.get(source.stems[s]["flac"]) for s in STEMS if levels[s] != 1.0
        }
    except (FileNotFoundError, KeyError) as exc:
        raise StemsError("That track's stems are missing; split it again.") from exc
    audio, seconds = await asyncio.to_thread(mix, original, needed, levels)
    sha = await blob_store.put(audio)
    label = mix_label(levels)
    title = f"{source.title} ({label})" if source.title else label[:1].upper() + label[1:]
    async with scoped_session(maker, ctx) as session:
        return await repo.insert(
            session,
            blob_sha256=sha,
            media_type=MIX_MEDIA_TYPE,
            model=source.model,
            prompt=source.prompt,
            duration_s=seconds,
            bpm=source.bpm,
            keyscale=source.keyscale,
            timesignature=source.timesignature,
            steps=source.steps,
            seed=source.seed,
            render_seconds=0.0,
            lyrics="" if levels["vocals"] == 0.0 else source.lyrics,
            language=source.language,
            source_id=source.id,
            in_library=in_library,
            title=title,
            finish=source.finish,
            score_abc=source.score_abc,
        )
