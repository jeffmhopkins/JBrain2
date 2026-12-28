"""The single reader and writer of `app.card_stacks` and `app.card_stack_cards` (migration 0412).

Every call runs under the caller's context, so RLS (`has_domain_scope('general')`) is what
decides whether a stack is visible; a narrowed session without `general` sees none.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import lock_blobs
from jbrain.cards.catalog import (
    FINISHES,
    Match,
    card_currency,
    card_value,
    match_from_json,
    match_json,
    with_finish,
)
from jbrain.cards.graded import COMPANIES, GRADES, Graded, graded_json
from jbrain.cards.pipeline import ScannedCard
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import BlobStore

CARDS_DOMAIN = "general"
CONDITIONS = ("NM", "LP", "MP", "HP", "unknown")
# The owner's "none of these": the card stays unmatched but is no longer asked about.
REJECTED = "you said it is none of these"
DEFAULT_TITLE = "New stack"
MAX_SOURCES = 200


def card_key(name: str, number: str | None) -> str:
    """A card by what was read off it: how a rescan finds the owner's answers and deletions
    again, since the rows themselves are replaced."""
    return f"{name.strip().lower()}|{(number or '').strip().upper()}"


def auto_title(cards: Sequence[StoredCard]) -> str:
    """A stack named after its most valuable card, so two stacks never both read "Card
    photos"."""
    if not cards:
        return DEFAULT_TITLE
    top = cards[0].match.name if cards[0].match is not None else cards[0].name
    rest = len(cards) - 1
    return top if rest == 0 else f"{top} and {rest} more"


@dataclass(frozen=True)
class StoredCard:
    id: str
    position: int
    kind: str
    name: str
    number: str | None
    set_name: str | None
    illustrator: str | None
    hp: int | None
    attacks: tuple[str, ...]
    rarity: str | None
    first_edition: bool
    condition: str
    condition_notes: str
    confidence: float
    number_confidence: float
    timestamp_ms: int | None
    seen: int
    crop_sha256: str | None
    match: Match | None
    candidates: tuple[Match, ...]
    question: str
    removed: bool
    # The picture it was read from; the owner answered about it (kept through a rescan); a
    # read of this card alone is running, or why the last one failed.
    source_sha256: str | None = None
    fixed: bool = False
    rereading: bool = False
    reread_error: str | None = None
    reread_at: datetime | None = None
    # A slabbed copy: the grading company and grade (read off the label, or the owner's).
    grade_company: str | None = None
    grade_value: str | None = None
    finish: str = "unknown"

    @property
    def key(self) -> str:
        return card_key(self.name, self.number)

    @property
    def grade(self) -> tuple[str, str] | None:
        if self.grade_company and self.grade_value:
            return (self.grade_company, self.grade_value)
        return None

    @property
    def value(self) -> float | None:
        return card_value(self.match, self.condition, self.grade)

    @property
    def currency(self) -> str | None:
        return card_currency(self.match, self.grade)


@dataclass(frozen=True)
class Stack:
    id: str
    title: str
    source_kind: str
    source_sha256s: tuple[str, ...]
    status: str
    error: str | None
    frames: int
    stills: int
    share_item_id: str | None
    created_at: datetime
    scanned_at: datetime | None
    cards: tuple[StoredCard, ...] = field(default=())
    # The scan's steps (cards/trace.py); read by `get` alone, since a list has no use for it.
    trace: tuple[dict[str, Any], ...] = field(default=())
    # The scan that owns the stack now; a job writes only while it still holds it.
    scan_id: str = ""
    # Per source, "video" or "photo": a stack added to or combined can hold both.
    source_kinds: tuple[str, ...] = ()
    # The cards the owner deleted, by `card_key`, so a rescan does not bring them back.
    gone: tuple[str, ...] = ()
    auto_title: bool = False
    edited_at: datetime | None = None
    shared_at: datetime | None = None
    # The chat that holds the stack's reels, and the newest (migration 0417).
    reel_session_id: str | None = None
    reel_video_id: str | None = None
    # The reel the share page was last built with.
    shared_reel_video_id: str | None = None

    @property
    def share_stale(self) -> bool:
        """The page was built before the stack last changed."""
        return (
            self.share_item_id is not None
            and self.shared_at is not None
            and self.edited_at is not None
            and self.edited_at > self.shared_at
        )

    @property
    def sources(self) -> list[tuple[str, str]]:
        kinds = self.source_kinds or (
            ("video" if self.source_kind == "video" else "photo",) * len(self.source_sha256s)
        )
        return list(zip(kinds, self.source_sha256s, strict=False))

    @property
    def kept(self) -> list[StoredCard]:
        """The cards still in the stack, most valuable first (dollar prices, then euro-only
        ones, then the unpriced); a removed one is the owner's "that isn't a card"."""
        live = [c for c in self.cards if not c.removed]
        return sorted(
            live,
            key=lambda c: (c.value is None, c.currency != "USD", -(c.value or 0.0), c.position),
        )

    @property
    def total_value(self) -> float:
        """In dollars: a euro-priced card is listed, not added in."""
        return round(sum(c.value or 0.0 for c in self.kept if c.currency == "USD"), 2)

    @property
    def open_questions(self) -> int:
        return sum(
            1 for c in self.kept if c.match is None and c.question and c.question != REJECTED
        )


_STACK_FIELDS = (
    "id, title, source_kind, source_sha256s, status, error, frames, stills, share_item_id,"
    " created_at, scanned_at, scan_id, source_kinds, gone, auto_title, edited_at, shared_at,"
    " reel_session_id, reel_video_id, shared_reel_video_id"
)
_CARD_FIELDS = (
    "id, position, kind, name, number, set_name, illustrator, hp, attacks, rarity,"
    " first_edition, condition, condition_notes, confidence, number_confidence, timestamp_ms,"
    " seen, crop_sha256, match, candidates, question, removed, source_sha256, fixed, rereading,"
    " reread_error, reread_at, grade_company, grade, finish"
)


# A job's writes land only while its scan still owns the stack (a null `:scan` is a caller with
# no scan of its own, such as a test).
_HELD = " AND (cast(:scan AS uuid) IS NULL OR scan_id = cast(:scan AS uuid))"


# A scan replaces or adds to the rows a read of one card is about to write: it waits for a
# read that is still live (one hung for two minutes is fair game).
_NOT_READING = (
    " AND NOT EXISTS (SELECT 1 FROM app.card_stack_cards c WHERE c.stack_id = card_stacks.id"
    " AND c.rereading AND c.reread_at > now() - interval '2 minutes')"
)


def _stack(
    row: Any, cards: Sequence[StoredCard] = (), trace: Sequence[dict[str, Any]] = ()
) -> Stack:
    return Stack(
        id=str(row.id),
        title=row.title,
        source_kind=row.source_kind,
        source_sha256s=tuple(row.source_sha256s or ()),
        status=row.status,
        error=row.error,
        frames=int(row.frames),
        stills=int(row.stills),
        share_item_id=str(row.share_item_id) if row.share_item_id else None,
        created_at=row.created_at,
        scanned_at=row.scanned_at,
        cards=tuple(cards),
        trace=tuple(trace),
        scan_id=str(row.scan_id),
        source_kinds=tuple(row.source_kinds or ()),
        gone=tuple(str(g) for g in (row.gone or ()) if isinstance(g, str)),
        auto_title=bool(row.auto_title),
        edited_at=row.edited_at,
        shared_at=row.shared_at,
        reel_session_id=str(row.reel_session_id) if row.reel_session_id else None,
        reel_video_id=str(row.reel_video_id) if row.reel_video_id else None,
        shared_reel_video_id=str(row.shared_reel_video_id) if row.shared_reel_video_id else None,
    )


def _card(row: Any) -> StoredCard:
    candidates = row.candidates if isinstance(row.candidates, list) else []
    return StoredCard(
        id=str(row.id),
        position=int(row.position),
        kind=row.kind,
        name=row.name,
        number=row.number,
        set_name=row.set_name,
        illustrator=row.illustrator,
        hp=row.hp,
        attacks=tuple(row.attacks or ()),
        rarity=row.rarity,
        first_edition=bool(row.first_edition),
        condition=row.condition,
        condition_notes=row.condition_notes,
        confidence=float(row.confidence),
        number_confidence=float(row.number_confidence),
        timestamp_ms=row.timestamp_ms,
        seen=int(row.seen),
        crop_sha256=row.crop_sha256,
        match=match_from_json(row.match),
        candidates=tuple(m for m in (match_from_json(c) for c in candidates) if m is not None),
        question=row.question,
        removed=bool(row.removed),
        source_sha256=row.source_sha256,
        fixed=bool(row.fixed),
        rereading=bool(row.rereading),
        reread_error=row.reread_error,
        reread_at=row.reread_at,
        grade_company=row.grade_company,
        grade_value=row.grade,
        finish=row.finish,
    )


def _fresher(prior: Match | None, new: Match | None) -> Match | None:
    """The owner's printing, with today's prices when the new scan found the same one."""
    if prior is None or new is None or prior.catalog_id != new.catalog_id:
        return prior
    return (
        new if new.graded is not None or prior.graded is None else replace(new, graded=prior.graded)
    )


class CardStackRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def create(
        self,
        ctx: SessionContext,
        *,
        title: str,
        source_kind: str,
        source_sha256s: Sequence[str],
        blobs: BlobStore | None = None,
        source_kinds: Sequence[str] | None = None,
    ) -> Stack:
        """With `blobs`, the stack is recorded under its bytes' blob locks, and only while
        they are still stored: a delete freeing identical bytes cannot unlink them between
        the check and the row (blob_refs.lock_blobs). LookupError when one is gone."""
        async with scoped_session(self._maker, ctx) as session:
            if blobs is not None:
                for sha in await lock_blobs(session, source_sha256s):
                    if not await blobs.exists(sha):
                        raise LookupError(sha)
            row = (
                await session.execute(
                    text(
                        "INSERT INTO app.card_stacks (principal_id, title, source_kind,"
                        " source_sha256s, source_kinds, domain_code)"
                        " VALUES (cast(:pid AS uuid), :title, :kind, :shas, :kinds, :domain)"
                        f" RETURNING {_STACK_FIELDS}"
                    ),
                    {
                        "pid": ctx.principal_id,
                        "title": title,
                        "kind": source_kind,
                        "shas": list(source_sha256s),
                        "kinds": list(
                            source_kinds
                            or [("video" if source_kind == "video" else "photo")]
                            * len(source_sha256s)
                        ),
                        "domain": CARDS_DOMAIN,
                    },
                )
            ).one()
        return _stack(row)

    async def _cards(self, session: AsyncSession, stack_id: str) -> list[StoredCard]:
        rows = (
            await session.execute(
                text(
                    f"SELECT {_CARD_FIELDS} FROM app.card_stack_cards"
                    " WHERE stack_id = cast(:id AS uuid) ORDER BY position, id"
                ),
                {"id": stack_id},
            )
        ).all()
        return [_card(r) for r in rows]

    async def get(self, ctx: SessionContext, stack_id: str) -> Stack | None:
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        f"SELECT {_STACK_FIELDS}, trace FROM app.card_stacks"
                        " WHERE id = cast(:id AS uuid)"
                    ),
                    {"id": stack_id},
                )
            ).first()
            if row is None:
                return None
            return _stack(row, await self._cards(session, stack_id), row.trace or ())

    async def list_stacks(self, ctx: SessionContext) -> list[Stack]:
        """Every stack with its cards, newest first: a household's stacks are tens, not
        thousands, and the list shows each one's total."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        f"SELECT {_STACK_FIELDS} FROM app.card_stacks ORDER BY created_at DESC, id"
                    )
                )
            ).all()
            return [_stack(r, await self._cards(session, str(r.id))) for r in rows]

    async def start_scan(
        self, ctx: SessionContext, stack_id: str, *, take_over: bool = False
    ) -> Stack | None:
        """Mark the stack scanning; None when it already is. `take_over` restarts a stack
        stuck in `scanning` with no job left to finish it (its job failed, or never queued),
        once it has sat untouched for two minutes."""
        guard = (
            " AND (status <> 'scanning' OR updated_at < now() - interval '2 minutes')"
            if take_over
            else " AND status <> 'scanning'"
        ) + _NOT_READING
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET status = 'scanning', error = NULL,"
                        " trace = '[]'::jsonb, scan_id = gen_random_uuid(), updated_at = now()"
                        f" WHERE id = cast(:id AS uuid){guard}"
                        f" RETURNING {_STACK_FIELDS}"
                    ),
                    {"id": stack_id},
                )
            ).first()
        return _stack(row) if row is not None else None

    async def save_scan(
        self,
        ctx: SessionContext,
        stack_id: str,
        cards: Sequence[tuple[ScannedCard, str | None]],
        *,
        frames: int,
        stills: int,
        crops: Mapping[str, bytes] | None = None,
        blobs: BlobStore | None = None,
        trace: Sequence[dict[str, Any]] = (),
        scan_id: str | None = None,
        append: bool = False,
    ) -> list[str] | None:
        """The scan's cards with each crop's digest. A whole-stack scan replaces the earlier
        scan's cards, keeping the owner's answers on a card read the same way again and
        leaving out the cards the owner deleted; `append` (cards added to the stack) puts
        them after the ones it has. Returns the replaced cards' picture digests (for the
        caller to free), or None when the stack was deleted, or taken over, while it scanned.

        `crops` (digest to bytes), and each card's still, are stored here, under their blob
        locks and inside the transaction that records them, so a concurrent free of identical
        bytes cannot unlink a file between its put and its row; a vanished stack stores none.
        """
        pictures = dict(crops or {})
        stills_of: list[str | None] = []
        for card, _ in cards:
            if card.still_jpeg:
                sha = hashlib.sha256(card.still_jpeg).hexdigest()
                pictures.setdefault(sha, card.still_jpeg)
                stills_of.append(sha)
            else:
                stills_of.append(None)
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET status = 'ready', error = NULL,"
                        " frames = :frames, stills = :stills, scanned_at = now(),"
                        " trace = cast(:trace AS jsonb), updated_at = now(), edited_at = now()"
                        f" WHERE id = cast(:id AS uuid){_HELD} RETURNING gone"
                    ),
                    {
                        "id": stack_id,
                        "frames": frames,
                        "stills": stills,
                        "trace": json.dumps(list(trace)),
                        "scan": scan_id,
                    },
                )
            ).first()
            if found is None:
                return None
            if pictures and blobs is not None:
                for sha in await lock_blobs(session, pictures):
                    if not await blobs.exists(sha):
                        await blobs.put(pictures[sha])
            gone = {g for g in (found.gone or ()) if isinstance(g, str)}
            start = 0
            answered: dict[str, StoredCard] = {}
            old: Sequence[Any] = ()
            if append:
                start = (
                    await session.execute(
                        text(
                            "SELECT coalesce(max(position) + 1, 0) FROM app.card_stack_cards"
                            " WHERE stack_id = cast(:id AS uuid)"
                        ),
                        {"id": stack_id},
                    )
                ).scalar_one()
            else:
                old = (
                    await session.execute(
                        text(
                            "DELETE FROM app.card_stack_cards WHERE stack_id = cast(:id AS uuid)"
                            f" RETURNING {_CARD_FIELDS}"
                        ),
                        {"id": stack_id},
                    )
                ).all()
                for row in old:
                    prior = _card(row)
                    if prior.fixed:
                        answered.setdefault(prior.key, prior)
            position = start
            for (card, crop_sha), still_sha in zip(cards, stills_of, strict=True):
                read = card.read
                key = card_key(read.name, read.number)
                if key in gone:
                    if not append:
                        continue
                    # A copy added again is wanted again: a later rescan must keep it too.
                    gone.discard(key)
                    await session.execute(
                        text(
                            "UPDATE app.card_stacks SET gone = gone - cast(:key AS text)"
                            " WHERE id = cast(:id AS uuid)"
                        ),
                        {"id": stack_id, "key": key},
                    )
                prior = answered.pop(key, None)
                match = card.lookup.match
                candidates = list(card.lookup.candidates)
                question = "" if match is not None else card.lookup.reason
                condition, removed = read.condition, False
                slab = card.grade
                finish = read.finish
                if prior is not None:
                    match, candidates, question = (
                        _fresher(prior.match, match),
                        list(prior.candidates),
                        prior.question,
                    )
                    condition, removed = prior.condition, prior.removed
                    slab = prior.grade or card.grade
                    if prior.finish != "unknown":
                        finish = prior.finish
                # The price is always the finish the card says it is.
                if match is not None and finish != "unknown":
                    match = with_finish(match, finish)
                await session.execute(
                    text(
                        "INSERT INTO app.card_stack_cards (stack_id, position, kind, name,"
                        " number, set_name, illustrator, hp, attacks, rarity, first_edition,"
                        " condition, condition_notes, confidence, number_confidence,"
                        " timestamp_ms, seen, crop_sha256, match, candidates, question,"
                        " removed, source_sha256, fixed, grade_company, grade, finish,"
                        " domain_code)"
                        " VALUES (cast(:stack AS uuid), :position, :kind, :name, :number,"
                        " :set_name, :illustrator, :hp, :attacks, :rarity, :first_edition,"
                        " :condition, :notes, :confidence, :number_confidence, :ts, :seen,"
                        " :crop, cast(:match AS jsonb), cast(:candidates AS jsonb), :question,"
                        " :removed, :source, :fixed, :company, :grade, :finish, :domain)"
                    ),
                    {
                        "stack": stack_id,
                        "position": position,
                        "kind": read.kind,
                        "name": read.name,
                        "number": read.number,
                        "set_name": read.set_name,
                        "illustrator": read.illustrator,
                        "hp": read.hp,
                        "attacks": list(read.attacks),
                        "rarity": read.rarity,
                        "first_edition": read.first_edition,
                        "condition": condition,
                        "notes": read.condition_notes,
                        "confidence": read.confidence,
                        "number_confidence": read.number_confidence,
                        "ts": card.timestamp_ms,
                        "seen": card.seen,
                        "crop": crop_sha,
                        "match": json.dumps(match_json(match)) if match is not None else None,
                        "candidates": json.dumps([match_json(m) for m in candidates]),
                        "question": question,
                        "removed": removed,
                        "source": still_sha,
                        "fixed": prior is not None,
                        "company": slab[0] if slab else None,
                        "grade": slab[1] if slab else None,
                        "finish": finish,
                        "domain": CARDS_DOMAIN,
                    },
                )
                position += 1
        return [sha for r in old for sha in (r.crop_sha256, r.source_sha256) if sha]

    async def fail_scan(
        self,
        ctx: SessionContext,
        stack_id: str,
        error: str,
        trace: Sequence[dict[str, Any]] = (),
        scan_id: str | None = None,
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET status = 'failed', error = :error,"
                    " trace = cast(:trace AS jsonb), updated_at = now()"
                    f" WHERE id = cast(:id AS uuid){_HELD}"
                ),
                {
                    "id": stack_id,
                    "error": error[:500],
                    "trace": json.dumps(list(trace)),
                    "scan": scan_id,
                },
            )

    async def set_trace(
        self,
        ctx: SessionContext,
        stack_id: str,
        trace: Sequence[dict[str, Any]],
        scan_id: str | None = None,
    ) -> None:
        """The steps so far, while the scan runs. It touches `updated_at` too, so a scan that
        is visibly working is never taken over as stuck."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET trace = cast(:trace AS jsonb), updated_at = now()"
                    f" WHERE id = cast(:id AS uuid) AND status = 'scanning'{_HELD}"
                ),
                {"id": stack_id, "trace": json.dumps(list(trace)), "scan": scan_id},
            )

    async def update_card(
        self,
        ctx: SessionContext,
        stack_id: str,
        card_id: str,
        *,
        catalog_id: str | None = None,
        unmatch: bool = False,
        condition: str | None = None,
        removed: bool | None = None,
        grade: tuple[str, str] | None = None,
        ungrade: bool = False,
        finish: str | None = None,
    ) -> StoredCard | None:
        """The owner's answer about one card: which candidate it is, that it is none of them,
        its condition, its slab's company and grade (or that it is raw), or that it isn't a
        card. A `catalog_id` must be one of the card's own
        candidates (or its match): the answer picks, it never invents a printing."""
        async with scoped_session(self._maker, ctx) as session:
            # The stack row first, the order a save and a delete take, so an answer landing
            # with either waits rather than deadlocks.
            await session.execute(
                text("SELECT 1 FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"),
                {"id": stack_id},
            )
            row = (
                await session.execute(
                    text(
                        f"SELECT {_CARD_FIELDS} FROM app.card_stack_cards"
                        " WHERE id = cast(:card AS uuid) AND stack_id = cast(:stack AS uuid)"
                        " FOR UPDATE"
                    ),
                    {"card": card_id, "stack": stack_id},
                )
            ).first()
            if row is None:
                return None
            card = _card(row)
            match, candidates, question = card.match, list(card.candidates), card.question
            if catalog_id is not None:
                pool = ([match] if match is not None else []) + candidates
                chosen = next((m for m in pool if m.catalog_id == catalog_id), None)
                if chosen is None:
                    raise ValueError("that printing is not one of this card's candidates")
                rest = [m for m in pool if m.catalog_id != catalog_id]
                match, candidates, question = chosen, rest, ""
            elif unmatch:
                if match is not None:
                    candidates = [match, *candidates]
                match, question = None, REJECTED
            if finish is not None:
                if finish not in FINISHES:
                    raise ValueError("that is not a finish")
                if match is not None:
                    match = with_finish(match, finish)
            slab = card.grade
            if grade is not None:
                if grade[0] not in COMPANIES or grade[1] not in GRADES:
                    raise ValueError("that is not a grading company and grade")
                slab = grade
            elif ungrade:
                slab = None
            values = {
                "card": card_id,
                "company": slab[0] if slab else None,
                "grade": slab[1] if slab else None,
                "finish": finish if finish is not None else card.finish,
                "match": json.dumps(match_json(match)) if match is not None else None,
                "candidates": json.dumps([match_json(m) for m in candidates]),
                "question": question,
                "condition": condition if condition in CONDITIONS else card.condition,
                "removed": card.removed if removed is None else removed,
            }
            updated = (
                await session.execute(
                    text(
                        "UPDATE app.card_stack_cards SET match = cast(:match AS jsonb),"
                        " candidates = cast(:candidates AS jsonb), question = :question,"
                        " condition = :condition, removed = :removed, fixed = true,"
                        " grade_company = :company, grade = :grade, finish = :finish"
                        f" WHERE id = cast(:card AS uuid) RETURNING {_CARD_FIELDS}"
                    ),
                    values,
                )
            ).one()
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET updated_at = now(), edited_at = now()"
                    " WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id},
            )
        return _card(updated)

    async def rename(self, ctx: SessionContext, stack_id: str, title: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET title = :title, auto_title = false,"
                        " updated_at = now(), edited_at = now()"
                        " WHERE id = cast(:id AS uuid) RETURNING id"
                    ),
                    {"id": stack_id, "title": title},
                )
            ).first()
        return found is not None

    async def set_share(self, ctx: SessionContext, stack_id: str, item_id: str | None) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET share_item_id = cast(:item AS uuid),"
                    " shared_at = CASE WHEN :item IS NULL THEN NULL ELSE now() END"
                    " WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id, "item": item_id},
            )

    async def claim_share(self, ctx: SessionContext, stack_id: str, item_id: str) -> bool:
        """Record the stack's first page; False when another publish got there first (two
        taps at once), so the caller takes its own item down instead of orphaning a link."""
        async with scoped_session(self._maker, ctx) as session:
            won = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET share_item_id = cast(:item AS uuid),"
                        " shared_at = now()"
                        " WHERE id = cast(:id AS uuid) AND share_item_id IS NULL RETURNING id"
                    ),
                    {"id": stack_id, "item": item_id},
                )
            ).first()
        return won is not None

    async def delete(self, ctx: SessionContext, stack_id: str) -> Stack | None:
        """The stack as it was, so the caller can release its blobs and its page. Its cards
        are read and deleted in the one transaction, so a scan committing at the same moment
        cannot slip in pictures that nobody frees."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        f"SELECT {_STACK_FIELDS} FROM app.card_stacks"
                        " WHERE id = cast(:id AS uuid) FOR UPDATE"
                    ),
                    {"id": stack_id},
                )
            ).first()
            if row is None:
                return None
            cards = (
                await session.execute(
                    text(
                        "DELETE FROM app.card_stack_cards WHERE stack_id = cast(:id AS uuid)"
                        f" RETURNING {_CARD_FIELDS}"
                    ),
                    {"id": stack_id},
                )
            ).all()
            await session.execute(
                text("DELETE FROM app.card_stacks WHERE id = cast(:id AS uuid)"),
                {"id": stack_id},
            )
        return _stack(row, [_card(c) for c in cards])

    async def set_reel_chat(self, ctx: SessionContext, stack_id: str, session_id: str) -> None:
        """Kept as soon as the chat is made, so a render the box refuses next does not leave
        it behind for the next tap to make another."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET reel_session_id = cast(:chat AS uuid)"
                    " WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id, "chat": session_id},
            )

    async def set_reel(
        self, ctx: SessionContext, stack_id: str, *, video_id: str, seen: str | None
    ) -> bool:
        """Point the stack at its new reel, only if it still points where this request saw it
        (or at nothing, its last reel deleted meanwhile): False when another tap's reel landed
        first."""
        async with scoped_session(self._maker, ctx) as session:
            won = await session.execute(
                text(
                    "UPDATE app.card_stacks SET reel_video_id = cast(:video AS uuid)"
                    " WHERE id = cast(:id AS uuid)"
                    " AND (reel_video_id IS NULL"
                    " OR reel_video_id = cast(:seen AS uuid)) RETURNING id"
                ),
                {"id": stack_id, "video": video_id, "seen": seen},
            )
            return won.first() is not None

    async def set_shared_reel(
        self, ctx: SessionContext, stack_id: str, video_id: str | None
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET shared_reel_video_id = cast(:video AS uuid)"
                    " WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id, "video": video_id},
            )

    async def mark_shared(self, ctx: SessionContext, stack_id: str) -> None:
        """The page was rebuilt from the stack as it is now."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("UPDATE app.card_stacks SET shared_at = now() WHERE id = cast(:id AS uuid)"),
                {"id": stack_id},
            )

    async def retitle(self, ctx: SessionContext, stack_id: str) -> None:
        """Name a stack the owner hasn't named after its most valuable card."""
        stack = await self.get(ctx, stack_id)
        if stack is None or not stack.auto_title:
            return
        title = auto_title(stack.kept)[:120]
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET title = :title"
                    " WHERE id = cast(:id AS uuid) AND auto_title"
                ),
                {"id": stack_id, "title": title},
            )

    async def add_sources(
        self,
        ctx: SessionContext,
        stack_id: str,
        sources: Sequence[tuple[str, str]],
        *,
        blobs: BlobStore | None = None,
    ) -> Stack | None:
        """More clips or photos on a stack that is not scanning, which then scans just them
        (the job's `add` mode). None when the stack is scanning, or would pass
        `MAX_SOURCES`; LookupError when an upload is gone."""
        async with scoped_session(self._maker, ctx) as session:
            # The stack row before the blob locks, the order a read of one card takes.
            await session.execute(
                text("SELECT 1 FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"),
                {"id": stack_id},
            )
            if blobs is not None:
                for sha in await lock_blobs(session, [sha for _, sha in sources]):
                    if not await blobs.exists(sha):
                        raise LookupError(sha)
            row = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET"
                        " source_sha256s = source_sha256s || cast(:shas AS text[]),"
                        " source_kinds = source_kinds || cast(:kinds AS text[]),"
                        " source_kind = CASE WHEN source_kind = :kind THEN source_kind"
                        "   ELSE 'mixed' END,"
                        " status = 'scanning', error = NULL, trace = '[]'::jsonb,"
                        " scan_id = gen_random_uuid(), updated_at = now()"
                        " WHERE id = cast(:id AS uuid) AND status <> 'scanning'"
                        f" AND cardinality(source_sha256s) + :n <= :cap{_NOT_READING}"
                        f" RETURNING {_STACK_FIELDS}"
                    ),
                    {
                        "id": stack_id,
                        "shas": [sha for _, sha in sources],
                        "kinds": [kind for kind, _ in sources],
                        "kind": "video" if all(k == "video" for k, _ in sources) else "photos",
                        "n": len(sources),
                        "cap": MAX_SOURCES,
                    },
                )
            ).first()
        return _stack(row) if row is not None else None

    async def delete_card(
        self, ctx: SessionContext, stack_id: str, card_id: str
    ) -> StoredCard | None:
        """A card the owner no longer has: gone from the stack, and remembered by what was read
        off it so a rescan leaves it out. None when there is no such card, or the stack is
        scanning (its save would race the delete)."""
        async with scoped_session(self._maker, ctx) as session:
            held = (
                await session.execute(
                    text(
                        "SELECT status FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"
                    ),
                    {"id": stack_id},
                )
            ).first()
            if held is None or held.status == "scanning":
                return None
            row = (
                await session.execute(
                    text(
                        "DELETE FROM app.card_stack_cards WHERE id = cast(:card AS uuid)"
                        f" AND stack_id = cast(:id AS uuid) RETURNING {_CARD_FIELDS}"
                    ),
                    {"id": stack_id, "card": card_id},
                )
            ).first()
            if row is None:
                return None
            card = _card(row)
            # Another copy still in the stack keeps the card: a rescan, which keeps one card
            # per read, must still bring that one back.
            others = (
                await session.execute(
                    text(
                        "SELECT name, number FROM app.card_stack_cards"
                        " WHERE stack_id = cast(:id AS uuid)"
                    ),
                    {"id": stack_id},
                )
            ).all()
            gone = not any(card_key(o.name, o.number) == card.key for o in others)
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET gone = CASE"
                    " WHEN NOT :gone OR gone @> cast(:key AS jsonb) THEN gone"
                    " ELSE gone || cast(:key AS jsonb) END,"
                    " updated_at = now(), edited_at = now() WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id, "key": json.dumps([card.key]), "gone": gone},
            )
        return card

    async def combine(self, ctx: SessionContext, into_id: str, from_id: str) -> Stack | None:
        """Move every card of `from_id`, with the owner's answers on it, and its sources onto
        `into_id`, then delete `from_id`. Returns `from_id` as it was (its page is the
        caller's to take down), or None when either is missing or scanning, or the two would
        pass `MAX_SOURCES`."""
        if into_id == from_id:
            return None
        async with scoped_session(self._maker, ctx) as session:
            # Both rows locked in one order, so two combines of the same pair cannot deadlock.
            rows = {
                str(r.id): r
                for r in (
                    await session.execute(
                        text(
                            f"SELECT {_STACK_FIELDS} FROM app.card_stacks"
                            " WHERE id IN (cast(:a AS uuid), cast(:b AS uuid))"
                            " ORDER BY id FOR UPDATE"
                        ),
                        {"a": into_id, "b": from_id},
                    )
                ).all()
            }
            into, source = rows.get(into_id), rows.get(from_id)
            if into is None or source is None or "scanning" in (into.status, source.status):
                return None
            if len(into.source_sha256s) + len(source.source_sha256s) > MAX_SOURCES:
                return None
            busy = (
                await session.execute(
                    text(
                        "SELECT 1 FROM app.card_stack_cards WHERE rereading"
                        " AND stack_id IN (cast(:a AS uuid), cast(:b AS uuid)) LIMIT 1"
                    ),
                    {"a": into_id, "b": from_id},
                )
            ).first()
            if busy is not None:
                return None
            await session.execute(
                text(
                    "UPDATE app.card_stack_cards SET stack_id = cast(:into AS uuid),"
                    " position = position + (SELECT coalesce(max(position) + 1, 0)"
                    "   FROM app.card_stack_cards WHERE stack_id = cast(:into AS uuid))"
                    " WHERE stack_id = cast(:src AS uuid)"
                ),
                {"into": into_id, "src": from_id},
            )
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET"
                    " source_sha256s = source_sha256s || cast(:shas AS text[]),"
                    " source_kinds = source_kinds || cast(:kinds AS text[]),"
                    " source_kind = CASE WHEN source_kind = :kind THEN source_kind"
                    "   ELSE 'mixed' END,"
                    " gone = gone || cast(:gone AS jsonb),"
                    " updated_at = now(), edited_at = now() WHERE id = cast(:into AS uuid)"
                ),
                {
                    "into": into_id,
                    "shas": list(source.source_sha256s),
                    "kinds": [kind for kind, _ in _stack(source).sources],
                    "kind": source.source_kind,
                    "gone": json.dumps(list(source.gone or [])),
                },
            )
            await session.execute(
                text("DELETE FROM app.card_stacks WHERE id = cast(:src AS uuid)"),
                {"src": from_id},
            )
        return _stack(source)

    async def start_reread(
        self,
        ctx: SessionContext,
        stack_id: str,
        card_id: str,
        source_sha256: str | None,
        *,
        blobs: BlobStore | None = None,
    ) -> tuple[StoredCard, str | None] | None:
        """Mark one card being read again, from `source_sha256` (a new picture of it, held
        under its blob lock and refused if gone) or the picture it was read from. Returns the
        card and the picture a new one replaced, for the caller to free. None when there is no
        such card, it is already being read (a read left for two minutes by a killed worker
        is taken over), or the stack is scanning; LookupError when the new picture is gone."""
        async with scoped_session(self._maker, ctx) as session:
            held = (
                await session.execute(
                    text(
                        "SELECT status FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"
                    ),
                    {"id": stack_id},
                )
            ).first()
            if held is None or held.status == "scanning":
                return None
            if source_sha256 is not None and blobs is not None:
                await lock_blobs(session, [source_sha256])
                if not await blobs.exists(source_sha256):
                    raise LookupError(source_sha256)
            before = (
                await session.execute(
                    text(
                        "SELECT source_sha256 FROM app.card_stack_cards"
                        " WHERE id = cast(:card AS uuid) AND stack_id = cast(:id AS uuid)"
                        " FOR UPDATE"
                    ),
                    {"id": stack_id, "card": card_id},
                )
            ).first()
            if before is None:
                return None
            row = (
                await session.execute(
                    text(
                        "UPDATE app.card_stack_cards SET rereading = true, reread_error = NULL,"
                        " reread_at = now(), source_sha256 = coalesce(:sha, source_sha256)"
                        " WHERE id = cast(:card AS uuid)"
                        " AND (NOT rereading OR reread_at < now() - interval '2 minutes')"
                        " AND coalesce(:sha, source_sha256) IS NOT NULL"
                        f" RETURNING {_CARD_FIELDS}"
                    ),
                    {"card": card_id, "sha": source_sha256},
                )
            ).first()
        if row is None:
            return None
        replaced = before.source_sha256
        return _card(row), (replaced if source_sha256 and replaced != source_sha256 else None)

    async def finish_reread(
        self,
        ctx: SessionContext,
        stack_id: str,
        card_id: str,
        card: ScannedCard,
        *,
        crop_sha256: str | None,
        crops: Mapping[str, bytes] | None = None,
        blobs: BlobStore | None = None,
    ) -> str | None:
        """The card as read again: what was read, its picture and its match replace the old,
        and the owner's earlier answers go, since they were about the old read. The new read
        counts as settled (`fixed`), so a rescan of the stack's older pictures keeps it.
        Returns the old crop's digest for the caller to free, or None when the card is gone,
        no longer being read, or its stack is scanning."""
        read = card.read
        async with scoped_session(self._maker, ctx) as session:
            # The stack row first, the order a save and a delete take, so they wait on each
            # other rather than deadlock.
            held = (
                await session.execute(
                    text(
                        "SELECT status FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"
                    ),
                    {"id": stack_id},
                )
            ).first()
            if held is None or held.status == "scanning":
                return None
            old = (
                await session.execute(
                    text(
                        "SELECT crop_sha256, finish FROM app.card_stack_cards"
                        " WHERE id = cast(:card AS uuid) AND stack_id = cast(:id AS uuid)"
                        " AND rereading FOR UPDATE"
                    ),
                    {"id": stack_id, "card": card_id},
                )
            ).first()
            if old is None:
                return None
            if crops and blobs is not None:
                for sha in await lock_blobs(session, crops):
                    if not await blobs.exists(sha):
                        await blobs.put(crops[sha])
            match = card.lookup.match
            # A read that couldn't see the finish keeps the owner's, and is priced as it.
            finish = read.finish if read.finish != "unknown" else old.finish
            if match is not None and finish != "unknown":
                match = with_finish(match, finish)
            await session.execute(
                text(
                    "UPDATE app.card_stack_cards SET kind = :kind, name = :name,"
                    " number = :number, set_name = :set_name, illustrator = :illustrator,"
                    " hp = :hp, attacks = :attacks, rarity = :rarity,"
                    " first_edition = :first_edition, condition = :condition,"
                    " condition_notes = :notes, confidence = :confidence,"
                    " number_confidence = :number_confidence, crop_sha256 = :crop,"
                    " match = cast(:match AS jsonb), candidates = cast(:candidates AS jsonb),"
                    " question = :question, removed = false, fixed = true,"
                    " rereading = false, reread_error = NULL,"
                    " grade_company = coalesce(cast(:company AS text), grade_company),"
                    " grade = CASE WHEN cast(:company AS text) IS NULL THEN grade"
                    "   ELSE cast(:grade AS text) END,"
                    " finish = :finish"
                    " WHERE id = cast(:card AS uuid)"
                ),
                {
                    "card": card_id,
                    "kind": read.kind,
                    "name": read.name,
                    "number": read.number,
                    "set_name": read.set_name,
                    "illustrator": read.illustrator,
                    "hp": read.hp,
                    "attacks": list(read.attacks),
                    "rarity": read.rarity,
                    "first_edition": read.first_edition,
                    "condition": read.condition,
                    "notes": read.condition_notes,
                    "confidence": read.confidence,
                    "number_confidence": read.number_confidence,
                    "crop": crop_sha256,
                    "match": json.dumps(match_json(match)) if match is not None else None,
                    "candidates": json.dumps([match_json(m) for m in card.lookup.candidates]),
                    "question": "" if match is not None else card.lookup.reason,
                    # A slab read on the new picture says what it is; none leaves the
                    # owner's grade as it was.
                    "company": card.grade[0] if card.grade else None,
                    "grade": card.grade[1] if card.grade else None,
                    "finish": finish,
                },
            )
            await session.execute(
                text(
                    "UPDATE app.card_stacks SET updated_at = now(), edited_at = now()"
                    " WHERE id = cast(:id AS uuid)"
                ),
                {"id": stack_id},
            )
        return old.crop_sha256 if old.crop_sha256 != crop_sha256 else None

    async def set_graded(
        self, ctx: SessionContext, stack_id: str, card_id: str, catalog_id: str, graded: Graded
    ) -> StoredCard | None:
        """A card's graded prices, asked for after the scan (a grade set, or a printing picked
        by the owner). Lands only while the card is still matched to `catalog_id`."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("SELECT 1 FROM app.card_stacks WHERE id = cast(:id AS uuid) FOR UPDATE"),
                {"id": stack_id},
            )
            row = (
                await session.execute(
                    text(
                        "UPDATE app.card_stack_cards"
                        " SET match = jsonb_set(match, '{graded}', cast(:graded AS jsonb))"
                        " WHERE id = cast(:card AS uuid) AND stack_id = cast(:id AS uuid)"
                        " AND match->>'catalog_id' = :catalog"
                        f" RETURNING {_CARD_FIELDS}"
                    ),
                    {
                        "id": stack_id,
                        "card": card_id,
                        "catalog": catalog_id,
                        "graded": json.dumps(graded_json(graded)),
                    },
                )
            ).first()
            if row is not None:
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET updated_at = now(), edited_at = now()"
                        " WHERE id = cast(:id AS uuid)"
                    ),
                    {"id": stack_id},
                )
        return _card(row) if row is not None else None

    async def fail_reread(
        self, ctx: SessionContext, stack_id: str, card_id: str, error: str
    ) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.card_stack_cards SET rereading = false, reread_error = :error"
                    " WHERE id = cast(:card AS uuid) AND stack_id = cast(:id AS uuid)"
                ),
                {"id": stack_id, "card": card_id, "error": error[:300]},
            )
