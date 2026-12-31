"""The RPG's store (migrations 0281-0282 and 0286): the character roster, campaigns, games and
GM notes, each character, campaign and game on a `ruleset` (`setting.RULESETS`).

Characters are the owner's and outlive any game (plan §3a); a campaign enrolls them and a game
borrows them. A game's state and shared transcript are rewritten as it runs and are never
pruned: deleting a game, a campaign or a character is the owner's act. The engine's objects
are stored as the dicts their `to_dict` writes. Owner-only, like every other owner record.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.rpg.setting import DEFAULT_RULESET, RULESETS
from jbrain.rpg.tuning import KEY as TUNING_KEY
from jbrain.rpg.tuning import Tuning
from jbrain.rpg.tuning import parse as parse_tuning
from jbrain.rpg.voice import KEY as VOICES_KEY
from jbrain.rpg.voice import Voices
from jbrain.rpg.voice import parse as parse_voices

GAME_KINDS: Final = ("starter", "mid", "end", "one_off")
GAME_STATUSES: Final = ("setup", "playing", "waiting", "paused", "done")
STAGES: Final = ("early", "mid", "end")
# `roll_log` is the audit of the engine-RNG rolls persona seats make (migration 0282).
NOTE_KINDS: Final = ("note", "npc", "thread", "roll_log", "aside", "fact", "adventure")
VISIBILITIES: Final = ("gm", "table")
LIST_MAX: Final = 200
# A character's campaign log: each line short, the oldest dropped past the cap, so the log an
# AI seat reads every turn stays a page, not a novel.
CHAR_LOG_ENTRY_MAX: Final = 500
CHAR_LOG_MAX: Final = 200
# Which kinds of game a campaign may start in each stage (owner, 2026-12-08): one-offs fit
# anywhere in the mid and end stages, never in the early one.
KINDS_BY_STAGE: Final[dict[str, tuple[str, ...]]] = {
    "early": ("starter",),
    "mid": ("mid", "one_off"),
    "end": ("end", "one_off"),
}


class StoreError(ValueError):
    """A write the game's rules for campaigns refuse."""


class SeatedError(StoreError):
    """A character a game that is not done still seats: the game holds its sheet."""


class CampaignBusyError(StoreError):
    """A campaign with a game still in play."""


class MissingCampaignError(StoreError):
    """The campaign is gone: never there, or deleted while a game was being made in it."""


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {_clean(str(k)): _clean(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_clean(v) for v in value]
    return value


# `rpg_campaigns.npc_voices` also marks each NPC whose voice the owner picked, under this
# prefix, so the marks travel with the map; a roster key is a name slug and never has a colon.
NPC_PICKED: Final = "picked:"


def _npc_map(raw: Any) -> dict[str, str]:
    return {str(k): str(v) for k, v in (raw or {}).items() if not str(k).startswith(NPC_PICKED)}


def _dump(value: Any) -> str:
    # A model writes some of this (stories, transcripts), and jsonb takes neither a NUL nor a
    # lone surrogate.
    raw = json.dumps(_clean(value), ensure_ascii=False, default=str, allow_nan=False)
    return raw.encode("utf-8", "replace").decode("utf-8")


def log_entry(text_: str, *, by: str, game: int | None = None) -> dict[str, Any]:
    """One line of a character's campaign log, stamped now; text cut to CHAR_LOG_ENTRY_MAX."""
    entry: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "by": by,
        "text": text_.strip()[:CHAR_LOG_ENTRY_MAX],
    }
    if game is not None:
        entry["game"] = game
    return entry


@dataclass(frozen=True)
class CharacterRow:
    id: int
    name: str
    sheet: dict[str, Any]
    story: dict[str, Any]
    portrait_key: str | None
    updated_at: datetime
    ruleset: str = DEFAULT_RULESET


@dataclass(frozen=True)
class SnapshotRow:
    """A character's save point: the roster row and its campaign logs at a moment."""

    id: int
    character_id: int
    kind: str
    label: str
    pinned: bool
    campaign_id: int | None
    game_id: int | None
    name: str
    sheet: dict[str, Any]
    story: dict[str, Any]
    portrait_key: str | None
    logs: dict[str, list[dict[str, Any]]]
    created_at: datetime


@dataclass(frozen=True)
class CampaignRow:
    id: int
    setting: str
    title: str
    stage: str
    state: dict[str, Any]
    character_ids: tuple[int, ...]
    ruleset: str = DEFAULT_RULESET


@dataclass(frozen=True)
class GameRow:
    id: int
    campaign_id: int
    kind: str
    title: str
    status: str
    sessions: int
    state: dict[str, Any]
    updated_at: datetime
    transcript: list[dict[str, Any]] | None = None
    ruleset: str = DEFAULT_RULESET
    # Whether the box paints scenes for this game (migration 0300).
    pictures: bool = True


@dataclass(frozen=True)
class PictureRow:
    """One scene picture a game asked for (migration 0300), shown under transcript line `at`."""

    id: int
    game_id: int
    at: int
    source: str
    status: str
    prompt: str
    image_key: str | None
    reason: str | None
    created_at: datetime


@dataclass(frozen=True)
class NoteRow:
    id: int
    campaign_id: int
    game_id: int | None
    kind: str
    visibility: str
    body: dict[str, Any]


def _character(r: Any) -> CharacterRow:
    return CharacterRow(
        r["id"],
        r["name"],
        r["sheet"],
        r["story"],
        r["portrait_key"],
        r["updated_at"],
        r["ruleset"],
    )


def _game(r: Any, *, transcript: bool = False) -> GameRow:
    return GameRow(
        r["id"],
        r["campaign_id"],
        r["kind"],
        r["title"],
        r["status"],
        r["sessions"],
        r["state"],
        r["updated_at"],
        r["transcript"] if transcript else None,
        r["ruleset"],
        r["pictures"],
    )


_CHAR_COLS = "id, name, sheet, story, portrait_key, updated_at, ruleset"
_SNAP_COLS = (
    "id, character_id, kind, label, pinned, campaign_id, game_id, name, sheet, story,"
    " portrait_key, logs, created_at"
)
SNAPSHOT_KINDS: Final = (
    "manual",
    "game_start",
    "game_end",
    "training",
    "healing",
    "shop",
    "revert",
)
SNAPSHOT_LABEL_MAX: Final = 200


# A game holds its seats' sheets until its write-back lands, not only until it is `done`: the
# game is saved done first and the write-back may be redone later, writing its sheets over
# anything put back meanwhile. A game marked written back by the campaign hook let go before
# `sheets_written` was kept.
def _holds(g: str = "") -> str:
    return (
        f"({g}status <> 'done' OR NOT (COALESCE({g}state->'table'->>'sheets_written', '') ="
        f" 'true' OR COALESCE({g}state->'table'->>'written_back', '') = 'true'))"
    )


# A Traveller's pending dice never go into a save point: put back, the same hidden boards
# would come back to be picked again with the faces already seen (`creation.py`).
_NO_ROLL = "CASE WHEN {s} ? 'roll' THEN jsonb_set({s}, '{{roll}}', 'null') ELSE {s} END"
# The game's own save points are many (every game, study period and treatment), so only the
# newest are kept; the owner's are kept until deleted, up to their own cap.
SNAPSHOT_AUTO_KEEP: Final = 60
SNAPSHOT_PINNED_MAX: Final = 100


def _snapshot(r: Any) -> SnapshotRow:
    return SnapshotRow(
        r["id"],
        r["character_id"],
        r["kind"],
        r["label"],
        r["pinned"],
        r["campaign_id"],
        r["game_id"],
        r["name"],
        r["sheet"],
        r["story"],
        r["portrait_key"],
        dict(r["logs"] or {}),
        r["created_at"],
    )


_GAME_COLS = "id, campaign_id, kind, title, status, sessions, state, updated_at, ruleset, pictures"


_PICTURE_COLS = "id, game_id, at, source, status, prompt, image_key, reason, created_at"
PICTURE_SOURCES: Final = ("scene", "moment", "asked")
# A game's pictures as one list: a long campaign session paints a few dozen at most.
PICTURES_MAX: Final = 500
# A scene's own pictures read to pick one to paint against: past its first few, all taken
# back is the only way none is usable.
SCENE_PICTURES_MAX: Final = 50
# A picture's prompt as kept: past it, a reference prompt's plain tail is only more words.
PICTURE_PROMPT_MAX: Final = 2000


@dataclass(frozen=True)
class ArtRow:
    """One picture a setting pack's art block asks for (migration 0311): a mood or a place."""

    pack: str
    kind: str
    piece: str
    prompt: str
    status: str
    image_key: str | None
    reason: str | None


ART_PROMPT_MAX: Final = 4000


def _picture(r: Any) -> PictureRow:
    return PictureRow(
        r["id"],
        r["game_id"],
        r["at"],
        r["source"],
        r["status"],
        r["prompt"],
        r["image_key"],
        r["reason"],
        r["created_at"],
    )


def _name(sheet: dict[str, Any]) -> str:
    name = str(sheet.get("name") or "").strip()
    if not name:
        raise StoreError("A character's sheet needs a name.")
    return _clean(name)


def _ruleset(ruleset: str) -> str:
    if ruleset not in RULESETS:
        raise StoreError(f"A ruleset is one of {', '.join(RULESETS)}.")
    return ruleset


class SqlRpg:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    # ---------- live tuning (rpg/tuning.py) ----------

    async def tuning(self, ctx: SessionContext) -> Tuning:
        async with scoped_session(self._maker, ctx) as session:
            raw = (
                await session.execute(
                    text("SELECT value::text FROM app.settings WHERE key = :key"),
                    {"key": TUNING_KEY},
                )
            ).scalar_one_or_none()
        return parse_tuning(json.loads(raw) if raw is not None else None)

    async def set_tuning(self, ctx: SessionContext, tuning: Tuning) -> None:
        """Writes the whole row. A reset writes an empty one rather than deleting it, as the
        app role holds no DELETE on `app.settings` (its credential rows must not be droppable)."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.settings (key, value) VALUES (:key, CAST(:value AS jsonb))"
                    " ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated_at = now()"
                ),
                {"key": TUNING_KEY, "value": _dump(tuning.to_dict())},
            )

    # ---------- voices (rpg/voice.py) ----------

    async def voices(self, ctx: SessionContext) -> Voices:
        async with scoped_session(self._maker, ctx) as session:
            raw = (
                await session.execute(
                    text("SELECT value::text FROM app.settings WHERE key = :key"),
                    {"key": VOICES_KEY},
                )
            ).scalar_one_or_none()
        return parse_voices(json.loads(raw) if raw is not None else None)

    async def set_voices(self, ctx: SessionContext, voices: Voices) -> None:
        await self.update_voices(ctx, lambda _: voices)

    async def update_voices(
        self, ctx: SessionContext, change: Callable[[Voices], Voices]
    ) -> Voices:
        """Reads, changes and writes the row in one transaction holding it, so two saves of
        different parts (Vesper's pitch, a character's voice) never drop each other's."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.settings (key, value) VALUES (:key, '{}'::jsonb)"
                    " ON CONFLICT (key) DO NOTHING"
                ),
                {"key": VOICES_KEY},
            )
            raw = (
                await session.execute(
                    text("SELECT value::text FROM app.settings WHERE key = :key FOR UPDATE"),
                    {"key": VOICES_KEY},
                )
            ).scalar_one_or_none()
            changed = change(parse_voices(json.loads(raw) if raw is not None else None))
            await session.execute(
                text(
                    "UPDATE app.settings SET value = CAST(:value AS jsonb), updated_at = now()"
                    " WHERE key = :key"
                ),
                {"key": VOICES_KEY, "value": _dump(changed.to_dict())},
            )
        return changed

    # ---------- the roster ----------

    async def add_character(
        self,
        ctx: SessionContext,
        *,
        sheet: dict[str, Any],
        story: dict[str, Any],
        ruleset: str = DEFAULT_RULESET,
    ) -> int:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "INSERT INTO app.rpg_characters (name, sheet, story, ruleset) VALUES"
                    " (:name, CAST(:sheet AS jsonb), CAST(:story AS jsonb), :ruleset) RETURNING id"
                ),
                {
                    "name": _name(sheet),
                    "sheet": _dump(sheet),
                    "story": _dump(story),
                    "ruleset": _ruleset(ruleset),
                },
            )
            return int(got.scalar_one())

    async def save_character(
        self,
        ctx: SessionContext,
        number: int,
        *,
        sheet: dict[str, Any] | None = None,
        story: dict[str, Any] | None = None,
        portrait_key: str | None = None,
        seen: datetime | None = None,
    ) -> bool:
        """False if no row changed: none with that id, or (given `seen`, the `updated_at` the
        caller read) one another request has written since, so a read-change-write that raced
        another is refused rather than overwriting it."""
        guard = " AND updated_at = :seen" if seen is not None else ""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_characters SET"
                    " sheet = COALESCE(CAST(:sheet AS jsonb), sheet),"
                    " name = COALESCE(:name, name),"
                    " story = COALESCE(CAST(:story AS jsonb), story),"
                    " portrait_key = COALESCE(:portrait, portrait_key), updated_at = now()"
                    " WHERE id = :id" + guard
                ),
                {
                    "id": number,
                    "seen": seen,
                    "sheet": None if sheet is None else _dump(sheet),
                    "name": None if sheet is None else _name(sheet),
                    "story": None if story is None else _dump(story),
                    "portrait": portrait_key,
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def character(self, ctx: SessionContext, number: int) -> CharacterRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_CHAR_COLS} FROM app.rpg_characters WHERE id = :id"),
                {"id": number},
            )
            row = got.mappings().first()
            return None if row is None else _character(row)

    async def characters(self, ctx: SessionContext) -> list[CharacterRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_CHAR_COLS} FROM app.rpg_characters ORDER BY name, id LIMIT :limit"),
                {"limit": LIST_MAX},
            )
            return [_character(r) for r in got.mappings()]

    async def character_seated(self, ctx: SessionContext, number: int) -> bool:
        """Whether a game holds this character (`_holds`): its sheet is the game's until the
        game ends and writes it back, so an edit now would be lost or fight it."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT EXISTS (SELECT 1 FROM app.rpg_games WHERE {_holds()}"
                    " AND state->'seats' @> jsonb_build_array("
                    "jsonb_build_object('character_id', CAST(:id AS bigint))))"
                ),
                {"id": number},
            )
            return bool(got.scalar_one())

    async def seated_sheet(
        self, ctx: SessionContext, number: int
    ) -> tuple[int, dict[str, Any]] | None:
        """The game that is not done seating this character, and the seat's sheet as last
        saved: while a game holds them the roster's sheet is the one it took at the start."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT g.id, seat->'sheet' AS sheet FROM app.rpg_games g,"
                    " jsonb_array_elements(CASE WHEN jsonb_typeof(g.state->'seats') = 'array'"
                    " THEN g.state->'seats' ELSE '[]'::jsonb END) AS seat"
                    f" WHERE {_holds('g.')}"
                    " AND seat->'character_id' = to_jsonb(CAST(:id AS bigint))"
                    " AND jsonb_typeof(seat->'sheet') = 'object'"
                    " ORDER BY g.id DESC LIMIT 1"
                ),
                {"id": number},
            )
            row = got.first()
        return None if row is None else (int(row[0]), dict(row[1]))

    async def portrait_in_use(self, ctx: SessionContext, key: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                # A save point may bring the picture back, so it holds the file too.
                text(
                    "SELECT EXISTS (SELECT 1 FROM app.rpg_characters WHERE portrait_key = :k)"
                    " OR EXISTS (SELECT 1 FROM app.rpg_character_snapshots"
                    " WHERE portrait_key = :k)"
                ),
                {"k": key},
            )
            return bool(got.scalar_one())

    async def delete_character(self, ctx: SessionContext, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("DELETE FROM app.rpg_characters WHERE id = :id"), {"id": number}
            )
            return bool(getattr(got, "rowcount", 0))

    # ---------- save points ----------

    async def add_snapshot(
        self,
        ctx: SessionContext,
        character: int,
        *,
        kind: str,
        label: str,
        sheet: dict[str, Any] | None = None,
        campaign_id: int | None = None,
        game_id: int | None = None,
    ) -> int | None:
        """Save the character as it stands now, or with `sheet` (a seat's, while a game holds
        it) in place of the roster's. None if there is no such character. The oldest
        automatic save points past SNAPSHOT_AUTO_KEEP go in the same transaction."""
        if kind not in SNAPSHOT_KINDS:
            raise StoreError(f"A save point is one of {', '.join(SNAPSHOT_KINDS)}.")
        pinned = kind == "manual"
        async with scoped_session(self._maker, ctx) as session:
            if pinned:
                held = await session.execute(
                    text(
                        "SELECT count(*) FROM app.rpg_character_snapshots"
                        " WHERE character_id = :ch AND pinned"
                    ),
                    {"ch": character},
                )
                if int(held.scalar_one()) >= SNAPSHOT_PINNED_MAX:
                    raise StoreError(
                        f"A character keeps {SNAPSHOT_PINNED_MAX} save points of your own;"
                        " delete one first."
                    )
            number = await self._insert_snapshot(
                session,
                character,
                kind=kind,
                label=label,
                pinned=pinned,
                sheet=sheet,
                campaign_id=campaign_id,
                game_id=game_id,
            )
            if number is not None:
                await self._prune_snapshots(session, character)
            return number

    async def _insert_snapshot(
        self,
        session: AsyncSession,
        character: int,
        *,
        kind: str,
        label: str,
        pinned: bool,
        sheet: dict[str, Any] | None,
        campaign_id: int | None,
        game_id: int | None,
    ) -> int | None:
        got = await session.execute(
            text(
                "INSERT INTO app.rpg_character_snapshots (character_id, kind, label, pinned,"
                " campaign_id, game_id, name, sheet, story, portrait_key, logs)"
                " SELECT c.id, :kind, :label, :pinned, :camp, :game, c.name,"
                f" {_NO_ROLL.format(s='COALESCE(CAST(:sheet AS jsonb), c.sheet)')},"
                " c.story, c.portrait_key,"
                " COALESCE((SELECT jsonb_object_agg(cc.campaign_id::text, cc.log)"
                " FROM app.rpg_campaign_characters cc WHERE cc.character_id = c.id),"
                " '{}'::jsonb)"
                " FROM app.rpg_characters c WHERE c.id = :ch RETURNING id"
            ),
            {
                "ch": character,
                "kind": kind,
                "label": _clean(" ".join(label.split()))[:SNAPSHOT_LABEL_MAX],
                "pinned": pinned,
                "camp": campaign_id,
                "game": game_id,
                "sheet": None if sheet is None else _dump(sheet),
            },
        )
        found = got.scalar_one_or_none()
        return None if found is None else int(found)

    async def _prune_snapshots(self, session: AsyncSession, character: int) -> None:
        await session.execute(
            text(
                "DELETE FROM app.rpg_character_snapshots WHERE id IN ("
                " SELECT id FROM app.rpg_character_snapshots"
                " WHERE character_id = :ch AND NOT pinned ORDER BY id DESC OFFSET :keep)"
            ),
            {"ch": character, "keep": SNAPSHOT_AUTO_KEEP},
        )

    async def snapshots(self, ctx: SessionContext, character: int) -> list[SnapshotRow]:
        """Newest first."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_SNAP_COLS} FROM app.rpg_character_snapshots"
                    " WHERE character_id = :ch ORDER BY id DESC LIMIT :limit"
                ),
                {"ch": character, "limit": SNAPSHOT_AUTO_KEEP + SNAPSHOT_PINNED_MAX},
            )
            return [_snapshot(r) for r in got.mappings()]

    async def snapshot(
        self, ctx: SessionContext, character: int, number: int
    ) -> SnapshotRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_SNAP_COLS} FROM app.rpg_character_snapshots"
                    " WHERE id = :id AND character_id = :ch"
                ),
                {"id": number, "ch": character},
            )
            row = got.mappings().first()
            return None if row is None else _snapshot(row)

    async def latest_snapshot(self, ctx: SessionContext, character: int) -> SnapshotRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_SNAP_COLS} FROM app.rpg_character_snapshots"
                    " WHERE character_id = :ch ORDER BY id DESC LIMIT 1"
                ),
                {"ch": character},
            )
            row = got.mappings().first()
            return None if row is None else _snapshot(row)

    async def delete_snapshot(self, ctx: SessionContext, character: int, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "DELETE FROM app.rpg_character_snapshots WHERE id = :id AND character_id = :ch"
                ),
                {"id": number, "ch": character},
            )
            return bool(getattr(got, "rowcount", 0))

    async def revert_character(
        self, ctx: SessionContext, character: int, number: int, *, label: str
    ) -> int | None:
        """Put the character back as save point `number` left them: sheet, story, portrait
        and the log of each campaign they are still in. One transaction: the state replaced
        is saved first (a `revert` save point, whose id is returned) so the revert can itself
        be undone. None if the character or save point is gone; `SeatedError` while a game
        holds them (`_holds`). The row lock keeps two reverts or a revert and an edit apart; a
        game being made at this very moment is not held off by it."""
        async with scoped_session(self._maker, ctx) as session:
            locked = await session.execute(
                text("SELECT 1 FROM app.rpg_characters WHERE id = :ch FOR UPDATE"),
                {"ch": character},
            )
            if locked.first() is None:
                return None
            got = await session.execute(
                text(
                    f"SELECT {_SNAP_COLS} FROM app.rpg_character_snapshots"
                    " WHERE id = :id AND character_id = :ch"
                ),
                {"id": number, "ch": character},
            )
            row = got.mappings().first()
            if row is None:
                return None
            snap = _snapshot(row)
            seated = await session.execute(
                text(
                    f"SELECT EXISTS (SELECT 1 FROM app.rpg_games WHERE {_holds()}"
                    " AND state->'seats' @> jsonb_build_array("
                    "jsonb_build_object('character_id', CAST(:id AS bigint))))"
                ),
                {"id": character},
            )
            if seated.scalar_one():
                raise SeatedError("That character is in a game that is still going.")
            saved = await self._insert_snapshot(
                session,
                character,
                kind="revert",
                label=label,
                pinned=False,
                sheet=None,
                campaign_id=None,
                game_id=None,
            )
            await session.execute(
                text(
                    "UPDATE app.rpg_characters SET name = :name, sheet = CAST(:sheet AS jsonb),"
                    " story = CAST(:story AS jsonb), portrait_key = :portrait,"
                    " updated_at = now() WHERE id = :ch"
                ),
                {
                    "ch": character,
                    "name": snap.name,
                    "sheet": _dump(
                        {**snap.sheet, "roll": None} if "roll" in snap.sheet else snap.sheet
                    ),
                    "story": _dump(snap.story),
                    "portrait": snap.portrait_key,
                },
            )
            for campaign, log in snap.logs.items():
                if not campaign.isdigit() or not isinstance(log, list):
                    continue
                await session.execute(
                    text(
                        "UPDATE app.rpg_campaign_characters SET log = CAST(:log AS jsonb)"
                        " WHERE campaign_id = :c AND character_id = :ch"
                    ),
                    {"c": int(campaign), "ch": character, "log": _dump(log)},
                )
            # No prune here: the oldest automatic save point may be the one just put back.
            return saved

    # ---------- campaigns ----------

    async def add_campaign(
        self,
        ctx: SessionContext,
        *,
        setting: str,
        title: str,
        state: dict[str, Any],
        ruleset: str = DEFAULT_RULESET,
    ) -> int:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "INSERT INTO app.rpg_campaigns (setting, title, state, ruleset)"
                    " VALUES (:setting, :title, CAST(:state AS jsonb), :ruleset) RETURNING id"
                ),
                {
                    "setting": setting,
                    "title": _clean(title),
                    "state": _dump(state),
                    "ruleset": _ruleset(ruleset),
                },
            )
            return int(got.scalar_one())

    async def enrol(self, ctx: SessionContext, campaign: int, character: int) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_campaign_characters (campaign_id, character_id)"
                    " VALUES (:c, :ch) ON CONFLICT DO NOTHING"
                ),
                {"c": campaign, "ch": character},
            )

    async def campaign_log(
        self, ctx: SessionContext, campaign: int, character: int
    ) -> list[dict[str, Any]] | None:
        """The character's log in this campaign, oldest first; None if not enrolled in it."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT log FROM app.rpg_campaign_characters"
                    " WHERE campaign_id = :c AND character_id = :ch"
                ),
                {"c": campaign, "ch": character},
            )
            row = got.first()
        return None if row is None else list(row[0] or [])

    async def add_log(
        self, ctx: SessionContext, campaign: int, character: int, entry: dict[str, Any]
    ) -> bool:
        """Append in one statement, so a seat's line and the owner's never overwrite each
        other; past CHAR_LOG_MAX the oldest goes."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_campaign_characters SET log ="
                    " (CASE WHEN jsonb_array_length(log) >= :cap THEN log - 0 ELSE log END)"
                    " || jsonb_build_array(CAST(:entry AS jsonb))"
                    " WHERE campaign_id = :c AND character_id = :ch"
                ),
                {"c": campaign, "ch": character, "entry": _dump(entry), "cap": CHAR_LOG_MAX},
            )
            return bool(getattr(got, "rowcount", 0))

    async def save_log(
        self,
        ctx: SessionContext,
        campaign: int,
        character: int,
        log: list[dict[str, Any]],
        *,
        seen: list[dict[str, Any]],
    ) -> bool:
        """Replace the log only if it is still the one read (`seen`): an AI seat's line landing
        meanwhile is never lost to an edit."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_campaign_characters SET log = CAST(:log AS jsonb)"
                    " WHERE campaign_id = :c AND character_id = :ch"
                    " AND log = CAST(:seen AS jsonb)"
                ),
                {"c": campaign, "ch": character, "log": _dump(log), "seen": _dump(seen)},
            )
            return bool(getattr(got, "rowcount", 0))

    async def save_campaign(
        self,
        ctx: SessionContext,
        number: int,
        *,
        state: dict[str, Any] | None = None,
        stage: str | None = None,
        title: str | None = None,
    ) -> bool:
        if stage is not None and stage not in STAGES:
            raise StoreError(f"A campaign's stage is one of {', '.join(STAGES)}.")
        if title is not None and not title.strip():
            raise StoreError("A campaign needs a title.")
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_campaigns SET"
                    " state = COALESCE(CAST(:state AS jsonb), state),"
                    " stage = COALESCE(:stage, stage), title = COALESCE(:title, title),"
                    " updated_at = now() WHERE id = :id"
                ),
                {
                    "id": number,
                    "state": None if state is None else _dump(state),
                    "stage": stage,
                    "title": None if title is None else _clean(title.strip()),
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def campaign(self, ctx: SessionContext, number: int) -> CampaignRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT c.id, c.setting, c.title, c.stage, c.state, c.ruleset,"
                    " COALESCE(array_agg(cc.character_id ORDER BY cc.character_id)"
                    " FILTER (WHERE cc.character_id IS NOT NULL), '{}') AS chars"
                    " FROM app.rpg_campaigns c"
                    " LEFT JOIN app.rpg_campaign_characters cc ON cc.campaign_id = c.id"
                    " WHERE c.id = :id GROUP BY c.id"
                ),
                {"id": number},
            )
            r = got.mappings().first()
            if r is None:
                return None
            return CampaignRow(
                r["id"],
                r["setting"],
                r["title"],
                r["stage"],
                r["state"],
                tuple(int(x) for x in r["chars"]),
                r["ruleset"],
            )

    async def campaigns(self, ctx: SessionContext) -> list[CampaignRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT c.id, c.setting, c.title, c.stage, c.state, c.ruleset,"
                    " COALESCE(array_agg(cc.character_id ORDER BY cc.character_id)"
                    " FILTER (WHERE cc.character_id IS NOT NULL), '{}') AS chars"
                    " FROM app.rpg_campaigns c"
                    " LEFT JOIN app.rpg_campaign_characters cc ON cc.campaign_id = c.id"
                    " GROUP BY c.id ORDER BY c.id DESC LIMIT :limit"
                ),
                {"limit": LIST_MAX},
            )
            return [
                CampaignRow(
                    r["id"],
                    r["setting"],
                    r["title"],
                    r["stage"],
                    r["state"],
                    tuple(int(x) for x in r["chars"]),
                    r["ruleset"],
                )
                for r in got.mappings()
            ]

    async def delete_campaign(self, ctx: SessionContext, number: int) -> bool:
        """The campaign with its games and notes (by cascade); its characters stay on the
        roster, since they are the owner's, not the campaign's (plan §3a). Refuses
        (`CampaignBusyError`) while a game in it is not done. The row lock is taken first so
        a game inserted concurrently either waits for this or is seen by the check."""
        async with scoped_session(self._maker, ctx) as session:
            found = await session.execute(
                text("SELECT 1 FROM app.rpg_campaigns WHERE id = :id FOR UPDATE"), {"id": number}
            )
            if found.first() is None:
                return False
            busy = await session.execute(
                text(
                    "SELECT 1 FROM app.rpg_games WHERE campaign_id = :id AND status <> 'done'"
                    " LIMIT 1"
                ),
                {"id": number},
            )
            if busy.first() is not None:
                raise CampaignBusyError("A game in this campaign is still being played.")
            got = await session.execute(
                text("DELETE FROM app.rpg_campaigns WHERE id = :id"), {"id": number}
            )
            return bool(getattr(got, "rowcount", 0))

    # ---------- games ----------

    async def add_game(
        self, ctx: SessionContext, campaign: int, *, kind: str, title: str, state: dict[str, Any]
    ) -> int:
        """A new game in a campaign, of a kind its stage allows."""
        found = await self.campaign(ctx, campaign)
        if found is None:
            raise MissingCampaignError("There is no such campaign.")
        if kind not in KINDS_BY_STAGE[found.stage]:
            raise StoreError(
                f"{'An' if found.stage[0] in 'ae' else 'A'} {found.stage}-stage campaign starts "
                + " or ".join(KINDS_BY_STAGE[found.stage])
                + " games."
            )
        try:
            async with scoped_session(self._maker, ctx) as session:
                got = await session.execute(
                    text(
                        # A game runs on its campaign's rules, copied so a game's own row says
                        # which engine plays it.
                        "INSERT INTO app.rpg_games (campaign_id, kind, title, state, ruleset)"
                        " VALUES (:c, :kind, :title, CAST(:state AS jsonb), :ruleset) RETURNING id"
                    ),
                    {
                        "c": campaign,
                        "kind": kind,
                        "title": _clean(title),
                        "state": _dump(state),
                        "ruleset": found.ruleset,
                    },
                )
                return int(got.scalar_one())
        except IntegrityError as exc:
            # A campaign delete that committed after the check above; the delete refuses
            # once this game exists, so the foreign key is the only race left.
            raise MissingCampaignError("There is no such campaign.") from exc

    async def save_game(
        self,
        ctx: SessionContext,
        number: int,
        *,
        state: dict[str, Any],
        transcript: list[dict[str, Any]],
        status: str,
        sessions: int | None = None,
    ) -> bool:
        if status not in GAME_STATUSES:
            raise StoreError(f"A game's status is one of {', '.join(GAME_STATUSES)}.")
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_games SET state = CAST(:state AS jsonb),"
                    " transcript = CAST(:transcript AS jsonb), status = :status,"
                    " sessions = COALESCE(:sessions, sessions), updated_at = now()"
                    " WHERE id = :id"
                ),
                {
                    "id": number,
                    "state": _dump(state),
                    "transcript": _dump(transcript),
                    "status": status,
                    "sessions": sessions,
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def game(self, ctx: SessionContext, number: int) -> GameRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_GAME_COLS}, transcript FROM app.rpg_games WHERE id = :id"),
                {"id": number},
            )
            row = got.mappings().first()
            return None if row is None else _game(row, transcript=True)

    async def games(self, ctx: SessionContext, campaign: int) -> list[GameRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_GAME_COLS} FROM app.rpg_games WHERE campaign_id = :c"
                    " ORDER BY id DESC LIMIT :limit"
                ),
                {"c": campaign, "limit": LIST_MAX},
            )
            return [_game(r) for r in got.mappings()]

    # ---------- the GM's notes ----------

    async def add_note(
        self,
        ctx: SessionContext,
        campaign: int,
        *,
        kind: str,
        body: dict[str, Any],
        game: int | None = None,
        visibility: str = "gm",
    ) -> int:
        if kind not in NOTE_KINDS:
            raise StoreError(f"A note is one of {', '.join(NOTE_KINDS)}.")
        if visibility not in VISIBILITIES:
            raise StoreError(f"A note's visibility is one of {', '.join(VISIBILITIES)}.")
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "INSERT INTO app.rpg_gm_notes (campaign_id, game_id, kind, visibility,"
                    " body) VALUES (:c, :g, :kind, :vis, CAST(:body AS jsonb)) RETURNING id"
                ),
                {"c": campaign, "g": game, "kind": kind, "vis": visibility, "body": _dump(body)},
            )
            return int(got.scalar_one())

    async def save_note(
        self,
        ctx: SessionContext,
        number: int,
        *,
        body: dict[str, Any] | None = None,
        visibility: str | None = None,
    ) -> bool:
        if visibility is not None and visibility not in VISIBILITIES:
            raise StoreError(f"A note's visibility is one of {', '.join(VISIBILITIES)}.")
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_gm_notes SET body = COALESCE(CAST(:body AS jsonb), body),"
                    " visibility = COALESCE(:vis, visibility), updated_at = now()"
                    " WHERE id = :id"
                ),
                {"id": number, "body": None if body is None else _dump(body), "vis": visibility},
            )
            return bool(getattr(got, "rowcount", 0))

    async def notes(
        self, ctx: SessionContext, campaign: int, kind: str | None = None
    ) -> list[NoteRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT id, campaign_id, game_id, kind, visibility, body"
                    " FROM app.rpg_gm_notes WHERE campaign_id = :c"
                    " AND (CAST(:kind AS text) IS NULL OR kind = :kind)"
                    " ORDER BY id LIMIT :limit"
                ),
                {"c": campaign, "kind": kind, "limit": LIST_MAX},
            )
            return [
                NoteRow(
                    r["id"], r["campaign_id"], r["game_id"], r["kind"], r["visibility"], r["body"]
                )
                for r in got.mappings()
            ]

    # ---------- the runner's own reads (B) ----------

    async def game_notes(
        self, ctx: SessionContext, game: int, kind: str, *, limit: int = LIST_MAX
    ) -> list[NoteRow]:
        """One game's notes of one kind, newest last: a roll log outgrows `notes`' cap on the
        whole campaign, so the runner reads by game and kind."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT id, campaign_id, game_id, kind, visibility, body FROM ("
                    " SELECT * FROM app.rpg_gm_notes WHERE game_id = :g AND kind = :kind"
                    " ORDER BY id DESC LIMIT :limit) n ORDER BY id"
                ),
                {"g": game, "kind": kind, "limit": limit},
            )
            return [
                NoteRow(
                    r["id"], r["campaign_id"], r["game_id"], r["kind"], r["visibility"], r["body"]
                )
                for r in got.mappings()
            ]

    async def facts(self, ctx: SessionContext, campaign: int, game: int) -> list[NoteRow]:
        """The facts a game reads (`TRAVELLER_TABLE_MEMORY_PLAN.md` §2): its own and the
        campaign's kept ones, retired ones included so a key set again reuses its row. Read
        apart from `notes`, whose cap counts the oldest rows first and would drop the newest
        facts of a long campaign."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT id, campaign_id, game_id, kind, visibility, body FROM ("
                    " SELECT * FROM app.rpg_gm_notes WHERE campaign_id = :c AND kind = 'fact'"
                    " AND (game_id = :g OR body->>'keep' = 'true')"
                    " ORDER BY id DESC LIMIT :limit) n ORDER BY id"
                ),
                {"c": campaign, "g": game, "limit": LIST_MAX},
            )
            return [
                NoteRow(
                    r["id"], r["campaign_id"], r["game_id"], r["kind"], r["visibility"], r["body"]
                )
                for r in got.mappings()
            ]

    async def games_in(self, ctx: SessionContext, status: str) -> list[GameRow]:
        """Every game in one status, across campaigns: the boot resume reads `playing`."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_GAME_COLS} FROM app.rpg_games WHERE status = :s"
                    " ORDER BY id LIMIT :limit"
                ),
                {"s": status, "limit": LIST_MAX},
            )
            return [_game(r) for r in got.mappings()]

    async def unwritten_games(self, ctx: SessionContext) -> list[GameRow]:
        """Ended games whose write-back is still owed, newest first, for the boot redo."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_GAME_COLS} FROM app.rpg_games WHERE status = 'done'"
                    " AND NOT COALESCE((state->'table'->>'written_back')::boolean, false)"
                    " ORDER BY id DESC LIMIT :limit"
                ),
                {"limit": LIST_MAX},
            )
            return [_game(r) for r in got.mappings()]

    async def all_games(self, ctx: SessionContext) -> list[GameRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(f"SELECT {_GAME_COLS} FROM app.rpg_games ORDER BY id DESC LIMIT :limit"),
                {"limit": LIST_MAX},
            )
            return [_game(r) for r in got.mappings()]

    async def delete_game(self, ctx: SessionContext, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("DELETE FROM app.rpg_games WHERE id = :id"), {"id": number}
            )
            return bool(getattr(got, "rowcount", 0))

    # ---------- scene pictures (migration 0300) ----------

    async def set_game_pictures(self, ctx: SessionContext, number: int, *, on: bool) -> bool:
        """The game's own switch for scene pictures. A column apart from `state`, so it is set
        at once even while a turn holds the game."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("UPDATE app.rpg_games SET pictures = :on WHERE id = :id"),
                {"id": number, "on": on},
            )
            return bool(getattr(got, "rowcount", 0))

    async def game_pictures_on(self, ctx: SessionContext, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("SELECT pictures FROM app.rpg_games WHERE id = :id"), {"id": number}
            )
            return bool(got.scalar_one_or_none())

    # ---------- voiced play (migration 0302) ----------

    async def set_game_voice(self, ctx: SessionContext, number: int, *, on: bool) -> bool:
        """The game's own switch for reading the table aloud, a column like `pictures`."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("UPDATE app.rpg_games SET voice = :on WHERE id = :id"),
                {"id": number, "on": on},
            )
            return bool(getattr(got, "rowcount", 0))

    async def game_voice_on(self, ctx: SessionContext, number: int) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("SELECT voice FROM app.rpg_games WHERE id = :id"), {"id": number}
            )
            return bool(got.scalar_one_or_none())

    async def npc_voices(self, ctx: SessionContext, campaign: int) -> dict[str, str]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("SELECT npc_voices FROM app.rpg_campaigns WHERE id = :id"), {"id": campaign}
            )
            raw = got.scalar_one_or_none()
        return _npc_map(raw)

    async def npc_picked(self, ctx: SessionContext, campaign: int) -> set[str]:
        """The NPCs whose voice the owner picked on the Cast sheet: the box never makes them
        one over it."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text("SELECT npc_voices FROM app.rpg_campaigns WHERE id = :id"), {"id": campaign}
            )
            raw = got.scalar_one_or_none()
        return {str(k)[len(NPC_PICKED) :] for k in raw or {} if str(k).startswith(NPC_PICKED)}

    async def add_npc_voices(
        self, ctx: SessionContext, campaign: int, new: dict[str, str]
    ) -> dict[str, str]:
        """Gives NPCs their voices for good: a key already given one keeps it, so two reads
        racing over the same new NPC agree on the first one written. Returns the whole map."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_campaigns SET npc_voices = CAST(:new AS jsonb) || npc_voices"
                    " WHERE id = :id RETURNING npc_voices"
                ),
                {"id": campaign, "new": _dump(new)},
            )
            raw = got.scalar_one_or_none()
        return _npc_map(raw)

    async def set_npc_voice(
        self,
        ctx: SessionContext,
        campaign: int,
        key: str,
        voice: str,
        *,
        replacing: str | None = None,
        picked: bool = False,
    ) -> bool:
        """An NPC's voice, picked by the owner (`picked`, kept beside it as `picked:<key>` so the
        box never makes one over it) or made for them. With `replacing`, only while they still
        speak in that voice, so a voice the box made late never overwrites one the owner picked
        meanwhile. False when nothing changed."""
        params: dict[str, Any] = {"id": campaign, "key": key, "voice": voice}
        value = "jsonb_set(npc_voices, ARRAY[CAST(:key AS text)], to_jsonb(CAST(:voice AS text)))"
        if picked:
            value = f"jsonb_set({value}, ARRAY[CAST(:mark AS text)], '\"1\"'::jsonb)"
            params["mark"] = f"{NPC_PICKED}{key}"
        guard = ""
        if replacing is not None:
            guard, params["replacing"] = (
                " AND npc_voices ->> CAST(:key AS text) = CAST(:replacing AS text)",
                replacing,
            )
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"UPDATE app.rpg_campaigns SET npc_voices = {value}"
                    f" WHERE id = :id{guard} RETURNING id"
                ),
                params,
            )
            return got.scalar_one_or_none() is not None

    async def add_picture(
        self, ctx: SessionContext, game: int, *, at: int, source: str, prompt: str
    ) -> int | None:
        """A picture being painted, or None when the game is not there to hold it."""
        if source not in PICTURE_SOURCES:
            raise StoreError(f"A picture's source is one of {', '.join(PICTURE_SOURCES)}.")
        try:
            async with scoped_session(self._maker, ctx) as session:
                got = await session.execute(
                    text(
                        "INSERT INTO app.rpg_pictures (game_id, at, source, prompt)"
                        " SELECT id, :at, :source, :prompt FROM app.rpg_games WHERE id = :g"
                        " RETURNING id"
                    ),
                    {
                        "g": game,
                        "at": max(0, at),
                        "source": source,
                        "prompt": prompt[:PICTURE_PROMPT_MAX],
                    },
                )
                made = got.scalar_one_or_none()
                return None if made is None else int(made)
        except IntegrityError:
            # The game was deleted between the select and the insert.
            return None

    async def finish_picture(
        self,
        ctx: SessionContext,
        number: int,
        *,
        image_key: str | None,
        reason: str | None = None,
        prompt: str | None = None,
    ) -> bool:
        """Mark a painting picture ready (with its blob) or failed (with why). False when the
        row is gone, so the caller can let go of a blob nobody will show. `prompt` replaces the
        one asked for when another was painted (a reference gone: the plain one)."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_pictures SET status = :status, image_key = :key,"
                    " reason = :reason, prompt = COALESCE(:prompt, prompt), updated_at = now()"
                    " WHERE id = :id"
                ),
                {
                    "id": number,
                    "status": "ready" if image_key else "failed",
                    "key": image_key,
                    "reason": None if reason is None else reason[:500],
                    "prompt": None if prompt is None else prompt[:PICTURE_PROMPT_MAX],
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def pictures(self, ctx: SessionContext, game: int) -> list[PictureRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_PICTURE_COLS} FROM app.rpg_pictures WHERE game_id = :g"
                    " ORDER BY id LIMIT :limit"
                ),
                {"g": game, "limit": PICTURES_MAX},
            )
            return [_picture(r) for r in got.mappings()]

    async def scene_pictures(
        self, ctx: SessionContext, game: int, *, start: int, at: int
    ) -> list[PictureRow]:
        """A scene's painted pictures of the GM's own words, earliest first: those under lines
        `start` to `at`. An owner's ask is left out: its words may be somewhere else, and it
        is anchored to the newest line, not the narration it shows."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_PICTURE_COLS} FROM app.rpg_pictures WHERE game_id = :g"
                    " AND status = 'ready' AND image_key IS NOT NULL"
                    " AND source IN ('scene', 'moment')"
                    " AND at BETWEEN :start AND :at ORDER BY at, id LIMIT :limit"
                ),
                {"g": game, "start": start, "at": at, "limit": SCENE_PICTURES_MAX},
            )
            return [_picture(r) for r in got.mappings()]

    async def sync_pack_art(
        self, ctx: SessionContext, pack: str, pieces: Sequence[tuple[str, str, str]]
    ) -> list[str]:
        """Make a pack's art rows the `(kind, piece, prompt)` it asks for now: a new or changed
        prompt (re)waits to be painted, a failed one is tried again, an unchanged ready one is
        kept, and one the pack no longer asks for is dropped. Returns the dropped and replaced
        pictures' blob keys, which nothing shows any more."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT kind, piece, prompt, image_key FROM app.rpg_pack_art"
                    " WHERE pack = :pack FOR UPDATE"
                ),
                {"pack": pack},
            )
            held = {(r["kind"], r["piece"]): r for r in got.mappings()}
            wanted = {(kind, piece): prompt[:ART_PROMPT_MAX] for kind, piece, prompt in pieces}
            stale = [
                r["image_key"]
                for k, r in held.items()
                if r["image_key"] and (k not in wanted or wanted[k] != r["prompt"])
            ]
            for kind, piece in held.keys() - wanted.keys():
                await session.execute(
                    text(
                        "DELETE FROM app.rpg_pack_art"
                        " WHERE pack = :pack AND kind = :kind AND piece = :piece"
                    ),
                    {"pack": pack, "kind": kind, "piece": piece},
                )
            for (kind, piece), prompt in wanted.items():
                await session.execute(
                    text(
                        "INSERT INTO app.rpg_pack_art (pack, kind, piece, prompt)"
                        " VALUES (:pack, :kind, :piece, :prompt)"
                        " ON CONFLICT (pack, kind, piece) DO UPDATE SET prompt = EXCLUDED.prompt,"
                        " status = 'waiting', image_key = NULL, reason = NULL, updated_at = now()"
                        " WHERE app.rpg_pack_art.prompt <> EXCLUDED.prompt"
                        " OR app.rpg_pack_art.status = 'failed'"
                    ),
                    {"pack": pack, "kind": kind, "piece": piece, "prompt": prompt},
                )
            return stale

    async def pack_art(self, ctx: SessionContext, pack: str) -> list[ArtRow]:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT pack, kind, piece, prompt, status, image_key, reason"
                    " FROM app.rpg_pack_art WHERE pack = :pack ORDER BY kind, piece"
                ),
                {"pack": pack},
            )
            return [ArtRow(**r) for r in got.mappings()]

    async def finish_art(
        self,
        ctx: SessionContext,
        pack: str,
        kind: str,
        piece: str,
        *,
        prompt: str,
        image_key: str | None,
        reason: str | None = None,
    ) -> bool:
        """Mark a piece painted (with its blob) or failed (with why), only while `prompt` is
        still the one it asks for: a pack reloaded mid-render keeps its new words waiting."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_pack_art SET status = :status, image_key = :key,"
                    " reason = :reason, updated_at = now()"
                    " WHERE pack = :pack AND kind = :kind AND piece = :piece"
                    " AND prompt = :prompt AND status = 'waiting'"
                ),
                {
                    "pack": pack,
                    "kind": kind,
                    "piece": piece,
                    "prompt": prompt[:ART_PROMPT_MAX],
                    "status": "ready" if image_key else "failed",
                    "key": image_key,
                    "reason": None if reason is None else reason[:500],
                },
            )
            return bool(getattr(got, "rowcount", 0))

    async def picture(self, ctx: SessionContext, game: int, number: int) -> PictureRow | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    f"SELECT {_PICTURE_COLS} FROM app.rpg_pictures WHERE id = :id AND game_id = :g"
                ),
                {"id": number, "g": game},
            )
            row = got.mappings().first()
            return None if row is None else _picture(row)

    async def picture_keys(self, ctx: SessionContext, game: int) -> list[str]:
        """Every blob a game's pictures hold, read before the game is deleted."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT image_key FROM app.rpg_pictures"
                    " WHERE game_id = :g AND image_key IS NOT NULL"
                ),
                {"g": game},
            )
            return [str(k) for k in got.scalars()]

    async def fail_painting(self, ctx: SessionContext, reason: str) -> int:
        """At boot: a picture left painting by a restart never finishes, so it says so."""
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_pictures SET status = 'failed', reason = :reason,"
                    " updated_at = now() WHERE status = 'painting'"
                ),
                {"reason": reason[:500]},
            )
            return int(getattr(got, "rowcount", 0) or 0)

    # ---------- an owner roll's hidden boards (migration 0282) ----------

    async def deal_boards(
        self, ctx: SessionContext, game: int, pending: str, boards: list[list[int]]
    ) -> list[list[int]]:
        """Store a pending roll's boards, or return the ones already dealt for it: a retried
        choose must never deal a second shuffle the owner could compare."""
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text(
                    "INSERT INTO app.rpg_hidden_rolls (game_id, pending_id, boards)"
                    " VALUES (:g, :p, CAST(:b AS jsonb)) ON CONFLICT DO NOTHING"
                ),
                {"g": game, "p": pending, "b": _dump(boards)},
            )
            got = await session.execute(
                text(
                    "SELECT boards FROM app.rpg_hidden_rolls WHERE game_id = :g AND pending_id = :p"
                ),
                {"g": game, "p": pending},
            )
            return list(got.scalar_one())

    async def boards(
        self, ctx: SessionContext, game: int, pending: str
    ) -> tuple[list[list[int]], list[int]] | None:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "SELECT boards, picked FROM app.rpg_hidden_rolls"
                    " WHERE game_id = :g AND pending_id = :p"
                ),
                {"g": game, "p": pending},
            )
            row = got.mappings().first()
            return None if row is None else (list(row["boards"]), list(row["picked"]))

    async def save_picks(
        self, ctx: SessionContext, game: int, pending: str, picked: list[int]
    ) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            got = await session.execute(
                text(
                    "UPDATE app.rpg_hidden_rolls SET picked = CAST(:picked AS jsonb)"
                    " WHERE game_id = :g AND pending_id = :p"
                ),
                {"g": game, "p": pending, "picked": _dump(picked)},
            )
            return bool(getattr(got, "rowcount", 0))

    async def clear_boards(self, ctx: SessionContext, game: int) -> None:
        async with scoped_session(self._maker, ctx) as session:
            await session.execute(
                text("DELETE FROM app.rpg_hidden_rolls WHERE game_id = :g"), {"g": game}
            )
