"""Seat share links (`docs/plans/SCIFI_RPG_PLAN.md` §3b, wave R5): the store and the guest's view.

The owner mints a link for one seat of one game; only the token's SHA-256 is kept
(`app.rpg_seat_links`, migration 0285). A guest holding the token runs under
`rpg_seat_context(hash)`, which can read its own live link and insert a move for that link's
game and seat, and nothing else. So the two guest-side calls here (`resolve`, `add_move`) are
the only ones that run under it; everything else, the game read the guest's view is built
from included, runs owner-side and is filtered here before it leaves.

A move is one append-only row. The route claims it owner-side (`claim` re-checks the link is
live, takes the game and seat from the link row, never from the request, and counts a `move`
against the budget in the same transaction), the runner applies it as it applies the owner's,
and `settle` marks it consumed, giving the turn back when the move was refused. Counting at the
claim means a move whose `settle` never runs (the guest hung up mid-request, the box
restarted) has still spent its turn.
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
from jbrain.rpg.personas import table_label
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


class OutOfTurnsError(RuntimeError):
    """A live link with no turns left asked for a `move` (the routes' 429)."""


class MoveGoneError(RuntimeError):
    """The move was swept as stale before it could be claimed (the routes' 409)."""


# Postgres' insufficient_privilege: what a row-level-security WITH CHECK refusal raises.
_RLS_REFUSED: Final = "42501"


def _sqlstate(exc: DBAPIError) -> str | None:
    orig = exc.orig
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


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

    def playable(self, now: datetime) -> bool:
        """Whether the guest may act through it. A guest can still read an `ended` link for a
        while (migration 0285), to see how the game ended, but never act through one."""
        return self.status == "live" and self.expires_at > now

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

    async def claim(self, ctx: SessionContext, move_id: str) -> SeatMove:
        """The move, owner-side, and for a `move` its turn counted, in one transaction that
        holds the link's row, so two claims cannot both spend its last turn. Its game and seat
        are the link's. `LinkDeadError` when the link is not live (or the move does not match
        it), `OutOfTurnsError` for a `move` with no turn left, `MoveGoneError` when the move
        was already swept."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                (
                    await session.execute(
                        text(
                            "SELECT m.id, m.link_id, l.game_id, l.seat, m.kind, m.body,"
                            " m.consumed_at, m.game_id AS move_game, m.seat AS move_seat,"
                            " l.turns_used, l.turn_budget,"
                            f" ({_LIVE}) AS live"
                            " FROM app.rpg_seat_moves m"
                            " JOIN app.rpg_seat_links l ON l.id = m.link_id"
                            " WHERE m.id = CAST(:id AS uuid) FOR UPDATE OF l"
                        ),
                        {"id": move_id},
                    )
                )
                .mappings()
                .first()
            )
            if (
                row is None
                or not row["live"]
                or row["move_game"] != row["game_id"]
                or row["move_seat"] != row["seat"]
            ):
                raise LinkDeadError("The link is no longer live.")
            if row["consumed_at"] is not None:
                raise MoveGoneError("That move took too long to reach the table; send it again.")
            if row["kind"] == "move":
                if row["turns_used"] >= row["turn_budget"]:
                    raise OutOfTurnsError("This seat has used all its turns.")
                await session.execute(
                    text(
                        "UPDATE app.rpg_seat_links SET turns_used = turns_used + 1,"
                        " updated_at = now() WHERE id = :l"
                    ),
                    {"l": row["link_id"]},
                )
        return SeatMove(
            id=str(row["id"]),
            link_id=str(row["link_id"]),
            game_id=int(row["game_id"]),
            seat=str(row["seat"]),
            kind=str(row["kind"]),
            body=dict(row["body"]),
        )

    async def settle(
        self, ctx: SessionContext, move_id: str, outcome: str, *, refund: bool
    ) -> None:
        """Mark the move consumed. With `refund`, a refused `move` gives back the turn its
        claim counted; a move already settled or swept gives nothing back twice."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_seat_moves SET consumed_at = now(), outcome = :o"
                    " WHERE id = CAST(:id AS uuid) AND consumed_at IS NULL"
                    " RETURNING link_id, kind"
                ),
                {"id": move_id, "o": outcome},
            )
            row = got.mappings().first()
            if refund and row is not None and row["kind"] == "move":
                await session.execute(
                    text(
                        "UPDATE app.rpg_seat_links SET turns_used = GREATEST(turns_used - 1, 0),"
                        " updated_at = now() WHERE id = :l AND status = 'live'"
                    ),
                    {"l": row["link_id"]},
                )

    async def link_is_current(
        self, ctx: SessionContext, game: int, seat: str, link_id: str
    ) -> bool:
        """Whether `link_id` is the seat's live link right now: checked by the runner under
        the game's lock, so a move claimed just before a revoke or a re-mint cannot land after
        it."""
        lid = _uuid(link_id)
        if lid is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT 1 FROM app.rpg_seat_links l WHERE l.id = CAST(:id AS uuid)"
                    f" AND l.game_id = :g AND l.seat = :s AND {_LIVE}"
                ),
                {"id": lid, "g": game, "s": seat},
            )
            return got.first() is not None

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
        """The guest's own link while it is live, or `ended` for a day after its game ended
        (so the guest can read the ending); None for any other token (unknown, expired,
        revoked, suspended or long ended all look the same, so there is no oracle)."""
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
        `SeatBusyError`, a `move` from a live link with no turns left `OutOfTurnsError`.
        Any other database failure is the box's, not the link's, and propagates, so a guest
        page is never told its link died (and drops its token) over a hiccup. No RETURNING:
        the guest may not read the moves table back."""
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
        except DBAPIError as exc:
            if _sqlstate(exc) != _RLS_REFUSED:
                raise
            # The policy refused it: say why from the link as it stands now. A live link with
            # turns left means the move named another link, game or seat than its own, which
            # is the same refusal as a dead link.
            now = await self.resolve(token_sha256)
            if now is not None and now.status == "live" and kind == "move" and not now.turns_left:
                raise OutOfTurnsError("This seat has used all its turns.") from None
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


def guest_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """A transcript entry as a guest may read it. A model's thinking is the owner's alone: the
    GM's carries the book and its secrets, so a guest gets only that someone thought."""
    if entry.get("t") == "thought":
        return {"t": "thought", "seat": entry.get("seat"), "at": entry.get("at")}
    return entry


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
    gm = next((s for s in state.get("seats", []) if s.get("seat") == "gm"), None)
    if gm is not None:
        # Only the GM's table name: its persona id and voice are the owner's setup.
        table.append(
            {
                "seat": "gm",
                "kind": "persona",
                "name": table_label(gm.get("persona")),
                "playbook": None,
                "portrait_url": None,
            }
        )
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
    if state.get("ruleset") == "traveller":
        view["ruleset"] = "traveller"
        view["combat"] = _guest_fight(state.get("combat"))
    if transcript:
        start = 0 if after is None else after + 1
        view["transcript"] = [guest_entry(e) for e in (row.transcript or [])[start:]]
        view["offset"] = start
    return view


def _guest_fight(fight: Any) -> dict[str, Any] | None:
    """The fight as the table sees it: the order, and each NPC's name and how hurt it is. Its
    weapon and the fight's `why` are the referee's notes and stay home; its armour and attack DM
    are not secret in play, since each attack and damage roll in the transcript shows them."""
    if not isinstance(fight, dict):
        return None
    return {
        "round": fight.get("round"),
        "order": [
            {k: c.get(k) for k in ("id", "name", "initiative", "dex")}
            for c in fight.get("order") or []
        ],
        "npcs": [
            {k: n.get(k) for k in ("id", "name", "chars", "out", "dead")}
            for n in fight.get("npcs") or []
        ],
    }
