"""The family voices the GrowBot knows by sound (docs/plans/VOICE_ID_PLAN.md).

A voice is a name and the voiceprints it was taught from: CAM++'s 512 numbers for a few seconds
of that person reading a line into the PWA (`deploy/tts-stt/voiceprint.py`). On every turn the
sidecar sends the speaker's print, and `best_match` names the voice it is closest to, or none.

Prints are unit length, so a dot product is their cosine. A voice is matched by the mean of its
prints, which steadies a voice taught from three short lines against the odd cough in one. The
floor and margin were set on LibriSpeech dev-clean (26 readers, three 4 s lines each to teach,
five more to test): every test clip named its reader, a reader's clips scored 0.78 on average,
and 99% of the scores against someone else stayed under 0.43. A 1.5 s clip scores lower, so a
short "hi" from a known voice sometimes falls under the floor and reads as unknown, never as
someone else, which is the cheaper mistake.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

DIM = 512
NAME_MAX = 40
# A household's worth, and each person's prints past what steadies a voice.
MAX_VOICES = 20
MAX_SAMPLES = 30
MATCH_FLOOR = 0.45
# Two voices this close to one clip (siblings, say) is a guess, so neither is named.
MATCH_MARGIN = 0.05
# Faces (docs/plans/FACE_ID_PLAN.md): SFace's prints, matched by the mean of a person's photos.
# Set on LFW (60 people, five faces each to test): taught from one photo, every test face named
# its person, their own faces scored 0.66 on average (0.49 at the fifth percentile) and 99% of
# the scores against someone else stayed under 0.29; taught from three, their own rose to 0.74
# (0.60). 0.363 is OpenCV's own bar for SFace's cosine; under 0.3% of strangers cleared it.
# Between NEAR and the floor a face is a maybe, and the person's photo is shown beside the look
# so the creature can judge it.
FACE_DIM = 128
FACE_FLOOR = 0.363
FACE_NEAR = 0.25
FACE_MARGIN = 0.05
PHOTO_MAX_BYTES = 400_000
# A few angles steady a face; past five the mean barely moves.
MAX_PHOTOS = 5


# The tagger's three speaker labels, as the sidecar reads them (growbot/server/serve.py).
TAG_SPEAKERS = (("Male speech", "a man"), ("Female speech", "a woman"), ("Child speech", "a child"))


def speaker_guess(tags: Sequence[tuple[str, float]]) -> str:
    """Who the tagger says is talking: the likeliest of its three speaker labels, or "". Its
    scores are low even when right, so only which is likeliest counts."""
    scores = dict(tags)
    best = max(TAG_SPEAKERS, key=lambda pair: scores.get(pair[0], 0.0))
    return best[1] if scores.get(best[0], 0.0) > 0.0 else ""


class VoiceRefused(ValueError):
    """A name or print the box will not keep, said in words the PWA shows."""


class PhotosFull(VoiceRefused):
    """A person already has MAX_PHOTOS photos."""


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    samples: int
    seconds: float
    created_at: datetime
    last_heard_at: datetime | None
    photo_at: datetime | None = None
    # Newest first.
    photo_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class Match:
    voice_id: str
    name: str
    score: float


def clean_name(raw: str) -> str:
    """A person's name: letters, digits, spaces and ' - . only. The name is read into the
    creature's prompt on every turn its voice speaks, so it carries no quotes, colons or
    other punctuation an instruction would need."""
    # iOS's smart punctuation types a curly apostrophe for the straight one.
    name = " ".join(raw.replace("\u2019", "'").replace("\u2018", "'").split())
    if not name:
        raise VoiceRefused("A voice needs a name.")
    if len(name) > NAME_MAX:
        raise VoiceRefused(f"Keep the name to {NAME_MAX} letters.")
    if any(not (c.isalnum() or c in " '-.") for c in name):
        raise VoiceRefused("Use only letters, numbers, spaces, ' - and . in a name.")
    return name


def unit(vector: Sequence[float], dim: int = DIM) -> list[float]:
    """The print scaled to unit length; refused when it is the wrong size or not finite."""
    if len(vector) != dim or not all(math.isfinite(x) for x in vector):
        raise VoiceRefused("That isn't a voiceprint.")
    norm = math.sqrt(sum(x * x for x in vector))
    if norm == 0.0:
        raise VoiceRefused("That isn't a voiceprint.")
    return [x / norm for x in vector]


def _centroid(prints: list[list[float]]) -> list[float]:
    mean = [sum(col) / len(prints) for col in zip(*prints, strict=True)]
    norm = math.sqrt(sum(x * x for x in mean))
    return [x / norm for x in mean] if norm else mean


def scores(heard: Sequence[float], known: dict[tuple[str, str], list[list[float]]]) -> list[Match]:
    """Every known voice's score for the heard print, best first."""
    vec = unit(heard)
    out: list[Match] = []
    for (vid, name), prints in known.items():
        if prints:
            centre = _centroid(prints)
            score = round(sum(a * b for a, b in zip(vec, centre, strict=True)), 4)
            out.append(Match(voice_id=vid, name=name, score=score))
    return sorted(out, key=lambda m: -m.score)


def best_match(
    ranked: list[Match], floor: float = MATCH_FLOOR, margin: float = MATCH_MARGIN
) -> Match | None:
    if not ranked or ranked[0].score < floor:
        return None
    if len(ranked) > 1 and ranked[0].score - ranked[1].score < margin:
        return None
    return ranked[0]


def face_scores(
    seen: Sequence[float], known: dict[tuple[str, str], list[list[float]]]
) -> list[Match]:
    """Every person's face score for a face just seen, best first: against the mean of their
    photos' prints, which steadies a face taught from a few photos against an odd angle."""
    vec = unit(seen, FACE_DIM)
    out: list[Match] = []
    for (vid, name), prints in known.items():
        if prints:
            centre = _centroid(prints)
            score = round(sum(a * b for a, b in zip(vec, centre, strict=True)), 4)
            out.append(Match(voice_id=vid, name=name, score=score))
    return sorted(out, key=lambda m: -m.score)


def best_face(ranked: list[Match]) -> Match | None:
    return best_match(ranked, FACE_FLOOR, FACE_MARGIN)


def near_face(ranked: list[Match]) -> Match | None:
    """The closest photo when a face is a maybe: over NEAR, but not named."""
    if not ranked or best_face(ranked) is not None:
        return None
    return ranked[0] if ranked[0].score >= FACE_NEAR else None


class Voices(Protocol):
    async def list(self, ctx: SessionContext) -> list[Voice]: ...

    async def create(self, ctx: SessionContext, name: str) -> Voice: ...

    async def rename(self, ctx: SessionContext, voice_id: str, name: str) -> Voice | None: ...

    async def delete(self, ctx: SessionContext, voice_id: str) -> bool: ...

    async def add_sample(
        self, ctx: SessionContext, voice_id: str, vector: Sequence[float], seconds: float
    ) -> Voice | None: ...

    async def clear_samples(
        self, ctx: SessionContext, voice_id: str, *, keep_newest: int = 0
    ) -> Voice | None: ...

    async def rank(self, ctx: SessionContext, vector: Sequence[float]) -> list[Match]: ...

    async def heard(self, ctx: SessionContext, name: str) -> None: ...

    async def add_photo(
        self, ctx: SessionContext, voice_id: str, jpeg: bytes, face: Sequence[float]
    ) -> Voice | None: ...

    async def delete_photo(
        self, ctx: SessionContext, voice_id: str, photo_id: int
    ) -> Voice | None: ...

    async def photo(
        self, ctx: SessionContext, voice_id: str, photo_id: int | None = None
    ) -> bytes | None: ...

    async def rank_faces(self, ctx: SessionContext, face: Sequence[float]) -> list[Match]: ...

    async def faces_known(self, ctx: SessionContext) -> bool: ...


_LIST = (
    "SELECT v.id::text AS id, v.name, v.created_at, v.last_heard_at,"
    " (SELECT max(p.created_at) FROM app.growbot_voice_photos p WHERE p.voice_id = v.id)"
    " AS photo_at,"
    " (SELECT coalesce(array_agg(p.id ORDER BY p.id DESC), '{}')"
    " FROM app.growbot_voice_photos p WHERE p.voice_id = v.id) AS photo_ids,"
    " count(s.id) AS samples, coalesce(sum(s.seconds), 0) AS seconds"
    " FROM app.growbot_voices v LEFT JOIN app.growbot_voice_samples s ON s.voice_id = v.id"
)


def _voice(r: Any) -> Voice:
    return Voice(
        id=r["id"],
        name=r["name"],
        samples=int(r["samples"]),
        seconds=round(float(r["seconds"]), 1),
        created_at=r["created_at"],
        last_heard_at=r["last_heard_at"],
        photo_at=r["photo_at"],
        photo_ids=tuple(int(x) for x in r["photo_ids"]),
    )


def _is_uuid(value: str) -> bool:
    parts = value.split("-")
    return [len(p) for p in parts] == [8, 4, 4, 4, 12] and all(
        c in "0123456789abcdef" for c in value.replace("-", "")
    )


class SqlVoices:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def _one(self, session: AsyncSession, voice_id: str) -> Voice | None:
        got = await session.execute(
            text(_LIST + " WHERE v.id = CAST(:id AS uuid) GROUP BY v.id"), {"id": voice_id}
        )
        row = got.mappings().first()
        return _voice(row) if row else None

    async def list(self, ctx: SessionContext) -> list[Voice]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(text(_LIST + " GROUP BY v.id ORDER BY lower(v.name)"))
            return [_voice(r) for r in got.mappings()]

    async def create(self, ctx: SessionContext, name: str) -> Voice:
        name = clean_name(name)
        async with scoped_session(self._maker, ctx) as session:
            # Serializes creates, so two at once can't both slip under the cap.
            await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('growbot_voices'))"))
            count = (
                await session.execute(text("SELECT count(*) FROM app.growbot_voices"))
            ).scalar_one()
            if count >= MAX_VOICES:
                raise VoiceRefused(f"The box knows {MAX_VOICES} voices already; delete one first.")
            try:
                async with session.begin_nested():
                    made = await session.execute(
                        text(
                            "INSERT INTO app.growbot_voices (name) VALUES (:n) RETURNING id::text"
                        ),
                        {"n": name},
                    )
            except IntegrityError:
                raise VoiceRefused(f"There's already a voice called {name}.") from None
            voice = await self._one(session, made.scalar_one())
            assert voice is not None
            return voice

    async def rename(self, ctx: SessionContext, voice_id: str, name: str) -> Voice | None:
        name = clean_name(name)
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            try:
                async with session.begin_nested():
                    got = await session.execute(
                        text(
                            "UPDATE app.growbot_voices SET name = :n"
                            " WHERE id = CAST(:id AS uuid) RETURNING id"
                        ),
                        {"n": name, "id": voice_id},
                    )
            except IntegrityError:
                raise VoiceRefused(f"There's already a voice called {name}.") from None
            if got.first() is None:
                return None
            return await self._one(session, voice_id)

    async def delete(self, ctx: SessionContext, voice_id: str) -> bool:
        if not _is_uuid(voice_id):
            return False
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("DELETE FROM app.growbot_voices WHERE id = CAST(:id AS uuid) RETURNING id"),
                {"id": voice_id},
            )
            return got.first() is not None

    async def add_sample(
        self, ctx: SessionContext, voice_id: str, vector: Sequence[float], seconds: float
    ) -> Voice | None:
        vec = unit(vector)
        if not (math.isfinite(seconds) and seconds > 0):
            raise VoiceRefused("That clip has no length.")
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            # Locks the voice, so two lines saved at once can't both slip under the cap.
            found = await session.execute(
                text("SELECT id FROM app.growbot_voices WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                {"id": voice_id},
            )
            if found.first() is None:
                return None
            await session.execute(
                text(
                    "INSERT INTO app.growbot_voice_samples (voice_id, print, seconds)"
                    " VALUES (CAST(:id AS uuid), CAST(:p AS real[]), :s)"
                ),
                {"id": voice_id, "p": vec, "s": seconds},
            )
            # The oldest print goes once a voice has its fill, so re-recording keeps it current.
            await session.execute(
                text(
                    "DELETE FROM app.growbot_voice_samples WHERE voice_id = CAST(:id AS uuid)"
                    " AND id NOT IN (SELECT id FROM app.growbot_voice_samples"
                    " WHERE voice_id = CAST(:id AS uuid) ORDER BY id DESC LIMIT :keep)"
                ),
                {"id": voice_id, "keep": MAX_SAMPLES},
            )
            return await self._one(session, voice_id)

    async def clear_samples(
        self, ctx: SessionContext, voice_id: str, *, keep_newest: int = 0
    ) -> Voice | None:
        """Every print but the newest `keep_newest`: a re-record uploads its new lines first and
        clears the rest only once they are kept, so a failed re-record loses nothing."""
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "DELETE FROM app.growbot_voice_samples WHERE voice_id = CAST(:id AS uuid)"
                    " AND id NOT IN (SELECT id FROM app.growbot_voice_samples"
                    " WHERE voice_id = CAST(:id AS uuid) ORDER BY id DESC LIMIT :keep)"
                ),
                {"id": voice_id, "keep": max(0, keep_newest)},
            )
            return await self._one(session, voice_id)

    async def rank(self, ctx: SessionContext, vector: Sequence[float]) -> list[Match]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT v.id::text AS id, v.name, s.print FROM app.growbot_voices v"
                    " JOIN app.growbot_voice_samples s ON s.voice_id = v.id"
                )
            )
            known: dict[tuple[str, str], list[list[float]]] = {}
            for r in got.mappings():
                known.setdefault((r["id"], r["name"]), []).append([float(x) for x in r["print"]])
        return scores(vector, known)

    async def heard(self, ctx: SessionContext, name: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.growbot_voices SET last_heard_at = now()"
                    " WHERE lower(name) = lower(:n)"
                ),
                {"n": name},
            )

    async def add_photo(
        self, ctx: SessionContext, voice_id: str, jpeg: bytes, face: Sequence[float]
    ) -> Voice | None:
        vec = unit(face, FACE_DIM)
        if not jpeg or len(jpeg) > PHOTO_MAX_BYTES:
            raise VoiceRefused("That photo is too big; take it again.")
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            # Locks the person, so two photos saved at once can't both slip under the cap.
            found = await session.execute(
                text("SELECT id FROM app.growbot_voices WHERE id = CAST(:id AS uuid) FOR UPDATE"),
                {"id": voice_id},
            )
            if found.first() is None:
                return None
            count = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM app.growbot_voice_photos"
                        " WHERE voice_id = CAST(:id AS uuid)"
                    ),
                    {"id": voice_id},
                )
            ).scalar_one()
            if count >= MAX_PHOTOS:
                raise PhotosFull(f"A person keeps {MAX_PHOTOS} photos; remove one first.")
            await session.execute(
                text(
                    "INSERT INTO app.growbot_voice_photos (voice_id, photo, face_print)"
                    " VALUES (CAST(:id AS uuid), :j, CAST(:p AS real[]))"
                ),
                {"id": voice_id, "j": jpeg, "p": vec},
            )
            return await self._one(session, voice_id)

    async def delete_photo(self, ctx: SessionContext, voice_id: str, photo_id: int) -> Voice | None:
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "DELETE FROM app.growbot_voice_photos"
                    " WHERE id = :pid AND voice_id = CAST(:id AS uuid) RETURNING id"
                ),
                {"pid": photo_id, "id": voice_id},
            )
            if got.first() is None:
                return None
            return await self._one(session, voice_id)

    async def photo(
        self, ctx: SessionContext, voice_id: str, photo_id: int | None = None
    ) -> bytes | None:
        """One of a person's photos, or their newest."""
        if not _is_uuid(voice_id):
            return None
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT photo FROM app.growbot_voice_photos WHERE voice_id = CAST(:id AS uuid)"
                    " AND (CAST(:pid AS bigint) IS NULL OR id = CAST(:pid AS bigint))"
                    " ORDER BY id DESC LIMIT 1"
                ),
                {"id": voice_id, "pid": photo_id},
            )
            row = got.first()
            return bytes(row[0]) if row else None

    async def rank_faces(self, ctx: SessionContext, face: Sequence[float]) -> list[Match]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT v.id::text AS id, v.name, p.face_print FROM app.growbot_voices v"
                    " JOIN app.growbot_voice_photos p ON p.voice_id = v.id"
                )
            )
            known: dict[tuple[str, str], list[list[float]]] = {}
            for r in got.mappings():
                known.setdefault((r["id"], r["name"]), []).append(
                    [float(x) for x in r["face_print"]]
                )
        return face_scores(face, known)

    async def faces_known(self, ctx: SessionContext) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("SELECT EXISTS (SELECT 1 FROM app.growbot_voice_photos)")
            )
            return bool(got.scalar_one())
