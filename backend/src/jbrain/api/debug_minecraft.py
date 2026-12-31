"""`/api/debug/minecraft/*` — the assistant's handle on the Minecraft server.

docs/plans/MINECRAFT_BEDROCK_PLAN.md §3a. The owner has no terminal, so setting up and
debugging the Bedrock server runs through a debug token: lifecycle through the
supervisor (the only holder of the docker socket), everything else through the
sidecar's own control surface (`deploy/minecraft/server.py`).

"Full control" here means the GAME server, never the box: there is no route to a shell,
`docker exec`, or a file path. The console refuses `stop` and `save …`, which have
routes of their own that do them safely, and a world copy never leaves the box over a
token — snapshots are listed, not downloaded, the same rule as `/debug/backup`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal, cast

from fastapi import APIRouter, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain import model_calls
from jbrain.api.deps import DebugDep, SettingsDep
from jbrain.api.minecraft import WORLD_JOB_TIMEOUT_S
from jbrain.config import Settings
from jbrain.minecraft import bot as mc_bot
from jbrain.minecraft import botbrain, markers, routine, scans, timelapse, timeline, travel, visited
from jbrain.minecraft import client as mc
from jbrain.minecraft import textures as mc_textures
from jbrain.storage import BlobStore

router = APIRouter(prefix="/debug/minecraft")

SERVICE = mc.SERVICE
SIDECAR_TIMEOUT_S = mc.SIDECAR_TIMEOUT_S
SNAPSHOT_TIMEOUT_S = mc.SNAPSHOT_TIMEOUT_S
_sidecar = mc.call
# A push writes the scripts and waits up to 5 s for the console's reload; a reset may
# first look up the running build's API pins, up to 15 s cold.
PUSH_TIMEOUT_S = 30.0
_container = mc.container
_lifecycle = mc.lifecycle


@router.get("")
async def minecraft_status(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, Any]:
    """Everything worth knowing in one call: the container as docker sees it, and the
    game server as the wrapper sees it (state, version, players, effective
    properties). The two disagree in useful ways — a running container whose server
    is still downloading, or a stopped one — so both are returned, never merged."""
    request.state.debug_detail = "minecraft status"
    container = await _container(request, settings)
    server: dict[str, Any] | None = None
    server_error: str | None = None
    if container and container.get("state") == "running":
        try:
            server = await _sidecar(settings, "GET", "/status")
        except HTTPException as exc:
            server_error = str(exc.detail)
    return {"container": container, "server": server, "server_error": server_error}


@router.post("/start", status_code=202)
async def minecraft_start(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, str]:
    request.state.debug_detail = "minecraft start"
    await _lifecycle(request, settings, "start")
    return {"service": SERVICE, "action": "start"}


@router.post("/stop", status_code=202)
async def minecraft_stop(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, str]:
    """Stop the container. Docker's stop honors the service's `stop_grace_period`, and
    the wrapper turns the SIGTERM into a console `stop` that saves the world first."""
    request.state.debug_detail = "minecraft stop"
    await _lifecycle(request, settings, "stop")
    return {"service": SERVICE, "action": "stop"}


@router.post("/restart", status_code=202)
async def minecraft_restart(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, str]:
    """Stop, then start — NOT the supervisor's `/restart`, whose docker restart passes a
    fixed 10 s timeout and can kill the server mid-save; a stop honors the 60 s grace
    period the compose service sets. Property edits (`PUT /properties`) apply here."""
    request.state.debug_detail = "minecraft restart"
    await _lifecycle(request, settings, "stop")
    await _lifecycle(request, settings, "start")
    return {"service": SERVICE, "action": "restart"}


@router.get("/logs")
async def minecraft_logs(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    tail: Annotated[int, Query(ge=1, le=5000)] = 200,
) -> dict[str, Any]:
    """The game server's console as the wrapper recorded it (with sequence numbers, so a
    poll can ask "what is new since"). For a container that will not start, read
    `/debug/logs/minecraft` instead — that is docker's log, which outlives the wrapper."""
    request.state.debug_detail = f"minecraft logs (tail {tail})"
    return await _sidecar(settings, "GET", "/logs", params={"tail": tail})


class ConsoleIn(BaseModel):
    command: str = Field(min_length=1, max_length=2000)
    # How long to collect the reply; a `locate` can take several seconds.
    wait_s: float = Field(default=3.0, ge=0.5, le=20.0)


@router.post("/console")
async def minecraft_console(
    body: ConsoleIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Run one console command and return what the server printed in reply.

    Game-scoped: anything the BDS console accepts, except `stop` and `save …`, which
    the wrapper refuses because each has a safer route (`/stop`, `/snapshot`)."""
    request.state.debug_detail = f"minecraft console: {body.command[:120]}"
    return await _sidecar(
        settings,
        "POST",
        "/command",
        json={"command": body.command, "wait_s": body.wait_s},
        timeout_s=body.wait_s + SIDECAR_TIMEOUT_S,
    )


class SnapshotIn(BaseModel):
    label: str = Field(default="", max_length=40)


@router.post("/snapshot")
async def minecraft_snapshot(
    body: SnapshotIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """A hot backup of the running world (`save hold` → `save query` → copy → `save
    resume`), kept on the box as a `.mcworld`. Returns its name and size, never its
    bytes."""
    request.state.debug_detail = f"minecraft snapshot {body.label}".strip()
    return await _sidecar(
        settings, "POST", "/snapshot", json={"label": body.label}, timeout_s=SNAPSHOT_TIMEOUT_S
    )


@router.get("/snapshots")
async def minecraft_snapshots(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    request.state.debug_detail = "minecraft snapshots"
    return await _sidecar(settings, "GET", "/snapshots")


@router.get("/properties")
async def minecraft_properties(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    request.state.debug_detail = "minecraft properties"
    return await _sidecar(settings, "GET", "/properties")


class PropertiesIn(BaseModel):
    # server.properties keys -> value; null removes an override. Applies on restart.
    set: dict[str, str | None]


@router.put("/properties")
async def minecraft_set_properties(
    body: PropertiesIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Override server.properties keys on top of the compose defaults (for example
    `transport` to try `nethernet`, or `allow-list`). Ports are pinned and refused.
    Takes effect at the next `/restart`."""
    request.state.debug_detail = f"minecraft properties {sorted(body.set)}"
    return await _sidecar(settings, "POST", "/properties", json={"set": body.set})


@router.get("/version")
async def minecraft_version(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    refresh: bool = False,
) -> dict[str, Any]:
    """Running BDS version against Mojang's latest (cached for hours by the wrapper;
    `refresh=true` asks Mojang now)."""
    request.state.debug_detail = f"minecraft version (refresh={refresh})"
    return await _sidecar(settings, "GET", "/version", params={"refresh": int(refresh)})


@router.post("/update", status_code=202)
async def minecraft_update(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, Any]:
    """Back up, install the latest BDS, restart — the card's Update server. Runs in the
    background; poll `GET /minecraft` (its `server.update`). A failed backup installs
    nothing. 409 while one is already running."""
    request.state.debug_detail = "minecraft update server"
    return await _sidecar(settings, "POST", "/update")


class ProbePackIn(BaseModel):
    install: bool = True


@router.post("/probe-pack")
async def minecraft_probe_pack(
    body: ProbePackIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Install (or remove) the bundled M0 probe behavior pack in the active world and
    restart the server so it loads. Its findings are `[jbrain-probe]` lines in
    `GET /minecraft/logs`. The pack is shipped in the image; nothing is uploaded."""
    request.state.debug_detail = f"minecraft probe pack install={body.install}"
    return await _sidecar(
        settings, "POST", "/probe-pack", json={"install": body.install}, timeout_s=120
    )


# Read-only views of the world slots and the travel log (§3a, M2/M3, T1), so setting up
# and debugging them doesn't need the owner's phone. Changing the owner's worlds stays
# owner-only; the token can only make, reset and empty its own test worlds (§SW4), and
# flip the Power Pack switch (below) until the PWA has it.
_SLOT = r"^slot\d+$"


@router.get("/worlds")
async def minecraft_worlds(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, Any]:
    request.state.debug_detail = "minecraft worlds"
    return await _sidecar(settings, "GET", "/worlds")


@router.get("/worlds/{slot}/rules")
async def minecraft_world_rules(
    slot: Annotated[str, Path(pattern=_SLOT)],
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    request.state.debug_detail = f"minecraft rules {slot}"
    return await _sidecar(settings, "GET", f"/worlds/{slot}/rules")


class PowerPackIn(BaseModel):
    on: bool


@router.put("/worlds/{slot}/power-pack")
async def minecraft_power_pack(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: PowerPackIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """The world's "Power Pack keeps inventory" switch (§M10) — the one owner-world
    setting this token may change, because until the PWA has its toggle this is how the
    owner, with no terminal, turns it on or off. It changes a game rule, never the
    world's contents, and off puts keepInventory back to the owner's choice (or
    vanilla's off)."""
    request.state.debug_detail = f"minecraft power pack {slot} on={body.on}"
    return await _sidecar(settings, "POST", f"/worlds/{slot}/power-pack", json={"on": body.on})


@router.put("/worlds/{slot}/power-pack-transport")
async def minecraft_power_pack_transport(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: PowerPackIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """The world's "Power Pack teleport" switch (§M10), on by default — beside the
    keep-inventory switch for the same reason: until the PWA has its toggle, this is how
    the owner, with no terminal, turns transport on request off or on. It changes no
    rule and nothing in the world; off, the pack refuses every trip."""
    request.state.debug_detail = f"minecraft power pack transport {slot} on={body.on}"
    return await _sidecar(
        settings, "POST", f"/worlds/{slot}/power-pack-transport", json={"on": body.on}
    )


class TestWorldIn(BaseModel):
    seed: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=40)
    wreck: bool = True


class TestResetIn(BaseModel):
    mode: Literal["same_seed", "new_seed", "empty"]
    seed: str | None = Field(default=None, max_length=64)
    wreck: bool = True


async def _slot(settings: Settings, slot: str) -> dict[str, Any]:
    worlds = await _sidecar(settings, "GET", "/worlds")
    rec = next((s for s in worlds.get("slots", []) if s.get("id") == slot), None)
    if rec is None:
        raise HTTPException(404, f"no such slot: {slot}")
    return rec


async def _nobody_on(settings: Settings, what: str) -> None:
    # A load or a reset of the loaded world restarts the server, which would put the
    # owner's family out of the game for a test.
    status = await _sidecar(settings, "GET", "/status")
    # The bot is listed as a player (map, travel log) but is no one to put out.
    names = [str(p.get("name", "")) for p in status.get("players") or [] if not p.get("bot")]
    if names:
        raise HTTPException(409, f"{', '.join(names)} on the server — not {what} now")


@router.post("/test-worlds/{slot}")
async def minecraft_make_test_world(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: TestWorldIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """Make a test world from `seed` in an empty slot, marked `test`. It's generated
    (and its crash site built, while `wreck`) the first time it loads."""
    request.state.debug_detail = f"minecraft test world {slot} seed {body.seed}"
    rec = await _slot(settings, slot)
    if rec.get("exists") or rec.get("name") or rec.get("seed"):
        raise HTTPException(409, f"{slot} holds {rec.get('name') or 'a world'} — not a free slot")
    return await _sidecar(
        settings,
        "POST",
        f"/worlds/{slot}/create",
        json={
            "name": body.name or f"Test {body.seed}"[:40],
            "seed": body.seed,
            "wreck": body.wreck,
            "test": True,
        },
    )


@router.post("/test-worlds/{slot}/reset")
async def minecraft_reset_test_world(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: TestResetIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """Regenerate a test world (same or new seed) or empty its slot. Only a world this
    API made, and the owner hasn't since taken over, can be reset here."""
    request.state.debug_detail = f"minecraft reset test world {slot} {body.mode}"
    rec = await _slot(settings, slot)
    if not rec.get("test"):
        raise HTTPException(409, f"{rec.get('name') or slot} isn't a test world — owner-only")
    if rec.get("active"):
        await _nobody_on(settings, "resetting the loaded world")
    return await _sidecar(
        settings,
        "POST",
        f"/worlds/{slot}/reset",
        json={"mode": body.mode, "seed": body.seed, "wreck": body.wreck, "test": True},
        timeout_s=WORLD_JOB_TIMEOUT_S,
    )


class ExperimentsIn(BaseModel):
    # Only on: the game can't turn an experiment off, so neither can this route.
    beta_apis: Literal[True]


@router.post("/worlds/{slot}/experiments")
async def minecraft_world_experiments(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: ExperimentsIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """Turn the Beta APIs experiment on in a test world (docs/plans/MINECRAFT_BOT_PLAN.md
    §B0) so the bot's SimulatedPlayer can load. The owner said yes for test worlds only,
    and it is permanent for the world, so an owner world is refused here and again by
    the wrapper, which also backs the world up first and refuses the loaded world while
    it runs."""
    request.state.debug_detail = f"minecraft beta apis on {slot}"
    rec = await _slot(settings, slot)
    if not rec.get("test"):
        raise HTTPException(409, f"{rec.get('name') or slot} isn't a test world — owner-only")
    return await _sidecar(
        settings,
        "POST",
        f"/worlds/{slot}/experiments",
        json={"beta_apis": body.beta_apis},
        timeout_s=WORLD_JOB_TIMEOUT_S,
    )


class BotSwitchIn(BaseModel):
    on: bool


@router.put("/worlds/{slot}/bot")
async def minecraft_world_bot(
    slot: Annotated[str, Path(pattern=_SLOT)],
    body: BotSwitchIn,
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """The bot's switch (§B0): on installs the `jbrain-bot` pack at the next start, and
    only in a test world whose level.dat carries Beta APIs. Off is always allowed."""
    request.state.debug_detail = f"minecraft bot {slot} on={body.on}"
    if body.on:
        rec = await _slot(settings, slot)
        if not (rec.get("test") and rec.get("beta_apis")):
            raise HTTPException(
                409, f"{rec.get('name') or slot} isn't a test world with Beta APIs on"
            )
    return await _sidecar(settings, "POST", f"/worlds/{slot}/bot", json={"on": body.on})


# ---- driving the bot by hand (docs/plans/MINECRAFT_BOT_PLAN.md §B1a, §B1b) -------------

BotVerb = Literal[
    "spawn",
    "despawn",
    "observe",
    "go_to",
    "collect",
    "craft",
    "place",
    "say",
    "stop",
    "respawn",
    "eat",
    "smelt",
    "attack",
    "follow",
    "strip_mine",
    "sleep",
    "deposit",
    "withdraw",
    "shear",
    "mine_to",
    "leave_mine",
    "hole_up",
    "recover",
    "home_wall",
    "plan",
]
_VERB_ID = mc_bot.VERB_ID
BOT_WAIT_MAX_S = mc_bot.WAIT_MAX_S
BOT_OBSERVE_WAIT_S = mc_bot.OBSERVE_WAIT_S


# A pushed pack's new verb (the wrapper's trial verbs): a plain name here, held to the
# shape the push declared by the wrapper, which refuses one no push declared.
TrialVerb = Annotated[str, Field(pattern=r"^[a-z][a-z_]{0,23}$")]


class BotVerbIn(BaseModel):
    verb: BotVerb | TrialVerb
    # Checked by the wrapper, which owns the rules (ids, bounds, counts, say text). Here
    # only `go_to {place, by}` is turned into coordinates.
    args: dict[str, Any] = Field(default_factory=dict)


@router.get("/bot")
async def minecraft_bot(request: Request, settings: SettingsDep, _p: DebugDep) -> dict[str, Any]:
    """The bot as the wrapper sees it: spawned, its entity id and last position, the verb
    it is running, and the beta modules' state. 409 unless the loaded world is a test
    world with the bot on, so nothing it saw is read from another world."""
    request.state.debug_detail = "minecraft bot status"
    await mc_bot.bot_world(settings)
    return await _sidecar(settings, "GET", "/bot")


@router.post("/bot/verb")
async def minecraft_bot_verb(
    body: BotVerbIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Send the bot one verb (§B1a's table). Answers with the wrapper's id for it and the
    pack's first answer; poll `GET /bot/result/{id}` for the outcome. `go_to` takes
    `{x, z}` (or `{x, y, z}`), `{player}` (an online gamertag) or `{place, by?}` (a saved
    place, of player `by` when two have the name). `follow` takes `{player}` the same way,
    `smelt` `{item, count}`, `attack` `{mob}` (a hostile mob type), `deposit {items}` and
    `withdraw {item, count}` (its own chest), `sleep` (its own bed) and `shear` (the nearest
    sheep it may). Before a `collect`
    or a `place`, the protected points near the bot go to the pack first; until they land,
    both refuse."""
    request.state.debug_detail = f"minecraft bot {body.verb}"
    rec = await mc_bot.bot_world(settings)
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    return await mc_bot.send_verb(settings, maker, str(rec["folder"]), body.verb, body.args)


@router.get("/bot/result/{vid}")
async def minecraft_bot_result(
    vid: Annotated[str, Path(pattern=rf"^{_VERB_ID}$")],
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    wait_s: Annotated[float, Query(ge=0, le=BOT_WAIT_MAX_S)] = 0.0,
) -> dict[str, Any]:
    """A verb's latest answer, waiting up to `wait_s` (at most 20 s) for its outcome:
    `status` (`sent`, `running`, `done`, `failed` or `refused`), the outcome's fields,
    and a fresh `obs`. Player-written text in `obs` is marked `{"untrusted": …}`."""
    request.state.debug_detail = f"minecraft bot result {vid}"
    return await _sidecar(
        settings,
        "GET",
        f"/bot/result/{vid}",
        params={"wait_s": wait_s},
        timeout_s=wait_s + SIDECAR_TIMEOUT_S,
    )


class BotLookIn(BaseModel):
    camera: Literal["pov", "chase"] = "pov"
    # The box's sizes (the wrapper checks them); unset ones take the pack's defaults.
    args: dict[str, int] = Field(default_factory=dict, max_length=5)
    # Off draws the view's flat colors even where the box has Bedrock's textures.
    textures: bool = True


@router.post("/bot/look")
async def minecraft_bot_look(
    body: BotLookIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> Response:
    """A picture from the bot's camera now (§B3): the blocks around it, read live and drawn
    by the box's own renderer, from its eyes (`pov`) or behind it (`chase`). A PNG. 409
    unless the loaded world is a test world with the bot on and the bot is up."""
    request.state.debug_detail = f"minecraft bot look {body.camera}"
    await mc_bot.bot_world(settings)
    view = await mc_bot.look(settings, body.args)
    atlas = await mc_textures.atlas(settings, _texture_blobs(request)) if body.textures else None
    png = await mc_bot.picture(view, body.camera, atlas=atlas)
    return Response(png, media_type="image/png", headers={"X-Textured": "1" if atlas else "0"})


def _texture_blobs(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store.namespace(mc_textures.NAMESPACE))


@router.get("/bot/textures")
async def minecraft_bot_textures(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """The camera's Bedrock textures as the sidecar keeps them (§B3): `state` `ok`,
    `fetching`, `failed` or `missing`, the pinned tag, the set's digest and the last
    error. Without them the camera draws flat colors."""
    request.state.debug_detail = "minecraft bot textures"
    status = await _sidecar(settings, "GET", "/status")
    return cast(dict[str, Any], status.get("textures") or {"state": "missing"})


@router.post("/bot/textures")
async def minecraft_bot_textures_fetch(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Fetch the pinned texture set again, in the background (about 160 MB from GitHub,
    a megabyte kept); poll `GET /bot/textures`. The sidecar also fetches it on its own
    start when it has none."""
    request.state.debug_detail = "minecraft bot textures fetch"
    return await _sidecar(settings, "POST", "/bot/textures", json={})


# A push's files, as the sidecar takes them: plain scripts in the pack's scripts/ folder.
_PUSH_NAME = r"^scripts/[a-z][a-z0-9_]{0,40}\.js$"
PUSH_MAX_CHARS = 512 * 1024


class BotPackIn(BaseModel):
    files: dict[
        Annotated[str, Field(pattern=_PUSH_NAME)], Annotated[str, Field(max_length=PUSH_MAX_CHARS)]
    ] = Field(default_factory=dict, max_length=8)
    reset: bool = False
    # The new verbs the pushed scripts add: checked by the wrapper (botverbs.check_trial).
    verbs: dict[str, Any] | None = Field(default=None, max_length=8)


@router.post("/bot/pack")
async def minecraft_bot_pack(
    body: BotPackIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Replace scripts in the loaded test world's bot pack and reload them, so a change
    to the bot's body is tried on the box without an update; `reset` puts the shipped
    ones back. 409 unless the loaded world is a test world with the bot on. Any start or
    world load, an update's included, reinstalls the shipped pack. Answers each pushed
    file's sha256 and the reload's console lines. `verbs` declares the new verbs those
    scripts add, so they're sent on /bot/verb with no update; alone, it changes only that."""
    if body.reset == bool(body.files or body.verbs is not None):
        raise HTTPException(422, "send files (or verbs), or reset")
    request.state.debug_detail = (
        "minecraft bot pack reset"
        if body.reset
        else f"minecraft bot pack {sorted(body.files)}"
        + (f" verbs {sorted(body.verbs)}" if body.verbs is not None else "")
    )
    await mc_bot.bot_world(settings)
    payload: dict[str, Any] = {"reset": True} if body.reset else {"files": body.files}
    if body.verbs is not None:
        payload["verbs"] = body.verbs
    return await _sidecar(settings, "POST", "/bot/pack", json=payload, timeout_s=PUSH_TIMEOUT_S)


# ---- the bot's brain: a goal is one agent turn (docs/plans/MINECRAFT_BOT_PLAN.md §B2) ------


class BotGoalIn(BaseModel):
    goal: str = Field(min_length=1, max_length=botbrain.GOAL_MAX_CHARS)
    # Play even with no real player online. The bot is in a test world, and the caps
    # (80 verbs, 20 minutes, 10 goals a day) still hold.
    alone: bool = False
    # A time-lapse of the goal (§B3): a chase frame every `every_s` seconds and after each
    # verb, stitched into a video when it ends. On by default for the owner's debug goals.
    record: bool = True
    every_s: int = Field(
        default=timelapse.EVERY_S_DEFAULT, ge=timelapse.EVERY_S_MIN, le=timelapse.EVERY_S_MAX
    )


def _brain(request: Request) -> botbrain.BotBrain:
    brain = getattr(request.app.state, "bot_brain", None)
    if brain is None:
        raise HTTPException(503, "the bot's brain isn't running in this api")
    return cast(botbrain.BotBrain, brain)


@router.post("/bot/goal", status_code=202)
async def minecraft_bot_goal(body: BotGoalIn, request: Request, _p: DebugDep) -> dict[str, str]:
    """Give the bot a goal: one headless `minecraft_bot` turn, played one verb at a time
    in the loaded test world. Answers at once with the run's id; read it back with
    `GET /bot/runs/{id}`. 409 while a goal runs (one at a time), 429 past 10 goals in 24
    hours. Its model calls are listed as the debug token's, never as the owner's. With
    `alone`, it plays even with nobody online."""
    request.state.debug_detail = f"minecraft bot goal: {body.goal[:80]}"
    try:
        return await _brain(request).start(
            body.goal,
            via=model_calls.DEBUG_TOKEN,
            alone=body.alone,
            record=body.record,
            every_s=body.every_s,
        )
    except botbrain.GoalRefused as exc:
        raise HTTPException(exc.status, exc.why) from exc


class BotRoutineIn(BaseModel):
    # A quarter hour (a trial) to the plan's 24.
    hours: float = Field(ge=0.25, le=routine.HOURS_MAX)
    alone: bool = False


@router.post("/bot/routine", status_code=202)
async def minecraft_bot_routine_start(
    body: BotRoutineIn, request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Start the bot's standing routine (§B2b) for `hours`: mine from its home by day, home
    and put things away at dusk, sleep, and again, every step code and no model call.
    `alone` lets it work with nobody online; otherwise it pauses until someone is. 409
    unless the loaded world is the bot's test world, while a goal runs, or when the
    routine already does."""
    request.state.debug_detail = f"minecraft bot routine {body.hours}h"
    await mc_bot.bot_world(settings)
    try:
        return await _brain(request).start_routine(body.hours, alone=body.alone)
    except botbrain.GoalRefused as exc:
        raise HTTPException(exc.status, exc.why) from exc


@router.get("/bot/routine")
async def minecraft_bot_routine(request: Request, _p: DebugDep) -> dict[str, Any]:
    """The routine: running or not, the time left, what it's doing, why it last stopped,
    and its mines, blocks, ores dug and deaths."""
    request.state.debug_detail = "minecraft bot routine status"
    return _brain(request).routine.status()


@router.delete("/bot/routine")
async def minecraft_bot_routine_stop(
    request: Request, settings: SettingsDep, _p: DebugDep
) -> dict[str, Any]:
    """Stop the routine and the verb it was running. With none running it touches
    nothing (the body may be a goal's), unless the routine ended on a bug, which can
    leave its verb running."""
    request.state.debug_detail = "minecraft bot routine stop"
    brain = _brain(request)
    crashed = brain.routine.stopped_why.startswith("failed:") and not brain.busy()
    if brain.routine.running() or crashed:
        brain.routine.cancel()
        await brain.routine.wait()
        await botbrain.stop_body(settings)
    return brain.routine.status()


@router.get("/bot/runs")
async def minecraft_bot_runs(
    request: Request,
    _p: DebugDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict[str, Any]:
    """The bot's goals, newest first: each one's status, why it stopped, its steps,
    tokens and wall time, and whether one is running now."""
    request.state.debug_detail = "minecraft bot runs"
    brain = _brain(request)
    try:
        return {"running": brain.busy(), "runs": await brain.runs(limit)}
    except botbrain.GoalRefused as exc:
        raise HTTPException(exc.status, exc.why) from exc


@router.get("/bot/runs/{run_id}")
async def minecraft_bot_run(
    run_id: Annotated[uuid.UUID, Path()], request: Request, _p: DebugDep
) -> dict[str, Any]:
    """One goal: its run row, each model and tool step with its tokens and time, and the
    transcript (the goal, the answer and the Worked steps). Player text in it stays fenced
    as the model read it, and the transcript is owner-only, like every run."""
    request.state.debug_detail = f"minecraft bot run {run_id}"
    try:
        got = await _brain(request).run(str(run_id))
    except botbrain.GoalRefused as exc:
        raise HTTPException(exc.status, exc.why) from exc
    if got is None:
        raise HTTPException(404, "no bot goal with that id")
    return got


@router.post("/worlds/{slot}/load")
async def minecraft_load_world(
    slot: Annotated[str, Path(pattern=_SLOT)],
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
) -> dict[str, Any]:
    """Load a slot's world (the loaded one is backed up first): a test world to check
    it, then the owner's own back. Refused while anyone is playing, and for an empty
    slot. Each load backs up the world it leaves, and automatic backups push out the
    oldest, so a sweep loads its test worlds back to back and the owner's once, at the
    end."""
    request.state.debug_detail = f"minecraft load {slot}"
    rec = await _slot(settings, slot)
    if not rec.get("name"):
        raise HTTPException(409, f"{slot} is empty — make a test world there first")
    await _nobody_on(settings, "switching worlds")
    return await _sidecar(settings, "POST", f"/worlds/{slot}/load", timeout_s=WORLD_JOB_TIMEOUT_S)


@router.get("/travel")
async def minecraft_travel(request: Request, _p: DebugDep) -> dict[str, Any]:
    """Counts per world and player — samples, chunks explored, deaths, first and last
    sample — enough to see the travel log recording, without handing out trails."""
    request.state.debug_detail = "minecraft travel summary"
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    return {"players": await travel.summary(maker)}


@router.get("/markers")
async def minecraft_markers(request: Request, _p: DebugDep) -> dict[str, Any]:
    """The beacons and gates the session drain holds per world (§M26) — counts and the
    newest report, enough to see the pack's lines arriving, never where they are (the
    travel log's rule)."""
    request.state.debug_detail = "minecraft beacon and gate counts"
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    return {"worlds": await markers.summary(maker)}


@router.get("/scans")
async def minecraft_scans(request: Request, _p: DebugDep) -> dict[str, Any]:
    """The in-game deep-scan limit (§M17) per world, player and Minecraft day: scans used
    and left, and how many results are kept for free repeats — counts, never the results,
    the same rule as `/travel`."""
    request.state.debug_detail = "minecraft scan counts"
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    return {"per_day": scans.SCANS_PER_DAY, "players": await scans.summary(maker)}


@router.get("/timeline")
async def minecraft_timeline(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    start: Annotated[float, Query(alias="from")],
    end: Annotated[float, Query(alias="to")],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
) -> dict[str, Any]:
    """What the map's timeline would send for a range — per player the samples read, the
    points kept and the segments, the events by kind, the session count — as counts, the
    same rule as `/travel`: no trail leaves over a token."""
    request.state.debug_detail = f"minecraft timeline counts {slot}"
    rec = await mc.slot_record(settings, slot)
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    try:
        return await timeline.counts(maker, str(rec["folder"]), start, end)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/map/info")
async def minecraft_map_info(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
) -> dict[str, Any]:
    request.state.debug_detail = f"minecraft map info {slot} {dim}"
    return await _sidecar(settings, "GET", "/map/info", params={"slot": slot, "dim": dim})


@router.get("/map/point")
async def minecraft_map_point(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
) -> dict[str, Any]:
    """The biome and surface height at one column, explored or from the seed's survey —
    Minecraft_Dave's `mc_what_is_at`."""
    request.state.debug_detail = f"minecraft map point {slot} {dim} {x},{z}"
    params = {"slot": slot, "dim": dim, "x": x, "z": z}
    return await _sidecar(settings, "GET", "/map/point", params=params)


@router.get("/map/find")
async def minecraft_map_find(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    blocks: Annotated[str, Query(pattern=r"^[a-z0-9_:,]{2,400}$")],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    radius: Annotated[int, Query(ge=16, le=16384)] = 2048,
) -> dict[str, Any]:
    """The nearest blocks of the named kinds in explored ground — Minecraft_Dave's
    `mc_find_block`."""
    request.state.debug_detail = f"minecraft map find {slot} {dim} {x},{z} {blocks}"
    params = {
        "slot": slot,
        "dim": dim,
        "x": x,
        "z": z,
        "blocks": blocks,
        "limit": limit,
        "radius": radius,
    }
    return await _sidecar(settings, "GET", "/map/find", params=params)


@router.get("/map/items")
async def minecraft_map_items(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    items: Annotated[str, Query(pattern=r"^[a-z0-9_:,]{2,600}$")],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    radius: Annotated[int | None, Query(ge=1, le=60_000_000)] = None,
    flush: bool = False,
) -> dict[str, Any]:
    """The nearest containers holding the named items, from the world's BlockEntity
    records — Minecraft_Dave's `mc_find_item` without the ground look. Also the index's
    own counts (records, unreadable, unopened loot) for checking the format on a real
    world. `flush` first has the running world write itself out."""
    request.state.debug_detail = f"minecraft map items {slot} {dim} {x},{z} {items}"
    params: dict[str, Any] = {
        "slot": slot,
        "dim": dim,
        "x": x,
        "z": z,
        "items": items,
        "limit": limit,
        "flush": int(flush),
    }
    if radius is not None:
        params["radius"] = radius
    return await _sidecar(settings, "GET", "/map/items", params=params)


@router.get("/map/villagers")
async def minecraft_map_villagers(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
    profession: Annotated[str, Query(pattern=r"^[a-z0-9_]{0,40}$")] = "",
    sells: Annotated[str, Query(pattern=r"^[a-z0-9_:]{0,64}$")] = "",
    enchant: Annotated[str, Query(pattern=r"^[a-z0-9_]{0,40}$")] = "",
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    radius: Annotated[int | None, Query(ge=1, le=60_000_000)] = None,
    flush: bool = False,
) -> dict[str, Any]:
    """The nearest villagers with a job or selling an item or enchantment, from the
    world's actor records — Minecraft_Dave's `mc_find_villager` with no scan charged
    (§M4e). Only the trades each offers now. Also the entity index's own counts
    (records, unreadable, unplaced, overflow) for the box check on a real world."""
    request.state.debug_detail = f"minecraft map villagers {slot} {dim} {x},{z}"
    params: dict[str, Any] = {
        "slot": slot,
        "dim": dim,
        "x": x,
        "z": z,
        "profession": profession,
        "sells": sells,
        "enchant": enchant,
        "limit": limit,
        "flush": int(flush),
    }
    if radius is not None:
        params["radius"] = radius
    return await _sidecar(settings, "GET", "/map/villagers", params=params)


@router.get("/map/pets")
async def minecraft_map_pets(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
    owner: Annotated[str, Query(pattern=r"^(-?\d{1,20})?$")] = "",
    owner_name: Annotated[str, Query(max_length=16)] = "",
    kind: Annotated[str, Query(pattern=r"^[a-z0-9_]{0,40}$")] = "",
    name: Annotated[str, Query(max_length=64)] = "",
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    radius: Annotated[int | None, Query(ge=1, le=60_000_000)] = None,
    everywhere: bool = False,
    flush: bool = False,
) -> dict[str, Any]:
    """Tamed pets (one player's by `owner` id or `owner_name` gamertag) or any mob named
    `name`, from the world's actor records — Minecraft_Dave's `mc_find_pet` with no scan
    charged (§M4e). For the box check that a pet's `OwnerNew` is its tamer's id."""
    request.state.debug_detail = f"minecraft map pets {slot} {dim} {x},{z}"
    params: dict[str, Any] = {
        "slot": slot,
        "dim": dim,
        "x": x,
        "z": z,
        "owner": owner,
        "owner_name": owner_name,
        "kind": kind,
        "name": name,
        "limit": limit,
        "everywhere": int(everywhere),
        "flush": int(flush),
    }
    if radius is not None:
        params["radius"] = radius
    return await _sidecar(settings, "GET", "/map/pets", params=params)


@router.get("/map/portals")
async def minecraft_map_portals(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)?$")] = "",
    check: bool = True,
) -> dict[str, Any]:
    """The Nether portals the world recorded, the ones the Tricorder points through
    (§M4e). `check` leaves out a record whose portal block is gone; `check=false` lists
    them all, for the box check that a broken portal is caught."""
    request.state.debug_detail = f"minecraft map portals {slot} {dim or 'all'}"
    params: dict[str, Any] = {"slot": slot, "check": int(check)}
    if dim:
        params["dim"] = dim
    return await _sidecar(settings, "GET", "/map/portals", params=params)


@router.get("/map/entities")
async def minecraft_map_entities(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
) -> dict[str, Any]:
    """What the map's Villagers and Pets layers get (`/api/minecraft/map/entities`), as
    counts and each village's center, size and jobs — for the box check of the 48-block
    grouping against a real village — without every villager's row."""
    request.state.debug_detail = f"minecraft map entities {slot} {dim}"
    got = await _sidecar(settings, "GET", "/map/entities", params={"slot": slot, "dim": dim})
    return {
        "dimension": got.get("dimension"),
        "villages": got.get("villages", []),
        "villagers_listed": len(got.get("villagers", [])),
        "villagers_truncated": got.get("villagers_truncated", False),
        "pets": len(got.get("pets", [])),
        "pets_owner_unknown": sum(
            1 for p in got.get("pets", []) if p.get("owner") and not p.get("owner_name")
        ),
        "named": len(got.get("named", [])),
        "traders": got.get("traders", 0),
        "live": got.get("live"),
        "as_of": got.get("as_of"),
        "age_s": got.get("age_s"),
        "index": {k: got.get(k) for k in _INDEX_COUNTS},
    }


_INDEX_COUNTS = (
    "villagers_indexed",
    "pets_indexed",
    "named_indexed",
    "records",
    "unreadable_records",
    "unplaced_records",
    "overflow",
)


@router.get("/map/nearby")
async def minecraft_map_nearby(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    x: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    z: Annotated[int, Query(ge=-30_000_000, le=30_000_000)],
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
) -> dict[str, Any]:
    """The nearest structure of each kind, by the running server's own `locate` —
    Minecraft_Dave's `mc_nearby`. Read-only: `locate` generates nothing."""
    request.state.debug_detail = f"minecraft map nearby {dim} {x},{z}"
    params = {"dim": dim, "x": x, "z": z}
    return await _sidecar(settings, "GET", "/map/nearby", params=params)


@router.get("/map/structures")
async def minecraft_map_structures(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    dim: Annotated[str, Query(pattern=r"^(overworld|nether|the_end)$")] = "overworld",
) -> dict[str, Any]:
    """The world's saved structure sweep — what the map's Structures overlay draws — and
    whether a sweep is running, done or failed."""
    request.state.debug_detail = f"minecraft map structures {slot} {dim}"
    return await _sidecar(settings, "GET", "/map/structures", params={"slot": slot, "dim": dim})


@router.post("/map/structures/sweep", status_code=202)
async def minecraft_map_sweep(
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
) -> dict[str, Any]:
    """Sweep the loaded world for structures again (read-only `locate`s, in the
    background); a 409 unless it is the loaded, running world."""
    request.state.debug_detail = f"minecraft map sweep {slot}"
    return await _sidecar(settings, "POST", "/map/structures/sweep", json={"slot": slot})


@router.get("/map/tile/{dim}/{zoom}/{tx}/{tz}.png")
async def minecraft_map_tile(
    dim: Annotated[str, Path(pattern=r"^(overworld|nether|the_end)$")],
    zoom: Annotated[int, Path(ge=0, le=4)],
    tx: Annotated[int, Path(ge=-visited.TILE_LIMIT, le=visited.TILE_LIMIT)],
    tz: Annotated[int, Path(ge=-visited.TILE_LIMIT, le=visited.TILE_LIMIT)],
    request: Request,
    settings: SettingsDep,
    _p: DebugDep,
    slot: Annotated[str, Query(pattern=_SLOT)] = "slot1",
    layer: Annotated[str, Query(pattern=r"^(surface|biomes)$")] = "surface",
) -> Response:
    """A map tile picture — a rendering, not the world's files, so it doesn't break the
    no-world-download rule above."""
    request.state.debug_detail = f"minecraft map tile {slot} {dim} {zoom}/{tx}/{tz} {layer}"
    maker = cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)
    seen = await visited.for_slot(maker, settings, slot, dim, zoom, tx, tz)
    png = await mc.image(
        settings,
        f"/map/tile/{dim}/{zoom}/{tx}/{tz}.png",
        params={"slot": slot, "layer": layer, **seen},
    )
    return Response(png, media_type="image/png")


_RUN_ID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
RunId = Annotated[str, Path(pattern=_RUN_ID)]


def _media(request: Request) -> tuple[botbrain.BotBrain, timelapse.Media]:
    brain = _brain(request)
    if brain.media is None:
        raise HTTPException(503, "this api keeps no bot media")
    return brain, brain.media


@router.get("/bot/runs/{run_id}/media")
async def minecraft_bot_run_media(run_id: RunId, request: Request, _p: DebugDep) -> dict[str, Any]:
    """A goal's time-lapse (§B3): its video (`kind` `video`, n 0) once made, and its frames
    (all of them while it runs, a few stills after), each with its size and time."""
    request.state.debug_detail = f"minecraft bot media {run_id}"
    brain, store = _media(request)
    return {"media": await store.listing(await brain.owner(), run_id)}


@router.get("/bot/runs/{run_id}/video")
async def minecraft_bot_run_video(run_id: RunId, request: Request, _p: DebugDep) -> Response:
    """A goal's time-lapse as an MP4, 4 frames a second. 404 until it's made."""
    request.state.debug_detail = f"minecraft bot video {run_id}"
    brain, store = _media(request)
    data = await store.get(await brain.owner(), run_id, "video", 0)
    if data is None:
        raise HTTPException(404, "no video for this goal (not recorded, or not made yet)")
    return Response(data, media_type="video/mp4")


@router.get("/bot/runs/{run_id}/frames/{n}")
async def minecraft_bot_run_frame(
    run_id: RunId,
    n: Annotated[int, Path(ge=0, le=timelapse.FRAMES_MAX - 1)],
    request: Request,
    _p: DebugDep,
) -> Response:
    """One frame of a goal's time-lapse, a JPEG; `GET …/media` lists which are kept."""
    request.state.debug_detail = f"minecraft bot frame {run_id} {n}"
    brain, store = _media(request)
    data = await store.get(await brain.owner(), run_id, "frame", n)
    if data is None:
        raise HTTPException(404, "no such frame")
    return Response(data, media_type="image/jpeg")


@router.delete("/bot/runs/{run_id}/media")
async def minecraft_bot_run_media_delete(
    run_id: RunId, request: Request, _p: DebugDep
) -> dict[str, int]:
    """Delete a goal's video and frames. The run and its transcript stay."""
    request.state.debug_detail = f"minecraft bot media delete {run_id}"
    brain, store = _media(request)
    return {"deleted": await store.delete_run(await brain.owner(), run_id)}
