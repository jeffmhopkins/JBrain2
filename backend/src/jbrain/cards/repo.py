"""The single reader and writer of `app.card_stacks` and `app.card_stack_cards` (migration 0412).

Every call runs under the caller's context, so RLS (`has_domain_scope('general')`) is what
decides whether a stack is visible; a narrowed session without `general` sees none.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.blob_refs import lock_blobs
from jbrain.cards.catalog import Match, card_value, match_from_json, match_json
from jbrain.cards.pipeline import ScannedCard
from jbrain.db.session import SessionContext, scoped_session
from jbrain.storage import BlobStore

CARDS_DOMAIN = "general"
CONDITIONS = ("NM", "LP", "MP", "HP", "unknown")
# The owner's "none of these": the card stays unmatched but is no longer asked about.
REJECTED = "you said it is none of these"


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

    @property
    def value(self) -> float | None:
        return card_value(self.match, self.condition)

    @property
    def currency(self) -> str | None:
        return self.match.price.currency if self.match and self.match.price else None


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
    " created_at, scanned_at, scan_id"
)
_CARD_FIELDS = (
    "id, position, kind, name, number, set_name, illustrator, hp, attacks, rarity,"
    " first_edition, condition, condition_notes, confidence, number_confidence, timestamp_ms,"
    " seen, crop_sha256, match, candidates, question, removed"
)


# A job's writes land only while its scan still owns the stack (a null `:scan` is a caller with
# no scan of its own, such as a test).
_HELD = " AND (cast(:scan AS uuid) IS NULL OR scan_id = cast(:scan AS uuid))"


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
                        " source_sha256s, domain_code)"
                        " VALUES (cast(:pid AS uuid), :title, :kind, :shas, :domain)"
                        f" RETURNING {_STACK_FIELDS}"
                    ),
                    {
                        "pid": ctx.principal_id,
                        "title": title,
                        "kind": source_kind,
                        "shas": list(source_sha256s),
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
        )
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
    ) -> list[str] | None:
        """The scan's cards, replacing any earlier scan's, with each crop's digest. Returns the
        replaced cards' crop digests (for the caller to free), or None when the stack was
        deleted while it scanned.

        `crops` (digest to bytes) are stored here, under their blob locks and inside the
        transaction that records them, so a concurrent free of identical bytes cannot unlink
        a file between its put and its row; a vanished stack stores none."""
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET status = 'ready', error = NULL,"
                        " frames = :frames, stills = :stills, scanned_at = now(),"
                        " trace = cast(:trace AS jsonb), updated_at = now()"
                        f" WHERE id = cast(:id AS uuid){_HELD} RETURNING id"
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
            if crops and blobs is not None:
                for sha in await lock_blobs(session, crops):
                    if not await blobs.exists(sha):
                        await blobs.put(crops[sha])
            old = (
                await session.execute(
                    text(
                        "DELETE FROM app.card_stack_cards WHERE stack_id = cast(:id AS uuid)"
                        " RETURNING crop_sha256"
                    ),
                    {"id": stack_id},
                )
            ).all()
            for position, (card, crop_sha) in enumerate(cards):
                read = card.read
                await session.execute(
                    text(
                        "INSERT INTO app.card_stack_cards (stack_id, position, kind, name,"
                        " number, set_name, illustrator, hp, attacks, rarity, first_edition,"
                        " condition, condition_notes, confidence, number_confidence,"
                        " timestamp_ms, seen, crop_sha256, match, candidates, question,"
                        " domain_code)"
                        " VALUES (cast(:stack AS uuid), :position, :kind, :name, :number,"
                        " :set_name, :illustrator, :hp, :attacks, :rarity, :first_edition,"
                        " :condition, :notes, :confidence, :number_confidence, :ts, :seen,"
                        " :crop, cast(:match AS jsonb), cast(:candidates AS jsonb), :question,"
                        " :domain)"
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
                        "condition": read.condition,
                        "notes": read.condition_notes,
                        "confidence": read.confidence,
                        "number_confidence": read.number_confidence,
                        "ts": card.timestamp_ms,
                        "seen": card.seen,
                        "crop": crop_sha,
                        "match": (
                            json.dumps(match_json(card.lookup.match))
                            if card.lookup.match is not None
                            else None
                        ),
                        "candidates": json.dumps([match_json(m) for m in card.lookup.candidates]),
                        "question": "" if card.lookup.match is not None else card.lookup.reason,
                        "domain": CARDS_DOMAIN,
                    },
                )
        return [r.crop_sha256 for r in old if r.crop_sha256]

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
    ) -> StoredCard | None:
        """The owner's answer about one card: which candidate it is, that it is none of them,
        its condition, or that it isn't a card. A `catalog_id` must be one of the card's own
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
            values = {
                "card": card_id,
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
                        " condition = :condition, removed = :removed"
                        f" WHERE id = cast(:card AS uuid) RETURNING {_CARD_FIELDS}"
                    ),
                    values,
                )
            ).one()
            await session.execute(
                text("UPDATE app.card_stacks SET updated_at = now() WHERE id = cast(:id AS uuid)"),
                {"id": stack_id},
            )
        return _card(updated)

    async def rename(self, ctx: SessionContext, stack_id: str, title: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            found = (
                await session.execute(
                    text(
                        "UPDATE app.card_stacks SET title = :title, updated_at = now()"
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
                    "UPDATE app.card_stacks SET share_item_id = cast(:item AS uuid)"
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
                        "UPDATE app.card_stacks SET share_item_id = cast(:item AS uuid)"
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
