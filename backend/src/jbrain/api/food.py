"""`/api/food`: meals, weigh-ins, usuals and favorites (docs/plans/FOOD_TRACKER_PLAN.md §5).

Every meal and weigh-in is a note created through the notes repo (in `general` since F5), so it is
searched, cited and purged like any note; the tracker's rows ride on it. Deletes go
through the note delete for the same reason: that is the path that purges.

A photo or typed meal waits for the owner's approval (F4): its note is created `held`, so
nothing ingests it, and it is announced only when `POST /meals/{id}/approve` logs it.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, cast

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
)
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from starlette.datastructures import FormData
from starlette.datastructures import UploadFile as StarletteUploadFile

from jbrain.analysis.tracker_purge import purge_tracker_artifacts
from jbrain.api.deps import PrincipalDep, owner_only
from jbrain.api.images import sniff_image_type
from jbrain.api.notes import (
    BlobStoreDep,
    JobQueueDep,
    NotesRepoDep,
    SessionMakerDep,
    ctx_for,
)
from jbrain.auth.service import PrincipalInfo
from jbrain.db.session import SessionContext
from jbrain.food import capture, refs
from jbrain.food.capture import CaptureBusy, CaptureDeleted, StoredPhoto
from jbrain.food.logic import (
    MAX_GRAMS,
    MAX_KCAL,
    MAX_MEAL_PHOTOS,
    MAX_PORTION,
    MAX_WEIGHT,
    MIN_PORTION,
    MIN_WEIGHT,
    meal_time_refusal,
    weight_body,
)
from jbrain.food.repo import FoodConflict, FoodRepo, LiveState
from jbrain.food.sleep import MAX_STAGES, SessionIn
from jbrain.food.trends import local_day
from jbrain.food.views import (
    DayOut,
    FavouriteOut,
    HeartDayOut,
    HeartLineOut,
    LogOut,
    MealOut,
    SleepStage,
    SleepStageOut,
    TrendsOut,
    UsualOut,
    WeightOut,
    WeightUnit,
)
from jbrain.live_hub import LiveHub
from jbrain.models.food import FOOD_DOMAIN
from jbrain.models.notes import MEAL_DESTINATION, WEIGHT_DESTINATION
from jbrain.notes.repo import SqlNotesRepo
from jbrain.notes.service import ClarificationsAltered
from jbrain.queue import JobEnqueuer
from jbrain.storage import BlobStore

router = APIRouter(prefix="/food", dependencies=[Depends(owner_only)])

DOMAIN = FOOD_DOMAIN
CANCELLED_BODY = "Canceled meal capture"


def get_food_repo(maker: SessionMakerDep) -> FoodRepo:
    return FoodRepo(maker)


FoodRepoDep = Annotated[FoodRepo, Depends(get_food_repo)]


def get_sql_notes(request: Request) -> SqlNotesRepo:
    # Creating a note `held` is the SQL repo's alone; the protocol's fakes never hold one.
    return cast(SqlNotesRepo, request.app.state.notes_repo)


SqlNotesDep = Annotated[SqlNotesRepo, Depends(get_sql_notes)]


def _instant(raw: str | None, tz_offset_minutes: int) -> datetime:
    """A client time as an aware instant. A bare local time is read on the client's own
    clock, which is what a phone that drops the offset meant."""
    if raw is None or not raw.strip():
        return datetime.now(UTC)
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        at = (
            (parsed - timedelta(minutes=tz_offset_minutes)).replace(tzinfo=UTC)
            if parsed.tzinfo is None
            else parsed.astimezone(UTC)
        )
    except (ValueError, OverflowError):
        # OverflowError: year 1 or 9999 shifted by its offset runs off the calendar.
        raise HTTPException(status_code=422, detail="eaten_at is not an ISO time") from None
    if (refused := meal_time_refusal(at)) is not None:
        raise HTTPException(status_code=422, detail=refused)
    return at


async def _announce(maker: SessionMakerDep, ctx: SessionContext, note_id: str, domain: str) -> None:
    await capture.announce(maker, ctx, note_id, domain)


async def _enqueue_estimate(
    jobs: JobEnqueuer, ctx: SessionContext, principal: PrincipalInfo, meal: MealOut
) -> None:
    await capture.enqueue_estimate(jobs, ctx, principal.id, meal.id)


# A phone's photo arrives already shrunk to about 1 MB (`voicePhoto.FOOD_PHOTO_MAX`); a
# picture the page couldn't redraw goes up as taken, which a modern phone keeps under this.
FOOD_PHOTO_MAX_BYTES = 15 * 1024 * 1024
# The whole meal's pictures, well under four at the cap: a body that big is not a meal.
FOOD_UPLOAD_MAX_BYTES = 40 * 1024 * 1024
_FORM_SLACK = 64 * 1024
_CHUNK = 1024 * 1024
_SNIFF_BYTES = 16
CAPTURE_RETRY_AFTER = "2"
_MEAL_PHOTO_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
# Said on the phone as it is: a HEIC (an iPhone's own) or a GIF is what usually lands here, when
# the browser couldn't redraw it as a JPEG first.
_UNREADABLE = "That photo's format can't be read: send it as a JPEG, PNG or WebP"


def sniff_meal_photo(head: bytes) -> str | None:
    """The picture's type by its first bytes, or None. Only what the estimate can read: it
    downscales each picture with Pillow, which has no HEIF plugin here, and the vision models
    take none either, so a HEIC (or a GIF, or anything else) is refused at the door rather
    than failing the count later. The client's Content-Type is a claim; the bytes go to the
    model and back out to the page under the type stored here."""
    kind = sniff_image_type(head)
    return kind if kind in _MEAL_PHOTO_TYPES else None


def _form_text(form: FormData, name: str) -> str | None:
    value = form.get(name)
    if value is not None and not isinstance(value, str):
        raise HTTPException(status_code=422, detail=f"{name} must be text")
    return value


async def _checked_photos(form: FormData) -> list[tuple[StarletteUploadFile, str, int]]:
    """Every picture's type and size, each checked before any is stored, so a refused meal
    leaves no blobs behind: (upload, sniffed type, size), empty parts dropped. 415 for a type
    the estimate can't read, 413 past a picture's cap or the meal's."""
    parts = form.getlist("photo")
    if any(not isinstance(part, StarletteUploadFile) for part in parts):
        # A part with no filename parses as text, never as a picture.
        raise HTTPException(status_code=422, detail="photo must be a file")
    uploads = cast(list[StarletteUploadFile], parts)
    if len(uploads) > MAX_MEAL_PHOTOS:
        raise HTTPException(status_code=422, detail=f"at most {MAX_MEAL_PHOTOS} photos a meal")
    checked: list[tuple[StarletteUploadFile, str, int]] = []
    total = 0
    for upload in uploads:
        head = await upload.read(_SNIFF_BYTES)
        await upload.seek(0)
        if not head:
            continue
        media_type = sniff_meal_photo(head)
        if media_type is None:
            raise HTTPException(status_code=415, detail=_UNREADABLE)
        size = upload.size if upload.size is not None else len(head)
        total += size
        if size > FOOD_PHOTO_MAX_BYTES:
            raise HTTPException(status_code=413, detail="photo too large")
        if total > FOOD_UPLOAD_MAX_BYTES:
            raise HTTPException(status_code=413, detail="photos too large")
        checked.append((upload, media_type, size))
    return checked


async def _store_photo(
    blobs: BlobStore, upload: StarletteUploadFile, media_type: str
) -> StoredPhoto:
    """One checked picture copied from the form's spool into the blob store a chunk at a time,
    so a meal's photos never sit in memory whole."""
    size = 0

    async def chunks() -> AsyncIterator[bytes]:
        nonlocal size
        while chunk := await upload.read(_CHUNK):
            size += len(chunk)
            yield chunk

    digest = await blobs.put_stream(chunks())
    return StoredPhoto(
        sha256=digest,
        filename=upload.filename or "meal.jpg",
        media_type=media_type,
        size_bytes=size,
    )


@router.post("/meals", status_code=201)
async def create_meal(
    request: Request,
    principal: PrincipalDep,
    notes: SqlNotesDep,
    food: FoodRepoDep,
    blobs: BlobStoreDep,
    jobs: JobQueueDep,
) -> MealOut:
    """Multipart: `client_id`, `photo` (repeatable: the composer sends up to MAX_MEAL_PHOTOS
    pictures of one meal, the first the meal's own, its time and thumbnail), `note`,
    `eaten_at`, `tz_offset_minutes`. The form is read here rather than by FastAPI so the
    declared length is checked before any of the body is. The parser spools each picture to a
    temporary file (memory only for the first MiB); all of them are typed and sized before any
    is copied into the blob store, a chunk at a time. 409 with `Retry-After` while another
    capture of this `client_id` is still running."""
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        raise HTTPException(status_code=411, detail="a length is required")
    if int(declared) > FOOD_UPLOAD_MAX_BYTES + _FORM_SLACK:
        raise HTTPException(status_code=413, detail="photos too large")
    ctx = ctx_for(principal)
    async with request.form(max_files=MAX_MEAL_PHOTOS + 1, max_fields=8) as form:
        client_id = _form_text(form, "client_id") or ""
        if not 1 <= len(client_id) <= 128:
            raise HTTPException(status_code=422, detail="client_id must be 1 to 128 characters")
        text = (_form_text(form, "note") or "").strip() or None
        try:
            tz_offset_minutes = int(_form_text(form, "tz_offset_minutes") or 0)
        except ValueError:
            raise HTTPException(status_code=422, detail="tz_offset_minutes is a number") from None
        if not -1080 <= tz_offset_minutes <= 1080:
            raise HTTPException(status_code=422, detail="tz_offset_minutes is out of range")
        at = _instant(_form_text(form, "eaten_at"), tz_offset_minutes)
        checked = await _checked_photos(form)
        if not checked and text is None:
            raise HTTPException(status_code=422, detail="a meal needs a photo or a note")
        stored = [await _store_photo(blobs, upload, kind) for upload, kind, _ in checked]
    try:
        return await capture.capture_meal(
            notes,
            food,
            jobs,
            ctx,
            principal_id=principal.id,
            client_id=client_id,
            text=text,
            photos=stored,
            eaten_at=at,
            tz_offset_minutes=tz_offset_minutes,
        )
    except CaptureBusy as exc:
        # The client's cue to send it again shortly, unlike the other 409s, which are final.
        raise HTTPException(
            status_code=409, detail=str(exc), headers={"Retry-After": CAPTURE_RETRY_AFTER}
        ) from None
    except (FoodConflict, CaptureDeleted) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None


async def _refuse_deleted(notes: SqlNotesRepo, ctx: SessionContext, note_id: str) -> None:
    """`create_note` hands back the note a client_id already names even when it was
    deleted; replaying that capture must not hang fresh rows on a deleted note. A held
    meal note is this path's own, so it counts as there."""
    if await notes.get_note(ctx, note_id, include_held=True) is None:
        raise HTTPException(status_code=409, detail="this capture was deleted")


async def _meal_or_404(food: FoodRepo, ctx: SessionContext, meal_id: str) -> MealOut:
    meal = await food.get_meal(ctx, meal_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


@router.get("/meals/{meal_id}")
async def get_meal(meal_id: str, principal: PrincipalDep, food: FoodRepoDep) -> MealOut:
    return await _meal_or_404(food, ctx_for(principal), meal_id)


# A sheet's live stream rides the tunnel, which drops a quiet connection: chat's cadence.
LIVE_KEEPALIVE_S = 10.0
# How often the stream rereads the meal to notice the estimate has finished.
LIVE_STATUS_S = 2.0


def _sse(event: dict[str, object]) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


async def _live_events(
    hub: LiveHub, food: FoodRepo, ctx: SessionContext, meal_id: str
) -> AsyncGenerator[bytes]:
    # Subscribed inside the generator, so its `finally` is the one place it is undone: a
    # response that is never iterated holds no subscription.
    queue = hub.subscribe(meal_id)
    try:
        if not await hub.ready():
            yield _sse({"type": "unavailable"})
            return
        # Read AFTER subscribing, so nothing lands between the snapshot and the first slice;
        # a slice the snapshot or the replay already holds is told apart by its offset.
        state = await food.live_state(ctx, meal_id)
        if state is None:
            yield _sse({"type": "end"})
            return
        loop = asyncio.get_running_loop()
        checked = quiet = loop.time()
        run: int | None = None
        while True:
            if state.run != run:
                # A first read, or a retext or Try again that started another estimate while
                # the meal stayed `estimating`: begin again from that run's own account.
                run = state.run
                yield _sse({"type": "snapshot", "run": run, "text": state.analysis})
                for piece in hub.recent(meal_id, run):
                    yield _sse(piece.wire())
                quiet = loop.time()
            if state.status != "estimating":
                break
            if hub.closed:
                # The api is shutting down: the sheet reconnects once it is back.
                yield _sse({"type": "unavailable"})
                return
            try:
                piece = await asyncio.wait_for(queue.get(), timeout=LIVE_STATUS_S)
            except TimeoutError:
                piece = None
            now = loop.time()
            if piece is not None and piece.run == run:
                yield _sse(piece.wire())
                quiet = now
            elif now - quiet >= LIVE_KEEPALIVE_S:
                yield b": keepalive\n\n"
                quiet = now
            # A slice of a newer run means a retext or Try again already started: resync now
            # rather than at the next recheck, and the replay brings this slice along.
            if now - checked >= LIVE_STATUS_S or (
                piece is not None and run is not None and piece.run > run
            ):
                checked = now
                state = await food.live_state(ctx, meal_id) or LiveState("gone", state.run, "")
        yield _sse({"type": "end"})
    finally:
        hub.unsubscribe(queue)


@router.get("/meals/{meal_id}/live")
async def meal_live(
    meal_id: str, request: Request, principal: PrincipalDep, food: FoodRepoDep
) -> StreamingResponse:
    """The estimate's reasoning as the worker writes it (`live_hub`): a `snapshot` of the
    stored account and the slices heard since, then `delta`s each with its offset into it, a
    fresh `snapshot` if the meal is asked again, and `end` once it is no longer estimating.
    `unavailable` means no live feed right now; the sheet tries again."""
    try:
        # The hub matches slices by this string, so it must be the worker's spelling of it.
        meal_id = str(uuid.UUID(meal_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="meal not found") from None
    ctx = ctx_for(principal)
    if await food.live_state(ctx, meal_id) is None:
        raise HTTPException(status_code=404, detail="meal not found")
    hub = cast(LiveHub, request.app.state.live_hub)
    return StreamingResponse(
        _live_events(hub, food, ctx, meal_id),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/meals/{meal_id}/approve")
async def approve_meal(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, maker: SessionMakerDep
) -> MealOut:
    """Approve and log: the meal starts counting and its note goes to ingest. Idempotent: a
    second tap answers the logged meal and announces nothing."""
    try:
        meal = await capture.approve(food, maker, ctx_for(principal), meal_id)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


class MealNote(BaseModel):
    note: str = Field(max_length=4000)


@router.put("/meals/{meal_id}/note")
async def retext_meal(
    meal_id: str,
    body: MealNote,
    principal: PrincipalDep,
    notes: SqlNotesDep,
    food: FoodRepoDep,
    jobs: JobQueueDep,
) -> MealOut:
    """Retype a meal's description. One waiting for approval is counted again from the new
    words; a logged one keeps its count (its lines are fixed one by one) and only the text
    changes."""
    try:
        meal = await capture.retext_meal(
            notes,
            food,
            jobs,
            ctx_for(principal),
            meal_id,
            body.note.strip() or None,
            principal_id=principal.id,
        )
    except capture.NoDescription as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except ClarificationsAltered:
        raise HTTPException(
            status_code=409, detail="this note's answers are not editable"
        ) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


class MealTime(BaseModel):
    eaten_at: str = Field(min_length=1, max_length=64)
    # Required: a bare local time read on the wrong offset moves the meal by hours.
    tz_offset_minutes: int = Field(ge=-1080, le=1080)


# A phone's clock and the box's can disagree by a little; a meal eaten later than this isn't one.
RETIME_AHEAD = timedelta(minutes=5)


@router.put("/meals/{meal_id}/time")
async def retime_meal(
    meal_id: str, body: MealTime, principal: PrincipalDep, food: FoodRepoDep
) -> MealOut:
    """Move a meal to when it was eaten: the review's time, for a picture chosen from the
    phone whose taken time is off. Its count stays; its label follows the time."""
    at = _instant(body.eaten_at, body.tz_offset_minutes)
    if at > datetime.now(UTC) + RETIME_AHEAD:
        raise HTTPException(status_code=422, detail="a meal can't be eaten in the future")
    meal = await food.retime_meal(ctx_for(principal), meal_id, at, body.tz_offset_minutes)
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


@router.post("/meals/{meal_id}/estimate")
async def reestimate_meal(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, jobs: JobQueueDep
) -> MealOut:
    ctx = ctx_for(principal)
    try:
        meal = await food.request_estimate(ctx, meal_id)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    await _enqueue_estimate(jobs, ctx, principal, meal)
    return meal


@router.post("/meals/{meal_id}/after")
async def add_after_photo(
    meal_id: str,
    request: Request,
    principal: PrincipalDep,
    food: FoodRepoDep,
    blobs: BlobStoreDep,
    jobs: JobQueueDep,
) -> MealOut:
    """Multipart `photo` and an optional `note` of what the owner ate or left, which the pass
    reads beside the picture: the plate after eating, when the owner didn't finish it (F9). Hung on
    the meal's note beside its other pictures, it replaces any earlier after photo, and the
    leftovers pass scales each line to what was eaten. 409 until the meal is counted, and for
    a meal moved out of the food log."""
    declared = request.headers.get("content-length")
    if declared is None or not declared.isdigit():
        raise HTTPException(status_code=411, detail="a length is required")
    if int(declared) > FOOD_PHOTO_MAX_BYTES + _FORM_SLACK:
        raise HTTPException(status_code=413, detail="photo too large")
    ctx = ctx_for(principal)
    # Refused before anything is stored, so a refused photo leaves no blob behind; the repo
    # checks again under the meal's lock.
    try:
        meal = await food.check_after_photo(ctx, meal_id)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    async with request.form(max_files=2, max_fields=3) as form:
        note = (_form_text(form, "note") or "").strip() or None
        if note is not None and len(note) > AFTER_NOTE_MAX:
            raise HTTPException(
                status_code=422, detail=f"say it in {AFTER_NOTE_MAX} characters or fewer"
            )
        checked = await _checked_photos(form)
        if len(checked) != 1:
            raise HTTPException(status_code=422, detail="send one photo")
        upload, kind, _ = checked[0]
        stored = await _store_photo(blobs, upload, kind)
    try:
        updated = await food.set_after_photo(
            ctx,
            meal_id,
            sha256=stored.sha256,
            filename=stored.filename,
            media_type=stored.media_type,
            size_bytes=stored.size_bytes,
            note=note,
        )
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if updated is None:
        raise HTTPException(status_code=404, detail="meal not found")
    await capture.enqueue_leftovers(jobs, ctx, principal.id, meal_id)
    # A logged note re-ingests with its new picture; ingest refuses a held one.
    await jobs.enqueue(ctx, "ingest_note", {"note_id": meal.note_id})
    return updated


# The owner's words on a counted meal: a sentence or two, as the columns' CHECKs hold them.
AFTER_NOTE_MAX = 1000


class MealAdjust(BaseModel):
    text: str = Field(min_length=1, max_length=AFTER_NOTE_MAX)


@router.post("/meals/{meal_id}/adjust")
async def adjust_meal(
    meal_id: str, body: MealAdjust, principal: PrincipalDep, food: FoodRepoDep, jobs: JobQueueDep
) -> MealOut:
    """The owner's correction of a counted meal in words ("I used ground turkey, not beef",
    F9b): the adjust pass recounts its lines from it, keeping what the correction doesn't
    touch, and keeps what it would do for the owner to approve (F9c): the meal stays counted as
    it was until then. 409 until the meal is counted, and for a meal moved out of the food log."""
    text = body.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="say what to change")
    ctx = ctx_for(principal)
    try:
        meal = await food.start_adjust(ctx, meal_id, text)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    await capture.enqueue_adjust(jobs, ctx, principal.id, meal_id)
    return meal


class MealPortion(BaseModel):
    portion: float = Field(ge=MIN_PORTION, le=MAX_PORTION)


@router.put("/meals/{meal_id}/portion")
async def scale_meal(
    meal_id: str, body: MealPortion, principal: PrincipalDep, food: FoodRepoDep
) -> MealOut:
    """Set the whole meal's portion (F9d), 1 as counted: every line scales by the same
    factor, no model call. 409 before the count, and while a pass over the lines runs or a
    correction waits."""
    try:
        meal = await food.scale_meal(ctx_for(principal), meal_id, body.portion)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


@router.post("/meals/{meal_id}/adjust/approve")
async def approve_adjust(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, jobs: JobQueueDep
) -> MealOut:
    """Apply the correction's proposed lines (F9c). A meal with an after photo has them judged
    against it again. 409 with nothing waiting, or once a recount made the proposal stale."""
    ctx = ctx_for(principal)
    try:
        meal = await food.approve_adjust(ctx, meal_id)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    if meal.leftovers_status == "estimating":
        await capture.enqueue_leftovers(jobs, ctx, principal.id, meal_id)
    return meal


@router.delete("/meals/{meal_id}/adjust")
async def dismiss_adjust(meal_id: str, principal: PrincipalDep, food: FoodRepoDep) -> MealOut:
    """Drop the correction waiting, failed or still running: the meal stays as it is."""
    meal = await food.dismiss_adjust(ctx_for(principal), meal_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


@router.delete("/meals/{meal_id}/after")
async def remove_after_photo(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, jobs: JobQueueDep
) -> MealOut:
    """Drop the after photo: the meal counts whole again, as served."""
    ctx = ctx_for(principal)
    meal = await food.clear_after_photo(ctx, meal_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    # Re-ingest rebuilds the note's chunks without the picture.
    await jobs.enqueue(ctx, "ingest_note", {"note_id": meal.note_id})
    return meal


@router.post("/meals/{meal_id}/leftovers")
async def retry_leftovers(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, jobs: JobQueueDep
) -> MealOut:
    """Try the leftovers pass again after it failed."""
    ctx = ctx_for(principal)
    try:
        meal = await food.retry_leftovers(ctx, meal_id)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    await capture.enqueue_leftovers(jobs, ctx, principal.id, meal_id)
    return meal


@router.delete("/meals/{meal_id}", status_code=204)
async def delete_meal(
    meal_id: str, principal: PrincipalDep, food: FoodRepoDep, notes: NotesRepoDep
) -> Response:
    ctx = ctx_for(principal)
    meal = await _meal_or_404(food, ctx, meal_id)
    if not await notes.delete_note(ctx, meal.note_id):
        raise HTTPException(status_code=404, detail="meal not found")
    return Response(status_code=204)


@router.delete("/meals/by-client/{client_id}", status_code=204)
async def cancel_capture(
    client_id: Annotated[str, Path(min_length=1, max_length=128)],
    principal: PrincipalDep,
    food: FoodRepoDep,
    notes: NotesRepoDep,
) -> Response:
    """Cancel a capture by the client_id the PWA minted, for a POST whose answer it never
    saw. Idempotent, so it can be sent blind: 204 whether or not the POST ever landed.

    When nothing has landed yet the cancel leaves a deleted note holding the client_id,
    because the POST may still be in flight: arriving late it then finds a deleted
    capture and is refused (409) instead of logging a meal the owner threw away."""
    ctx = ctx_for(principal)
    capture = await food.capture(ctx, client_id)
    if capture is None:
        if await food.tombstone(
            ctx,
            client_id=client_id,
            domain=DOMAIN,
            destination=MEAL_DESTINATION,
            body=CANCELLED_BODY,
        ):
            return Response(status_code=204)
        capture = await food.capture(ctx, client_id)
        assert capture is not None  # the note the client_id collided with
    if capture.deleted:
        return Response(status_code=204)
    if not capture.has_meal and capture.destination != MEAL_DESTINATION:
        # A client_id is any capture's; this route only ever deletes a meal.
        raise HTTPException(status_code=409, detail="that capture is not a meal")
    await notes.delete_note(ctx, capture.note_id)
    return Response(status_code=204)


class _Named(BaseModel):
    @field_validator("name", check_fields=False)
    @classmethod
    def _strip(cls, value: str | None) -> str | None:
        # A blank name would be a line nobody can read or match to a usual.
        if value is None:
            return None
        if not value.strip():
            raise ValueError("name must not be blank")
        return value.strip()


class ItemPatch(_Named):
    grams: float | None = Field(default=None, ge=0, le=MAX_GRAMS)
    name: str | None = Field(default=None, max_length=200)
    kcal: float | None = Field(default=None, ge=0, le=MAX_KCAL)
    remember: bool = False


class ItemCreate(_Named):
    name: str = Field(max_length=200)
    grams: float | None = Field(default=None, ge=0, le=MAX_GRAMS)
    kcal: float | None = Field(default=None, ge=0, le=MAX_KCAL)
    # The review sheet's placeholder lines: added as typed, never matched to a usual.
    plain: bool = False


@router.patch("/items/{item_id}")
async def update_item(
    item_id: str, body: ItemPatch, principal: PrincipalDep, food: FoodRepoDep
) -> MealOut:
    try:
        meal = await food.update_item(
            ctx_for(principal),
            item_id,
            grams=body.grams,
            name=body.name,
            kcal=body.kcal,
            remember=body.remember,
        )
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if meal is None:
        raise HTTPException(status_code=404, detail="item not found")
    return meal


@router.delete("/items/{item_id}")
async def delete_item(item_id: str, principal: PrincipalDep, food: FoodRepoDep) -> MealOut:
    meal = await food.delete_item(ctx_for(principal), item_id)
    if meal is None:
        raise HTTPException(status_code=404, detail="item not found")
    return meal


@router.post("/meals/{meal_id}/items")
async def add_item(
    meal_id: str, body: ItemCreate, principal: PrincipalDep, food: FoodRepoDep
) -> MealOut:
    meal = await food.add_item(
        ctx_for(principal),
        meal_id,
        name=body.name,
        grams=body.grams,
        kcal=body.kcal,
        plain=body.plain,
    )
    if meal is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return meal


@router.get("/day")
async def get_day(
    principal: PrincipalDep,
    food: FoodRepoDep,
    day: Annotated[date, Query(alias="date")],
    tz_offset_minutes: Annotated[int, Query(ge=-1080, le=1080)] = 0,
) -> DayOut:
    return await food.day(ctx_for(principal), day, tz_offset_minutes)


@router.get("/trends")
async def get_trends(
    principal: PrincipalDep,
    food: FoodRepoDep,
    days: Annotated[int, Query(ge=7, le=400)] = 42,
    tz_offset_minutes: Annotated[int, Query(ge=-1080, le=1080)] = 0,
) -> TrendsOut:
    """The last `days` local days, today included, on the client's clock."""
    today = local_day(datetime.now(UTC), tz_offset_minutes)
    return await food.trends(ctx_for(principal), today, days, tz_offset_minutes)


MAX_BURNED_KCAL = 20000
MAX_BURNED_DAYS = 400


class BurnedDay(BaseModel):
    day: date = Field(alias="date")
    kcal: float = Field(ge=0, le=MAX_BURNED_KCAL)


class BurnedSync(BaseModel):
    days: list[BurnedDay] = Field(max_length=MAX_BURNED_DAYS)
    # The window the phone read: a stored day inside it that the phone no longer reports (its
    # watch records were removed) is deleted. Absent, the sync only upserts.
    first: date | None = Field(default=None, alias="from")
    last: date | None = Field(default=None, alias="to")

    @model_validator(mode="after")
    def _window(self) -> "BurnedSync":
        if (self.first is None) != (self.last is None):
            raise ValueError("from and to come together")
        if self.first is not None and self.last is not None:
            if self.last < self.first or (self.last - self.first).days >= MAX_BURNED_DAYS:
                raise ValueError(f"the window is at most {MAX_BURNED_DAYS} days, from before to")
            if any(not self.first <= d.day <= self.last for d in self.days):
                raise ValueError("every day sent lies inside the window")
        return self


class BurnedSaved(BaseModel):
    saved: int


@router.put("/burned")
async def put_burned(body: BurnedSync, principal: PrincipalDep, food: FoodRepoDep) -> BurnedSaved:
    """The phone's Health Connect day totals, sent by the PWA: each day replaces what was
    there. No note per day: this is the watch's telemetry, not something the owner said."""
    window = (body.first, body.last) if body.first and body.last else None
    saved = await food.save_burned(
        ctx_for(principal), [(d.day, d.kcal) for d in body.days], window=window
    )
    return BurnedSaved(saved=saved)


@router.delete("/burned", status_code=204)
async def delete_burned(principal: PrincipalDep, food: FoodRepoDep) -> Response:
    await food.clear_burned(ctx_for(principal))
    return Response(status_code=204)


MAX_SLEEP_NIGHTS = 400
MAX_SLEEP_SESSIONS = 2000
MAX_HEART_DAYS = 400
# A day's slices: a day of minutes at most (the phone's one-minute averages), and across one
# request room for the page's largest send, a week of minutes (10,080) when it fills older days.
MAX_HEART_SAMPLES = 1440
MAX_HEART_SAMPLES_TOTAL = 62 * 288
# Stages across one /sleep request: each session is capped at MAX_STAGES, but 2,000 sessions
# of 300 would still be 600,000 rows of JSON to sum in one request.
MAX_SLEEP_STAGES = 50_000
# A sleep session longer than a day is a recording left running, not a night.
MAX_SESSION = timedelta(hours=24)


def _check_window(
    first: date | None, last: date | None, days: list[date], span: int
) -> tuple[date, date] | None:
    """`from` and `to` come together, at most `span` days, and every day sent lies inside."""
    if (first is None) != (last is None):
        raise ValueError("from and to come together")
    if first is None or last is None:
        return None
    if last < first or (last - first).days >= span:
        raise ValueError(f"the window is at most {span} days, from before to")
    if any(not first <= d <= last for d in days):
        raise ValueError("every day sent lies inside the window")
    return first, last


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


class SleepStageIn(BaseModel):
    start: datetime
    end: datetime
    stage: SleepStage


class SleepSessionIn(BaseModel):
    # Stripped before the length check, so a blank id is a 422 and never reaches the table's
    # not-blank CHECK as a 500.
    hc_id: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
    ] = Field(alias="id")
    # The local date the session ended on the phone, the night it belongs to.
    night: date
    start: datetime
    end: datetime
    stages: list[SleepStageIn] = Field(default_factory=list, max_length=MAX_STAGES)
    source: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def _span(self) -> "SleepSessionIn":
        start, end = _aware(self.start), _aware(self.end)
        if not start < end <= start + MAX_SESSION:
            raise ValueError("a session ends after it starts, within a day")
        return self


class SleepSync(BaseModel):
    sessions: list[SleepSessionIn] = Field(max_length=MAX_SLEEP_SESSIONS)
    first: date | None = Field(default=None, alias="from")
    last: date | None = Field(default=None, alias="to")

    @model_validator(mode="after")
    def _window(self) -> "SleepSync":
        if len({s.night for s in self.sessions}) > MAX_SLEEP_NIGHTS:
            raise ValueError(f"at most {MAX_SLEEP_NIGHTS} nights a sync")
        if sum(len(s.stages) for s in self.sessions) > MAX_SLEEP_STAGES:
            raise ValueError(f"at most {MAX_SLEEP_STAGES} stages a sync")
        _check_window(self.first, self.last, [s.night for s in self.sessions], MAX_SLEEP_NIGHTS)
        return self


class HeartDayIn(BaseModel):
    day: date = Field(alias="date")
    resting: float | None = Field(default=None, ge=20, le=250)
    min: float | None = Field(default=None, ge=20, le=250)
    avg: float | None = Field(default=None, ge=20, le=250)
    max: float | None = Field(default=None, ge=20, le=250)
    # `[epoch second, bpm]` slices; None when the phone read none, which keeps what is stored.
    samples: list[tuple[int, Annotated[int, Field(ge=20, le=250)]]] | None = Field(
        default=None, max_length=MAX_HEART_SAMPLES
    )

    @model_validator(mode="after")
    def _samples_in_day(self) -> "HeartDayIn":
        # Within a day either side of the date's UTC span, which covers every zone's local day.
        start = datetime.combine(self.day, time(), UTC) - timedelta(days=1)
        lo, hi = start.timestamp(), (start + timedelta(days=3)).timestamp()
        if any(not lo <= at < hi for at, _ in self.samples or []):
            raise ValueError("a heart-rate slice lies outside its day")
        return self


class HeartSync(BaseModel):
    days: list[HeartDayIn] = Field(max_length=MAX_HEART_DAYS)
    first: date | None = Field(default=None, alias="from")
    last: date | None = Field(default=None, alias="to")

    @model_validator(mode="after")
    def _window(self) -> "HeartSync":
        _check_window(self.first, self.last, [d.day for d in self.days], MAX_HEART_DAYS)
        if sum(len(d.samples or []) for d in self.days) > MAX_HEART_SAMPLES_TOTAL:
            raise ValueError("too many heart-rate slices in one sync")
        return self


def _bpm(v: float | None) -> int | None:
    return None if v is None else round(v)


@router.put("/sleep")
async def put_sleep(body: SleepSync, principal: PrincipalDep, food: FoodRepoDep) -> BurnedSaved:
    """The phone's Health Connect sleep sessions (F5), sent by the PWA: each replaces the row
    its record id names. No note: this is the watch's telemetry."""
    window = (body.first, body.last) if body.first and body.last else None
    sessions = [
        SessionIn(
            hc_id=s.hc_id,
            night=s.night,
            start_at=_aware(s.start),
            end_at=_aware(s.end),
            stages=[
                SleepStageOut(start=_aware(st.start), end=_aware(st.end), stage=st.stage)
                for st in s.stages
            ],
            source=s.source,
        )
        for s in body.sessions
    ]
    saved = await food.save_sleep(ctx_for(principal), sessions, window=window)
    return BurnedSaved(saved=saved)


@router.delete("/sleep", status_code=204)
async def delete_sleep(principal: PrincipalDep, food: FoodRepoDep) -> Response:
    await food.clear_sleep(ctx_for(principal))
    return Response(status_code=204)


@router.put("/heart")
async def put_heart(body: HeartSync, principal: PrincipalDep, food: FoodRepoDep) -> BurnedSaved:
    """The phone's per-day heart-rate figures (F5); a day with no readings is never sent."""
    window = (body.first, body.last) if body.first and body.last else None
    days = [
        HeartDayOut(
            date=d.day,
            resting_bpm=_bpm(d.resting),
            min_bpm=_bpm(d.min),
            avg_bpm=_bpm(d.avg),
            max_bpm=_bpm(d.max),
        )
        for d in body.days
    ]
    # Figures and slices both from a date's last entry, as save_heart keeps the last one.
    last = {d.day: d for d in body.days}
    samples = {
        day: sorted(dict(d.samples).items()) for day, d in last.items() if d.samples is not None
    }
    saved = await food.save_heart(ctx_for(principal), days, window=window, samples=samples)
    return BurnedSaved(saved=saved)


@router.get("/heart/day")
async def get_heart_day(
    principal: PrincipalDep,
    food: FoodRepoDep,
    day: Annotated[date, Query(alias="date")],
    tz_offset_minutes: Annotated[int, Query(ge=-1080, le=1080)] = 0,
    end_tz_offset_minutes: Annotated[int | None, Query(ge=-1080, le=1080)] = None,
) -> HeartLineOut:
    """A day's heart rate through the day (F7): the heart sheet's line, by the minute. The
    offsets are the client's at the day's midnight and the next (the same, but on a DST day)."""
    end = tz_offset_minutes if end_tz_offset_minutes is None else end_tz_offset_minutes
    return await food.heart_line(ctx_for(principal), day, tz_offset_minutes, end)


@router.delete("/heart", status_code=204)
async def delete_heart(principal: PrincipalDep, food: FoodRepoDep) -> Response:
    await food.clear_heart(ctx_for(principal))
    return Response(status_code=204)


class WeightCreate(BaseModel):
    client_id: str = Field(min_length=1, max_length=128)
    value: float = Field(ge=MIN_WEIGHT, le=MAX_WEIGHT)
    unit: WeightUnit
    measured_at: datetime | None = None


@router.post("/weight", status_code=201)
async def create_weight(
    body: WeightCreate,
    principal: PrincipalDep,
    notes: SqlNotesDep,
    food: FoodRepoDep,
    maker: SessionMakerDep,
) -> WeightOut:
    ctx = ctx_for(principal)
    at = body.measured_at or datetime.now(UTC)
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    value = round(body.value, 2)
    info, created = await notes.create_note(
        ctx,
        client_id=body.client_id,
        domain=DOMAIN,
        destination=WEIGHT_DESTINATION,
        body=weight_body(value, body.unit),
        created_at=at,
    )
    if not created:
        await _refuse_deleted(notes, ctx, info.id)
        existing = await food.weight_for_note(ctx, info.id)
        if existing is not None:
            return existing
    entry, inserted = await food.create_weight(
        ctx, note_id=info.id, domain=info.domain, measured_at=at, value=value, unit=body.unit
    )
    if created:
        await _announce(maker, ctx, info.id, info.domain)
    return entry


@router.get("/weight")
async def list_weight(
    principal: PrincipalDep, food: FoodRepoDep, days: int = 90
) -> list[WeightOut]:
    since = datetime.now(UTC) - timedelta(days=max(1, min(days, 3660)))
    return await food.list_weights(ctx_for(principal), since=since)


@router.delete("/weight/{weight_id}", status_code=204)
async def delete_weight(
    weight_id: str, principal: PrincipalDep, food: FoodRepoDep, notes: NotesRepoDep
) -> Response:
    ctx = ctx_for(principal)
    entry = await food.get_weight(ctx, weight_id)
    if entry is None or not await notes.delete_note(ctx, entry.note_id):
        raise HTTPException(status_code=404, detail="weight not found")
    return Response(status_code=204)


class WeightPatch(BaseModel):
    value: float | None = Field(default=None, ge=MIN_WEIGHT, le=MAX_WEIGHT)
    unit: WeightUnit | None = None
    measured_at: datetime | None = None


@router.patch("/weight/{weight_id}")
async def update_weight(
    weight_id: str,
    body: WeightPatch,
    principal: PrincipalDep,
    food: FoodRepoDep,
    jobs: JobQueueDep,
) -> WeightOut:
    ctx = ctx_for(principal)
    at = body.measured_at
    if at is not None and at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    try:
        entry = await food.update_weight(
            ctx,
            weight_id,
            value=round(body.value, 2) if body.value is not None else None,
            unit=body.unit,
            measured_at=at,
        )
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if entry is None:
        raise HTTPException(status_code=404, detail="weight not found")
    # Its note's text changed: re-ingested as any edited note is.
    await jobs.enqueue(ctx, "ingest_note", {"note_id": entry.note_id})
    return entry


LOG_KINDS = frozenset({"meal", "weight", "review", "sleep"})


@router.get("/log")
async def get_log(
    principal: PrincipalDep,
    food: FoodRepoDep,
    before: date | None = None,
    days: Annotated[int, Query(ge=1, le=62)] = 14,
    kinds: str = "meal,weight,review,sleep",
    tz_offset_minutes: Annotated[int, Query(ge=-1080, le=1080)] = 0,
) -> LogOut:
    """The Log tab: `days` local days before `before` (default: through today), newest
    first. `kinds` filters to meals, weigh-ins, meals still waiting for review and nights."""
    asked = frozenset(k.strip() for k in kinds.split(",") if k.strip())
    if not asked or not asked <= LOG_KINDS:
        raise HTTPException(status_code=422, detail="kinds are meal, weight, review and sleep")
    end = before or local_day(datetime.now(UTC), tz_offset_minutes) + timedelta(days=1)
    return await food.log(
        ctx_for(principal), before=end, days=days, tz_offset_minutes=tz_offset_minutes, kinds=asked
    )


class FavouriteCreate(_Named):
    meal_id: str = Field(min_length=1, max_length=64)
    name: str = Field(max_length=80)


class FavouriteRename(_Named):
    name: str = Field(max_length=80)


class FavouriteLog(BaseModel):
    client_id: str = Field(min_length=1, max_length=128)
    eaten_at: str | None = None
    tz_offset_minutes: int = Field(default=0, ge=-1080, le=1080)


@router.get("/favourites")
async def list_favourites(principal: PrincipalDep, food: FoodRepoDep) -> list[FavouriteOut]:
    return await food.list_favourites(ctx_for(principal))


@router.post("/favourites", status_code=201)
async def create_favourite(
    body: FavouriteCreate, principal: PrincipalDep, food: FoodRepoDep
) -> FavouriteOut:
    try:
        fav = await food.create_favourite(ctx_for(principal), meal_id=body.meal_id, name=body.name)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if fav is None:
        raise HTTPException(status_code=404, detail="meal not found")
    return fav


@router.patch("/favourites/{favourite_id}")
async def rename_favourite(
    favourite_id: str, body: FavouriteRename, principal: PrincipalDep, food: FoodRepoDep
) -> FavouriteOut:
    try:
        fav = await food.rename_favourite(ctx_for(principal), favourite_id, body.name)
    except FoodConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if fav is None:
        raise HTTPException(status_code=404, detail="favorite not found")
    return fav


@router.delete("/favourites/{favourite_id}", status_code=204)
async def delete_favourite(
    favourite_id: str, principal: PrincipalDep, food: FoodRepoDep
) -> Response:
    if not await food.delete_favourite(ctx_for(principal), favourite_id):
        raise HTTPException(status_code=404, detail="favorite not found")
    return Response(status_code=204)


@router.post("/favourites/{favourite_id}/log", status_code=201)
async def log_favourite(
    favourite_id: str,
    body: FavouriteLog,
    principal: PrincipalDep,
    notes: SqlNotesDep,
    food: FoodRepoDep,
    maker: SessionMakerDep,
) -> MealOut:
    """Log a favorite now, with no review: its count was approved when it was saved. The
    meal's id is the Undo (DELETE /meals/{id}). Idempotent on `client_id`."""
    try:
        logged = await capture.log_favourite(
            notes,
            food,
            maker,
            ctx_for(principal),
            favourite_id,
            client_id=body.client_id,
            eaten_at=_instant(body.eaten_at, body.tz_offset_minutes),
            tz_offset_minutes=body.tz_offset_minutes,
        )
    except (FoodConflict, CaptureDeleted) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if logged is None:
        raise HTTPException(status_code=404, detail="favorite not found")
    return logged


@router.get("/usuals")
async def list_usuals(principal: PrincipalDep, food: FoodRepoDep) -> list[UsualOut]:
    return await food.list_usuals(ctx_for(principal))


@router.delete("/usuals/{usual_id}", status_code=204)
async def delete_usual(usual_id: str, principal: PrincipalDep, food: FoodRepoDep) -> Response:
    if not await food.delete_usual(ctx_for(principal), usual_id):
        raise HTTPException(status_code=404, detail="usual not found")
    return Response(status_code=204)


# --- Food references (F8a): the box's copy of USDA FoodData Central and Open Food Facts ---------


class RefSourceOut(BaseModel):
    id: str
    title: str
    licence: str
    size_bytes: int
    state: str
    bytes_done: int
    bytes_total: int
    rows: int
    release: str
    error: str
    finished_at: str | None


class FoodRefOut(BaseModel):
    source: str
    id: str
    kind: str
    name: str
    brand: str
    barcode: str | None
    kcal: float
    protein_g: float
    carbs_g: float
    fat_g: float
    portions: str


def _ref_imports(request: Request) -> refs.Imports:
    state = request.app.state
    if not hasattr(state, "food_ref_imports"):
        state.food_ref_imports = refs.Imports()
    return cast(refs.Imports, state.food_ref_imports)


def _ref_source(source: str) -> refs.RefSource:
    found = refs.BY_ID.get(source)
    if found is None:
        raise HTTPException(status_code=404, detail="no such food reference")
    return found


def _shown_state(stored: str, busy: bool) -> str:
    running = stored in ("downloading", "importing")
    if busy:
        # Started a moment ago: the task's first write may not have landed yet, and a sheet
        # that read the old state would not know to follow it.
        return stored if running else "downloading"
    # A row left mid-download by a task that is gone (a restart the boot sweep has not reached)
    # is not running; only this process's own task is.
    return "failed" if running else stored


async def _refs_out(
    maker: SessionMakerDep, ctx: SessionContext, imports: refs.Imports
) -> list[RefSourceOut]:
    states = await refs.states(maker, ctx)
    out = []
    for src in refs.BY_ID.values():
        s = states[src.id]
        busy = imports.busy(src.id)
        out.append(
            RefSourceOut(
                id=src.id,
                title=src.title,
                licence=src.licence,
                size_bytes=src.expected,
                state=_shown_state(s.state, busy),
                bytes_done=s.bytes_done,
                bytes_total=s.bytes_total,
                rows=s.rows,
                release=s.release,
                error=s.error,
                finished_at=s.finished_at,
            )
        )
    return out


@router.get("/refs")
async def list_refs(
    request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> list[RefSourceOut]:
    return await _refs_out(maker, ctx_for(principal), _ref_imports(request))


@router.post("/refs/{source}", status_code=202)
async def install_ref(
    source: str, request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> list[RefSourceOut]:
    src = _ref_source(source)
    imports = _ref_imports(request)
    blobs = cast(BlobStore, request.app.state.blob_store.namespace(refs.BLOB_NAMESPACE))
    imports.start(maker, ctx_for(principal), blobs, src.id)
    return await _refs_out(maker, ctx_for(principal), imports)


@router.delete("/refs/{source}", status_code=204)
async def remove_ref(
    source: str, request: Request, principal: PrincipalDep, maker: SessionMakerDep
) -> Response:
    src = _ref_source(source)
    if _ref_imports(request).busy(src.id):
        raise HTTPException(status_code=409, detail="that download is still running")
    await refs.remove(maker, ctx_for(principal), src.id)
    return Response(status_code=204)


@router.get("/refs/lookup")
async def lookup_refs(
    principal: PrincipalDep,
    maker: SessionMakerDep,
    q: Annotated[str, Query(min_length=1, max_length=200)],
) -> list[FoodRefOut]:
    found = await refs.lookup(maker, ctx_for(principal), q)
    return [
        FoodRefOut(
            source=r.source,
            id=r.source_id,
            kind=r.kind,
            name=r.name,
            brand=r.brand,
            barcode=r.barcode,
            kcal=r.kcal,
            protein_g=r.protein_g,
            carbs_g=r.carbs_g,
            fat_g=r.fat_g,
            portions=r.portions,
        )
        for r in found
    ]


class TrackerPurgeIn(BaseModel):
    # Off unless asked: what the purge deletes is not re-derived by anything.
    apply: bool = False


@router.post("/tracker-notes/purge")
async def purge_tracker_notes(
    principal: PrincipalDep, maker: SessionMakerDep, body: TrackerPurgeIn | None = None
) -> dict[str, object]:
    """Clear the graph artifacts meals and weigh-ins collected before tracker notes went
    quiet. A dry run (the default) only counts; `{"apply": true}` deletes. The meals,
    weigh-ins and notes themselves stay."""
    report = await purge_tracker_artifacts(
        maker, ctx_for(principal), dry_run=not (body and body.apply)
    )
    return report.as_dict()
