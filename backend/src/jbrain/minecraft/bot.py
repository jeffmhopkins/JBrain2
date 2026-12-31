"""What the bot's body needs from the box's records (docs/plans/MINECRAFT_BOT_PLAN.md §B1a).

- **Protected points.** `collect` never breaks a block within 8 blocks of one: every
  player's saved places (`app.mc_places`), the No-Spawn Beacons and wormhole gates the
  jbrain pack reports (`markers`), and every known bed and respawn point (`spawnpoints`).
  The pack already sends all three to these tables; here they are read back and sent to
  the bot's pack before each `collect`, so the bot's list is never older than the verb.
- **A saved place by name**, for `go_to {place}`: looked up here, so the wrapper and the
  pack only ever see coordinates.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.minecraft import client as mc
from jbrain.minecraft import markers, places, render, spawnpoints, textures

DIMS = ("overworld", "nether", "the_end")
# The pack takes at most this many. Past it a collect is refused, never cut short.
POINTS_MAX = 512
# Only points this close (on x and z) to the spot the set is sent for are sent. A point
# protects 8 blocks around it, so the pack's bot_rules.js holds collect and place to
# NEAR_BLOCKS - 8 of that spot: the two numbers must stay the same on both sides.
NEAR_BLOCKS = 48
VERB_ID = r"v[0-9a-f]{16}"
# The shipped verbs that dig and place nothing (go_to has its own rule). Any other verb, a
# pushed pack's new one included (the wrapper's trial verbs), gets the protected points
# first, as it may dig.
_NO_DIG = frozenset(
    {
        "spawn",
        "despawn",
        "observe",
        "craft",
        "say",
        "stop",
        "respawn",
        "eat",
        "smelt",
        "attack",
        "follow",
        "sleep",
        "deposit",
        "withdraw",
        "leave_mine",
        "recover",
        "plan",
        "look",
    }
)
# The wrapper waits at most this long on a result, under the sidecar client's timeout.
WAIT_MAX_S = 20.0
# Protected points go over a few console lines before a collect.
PROTECT_TIMEOUT_S = 60.0
# The observe that fixes where the protected points are sent for answers in a tick or two.
OBSERVE_WAIT_S = 5.0
# A look's box is read in under 2 s of ticks; past this the server is struggling.
LOOK_WAIT_S = 8.0
# One look at a time box-wide (the pack reads one at a time), and one render at a time
# (a chase frame is a second or two of a core on the shared box), whoever asks: the debug
# route, the model's bot_look, a goal's time-lapse. A caller that can't get its turn
# soon gets a 429 rather than a queue.
_look_lock = asyncio.Lock()
_render_lock = asyncio.Lock()
CAMERA_WAIT_S = 10.0


# The bot's own gamertag (BDS adds "(2)" on a clash). Its respawn point is its own bed,
# which its home's chests go beside, so it protects nothing from the bot (§B2b). Only
# without an xuid, as the bot has none: a signed-in player of that name stays protected.
_BOT_GAMERTAG = re.compile(r"^JB-Bot(\(\d+\))?$")


def _is_bot(spawn: dict[str, Any]) -> bool:
    xuid = str(spawn.get("xuid") or "")
    return xuid.startswith("name:") and bool(
        _BOT_GAMERTAG.fullmatch(str(spawn.get("gamertag") or ""))
    )


def protected_points(
    saved: list[dict[str, Any]], marks: dict[str, Any], spawns: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One {dim, x, y, z} per protected point, deduplicated. A place saved without a
    height has `y` None, and the pack protects its whole column. The bot's own respawn
    point is left out."""
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    rows = [
        *saved,
        *marks.get("beacons", []),
        *marks.get("gates", []),
        *(s for s in spawns if s.get("kind") != "none" and not _is_bot(s)),
    ]
    for r in rows:
        if r.get("dim") not in DIMS or r.get("x") is None or r.get("z") is None:
            continue
        key = (r["dim"], r["x"], r.get("y"), r["z"])
        if key in seen:
            continue
        seen.add(key)
        out.append({"dim": r["dim"], "x": r["x"], "y": r.get("y"), "z": r["z"]})
    return out


def spot_of(obs: Any) -> dict[str, Any] | None:
    """{dim, x, z} of where an observation says the bot stands, or None when it doesn't
    say (no bot, or an answer without a position)."""
    if not isinstance(obs, dict) or obs.get("dim") not in DIMS:
        return None
    pos = obs.get("pos")
    if not isinstance(pos, dict):
        return None
    x, z = pos.get("x"), pos.get("z")
    if not all(isinstance(v, int | float) and not isinstance(v, bool) for v in (x, z)):
        return None
    return {"dim": obs["dim"], "x": x, "z": z}


def near(points: list[dict[str, Any]], spot: dict[str, Any]) -> list[dict[str, Any]]:
    """The points in the bot's dimension within NEAR_BLOCKS of `spot` on x and z."""
    return [
        p
        for p in points
        if p["dim"] == spot["dim"]
        and abs(p["x"] - spot["x"]) <= NEAR_BLOCKS
        and abs(p["z"] - spot["z"]) <= NEAR_BLOCKS
    ]


async def gather(maker: async_sessionmaker[AsyncSession], world: str) -> list[dict[str, Any]]:
    """Every protected point in one world folder, read under the owner's RLS."""
    saved = (await places.for_world(maker, world))["places"]
    marks = await markers.for_world(maker, world)
    spawns = (await spawnpoints.for_world(maker, world))["spawns"]
    return protected_points(saved, marks, spawns)


def find_place(saved: list[dict[str, Any]], name: str, by: str | None) -> dict[str, Any]:
    """The saved place called `name` (any case), of player `by` when given. LookupError
    when there is none; ValueError naming whose they are when more than one player has
    one by that name."""
    want = name.casefold()
    hits = [p for p in saved if str(p.get("name", "")).casefold() == want]
    if by is not None:
        hits = [p for p in hits if str(p.get("gamertag", "")).casefold() == by.casefold()]
    if not hits:
        raise LookupError(f"no saved place called {name}")
    owners = sorted({str(p.get("gamertag", "")) for p in hits})
    if len(owners) > 1:
        raise ValueError(f"{name} is a saved place of {', '.join(owners)}: say whose (by)")
    p = hits[0]
    return {"name": p["name"], "dim": p["dim"], "x": p["x"], "y": p.get("y"), "z": p["z"]}


# ---- driving the body through the wrapper (the debug routes and B2's tools alike) ------


async def bot_world(settings: Any) -> dict[str, Any]:
    """The loaded slot's record, when it is a test world with the bot on; else 409. The
    wrapper refuses too; checked here first so nothing is read for an owner world."""
    worlds = await mc.call(settings, "GET", "/worlds")
    rec = next((s for s in worlds.get("slots", []) if s.get("active")), None)
    if rec is None or not (rec.get("test") and rec.get("bot")):
        raise HTTPException(409, "the loaded world isn't a test world with the bot on")
    return rec


async def result(settings: Any, vid: str, wait_s: float) -> dict[str, Any]:
    """A verb's latest answer, waiting up to `wait_s` (capped at WAIT_MAX_S)."""
    wait = min(max(wait_s, 0.0), WAIT_MAX_S)
    return await mc.call(
        settings,
        "GET",
        f"/bot/result/{vid}",
        params={"wait_s": wait},
        timeout_s=wait + mc.SIDECAR_TIMEOUT_S,
    )


async def observe_spot(settings: Any) -> dict[str, Any]:
    """Where a fresh observe says the bot stands, never the wrapper's last-seen position:
    a protected set is only good for the window around where the bot stands now, and the
    pack holds collect and place to that window. 409 when there is no answer."""
    sent = await mc.call(settings, "POST", "/bot/verb", json={"verb": "observe", "args": {}})
    vid = sent.get("id")
    if not isinstance(vid, str) or not re.fullmatch(VERB_ID, vid):
        raise HTTPException(409, "the wrapper didn't take the observe")
    got = await result(settings, vid, OBSERVE_WAIT_S)
    obs = got.get("obs") if got.get("status") == "done" else None
    spot = spot_of(obs)
    if spot is None:
        raise HTTPException(409, f"can't tell where the bot is: {got.get('why') or 'no answer'}")
    return spot


async def send_protected(
    settings: Any, maker: async_sessionmaker[AsyncSession], folder: str
) -> None:
    """Send the pack the protected points near the bot. Only those near it, so a busy
    world never runs past the pack's cap; past it the verb is refused rather than sent
    with some left out."""
    spot = await observe_spot(settings)
    points = near(await gather(maker, folder), spot)
    if len(points) > POINTS_MAX:
        raise HTTPException(
            409, f"{len(points)} protected points near the bot, over the pack's {POINTS_MAX}"
        )
    got = await mc.call(
        settings,
        "POST",
        "/bot/protect",
        json={"points": points, "center": spot},
        timeout_s=PROTECT_TIMEOUT_S,
    )
    if not got.get("loaded"):
        raise HTTPException(409, "the bot's pack didn't confirm the protected points")


async def send_verb(
    settings: Any,
    maker: async_sessionmaker[AsyncSession],
    folder: str,
    verb: str,
    args: dict[str, Any],
) -> dict[str, Any]:
    """Send one verb as the debug route and the bot's tools both do: `go_to {place, by?}`
    becomes the saved place's coordinates, and a verb that may dig or place (`collect`,
    `place`, `strip_mine`, `mine_to`, `shear`, `hole_up`, a pushed pack's own) sends the
    protected points first (a `go_to` tries to, for its
    climbs). Answers the wrapper's id and the pack's first answer. 404/409/422 for a place
    that can't be named, and the wrapper's own refusals pass through."""
    args = dict(args)
    if verb == "go_to" and "place" in args:
        name, by = args.pop("place"), args.pop("by", None)
        if not isinstance(name, str) or (by is not None and not isinstance(by, str)):
            raise HTTPException(422, "place (and by) are names")
        saved = (await places.for_world(maker, folder))["places"]
        try:
            args["place"] = find_place(saved, name, by)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
    if verb not in _NO_DIG and verb != "go_to":
        await send_protected(settings, maker, folder)
    elif verb == "go_to":
        # A trip digs a step into a face it can't jump only where the points were sent.
        # A walk needs none, so a trip with them unsent still goes, and never digs.
        # Any failure to send: a refusal, the sidecar erroring, or a body that isn't JSON.
        with contextlib.suppress(HTTPException, httpx.HTTPError, ValueError):
            await send_protected(settings, maker, folder)
    return await mc.call(settings, "POST", "/bot/verb", json={"verb": verb, "args": args})


async def look(settings: Any, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """A fresh view of the blocks around the bot (§B3): sends a `look`, waits for the pack
    to read and send its box, and answers the wrapper's checked view with its flat
    colors. 409 when it couldn't (no bot, too varied); the wrapper checks the box's
    sizes."""
    async with _turn(_look_lock):
        sent = await mc.call(
            settings, "POST", "/bot/verb", json={"verb": "look", "args": args or {}}
        )
        vid = sent.get("id")
        if not isinstance(vid, str) or not re.fullmatch(VERB_ID, vid):
            raise HTTPException(502, "the wrapper didn't take the look")
        got = await result(settings, vid, LOOK_WAIT_S)
        if got.get("status") != "done":
            raise HTTPException(409, f"no view: {got.get('why') or got.get('status')}")
        return await mc.call(settings, "GET", f"/bot/view/{vid}")


@contextlib.asynccontextmanager
async def _turn(lock: asyncio.Lock) -> AsyncIterator[None]:
    try:
        await asyncio.wait_for(lock.acquire(), CAMERA_WAIT_S)
    except TimeoutError as exc:
        raise HTTPException(429, "the bot's camera is busy; try again in a moment") from exc
    try:
        yield
    finally:
        lock.release()


async def picture(
    view: dict[str, Any], camera: str, fmt: str = "PNG", atlas: textures.Atlas | None = None
) -> bytes:
    """A view drawn from `camera` (`pov` or `chase`), off the event loop, one at a time;
    textured when `atlas` is given (`textures.atlas`), flat colors when not."""
    async with _turn(_render_lock):
        return await asyncio.to_thread(render.render_bytes, view, camera, fmt, atlas)
