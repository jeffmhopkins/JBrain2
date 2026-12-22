"""Runs the lyric check on a sung track in the background (MUSIC_GEN_PLAN.md, "Lyric check").

A check is Parakeet over the whole track (seconds for three minutes of music on the box's CPU)
and one small model call, so it never holds a request or a render: the launcher's job and
jerv's tool start it once the track is stored, and the result lands on the row for the card,
the launcher and jerv to read. Checks live in the API process like the music render jobs; a
restart loses only one in flight, and the owner can ask again.

Parakeet hears English only, so a song in another language is not checked at all: its words
would come back as English-sounding guesses and every line would read as wrong.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.llm import LlmRouter
from jbrain.models.music import GeneratedMusic, GeneratedMusicRepo
from jbrain.music import lyric_check
from jbrain.storage import BlobStore
from jbrain.transcribe import Transcript

log = structlog.get_logger()


def running_state() -> dict[str, Any]:
    """What a route answers for a track being checked; a fresh dict each time, since it lands
    on response models."""
    return {"version": lyric_check.VERSION, "state": "running"}


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, *, filename: str, media_type: str) -> Transcript: ...


_SUFFIX = {"audio/mpeg": "mp3", "audio/flac": "flac", "audio/wav": "wav", "audio/ogg": "ogg"}


class LyricChecker:
    """One check per track at a time; a second start while one runs joins it."""

    def __init__(
        self,
        transcriber: Transcriber,
        blob_store: BlobStore,
        repo: GeneratedMusicRepo,
        maker: async_sessionmaker[AsyncSession],
        router: LlmRouter | None,
        *,
        on_done: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._transcriber = transcriber
        self._blobs = blob_store
        self._repo = repo
        self._maker = maker
        self._router = router
        self._on_done = on_done
        self._tasks: dict[str, asyncio.Task[dict[str, Any] | None]] = {}
        # One check hears a track at a time: they share the box's one whisper, and several
        # renders finishing together would otherwise each send it a whole track at once.
        self._one_at_a_time = asyncio.Semaphore(1)

    @staticmethod
    def wants(row: GeneratedMusic) -> bool:
        """A track the check is for: one with lyrics that sing something. A loop is cut from
        a track whose own check already covers it, so it gets none."""
        return row.loop_bars is None and bool(lyric_check.sung_lines(row.lyrics or ""))

    def running(self, music_id: str) -> bool:
        task = self._tasks.get(music_id)
        return task is not None and not task.done()

    def start(self, ctx: SessionContext, music_id: str) -> asyncio.Task[dict[str, Any] | None]:
        task = self._tasks.get(music_id)
        if task is None or task.done():
            task = asyncio.create_task(self._run(ctx, music_id))
            self._tasks[music_id] = task
            task.add_done_callback(lambda _t, key=music_id: self._forget(key, _t))
        return task

    def _forget(self, music_id: str, task: asyncio.Task[Any]) -> None:
        if self._tasks.get(music_id) is task:
            del self._tasks[music_id]

    async def wait(self, music_id: str, seconds: float) -> bool:
        """Wait up to `seconds` for a running check; True when none is running at the end."""
        task = self._tasks.get(music_id)
        if task is None:
            return True
        done, _ = await asyncio.wait({task}, timeout=seconds)
        return bool(done)

    async def _run(self, ctx: SessionContext, music_id: str) -> dict[str, Any] | None:
        try:
            async with self._one_at_a_time:
                return await self._run_one(ctx, music_id)
        except Exception:
            # Nothing awaits a background check: a failure here would vanish as an unretrieved
            # task exception, so it is logged instead.
            log.exception("music.lyrics.run_failed", music_id=music_id)
            return None

    async def _run_one(self, ctx: SessionContext, music_id: str) -> dict[str, Any] | None:
        async with scoped_session(self._maker, ctx) as session:
            row = await self._repo.get(session, music_id)
        if row is None or not self.wants(row):
            return None
        try:
            result = await self._check(row, music_id)
        except Exception as exc:  # noqa: BLE001 — any failure is stored for the card to say
            log.warning("music.lyrics.check_failed", music_id=music_id, exc_info=True)
            result = lyric_check.failed(_reason(exc))
        async with scoped_session(self._maker, ctx) as session:
            await self._repo.set_lyric_check(session, music_id, result)
        log.info(
            "music.lyrics.checked",
            music_id=music_id,
            state=result.get("state"),
            coverage=result.get("coverage"),
        )
        if self._on_done is not None:
            await self._on_done(music_id)
        return result

    async def _check(self, row: GeneratedMusic, music_id: str) -> dict[str, Any]:
        if (row.language or "en").strip().lower().split("-")[0] not in ("en", "english"):
            return lyric_check.failed("The lyric check only hears English lyrics.")
        audio = await self._blobs.get(row.blob_sha256)
        suffix = _SUFFIX.get(row.media_type, "mp3")
        transcript = await self._transcriber.transcribe(
            audio, filename=f"track.{suffix}", media_type=row.media_type
        )
        found = await lyric_check.check(
            self._router,
            row.lyrics,
            transcript.words,
            language=row.language or "",
            ref=music_id,
        )
        if found is None:
            return lyric_check.failed("The lyrics have nothing to sing.")
        return found.to_json()


def _reason(exc: BaseException) -> str:
    """The owner's words for a failed check; the log has the trace."""
    name = type(exc).__name__
    if "Timeout" in name:
        return "Transcribing the track took too long."
    if "Connect" in name or "HTTP" in name:
        return "The box's speech recognizer couldn't be reached."
    if isinstance(exc, FileNotFoundError):
        return "The track's audio is missing from the box."
    return "The track couldn't be checked."
