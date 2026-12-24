"""The GrowBot's known voices (`jbrain.growbot.voices`, docs/plans/VOICE_ID_PLAN.md).

- `internal_router` — the sidecar (`growbot.token`): `POST /internal/growbot/voices/match` names
  the voice a turn's print is closest to, or none, and says whether any voice was there to
  compare; `POST /internal/growbot/voices/heard` stamps a named voice heard, once the sidecar
  knows the clip held words (a cough is matched too, and is not the person speaking).
- `router` — the owner (`OwnerDep`): the Voices tab. `GET/POST /api/growbot/voices`, `PATCH` and
  `DELETE /api/growbot/voices/{id}`, `POST /api/growbot/voices/{id}/samples` (a WAV of one line
  read aloud, made into a print by the speech service and kept as only that), and `DELETE
  /api/growbot/voices/{id}/samples?keep_newest=N` to start a voice over (keeping the N lines a
  re-record has just uploaded).
  `POST /api/growbot/voices/identify` is the tab's *Test recognition*: a few seconds of whoever
  is talking, answered with the voice it is (or none), every voice's score, and the man / woman
  / child guess the creature would hear for a voice it doesn't know. Nothing is kept or stamped.
- Each person's profile photo (docs/plans/FACE_ID_PLAN.md): `PUT /api/growbot/voices/{id}/photo`
  (a JPEG; refused without a face in it, and kept with the print of its largest face), `GET` for
  the picture, `DELETE` to take it away. The creature's turns are matched against the prints in
  the lane (`jbrain.growbot.faces`).
- `debug_router` — a debug token: the list, and `POST /api/debug/growbot/voices/identify` (a WAV:
  every voice's score for it), and `POST /api/debug/growbot/faces/identify` (a picture: each
  face's score against every photo), so matching can be checked on the box without a terminal.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from jbrain.api.deps import DebugDep, OwnerDep
from jbrain.api.internal_auth import require_growbot
from jbrain.audio.tagger import SoundTagger, Tag
from jbrain.audio.voiceprint import Print, TooShort, VoiceprintClient, VoiceprintUnavailable
from jbrain.db.session import SessionContext
from jbrain.growbot.voices import (
    DIM,
    MAX_PHOTOS,
    MAX_SAMPLES,
    NAME_MAX,
    PHOTO_MAX_BYTES,
    Match,
    PhotosFull,
    Voice,
    VoiceRefused,
    Voices,
    best_face,
    best_match,
    near_face,
    speaker_guess,
)
from jbrain.vision.rapidocr import (
    FacePictureUnreadable,
    FacePrintsUnavailable,
    RapidOcrClient,
    face_prints,
)

internal_router = APIRouter(prefix="/growbot", dependencies=[Depends(require_growbot)])
router = APIRouter(prefix="/growbot", tags=["growbot"])
debug_router = APIRouter(prefix="/debug/growbot")

_SYSTEM_OWNER = SessionContext(principal_kind="owner")
_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
# The speech service's own cap on a clip.
CLIP_MAX_BYTES = 4 * 1024 * 1024
# A line read aloud is a few seconds; under this the print is mostly the room.
SAMPLE_MIN_S = 1.5


class MatchIn(BaseModel):
    voiceprint: list[float] = Field(min_length=DIM, max_length=DIM)


class MatchOut(BaseModel):
    name: str | None
    # False when no voice has prints yet: nobody was compared, so no one is a stranger.
    known: bool


class HeardIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX)


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=NAME_MAX * 2)


class VoiceOut(BaseModel):
    id: str
    name: str
    samples: int
    seconds: float
    created_at: datetime
    last_heard_at: datetime | None
    # When its newest photo was added; null with none.
    photo_at: datetime | None = None
    # Its photos' ids, newest first (FACE_ID_PLAN F1b: up to MAX_PHOTOS).
    photo_ids: list[int] = Field(default_factory=list)


class ScoreOut(BaseModel):
    name: str
    score: float


class IdentifyOut(BaseModel):
    name: str | None
    seconds: float
    scores: list[ScoreOut]
    # False when no voice has prints yet, so the clip was compared with nobody.
    known: bool = False
    # The tagger's "a man" / "a woman" / "a child", or "" when it can't say.
    guess: str = ""


def _store(request: Request) -> Voices:
    store = getattr(request.app.state, "growbot_voices", None)
    if store is None:
        raise HTTPException(503, "Voices aren't kept on this box.")
    return cast(Voices, store)


def _out(v: Voice) -> VoiceOut:
    return VoiceOut(
        id=v.id,
        name=v.name,
        samples=v.samples,
        seconds=v.seconds,
        created_at=v.created_at,
        last_heard_at=v.last_heard_at,
        photo_at=v.photo_at,
        photo_ids=list(v.photo_ids),
    )


def _owner(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


async def _clip(request: Request) -> bytes:
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > CLIP_MAX_BYTES:
        raise HTTPException(413, "That recording is too long.")
    # Read to the cap and no further: a chunked body names no length up front.
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > CLIP_MAX_BYTES:
            raise HTTPException(413, "That recording is too long.")
    wav = bytes(buf)
    if not wav.startswith(b"RIFF"):
        raise HTTPException(400, "Send the recording as a WAV.")
    return wav


async def _print(request: Request, wav: bytes) -> Print:
    client = getattr(request.app.state, "voiceprints", None)
    if client is None:
        raise HTTPException(503, "This box can't make voiceprints.")
    try:
        return await cast(VoiceprintClient, client).voiceprint(wav)
    except TooShort:
        raise HTTPException(
            422, "That was too short to learn a voice from. Read the whole line."
        ) from None
    except VoiceprintUnavailable:
        raise HTTPException(503, "The speech service can't make voiceprints right now.") from None


@internal_router.post("/voices/match")
async def match(request: Request, body: MatchIn) -> MatchOut:
    try:
        ranked = await _store(request).rank(_SYSTEM_OWNER, body.voiceprint)
    except VoiceRefused as exc:
        raise HTTPException(422, str(exc)) from None
    found = best_match(ranked)
    return MatchOut(name=found.name if found else None, known=bool(ranked))


@internal_router.post("/voices/heard")
async def heard(request: Request, body: HeardIn) -> dict[str, bool]:
    await _store(request).heard(_SYSTEM_OWNER, body.name)
    return {"ok": True}


@router.get("/voices")
async def list_voices(request: Request, owner: OwnerDep) -> list[VoiceOut]:
    return [_out(v) for v in await _store(request).list(_owner(owner))]


@router.post("/voices")
async def create_voice(request: Request, owner: OwnerDep, body: NameIn) -> VoiceOut:
    try:
        return _out(await _store(request).create(_owner(owner), body.name))
    except VoiceRefused as exc:
        raise HTTPException(409, str(exc)) from None


@router.patch("/voices/{voice_id}")
async def rename_voice(request: Request, owner: OwnerDep, voice_id: str, body: NameIn) -> VoiceOut:
    try:
        voice = await _store(request).rename(_owner(owner), voice_id, body.name)
    except VoiceRefused as exc:
        raise HTTPException(409, str(exc)) from None
    if voice is None:
        raise HTTPException(404, "no such voice")
    return _out(voice)


@router.delete("/voices/{voice_id}")
async def delete_voice(request: Request, owner: OwnerDep, voice_id: str) -> dict[str, bool]:
    if not await _store(request).delete(_owner(owner), voice_id):
        raise HTTPException(404, "no such voice")
    return {"ok": True}


@router.post("/voices/{voice_id}/samples")
async def add_sample(request: Request, owner: OwnerDep, voice_id: str) -> VoiceOut:
    wav = await _clip(request)
    store = _store(request)
    ctx = _owner(owner)
    if not any(v.id == voice_id for v in await store.list(ctx)):
        raise HTTPException(404, "no such voice")
    got = await _print(request, wav)
    if got.seconds < SAMPLE_MIN_S:
        raise HTTPException(422, "That was too short to learn a voice from. Read the whole line.")
    try:
        voice = await store.add_sample(ctx, voice_id, got.vector, got.seconds)
    except VoiceRefused as exc:
        raise HTTPException(503, str(exc)) from None
    if voice is None:
        raise HTTPException(404, "no such voice")
    return _out(voice)


@router.delete("/voices/{voice_id}/samples")
async def clear_samples(
    request: Request,
    owner: OwnerDep,
    voice_id: str,
    keep_newest: Annotated[int, Query(ge=0, le=MAX_SAMPLES)] = 0,
) -> VoiceOut:
    voice = await _store(request).clear_samples(_owner(owner), voice_id, keep_newest=keep_newest)
    if voice is None:
        raise HTTPException(404, "no such voice")
    return _out(voice)


async def _guess(request: Request, wav: bytes) -> str:
    tagger = getattr(request.app.state, "sound_tagger", None)
    if tagger is None:
        return ""
    try:
        tags: list[Tag] = await cast(SoundTagger, tagger).tag(wav)
    except Exception:  # noqa: BLE001 — the guess is a nicety; it never fails the voice
        return ""
    return speaker_guess([(t.label, t.score) for t in tags])


async def _identify(request: Request, ctx: SessionContext, wav: bytes) -> IdentifyOut:
    # The guess runs beside the print, as the sidecar runs them beside Parakeet.
    guessing = asyncio.ensure_future(_guess(request, wav))
    try:
        got = await _print(request, wav)
        ranked: list[Match] = await _store(request).rank(ctx, got.vector)
    except BaseException:
        guessing.cancel()
        raise
    found = best_match(ranked)
    return IdentifyOut(
        name=found.name if found else None,
        seconds=got.seconds,
        scores=[ScoreOut(name=m.name, score=m.score) for m in ranked],
        known=bool(ranked),
        guess=await guessing,
    )


@router.post("/voices/identify")
async def identify(request: Request, owner: OwnerDep) -> IdentifyOut:
    return await _identify(request, _owner(owner), await _clip(request))


# A photo's id is a bigint: anything past it is refused (422), never a database error.
PhotoId = Annotated[int, Path(ge=1, le=2**63 - 1)]

# A phone photo before the PWA shrinks it would be a few MB; the PWA sends 512 px.
PHOTO_IN_MAX_BYTES = 4 * 1024 * 1024


class FaceOut(BaseModel):
    box: list[int]
    name: str | None
    maybe: str | None
    scores: list[ScoreOut]


class FacesOut(BaseModel):
    faces: list[FaceOut]


async def _picture(request: Request) -> bytes:
    try:
        declared = int(request.headers.get("content-length", "0"))
    except ValueError:
        declared = 0
    if declared > PHOTO_IN_MAX_BYTES:
        raise HTTPException(413, "That photo is too big.")
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > PHOTO_IN_MAX_BYTES:
            raise HTTPException(413, "That photo is too big.")
    pic = bytes(buf)
    if not pic.startswith(b"\xff\xd8"):
        raise HTTPException(400, "Send the photo as a JPEG.")
    return pic


async def _faces_in(request: Request, pic: bytes) -> list[Any]:
    client = getattr(request.app.state, "rapidocr", None)
    if client is None:
        raise HTTPException(503, "This box can't read faces.")
    try:
        return list(await face_prints(cast(RapidOcrClient, client), pic))
    except FacePictureUnreadable:
        raise HTTPException(400, "The box couldn't read that picture. Try another.") from None
    except FacePrintsUnavailable:
        raise HTTPException(503, "The box can't read faces right now.") from None


@router.post("/voices/{voice_id}/photos")
async def add_photo(request: Request, owner: OwnerDep, voice_id: str) -> VoiceOut:
    pic = await _picture(request)
    if len(pic) > PHOTO_MAX_BYTES:
        raise HTTPException(413, "That photo is too big; take it again.")
    store = _store(request)
    ctx = _owner(owner)
    found = next((v for v in await store.list(ctx) if v.id == voice_id), None)
    if found is None:
        raise HTTPException(404, "no such voice")
    # Refused before the sidecar is woken; add_photo checks again under a lock.
    if len(found.photo_ids) >= MAX_PHOTOS:
        raise HTTPException(409, f"A person keeps {MAX_PHOTOS} photos; remove one first.")
    faces = await _faces_in(request, pic)
    if not faces:
        raise HTTPException(
            422, "There's no face in that photo the box can read. Take one close up, facing you."
        )
    try:
        voice = await store.add_photo(ctx, voice_id, pic, faces[0].vector)
    except PhotosFull as exc:
        raise HTTPException(409, str(exc)) from None
    except VoiceRefused as exc:
        # The sidecar sent a print that isn't one: the box's fault, not the photo's.
        raise HTTPException(502, "The box misread that face; try again.") from None
    if voice is None:
        raise HTTPException(404, "no such voice")
    return _out(voice)


def _jpeg(pic: bytes | None) -> Response:
    if pic is None:
        raise HTTPException(404, "no photo")
    # It names a person: never kept by a shared cache.
    return Response(pic, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})


@router.get("/voices/{voice_id}/photo")
async def newest_photo(request: Request, owner: OwnerDep, voice_id: str) -> Response:
    return _jpeg(await _store(request).photo(_owner(owner), voice_id))


@router.get("/voices/{voice_id}/photos/{photo_id}")
async def get_photo(
    request: Request, owner: OwnerDep, voice_id: str, photo_id: PhotoId
) -> Response:
    return _jpeg(await _store(request).photo(_owner(owner), voice_id, photo_id))


@router.delete("/voices/{voice_id}/photos/{photo_id}")
async def delete_photo(
    request: Request, owner: OwnerDep, voice_id: str, photo_id: PhotoId
) -> VoiceOut:
    voice = await _store(request).delete_photo(_owner(owner), voice_id, photo_id)
    if voice is None:
        raise HTTPException(404, "no such photo")
    return _out(voice)


async def _identify_faces(request: Request, ctx: SessionContext) -> FacesOut:
    pic = await _picture(request)
    store = _store(request)
    out: list[FaceOut] = []
    for face in await _faces_in(request, pic):
        ranked: list[Match] = await store.rank_faces(ctx, face.vector)
        named, near = best_face(ranked), near_face(ranked)
        out.append(
            FaceOut(
                box=list(face.box),
                name=named.name if named else None,
                maybe=near.name if near else None,
                scores=[ScoreOut(name=m.name, score=m.score) for m in ranked],
            )
        )
    return FacesOut(faces=out)


@router.post("/faces/identify")
async def identify_faces(request: Request, owner: OwnerDep) -> FacesOut:
    """Test recognition's camera: a frame's faces, each named, a maybe, or nobody."""
    return await _identify_faces(request, _owner(owner))


@debug_router.post("/faces/identify")
async def debug_identify_faces(request: Request, _p: DebugDep) -> FacesOut:
    return await _identify_faces(request, _DEBUG_OWNER)


@debug_router.get("/voices")
async def debug_list_voices(request: Request, _p: DebugDep) -> list[VoiceOut]:
    return [_out(v) for v in await _store(request).list(_DEBUG_OWNER)]


@debug_router.post("/voices/identify")
async def debug_identify(request: Request, _p: DebugDep) -> IdentifyOut:
    return await _identify(request, _DEBUG_OWNER, await _clip(request))
