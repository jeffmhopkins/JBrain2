"""A character's save points (migration 0293, owner 2026-12-12): what a save point shows, how
it differs from the character now, and which moments in a game take one.

The store copies the whole row, so a save point keeps every field a sheet will ever grow; this
module only reads them back as a short summary for a list and a diff for "what would change".

The game takes one before and after each game, and in play at the end of a study period, after
a treatment heals someone, and when a shopping trip closes; between games, one before each visit
to the outfitting shop. Mid-game the roster's sheet is the one the game took at its start, so
those are taken from the seat's live sheet. A moment that
changed nothing since the last save point takes none, so a day of resting doesn't fill the list.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

import structlog

from jbrain.db.session import SessionContext
from jbrain.rpg.engine import RuleError
from jbrain.rpg.store import SNAPSHOT_LABEL_MAX, SnapshotRow, SqlRpg
from jbrain.rpg.traveller.play import body_of, condition, skill_list, skills_of

log = structlog.get_logger(__name__)

KIND_WORDS: Final[dict[str, str]] = {
    "manual": "Saved by you",
    "game_start": "Before a game",
    "game_end": "After a game",
    "training": "Training",
    "healing": "Healing",
    "shop": "Shopping",
    "revert": "Before a revert",
}
_DIFF_ITEMS_MAX: Final = 6
# One outfitting visit between games is many buys and sells: the save point before the first
# covers the visit, and a later one opens another.
OUTFIT_VISIT: Final = timedelta(hours=2)


def summary(sheet: Mapping[str, Any]) -> dict[str, Any]:
    """The handful of things a save point is told apart by. A sheet too broken to read (an old
    or part-made one) still has a name."""
    out: dict[str, Any] = {"name": str(sheet.get("name") or "")}
    path = sheet.get("lifepath")
    if not isinstance(path, Mapping):
        return out
    out["age"] = path.get("age")
    credits = path.get("credits")
    out["credits"] = credits if isinstance(credits, int) and not isinstance(credits, bool) else 0
    out["items"] = [str(i) for i in path.get("items") or [] if isinstance(i, str)]
    try:
        body = body_of(sheet) if path.get("chars") else None
    except (RuleError, KeyError, TypeError, ValueError, AttributeError):
        body = None
    if body is not None:
        out["upp"] = body.upp()
        out["condition"] = condition(
            body,
            dead=bool(sheet.get("dead")) or path.get("step") == "dead",
            awake=bool(sheet.get("awake")),
        )
    try:
        out["skills"] = {name: level for name, level in skill_list(skills_of(sheet))}
    except (RuleError, KeyError, TypeError, ValueError, AttributeError):
        out["skills"] = {}
    training = path.get("training")
    if isinstance(training, Mapping) and training.get("skill"):
        out["training"] = str(training["skill"])
    return out


def _some(names: Iterable[str]) -> str:
    listed = list(names)
    shown = ", ".join(listed[:_DIFF_ITEMS_MAX])
    more = len(listed) - _DIFF_ITEMS_MAX
    return shown + (f" and {more} more" if more > 0 else "")


def _counts(items: Iterable[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


def changes(
    then: Mapping[str, Any],
    now: Mapping[str, Any],
    *,
    logs_then: Mapping[str, list[Any]] | None = None,
    logs_now: Mapping[str, list[Any]] | None = None,
) -> list[str]:
    """What going back to `then` would change about the character `now`, in words."""
    out: list[str] = []
    if then.get("name") != now.get("name"):
        out.append(f"Name: {now.get('name')} → {then.get('name')}")
    for key, label in (("upp", "UPP"), ("condition", "Condition"), ("age", "Age")):
        if then.get(key) != now.get(key) and then.get(key) is not None:
            out.append(f"{label}: {now.get(key)} → {then.get(key)}")
    if then.get("credits") != now.get("credits") and "credits" in then:
        out.append(f"Credits: Cr{now.get('credits') or 0:,} → Cr{then.get('credits') or 0:,}")
    s_then, s_now = then.get("skills") or {}, now.get("skills") or {}
    moved = [
        f"{k} {s_now.get(k, '–')} → {s_then.get(k, '–')}"
        for k in sorted(set(s_then) | set(s_now))
        if s_then.get(k) != s_now.get(k)
    ]
    if moved:
        out.append("Skills: " + _some(moved))
    i_then, i_now = _counts(then.get("items") or []), _counts(now.get("items") or [])
    back = [k for k in sorted(i_then) for _ in range(i_then[k] - i_now.get(k, 0))]
    gone = [k for k in sorted(i_now) for _ in range(i_now[k] - i_then.get(k, 0))]
    if back:
        out.append("Gear back: " + _some(back))
    if gone:
        out.append("Gear lost: " + _some(gone))
    if then.get("training") != now.get("training"):
        out.append(
            f"Studying: {now.get('training') or 'nothing'} → {then.get('training') or 'nothing'}"
        )
    if logs_then is not None and logs_now is not None:
        for campaign in sorted(set(logs_then) & set(logs_now)):
            diff = len(logs_now[campaign]) - len(logs_then[campaign])
            if diff > 0:
                out.append(f"Campaign log: the newest {diff} line{'s' if diff != 1 else ''} go")
            elif logs_now[campaign] != logs_then[campaign]:
                out.append("Campaign log: put back as it was")
    return out


def _same(snap: SnapshotRow | None, sheet: Mapping[str, Any]) -> bool:
    return snap is not None and snap.sheet == sheet


async def take(
    store: SqlRpg,
    ctx: SessionContext,
    character: int,
    *,
    kind: str,
    label: str,
    sheet: dict[str, Any] | None = None,
    campaign_id: int | None = None,
    game_id: int | None = None,
    skip_unchanged: bool = True,
) -> int | None:
    """The game's own save point. Never raises: a save point is a convenience, and a failure
    to take one must not stop a game or lose its write-back."""
    try:
        latest = await store.latest_snapshot(ctx, character)
        if (
            kind == "game_end"
            and latest is not None
            and latest.kind == kind
            and latest.game_id == game_id
        ):
            # A write-back redone after a crash: this game's "After" is already taken.
            return None
        if skip_unchanged:
            if sheet is not None and _same(latest, sheet):
                return None
            if sheet is None:
                row = await store.character(ctx, character)
                if row is None or _same(latest, row.sheet):
                    return None
        return await store.add_snapshot(
            ctx,
            character,
            kind=kind,
            label=label,
            sheet=sheet,
            campaign_id=campaign_id,
            game_id=game_id,
        )
    except Exception:  # noqa: BLE001 — see the docstring
        log.warning("rpg.snapshot_failed", character=character, kind=kind, exc_info=True)
        return None


# Heals that mark a moment: a treatment or a day of rest. A stun wearing off or coming round
# happens every few rounds of a fight, and would push the game's own save points out.
_HEALS: Final = frozenset({"first aid", "surgery", "medical care", "rest"})


async def before_outfitting(
    store: SqlRpg, ctx: SessionContext, character: int, *, now: datetime
) -> int | None:
    """The save point before a gear change between games, once per visit to the shop."""
    try:
        latest = await store.latest_snapshot(ctx, character)
    except Exception:  # noqa: BLE001 — as `take`: never stop the change for a save point
        log.warning("rpg.snapshot_failed", character=character, kind="shop", exc_info=True)
        return None
    if (
        latest is not None
        and latest.kind == "shop"
        and latest.game_id is None
        and now - latest.created_at < OUTFIT_VISIT
    ):
        return None
    # Taken even when the sheet matches the last save point (a game's "After"): skipped, the
    # visit would open on the next change, after this one had already landed.
    return await take(
        store, ctx, character, kind="shop", label="Before outfitting", skip_unchanged=False
    )


def moments(
    entries: Iterable[Mapping[str, Any]], seats: Iterable[Mapping[str, Any]]
) -> list[tuple[str, str, int, dict[str, Any]]]:
    """The save points a stretch of new transcript calls for: `(kind, label, character_id,
    seat sheet)`, from the seats as they stand after it. One per character: every moment in
    the stretch saves the same sheet, so they share one save point named for them all."""
    by_seat = {
        str(s.get("seat")): s
        for s in seats
        if isinstance(s.get("character_id"), int) and isinstance(s.get("sheet"), dict)
    }
    found: dict[int, tuple[str, list[str], dict[str, Any]]] = {}

    def add(kind: str, label: str, seat: Mapping[str, Any]) -> None:
        cid = int(seat["character_id"])
        was = found.setdefault(cid, (kind, [], seat["sheet"]))
        if label not in was[1]:
            was[1].append(label)

    for e in entries:
        if e.get("t") != "change":
            continue
        kind, detail = e.get("kind"), e.get("detail")
        if not isinstance(detail, Mapping):
            continue
        seat = by_seat.get(str(e.get("seat")))
        if kind == "training" and "period" in detail and seat is not None:
            skill = str(detail.get("skill") or "a skill")
            if detail.get("raised"):
                label = f"Trained {skill} to level {detail.get('level', 0)}"
            else:
                won = "passed" if detail.get("period") == "won" else "failed"
                label = f"Study period {won}: {skill}"
            add("training", label, seat)
        elif (
            kind == "heal"
            and detail.get("healed")
            and detail.get("method") in _HEALS
            and seat is not None
        ):
            add("healing", f"Healed by {detail['method']}", seat)
        elif kind == "shop" and detail.get("open") is False:
            # The shopping trip's close (the outfitting shop's `shop` change).
            place = str(detail.get("place") or "").strip()
            for s in by_seat.values():
                add("shop", f"After shopping at {place}" if place else "After shopping", s)
    return [
        (kind, "; ".join(labels)[:SNAPSHOT_LABEL_MAX], cid, sheet)
        for cid, (kind, labels, sheet) in found.items()
    ]
