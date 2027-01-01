"""jerv's `video_assets` tool: gathers a video's material into the chat's asset manifest
(docs/plans/HTML_VIDEO_PLAN.md §5, §7).

The manifest (`app.video_assets`, the V1 contract's shape) is the only route an asset has into a
render, so every entry is resolved here from an id under the chat's own read context: a chat
image under the owner's RLS session, an attachment under the chat's attachment context and only
when it was uploaded into THIS chat, a `generated_music` track under the owner's session. The
model never names a blob: every sha256 in a manifest comes from a row or from `blobs.put`, and a
hash-shaped argument is refused as such.

Each call writes a new immutable row (by default the chat's current manifest plus what was
given), so a video's `manifest_id` always names the exact assets it was made from. Everything is
resolved and checked before the slow parts (beat analysis, speech) run, and nothing is saved
unless all of it succeeds. Every failure is a sentence for the model, not a stack trace.

Narration past `BACKGROUND_SPEECH_S` of predicted speech is spoken beside the turn
(`agent/narrationjobs.py`): the call returns at once, the manifest is saved when the last line
lands, and the next call hands it over.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import statistics
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import structlog

from jbrain import voice_sounds
from jbrain.agent.chat_images import (
    CREW_MISS,
    CREW_TRACK_MISS,
    MAX_IMAGE_PIXELS,
    CrewReach,
    ImageTooLarge,
    UndecodableImage,
    bare_id,
    crew_reach,
    id_prefix,
    image_dimensions,
    resolve_source,
    sniff_image_media_type,
)
from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.narrationjobs import NarrationJob, NarrationJobs, where
from jbrain.audio.voice_clones import VoiceCloneRepo
from jbrain.db.session import scoped_session
from jbrain.media import INPUT_PROTOCOLS, probe_duration_s, run_media_proc
from jbrain.music import levels
from jbrain.video import audio_data, gesture_tags, mix, narration, puppets
from jbrain.video.puppet_store import PuppetRepo
from jbrain.video.recipes import AUTO_CAP_S
from jbrain.video.render import MAX_ENTRIES

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.agent.attachments import AttachmentInfo, TurnAttachmentRepo
    from jbrain.api.panel_agent import Voice
    from jbrain.models.images import GeneratedImageRepo
    from jbrain.models.music import GeneratedMusicRepo
    from jbrain.models.video import GeneratedVideoRepo, VideoAssetsRepo, VideoDraftRepo
    from jbrain.settings_store import SqlSettingsStore
    from jbrain.storage import BlobStore
    from jbrain.video.narration import TtsFetch

log = structlog.get_logger()

Analyze = Callable[..., Awaitable[audio_data.AudioAnalysis]]
ProbeClip = Callable[[Path], Awaitable[tuple[float | None, int | None, int | None]]]

# Not a render limit: the sidecar takes 2,000 files and 1 GB a project, which stays the real
# ceiling. This only stops a runaway list; 40 was too few for a music video (owner, 2026-12-20).
MAX_PICTURES = 200
MAX_CLIPS = 8
# Songs after the soundtrack: a video that outruns one plays the next, crossfaded (2026-12-28).
MAX_MORE_TRACKS = 5
# §7: 100 MB per audio or video file.
MAX_MEDIA_BYTES = 100 * 1024 * 1024
# The bar times the model is shown: enough to see the grid start, never the whole beat list.
_BARS_SHOWN = 16
# Without a track, narration spreads over its own length plus this much air before, between
# and after the lines, so a story video is not wall-to-wall speech.
_NARRATION_AIR_S = 1.0
# Measured 2026-12-24 with kokoro-v1.0 (af_heart, speed 1): 15.9 and 16.3 characters per second
# of speech on a short and a long line. Close enough to predict a script's length unspoken.
_CHARS_PER_SPEECH_S = 16.0
# Past this much predicted speech the lines are spoken in the background. A minute of speech
# took about 15 s of CPU on one Kokoro session in the same measurement (a quarter of real
# time), a few seconds across the box's three; a 13-minute news script held the turn for
# minutes (owner, 2026-12-24).
BACKGROUND_SPEECH_S = 60.0

_PICTURE_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}
# What Chromium in the sidecar plays; the other uploadable containers (mkv, mpeg) it does not.
_CLIP_EXT = {"video/mp4": "mp4", "video/quicktime": "mov", "video/webm": "webm"}
# (bytes, sha, media type, bpm hint, sung lines) of a track.
_Source = tuple[Path, str, str, float | None, list[dict[str, Any]]]

_AUDIO_EXT = {
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
    "audio/flac": "flac",
}
_SHA_LIKE = re.compile(r"(sha256:)?[0-9a-f]{40,64}")
# Enough to find the page being worked on and what came of it; older ones are history.
_WORK_SHOWN = 3
_NEXT = (
    'Next: make_video with recipe="slideshow" (or another recipe), or check_video with your own'
    " page using these names under assets/."
)


_WITHOUT_NARRATION = "The video can still be made without narration."


class _Refused(ValueError):
    """Why this call cannot build a manifest; its message is the sentence the model gets."""


def build_video_asset_handlers(
    *,
    blobs: BlobStore,
    maker: async_sessionmaker[AsyncSession],
    attachments: TurnAttachmentRepo,
    images: GeneratedImageRepo,
    music: GeneratedMusicRepo,
    assets: VideoAssetsRepo,
    settings_store: SqlSettingsStore,
    tts_url: str,
    tts_fetch: TtsFetch | None = None,
    mouth_fetch: narration.MouthFetch | None = None,
    analyze: Analyze | None = None,
    probe_clip: ProbeClip | None = None,
    drafts: VideoDraftRepo | None = None,
    videos: GeneratedVideoRepo | None = None,
    narrations: NarrationJobs | None = None,
) -> dict[str, ToolHandler]:
    """`{"video_assets": handler}`. `tts_url` is `settings.brain_tts_url` (blank: narration is
    refused with a sentence); `tts_fetch` replaces the HTTP call to it, and `mouth_fetch` the
    lip-sync call each line's puppet mouth cues come from. `narrations` holds the
    long narrations speaking in the background (main.py shares it with the chat's `wait`).
    Two seams for tests and for a box without ffmpeg: `analyze` replaces
    `audio_data.analyze_async` (same signature) and `probe_clip` replaces the ffprobe of a
    clip's file (returns duration_s, width, height, any of them None when unreadable)."""
    run_analysis: Analyze = analyze or audio_data.analyze_async
    run_probe: ProbeClip = probe_clip or _probe_clip
    jobs = narrations if narrations is not None else NarrationJobs()

    async def attachment_of(raw: str, ctx: ToolContext) -> AttachmentInfo | None:
        """The chat's own attachment by full id or prefix, or None. A full id is looked up
        owner-wide under the domain firewall, so the chat is checked here: another chat's file
        is a miss even where RLS would show it. A builder's session holds no uploads: it reads
        one only by jerv's hand-over, by full id, in jerv's chat where it was attached."""
        sid = ctx.agent_session_id
        prefix = id_prefix(raw)
        if (reach := crew_reach(ctx)) is not None:
            if reach.chat is None or not _is_uuid(raw):
                return None
            if uuid.UUID(raw.strip()) not in reach.attachments:
                return None
            sid = str(reach.chat)
        if sid is None or prefix is None:
            return None
        att_ctx = await attachments.session_read_context(ctx.session, sid)
        if att_ctx is None:
            return None
        if _is_uuid(raw):
            info = await attachments.get(att_ctx, raw.strip())
        else:
            info = await attachments.get_by_prefix(att_ctx, sid, prefix)
        if info is None or info.session_id != sid:
            return None
        return info

    async def music_of(raw: str, ctx: ToolContext) -> Any:
        prefix = id_prefix(raw)
        if prefix is None:
            return None
        reach = crew_reach(ctx)
        async with scoped_session(maker, ctx.session) as session:
            if reach is not None:
                return await _in_crew(music, session, prefix, reach, reach.music)
            if _is_uuid(raw):
                return await music.get(session, raw.strip())
            return await music.get_by_prefix(session, prefix)

    async def is_image(raw: str, ctx: ToolContext) -> bool:
        prefix = id_prefix(raw)
        if prefix is None:
            return False
        reach = crew_reach(ctx)
        async with scoped_session(maker, ctx.session) as session:
            if reach is not None:
                return await _in_crew(images, session, prefix, reach, reach.images) is not None
            if _is_uuid(raw):
                return await images.get(session, raw.strip()) is not None
            return await images.get_by_prefix(session, prefix) is not None

    async def picture(raw: str, ctx: ToolContext) -> dict[str, Any]:
        _not_a_hash(raw)
        got: tuple[bytes, str] | str = "miss"
        for image_id, attachment_id in ((raw, ""), ("", raw)):
            got = await resolve_source(
                image_id,
                attachment_id,
                session_ctx=ctx.session,
                agent_session_id=ctx.agent_session_id,
                blobs=blobs,
                repo=images,
                attachments=attachments,
                maker=maker,
                # A builder gathers only what its crew made or jerv handed it (§4.3).
                reach=crew_reach(ctx),
            )
            if not isinstance(got, str) or "no longer available" in got:
                break
        if isinstance(got, str):
            if "no longer available" in got:
                raise _Refused(f"Picture {raw} is no longer available on the box.")
            if await music_of(raw, ctx) is not None:
                raise _Refused(f"{raw} is a music track, not a picture: pass it as `audio`.")
            if crew_reach(ctx) is not None:
                raise _Refused(f"Picture {raw}: {CREW_MISS}")
            raise _Refused(
                f"No picture {raw} is in this chat. Use an image id or an attachment id from"
                " this chat (the first 8 characters are enough)."
            )
        data, sha = got
        media_type = sniff_image_media_type(data)
        if media_type is None:
            info = await attachment_of(raw, ctx)
            kind = info.media_type if info is not None else "not an image"
            raise _Refused(_wrong_kind(raw, kind, "picture"))
        try:
            width, height = image_dimensions(data)
        except ImageTooLarge:
            raise _Refused(
                f"Picture {raw} is over {MAX_IMAGE_PIXELS // 1_000_000} megapixels, too large to"
                " use."
            ) from None
        except UndecodableImage:
            raise _Refused(f"Picture {raw} could not be read as an image.") from None
        return {"sha256": sha, "media_type": media_type, "width": width, "height": height}

    async def clip(raw: str, ctx: ToolContext) -> dict[str, Any]:
        _not_a_hash(raw)
        info = await attachment_of(raw, ctx)
        if info is None:
            if await is_image(raw, ctx):
                raise _Refused(f"{raw} is a picture, not a video clip: pass it in `pictures`.")
            if crew_reach(ctx) is not None:
                raise _Refused(f"Clip {raw}: {CREW_MISS}")
            raise _Refused(f"No video attachment {raw} is in this chat.")
        if info.media_type not in _CLIP_EXT:
            if info.media_type.startswith("video/"):
                raise _Refused(
                    f"Clip {raw} is {info.media_type}, which the renderer cannot play: use an"
                    " MP4, MOV or WebM."
                )
            raise _Refused(_wrong_kind(raw, info.media_type, "video clip"))
        if info.size_bytes > MAX_MEDIA_BYTES:
            raise _Refused(f"Clip {raw} is over 100 MB, too large for a video.")
        if not await blobs.exists(info.sha256):
            raise _Refused(f"Clip {raw} is no longer available on the box.")
        duration, width, height = await run_probe(blobs.path_for(info.sha256))
        if duration is None:
            raise _Refused(f"Clip {raw} could not be read as a video.")
        entry: dict[str, Any] = {
            "sha256": info.sha256,
            "media_type": info.media_type,
            "duration_s": round(duration, 3),
        }
        if width and height:
            entry |= {"width": width, "height": height}
        return entry

    async def track_source(raw: str, ctx: ToolContext) -> _Source:
        """(bytes, sha, media type, bpm hint, sung lines) of the audio named by `raw`."""
        _not_a_hash(raw)
        row = await music_of(raw, ctx)
        sung: list[dict[str, Any]] = []
        if row is not None:
            sha, media_type, hint = row.blob_sha256, row.media_type, float(row.bpm)
            sung = sung_lines(row.lyric_check)
        else:
            info = await attachment_of(raw, ctx)
            if info is None:
                if await is_image(raw, ctx):
                    raise _Refused(f"{raw} is a picture, not audio: pass it in `pictures`.")
                if crew_reach(ctx) is not None:
                    raise _Refused(f"Audio {raw}: {CREW_TRACK_MISS}")
                raise _Refused(
                    f"No audio {raw} is in this chat. Use an audio attachment's id or a"
                    " music_id from generate_music."
                )
            if not info.media_type.startswith("audio/"):
                raise _Refused(_wrong_kind(raw, info.media_type, "audio file"))
            if info.size_bytes > MAX_MEDIA_BYTES:
                raise _Refused("The audio file is over 100 MB, too large for a video.")
            sha, media_type, hint = info.sha256, info.media_type, None
        # ffmpeg reads the stored file in place: a 100 MB track is never held in memory.
        path = blobs.path_for(sha)
        try:
            if not await blobs.exists(sha):
                raise FileNotFoundError(sha)
            size = (await asyncio.to_thread(path.stat)).st_size
        except OSError:
            raise _Refused(f"Audio {raw} is no longer available on the box.") from None
        if size > MAX_MEDIA_BYTES:
            raise _Refused("The audio file is over 100 MB, too large for a video.")
        return path, sha, media_type, hint, sung

    async def _chat_work(session: AsyncSession, chat: uuid.UUID) -> list[str]:
        """The chat's pages and videos, newest first, as lines: what a later turn, which may
        not see the turn that made them (a plan's continuation starts from the plan alone),
        needs to revise or render them again."""
        pages = await drafts.in_chat(session, chat, limit=_WORK_SHOWN) if drafts else []
        made = await videos.in_chat(session, chat, limit=_WORK_SHOWN) if videos else []
        out: list[str] = []
        if pages:
            shown = "; ".join(
                f"draft_id {d.id} ({'from read_video' if d.origin == 'read' else 'checked'})"
                for d in pages
            )
            out.append(f"Pages in this chat, last worked on first: {shown}.")
        if made:
            shown = "; ".join(_video_line(v) for v in made)
            out.append(f"Videos made in this chat, newest first: {shown}.")
        return out

    async def video_assets_tool(arguments: dict, ctx: ToolContext) -> str:
        sid = ctx.agent_session_id
        if sid is None or not _is_uuid(sid):
            return "video_assets works only inside a chat; this run has none."
        chat = uuid.UUID(sid)
        try:
            picture_ids = _ids(arguments, "pictures", MAX_PICTURES)
            clip_ids = _ids(arguments, "clips", MAX_CLIPS)
            audio_id = bare_id(str(arguments.get("audio") or ""))
            more_given = arguments.get("more_audio") is not None
            more_ids = _ids(arguments, "more_audio", MAX_MORE_TRACKS)
            lines = _lines(arguments)
            voice_of = str(arguments.get("voice_of") or "").strip()
            keep = _keep(arguments)
            stop = _flag(arguments, "stop_narration")
        except _Refused as exc:
            return str(exc)

        asked = bool(picture_ids or clip_ids or audio_id or more_given or lines)
        if stop:
            stopped = await jobs.stop(chat)
            if stopped is None:
                return "No narration is being spoken in this chat, so there was nothing to stop."
            if isinstance(stopped.result, ToolOutput):
                made = stopped.result
                return ToolOutput(
                    f"The narration had already been spoken and saved. {made}",
                    result_brief=made.result_brief,
                    view=made.view,
                )
            return (
                "Stopped the narration; nothing from that call was saved. Call video_assets"
                " again with what to gather."
            )
        if (running := jobs.speaking(chat)) is not None:
            status = where(running, jobs.seconds(running))
            if not asked:
                return f"{status} `wait` ends when it lands."
            return (
                f"Nothing was gathered: {status} This call would build on the manifest that"
                " narration is about to replace. `wait` ends when it lands; video_assets with"
                " stop_narration: true drops it instead."
            )
        earlier = jobs.take_finished(chat)
        if earlier is not None and not asked:
            return earlier.result
        # Taken either way, so it is not handed over later on top of this newer call. A
        # finished one's lines are in the manifest this call keeps; a failure is said once.
        failed = (
            f"An earlier narration did not finish: {earlier.result}"
            if earlier is not None and earlier.state != "done"
            else ""
        )
        base: dict[str, Any] = _empty()
        latest, work = None, []
        if keep or not asked:
            async with scoped_session(maker, ctx.session) as session:
                latest = await assets.latest(session, chat) if keep else None
                work = await _chat_work(session, chat) if not asked else []
            if latest is not None:
                base = _copy(latest.manifest)
                if not asked:
                    summary = _summary(str(latest.id), base, saved=False, script=True)
                    return _with_work(summary, work)
        if not asked:
            ask = (
                "Give video_assets something to gather: `pictures` (image or attachment ids),"
                " `clips`, `audio` or `narration` lines."
            )
            return "\n".join([ask, *work])

        try:
            new_pictures = [await picture(raw, ctx) for raw in picture_ids]
            new_clips = [await clip(raw, ctx) for raw in clip_ids]
            source = await track_source(audio_id, ctx) if audio_id else None
            more_sources = [await track_source(raw, ctx) for raw in more_ids]
            manifest = _merge_media(base, new_pictures, new_clips)
            if more_ids and source is None and manifest["track"] is None:
                raise _Refused(
                    "more_audio follows the soundtrack: give `audio` first, then the songs to"
                    " play after it."
                )
            _check_counts(
                manifest,
                new_lines=len(lines),
                new_track=source is not None,
                more=len(more_sources) if more_given else None,
            )
            if source is not None:
                manifest["track"] = await _track(source, ctx)
            if more_given:
                manifest["more_tracks"] = [
                    await _track(more, ctx, number=i + 2) for i, more in enumerate(more_sources)
                ]

            voice = await _voice(ctx, voice_of) if lines else None
            predicted = predicted_speech_s(lines, voice)
            # A builder already runs beside jerv, and its chat is one nobody reads after it
            # hands back, so its lines are spoken inside the call as before.
            if predicted > BACKGROUND_SPEECH_S and ctx.depth == 0:
                _speakable(lines, tts_url, tts_fetch)
                if (running := jobs.speaking(chat)) is not None:
                    # Another turn in this chat started one while this call was gathering.
                    status = where(running, jobs.seconds(running))
                    return _with_failed(failed, f"Nothing was gathered: {status}")
                return _with_failed(
                    failed, _in_background(chat, manifest, lines, voice, predicted, ctx)
                )
            if lines:
                if ctx.emit_progress is not None:
                    ctx.emit_progress(0, 0, None, f"Speaking {len(lines)} narration line(s)")
                said = _add_lines(manifest, await _speak(lines, voice, ctx))
            else:
                said = len(manifest["narration"])
        except _Refused as exc:
            return _with_failed(failed, str(exc))
        return _with_failed(failed, await _save(chat, manifest, said, bool(lines), ctx))

    async def _save(
        chat: uuid.UUID, manifest: dict[str, Any], said: int, narrated: bool, ctx: ToolContext
    ) -> ToolOutput:
        _place_narration(manifest)
        async with scoped_session(maker, ctx.session) as session:
            row = await assets.save(session, chat, manifest)
        summary = _summary(str(row.id), manifest, saved=True)
        if not narrated:
            return summary
        return ToolOutput(
            str(summary),
            result_brief=summary.result_brief,
            view=narration_view(str(row.id), manifest["narration"][said:]),
        )

    def _in_background(
        chat: uuid.UUID,
        manifest: dict[str, Any],
        lines: list[str],
        voice: Voice | None,
        predicted: float,
        ctx: ToolContext,
    ) -> ToolOutput:
        async def run(job: NarrationJob) -> ToolOutput | str:
            def landed() -> None:
                job.spoken += 1

            try:
                clips = await _speak(lines, voice, ctx, on_line=landed)
            except _Refused as exc:
                return str(exc)
            said = _add_lines(manifest, clips)
            # Once the lines are spoken the save finishes even if a stop lands now, so a row
            # that was written is never reported as dropped.
            saving = asyncio.ensure_future(_save(chat, manifest, said, True, ctx))
            while True:
                # Each cancel (a second stop, shutdown) lands on the shield, never the save.
                with contextlib.suppress(asyncio.CancelledError):
                    return await asyncio.shield(saving)

        jobs.start(chat, run, lines=len(lines), predicted_s=predicted)
        n, minutes = len(lines), max(1, round(predicted / 60))
        return ToolOutput(
            f"Speaking {n} narration lines in the background: about {minutes} min of speech,"
            " too long to hold the turn for. Everything else this call gathered is saved"
            " with them once the last line lands, so nothing is saved yet. `wait` ends when"
            " they land; then call video_assets with nothing for the manifest_id and each"
            " line's length, which the page's timing needs. Until then you can talk to the"
            " owner or plan the page, but do not check_video or make_video with narration.",
            result_brief=f"Speaking {n} lines in the background",
        )

    async def _voice(ctx: ToolContext, voice_of: str = "") -> Voice:
        """The owner's video narrator, else their read-aloud voice, or with `voice_of` that
        puppet's own: a puppet always talks in its own voice (owner, 2026-12-31: "Puppets
        should always use their own voice"), with the owner's respellings either way."""
        # Imported here: the api package imports the agent tools at startup.
        from jbrain.api.panel_agent import Voice, owner_voice  # noqa: PLC0415

        owner = await owner_voice(settings_store, ctx.session)
        if not voice_of:
            # A narrator of its own when the owner picked one, with that voice's own sound.
            narrator = await settings_store.video_narrator_voice(ctx.session)
            if not narrator:
                return owner
            try:
                sound = await voice_sounds.sound_of(settings_store, ctx.session, narrator)
            except Exception as exc:  # noqa: BLE001 — the narrator plain, not a failed narration
                log.warning("video.narrator_sound_unavailable", error=repr(exc))
                sound = voice_sounds.VoiceSound()
            return Voice(params={"voice": narrator, **sound.params()}, lexicon=owner.lexicon)
        puppet = puppets.builtins().get(voice_of)
        if puppet is None and puppets.is_saved_id(voice_of):
            stored = await PuppetRepo(maker).get(ctx.session, voice_of)
            puppet = stored.puppet if stored is not None else None
        if puppet is None:
            raise _Refused(f"{puppets.unknown_puppet(voice_of)} Nothing was gathered.")
        # The puppet's voice with that voice's own sound, as the Puppets screen speaks it.
        from jbrain.api.puppets import puppet_params  # noqa: PLC0415

        params = await puppet_params(settings_store, ctx.session, puppet)
        return Voice(params=params, lexicon=owner.lexicon)

    async def _track(source: _Source, ctx: ToolContext, *, number: int = 1) -> dict:
        """The manifest entry of a song: `track.<ext>` for the soundtrack, `track<number>`
        for one that follows it. Each keeps its own audio data: the soundtrack's is a page's
        when it plays that song alone, and a page that plays more is read from a master mixed
        at build (`video.master`), which lays each song's sung lines out from its own."""
        path, sha, media_type, hint, sung = source
        if ctx.emit_progress is not None:
            ctx.emit_progress(0, 0, None, "Finding the track's beats and bars")
        try:
            analysis = await run_analysis(path, bpm_hint=hint)
        except audio_data.AudioTooLongError as exc:
            raise _Refused(
                f"{exc} A video runs at most {audio_data.MAX_SECONDS / 60:g} minutes, so use a"
                " shorter track or a cut of this one."
            ) from None
        except audio_data.AudioDataError as exc:
            raise _Refused(f"{exc} Try another file (MP3, WAV, M4A, OGG or FLAC).") from None
        stem = "track" if number == 1 else f"track{number}"
        entry = {
            "name": f"{stem}.{_AUDIO_EXT.get(media_type, 'audio')}",
            "sha256": sha,
            "media_type": media_type,
            **analysis.track_fields(),
        }
        entry["audio_data_sha256"] = await blobs.put(audio_data.to_js(analysis, sung))
        if sung:
            entry["lyric_lines"] = len(sung)
        # A bed whose music stops early reads as a full-length file everywhere else (owner,
        # 2026-12-20), so its silences travel with it and every summary names them.
        heard = levels.from_envelope(
            analysis.rms, analysis.fps, analysis.duration_s, peak_dbfs=analysis.peak_dbfs
        )
        if levels.problem(heard) is not None:
            entry["silences"] = [[s.start_s, s.end_s] for s in heard.silences]
        # Where its fade-in ends and its fade-out begins, so a page that repeats the track
        # (or follows it with another) knows where the overlap belongs.
        if (body := heard.body()) is not None:
            entry["body_s"] = list(body)
        return entry

    async def _speak(
        lines: list[str],
        voice: Voice | None,
        ctx: ToolContext,
        *,
        on_line: Callable[[], None] | None = None,
    ) -> list[dict[str, Any]]:
        # The owner's own voice (cloned or designed) speaks from its recording.
        reference = (
            await VoiceCloneRepo(maker).reference_for(ctx.session, voice.params.get("voice", ""))
            if voice is not None
            else None
        )
        try:
            clips = await narration.synthesize(
                lines,
                voice=voice,
                tts_url=tts_url,
                fetch=tts_fetch,
                on_line=on_line,
                mouth=mouth_fetch,
                reference=reference,
            )
        except narration.NarrationError as exc:
            raise _Refused(f"{exc} {_WITHOUT_NARRATION}") from None
        return [
            {
                "sha256": await blobs.put(c.wav),
                "text": c.text,
                "duration_s": c.duration_s,
                **({"mouth": c.mouth} if c.mouth else {}),
                **({"gestures": c.gestures} if c.gestures else {}),
                # Which voice spoke it, so a puppet never mouths lines in another's.
                **({"voice": voice.params["voice"]} if voice and "voice" in voice.params else {}),
            }
            for c in clips
        ]

    return {"video_assets": video_assets_tool}


async def _in_crew(
    repo: Any, session: AsyncSession, prefix: str, reach: CrewReach, granted: frozenset[uuid.UUID]
) -> Any:
    """A picture or track a builder may gather: one its crew made or jerv handed it."""
    if reach.chat is None:
        return None
    return await repo.get_in_crew(session, prefix, chat=reach.chat, granted=granted)


async def _probe_clip(path: Path) -> tuple[float | None, int | None, int | None]:
    """A clip's length (`media.probe_duration_s`) and its first video stream's size, each None
    when ffprobe cannot read it."""
    duration = await probe_duration_s(path)
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=p=0:s=x",
        *INPUT_PROTOCOLS,
        str(path),
    ]
    try:
        code, out, _ = await run_media_proc(cmd, timeout_s=30)
    except (OSError, TimeoutError):
        return duration, None, None
    match = re.match(r"(\d+)x(\d+)", out.decode("utf-8", "replace").strip())
    if code != 0 or match is None:
        return duration, None, None
    return duration, int(match[1]), int(match[2])


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value.strip())
    except ValueError:
        return False
    return True


def _not_a_hash(raw: str) -> None:
    if _SHA_LIKE.fullmatch(raw.strip().lower()):
        raise _Refused(
            f"{raw[:16]}… looks like a file hash, not an id. Use an image id, attachment id or"
            " music_id from this chat."
        )


def _wrong_kind(raw: str, media_type: str, wanted: str) -> str:
    return f"{raw} is {media_type}, not a {wanted}."


def _ids(arguments: dict, name: str, cap: int) -> list[str]:
    raw = arguments.get(name)
    if raw is None or raw == "":
        return []
    # A model sometimes sends one id, or a comma-separated string, where a list belongs.
    items = re.split(r"[,\s]+", raw) if isinstance(raw, str) else raw
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise _Refused(f"`{name}` must be a list of ids.")
    ids = [bare_id(i) for i in items if bare_id(i)]
    if len(ids) > cap:
        raise _Refused(f"`{name}` takes at most {cap}; {len(ids)} were given.")
    return ids


def _lines(arguments: dict) -> list[str]:
    raw = arguments.get("narration")
    if raw is None or raw == "":
        return []
    items = [raw] if isinstance(raw, str) else raw
    if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
        raise _Refused("`narration` must be a list of lines (strings), one clip each.")
    return [i for i in items if i.strip()]


def _keep(arguments: dict) -> bool:
    return _flag(arguments, "keep", default=True)


def _flag(arguments: dict, name: str, *, default: bool = False) -> bool:
    raw = arguments.get(name)
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str) and raw.strip().lower() in ("true", "false"):
        return raw.strip().lower() == "true"
    raise _Refused(f"`{name}` must be true or false.")


def predicted_speech_s(lines: list[str], voice: Voice | None) -> float:
    """How long `lines` will take to say, from their length and the owner's speed: enough to
    tell a few lines from a news script before any of it is spoken."""
    if not lines:
        return 0.0
    try:
        speed = float((voice.params if voice else {}).get("speed", 1.0))
    except ValueError:
        speed = 1.0
    chars = sum(len(gesture_tags.split(line.strip()).text) for line in lines)
    return chars / (_CHARS_PER_SPEECH_S * max(speed, 0.1))


def _speakable(lines: list[str], tts_url: str, fetch: object) -> None:
    """Refuse now what `narration.synthesize` would refuse, so a background narration is never
    started only to fail on its first line."""
    if len(lines) > narration.MAX_LINES:
        raise _Refused(
            f"A video takes at most {narration.MAX_LINES} narration lines. {_WITHOUT_NARRATION}"
        )
    spoken = [gesture_tags.split(line.strip()).text for line in lines]
    if any(not line for line in spoken):
        raise _Refused(f"A narration line is empty. {_WITHOUT_NARRATION}")
    if any(len(line) > narration.LINE_CHARS for line in spoken):
        raise _Refused(
            f"A narration line is over {narration.LINE_CHARS} characters. {_WITHOUT_NARRATION}"
        )
    if not tts_url and fetch is None:
        raise _Refused(f"This box has no speech service configured. {_WITHOUT_NARRATION}")


def _add_lines(manifest: dict[str, Any], clips: list[dict[str, Any]]) -> int:
    """Append spoken lines under the next names; returns how many were there before."""
    spoken: list[dict[str, Any]] = manifest["narration"]
    said = len(spoken)
    for entry in clips:
        spoken.append({"name": f"n{_next_index(spoken, 'n')}.wav", **entry})
    return said


def _with_failed(failed: str, out: str) -> str:
    if not failed:
        return out
    if isinstance(out, ToolOutput):
        return ToolOutput(f"{failed}\n{out}", result_brief=out.result_brief, view=out.view)
    return f"{failed}\n{out}"


def _empty() -> dict[str, Any]:
    return {"pictures": [], "clips": [], "track": None, "more_tracks": [], "narration": []}


def _copy(stored: dict[str, Any]) -> dict[str, Any]:
    manifest = _empty()
    for key in ("pictures", "clips", "narration"):
        manifest[key] = [dict(e) for e in stored.get(key) or [] if isinstance(e, dict)]
    track = stored.get("track")
    manifest["track"] = dict(track) if isinstance(track, dict) else None
    more = stored.get("more_tracks")
    manifest["more_tracks"] = [dict(t) for t in more or [] if isinstance(t, dict)]
    return manifest


def _next_index(entries: list[dict[str, Any]], letter: str) -> int:
    found = [re.match(rf"{letter}(\d+)\.", str(e.get("name", ""))) for e in entries]
    return max((int(m[1]) for m in found if m), default=0) + 1


def _merge_media(
    base: dict[str, Any], pictures: list[dict[str, Any]], clips: list[dict[str, Any]]
) -> dict[str, Any]:
    """`base` plus the new pictures and clips under the next free names. A file already in the
    manifest keeps its entry and name, so a retried call does not double the slideshow."""
    manifest = _copy(base)
    for key, letter, exts, new, cap in (
        ("pictures", "p", _PICTURE_EXT, pictures, MAX_PICTURES),
        ("clips", "c", _CLIP_EXT, clips, MAX_CLIPS),
    ):
        entries: list[dict[str, Any]] = manifest[key]
        held = {e.get("sha256") for e in entries}
        for entry in new:
            if entry["sha256"] in held:
                continue
            held.add(entry["sha256"])
            name = f"{letter}{_next_index(entries, letter)}.{exts[entry['media_type']]}"
            entries.append({"name": name, **entry})
        if len(entries) > cap:
            raise _Refused(
                f"A video takes at most {cap} {key}; with the ones kept from this chat's assets"
                f" that would be {len(entries)}. Pass keep=false to start over."
            )
    return manifest


def _check_counts(
    manifest: dict[str, Any], *, new_lines: int, new_track: bool, more: int | None = None
) -> None:
    """The render's limits, checked before a beat analysis or a line of speech is spent on a
    manifest that could never render."""
    kept = len(manifest["narration"])
    if kept + new_lines > narration.MAX_LINES:
        raise _Refused(
            f"A video takes at most {narration.MAX_LINES} narration lines; with the {kept} kept"
            f" from this chat's assets that would be {kept + new_lines}. Pass keep=false to"
            " start over, or fewer lines."
        )
    total = len(manifest["pictures"]) + len(manifest["clips"]) + kept + new_lines
    total += 1 if new_track or manifest["track"] is not None else 0
    total += len(manifest.get("more_tracks") or []) if more is None else more
    if total > MAX_ENTRIES:
        raise _Refused(
            f"A video takes at most {MAX_ENTRIES} assets in all (pictures, clips, narration"
            f" lines, the track and the songs after it); this would be {total}. Pass keep=false"
            " to start over, or gather fewer."
        )


def _place_narration(manifest: dict[str, Any]) -> None:
    """(Re)suggest every narration line's start: a new track changes the grid."""
    lines: list[dict[str, Any]] = manifest["narration"]
    if not lines:
        return
    durations = [float(n["duration_s"]) for n in lines]
    track = manifest["track"]
    if track is not None and float(track.get("duration_s") or 0) > 0:
        # A recipe runs no longer than this on the track alone, so a line spread past it would
        # start after the video ends.
        total = min(float(track["duration_s"]), AUTO_CAP_S)
        beats, downbeats = track.get("beats") or [], track.get("downbeats") or []
        confidence = float(track.get("downbeat_confidence") or 0.0)
    else:
        total = sum(durations) + _NARRATION_AIR_S * (len(lines) + 1)
        beats, downbeats, confidence = [], [], 0.0
    starts = narration.suggest_starts(
        durations, total_s=total, beats=beats, downbeats=downbeats, confidence=confidence
    )
    for line, start in zip(lines, starts, strict=True):
        line["suggested_start_s"] = start


def _orientation(width: int, height: int) -> str:
    # Within 2% is square: a 1080x1072 crop reads as square to anyone laying out a page.
    if abs(width - height) <= 0.02 * max(width, height):
        return "square"
    return "landscape" if width > height else "portrait"


def sung_lines(found: dict | None) -> list[dict[str, Any]]:
    """The lyric check's heard lines, in seconds, for the page's JBFX.lyrics: a line never
    heard (skipped, or with no times) is left out rather than guessed at."""
    if not found or found.get("state") != "done":
        return []
    out: list[dict[str, Any]] = []
    for ln in found.get("lines") or []:
        start, end = ln.get("start_ms"), ln.get("end_ms")
        if ln.get("status") == "skipped" or not isinstance(start, int) or not isinstance(end, int):
            continue
        out.append(
            {
                "text": str(ln.get("text") or ""),
                "section": str(ln.get("section") or ""),
                "start": round(start / 1000, 3),
                "end": round(max(end, start) / 1000, 3),
            }
        )
    return out


def _clock(seconds: float) -> str:
    whole = round(seconds)
    return f"{whole // 60}:{whole % 60:02d}"


def _track_line(track: dict[str, Any]) -> str:
    duration = float(track.get("duration_s") or 0)
    bpm = float(track.get("bpm") or 0)
    downbeats = [float(d) for d in track.get("downbeats") or []]
    confidence = float(track.get("downbeat_confidence") or 0)
    head = f"Track: {track['name']} {duration:.1f} s ({_clock(duration)})"
    silence = _silence_words(track, duration) + _fade_words(track, duration)
    if bpm <= 0:
        return f"{head}, no steady beat (recipes cut evenly).{silence}"
    gaps = [b - a for a, b in zip(downbeats, downbeats[1:], strict=False)]
    bar_s = statistics.median(gaps) if gaps else audio_data.BEATS_PER_BAR * 60.0 / bpm
    trust = ""
    if len(downbeats) < 2:
        trust = " (too few bars, so recipes cut evenly)"
    elif confidence < audio_data.DOWNBEAT_TRUST:
        trust = " (which beat starts the bar is a guess; cuts still land every 4 beats)"
    shown = ", ".join(f"{t:.2f}" for t in downbeats[:_BARS_SHOWN])
    more = ", …" if len(downbeats) > _BARS_SHOWN else ""
    sung = int(track.get("lyric_lines") or 0)
    lyrics = f" {sung} sung lines are timed for JBFX.lyrics." if sung else ""
    return (
        f"{head}, {bpm:g} BPM, {len(downbeats)} bars, downbeat confidence {confidence:.2f}"
        f"{trust}; bar every {bar_s:.2f} s; bars at {shown}{more} s.{lyrics}{silence}"
    )


def _more_line(track: dict[str, Any]) -> str:
    """A song after the soundtrack: its length, tempo and fades, said briefly."""
    duration = float(track.get("duration_s") or 0)
    bpm = float(track.get("bpm") or 0)
    tempo = f", {bpm:g} BPM" if bpm > 0 else ", no steady beat"
    fades = ""
    body = track.get("body_s")
    if isinstance(body, list) and len(body) == 2:
        fades = (
            f"; its music runs {levels.clock(float(body[0]))}-{levels.clock(float(body[1]))}"
            " between its fades"
        )
    silence = _silence_words(track, duration)
    return f"Then: {track['name']} {duration:.1f} s ({_clock(duration)}){tempo}{fades}.{silence}"


def _fade_words(track: dict[str, Any], duration: float) -> str:
    """Where the track fades, and how a page repeats it: back to back, which the mix turns into
    a crossfade inside the music (`video.mix._crossfade`). Said for every track, since a
    generated one fades at both ends and a video often outruns it."""
    body = track.get("body_s")
    if not isinstance(body, list) or len(body) != 2:
        return ""
    start, end = float(body[0]), float(body[1])
    fades = []
    if start >= 0.5:
        fades.append(f"fades in until {levels.clock(start)}")
    if end <= duration - 0.5:
        fades.append(f"starts fading out at {levels.clock(end)}")
    said = f" Its music {' and '.join(fades)}." if fades else " It has no fade at either end."
    return said + (
        " To fill a longer video, play it again back to back (each copy's data-start where the"
        " last one's data-duration ends) and don't overlap them yourself: the mix overlaps each"
        f" join inside the music, past both fades and on the bar, with a {mix.CROSSFADE_S:g} s"
        " crossfade, and adds a play if the joins leave the music short of its end."
        ' data-crossfade="S" on the later copy sets that overlap'
        f" ({mix.MIN_CROSSFADE_S:g}-{mix.MAX_CROSSFADE_S:g} s; longer suits slow music), and"
        ' data-crossfade="off" keeps a join as written.'
    )


def _silence_words(track: dict[str, Any], duration: float) -> str:
    spans = [(float(a), float(b)) for a, b in track.get("silences") or []]
    if not spans:
        return ""
    shown = "; ".join(f"{levels.clock(a)}-{levels.clock(b)}" for a, b in spans[:6])
    said = f" WARNING, the track is silent at {shown}"
    a, b = spans[-1]
    if b >= duration - 0.2 and a > 0:
        said += (
            f": its music stops at {levels.clock(a)}. End the video by then, or give video_assets"
            " another track for a longer one; don't lay narration over the silence as if music"
            " were under it"
        )
    return said + "."


def narration_view(manifest_id: str, lines: list[dict[str, Any]]) -> ViewPayload:
    """The `narration_lines` card: the lines this call recorded, each an artifact the owner
    can play. Only the new ones, so a later call that keeps them doesn't show them twice. No
    URL or digest (invariant #9): the card fetches a line by manifest id and name."""
    return ViewPayload(
        view="narration_lines",
        surface="inline",
        data={
            "manifest_id": manifest_id,
            "lines": [
                {"name": n["name"], "text": n["text"], "duration_s": n["duration_s"]} for n in lines
            ],
        },
    )


def _video_line(video: Any) -> str:
    length = f", {_clock(video.duration_s)}" if video.duration_s else ""
    title = f" \u201c{video.title}\u201d" if video.title else ""
    return f"video_id {video.id}{title} ({video.status}{length})"


def _with_work(summary: ToolOutput, work: list[str]) -> ToolOutput:
    if not work:
        return summary
    return ToolOutput("\n".join([str(summary), *work]), result_brief=summary.result_brief)


def _summary(
    manifest_id: str, manifest: dict[str, Any], *, saved: bool, script: bool = False
) -> ToolOutput:
    pictures, clips = manifest["pictures"], manifest["clips"]
    track, lines = manifest["track"], manifest["narration"]
    out = [
        f"{'Video assets saved' if saved else 'This chat has video assets'}"
        f" (manifest_id {manifest_id}). A page uses them as assets/<name>."
    ]
    if pictures:
        shown = "; ".join(
            f"{p['name']} {p['width']}x{p['height']} {_orientation(p['width'], p['height'])}"
            for p in pictures
        )
        out.append(f"Pictures ({len(pictures)}): {shown}.")
    if clips:
        shown = "; ".join(
            f"{c['name']} {float(c['duration_s']):.1f} s"
            + (f" {c['width']}x{c['height']}" if c.get("width") else "")
            for c in clips
        )
        out.append(f"Clips ({len(clips)}): {shown}.")
    if track is not None:
        out.append(_track_line(track))
    for more in manifest.get("more_tracks") or []:
        out.append(_more_line(more))
    if manifest.get("more_tracks"):
        out.append(
            "Each song follows the one before it, back to back (the recipes play them in"
            " order, then start over): the mix crossfades each join inside the music. A page's"
            " audio reactions (JBFX, JBAudio: bars, beats, lyrics) follow every song as it is"
            " heard, so never analyze the audio yourself; a recipe's cuts and narration timed on"
            " the bar follow the first song's bars."
        )
    if lines:
        shown = "; ".join(
            f"{n['name']} {float(n['duration_s']):.1f} s suggested start"
            f" {float(n['suggested_start_s']):.2f} s"
            + (f' "{n["text"]}"' if script and n.get("text") else "")
            + _gestures_said(n)
            for n in lines
        )
        out.append(f"Narration ({len(lines)}): {shown}.")
    out.append(_NEXT)
    return ToolOutput("\n".join(out), result_brief=_brief(manifest))


def _brief(manifest: dict[str, Any]) -> str:
    parts = []
    for key, word in (("pictures", "picture"), ("clips", "clip"), ("narration", "line")):
        if n := len(manifest[key]):
            parts.append(f"{n} {word}{'s' if n != 1 else ''}")
    if manifest["track"] is not None:
        parts.append(f"track {_clock(float(manifest['track'].get('duration_s') or 0))}")
    if n := len(manifest.get("more_tracks") or []):
        parts.append(f"{n} more song{'s' if n != 1 else ''}")
    return ", ".join(parts) or "no assets"


def _gestures_said(line: dict[str, Any]) -> str:
    """The arm gestures a line's tags scripted, so the model sees its tags were taken."""
    moves = [g for g in line.get("gestures") or [] if isinstance(g, dict)]
    if not moves:
        return ""
    return " gestures " + ", ".join(
        f"{g.get('gesture')} at {float(g.get('start') or 0):.1f} s" for g in moves
    )
