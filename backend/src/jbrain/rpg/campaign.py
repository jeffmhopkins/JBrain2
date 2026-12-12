"""Campaigns: the three stages, plot threads, downtime, advancement and recaps (plan §6, §11 D).

A campaign is the unit the owner carries characters through (owner, 2026-12-08): single-session
starters to learn the game, a few multi-session mid games that open the world, then a three to
five session end arc that closes one large plot line, with one-offs droppable anywhere in the
mid and end stages. This module owns `rpg_campaigns.state` and the `thread` notes; the scene
loop (thread B) changes either only through `after_game` and the GM-facing helpers here.

Every number moves through the engine. Downtime rolls use the engine's RNG: the owner picks
his downtime *actions* on the campaign screen, and picking dice there is a later choice.

Private setting packs (plan §7) are the owner's own files, loaded into the box's blob store and
indexed in `app.settings`, never committed. They are parsed with the same size-capped
`yaml.safe_load` as the built-in packs and marked `private`, so the GM's prompt fences them as
data.
"""

from __future__ import annotations

import asyncio
import functools
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Concatenate, Final, ParamSpec, Protocol, TypeVar

from jbrain.db.session import SessionContext
from jbrain.rpg import engine
from jbrain.rpg.engine import Character, RuleError, Ship
from jbrain.rpg.setting import (
    THREAD_SEGMENTS,
    CastMember,
    Plot,
    Setting,
    SettingError,
    load_settings,
    parse_setting,
)
from jbrain.rpg.sheet import note_text, npc_key
from jbrain.rpg.store import (
    KINDS_BY_STAGE,
    STAGES,
    CampaignBusyError,
    SqlRpg,
    StoreError,
    log_entry,
)
from jbrain.rpg.table import had_guest
from jbrain.rpg.traveller import ship as traveller_ship
from jbrain.rpg.traveller.play import NotPlayableError, playable

STATE_VERSION: Final = 1
FACTION_MIN: Final = -3
FACTION_MAX: Final = 3
LOG_MAX: Final = 50
STORY_SO_FAR: Final = 6
FOLD_MAX: Final = 2000
PRIVATE_KEY: Final = "rpg_private_packs"
PRIVATE_MAX: Final = 20
PROJECT_SEGMENTS: Final = 8
HEALING_SEGMENTS: Final = 4
ASSET_MAX_CHARS: Final = 80
_SETTING_ID = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
THREAD_STATUSES: Final = ("proposed", "open", "done")


class CampaignError(ValueError):
    """A request the campaign rules refuse (422)."""


class NotFoundError(CampaignError):
    """No such campaign, character, thread or setting (404)."""


class ConflictError(CampaignError):
    """Refused because of what is happening now, such as a game still being played (409)."""


class GameMaker(Protocol):
    """Thread B's `runner.create_game` (plan §11)."""

    async def create_game(
        self,
        ctx: SessionContext,
        campaign_id: int,
        *,
        kind: str,
        title: str,
        gm_persona: str,
        seats: list[dict[str, Any]],
    ) -> int: ...


class Blobs(Protocol):
    async def put(self, data: bytes) -> str: ...
    async def get(self, sha256: str) -> bytes: ...


class KeyValues(Protocol):
    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any: ...
    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None: ...


_P = ParamSpec("_P")
_R = TypeVar("_R")


def _serial(
    fn: Callable[Concatenate[Campaigns, _P], Awaitable[_R]],
) -> Callable[Concatenate[Campaigns, _P], Awaitable[_R]]:
    """One write at a time. Every write here reads a whole jsonb state (or sheet), awaits more
    reads, then writes it back, so two at once would lose one: a double tap could take a third
    downtime action, or two purchases spend the same credits. The box runs one worker, so a
    process lock is enough. A locked method never calls another locked one."""

    @functools.wraps(fn)
    async def inner(self: Campaigns, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        async with self._lock:
            return await fn(self, *args, **kwargs)

    return inner


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def new_state(setting: Setting) -> dict[str, Any]:
    # A Traveller ship starts from the setting's own numbers; each game reads its stats afresh
    # from the setting and the rules pack's spacecraft entry (runner._traveller_ship).
    ship = (
        traveller_ship.new_ship(setting.ship_spec or {"name": setting.ship_name})
        if setting.ruleset == "traveller"
        else engine.new_ship(setting.ship_name, setting.ship_systems).to_dict()
    )
    return {
        "version": STATE_VERSION,
        "ship": ship,
        "factions": {slug(f.name): 0 for f in setting.factions},
        "summaries": [],
        "arc": {"thread_note_id": None},
        # Per game: its kind, the plot it plays and the threads whose clocks it carries.
        "plays": {},
        # The gap between games: two actions per character (SRD), reopened by each game's end.
        "downtime": {"open": False, "after_game": None, "used": {}},
        "projects": {},
        "healing": {},
        "assets": [],
        "log": [],
    }


def _state(raw: dict[str, Any]) -> dict[str, Any]:
    # Fill keys an older or hand-made state lacks, so every reader sees the same shape.
    base: dict[str, Any] = {
        "version": STATE_VERSION,
        "factions": {},
        "summaries": [],
        "arc": {"thread_note_id": None},
        "plays": {},
        "downtime": {"open": False, "after_game": None, "used": {}},
        "projects": {},
        "healing": {},
        "assets": [],
        "log": [],
    }
    return {**base, **raw}


def _ship(state: dict[str, Any]) -> Ship:
    try:
        return Ship.from_dict(state["ship"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CampaignError(
            f"The campaign's ship is unreadable ({exc.__class__.__name__})."
        ) from None


def _played(state: dict[str, Any]) -> set[str]:
    # Only games that ended: a game deleted mid-play leaves its plot free to pick again.
    return {
        str(p.get("plot")) for p in state["plays"].values() if p.get("closed") and p.get("plot")
    }


def _bare_play(kind: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "plot": None,
        "threads": [],
        "sessions_planned": 1 if kind in ("starter", "one_off") else 2,
        "closed": False,
    }


def _merge_sheet(sheet: dict[str, Any], character: Character) -> dict[str, Any]:
    # The sheet carries keys the engine does not own (its setting, from thread A); keep them.
    return {**sheet, **character.to_dict()}


def _dice(d: engine.Dice) -> dict[str, Any]:
    return {"dice": list(d.dice), "kept": d.kept, "outcome": d.outcome.value}


@dataclass(frozen=True)
class Thread:
    id: int
    name: str
    pitch: str
    clock: dict[str, Any]
    status: str
    visibility: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "pitch": self.pitch,
            "clock": dict(self.clock),
            "status": self.status,
            "visibility": self.visibility,
        }


class SettingLibrary:
    """The built-in packs plus the owner's private ones, which live in the box's storage."""

    def __init__(
        self,
        blobs: Blobs | None = None,
        kv: KeyValues | None = None,
        builtin: dict[str, Setting] | None = None,
    ) -> None:
        self._builtin = load_settings() if builtin is None else builtin
        self._blobs = blobs
        self._kv = kv
        self._parsed: dict[str, Setting] = {}

    @property
    def builtin(self) -> dict[str, Setting]:
        return dict(self._builtin)

    async def _index(self, ctx: SessionContext) -> dict[str, str]:
        if self._kv is None:
            return {}
        raw = await self._kv.get(ctx, PRIVATE_KEY, {})
        if not isinstance(raw, dict):
            return {}
        # Only a digest the blob store wrote reaches `get`: anything else could name a path.
        return {str(k): str(v) for k, v in raw.items() if _SHA256.match(str(v))}

    async def _private(self, ctx: SessionContext, sha: str, setting_id: str) -> Setting | None:
        if sha in self._parsed:
            return self._parsed[sha]
        if self._blobs is None:
            return None
        try:
            text = (await self._blobs.get(sha)).decode("utf-8")
            setting = parse_setting(text, setting_id, private=True)
        except (OSError, UnicodeDecodeError, SettingError):
            return None
        self._parsed[sha] = setting
        return setting

    async def all(self, ctx: SessionContext) -> dict[str, Setting]:
        found = self.builtin
        for setting_id, sha in (await self._index(ctx)).items():
            setting = await self._private(ctx, sha, setting_id)
            if setting is not None and setting_id not in found:
                found[setting_id] = setting
        return found

    async def get(self, ctx: SessionContext, setting_id: str) -> Setting:
        if setting_id in self._builtin:
            return self._builtin[setting_id]
        sha = (await self._index(ctx)).get(setting_id)
        setting = None if sha is None else await self._private(ctx, sha, setting_id)
        if setting is None:
            raise NotFoundError(f"There is no setting {setting_id!r} on this box.")
        return setting

    async def add_private(self, ctx: SessionContext, text: str) -> Setting:
        if self._blobs is None or self._kv is None:
            raise ConflictError("Private settings need the box's storage.")
        try:
            setting = parse_setting(text, "pack", private=True)
        except SettingError as exc:
            raise CampaignError(str(exc)) from None
        if not _SETTING_ID.match(setting.id):
            raise CampaignError(
                "A setting's id is 2 to 40 lower-case letters, digits or underscores."
            )
        if setting.id in self._builtin:
            raise ConflictError(f"{setting.id!r} is a built-in setting.")
        index = await self._index(ctx)
        if setting.id in index:
            old = await self._private(ctx, index[setting.id], setting.id)
            if old is not None and old.ruleset != setting.ruleset:
                # A campaign already played in it runs on the old ruleset's state and screens.
                raise ConflictError(
                    f"{setting.id!r} runs on {old.ruleset}; a new pack can't change its ruleset."
                )
        if setting.id not in index and len(index) >= PRIVATE_MAX:
            raise ConflictError(f"The box holds at most {PRIVATE_MAX} private settings.")
        sha = await self._blobs.put(text.encode("utf-8"))
        index = {**index, setting.id: sha}
        await self._kv.upsert(ctx, PRIVATE_KEY, index)
        self._prune(index)
        self._parsed[sha] = setting
        return setting

    def _prune(self, index: dict[str, str]) -> None:
        # Hold only the packs the index still names, so re-uploads don't grow the process.
        live = set(index.values())
        self._parsed = {k: v for k, v in self._parsed.items() if k in live}

    async def remove_private(self, ctx: SessionContext, setting_id: str) -> bool:
        index = await self._index(ctx)
        if setting_id not in index or self._kv is None:
            return False
        # The blob stays: it is content-addressed and may be shared; only the index forgets it.
        index = {k: v for k, v in index.items() if k != setting_id}
        await self._kv.upsert(ctx, PRIVATE_KEY, index)
        self._prune(index)
        return True


class Campaigns:
    def __init__(
        self, store: SqlRpg, library: SettingLibrary, rng: random.Random | None = None
    ) -> None:
        self._store = store
        self.library = library
        self._rng = rng or random.SystemRandom()
        self._lock = asyncio.Lock()

    # ---------- reading ----------

    async def _campaign(self, ctx: SessionContext, campaign_id: int) -> tuple[Any, dict[str, Any]]:
        found = await self._store.campaign(ctx, campaign_id)
        if found is None:
            raise NotFoundError("There is no such campaign.")
        return found, _state(found.state)

    async def _save(self, ctx: SessionContext, campaign_id: int, state: dict[str, Any]) -> None:
        state["log"] = state["log"][-LOG_MAX:]
        await self._store.save_campaign(ctx, campaign_id, state=state)

    async def _unfinished(self, ctx: SessionContext, campaign_id: int) -> list[Any]:
        return [g for g in await self._store.games(ctx, campaign_id) if g.status != "done"]

    async def threads(
        self, ctx: SessionContext, campaign_id: int, *, table_only: bool = False
    ) -> list[Thread]:
        out = []
        for n in await self._store.notes(ctx, campaign_id, "thread"):
            if table_only and n.visibility != "table":
                continue
            b = n.body
            out.append(
                Thread(
                    n.id,
                    str(b.get("name") or ""),
                    str(b.get("pitch") or ""),
                    dict(b.get("clock") or {}),
                    str(b.get("status") or "proposed"),
                    n.visibility,
                )
            )
        return out

    async def _thread(self, ctx: SessionContext, campaign_id: int, note_id: int) -> Thread:
        for t in await self.threads(ctx, campaign_id):
            if t.id == note_id:
                return t
        raise NotFoundError("This campaign has no such thread.")

    async def _characters(self, ctx: SessionContext, ids: tuple[int, ...]) -> list[Any]:
        rows = [await self._store.character(ctx, i) for i in ids]
        return [r for r in rows if r is not None]

    async def summary(self, ctx: SessionContext, campaign_id: int) -> dict[str, Any]:
        """The campaign screen: stage, crew, the threads the table knows, ship and downtime."""
        found, state = await self._campaign(ctx, campaign_id)
        setting = await self.library.get(ctx, found.setting)
        chars = await self._characters(ctx, found.character_ids)
        return {
            "id": found.id,
            "title": found.title,
            "setting": found.setting,
            "setting_name": setting.name,
            "ruleset": found.ruleset,
            # A Traveller campaign enrolls the Travellers made on this pack.
            "rules_pack": setting.rules_pack,
            "stage": found.stage,
            "archived": bool(state.get("archived")),
            "kinds": list(KINDS_BY_STAGE[found.stage]),
            "characters": [
                {
                    "id": c.id,
                    "name": c.name,
                    "playbook": c.sheet.get("playbook"),
                    "out": bool(c.sheet.get("dead")) or len(c.sheet.get("trauma") or []) >= 4,
                    "downtime_left": self._left(state, c.id),
                }
                for c in chars
            ],
            "threads": [t.to_dict() for t in await self.threads(ctx, campaign_id, table_only=True)],
            "arc": state["arc"],
            "ship": state.get("ship"),
            "worlds": state.get("worlds") or [],
            "factions": state["factions"],
            "downtime_open": bool(state["downtime"].get("open")),
            "projects": state["projects"],
            "healing": state["healing"],
            "assets": state["assets"],
            "plots": self._plots(setting, found.stage, state),
        }

    @staticmethod
    def _left(state: dict[str, Any], character_id: int) -> int:
        if not state["downtime"].get("open"):
            return 0
        return engine.DOWNTIME_ACTIONS - int(state["downtime"]["used"].get(str(character_id), 0))

    @staticmethod
    def _plots(setting: Setting, stage: str, state: dict[str, Any]) -> list[dict[str, Any]]:
        played = _played(state)
        kinds = KINDS_BY_STAGE[stage]
        out = [
            {"id": h.id, "kind": "starter", "title": h.title, "pitch": h.pitch, "sessions": 1}
            for h in setting.starter_hooks
            if "starter" in kinds
        ]
        out += [
            {
                "id": p.id,
                "kind": p.kind,
                "title": p.title,
                "pitch": p.pitch,
                "sessions": p.sessions,
            }
            for p in setting.plots
            if p.kind in kinds
        ]
        return [{**p, "played": p["id"] in played} for p in out]

    async def campaigns(self, ctx: SessionContext) -> list[dict[str, Any]]:
        return [
            {
                "id": c.id,
                "title": c.title,
                "setting": c.setting,
                "stage": c.stage,
                "characters": len(c.character_ids),
                "archived": bool(c.state.get("archived")),
                "ruleset": c.ruleset,
            }
            for c in await self._store.campaigns(ctx)
        ]

    # ---------- making and growing a campaign ----------

    async def create(self, ctx: SessionContext, *, setting_id: str, title: str) -> int:
        setting = await self.library.get(ctx, setting_id)
        if not title.strip():
            raise CampaignError("A campaign needs a title.")
        if setting.ruleset == "traveller" and not setting.starter_hooks:
            # A Traveller campaign plays a published adventure from its first chapter.
            raise CampaignError(f"{setting.name} has no opening adventure to play.")
        return await self._store.add_campaign(
            ctx,
            setting=setting.id,
            title=title.strip(),
            state=new_state(setting),
            ruleset=setting.ruleset,
        )

    async def enrol(self, ctx: SessionContext, campaign_id: int, character_id: int) -> None:
        found, _ = await self._campaign(ctx, campaign_id)
        char = await self._store.character(ctx, character_id)
        if char is None:
            raise NotFoundError("There is no such character.")
        if char.ruleset != found.ruleset:
            raise CampaignError(
                f"{char.name} plays by other rules; a campaign enrolls its own ruleset's"
                " characters."
            )
        if found.ruleset == "traveller":
            # A Traveller is made on a rules pack, not for one setting, and is kept from one
            # adventure to the next (TRAVELLER_PLAN.md §4): Death Station's crew plays on.
            setting = await self.library.get(ctx, found.setting)
            if char.sheet.get("pack") != setting.rules_pack:
                raise CampaignError(
                    f"{char.name} was made with other rules than {setting.name} plays by."
                )
            try:
                playable(char.sheet)
            except NotPlayableError as exc:
                raise CampaignError(str(exc)) from None
            if char.sheet.get("dead"):
                raise CampaignError(f"{char.name} is dead.")
        elif char.sheet.get("setting") != found.setting:
            raise CampaignError(
                f"{char.name} was made for another setting; a campaign enrolls its own setting's"
                " characters."
            )
        elif char.sheet.get("dead") or len(char.sheet.get("trauma") or []) >= engine.TRAUMA_MAX:
            raise CampaignError(f"{char.name} is out of play.")
        await self._store.enrol(ctx, campaign_id, character_id)

    @_serial
    async def edit(
        self,
        ctx: SessionContext,
        campaign_id: int,
        *,
        title: str | None = None,
        archived: bool | None = None,
    ) -> None:
        """Rename or archive. An archived campaign stays readable and changes nothing else:
        archiving is the owner's shelf, not a rule of play."""
        _, state = await self._campaign(ctx, campaign_id)
        if title is not None and not title.strip():
            raise CampaignError("A campaign needs a title.")
        if archived is not None:
            state["archived"] = archived
        # One UPDATE, so a rename and an archive land together or not at all.
        await self._store.save_campaign(
            ctx, campaign_id, state=state if archived is not None else None, title=title
        )

    @_serial
    async def delete(self, ctx: SessionContext, campaign_id: int) -> None:
        try:
            gone = await self._store.delete_campaign(ctx, campaign_id)
        except CampaignBusyError as exc:
            raise ConflictError(str(exc)) from None
        if not gone:
            raise NotFoundError("There is no such campaign.")

    @_serial
    async def move_stage(
        self, ctx: SessionContext, campaign_id: int, stage: str, *, arc: int | None = None
    ) -> None:
        """Forward one stage at a time. The end stage starts by promoting one open thread to
        the main arc, which the end games then play out."""
        found, state = await self._campaign(ctx, campaign_id)
        if stage not in STAGES:
            raise CampaignError(f"A stage is one of {', '.join(STAGES)}.")
        now, to = STAGES.index(found.stage), STAGES.index(stage)
        if to <= now:
            raise ConflictError("A campaign only moves forward: early, then mid, then end.")
        if to != now + 1:
            raise CampaignError(f"Move to {STAGES[now + 1]} first.")
        if await self._unfinished(ctx, campaign_id):
            raise ConflictError("Finish or delete the game in play before changing stage.")
        if stage == "end":
            if arc is None:
                raise CampaignError("The end stage needs one open thread promoted to the arc.")
            thread = await self._thread(ctx, campaign_id, arc)
            if thread.status == "done":
                raise CampaignError("That thread is already closed.")
            await self._set_thread(ctx, campaign_id, arc, status="open", visibility="table")
            state["arc"] = {"thread_note_id": arc}
        elif arc is not None:
            raise CampaignError("Only the end stage takes an arc.")
        state["log"].append({"t": "stage", "stage": stage})
        await self._save(ctx, campaign_id, state)
        await self._store.save_campaign(ctx, campaign_id, stage=stage)

    # ---------- plot threads ----------

    @_serial
    async def add_thread(
        self,
        ctx: SessionContext,
        campaign_id: int,
        *,
        name: str,
        pitch: str,
        status: str = "proposed",
        game_id: int | None = None,
    ) -> int:
        """A long clock the campaign owns. The GM proposes them in mid games and the crew picks
        which to follow; a proposed thread is the GM's until chosen."""
        return await self._add_thread(
            ctx, campaign_id, name=name, pitch=pitch, status=status, game_id=game_id
        )

    async def _add_thread(
        self,
        ctx: SessionContext,
        campaign_id: int,
        *,
        name: str,
        pitch: str,
        status: str = "proposed",
        game_id: int | None = None,
    ) -> int:
        await self._campaign(ctx, campaign_id)
        if not name.strip() or not pitch.strip():
            raise CampaignError("A thread needs a name and a pitch.")
        if status not in THREAD_STATUSES[:2]:
            raise CampaignError("A new thread is proposed or open.")
        for t in await self.threads(ctx, campaign_id):
            if t.name.lower() == name.strip().lower():
                raise ConflictError(f"The campaign already has a thread {t.name!r}.")
        clock = engine.new_clock(name, THREAD_SEGMENTS).to_dict()
        body = {"name": name.strip(), "pitch": " ".join(pitch.split()), "clock": clock}
        try:
            return await self._store.add_note(
                ctx,
                campaign_id,
                kind="thread",
                body={**body, "status": status},
                game=game_id,
                visibility="table" if status == "open" else "gm",
            )
        except StoreError as exc:
            raise CampaignError(str(exc)) from None

    @_serial
    async def choose_thread(self, ctx: SessionContext, campaign_id: int, note_id: int) -> None:
        await self._choose(ctx, campaign_id, note_id)

    async def _choose(self, ctx: SessionContext, campaign_id: int, note_id: int) -> None:
        thread = await self._thread(ctx, campaign_id, note_id)
        if thread.status == "done":
            # No name: the id may be a thread only the GM has seen.
            raise ConflictError("That thread is already closed.")
        await self._set_thread(ctx, campaign_id, note_id, status="open", visibility="table")

    async def _set_thread(
        self,
        ctx: SessionContext,
        campaign_id: int,
        note_id: int,
        *,
        status: str | None = None,
        clock: dict[str, Any] | None = None,
        visibility: str | None = None,
    ) -> None:
        thread = await self._thread(ctx, campaign_id, note_id)
        body = {
            "name": thread.name,
            "pitch": thread.pitch,
            "clock": clock or thread.clock,
            "status": status or thread.status,
        }
        await self._store.save_note(ctx, note_id, body=body, visibility=visibility)

    @_serial
    async def shift_faction(
        self, ctx: SessionContext, campaign_id: int, faction: str, amount: int
    ) -> int:
        """A faction's standing with the crew, -3 (war) to +3 (allies). Returns the new value."""
        _, state = await self._campaign(ctx, campaign_id)
        key = slug(faction)
        if key not in state["factions"]:
            raise CampaignError(
                "No faction by that name. The factions are: " + ", ".join(state["factions"]) + "."
            )
        if amount == 0 or abs(amount) > 2:
            raise CampaignError("Standing moves by 1 or 2 at a time.")
        value = max(FACTION_MIN, min(FACTION_MAX, int(state["factions"][key]) + amount))
        state["factions"][key] = value
        state["log"].append({"t": "faction", "faction": key, "by": amount, "now": value})
        await self._save(ctx, campaign_id, state)
        return value

    # ---------- games ----------

    def _pick_plot(
        self,
        setting: Setting,
        kind: str,
        plot_id: str | None,
        state: dict[str, Any],
        arc_name: str | None = None,
    ) -> tuple[str, str, str, int, tuple[tuple[str, int], ...], Plot | None] | None:
        """(id, title, pitch, sessions, clocks, plot) for the next game, or None to improvise.
        Without an id, the first one not played yet; a starter is the setting's hook. An end
        game only plays a plot that closes the campaign's arc."""
        played = _played(state)
        if kind == "starter":
            hooks = setting.starter_hooks
            hook = next((h for h in hooks if h.id == plot_id), None) if plot_id else None
            if plot_id and hook is None:
                raise NotFoundError(f"{setting.name} has no starter {plot_id!r}.")
            hook = hook or next((h for h in hooks if h.id not in played), hooks[0])
            return hook.id, hook.title, hook.pitch, 1, hook.clocks, None
        plots = [p for p in setting.plots if p.kind == kind]
        if arc_name is not None:
            plots = [p for p in plots if p.thread and p.thread.name.lower() == arc_name.lower()]
        if plot_id:
            plot = next((p for p in plots if p.id == plot_id), None)
            if plot is None:
                raise NotFoundError(
                    f"{setting.name} has no {kind} plot {plot_id!r}"
                    + (" for this arc." if arc_name is not None else ".")
                )
        else:
            plot = next((p for p in plots if p.id not in played), None)
        if plot is None:
            return None
        return plot.id, plot.title, plot.pitch, plot.sessions, plot.clocks, plot

    @_serial
    async def build_game(
        self,
        ctx: SessionContext,
        maker: GameMaker,
        campaign_id: int,
        *,
        kind: str,
        gm_persona: str,
        seats: list[dict[str, Any]],
        plot: str | None = None,
        title: str | None = None,
    ) -> int:
        """The next game, from the campaign's stage and state, made through thread B's
        `create_game`. Returns its id."""
        found, state = await self._campaign(ctx, campaign_id)
        if kind not in KINDS_BY_STAGE[found.stage]:
            raise CampaignError(
                f"The {found.stage} stage plays " + " or ".join(KINDS_BY_STAGE[found.stage]) + "."
            )
        if await self._unfinished(ctx, campaign_id):
            raise ConflictError("A game in this campaign is still being played.")
        setting = await self.library.get(ctx, found.setting)
        arc_id = state["arc"].get("thread_note_id")
        if kind == "end" and arc_id is None:
            raise CampaignError("The end stage has no arc yet.")
        arc_name = None
        if kind == "end":
            arc_name = (await self._thread(ctx, campaign_id, int(arc_id))).name
        picked = self._pick_plot(setting, kind, plot, state, arc_name)
        if picked is None and not (title and title.strip()):
            raise CampaignError(
                f"{setting.name} has no unplayed {kind} plot; give the game a title to improvise."
            )
        game_title = (title or "").strip() or (picked[1] if picked else "")
        try:
            game_id = await maker.create_game(
                ctx, campaign_id, kind=kind, title=game_title, gm_persona=gm_persona, seats=seats
            )
        except CampaignError:
            raise
        except ValueError as exc:
            # create_game's refusals (a bad seat, persona or kind) are ValueErrors: StoreError,
            # RuleError or B's own. Anything else is a real fault and stays a 500.
            raise CampaignError(str(exc)) from None
        # Threads only once the game exists, so a refused game reveals no hidden thread.
        threads: list[int] = []
        if kind == "end":
            threads.append(int(arc_id))
        elif kind == "mid" and picked is not None and picked[5] is not None and picked[5].thread:
            threads.append(await self._ensure_thread(ctx, campaign_id, picked[5]))
        # Re-read: create_game may have written the campaign, and this must not undo that.
        _, state = await self._campaign(ctx, campaign_id)
        state["plays"][str(game_id)] = {
            "kind": kind,
            "plot": picked[0] if picked else None,
            "threads": threads,
            "sessions_planned": picked[3] if picked else (1 if kind == "one_off" else 2),
            "closed": False,
        }
        state["downtime"] = {"open": False, "after_game": None, "used": {}}
        state["log"].append({"t": "game", "game_id": game_id, "kind": kind})
        await self._save(ctx, campaign_id, state)
        source = setting.source(picked[0]) if picked else None
        if source is not None and source.cast:
            await self._seed_cast(ctx, campaign_id, game_id, setting.cast_of(source))
        return game_id

    async def _seed_cast(
        self, ctx: SessionContext, campaign_id: int, game_id: int, cast: tuple[CastMember, ...]
    ) -> None:
        """A plot's recurring people join the campaign's NPC roster as the GM's own `npc_add`
        would write them, once: a cast member already there (met in an earlier game, or added
        by the GM under the same name) keeps what play has made of them. One with nothing
        `known` gets only the GM's row, so the table does not see a name before meeting it."""
        have = {str(n.body.get("npc")) for n in await self._store.notes(ctx, campaign_id, "npc")}
        for c in cast:
            key = npc_key(c.name)
            if key in have:
                continue
            have.add(key)
            # A faction can be a secret (a mole's real masters), so it stays on the GM's row.
            common = {"npc": key, "name": c.name, "from_pack": True}
            hidden = {**common, "faction": c.faction, "wants": c.wants}
            if c.notes:
                hidden["notes"] = c.notes
            await self._store.add_note(ctx, campaign_id, kind="npc", body=hidden, game=game_id)
            if c.known:
                await self._store.add_note(
                    ctx,
                    campaign_id,
                    kind="npc",
                    visibility="table",
                    body={**common, "known": c.known},
                    game=game_id,
                )

    async def _ensure_thread(self, ctx: SessionContext, campaign_id: int, plot: Plot) -> int:
        assert plot.thread is not None
        for t in await self.threads(ctx, campaign_id):
            if t.name.lower() == plot.thread.name.lower():
                if t.status == "proposed":
                    await self._choose(ctx, campaign_id, t.id)
                return t.id
        return await self._add_thread(
            ctx, campaign_id, name=plot.thread.name, pitch=plot.thread.pitch, status="open"
        )

    async def brief(self, ctx: SessionContext, campaign_id: int, game_id: int) -> dict[str, Any]:
        """What thread B seeds a new game with: its stage and kind, the plot, the opening
        clocks (the plot's own and a copy of each thread clock it carries, marked with
        `thread_note_id`), the story so far and the open threads."""
        found, state = await self._campaign(ctx, campaign_id)
        setting = await self.library.get(ctx, found.setting)
        play = state["plays"].get(str(game_id))
        if play is None:
            # A game made by B's own route, not through `build_game`: no plot, no threads.
            game = await self._store.game(ctx, game_id)
            if game is None or game.campaign_id != campaign_id:
                raise NotFoundError("This campaign has no such game.")
            play = _bare_play(game.kind)
        plot = None
        clocks: list[dict[str, Any]] = []
        plot_id = play.get("plot")
        source = setting.source(plot_id)
        if source is not None:
            plot = {"id": source.id, "title": source.title, "pitch": source.pitch}
            clocks += [
                {"name": n, "segments": s, "filled": 0, "thread_note_id": None}
                for n, s in source.clocks
            ]
        for note_id in play.get("threads") or []:
            try:
                thread = await self._thread(ctx, campaign_id, int(note_id))
            except NotFoundError:
                continue
            clock = {"segments": THREAD_SEGMENTS, "filled": 0, **thread.clock}
            clocks.append(
                {
                    "name": thread.name,
                    "segments": int(clock["segments"]),
                    "filled": int(clock["filled"]),
                    "thread_note_id": thread.id,
                }
            )
        open_threads = [
            {"id": t.id, "name": t.name, "pitch": t.pitch}
            for t in await self.threads(ctx, campaign_id, table_only=True)
            if t.status == "open"
        ]
        return {
            "stage": found.stage,
            "kind": play["kind"],
            "sessions_planned": play["sessions_planned"],
            "plot": plot,
            # The plot's own secrets, for the GM's sheet only: never `plot`, which the table's
            # side questions read.
            "plot_notes": source.gm_notes if source is not None else "",
            "private": setting.private,
            "clocks": [{"id": f"c{i}", **c} for i, c in enumerate(clocks, start=1)],
            "story_so_far": _earlier(state) + _recent(state),
            "threads": open_threads,
            "factions": state["factions"],
            "ship": state.get("ship"),
        }

    async def story_to_fold(
        self, ctx: SessionContext, campaign_id: int
    ) -> tuple[str, list[str], int, bool] | None:
        """The campaign's oldest summaries past the brief's count, with the earlier layer they
        fold into (`TRAVELLER_TABLE_MEMORY_PLAN.md` §4): (earlier text, the summaries as they
        read in a prompt, how many the new layer will cover, whether any came from a guest's
        table). None when there is nothing to fold."""
        _, state = await self._campaign(ctx, campaign_id)
        summaries = state["summaries"]
        earlier = state.get("story_earlier") or {}
        done = int(earlier.get("through") or 0)
        upto = len(summaries) - STORY_SO_FAR
        if upto <= done:
            return None
        pending = summaries[done:upto]
        guest = bool(earlier.get("from_guest_table")) or any(
            s.get("from_guest_table") for s in pending
        )
        return note_text(earlier, "text"), [note_text(s, "text") for s in pending], upto, guest

    @_serial
    async def save_fold(
        self, ctx: SessionContext, campaign_id: int, text: str, through: int, guest: bool
    ) -> bool:
        """Keep a fold unless another one already covered as much, since the model call ran
        outside the lock."""
        _, state = await self._campaign(ctx, campaign_id)
        earlier = state.get("story_earlier") or {}
        if int(earlier.get("through") or 0) >= through or not text.strip():
            return False
        layer: dict[str, Any] = {"text": text.strip()[:FOLD_MAX], "through": through}
        if guest:
            # Any guest-steered summary in the fold makes the whole fold read fenced.
            layer["from_guest_table"] = True
        state["story_earlier"] = layer
        await self._save(ctx, campaign_id, state)
        return True

    @_serial
    async def after_game(self, ctx: SessionContext, campaign_id: int, game_id: int) -> None:
        """Thread B calls this once a game ends, after saving its sheets and status: the ship
        (with its credits and heat) and the thread clocks come back to the campaign, the
        game's summary joins the story so far, and downtime opens. A one-off moves no thread
        (plan §6). Safe to call twice."""
        _, state = await self._campaign(ctx, campaign_id)
        game = await self._store.game(ctx, game_id)
        if game is None or game.campaign_id != campaign_id:
            raise NotFoundError("This campaign has no such game.")
        if game.status != "done":
            # Closing early would make the real end a no-op and lose its write-back.
            raise ConflictError("Only a game that has ended comes back to the campaign.")
        play = state["plays"].setdefault(str(game_id), _bare_play(game.kind))
        if play.get("closed"):
            return
        gstate = game.state or {}
        if game.ruleset == "traveller":
            kept = traveller_ship.clean(gstate.get("ship"))
            if kept is not None:
                state["ship"] = kept
            state["worlds"] = traveller_ship.merge_worlds(state.get("worlds"), gstate.get("worlds"))
        elif isinstance(gstate.get("ship"), dict) and gstate["ship"]:
            try:
                state["ship"] = Ship.from_dict(gstate["ship"]).to_dict()
            except (KeyError, TypeError, ValueError):
                state["log"].append({"t": "warning", "game_id": game_id, "what": "bad ship"})
        if game.kind != "one_off":
            await self._thread_clocks(ctx, campaign_id, play, gstate, state)
        text = next(
            (
                str(e.get("summary") or "")
                for e in reversed(game.transcript or [])
                if isinstance(e, dict) and e.get("t") == "end"
            ),
            "",
        ) or str((gstate.get("scene") or {}).get("summary_so_far") or "")
        if text.strip():
            # A guest may have steered the GM's last word, and the summary is read back in
            # every later game's prompt, so it is tagged to read fenced there (§3b).
            summary = {"game_id": game_id, "text": text.strip()}
            if had_guest(gstate):
                summary["from_guest_table"] = True
            state["summaries"].append(summary)
        play["closed"] = True
        # Downtime is a Forged in the Dark rule; a Traveller game's gap is played, not taken.
        state["downtime"] = {
            "open": game.ruleset == "fitd",
            "after_game": game_id,
            "used": {},
        }
        state["log"].append({"t": "end", "game_id": game_id})
        await self._save(ctx, campaign_id, state)

    async def _thread_clocks(
        self,
        ctx: SessionContext,
        campaign_id: int,
        play: dict[str, Any],
        gstate: dict[str, Any],
        state: dict[str, Any],
    ) -> None:
        carried = {int(t) for t in play.get("threads") or []}
        for clock in gstate.get("clocks") or []:
            note_id = clock.get("thread_note_id") if isinstance(clock, dict) else None
            # Only a thread this game was built to carry: a clock the game marked with any
            # other id (another campaign's, or a typo) must not move it.
            if note_id is None or int(note_id) not in carried:
                continue
            try:
                thread = await self._thread(ctx, campaign_id, int(note_id))
            except NotFoundError:
                # A thread deleted mid-game must not block the rest of the write-back forever.
                state["log"].append({"t": "warning", "what": "thread gone", "note": note_id})
                continue
            segments = int(thread.clock.get("segments") or THREAD_SEGMENTS)
            # A thread clock only moves forward between games; the engine never un-ticks.
            filled = max(int(thread.clock.get("filled") or 0), int(clock.get("filled") or 0))
            filled = min(segments, filled)
            done = filled >= segments
            await self._set_thread(
                ctx,
                campaign_id,
                thread.id,
                clock={**thread.clock, "segments": segments, "filled": filled},
                status="done" if done else None,
            )
            if done and state["arc"].get("thread_note_id") == thread.id:
                state["arc"] = {**state["arc"], "closed": True}

    # ---------- downtime and advancement ----------

    @_serial
    async def downtime(
        self,
        ctx: SessionContext,
        campaign_id: int,
        character_id: int,
        action: str,
        opts: dict[str, Any],
    ) -> dict[str, Any]:
        """One downtime action between games: two per character per gap (SRD)."""
        found, state = await self._campaign(ctx, campaign_id)
        if found.ruleset != "fitd":
            raise CampaignError("Downtime actions are the dice-pool game's; Traveller has none.")
        if character_id not in found.character_ids:
            raise NotFoundError("That character is not in this campaign.")
        if await self._unfinished(ctx, campaign_id):
            raise ConflictError("Downtime is between games, and a game is still being played.")
        if not state["downtime"].get("open"):
            raise ConflictError("Downtime opens when a game ends.")
        if self._left(state, character_id) <= 0:
            raise ConflictError(f"Each character takes {engine.DOWNTIME_ACTIONS} actions a gap.")
        try:
            kind = engine.Downtime(action)
        except ValueError:
            raise CampaignError(
                "Downtime is one of: " + ", ".join(d.value for d in engine.Downtime) + "."
            ) from None
        row = await self._store.character(ctx, character_id)
        if row is None:
            raise NotFoundError("There is no such character.")
        char = Character.from_dict(row.sheet)
        if char.out:
            raise CampaignError(f"{char.name} is out of play.")
        ship = _ship(state)
        try:
            result = await self._do(ctx, found, state, char, character_id, ship, kind, opts)
        except RuleError as exc:
            raise CampaignError(str(exc)) from None
        state["ship"] = ship.to_dict()
        used = state["downtime"]["used"]
        used[str(character_id)] = int(used.get(str(character_id), 0)) + 1
        entry = {"t": "downtime", "character_id": character_id, "action": kind.value, **result}
        state["log"].append(entry)
        await self._store.save_character(ctx, character_id, sheet=_merge_sheet(row.sheet, char))
        await self._save(ctx, campaign_id, state)
        return {**entry, "left": self._left(state, character_id), "sheet": char.to_dict()}

    async def _do(
        self,
        ctx: SessionContext,
        found: Any,
        state: dict[str, Any],
        char: Character,
        character_id: int,
        ship: Ship,
        kind: engine.Downtime,
        opts: dict[str, Any],
    ) -> dict[str, Any]:
        rng = self._rng
        if kind is engine.Downtime.TRAIN:
            track = str(opts.get("track") or "")
            ready = engine.train(char, track)
            return {"track": track, "xp": char.xp[track], "advance_ready": ready}
        if kind is engine.Downtime.VICE:
            dice, cleared, over = engine.indulge_vice(char, rng)
            return {**_dice(dice), "cleared": cleared, "overindulged": over}
        if kind is engine.Downtime.REDUCE_HEAT:
            act = str(opts.get("action_used") or "")
            dice = engine.roll(char.rating(act), rng)
            return {**_dice(dice), "heat_cut": engine.reduce_heat(ship, dice), "heat": ship.heat}
        if kind is engine.Downtime.ACQUIRE:
            asset = " ".join(str(opts.get("asset") or "").split())[:ASSET_MAX_CHARS]
            cost = opts.get("cost")
            if not asset:
                raise RuleError("Name the asset to acquire.")
            if isinstance(cost, bool) or not isinstance(cost, int):
                raise RuleError("An asset costs a whole number of credits.")
            engine.spend(ship, cost)
            state["assets"].append({"name": asset, "by": char.name, "cost": cost})
            return {"asset": asset, "cost": cost, "credits": ship.credits}
        if kind is engine.Downtime.PROJECT:
            name = " ".join(str(opts.get("project") or "").split())[:ASSET_MAX_CHARS]
            if not name:
                raise RuleError("Name the project.")
            act = str(opts.get("action_used") or "")
            rating = char.rating(act)
            clock = state["projects"].get(name)
            if clock is None:
                segments = opts.get("segments", PROJECT_SEGMENTS)
                if isinstance(segments, bool) or not isinstance(segments, int):
                    raise RuleError("A project's clock has 4, 6, 8 or 12 segments.")
                made = engine.new_clock(name, segments)
            else:
                made = engine.Clock.from_dict(clock)
            if made.complete:
                raise RuleError(f"The project {name!r} is already done.")
            dice = engine.roll(rating, rng)
            ticked = engine.tick(made, engine.progress_ticks(dice))
            state["projects"][name] = made.to_dict()
            return {**_dice(dice), "project": name, "ticked": ticked, "clock": made.to_dict()}
        # Recover: the crew's best medic treats, rolling Patch, on a 4-segment healing clock.
        crew = await self._characters(ctx, found.character_ids)
        pool = max(
            [Character.from_dict(c.sheet).rating("patch") for c in crew if not c.sheet.get("dead")]
            or [0]
        )
        key = str(character_id)
        raw = state["healing"].get(key)
        clock = (
            engine.Clock.from_dict(raw) if raw else engine.new_clock("Healing", HEALING_SEGMENTS)
        )
        dice = engine.roll(pool, rng)
        ticked = engine.tick(clock, engine.progress_ticks(dice)) if not clock.complete else 0
        healed = clock.complete
        if healed:
            engine.heal(char)
            clock = engine.new_clock("Healing", HEALING_SEGMENTS)
        state["healing"][key] = clock.to_dict()
        return {**_dice(dice), "ticked": ticked, "healed": healed, "harm": char.to_dict()["harm"]}

    @_serial
    async def advance(
        self,
        ctx: SessionContext,
        character_id: int,
        *,
        action: str | None = None,
        ability: str | None = None,
    ) -> dict[str, Any]:
        """Spend a full experience track: an attribute's on one action dot, the playbook's on a
        special ability the setting's playbook offers."""
        if (action is None) == (ability is None):
            raise CampaignError("Advance one action or one ability.")
        row = await self._store.character(ctx, character_id)
        if row is None:
            raise NotFoundError("There is no such character.")
        if row.ruleset != "fitd":
            raise CampaignError("Advances are the dice-pool game's; a Traveller grows by play.")
        for camp in await self._store.campaigns(ctx):
            if character_id in camp.character_ids and await self._unfinished(ctx, camp.id):
                # The game's end writes its sheet back over this one, so wait for it.
                raise ConflictError(f"{row.name} is in a game that is still being played.")
        char = Character.from_dict(row.sheet)
        try:
            if action is not None:
                engine.advance_action(char, action)
            else:
                setting = await self.library.get(ctx, str(row.sheet.get("setting") or ""))
                try:
                    allowed = setting.playbook(char.playbook).abilities
                except SettingError as exc:
                    raise CampaignError(str(exc)) from None
                engine.advance_playbook(char, str(ability), allowed)
        except RuleError as exc:
            raise CampaignError(str(exc)) from None
        sheet = _merge_sheet(row.sheet, char)
        await self._store.save_character(ctx, character_id, sheet=sheet)
        return sheet

    # ---------- recap ----------

    async def recap(self, ctx: SessionContext, campaign_id: int) -> dict[str, Any]:
        """The story so far as the table knows it: never a GM-only note or thread."""
        found, state = await self._campaign(ctx, campaign_id)
        setting = await self.library.get(ctx, found.setting)
        games = {g.id: g for g in await self._store.games(ctx, campaign_id)}
        chars = await self._characters(ctx, found.character_ids)
        return {
            "id": found.id,
            "title": found.title,
            "setting_name": setting.name,
            "stage": found.stage,
            "story": [
                {
                    "game_id": s["game_id"],
                    "title": games[s["game_id"]].title if s["game_id"] in games else "",
                    "kind": games[s["game_id"]].kind if s["game_id"] in games else "",
                    "text": s["text"],
                }
                for s in state["summaries"]
            ],
            "games": [
                {
                    "id": g.id,
                    "kind": g.kind,
                    "title": g.title,
                    "status": g.status,
                    "sessions": g.sessions,
                }
                for g in sorted(games.values(), key=lambda g: g.id)
            ],
            "threads": [t.to_dict() for t in await self.threads(ctx, campaign_id, table_only=True)],
            "crew": [
                {
                    "id": c.id,
                    "name": c.name,
                    "playbook": c.sheet.get("playbook"),
                    "trauma": c.sheet.get("trauma") or [],
                    "abilities": c.sheet.get("abilities") or [],
                    "dead": bool(c.sheet.get("dead")),
                }
                for c in chars
            ],
            "ship": state.get("ship"),
            "factions": state["factions"],
        }

    # ---------- a character's campaign log ----------

    async def character_log(
        self, ctx: SessionContext, campaign_id: int, character_id: int
    ) -> list[dict[str, Any]]:
        """What the character has noted in this campaign, oldest first."""
        log = await self._store.campaign_log(ctx, campaign_id, character_id)
        if log is None:
            raise NotFoundError("That character isn't in this campaign.")
        return log

    async def add_character_log(
        self, ctx: SessionContext, campaign_id: int, character_id: int, text: str
    ) -> list[dict[str, Any]]:
        if not text.strip():
            raise CampaignError("A log entry needs some words.")
        entry = log_entry(text, by="owner")
        if not await self._store.add_log(ctx, campaign_id, character_id, entry):
            raise NotFoundError("That character isn't in this campaign.")
        return await self.character_log(ctx, campaign_id, character_id)

    async def edit_character_log(
        self,
        ctx: SessionContext,
        campaign_id: int,
        character_id: int,
        index: int,
        *,
        was: str,
        text: str | None,
    ) -> list[dict[str, Any]]:
        """Rewrite one entry, or drop it when `text` is None or blank. `was` is the entry's text
        as the screen showed it: a seat may have added lines (or the cap dropped the oldest)
        since, so an index alone could land on the wrong entry."""
        log = await self.character_log(ctx, campaign_id, character_id)
        if not 0 <= index < len(log) or log[index].get("text") != was:
            raise ConflictError("The log has changed since you opened it; reload it.")
        new = list(log)
        if text is None or not text.strip():
            del new[index]
        else:
            new[index] = {**log[index], "text": log_entry(text, by="owner")["text"]}
        if not await self._store.save_log(ctx, campaign_id, character_id, new, seen=log):
            raise ConflictError("The log has changed since you opened it; reload it.")
        return new


def _earlier(state: dict[str, Any]) -> list[str]:
    """The folded layer of the oldest games, first in the story so far; nothing before a fold.
    A fold covers only summaries past the brief's own count, so it never repeats them."""
    earlier = state.get("story_earlier") or {}
    if not earlier.get("text"):
        return []
    return [f"Earlier, in short: {note_text(earlier, 'text')}"]


def _recent(state: dict[str, Any]) -> list[str]:
    """The games after the fold: the last `STORY_SO_FAR`, or more while a fold lags behind, so
    no game falls between the layer and the recent ones."""
    summaries = state["summaries"]
    done = int((state.get("story_earlier") or {}).get("through") or 0)
    start = max(0, min(done, len(summaries) - STORY_SO_FAR))
    return [note_text(s, "text") for s in summaries[start:]]


def setting_view(setting: Setting) -> dict[str, Any]:
    """A setting as the owner's screens see it: never the GM's hidden notes."""
    return {
        "id": setting.id,
        "name": setting.name,
        "premise": setting.premise,
        "private": setting.private,
        "credit": setting.credit,
        "ruleset": setting.ruleset,
        "rules_pack": setting.rules_pack,
        "ship": {"name": setting.ship_name, "systems": setting.ship_systems},
        "playbooks": [
            {"name": p.name, "blurb": p.blurb, "abilities": list(p.abilities)}
            for p in setting.playbooks
        ],
        "factions": [{"name": f.name, "about": f.about} for f in setting.factions],
        "places": [{"name": p.name, "about": p.about} for p in setting.places],
        "starters": [
            {"id": h.id, "title": h.title, "pitch": h.pitch} for h in setting.starter_hooks
        ],
        "plots": [
            {"id": p.id, "kind": p.kind, "title": p.title, "pitch": p.pitch, "sessions": p.sessions}
            for p in setting.plots
        ],
    }
