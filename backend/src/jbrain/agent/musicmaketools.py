"""jerv's `generate_music` and `make_loop` tools: ACE-Step 1.5 on the box, from chat
(MUSIC_GEN_PLAN.md, M5).

It drives the ONE shared render core, `image_gen.render.ImageRenderService.music` — the same
co-load budget, floor watchdog, keep-warm timer and owner-only `generated_music` row the Music
launcher uses — so a track that will not fit beside the loaded language model comes back as a
refusal the model relays, never an eviction. Nothing here talks to ComfyUI or decides memory.

`make_loop` cuts a seamless loop of whole bars from a track (one from the chat, or one it
renders first from a prompt) with the loop toolkit (`music/loop.py`, pure numpy, off the event
loop), and stores it as its own FLAC row beside the track.

The result is the `generated_music` chat card. Its data slots are the row's musical frame, and
the card fetches the bytes from the owner-only audio route by `music_id` (never a URL from the
model). A chat track is stored outside the Music library (owner, 2026-12-14: jerv's music
should not land there by itself); the card's Add to library puts it in. Every failure is a
sentence for the model, not a stack trace.
"""

from __future__ import annotations

import asyncio
import math
import re
import uuid
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import structlog
from sqlalchemy import select

from jbrain import model_calls
from jbrain.agent.chat_images import CREW_TRACK_MISS, CrewReach, crew_reach, id_prefix
from jbrain.agent.clock import NEWS_CAME_IN, unless_news, until_done_seconds, until_ended
from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.musicrenders import ChatMusicRenders, MusicQueueFull, MusicRender, where
from jbrain.agent.renderqueue import admit_render, refund_render, render_purpose, render_turn
from jbrain.db.session import scoped_session
from jbrain.image_gen import catalog
from jbrain.image_gen.comfyui import (
    ImageGenError,
    ImageGenInterrupted,
    ImageGenUnsupported,
    OnProgress,
)
from jbrain.image_gen.gufo_music import (
    YUE2_BEAT_CHECKED,
    YUE2_LANGUAGES,
    YUE2_MAX_S,
    YUE2_MODEL,
)
from jbrain.image_gen.render import (
    MUSIC_BPM_RANGE,
    MUSIC_DEFAULT_BPM,
    MUSIC_DEFAULT_METRE,
    MUSIC_LANGUAGES,
    MUSIC_MAX_S,
    MUSIC_METRES,
    MUSIC_MIN_S,
    MUSIC_MODEL,
    ImageRenderService,
    ModelNotInstalledError,
    NoRoomError,
    RenderValidationError,
)
from jbrain.models.agent import AgentSession
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import abc_reshape, edit_plan, levels, loop_store, lyric_fit, splice, stems
from jbrain.music import loop as looper
from jbrain.music.lyric_checker import LyricChecker
from jbrain.music.title import clean_title
from jbrain.storage import BlobStore

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# The launcher's own caps (api/music_render.PROMPT_MAX, LYRICS_MAX). Refused rather than cut,
# so the model knows when its words would not all have reached the encoder.
_PROMPT_MAX_CHARS = 2000
_LYRICS_MAX_CHARS = 4000
# The API's own `SCORE_MAX`: an edited six-minute score with room to spare.
_SCORE_MAX_CHARS = 20000
_DEFAULT_SECONDS = 60.0
# The launcher's shortest "auto" length for a song.
_SONG_MIN_S = 30.0
# The tool's plain words for the music models; the ids stay the render core's. YuE2 is Gufo's
# (docs/plans/YUE2_MUSIC_PLAN.md), refused by the core while it is probe-only.
_MODELS = {"standard": MUSIC_MODEL, "xl": "ace-step-1.5-xl-turbo", "yue2": YUE2_MODEL}
# "6" is compound 6/8 everywhere a person reads it (the launcher, the card).
_METRE_LABELS = {"2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8"}
# YuE2 sang over ambient beds asked for with no lyrics (owner, 2026-12-20: "it generated lyrics
# even when they didn't put [them] in"), although Gufo's docs say leaving them out is an
# instrumental; so jerv's instrumentals are ACE-Step's, and a YuE2 take needs words to sing.
_YUE2_SINGS_ANYWAY = (
    "YuE2 is only for songs with lyrics: given none it still sings. For an instrumental use"
    " standard or xl, or pass the `lyrics` to sing."
)

# Game music wants long loops, minutes not seconds (owner, 2026-12-14: "don't cut it all
# short"): a new track defaults to 32 bars. 256 is a chosen cap, past any loop anyone asks for.
_DEFAULT_LOOP_BARS = 32
_MAX_LOOP_BARS = 256

# Every failure the render core is documented to raise; anything else is a bug and
# propagates to the loop's own handler rather than being dressed up as a sentence.
_RENDER_ERRORS = (NoRoomError, ModelNotInstalledError, RenderValidationError, ImageGenError)
_RENDER_MISS = "No music render with that id is in this chat."
# The render core's refusals before any GPU work (renderqueue._NOT_RENDERED's music share).
_NOT_RENDERED = (NoRoomError, ModelNotInstalledError, RenderValidationError)


def _chat(ctx: ToolContext) -> uuid.UUID | None:
    try:
        return uuid.UUID(ctx.agent_session_id) if ctx.agent_session_id else None
    except ValueError:
        return None


def build_music_make_handlers(
    render: ImageRenderService,
    blob_store: BlobStore,
    repo: GeneratedMusicRepo,
    maker: async_sessionmaker[AsyncSession],
    *,
    lyric_checker: LyricChecker | None = None,
    stems_client: stems.StemsClient | None = None,
    renders: ChatMusicRenders | None = None,
) -> dict[str, ToolHandler]:
    """Wire the handlers to the shared render core (main.py builds these only when the ComfyUI
    gate built `render`, so a box without on-box generation drops these tools). `track_lyrics`
    is wired only with a lyric checker, which needs the box's whisper; `edit_music`'s `remove`
    only with the stems sidecar. With `renders`, a chat's `generate_music` and score edits run
    beside the turn (`agent/musicrenders.py`) and `music_status` and `stop_music` follow them."""
    yue2 = catalog.get(YUE2_MODEL)
    yue2_offered = yue2 is not None and not yue2.probe_only

    async def _find(ctx: ToolContext, music_id: str) -> GeneratedMusic | str:
        """The track by id, or by its library name when the owner named a song made on the
        Music screen, which no result in this chat ever gave an id for. A miss is the words
        to hand back. A builder names a track by id alone, within its crew's reach."""
        if (still := await _still_rendering(ctx, music_id)) is not None:
            return still
        if (reach := crew_reach(ctx)) is not None:
            return await _crew_track(ctx, reach, music_id) or CREW_TRACK_MISS
        async with scoped_session(maker, ctx.session) as session:
            if re.fullmatch(r"[0-9a-fA-F-]{8,36}", music_id):
                found = await repo.get(session, music_id) or await repo.get_by_prefix(
                    session, music_id.lower()
                )
                if found is not None:
                    return found
            named = await repo.find_by_title(session, music_id)
        exact = [r for r in named if r.title.strip().lower() == music_id.lower()]
        if exact:
            # A song the owner filed wins over a newer chat track of the same name: a builder
            # can title its track anything, and the owner's name means the owner's song.
            filed = [r for r in exact if r.in_library]
            return (filed or exact)[0]
        if len(named) == 1:
            return named[0]
        if named:
            names = "; ".join(f"{r.title} ({str(r.id)[:8]})" for r in named)
            return f"Several songs match {music_id!r}: {names}. Pass the one meant by its id."
        return (
            f"No track {music_id}. Use a music_id a generate_music or edit_music result gave,"
            " or the song's name as the Music screen shows it."
        )

    async def _still_rendering(ctx: ToolContext, music_id: str) -> str | None:
        """A track asked for by the id of a render still running, within the caller's reach,
        has no row yet: say to wait rather than call it a miss."""
        prefix = music_id.strip().lower().removeprefix("music:")
        chat = _chat(ctx)
        if renders is None or chat is None or not re.fullmatch(r"[0-9a-f-]{8,36}", prefix):
            return None
        running = [r for r in renders.matching(prefix) if r.state == "rendering"]
        hits = await _reachable(ctx, chat, running) if running else []
        if len(hits) != 1:
            return None
        found = hits[0]
        return (
            f"Track {found.id} is still rendering, so it can't be used yet. Check it with"
            " music_status (wait_s waits until it is made), then try again."
        )

    async def _crew_track(
        ctx: ToolContext, reach: CrewReach, music_id: str
    ) -> GeneratedMusic | None:
        """A track a builder may remix or loop: one its crew made, or one jerv handed it
        (BUILDER_AGENTS_PLAN.md §4.3). Never by name: a name reaches the owner's library."""
        # The shelf's own key (`music:<id>`, as find_artifacts and a handover name it) is the id.
        kind, _, raw = music_id.strip().rpartition(":")
        prefix = id_prefix(raw) if kind.lower() in ("", "music") else None
        if reach.chat is None or prefix is None:
            return None
        async with scoped_session(maker, ctx.session) as session:
            return await repo.get_in_crew(session, prefix, chat=reach.chat, granted=reach.music)

    async def generate_music_tool(arguments: dict, ctx: ToolContext) -> str:
        try:
            kw = _fresh(arguments, await render.usable_music_models())
        except _Invalid as exc:
            return str(exc)
        return await _render_and_show(kw, ctx, "generate_music")

    async def edit_music_tool(arguments: dict, ctx: ToolContext) -> str:
        music_id = str(arguments.get("music_id") or "").strip()
        source = await _find(ctx, music_id)
        if isinstance(source, str):
            return source
        if arguments.get("remove") or arguments.get("keep") or arguments.get("levels"):
            return await _remix(arguments, source, ctx)
        if not yue2_offered:
            return (
                "Only `remove`, `keep` and `levels` work on this box yet: YuE2 isn't offered,"
                " so a song can't be rendered again from its score."
            )
        if not source.score_abc:
            return (
                "That track has no score, so only `remove`, `keep` and `levels` can change it:"
                " only a YuE2 song is written from one. For any other change make a new one"
                " with generate_music."
            )
        try:
            kw = _edit(arguments, source)
        except _Invalid as exc:
            return str(exc)
        return await _render_and_show(kw, ctx, "edit_music")

    async def _remix(arguments: dict, source: GeneratedMusic, ctx: ToolContext) -> str:
        """The exact take without (or with only) the named stems (YUE2_MUSIC_PLAN §6b)."""
        mixed_with = [k for k in _RENDER_FIELDS if arguments.get(k) not in (None, "")]
        if mixed_with:
            return (
                "`remove`, `keep` and `levels` change the mix of the take as it is, so they go"
                f" in a call of their own, without {', '.join(f'`{k}`' for k in mixed_with)}."
            )
        if stems_client is None or not stems_client.configured:
            return "Stems aren't set up on this box, so a take's instruments can't be remixed."
        try:
            gains = stems.check_gains(_gains(arguments))
        except stems.StemsError as exc:
            return str(exc)
        emit = ctx.emit_progress

        def on_split(done: float) -> None:
            if emit is not None:
                pct = round(done * 100)
                emit(pct, 100, None, f"Splitting the song into stems, {pct}% done")

        # A split runs on the GPU too, so it takes the turn's render slot and a builder's cap; a
        # mix of stems already split is CPU work and needs neither. A loop never splits.
        if source.loop_bars is not None:
            return "A loop can't be split: split the song it came from, then loop the mix."
        split_needed = not source.stems
        if split_needed and (refused := admit_render(ctx, "edit_music")):
            return refused
        try:
            async with render_turn(ctx, "edit_music") if split_needed else nullcontext():
                if emit is not None and not source.stems:
                    emit(0, 100, None, "Splitting the song into stems")
                split = await stems.split_track(
                    source,
                    ctx=ctx.session,
                    client=stems_client,
                    blob_store=blob_store,
                    repo=repo,
                    maker=maker,
                    on_split=on_split,
                )
                if emit is not None:
                    emit(0, 0, None, "Mixing the stems")
                row = await stems.store_mix(
                    split,
                    gains,
                    ctx=ctx.session,
                    blob_store=blob_store,
                    repo=repo,
                    maker=maker,
                    in_library=False,
                    agent_session_id=ctx.agent_session_id,
                )
        except stems.StemsError as exc:
            return str(exc)
        return _shown_mix(row, stems.mix_label(gains), await _measure(row))

    async def track_score_tool(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        music_id = str(arguments.get("music_id") or "").strip()
        row = await _find(ctx, music_id)
        if isinstance(row, str):
            return row
        if not row.score_abc:
            return "That track has no score: only a YuE2 song is written from one."
        return ToolOutput(
            f"The ABC score of {row.title or 'this song'} ({row.bpm} BPM, {row.keyscale},"
            f" {row.timesignature} beats a bar). To change notes or chords, edit only what was"
            f" asked and pass the whole score to edit_music.\n\n{row.score_abc}",
            result_brief=f"{row.bpm} BPM · {row.keyscale}",
        )

    async def song_versions_tool(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        """The song's Versions tab from chat: list them, play one (`show`), keep one (`keep`)."""
        music_id = str(arguments.get("music_id") or "").strip()
        song = await _find(ctx, music_id)
        if isinstance(song, str):
            return song
        async with scoped_session(maker, ctx.session) as session:
            family = await repo.family(session, str(song.id), limit=_VERSIONS_CAP)
        tags = {str(r.id): f"v{i + 1}" for i, r in enumerate(family)}
        show = str(arguments.get("show") or "").strip()
        keep = str(arguments.get("keep") or "").strip()
        if show and keep:
            return "`show` plays a version and `keep` keeps one: one of the two in a call."
        picked = _version_of(family, tags, show or keep) if show or keep else None
        if (show or keep) and picked is None:
            return f"No version {show or keep} of this song. {versions_list(family, tags, song)}"
        if picked is not None and show:
            return ToolOutput(
                f"{tags[str(picked.id)]} of {song.title or 'the song'} shown (music_id"
                f" {picked.id}: {version_what(picked, family)}). The owner plays it from the"
                " card. Do not paste a link.",
                view=music_view(picked),
                result_brief=tags[str(picked.id)],
            )
        if picked is not None:
            async with scoped_session(maker, ctx.session) as session:
                kept = await repo.file(session, str(picked.id), starred=True, in_library=True)
            if kept is None:
                return "That version was deleted."
            family = [kept if r.id == kept.id else r for r in family]
            note = f"{tags[str(kept.id)]} is starred and in the owner's songs.\n\n"
            return ToolOutput(
                note + versions_list(family, tags, song), result_brief=f"kept {tags[str(kept.id)]}"
            )
        return ToolOutput(versions_list(family, tags, song), result_brief=f"{len(family)} versions")

    async def _render_and_show(kw: dict[str, Any], ctx: ToolContext, tool: str) -> ToolOutput | str:
        model, seconds = kw["model"], kw["duration_s"]
        chat = _chat(ctx)
        if renders is not None and chat is not None:
            return _start_in_background(kw, ctx, tool, chat)
        if refused := admit_render(ctx, tool):
            return refused
        try:
            async with render_turn(ctx, tool):
                row = await render.music(
                    ctx.session,
                    **kw,
                    on_progress=(
                        _song_progress(ctx)
                        if model == YUE2_MODEL or seconds is None
                        else _progress(ctx, seconds)
                    ),
                    in_library=False,
                    agent_session_id=ctx.agent_session_id,
                )
        except _RENDER_ERRORS as exc:
            return _failure(exc)
        heard = await _measure(row)
        if lyric_checker is None or not lyric_checker.wants(row):
            return _shown(row, heard=heard)
        # The song isn't finished until jerv knows which lines it sang: holding the call for
        # the check lets the turn offer another take instead of calling a short song done.
        key = str(row.id)
        lyric_checker.start(ctx.session, key)
        if ctx.emit_progress is not None:
            ctx.emit_progress(0, 0, None, "Checking the lyrics")
        checked_in_time = await unless_news(ctx, lyric_checker.wait(key, _LYRICS_WAIT_S))
        if checked_in_time != (True, True):
            return _shown(row, checking=True, heard=heard)
        async with scoped_session(maker, ctx.session) as session:
            checked = await repo.get(session, key)
        found = checked.lyric_check if checked else None
        if not found or found.get("state") not in ("done", "failed"):
            # The check ended without storing a verdict (it logged why): leave it to
            # track_lyrics rather than return a result that reads as complete.
            return _shown(row, checking=True, heard=heard)
        return _shown(row, check=found, heard=heard)

    def _start_in_background(
        kw: dict[str, Any], ctx: ToolContext, tool: str, chat: uuid.UUID
    ) -> ToolOutput | str:
        """Start the render beside the turn and hand back its card at once. It takes no slot
        in the turn's render queue (the render core makes one track at a time anyway), but
        counts against the crew's caps like any render."""
        assert renders is not None
        if refused := admit_render(ctx, tool):
            return refused
        row_id = uuid.uuid4()

        async def run(on_progress: OnProgress) -> GeneratedMusic:
            try:
                with model_calls.about(purpose=render_purpose(tool)):
                    row = await render.music(
                        ctx.session,
                        **kw,
                        on_progress=on_progress,
                        in_library=False,
                        agent_session_id=ctx.agent_session_id,
                        row_id=row_id,
                    )
            except _NOT_RENDERED:
                # Refused before any GPU work: its place in the crew's caps goes back.
                refund_render(ctx, tool)
                raise
            if lyric_checker is not None and lyric_checker.wants(row):
                # Started now so the verdict is in by the time anyone asks; the card shows it.
                lyric_checker.start(ctx.session, str(row.id))
            return row

        title = str(kw.get("title") or "")
        try:
            # A builder's track notifies no one: jerv places it (BUILDER_AGENTS_PLAN B4c).
            renders.start(
                ctx.session, run, chat=chat, row_id=row_id, title=title, notify=ctx.depth == 0
            )
        except MusicQueueFull as exc:
            refund_render(ctx, tool)
            return f"Nothing was started: {exc}"
        return ToolOutput(
            f"Track {row_id} is rendering (music_id {row_id}). It renders on its own, so carry"
            " on with anything else the ask needs; its card in the chat follows the render and"
            " becomes the player when it is done"
            + (", and the owner is notified then" if ctx.depth == 0 else "")
            + f". To see where it is, call music_status music_id={row_id}; to have the"
            " finished track before going on (to use it in a video, or to say it is done),"
            " call music_status with wait_s to wait until it is done. To end it (the wrong"
            " prompt, or the owner says stop), call stop_music. Don't call generate_music again"
            " for it.",
            view=rendering_view(row_id, kw, title),
            result_brief="rendering",
        )

    async def _crew_render(ctx: ToolContext, wanted: str) -> MusicRender | str:
        """A chat render by full id or prefix: the caller's own, or for jerv one its builders
        started. Another chat's is a miss, as its tracks are."""
        assert renders is not None
        chat = _chat(ctx)
        if chat is None:
            return "Music renders are made in a chat; this turn has none."
        prefix = wanted.strip().lower().removeprefix("music:")
        if len(prefix) < 8 or not re.fullmatch(r"[0-9a-f-]+", prefix):
            return "music_id must be a music_id from this chat, or its first 8+ characters."
        hits = await _reachable(ctx, chat, renders.matching(prefix))
        if len(hits) > 1:
            return f"{len(hits)} music renders in this chat start {prefix}; give more of the id."
        return hits[0] if hits else _RENDER_MISS

    async def _reachable(
        ctx: ToolContext, chat: uuid.UUID, found: list[MusicRender]
    ) -> list[MusicRender]:
        """The caller's own renders, and for jerv its builders' (a session whose parent is the
        chat). Nothing of another chat's is said, not even that it exists."""
        mine = [r for r in found if r.chat == chat]
        others = {r.chat for r in found if r.chat != chat}
        if ctx.depth != 0 or not others:
            return mine
        async with scoped_session(maker, ctx.session) as session:
            rows = await session.execute(
                select(AgentSession.id).where(
                    AgentSession.id.in_(others), AgentSession.parent_session_id == chat
                )
            )
            crew = {r for (r,) in rows.all()}
        return [r for r in found if r.chat == chat or r.chat in crew]

    async def music_status_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        wanted = str(arguments.get("music_id") or "")
        found = await _crew_render(ctx, wanted)
        if found == _RENDER_MISS:
            # Finished long enough ago to be forgotten here: its row answers for it.
            stored = await _find(ctx, wanted.strip().lower().removeprefix("music:"))
            if isinstance(stored, GeneratedMusic) and stored.agent_session_id is not None:
                return _shown(stored, heard=await _measure(stored), card=False)
            return (
                f"{_RENDER_MISS} A render still running when the box restarted is lost; start"
                " it again with generate_music."
            )
        if isinstance(found, str):
            return found
        wait_s = until_done_seconds(arguments.get("wait_s", 0))
        if found.state == "rendering" and wait_s:
            if ctx.emit_progress is not None:
                ctx.emit_progress(0, 0, None, "Waiting for the track to finish")
            if await until_ended(ctx, found.ended, wait_s) == "news":
                return ToolOutput(NEWS_CAME_IN, result_brief="news came in")
        if found.state == "rendering":
            assert renders is not None
            now = where(found, renders.stage_seconds(found))
            return ToolOutput(
                f"Track {found.id} is still rendering ({now}). Carry on with other work, or"
                " call music_status again with wait_s to wait until it is done.",
                result_brief="rendering",
            )
        if found.state == "stopped":
            return ToolOutput(
                f"Track {found.id} was stopped before it finished; nothing was kept.",
                result_brief="stopped",
            )
        if found.state == "failed" or found.row is None:
            return ToolOutput(
                found.error or "The render failed.", result_brief="failed", failed=True
            )
        row = found.row
        heard = await _measure(row)
        if lyric_checker is None or not lyric_checker.wants(row):
            return _shown(row, heard=heard, card=False)
        async with scoped_session(maker, ctx.session) as session:
            checked = await repo.get(session, str(row.id))
        verdict = checked.lyric_check if checked else None
        if not verdict or verdict.get("state") not in ("done", "failed"):
            return _shown(row, checking=True, heard=heard, card=False)
        return _shown(row, check=verdict, heard=heard, card=False)

    async def stop_music_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        assert renders is not None
        found = await _crew_render(ctx, str(arguments.get("music_id") or ""))
        if isinstance(found, str):
            return found
        if found.state == "rendering" and await renders.stop(found.id):
            return ToolOutput(
                f"Stopped the render of track {found.id}; nothing of it was kept. Its card in"
                " the chat now says it was stopped. Start the one you want with generate_music.",
                result_brief="stopped",
            )
        if found.state == "done":
            return (
                f"Track {found.id} had already finished, so there was nothing to stop; it is"
                " kept. Say so if it is not the one to keep."
            )
        return f"Track {found.id} is not rendering ({found.error or found.state}): nothing to stop."

    async def _measure(row: GeneratedMusic) -> levels.Levels | None:
        """The track's levels, or None when its audio can't be read: the silence check is a
        warning on top of a render, never a reason to lose one."""
        try:
            return await asyncio.to_thread(_levels_of, await blob_store.get(row.blob_sha256))
        except (FileNotFoundError, looper.LoopError) as exc:
            log.warning("music.levels_unread", music_id=str(row.id), error=str(exc))
            return None

    async def track_levels_tool(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        music_id = str(arguments.get("music_id") or "").strip()
        if not music_id:
            return "Give the music_id of a track (or the song's name as the Music screen shows it)."
        row = await _find(ctx, music_id)
        if isinstance(row, str):
            return row
        try:
            heard = await asyncio.to_thread(_levels_of, await blob_store.get(row.blob_sha256))
        except FileNotFoundError:
            return "That track's audio is missing from the box."
        except looper.LoopError as exc:
            return str(exc)
        try:
            # The decoded length, not the row's: an MP3's stored length can be off by a frame,
            # and the timeline must reach the audio's real end.
            start, end, step = _span(arguments, heard.duration_s)
        except _Invalid as exc:
            return str(exc)
        head = (
            f"Levels of {row.title or 'the track'} (music_id {row.id}, {heard.duration_s:.1f} s)."
        )
        parts = [head, levels.report(heard, step_s=step, start_s=start, end_s=end)]
        if (warned := levels.problem(heard, pointer=False)) is not None:
            parts.append(warned)
        return ToolOutput("\n".join(parts), result_brief=levels.brief(heard) or "no silence")

    async def make_loop_tool(arguments: dict, ctx: ToolContext) -> str:
        source_id = str(arguments.get("source_music_id") or "").strip()
        prompted = bool(str(arguments.get("prompt") or "").strip())
        if bool(source_id) == prompted:
            return (
                "make_loop needs exactly one source: source_music_id (a track from this chat) or"
                " prompt (style tags for a new track to loop), not both or neither."
            )
        try:
            bars = _bars(arguments)
            plan = _loop_render(arguments, bars) if prompted else None
        except _Invalid as exc:
            return str(exc)
        if plan is None:
            if (reach := crew_reach(ctx)) is not None:
                found = await _crew_track(ctx, reach, source_id)
                if found is None:
                    return CREW_TRACK_MISS
                source = found
            else:
                async with scoped_session(maker, ctx.session) as session:
                    source = await repo.get(session, source_id)
            if source is None:
                return (
                    f"No track {source_id}. Use a music_id a generate_music or make_loop result"
                    " gave in this chat, or pass a prompt to make a new one."
                )
            if source.model == YUE2_MODEL:
                return (
                    "make_loop can't loop a YuE2 song yet: its beat isn't checked against its"
                    " score. Use a standard or xl track, or a new prompt."
                )
            if source.loop_bars is not None:
                return (
                    "That track is already a seamless loop; it repeats as it is. To make a"
                    " different loop, use the track it came from or a new prompt."
                )
            if bars is None:
                try:
                    target = _loop_target_s(arguments)
                except _Invalid as exc:
                    return str(exc)
                if target is not None:
                    beats = int(source.timesignature or MUSIC_DEFAULT_METRE)
                    try:
                        bars = bars_for_seconds(target, source.bpm, beats)
                    except _Invalid as exc:
                        return str(exc)
        else:
            if refused := admit_render(ctx, "make_loop"):
                return refused
            try:
                async with render_turn(ctx, "make_loop"):
                    source = await render.music(
                        ctx.session,
                        prompt=plan.prompt,
                        duration_s=plan.seconds,
                        bpm=plan.bpm,
                        keyscale=_key(arguments),
                        timesignature=plan.metre,
                        seed=plan.seed,
                        model=plan.model,
                        on_progress=_progress(ctx, plan.seconds),
                        in_library=False,
                        agent_session_id=ctx.agent_session_id,
                    )
            except _RENDER_ERRORS as exc:
                return _failure(exc)
            bars = plan.bars
        if ctx.emit_progress is not None:
            ctx.emit_progress(0, 0, None, "Cutting a seamless loop")
        try:
            row, made = await loop_store.store_loop(
                source,
                bars,
                ctx=ctx.session,
                blob_store=blob_store,
                repo=repo,
                maker=maker,
                in_library=False,
                agent_session_id=ctx.agent_session_id,
            )
        except FileNotFoundError:
            return "That track's audio is missing from the box, so it cannot be looped."
        except looper.LoopError as exc:
            if plan is None or "holds at most" not in str(exc):
                return str(exc)
            # The new track is stored either way; name it so a retry does not render again.
            return (
                f"{exc} The track it rendered is kept (music_id {source.id}): make_loop it"
                " again with source_music_id and fewer bars."
            )
        return _shown_loop(row, made.score, made.start_s)

    async def track_lyrics_tool(arguments: dict, ctx: ToolContext) -> str:
        assert lyric_checker is not None  # only wired with one
        music_id = str(arguments.get("music_id") or "").strip()
        if not re.fullmatch(r"[0-9a-fA-F-]{8,36}", music_id):
            return "Give the music_id of a sung track from this chat (generate_music's result)."
        async with scoped_session(maker, ctx.session) as session:
            row = await repo.get(session, music_id) or await repo.get_by_prefix(
                session, music_id.lower()
            )
        if row is None:
            return f"No track {music_id}. Use a music_id a generate_music result gave."
        if not lyric_checker.wants(row):
            return "That track has no lyrics to check (an instrumental, or a loop)."
        key = str(row.id)
        if row.lyric_check is None and not lyric_checker.running(key):
            lyric_checker.start(ctx.session, key)
        if lyric_checker.running(key):
            if ctx.emit_progress is not None:
                ctx.emit_progress(0, 0, None, "Listening to the track's lyrics")
            if await unless_news(ctx, lyric_checker.wait(key, _LYRICS_WAIT_S)) != (True, True):
                return (
                    "The lyric check is still listening to the track (it takes about a minute"
                    " for three minutes of music). Call track_lyrics again shortly."
                )
            async with scoped_session(maker, ctx.session) as session:
                row = await repo.get(session, key)
            if row is None:
                return f"No track {music_id}."
        report = lyrics_report(row.lyric_check, words=bool(arguments.get("words")))
        return ToolOutput(report, result_brief=lyrics_brief(row.lyric_check))

    handlers: dict[str, ToolHandler] = {
        "generate_music": generate_music_tool,
        "make_loop": make_loop_tool,
        "song_versions": song_versions_tool,
        "track_levels": track_levels_tool,
    }
    # A score edit only once YuE2 is offered (Y1 lifts `probe_only`), so jerv is never handed a
    # tool that can only refuse; `remove` works on any track wherever the stems sidecar is.
    if yue2_offered:
        handlers["edit_music"] = edit_music_tool
        handlers["track_score"] = track_score_tool
    elif stems_client is not None and stems_client.configured:
        handlers["edit_music"] = edit_music_tool
    if lyric_checker is not None:
        handlers["track_lyrics"] = track_lyrics_tool
    if renders is not None:
        handlers["music_status"] = music_status_tool
        handlers["stop_music"] = stop_music_tool
    return handlers


# The Versions tab's own cap: a song's versions are dozens at most in use.
_VERSIONS_CAP = 100


def _version_of(
    family: list[GeneratedMusic], tags: dict[str, str], ref: str
) -> GeneratedMusic | None:
    """A version by its tag ("v3", as the list names it) or its id or first 8 characters."""
    ref = ref.strip().lower()
    for row in family:
        rid = str(row.id)
        if tags[rid] == ref or (len(ref) >= 8 and rid.startswith(ref)):
            return row
    return None


def version_what(row: GeneratedMusic, family: list[GeneratedMusic]) -> str:
    """What a version is, in the Versions tab's own words (SongVersions.tsx `describeVersions`),
    so chat and the tab read alike."""
    source = next((r for r in family if r.id == row.source_id), None)
    if row.loop_bars is not None:
        return f"Loop · {row.loop_bars} bars"
    if source is None:
        return "Original"
    if row.render_seconds == 0:
        # A mix renders nothing; store_mix names it "<song> (<mix label>)" or the label alone.
        said = re.search(r"\(([^)]+)\)\s*$", row.title)
        label = said.group(1) if said else row.title.strip().lower()
        return f"Mix · {label}" if label else "Mix"
    if row.window_start_s is not None and row.window_end_s is not None:
        return f"Part redone · {_secs(row.window_start_s)}–{_secs(row.window_end_s)}"
    parts = [
        name
        for name, a, b in (
            ("style", row.prompt, source.prompt),
            ("words", row.lyrics, source.lyrics),
        )
        if a.strip() != b.strip()
    ]
    if parts:
        said = " and ".join(parts)
        return f"{said[0].upper()}{said[1:]} changed"
    if row.seed != source.seed:
        return "New take"
    return "Score edited" if row.score_abc else "Rendered again"


def _secs(seconds: float) -> str:
    s = round(seconds)
    return f"{s // 60}:{s % 60:02d}"


def versions_list(family: list[GeneratedMusic], tags: dict[str, str], song: GeneratedMusic) -> str:
    """Every version, oldest first, as lines jerv can read back and name by tag."""
    by_id = {r.id: r for r in family}
    lines = []
    for row in family:
        src = by_id.get(row.source_id) if row.source_id else None
        marks = [
            "this one" if row.id == song.id else "",
            "starred" if row.starred else "",
            "in the owner's songs" if row.in_library else "not in the owner's songs",
        ]
        lines.append(
            f"{tags[str(row.id)]} (music_id {row.id}): {version_what(row, family)}"
            f"{f', from {tags[str(src.id)]}' if src else ''} · {_secs(row.duration_s)} · "
            + ", ".join(m for m in marks if m)
        )
    return (
        f"{len(family)} version{'s' if len(family) != 1 else ''} of"
        f" {song.title or 'the song'}, oldest first:\n"
        + "\n".join(lines)
        + "\n\nPass `show` with a tag to play one in the chat, or `keep` to star it and put it"
        " in the owner's songs."
    )


# A tool call holds the turn; past this the model is told to ask again.
_LYRICS_WAIT_S = 90.0
# The arguments that make a new take, which a stems mix of the take as it is can't carry.
_RENDER_FIELDS = ("style", "score", "lyrics", "section", "start", "end", "key", "tempo", "longer")
# Skipped lines named in generate_music's result; the rest are counted.
_VERDICT_LINES = 6
# An 8 min song is a couple of thousand words; more than this is a transcript gone wild.
_WORDS_CAP = 2500


def _clock(ms: int | None) -> str:
    if ms is None:
        return "-"
    return f"{ms // 60000}:{(ms % 60000) / 1000:04.1f}"


def lyrics_brief(found: dict | None) -> str:
    """The step row's few words: the share of lines sung, and how many were skipped."""
    if not found or found.get("state") != "done":
        return "not checked"
    lines = found.get("lines") or []
    skipped = sum(1 for ln in lines if ln.get("status") == "skipped")
    sung = f"{round(float(found.get('coverage') or 0) * 100)}% sung"
    return f"{sung} · {skipped} skipped" if skipped else sung


def lyrics_report(found: dict | None, *, words: bool = False) -> str:
    """The stored check as the model reads it: coverage, then each line with its status,
    times (m:ss.s) and confidence, and the heard words when asked for."""
    if not found or found.get("state") == "none":
        return "This track's lyrics have not been checked yet."
    if found.get("state") == "failed":
        return f"The lyric check failed: {found.get('error') or 'unknown reason'}"
    lines = found.get("lines") or []
    skipped = [ln for ln in lines if ln.get("status") == "skipped"]
    changed = [ln for ln in lines if ln.get("status") == "changed"]
    coverage = round(float(found.get("coverage") or 0) * 100)
    head = (
        f"Lyric check: {coverage}% of {len(lines)} lines sung"
        f" ({len(changed)} changed, {len(skipped)} skipped)."
        " Times are when each line is sung (m:ss.s), from the box's speech recognizer;"
        " confidence is its certainty (0-1), lower on sung words than on speech."
    )
    if found.get("by") == "alignment":
        head += " The language model did not review the doubtful lines, so treat them loosely."
    if skipped:
        head += (
            " If the owner wants every line, offer another take (a new seed), or a longer"
            " track if the song is tight for its length."
        )
    rows = [head, "", "line | section | status | start | end | confidence | text | heard"]
    for ln in lines:
        heard = ln.get("heard") or ""
        rows.append(
            f"L{ln.get('n')} | {ln.get('section') or '-'} | {ln.get('status')} |"
            f" {_clock(ln.get('start_ms'))} | {_clock(ln.get('end_ms'))} |"
            f" {float(ln.get('confidence') or 0):.2f} | {ln.get('text')} |"
            f" {heard if heard != ln.get('text') else '(as written)'}"
        )
    if words:
        heard = found.get("words") or []
        rows += ["", "Heard words (start-end, confidence):"]
        rows += [
            f"{_clock(w.get('s'))}-{_clock(w.get('e'))} {w.get('t')} ({float(w.get('c') or 0):.2f})"
            for w in heard[:_WORDS_CAP]
        ]
        if len(heard) > _WORDS_CAP:
            rows.append(f"(the first {_WORDS_CAP} of {len(heard)} words)")
    return "\n".join(rows)


class _Invalid(ValueError):
    """A bad argument; its message is the sentence the model gets back."""


def _loop_target_s(arguments: dict) -> float | None:
    seconds = _number(arguments, "seconds")
    if seconds is None:
        return None
    if not 2 <= seconds <= MUSIC_MAX_S:
        raise _Invalid(f"`seconds` must be from 2 to {MUSIC_MAX_S:g}.")
    return seconds


def bars_for_seconds(seconds: float, bpm: float, beats: int) -> int:
    """The whole bars nearest `seconds` at this tempo, in whole 4-bar phrases once a phrase
    fits: a loop that ends mid-phrase is heard as a stumble at every repeat, so a 30 s ask at
    72 BPM is 8 bars (26.7 s), not 9 (owner, 2026-12-14: jerv spent a minute and a half on
    that arithmetic and landed on 9)."""
    bar_s = beats * 60.0 / bpm
    exact = seconds / bar_s
    if exact < looper.PHRASE_BARS:
        bars = max(1, math.floor(exact + 0.5))
    else:
        phrases = math.floor(exact / looper.PHRASE_BARS + 0.5)
        bars = max(looper.PHRASE_BARS, phrases * looper.PHRASE_BARS)
    if bars > _MAX_LOOP_BARS:
        raise _Invalid(
            f"{seconds:g} s is {bars} bars at {bpm:g} BPM, past the {_MAX_LOOP_BARS}-bar"
            " limit: ask for fewer seconds."
        )
    return bars


def _bars(arguments: dict) -> int | None:
    bars = _number(arguments, "bars")
    if bars is None:
        return None
    if not bars.is_integer() or not 1 <= bars <= _MAX_LOOP_BARS:
        raise _Invalid(f"`bars` must be a whole number from 1 to {_MAX_LOOP_BARS}.")
    return int(bars)


@dataclass(frozen=True)
class _LoopRender:
    """A new track sized to hold the loop asked for, with its intro, outro and join."""

    prompt: str
    seconds: float
    bpm: int | None
    metre: str | None
    seed: int | None
    model: str | None
    bars: int


# A bar is `beats` beats of the track's BPM, read as ACE-Step's time signature input reads it:
# its "6" (6/8) counts six beats a bar. A loop cut on that reckoning still lands on bar lines
# whichever beat the model felt, so at worst a "bar" here spans two of the music's. The track is
# rendered long enough that the loop comes from its body, clear of its intro and its ending
# (`looper.render_seconds`).
_loop_seconds = looper.least_render_seconds


def _loop_render(arguments: dict, bars: int | None) -> _LoopRender:
    # The model first: a yue2 loop is refused whatever else is wrong with the ask.
    model = _loop_model(arguments)
    prompt = _prompt(arguments)
    bpm = _bpm(arguments)
    metre = _metre(arguments)
    tempo = bpm or MUSIC_DEFAULT_BPM
    if (metre or MUSIC_DEFAULT_METRE) not in MUSIC_METRES:
        raise _Invalid("`time_signature` must be one of 2, 3, 4 or 6.")
    beats = int(metre or MUSIC_DEFAULT_METRE)
    # `bars` wins: `seconds` is read only without it.
    target = _loop_target_s(arguments) if bars is None else None
    if target is not None:
        bars = bars_for_seconds(target, tempo, beats)
    wanted = bars or _DEFAULT_LOOP_BARS
    # At the slowest tempo and the longest bar one bar always fits (9 s a bar, minutes a track),
    # so the default only satisfies the type checker.
    fits = max(
        (n for n in range(1, wanted + 1) if _loop_seconds(n, tempo, beats) <= MUSIC_MAX_S),
        default=1,
    )
    if bars is not None and fits < bars:
        if target is not None:
            longest = fits * beats * 60.0 / tempo
            raise _Invalid(
                f"At {tempo} BPM the longest loop a track holds is {longest:.0f} s ({fits} bars);"
                " ask for fewer seconds."
            )
        raise _Invalid(
            f"At {tempo} BPM a track holds at most {fits} bars of loop; ask for {fits} or fewer,"
            " or raise the `bpm`."
        )
    return _LoopRender(
        prompt=prompt,
        seconds=float(
            math.ceil(max(MUSIC_MIN_S, looper.render_seconds(fits, tempo, beats, MUSIC_MAX_S)))
        ),
        bpm=bpm,
        metre=metre,
        seed=_seed(arguments),
        model=model,
        bars=fits,
    )


def _prompt(arguments: dict) -> str:
    prompt = str(arguments.get("prompt") or "").strip()
    if not prompt:
        raise _Invalid(
            "Give a `prompt`: comma-separated style tags (genre, mood, instruments, timbre,"
            ' production), like "ambient, sci-fi, warm analog pads, slow, spacious reverb".'
        )
    if len(prompt) > _PROMPT_MAX_CHARS:
        raise _Invalid(f"The `prompt` is too long: at most {_PROMPT_MAX_CHARS} characters.")
    return prompt


def _lyrics(arguments: dict) -> str | None:
    """The words to sing, or None for an instrumental (the core then sends [Instrumental])."""
    lyrics = str(arguments.get("lyrics") or "").strip()
    if len(lyrics) > _LYRICS_MAX_CHARS:
        raise _Invalid(f"The `lyrics` are too long: at most {_LYRICS_MAX_CHARS} characters.")
    return lyrics or None


def _language(arguments: dict) -> str | None:
    value = str(arguments.get("language") or "").strip().lower()
    if not value:
        return None
    if value not in MUSIC_LANGUAGES:
        raise _Invalid(
            "`language` must be a code ACE-Step knows, like en, es, fr, de, it, pt, ja, ko or zh."
        )
    return value


def _model(arguments: dict) -> str | None:
    value = str(arguments.get("model") or "").strip().lower()
    if not value:
        return None
    if value not in _MODELS:
        raise _Invalid("`model` must be standard, xl or yue2.")
    return _MODELS[value]


def _loop_model(arguments: dict) -> str | None:
    model = _model(arguments)
    if model == YUE2_MODEL:
        raise _Invalid("make_loop can't use yue2 yet: use standard or xl.")
    return model


def _yue2_language(arguments: dict) -> str | None:
    value = str(arguments.get("language") or "").strip().lower()
    if value and value not in YUE2_LANGUAGES:
        raise _Invalid(
            "YuE2 sings English (en) and Chinese (zh) only. For another language use standard"
            " or xl."
        )
    return value or None


# A lyrics field that only says there are none, as a model writes it: "instrumental",
# "(no vocals)", "[none]".
_NO_WORDS = re.compile(
    r"[\[(]?\s*(instrumental|no\s+(vocals?|lyrics|words|singing)|none|n/?a)\s*[\])]?\.?",
    re.IGNORECASE,
)


def _sings(lyrics: str | None) -> bool:
    """Whether the lyrics have a line to sing: section tags alone, or a line that only says
    there are no words, are an instrumental."""
    if not lyrics or lyric_fit.counts(lyrics)[0] == 0:
        return False
    lines = [x.strip() for x in lyrics.splitlines() if x.strip()]
    return not all(_NO_WORDS.fullmatch(x) or lyric_fit.counts(x)[0] == 0 for x in lines)


def _default_model(arguments: dict, usable: list[str]) -> str | None:
    """The model when jerv names none (owner, 2026-12-20): a dedicated song with lyrics is
    YuE2's, which sings best, and anything else ACE-Step's. YuE2 only when it is usable and can
    take the ask (a language it sings, a length it reaches, 4/4), so a Spanish song, an
    eight-minute song or a waltz goes to ACE-Step instead of being refused or ignored. Never
    YuE2 for an instrumental (`_YUE2_SINGS_ANYWAY`). None leaves the choice to the render core,
    which refuses with the reason when nothing is switched on."""
    ace = [m for m in usable if m != YUE2_MODEL]
    first_ace = ace[0] if ace else None
    if YUE2_MODEL not in usable or not _sings(_lyrics(arguments)):
        return first_ace
    language = str(arguments.get("language") or "").strip().lower()
    seconds = arguments.get("seconds")
    # What YuE2 can't take is ACE-Step's; with both ACE-Step models off, None lets the core
    # say so rather than YuE2's refusal pointing at models that are switched off.
    if language and language not in YUE2_LANGUAGES:
        return first_ace
    if isinstance(seconds, int | float) and seconds > YUE2_MAX_S:
        return first_ace
    # Its score sets the meter, so an asked-for 3/4 or 6/8 is ACE-Step's to play.
    if str(arguments.get("time_signature") or "").strip() not in ("", "4"):
        return first_ace
    return YUE2_MODEL


def _fresh(arguments: dict, usable: list[str]) -> dict[str, Any]:
    """A new track's render arguments; `usable` is the render core's `usable_music_models`."""
    prompt = _prompt(arguments)
    bpm = _bpm(arguments)
    seed = _seed(arguments)
    lyrics = _lyrics(arguments)
    model = _model(arguments) or _default_model(arguments, usable)
    if model == YUE2_MODEL and not _sings(lyrics):
        raise _Invalid(_YUE2_SINGS_ANYWAY)
    if model == YUE2_MODEL:
        seconds: float | None = _yue2_seconds(arguments, lyrics, bpm)
        language = _yue2_language(arguments)
    else:
        seconds = _sung_seconds(arguments, lyrics, bpm)
        language = _language(arguments)
    return {
        "prompt": prompt,
        "duration_s": seconds,
        "bpm": bpm,
        "keyscale": _key(arguments),
        "timesignature": _metre(arguments),
        "seed": seed,
        "lyrics": lyrics,
        "language": language,
        "model": model,
        "title": clean_title(str(arguments.get("title") or "")),
    }


def _edit(arguments: dict, source: GeneratedMusic) -> dict[str, Any]:
    """One call's whole change to a YuE2 song (YUE2_MUSIC_PLAN Y3), as the render core's
    arguments: a new version from the song's score, with what the call changes (the style, the
    notes, the words) and the rest as it was, including the seed, so the take stays close. A
    `section` or a `start`/`end` window re-renders only that stretch and cuts it into the song on
    its bar lines; without one the whole song is rendered again. A `key` or `tempo` (Y6) is
    done to the score in code (`music/abc_reshape.py`) and the whole song rendered again; a
    `longer` keeps the song up to its old end and cuts the new bars on after it."""
    style = str(arguments.get("style") or "").strip() or source.prompt
    asked = str(arguments.get("score") or "").strip()
    if len(asked) > _SCORE_MAX_CHARS:
        raise _Invalid(f"The `score` is too long: at most {_SCORE_MAX_CHARS} characters.")
    score = asked or (source.score_abc or "")
    lyrics = _lyrics(arguments) if arguments.get("lyrics") else source.lyrics or None
    window = _edit_window(arguments, source)
    extend_from = None
    key = _text(arguments, "key")
    tempo, longer = _whole(arguments, "tempo"), _whole(arguments, "longer")
    if key is not None or tempo is not None or longer is not None:
        if window is not None:
            raise _Invalid(
                "`key`, `tempo` and `longer` change the whole song: leave out `section`,"
                " `start` and `end`."
            )
        if longer is not None and (arguments.get("style") or arguments.get("lyrics")):
            raise _Invalid(
                "`longer` keeps the song as it is up to its end, so the new bars must sound and"
                " sing like it: leave out `style` and `lyrics`, or change those first."
            )
        try:
            shaped = edit_plan.reshape_song(
                source, score=asked or None, key=key, tempo=tempo, longer=longer
            )
        except (abc_reshape.ReshapeError, splice.SpliceError) as exc:
            raise _Invalid(str(exc)) from exc
        if len(shaped.score) > _SCORE_MAX_CHARS:
            raise _Invalid("The longer score is past the longest a song can carry.")
        score, extend_from = shaped.score, shaped.extend_from_s
        if extend_from is not None and not YUE2_BEAT_CHECKED:
            raise _Invalid(
                "Making a song longer waits until YuE2's beat is checked on the box. A `key`"
                " or `tempo` change renders the whole song and works now."
            )
    return {
        "prompt": _prompt({"prompt": style}),
        "duration_s": None,
        "seed": source.seed,
        "lyrics": lyrics,
        "language": source.language,
        "model": YUE2_MODEL,
        "title": source.title,
        "score": score,
        "source_id": source.id,
        "window": window,
        "extend_from": extend_from,
    }


def _edit_window(arguments: dict, source: GeneratedMusic) -> tuple[float, float] | None:
    section = str(arguments.get("section") or "").strip()
    start, end = _number(arguments, "start"), _number(arguments, "end")
    if section and (start is not None or end is not None):
        raise _Invalid("Give a `section` or a `start` and `end`, not both.")
    if section:
        nth = _number(arguments, "occurrence") or 1
        try:
            return splice.section_window(source.lyric_check, section, int(nth))
        except splice.SpliceError as exc:
            raise _Invalid(str(exc)) from exc
    if (start is None) != (end is None):
        raise _Invalid("Give both `start` and `end` (seconds), or neither.")
    return (start, end) if start is not None and end is not None else None


def _yue2_seconds(arguments: dict, lyrics: str | None, bpm: int | None) -> float | None:
    """YuE2's cap, or None to let it choose its length (plan §5, "Lyric fit"). A cap too short
    for the lyrics is refused with ACE's sentence, since the song would end before its words."""
    seconds = _number(arguments, "seconds")
    if seconds is None:
        return None
    if not MUSIC_MIN_S <= seconds <= YUE2_MAX_S:
        raise _Invalid(f"YuE2's `seconds` must be between {MUSIC_MIN_S:g} and {YUE2_MAX_S:g}.")
    if not lyrics or lyric_fit.counts(lyrics)[0] == 0:
        return seconds
    tempo = bpm or MUSIC_DEFAULT_BPM
    found = lyric_fit.fit(lyrics, seconds, tempo, MUSIC_DEFAULT_METRE)
    if found.fits:
        return seconds
    keep = lyric_fit.lines_that_fit(lyrics, seconds, tempo, MUSIC_DEFAULT_METRE)
    raise _Invalid(
        f"These {found.sung_lines} sung lines need about {math.ceil(found.needed_s):g} seconds "
        f"at {tempo} BPM, and {seconds:g} seconds holds about {keep}. Leave `seconds` out and"
        f" YuE2 sizes the song to the words, or trim the lyrics to {keep} lines."
    )


def _whole(arguments: dict, name: str) -> int | None:
    value = _number(arguments, name)
    if value is None:
        return None
    if not value.is_integer():
        raise _Invalid(f"`{name}` must be a whole number.")
    return int(value)


def _number(arguments: dict, name: str) -> float | None:
    raw = arguments.get(name)
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise _Invalid(f"`{name}` must be a number.")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise _Invalid(f"`{name}` must be a number.") from None
    if not math.isfinite(value):
        raise _Invalid(f"`{name}` must be a number.")
    return value


def _seconds(arguments: dict) -> float:
    seconds = _number(arguments, "seconds")
    if seconds is None:
        return _DEFAULT_SECONDS
    if not MUSIC_MIN_S <= seconds <= MUSIC_MAX_S:
        raise _Invalid(f"`seconds` must be between {MUSIC_MIN_S:g} and {MUSIC_MAX_S:g}.")
    return seconds


def _sung_seconds(arguments: dict, lyrics: str | None, bpm: int | None) -> float:
    """The track's length, checked against its lyrics (`music/lyric_fit.py`): a song with no
    `seconds` is sized to its words, and one too short for them is refused before it renders,
    since ACE-Step would drop the lines that do not fit without a word. Lyrics of tags alone
    sing nothing, so they keep the instrumental default."""
    if not lyrics or lyric_fit.counts(lyrics)[0] == 0:
        return _seconds(arguments)
    metre = _metre(arguments) or MUSIC_DEFAULT_METRE
    if metre not in MUSIC_METRES:
        raise _Invalid("`time_signature` must be one of 2, 3, 4 or 6.")
    tempo = bpm or MUSIC_DEFAULT_BPM
    asked = _number(arguments, "seconds") is not None
    seconds = (
        _seconds(arguments)
        if asked
        else lyric_fit.auto_seconds(lyrics, tempo, metre, _SONG_MIN_S, MUSIC_MAX_S)
    )
    found = lyric_fit.fit(lyrics, seconds, tempo, metre)
    if found.fits:
        return seconds
    keep = lyric_fit.lines_that_fit(lyrics, seconds, tempo, metre)
    longer = lyric_fit.shortest_that_fits(found.needed_s)
    if longer > MUSIC_MAX_S:
        raise _Invalid(
            f"These {found.sung_lines} sung lines need about {math.ceil(found.needed_s):g} "
            f"seconds at {tempo} BPM, past the longest track ({MUSIC_MAX_S:g} seconds), and "
            f"ACE-Step drops the lines that do not fit. Trim the lyrics to "
            f"{lyric_fit.lines_that_fit(lyrics, MUSIC_MAX_S, tempo, metre)} lines."
        )
    raise _Invalid(
        f"These {found.sung_lines} sung lines need about {math.ceil(found.needed_s):g} seconds "
        f"at {tempo} BPM, and {seconds:g} seconds holds about {keep}; ACE-Step drops the lines "
        f"that do not fit. Either ask for {longer:g} seconds, or leave `seconds` out to size "
        f"it to the words, or trim the lyrics to {keep} lines."
    )


def _bpm(arguments: dict) -> int | None:
    bpm = _number(arguments, "bpm")
    if bpm is None:
        return None
    low, high = MUSIC_BPM_RANGE
    if not low <= bpm <= high:
        raise _Invalid(f"`bpm` must be between {low} and {high}.")
    return round(bpm)


def _seed(arguments: dict) -> int | None:
    """The seed, or None for a random one. The render core bounds it to its own range and
    refuses anything outside it with a sentence. A whole float (418230.0) is accepted: some
    grammars emit integers that way."""
    raw = arguments.get("seed")
    if raw is None or raw == "":
        return None
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    if isinstance(raw, bool) or not isinstance(raw, int | str):
        raise _Invalid("`seed` must be a whole number.")
    try:
        return int(raw)
    except ValueError:
        raise _Invalid("`seed` must be a whole number.") from None


def _text(arguments: dict, name: str) -> str | None:
    value = str(arguments.get(name) or "").strip()
    return value or None


# "D minor", "d min", "Dm", "F#", "Bb major": the shapes a model writes for a key. The one-letter
# shorthand is case-sensitive on purpose: "CM" is C major and "Cm" C minor.
_KEY_RE = re.compile(r"^([A-Ga-g])\s*([#b]?)\s*((?i:major|minor|maj|min)|M|m)?$")


def _key(arguments: dict) -> str | None:
    """The key in the render core's spelling ("D minor"). A shape this cannot read passes
    through unchanged, so the core's own refusal names the accepted form."""
    value = _text(arguments, "key")
    if value is None:
        return None
    match = _KEY_RE.match(value)
    if match is None:
        return value
    root, accidental, quality = match.groups()
    minor = quality is not None and (quality == "m" or quality.lower().startswith("min"))
    return f"{root.upper()}{accidental} {'minor' if minor else 'major'}"


def _metre(arguments: dict) -> str | None:
    """The beats per bar the render core wants ("4"), from "4" or "4/4" (models write both)."""
    value = _text(arguments, "time_signature")
    return value.split("/", 1)[0].strip() if value else None


def _progress(ctx: ToolContext, seconds: float) -> OnProgress | None:
    """The sampler's step onto the chat's live status line, when streaming. A track has no
    preview frame, so the label carries the step instead."""
    emit = ctx.emit_progress
    if emit is None:
        return None

    def on_progress(step: int, total: int, _preview: bytes | None) -> None:
        emit(step, total, None, f"Composing {seconds:g} s of music, step {step} of {total}")

    return on_progress


def _song_progress(ctx: ToolContext) -> OnProgress | None:
    """YuE2 reports a share done, not sampler steps, and its length is its own until it ends."""
    emit = ctx.emit_progress
    if emit is None:
        return None

    def on_progress(done: int, total: int, _preview: bytes | None) -> None:
        emit(done, total, None, f"Composing a song with YuE2, {done}% done")

    return on_progress


def rendering_view(row_id: uuid.UUID, kw: dict[str, Any], title: str) -> ViewPayload:
    """The `generated_music` card of a render still running: what was asked for, and the id
    its row will carry. The card polls the render's status and swaps the player in."""
    seconds = kw.get("duration_s")
    return ViewPayload(
        view="generated_music",
        surface="inline",
        data={
            "music_id": str(row_id),
            "status": "rendering",
            "title": title,
            "prompt": str(kw.get("prompt") or ""),
            "duration_s": float(seconds) if isinstance(seconds, int | float) else 0.0,
            "bpm": kw.get("bpm") or 0,
            "model": str(kw.get("model") or ""),
            "lyrics": str(kw.get("lyrics") or ""),
        },
    )


def music_view(row: GeneratedMusic) -> ViewPayload:
    """The `generated_music` card: the row's musical frame only. No URL (invariant #9): the
    card builds the audio fetch from `music_id`."""
    return ViewPayload(
        view="generated_music",
        surface="inline",
        data={
            "music_id": str(row.id),
            "title": row.title,
            "prompt": row.prompt,
            "duration_s": row.duration_s,
            "bpm": row.bpm,
            "keyscale": row.keyscale,
            "timesignature": row.timesignature,
            "seed": row.seed,
            "model": row.model,
            "render_seconds": row.render_seconds,
            "lyrics": row.lyrics,
            "language": row.language,
            "media_type": row.media_type,
            "loop_bars": row.loop_bars,
            "finish": row.finish,
        },
    )


def _shown(
    row: GeneratedMusic,
    *,
    checking: bool = False,
    check: dict | None = None,
    heard: levels.Levels | None = None,
    card: bool = True,
) -> ToolOutput:
    """The sentence for a stored track. `card` is False for a status check: the chat already
    shows the render's card, which became the player by itself."""
    metre = _METRE_LABELS.get(row.timesignature, row.timesignature)
    sung = f"sung in {row.language}" if row.lyrics else "instrumental"
    summary = (
        f"Track made and shown (music_id {row.id}, {row.duration_s:g} s at {row.bpm} BPM,"
        f" {row.keyscale}, {metre}, {sung}, seed {row.seed})."
        " The owner can play, loop, download it and add it to the Music library from the"
        " card; it is not in the library until they do. Describe it in a sentence from the"
        " prompt you gave; you cannot hear it. Do not paste a link. To vary it, call"
        " generate_music again with the same seed and a changed prompt, or a new seed for a"
        " different take."
    )
    if row.finish == "truncated":
        summary += (
            " YuE2 ended the song early (its length ran out before its plan did); it plays as"
            " it is. Say so, and offer a take with shorter lyrics or no `seconds` cap."
        )
    if checking:
        summary += (
            " The box is listening to the track to check it sang every lyric line (about a"
            " minute for three minutes of music): call track_lyrics with this music_id for"
            " which lines were sung or skipped and when, before you tell the owner it is"
            " complete."
        )
    brief = f"{row.duration_s:g} s · {row.bpm} BPM"
    if check is not None:
        summary += " " + lyrics_verdict(check)
        if check.get("state") == "done":
            brief += f" · {lyrics_brief(check)}"
    summary, brief = _with_silence(summary, brief, heard)
    return ToolOutput(summary, view=music_view(row) if card else None, result_brief=brief)


def _levels_of(data: bytes) -> levels.Levels:
    audio, rate = looper.decode(data)
    return levels.measure(audio, rate)


def _with_silence(summary: str, brief: str, heard: levels.Levels | None) -> tuple[str, str]:
    """The render's result with its silence check: a warning when the music stops early or
    has holes, one clause when it plays through (so jerv can say it was checked)."""
    if heard is None:
        return summary, brief
    warned = levels.problem(heard)
    if warned is None:
        return summary + " Silence check: sound plays through to the end.", brief
    return summary + " " + warned, f"{brief} · {levels.brief(heard)}"


# The finest a `track_levels` timeline steps, and how many rows it shows at most.
_LEVEL_STEP_MIN_S = 0.1
_LEVEL_ROWS = 90


def _span(arguments: dict, duration_s: float) -> tuple[float, float, float]:
    """`(start, end, step)` for a `track_levels` timeline: the whole track unless a window is
    asked for, stepped so it fits `_LEVEL_ROWS` rows."""
    start = _number(arguments, "start_s") or 0.0
    end = _number(arguments, "end_s")
    end = duration_s if end is None else min(end, duration_s)
    if start < 0 or end <= start:
        raise _Invalid(
            f"start_s must be 0 or more and end_s after it, inside the track's {duration_s:.1f} s."
        )
    asked = _number(arguments, "step_s")
    least = max(_LEVEL_STEP_MIN_S, (end - start) / _LEVEL_ROWS)
    if asked is None:
        asked = max(1.0, least)
    # Up to the next tenth, so the rounding never adds a row past the cap.
    return start, end, math.ceil(max(least, asked) * 10 - 1e-9) / 10


def lyrics_verdict(found: dict) -> str:
    """The finished check in a few sentences for generate_music's result: what was sung,
    the skipped lines by text, and what to offer; track_lyrics has the times."""
    if found.get("state") == "failed":
        return (
            f"The lyric check couldn't run ({found.get('error') or 'unknown reason'}), so"
            " whether every line was sung is unknown; track_lyrics can try again."
        )
    lines = found.get("lines") or []
    if not lines:
        return "The lyric check found no sung lines to compare; track_lyrics has what it heard."
    skipped = [ln for ln in lines if ln.get("status") == "skipped"]
    changed = [ln for ln in lines if ln.get("status") == "changed"]
    coverage = round(float(found.get("coverage") or 0) * 100)
    said = (
        f"The box listened to it: {coverage}% of {len(lines)} lyric lines sung"
        f" ({len(changed)} changed, {len(skipped)} skipped); the card shows the same."
    )
    if skipped:
        missing = "; ".join(f'"{ln.get("text")}"' for ln in skipped[:_VERDICT_LINES])
        more = len(skipped) - _VERDICT_LINES
        said += f" Skipped: {missing}" + (f" and {more} more." if more > 0 else ".")
        said += (
            " Tell the owner which lines were left out and offer another take (a new seed),"
            " or a longer track if the song is tight for its length; do not call it complete."
        )
    else:
        said += " Every line was sung."
    return said + " track_lyrics has each line's times."


def _shown_loop(row: GeneratedMusic, score: looper.SeamScore, start_s: float) -> ToolOutput:
    metre = _METRE_LABELS.get(row.timesignature, row.timesignature)
    seam = (
        "The join scored clean."
        if score.ok
        else (
            f"The join may be audible ({_seam_words(score)}): say so plainly, and offer another"
            " take (a new seed renders a different track) or a loop of a different length cut"
            " from the same track (source_music_id with other bars)."
        )
    )
    summary = (
        f"Seamless loop made and shown (music_id {row.id}, {row.loop_bars} bars of {metre} at"
        f" {row.bpm} BPM, {row.duration_s:.1f} s, cut from {start_s:.1f} s into track"
        f" {row.source_id}). {seam} The card plays it on repeat, and its Add to library"
        " files it in the Music library. You cannot hear it: describe it from the prompt."
        " Do not paste a link."
    )
    return ToolOutput(
        summary,
        view=music_view(row),
        result_brief=f"{row.loop_bars} bars · {'clean' if score.ok else 'check the join'}",
    )


def _stem_names(arguments: dict, name: str) -> list[str] | None:
    """A list argument the model may also send as one comma-separated string."""
    raw = arguments.get(name)
    if raw in (None, "", []):
        return None
    items = raw.split(",") if isinstance(raw, str) else raw if isinstance(raw, list) else [raw]
    return [str(item).strip() for item in items if str(item).strip()]


def _gains(arguments: dict) -> dict[str, float]:
    """The mix asked for: `remove` or `keep` sets whole stems on or off, and `levels` (percent,
    as the owner says it: "drums at 50%") sets one stem's level on top of that."""
    remove, keep = _stem_names(arguments, "remove"), _stem_names(arguments, "keep")
    gains = stems.gains_for(remove=remove, keep=keep) if remove or keep else {}
    off = {name for name, gain in gains.items() if gain == 0.0}
    raw = arguments.get("levels")
    if raw in (None, "", {}):
        return gains
    if not isinstance(raw, dict):
        raise stems.StemsError(
            'Give `levels` as stems and percents, like {"drums": 50, "vocals": 120}.'
        )
    for name, pct in raw.items():
        stem = str(name).strip().lower()
        if stem in off:
            raise stems.StemsError(
                f"{stem} is taken out by `remove` or `keep`, so it has no level to set."
            )
        try:
            if isinstance(pct, bool):
                raise TypeError
            level = float(pct)
        except (TypeError, ValueError):
            raise stems.StemsError(f"The level for {name!r} is a percent, like 50.") from None
        if not 0 <= level <= stems.GAIN_MAX * 100:
            raise stems.StemsError(
                f"A stem's level runs from 0 to {stems.GAIN_MAX * 100:g}%: {name} was {pct}."
            )
        gains[stem] = level / 100
    return gains


def _shown_mix(row: GeneratedMusic, label: str, heard: levels.Levels | None) -> ToolOutput:
    summary = (
        f"Mix made and shown (music_id {row.id}, {label}, from the exact take of track"
        f" {row.source_id}: every other note is as it was played). The owner can play it,"
        " download it and add it to the Music library from the card; the original stays."
        " Stems are pulled apart by a model, so a faint trace of what was taken out can"
        " remain in loud passages. Do not paste a link."
    )
    summary, brief = _with_silence(summary, label, heard)
    return ToolOutput(summary, view=music_view(row), result_brief=brief)


def _seam_words(score: looper.SeamScore) -> str:
    """What is wrong with a join, in words the model can pass on, worst first."""
    parts = []
    if score.fade_db >= looper.FADE_OK_DB:
        parts.append(f"it fades {score.fade_db:.0f} dB at one end, so it dips at each repeat")
    if score.level_db >= looper.LEVEL_OK_DB:
        parts.append(f"a {score.level_db:.1f} dB level step at the join")
    if score.spectral >= looper.SPECTRAL_OK:
        parts.append("the sound changes character across the join")
    if score.click >= looper.CLICK_OK:
        parts.append("a click at the wrap")
    return "; ".join(parts) or "a rough join"


def render_failure(exc: Exception) -> str:
    """A background render's failure in the words the tool returns: the same mapping."""
    return _failure(exc)


def _failure(exc: Exception) -> str:
    if isinstance(exc, NoRoomError):
        return (
            f"{exc} Tell the owner; nothing was unloaded. They can free memory, or ask again"
            " for a shorter track or the standard model."
        )
    if isinstance(exc, ModelNotInstalledError | RenderValidationError | ImageGenUnsupported):
        return str(exc)
    if isinstance(exc, ImageGenInterrupted):
        return "The owner stopped the render. Nothing was saved."
    # The raw error can carry ComfyUI's workflow-rejection body: logged, not handed over.
    log.warning("agent.music_make_failed", error=str(exc))
    return "The music model failed on that render. Tell the owner; trying again may work."
