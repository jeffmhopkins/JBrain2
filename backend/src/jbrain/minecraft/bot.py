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

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.minecraft import markers, places, spawnpoints

DIMS = ("overworld", "nether", "the_end")
# The pack takes at most this many. Past it a collect is refused, never cut short.
POINTS_MAX = 512
# Only points this close (on x and z) to the spot the set is sent for are sent. A point
# protects 8 blocks around it, so the pack's bot_rules.js holds collect and place to
# NEAR_BLOCKS - 8 of that spot: the two numbers must stay the same on both sides.
NEAR_BLOCKS = 48


def protected_points(
    saved: list[dict[str, Any]], marks: dict[str, Any], spawns: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """One {dim, x, y, z} per protected point, deduplicated. A place saved without a
    height has `y` None, and the pack protects its whole column."""
    seen: set[tuple[Any, ...]] = set()
    out: list[dict[str, Any]] = []
    rows = [
        *saved,
        *marks.get("beacons", []),
        *marks.get("gates", []),
        *(s for s in spawns if s.get("kind") != "none"),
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
