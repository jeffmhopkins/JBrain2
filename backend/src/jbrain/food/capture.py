"""Logging a meal, shared by `/api/food` and Jerv's `log_food` (FOOD_TRACKER_PLAN.md F4, F6).

A photo or typed meal lands as a held note and an unapproved meal with its estimate queued;
approval releases the note to ingest and announces it once. The PWA's routes and the agent's
tool take exactly these steps, so a meal Jerv proposed is the same row the Food page shows
as Needs review, approved by the same call.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext
from jbrain.food.adjust import FOOD_ADJUST_KIND
from jbrain.food.estimate import FOOD_ESTIMATE_KIND
from jbrain.food.leftovers import FOOD_LEFTOVERS_KIND
from jbrain.food.logic import ItemDraft
from jbrain.food.repo import FoodRepo, Provenance
from jbrain.food.views import MealOut
from jbrain.models.food import FOOD_DOMAIN
from jbrain.models.notes import MEAL_DESTINATION
from jbrain.notes.repo import SqlNotesRepo
from jbrain.notes.service import NoteUpdate
from jbrain.queue import JobEnqueuer
from jbrain.workflow import events as wf_events

PHOTO_ONLY_BODY = "Meal photo"


class CaptureDeleted(Exception):
    """The client_id names a capture that was deleted: replaying it makes nothing."""


class CaptureBusy(Exception):
    """Another capture of this client_id is still running: try again shortly, when this one
    will find its meal."""


@dataclass(frozen=True)
class StoredPhoto:
    """A photo already in the blob store (content-addressed), to hang on the meal's note."""

    sha256: str
    filename: str
    media_type: str
    size_bytes: int


async def announce(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext, note_id: str, domain: str
) -> None:
    """Drive ingest the way POST /notes does: the note.created event, which the engine
    dispatcher turns into `ingest_note` (with the pending reconciler as its net)."""
    await wf_events.emit_event(
        maker,
        ctx,
        type=wf_events.NOTE_CREATED,
        domain_code=domain,
        payload={"note_id": note_id},
        enqueued=wf_events.shadow_enqueued("ingest_note", {"note_id": note_id}),
        principal_id=ctx.principal_id,
    )


async def enqueue_estimate(
    jobs: JobEnqueuer, ctx: SessionContext, principal_id: str, meal_id: str
) -> None:
    # Stamped with the tracker's domain — the only one an estimate runs in — so the worker
    # narrows the job to it; a meal moved out of it is refused before it gets here.
    await jobs.enqueue(
        ctx,
        FOOD_ESTIMATE_KIND,
        {"meal_id": meal_id},
        principal_id=principal_id,
        domain_code=FOOD_DOMAIN,
    )


async def enqueue_leftovers(
    jobs: JobEnqueuer, ctx: SessionContext, principal_id: str, meal_id: str
) -> None:
    await jobs.enqueue(
        ctx,
        FOOD_LEFTOVERS_KIND,
        {"meal_id": meal_id},
        principal_id=principal_id,
        domain_code=FOOD_DOMAIN,
    )


async def enqueue_adjust(
    jobs: JobEnqueuer, ctx: SessionContext, principal_id: str, meal_id: str
) -> None:
    await jobs.enqueue(
        ctx,
        FOOD_ADJUST_KIND,
        {"meal_id": meal_id},
        principal_id=principal_id,
        domain_code=FOOD_DOMAIN,
    )


async def _alive(notes: SqlNotesRepo, ctx: SessionContext, note_id: str) -> None:
    """`create_note` hands back the note a client_id already names even when it was
    deleted; replaying that capture must not hang fresh rows on a deleted note. A held
    meal note is this path's own, so it counts as there."""
    if await notes.get_note(ctx, note_id, include_held=True) is None:
        raise CaptureDeleted("this capture was deleted")


async def capture_meal(
    notes: SqlNotesRepo,
    food: FoodRepo,
    jobs: JobEnqueuer,
    ctx: SessionContext,
    *,
    principal_id: str,
    client_id: str,
    text: str | None,
    photos: Sequence[StoredPhoto],
    eaten_at: datetime,
    tz_offset_minutes: int,
    proposed: Provenance | None = None,
) -> MealOut:
    """A held note and an unapproved meal with its estimate queued; idempotent on
    `client_id`. Every photo hangs on the one note, the first as the meal's own (its time and
    thumbnail). Raises CaptureDeleted when that capture was deleted, FoodConflict when a
    cancel raced it, CaptureBusy while another capture of it runs."""
    async with food.capture_lock(ctx, principal_id, client_id) as held:
        if not held:
            raise CaptureBusy("this meal is still being saved")
        info, created = await notes.create_note(
            ctx,
            client_id=client_id,
            domain=FOOD_DOMAIN,
            destination=MEAL_DESTINATION,
            body=text or PHOTO_ONLY_BODY,
            created_at=eaten_at,
            tz_offset_minutes=tz_offset_minutes,
            attachments_expected=len(photos),
            held=True,
        )
        if not created:
            await _alive(notes, ctx, info.id)
            existing = await food.meal_for_note(ctx, info.id)
            if existing is not None:
                return existing
        # A retry that finds the note without its meal resumes where the first try stopped.
        attachment_ids = [a.id for a in info.attachments]
        added: list[str] = []
        for photo in photos[len(attachment_ids) :]:
            attachment = await notes.add_attachment(
                ctx,
                note_id=info.id,
                sha256=photo.sha256,
                filename=photo.filename,
                media_type=photo.media_type,
                size_bytes=photo.size_bytes,
            )
            if attachment is not None:
                attachment_ids.append(attachment.id)
                added.append(attachment.id)
        attachment_id = attachment_ids[0] if attachment_ids else None
        meal, inserted = await food.create_meal(
            ctx,
            note_id=info.id,
            domain=info.domain,
            photo_attachment_id=attachment_id,
            eaten_at=eaten_at,
            tz_offset_minutes=tz_offset_minutes,
            note_text=text,
            proposed=proposed,
        )
        # The note is held, so nothing announces it here: approval does, once.
        if not inserted:
            if added and meal.photo_attachment_id not in added:
                # The twin attached its own copies of the photos first, and the meal points at
                # those; these would be a second set of pictures of the same plate on the note.
                # Unlinked the way DELETE /attachments does (the content-addressed blobs are the
                # same bytes as the twin's, so they stay), and the note re-ingested without them.
                for extra in added:
                    await notes.remove_attachment(ctx, extra)
                # Ingest refuses a held note, so this only matters once the meal is logged.
                await jobs.enqueue(ctx, "ingest_note", {"note_id": info.id})
                return await food.get_meal(ctx, meal.id) or meal
            return meal
        await enqueue_estimate(jobs, ctx, principal_id, meal.id)
        # Read back with every picture: the row made in this session has not read its others yet.
        return (await food.get_meal(ctx, meal.id) or meal) if len(attachment_ids) > 1 else meal


# The model name a meal counted from the owner's own numbers carries, where an estimate's
# carries the vision model's: nothing was estimated.
STATED_MODEL = "owner"


async def capture_stated(
    notes: SqlNotesRepo,
    food: FoodRepo,
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    *,
    principal_id: str,
    client_id: str,
    text: str,
    lines: Sequence[ItemDraft],
    eaten_at: datetime,
    tz_offset_minutes: int,
    log_now: bool,
    proposed: Provenance | None = None,
) -> MealOut:
    """A meal whose lines are already known (the owner's own kcal, a barcode's product at his
    weight), so nothing is estimated: a held note and a ready meal, logged at once when
    `log_now`. Idempotent on `client_id` like `capture_meal`, whose errors it raises."""
    async with food.capture_lock(ctx, principal_id, client_id) as held:
        if not held:
            raise CaptureBusy("this meal is still being saved")
        info, created = await notes.create_note(
            ctx,
            client_id=client_id,
            domain=FOOD_DOMAIN,
            destination=MEAL_DESTINATION,
            body=text,
            created_at=eaten_at,
            tz_offset_minutes=tz_offset_minutes,
            held=True,
        )
        if not created:
            await _alive(notes, ctx, info.id)
        meal = await food.meal_for_note(ctx, info.id)
        if meal is None:
            meal, _ = await food.create_meal(
                ctx,
                note_id=info.id,
                domain=info.domain,
                photo_attachment_id=None,
                eaten_at=eaten_at,
                tz_offset_minutes=tz_offset_minutes,
                note_text=text,
                proposed=proposed,
            )
        if meal.status == "estimating":
            # Written as an estimate would be, so a twin's retry finds the lines in place.
            meal = await food.apply_estimate(ctx, meal.id, lines, STATED_MODEL) or meal
    if log_now and meal.approved_at is None:
        return await approve(food, maker, ctx, meal.id) or meal
    return meal


async def approve(
    food: FoodRepo,
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    meal_id: str,
) -> MealOut | None:
    """Approve and log: the meal starts counting and its note goes to ingest. Idempotent: a
    second approval answers the logged meal and announces nothing. None when the meal is
    not there; the repo's FoodConflict when it cannot be logged yet."""
    approved = await food.approve_meal(ctx, meal_id)
    if approved is None:
        return None
    meal, newly, note_domain = approved
    if newly:
        await announce(maker, ctx, meal.note_id, note_domain)
    return meal


async def log_favourite(
    notes: SqlNotesRepo,
    food: FoodRepo,
    maker: async_sessionmaker[AsyncSession],
    ctx: SessionContext,
    favourite_id: str,
    *,
    client_id: str,
    eaten_at: datetime,
    tz_offset_minutes: int,
    approve: bool = True,
    proposed: Provenance | None = None,
) -> MealOut | None:
    """A favorite as a meal: logged now (its count was approved when it was saved), or with
    `approve` False waiting for the owner on a held note. Idempotent on `client_id`; None
    when the favorite is gone."""
    found = await food.favourite_note(ctx, favourite_id)
    if found is None:
        return None
    text, domain = found
    # The note in the favorite's own domain, which its meal takes too.
    info, created = await notes.create_note(
        ctx,
        client_id=client_id,
        domain=domain,
        destination=MEAL_DESTINATION,
        body=text,
        created_at=eaten_at,
        tz_offset_minutes=tz_offset_minutes,
        held=not approve,
    )
    if not created:
        await _alive(notes, ctx, info.id)
    logged = await food.log_favourite(
        ctx,
        favourite_id,
        note_id=info.id,
        eaten_at=eaten_at,
        tz_offset_minutes=tz_offset_minutes,
        approve=approve,
        proposed=proposed,
    )
    if logged is None:
        # Deleted between the read and the log: the note made for it goes too.
        await notes.delete_note(ctx, info.id)
        return None
    if created and approve:
        await announce(maker, ctx, info.id, info.domain)
    return logged[0]


class NoDescription(Exception):
    """A meal with no photo needs words: clearing them would leave a note of nothing."""


async def retext_meal(
    notes: SqlNotesRepo,
    food: FoodRepo,
    jobs: JobEnqueuer,
    ctx: SessionContext,
    meal_id: str,
    text: str | None,
    *,
    principal_id: str,
    proposed: Provenance | None = None,
) -> MealOut | None:
    """The owner's new description of a meal: the note's body and the meal's text change, a
    held note stays held, and a meal still waiting is counted again from the words. A logged
    meal keeps its count and its note is re-read for search. None when the meal is gone.
    `proposed`: a chat's retype, which only that chat's waiting meal takes (FoodConflict)."""
    meal = await food.get_meal(ctx, meal_id)
    if meal is None:
        return None
    if text is None and meal.photo_attachment_id is None:
        raise NoDescription("a meal needs a photo or a note")
    await food.check_retext(ctx, meal_id)
    # A chat's retype is refused before the note is touched, and again under the meal's lock
    # where its words change: retyping the note of a meal since logged or taken over by
    # another chat would leave the note and the meal disagreeing.
    if proposed is not None:
        await food.repropose(ctx, meal_id, proposed)
    info = await notes.update_note(ctx, meal.note_id, NoteUpdate(body=text or PHOTO_ONLY_BODY))
    if info is None:
        return None
    changed = await food.retext_meal(ctx, meal_id, text, proposed=proposed)
    if changed is None:
        return None
    updated, recount = changed
    if recount:
        await enqueue_estimate(jobs, ctx, principal_id, updated.id)
    else:
        await jobs.enqueue(ctx, "ingest_note", {"note_id": updated.note_id})
    return updated
