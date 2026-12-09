"""Seat share links (`docs/plans/SCIFI_RPG_PLAN.md` §3b, wave R5): the store and the guest's view.

The owner mints a link for one seat of one game; only the token's SHA-256 is kept
(`app.rpg_seat_links`, migration 0285). A guest holding the token runs under
`rpg_seat_context(hash)`, which can read its own live link and insert a move for that link's
game and seat, and nothing else. So the two guest-side calls here (`resolve`, `add_move`) are
the only ones that run under it; everything else, the game read the guest's view is built
from included, runs owner-side and is filtered here before it leaves.

A move is one append-only row. The route claims it owner-side (`claim` re-checks the link is
live and takes the game and seat from the link row, never from the request), the runner
applies it as it applies the owner's, and `settle` marks it consumed and counts a turn.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.auth import keys
from jbrain.db.session import SessionContext, rpg_seat_context, scoped_session
from jbrain.rpg.store import GameRow
from jbrain.rpg.table import CREW_SEATS

HOURS_MAX: Final = 168
BUDGET_MAX: Final = 200
# A move left unconsumed this long was cut off (a restart between insert and claim); it must
# not hold the link's one place in flight for good.
STALE_SECONDS: Final = 60
MOVE_KINDS: Final = ("move", "choose", "pick", "help")
_COLS = "id, game_id, seat, expires_at, turn_budget, turns_used, status, created_at, updated_at"
_LIVE = "l.status = 'live' AND l.expires_at > now()"


class SeatBusyError(RuntimeError):
    """A move is already in flight on this link (the routes' 409)."""


class LinkDeadError(RuntimeError):
    """The link stopped being live between resolving it and acting on it (the routes' 401)."""


@dataclass(frozen=True)
class SeatLink:
    id: str
    game_id: int
    seat: str
    expires_at: datetime
    turn_budget: int
    turns_used: int
    status: str
    created_at: datetime

    @property
    def turns_left(self) -> int:
        return max(0, self.turn_budget - self.turns_used)

    def shown_status(self, now: datetime) -> str:
        """`expired` is a live link past its time; the row keeps saying `live`."""
        if self.status == "live" and self.expires_at <= now:
            return "expired"
        return self.status


@dataclass(frozen=True)
class SeatMove:
    id: str
    link_id: str
    game_id: int
    seat: str
    kind: str
    body: dict[str, Any]


def _link(r: Any) -> SeatLink:
    return SeatLink(
        id=str(r["id"]),
        game_id=int(r["game_id"]),
        seat=str(r["seat"]),
        expires_at=r["expires_at"],
        turn_budget=int(r["turn_budget"]),
        turns_used=int(r["turns_used"]),
        status=str(r["status"]),
        created_at=r["created_at"],
    )


def _uuid(value: str) -> str | None:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def token_hash(token: str) -> str:
    return keys.hash_token(token)


class SqlSeatLinks:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    # ---------- the owner's side ----------

    async def mint(
        self, ctx: SessionContext, game: int, seat: str, *, hours: int, turn_budget: int
    ) -> tuple[str, SeatLink]:
        """A new link for the seat; any earlier one for it is revoked in the same transaction.
        The bearer token is returned here once and never again."""
        secret = keys.generate_capability_key()
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.rpg_seat_links SET status = 'revoked', updated_at = now()"
                    " WHERE game_id = :g AND seat = :s AND status IN ('live', 'suspended')"
                ),
                {"g": game, "s": seat},
            )
            got = await session.execute(
                text(
                    "INSERT INTO app.rpg_seat_links"
                    " (game_id, seat, token_sha256, expires_at, turn_budget)"
                    " VALUES (:g, :s, :h, now() + make_interval(hours => :hours), :budget)"
                    f" RETURNING {_COLS}"
                ),
                {
                    "g": game,
                    "s": seat,
                    "h": token_hash(secret),
                    "hours": hours,
                    "budget": turn_budget,
                },
            )
            return secret, _link(got.mappings().one())

    async def links(self, ctx: SessionContext, game: int) -> list[SeatLink]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_COLS} FROM app.rpg_seat_links WHERE game_id = :g"
                    " ORDER BY created_at DESC, id"
                ),
                {"g": game},
            )
            return [_link(r) for r in got.mappings()]

    async def revoke(self, ctx: SessionContext, link_id: str) -> tuple[SeatLink, bool] | None:
        """Revoke a link. None for no such link; otherwise the link and whether it was still
        in force (live or suspended), so a second revoke changes nothing."""
        lid = _uuid(link_id)
        if lid is None:
            return None
        async with scoped_session(self._maker, ctx) as session:
            row = (
                (
                    await session.execute(
                        text(
                            f"SELECT {_COLS} FROM app.rpg_seat_links WHERE id = CAST(:id AS uuid)"
                        ),
                        {"id": lid},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            changed = await session.execute(
                text(
                    "UPDATE app.rpg_seat_links SET status = 'revoked', updated_at = now()"
                    " WHERE id = CAST(:id AS uuid) AND status IN ('live', 'suspended')"
                ),
                {"id": lid},
            )
            return _link(row), bool(getattr(changed, "rowcount", 0))

    async def suspend(self, ctx: SessionContext, game: int, seat: str) -> list[str]:
        """The owner took the seat or handed it to a persona: its live link stops working."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_seat_links SET status = 'suspended', updated_at = now()"
                    " WHERE game_id = :g AND seat = :s AND status = 'live' RETURNING id"
                ),
                {"g": game, "s": seat},
            )
            return [str(r[0]) for r in got]

    async def claim(self, ctx: SessionContext, move_id: str) -> SeatMove | None:
        """The move, owner-side, only while its link is live, has a turn left for a `move`,
        and it is unconsumed. Its game and seat are the link's."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                (
                    await session.execute(
                        text(
                            "SELECT m.id, m.link_id, l.game_id, l.seat, m.kind, m.body"
                            " FROM app.rpg_seat_moves m"
                            " JOIN app.rpg_seat_links l ON l.id = m.link_id"
                            f" WHERE m.id = CAST(:id AS uuid) AND m.consumed_at IS NULL AND {_LIVE}"
                            " AND m.game_id = l.game_id AND m.seat = l.seat"
                            " AND (m.kind <> 'move' OR l.turns_used < l.turn_budget)"
                        ),
                        {"id": move_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return SeatMove(
            id=str(row["id"]),
            link_id=str(row["link_id"]),
            game_id=int(row["game_id"]),
            seat=str(row["seat"]),
            kind=str(row["kind"]),
            body=dict(row["body"]),
        )

    async def settle(
        self, ctx: SessionContext, move_id: str, outcome: str, *, counted: bool
    ) -> None:
        """Mark the move consumed, and count a turn against its link when it was one."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_seat_moves SET consumed_at = now(), outcome = :o"
                    " WHERE id = CAST(:id AS uuid) AND consumed_at IS NULL RETURNING link_id"
                ),
                {"id": move_id, "o": outcome},
            )
            link = got.scalar_one_or_none()
            if counted and link is not None:
                await session.execute(
                    text(
                        "UPDATE app.rpg_seat_links SET turns_used = turns_used + 1,"
                        " updated_at = now() WHERE id = :l"
                    ),
                    {"l": link},
                )

    async def sweep_stale(self, ctx: SessionContext, link_id: str) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "UPDATE app.rpg_seat_moves SET consumed_at = now(), outcome = 'stale'"
                    " WHERE link_id = CAST(:l AS uuid) AND consumed_at IS NULL"
                    " AND created_at < now() - make_interval(secs => :secs)"
                ),
                {"l": link_id, "secs": STALE_SECONDS},
            )

    # ---------- the guest's side: the only calls under the guest's context ----------

    async def resolve(self, token_sha256: str) -> SeatLink | None:
        """The guest's own link while it is live; None for any token that is not (unknown,
        expired, revoked, suspended or ended all look the same, so there is no oracle)."""
        async with scoped_session(self._maker, rpg_seat_context(token_sha256)) as session:
            row = (
                (
                    await session.execute(
                        text(f"SELECT {_COLS} FROM app.rpg_seat_links WHERE token_sha256 = :h"),
                        {"h": token_sha256},
                    )
                )
                .mappings()
                .first()
            )
        return None if row is None else _link(row)

    async def add_move(
        self, token_sha256: str, link: SeatLink, kind: str, body: dict[str, Any]
    ) -> str:
        """Append the guest's move. The policy checks the link, game and seat again: a link
        that died since `resolve` is `LinkDeadError`, a move already in flight
        `SeatBusyError`. No RETURNING: the guest may not read the moves table back."""
        move_id = str(uuid.uuid4())
        try:
            async with scoped_session(self._maker, rpg_seat_context(token_sha256)) as session:
                await session.execute(
                    text(
                        "INSERT INTO app.rpg_seat_moves (id, link_id, game_id, seat, kind, body)"
                        " VALUES (CAST(:id AS uuid), CAST(:l AS uuid), :g, :s, :k,"
                        " CAST(:b AS jsonb))"
                    ),
                    {
                        "id": move_id,
                        "l": link.id,
                        "g": link.game_id,
                        "s": link.seat,
                        "k": kind,
                        "b": json.dumps(body),
                    },
                )
        except IntegrityError:
            raise SeatBusyError("A move of yours is already being played.") from None
        except DBAPIError:
            raise LinkDeadError("The link is no longer live.") from None
        return move_id


# ---------- the guest's view, built owner-side ----------


def portrait_url(character_id: int, key: str | None) -> str | None:
    if not key:
        return None
    return f"/api/rpg-seat/portrait/{character_id}?v={key[:12]}"


def seated_characters(state: dict[str, Any]) -> list[int]:
    return [
        int(s["character_id"])
        for s in state.get("seats", [])
        if s.get("seat") in CREW_SEATS and s.get("kind") != "empty" and s.get("character_id")
    ]


def guest_view(
    row: GameRow,
    link: SeatLink,
    *,
    portraits: dict[int, str | None],
    after: int | None = None,
    transcript: bool = True,
) -> dict[str, Any]:
    """What a guest sees: the shared scene and transcript, its own seat's sheet, and of the
    other seats only who sits there. Built by naming what goes out, never by removing what
    must not, so a key added to the state later stays home until it is named here."""
    state = row.state
    pending = state.get("pending")
    mine = isinstance(pending, dict) and pending.get("seat") == link.seat
    table: list[dict[str, Any]] = []
    you: dict[str, Any] = {}
    for s in state.get("seats", []):
        if s.get("seat") not in CREW_SEATS or s.get("kind") == "empty":
            continue
        sheet = s.get("sheet") or {}
        cid = s.get("character_id")
        face = portraits.get(int(cid)) if cid else None
        table.append(
            {
                "seat": s["seat"],
                "kind": s.get("kind"),
                "name": sheet.get("name"),
                "playbook": sheet.get("playbook"),
                "portrait_url": face,
            }
        )
        if s["seat"] == link.seat:
            you = {
                "seat": s["seat"],
                "kind": s.get("kind"),
                "character_id": cid,
                "name": sheet.get("name"),
                "playbook": sheet.get("playbook"),
                "sheet": sheet,
                "portrait_url": face,
            }
    view: dict[str, Any] = {
        "game": {"id": row.id, "title": row.title, "status": row.status, "kind": row.kind},
        "seat": link.seat,
        "you": you,
        "table": table,
        "scene": state.get("scene"),
        "spotlight": state.get("spotlight"),
        "clocks": state.get("clocks", []),
        "ship": state.get("ship"),
        "queued": bool(state.get("queued")),
        "pending": pending if mine else None,
        "turns_left": link.turns_left,
    }
    if transcript:
        start = 0 if after is None else after + 1
        view["transcript"] = list((row.transcript or [])[start:])
        view["offset"] = start
    return view
