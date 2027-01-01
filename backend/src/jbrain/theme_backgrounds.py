"""Chat background pictures for the owner's themes: made on the box, or from a photo.

**Making them.** One idea and a count become that many pictures, each a different take on the
idea, rendered one after another through the shared render core (`ImageRenderService`): the
same co-load budget as every other picture, so a set never evicts the language model, and a
set of ten waits its turn behind a chat's own picture rather than in front of it. Nothing
here blocks a chat: a job is a task in the api process that the phone checks on.

**The phone's shape.** The model draws tall pictures well up to its own size, not at a phone's
2400 pixels. So each picture is drawn at the core's `phone` aspect (9:20, the shape of a
modern phone) at its largest size, then scaled, never stretched, to cover the phone's own
screen (`Size`, sent by the phone) and centre-cropped, and stored as a JPEG. The prompt asks
for the busy part of the picture to stay out of the lower half, where the omnibox and the
chat's words sit.

**Every night.** The `refresh_theme_backgrounds` workflow action (worker, on a schedule the
owner sets on Ops → Automations; 02:30 owner-local by default) only marks the night due: the
render core lives in this process. The painter's loop sees the mark and makes each nightly
theme a fresh set of its count from its idea. The new set replaces the old only once at least
one new picture is made, so a failed night keeps yesterday's. A replaced picture is deleted
unless a conversation still wears it.

Jobs are kept in app.settings so a restart resumes them where they stopped.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import re
import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Final, Protocol, cast

import structlog
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.db.session import SessionContext, scoped_session
from jbrain.models.images import GeneratedImage, GeneratedImageRepo
from jbrain.storage import BlobStore
from jbrain.theme_series import ALL_TAKES, LIGHT_TAKES, night_turn, series
from jbrain.theme_store import COUNT_MAX, KeyValueStore, NoSuchTheme, Size, ThemeStore
from jbrain.workflow.registry import ActionSpec

log = structlog.get_logger(__name__)

JOBS_KEY: Final = "theme_bg_jobs"
NIGHTLY_DUE_KEY: Final = "theme_bg_nightly_due"
NIGHTLY_DONE_KEY: Final = "theme_bg_nightly_done"
NIGHTLY_ACTION: Final = "refresh_theme_backgrounds"
# Migration 0400's seeded trigger (the 02:30 schedule's), for run-now and its tests.
NIGHTLY_TRIGGER_ID: Final = "00000000-0000-0000-0000-000000130002"
NIGHTLY_SPEC: Final = ActionSpec(
    name=NIGHTLY_ACTION,
    version=1,
    handler=NIGHTLY_ACTION,
    domain_optional=True,
    mutating=True,
    cost_class="cheap",  # only marks the night due; the api process paints
    description="Make a fresh set of chat background pictures for every theme that asks for "
    "one each night.",
    category="maintenance",
)

# Provenance marks the rows as theme pictures, which keeps them out of the Images gallery.
PROVENANCE_MADE: Final = "theme_background"
PROVENANCE_PHOTO: Final = "theme_photo"
# The core's aspect for a phone, drawn at its largest size.
ASPECT: Final = "phone"
RESOLUTION: Final = "large"
DEFAULT_SIZE: Final = Size(w=1080, h=2400)
JPEG_QUALITY: Final = 88
PHOTO_MAX_BYTES: Final = 20 * 1024 * 1024
# A 12-48 MP phone photo fits (48 MP sensors save 12 MP by default); a decompression bomb
# doesn't. The same ceiling as a chat's images (agent/chat_images.py).
PHOTO_MAX_PIXELS: Final = 40_000_000
# Jobs open at once: one per theme, and a few in all, so a double tap or a retry loop can't
# queue hours of renders.
OPEN_JOBS_MAX: Final = 3
# A job that fails this many pictures in a row stops: the model is off, or there is no room.
FAILS_IN_ROW: Final = 2
POLL_S: Final = 60.0
JOBS_KEPT: Final = 10

# What every picture is asked to be. It describes only the picture, never what will sit on it:
# the model draws whatever a prompt names, so asking it to keep "text and a message box"
# readable, or for "no watermark", put a pale message-box panel and a little watermark bar into
# real sets (owner, 2026-12-27). klein runs at CFG 1 with no negative prompt, so leaving
# something out can only be done by never mentioning it.
_FRAME: Final = (
    "The artwork fills the whole image from edge to edge, one continuous scene. Toward the "
    "bottom it grows gently deeper in tone and calmer, with softer, larger shapes."
)
# An owner's "no UI components" or "without text" names the very thing to keep out, so such
# clauses are taken out of the idea before it is drawn.
_NEGATION = re.compile(
    r"(?:^|(?<=[,.;:!]))\s*(?:and\s+|but\s+)?"
    r"(?:no|without|don'?t (?:add|include|show|draw)|avoid|exclude)(?=\s)[^,.;:!]*",
    re.IGNORECASE,
)
# "with no cars and neon lights": the "with" goes too, and the clause stops at the next "and".
_INLINE_NEGATION = re.compile(
    r"\b(?:with\s+no|without|no)\s+(?:any\s+)?(?![0-9])[a-z][\w-]*(?:\s+[a-z][\w-]*)*?"
    r"(?=\s+(?:just|only|but|and|with)\b|[,.;:!]|$)",
    re.IGNORECASE,
)


def positive_idea(idea: str) -> str:
    """The idea with what it asks to leave out taken away (see _NEGATION)."""
    kept = _NEGATION.sub("", idea)
    kept = _INLINE_NEGATION.sub("", kept)
    kept = re.sub(r"\s+", " ", kept)
    kept = re.sub(r"^\s*(?:and|but|with)\s+", "", kept, flags=re.IGNORECASE)
    kept = re.sub(r"\s*([,.;:!])(?:\s*[,.;:!])+", r"\1", kept)
    return kept.strip(" ,.;:!") or "Soft abstract color"


# The frame every prompt ended with before 2026-12-27, kept only so its pictures' ideas read back.
_OLD_FRAME: Final = (
    "A tall phone wallpaper. Keep the lower half and the center calm and simple, with little "
    "detail, so text and a message box stay readable over it. No text, no letters, no words, "
    "no watermark, no frame, no people looking at the camera."
)


def prompt_for(idea: str, n: int, take: str | None = None) -> str:
    """Picture `n`'s prompt: the idea, its take (the series', else a lighting one), the frame."""
    take = take or LIGHT_TAKES[n % len(LIGHT_TAKES)]
    return f"{positive_idea(idea)}, {take}. {_FRAME}"


def idea_of(prompt: str) -> str:
    """The idea a picture was made from, read back from its prompt: the frame and the take
    come off, so "Use this idea" makes a new set of it rather than of one picture's take."""
    text = prompt.strip()
    for frame in (_FRAME, _OLD_FRAME):
        if text.endswith(frame):
            text = text[: -len(frame)].rstrip().rstrip(".").rstrip()
            break
    # Matched on the ending, not split at the last comma: three lighting takes hold a comma.
    take = next((t for t in ALL_TAKES if text.endswith(f", {t}")), None)
    if take:
        text = text[: -len(take) - 2]
    else:
        head, sep, tail = text.rpartition(", in ")
        if sep and tail.endswith(" tones"):
            text = head
    return text.strip()


def fit(data: bytes, size: Size) -> bytes:
    """Scale a picture to cover `size` without stretching, centre-crop it, and store it as a
    JPEG. A photo is turned upright first and leaves its EXIF (where it was taken) behind.
    A CMYK or palette file is turned to RGB; one too many pixels to decode raises ValueError."""
    try:
        opened = Image.open(io.BytesIO(data))
    except Image.DecompressionBombError as e:
        # Pillow's own, far higher ceiling; not an OSError, so said the same way as ours.
        raise ValueError("picture too large") from e
    with opened as raw:
        # Checked before the pixels are decoded: a small file can claim a huge canvas.
        if raw.width * raw.height > PHOTO_MAX_PIXELS:
            raise ValueError("picture too large")
        # A phone photo's color profile (Display P3) rides along, or its colors go flat.
        icc = raw.info.get("icc_profile")
        img = ImageOps.exif_transpose(raw).convert("RGB")
    out = ImageOps.fit(img, (size.w, size.h), Image.Resampling.LANCZOS, centering=(0.5, 0.5))
    buf = io.BytesIO()
    extra = {"icc_profile": icc} if isinstance(icc, bytes) else {}
    out.save(buf, "JPEG", quality=JPEG_QUALITY, progressive=True, **extra)
    return buf.getvalue()


class Renderer(Protocol):
    async def render_generate(
        self, *, prompt: str, aspect: str | None, resolution: str | None, seed: object = None
    ) -> tuple[bytes, Any, Any]: ...


@dataclass
class Job:
    id: str
    theme_id: str
    idea: str
    count: int
    size: Size
    replace: bool
    made: list[str]
    failed: int = 0
    state: str = "waiting"  # waiting | making | done | failed
    error: str = ""
    started_at: str = ""
    # Each picture's take, in order (theme_series.py); empty for the lighting takes.
    takes: list[str] = field(default_factory=list)

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "theme_id": self.theme_id,
            "idea": self.idea,
            "count": self.count,
            "size": self.size.model_dump(),
            "replace": self.replace,
            "made": self.made,
            "failed": self.failed,
            "state": self.state,
            "error": self.error,
            "started_at": self.started_at,
            "takes": self.takes,
        }

    @classmethod
    def of(cls, raw: Any) -> Job | None:
        try:
            d = cast(dict[str, Any], raw)
            return cls(
                id=str(d["id"]),
                theme_id=str(d["theme_id"]),
                idea=str(d["idea"]),
                count=max(1, min(COUNT_MAX, int(d["count"]))),
                size=Size.model_validate(d["size"]),
                replace=bool(d.get("replace")),
                made=[str(i) for i in d.get("made", [])],
                failed=int(d.get("failed", 0)),
                state=str(d.get("state", "waiting")),
                error=str(d.get("error", "")),
                started_at=str(d.get("started_at", "")),
                takes=[str(t) for t in d.get("takes", [])],
            )
        except (KeyError, TypeError, ValueError):
            return None

    @property
    def open(self) -> bool:
        return self.state in ("waiting", "making")


class PictureRows(Protocol):
    """Where the pictures are kept: a blob and a `generated_images` row each."""

    async def add(self, jpeg: bytes, prompt: str, provenance: str, size: Size) -> str: ...

    async def delete(self, image_ids: list[str]) -> int: ...

    async def older_than(self, cutoff: datetime) -> list[str]: ...

    async def prompt(self, image_id: str) -> str | None:
        """What a made picture was drawn from; None for a photo or a picture that's gone."""
        ...


class SqlPictureRows:
    def __init__(
        self,
        blobs: BlobStore,
        images: GeneratedImageRepo,
        maker: async_sessionmaker[AsyncSession],
        ctx: SessionContext,
    ) -> None:
        self._blobs = blobs
        self._images = images
        self._maker = maker
        self._ctx = ctx

    async def add(self, jpeg: bytes, prompt: str, provenance: str, size: Size) -> str:
        sha = await self._blobs.put(jpeg)
        async with scoped_session(self._maker, self._ctx) as session:
            row = await self._images.insert(
                session,
                blob_sha256=sha,
                kind="generate",
                model="photo" if provenance == PROVENANCE_PHOTO else "theme",
                prompt=prompt,
                source_sha256=None,
                width=size.w,
                height=size.h,
                steps=0,
                seed=0,
                provenance=provenance,
            )
        return str(row.id)

    async def delete(self, image_ids: list[str]) -> int:
        # The blob stays either way: blobs are content-addressed and keep-all (models/images.py).
        if not image_ids:
            return 0
        gone = 0
        async with scoped_session(self._maker, self._ctx) as session:
            for image_id in image_ids:
                gone += await self._images.delete(session, image_id)
        return gone

    async def older_than(self, cutoff: datetime) -> list[str]:
        async with scoped_session(self._maker, self._ctx) as session:
            rows = await session.execute(
                select(GeneratedImage.id).where(
                    GeneratedImage.provenance.in_((PROVENANCE_MADE, PROVENANCE_PHOTO)),
                    GeneratedImage.created_at < cutoff,
                )
            )
            return [str(r) for (r,) in rows.all()]

    async def prompt(self, image_id: str) -> str | None:
        async with scoped_session(self._maker, self._ctx) as session:
            row = await self._images.get(session, image_id)
        if row is None or row.provenance != PROVENANCE_MADE:
            return None
        return row.prompt


class NotAvailable(Exception):
    """The box has no image model, so nothing can be made."""


class Busy(Exception):
    """A set is already being made for this theme, or as many as the box takes at once."""


class BackgroundPainter:
    def __init__(
        self,
        themes: ThemeStore,
        settings: Callable[[], KeyValueStore],
        renderer: Callable[[], Renderer | None],
        rows: PictureRows,
        ctx: SessionContext,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._themes = themes
        self._settings = settings
        self._renderer = renderer
        self._rows = rows
        # The painter works for the owner alone: every row and setting it touches is theirs.
        self._ctx = ctx
        self._now = now
        self._wake = asyncio.Event()
        self._jobs_lock = asyncio.Lock()
        self._photo_slot = asyncio.Semaphore(1)

    def available(self) -> bool:
        return self._renderer() is not None

    # ---- jobs ----

    async def jobs(self) -> list[Job]:
        raw = await self._settings().get(self._ctx, JOBS_KEY, [])
        out = [Job.of(r) for r in cast(list[Any], raw)] if isinstance(raw, list) else []
        return [j for j in out if j is not None]

    async def _save_job(self, job: Job) -> None:
        async with self._jobs_lock:
            stored = await self.jobs()
            prev = next((j for j in stored if j.id == job.id), None)
            if prev is not None and not prev.open and job.open:
                # Stopped while a picture was being made: the painter's copy can't reopen it.
                job.state, job.error = prev.state, prev.error
            jobs = [j for j in stored if j.id != job.id]
            jobs.append(job)
            # Finished jobs are kept a while for the phone to read, then dropped.
            done = [j for j in jobs if not j.open]
            keep = {j.id for j in done[-JOBS_KEPT:]} | {j.id for j in jobs if j.open}
            await self._settings().upsert(
                self._ctx, JOBS_KEY, [j.out() for j in jobs if j.id in keep]
            )

    async def start(
        self,
        theme_id: str,
        idea: str,
        count: int,
        size: Size | None,
        *,
        replace: bool = False,
        takes: list[str] | None = None,
    ) -> Job:
        if not self.available():
            raise NotAvailable
        open_jobs = [j for j in await self.jobs() if j.open]
        if len(open_jobs) >= OPEN_JOBS_MAX or any(j.theme_id == theme_id for j in open_jobs):
            raise Busy
        job = Job(
            id=uuid.uuid4().hex[:12],
            theme_id=theme_id,
            idea=idea,
            count=max(1, min(COUNT_MAX, count)),
            size=size or DEFAULT_SIZE,
            replace=replace,
            made=[],
            started_at=self._now().isoformat(),
            takes=list(takes or []),
        )
        await self._save_job(job)
        self._wake.set()
        return job

    # ---- the loop ----

    async def run(self) -> None:
        """The api's background loop: works through jobs one at a time, and turns a night
        the workflow marked due into one replacing job per nightly theme."""
        while True:
            # Cleared before the pass, so a job started during it wakes the next one at once.
            self._wake.clear()
            try:
                await self._nightly()
                for job in await self.jobs():
                    if job.open:
                        await self._work(job)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - one bad pass must not end the loop
                log.warning("theme_backgrounds.pass_failed", exc_info=True)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), POLL_S)

    async def _nightly(self) -> None:
        due = await self._settings().get(self._ctx, NIGHTLY_DUE_KEY)
        done = await self._settings().get(self._ctx, NIGHTLY_DONE_KEY)
        if not isinstance(due, str) or due == done:
            return
        await self.sweep()
        if self.available():
            # Marked done only after the jobs are queued, so a restart in between still makes
            # the night; a theme with a set already open is passed over, so a re-run is safe.
            open_themes = {j.theme_id for j in await self.jobs() if j.open}
            for theme in await self._themes.themes(self._ctx):
                bg = theme.background
                if bg and bg.nightly and bg.idea and theme.id not in open_themes:
                    plan = series(
                        bg.vary,
                        bg.count,
                        turn=night_turn(self._now().date().toordinal()),
                        palette=bg.palette,
                        colors=theme.colors,
                    )
                    try:
                        await self.start(
                            theme.id,
                            bg.idea,
                            bg.count,
                            bg.size,
                            replace=True,
                            takes=[t.phrase for t in plan],
                        )
                    except Busy:
                        log.info("theme_backgrounds.nightly_deferred", theme=theme.id)
        else:
            log.info("theme_backgrounds.nightly_skipped", reason="no image model")
        await self._settings().upsert(self._ctx, NIGHTLY_DONE_KEY, due)

    async def _work(self, job: Job) -> None:
        renderer = self._renderer()
        if renderer is None:
            job.state, job.error = "failed", "The image model isn't on this box."
            await self._save_job(job)
            return
        job.state = "making"
        await self._save_job(job)
        in_row = 0
        while len(job.made) + job.failed < job.count:
            if await self._stopped(job.id):
                # The theme or its background went meanwhile (stop()); what was made goes too.
                await self._clean(job.made)
                return
            n = len(job.made) + job.failed
            prompt = prompt_for(job.idea, n, job.takes[n] if n < len(job.takes) else None)
            try:
                with model_calls.about(purpose="Painting a theme background"):
                    png, _spec, _stats = await renderer.render_generate(
                        prompt=prompt,
                        aspect=ASPECT,
                        resolution=RESOLUTION,
                        seed=secrets.randbits(62),
                    )
                # Off the event loop: a decode, resize and encode would stall every request.
                jpeg = await asyncio.to_thread(fit, png, job.size)
                image_id = await self._store(jpeg, prompt, PROVENANCE_MADE, job.size)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - the render core's typed refusals and faults
                log.warning("theme_backgrounds.render_failed", job=job.id, exc_info=True)
                job.failed += 1
                job.error = str(e) or type(e).__name__
                in_row += 1
                await self._save_job(job)
                if in_row >= FAILS_IN_ROW:
                    break
                continue
            in_row = 0
            job.made.append(image_id)
            if not job.replace:
                # Shown as each one lands, so the phone fills in while the rest are made.
                try:
                    await self._add(job.theme_id, [image_id])
                except NoSuchTheme:
                    job.state, job.error = "failed", "The theme or its background was removed."
                    await self._save_job(job)
                    await self._clean([image_id])
                    return
            await self._save_job(job)
        if job.replace and job.made:
            try:
                _themes, left = await self._themes.change_pictures(
                    self._ctx, job.theme_id, lambda _old: list(job.made), create=False
                )
                await self._clean(left)
            except NoSuchTheme:
                await self._clean(job.made)
        job.state = "done" if job.made else "failed"
        await self._save_job(job)

    # ---- pictures ----

    async def _store(self, jpeg: bytes, prompt: str, provenance: str, size: Size) -> str:
        return await self._rows.add(jpeg, prompt, provenance, size)

    async def _add(self, theme_id: str, image_ids: list[str], *, create: bool = False) -> None:
        await self._themes.change_pictures(
            self._ctx,
            theme_id,
            lambda old: [*old, *[i for i in image_ids if i not in old]],
            create=create,
        )

    async def _stopped(self, job_id: str) -> bool:
        return not any(j.id == job_id and j.open for j in await self.jobs())

    async def stop(self, theme_id: str) -> None:
        """End the theme's open sets: it, or its background, was just removed."""
        for job in await self.jobs():
            if job.theme_id == theme_id and job.open:
                job.state, job.error = "failed", "The theme or its background was removed."
                await self._save_job(job)

    async def add_photo(self, theme_id: str, data: bytes, size: Size | None) -> str:
        """A photo of the owner's own, fitted to the phone and added to the theme's set (a
        theme with no background yet starts one)."""
        if all(t.id != theme_id for t in await self._themes.themes(self._ctx)):
            raise NoSuchTheme
        # One at a time: a 40 MP decode holds a few hundred MB while it's resized.
        async with self._photo_slot:
            jpeg = await asyncio.to_thread(fit, data, size or DEFAULT_SIZE)
        image_id = await self._store(jpeg, "A photo", PROVENANCE_PHOTO, size or DEFAULT_SIZE)
        try:
            await self._add(theme_id, [image_id], create=True)
        except NoSuchTheme:
            await self._clean([image_id])
            raise
        return image_id

    async def remove(self, theme_id: str, image_id: str) -> None:
        _themes, left = await self._themes.change_pictures(
            self._ctx, theme_id, lambda old: [i for i in old if i != image_id]
        )
        await self._themes.drop_picks(self._ctx, image_id)
        await self._clean(left)

    async def idea_for(self, theme_id: str, image_id: str) -> str | None:
        """The idea one of this theme's pictures was made from; None for a photo. Only a
        picture in the theme's own set is read, so an id can't fish out another prompt."""
        theme = next((t for t in await self._themes.themes(self._ctx) if t.id == theme_id), None)
        if theme is None or theme.background is None or image_id not in theme.background.images:
            raise NoSuchTheme
        prompt = await self._rows.prompt(image_id)
        return idea_of(prompt) if prompt else None

    async def sweep(self) -> int:
        """Delete theme pictures nothing holds any more: ones a conversation wore until its
        pick aged out of the capped list. A day's grace spares a picture just stored and
        not yet added to its set."""
        used = await self._themes.in_use(self._ctx)
        # A replacing set still being made holds its pictures outside any theme until it ends.
        for job in await self.jobs():
            if job.open:
                used.update(job.made)
        stale = await self._rows.older_than(self._now() - timedelta(days=1))
        gone = await self._rows.delete([i for i in stale if i not in used])
        return gone

    async def forget(self, image_ids: list[str]) -> None:
        """Pictures a deleted theme held."""
        await self._clean(image_ids)

    async def _clean(self, image_ids: list[str]) -> None:
        # A picture a conversation still wears stays; its blob is kept either way (blobs are
        # content-addressed and keep-all, models/images.py).
        if not image_ids:
            return
        used = await self._themes.in_use(self._ctx)
        await self._rows.delete([i for i in image_ids if i not in used])


def nightly_handler(
    settings: Callable[[], KeyValueStore],
    ctx: SessionContext,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> Callable[[dict[str, Any]], Awaitable[object]]:
    """The worker's side of the nightly run: mark the night due for the api's painter."""

    async def handle(_payload: dict[str, Any]) -> object:
        stamp = now().isoformat()
        await settings().upsert(ctx, NIGHTLY_DUE_KEY, stamp)
        return {"due": stamp}

    return handle
