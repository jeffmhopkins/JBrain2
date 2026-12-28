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
# Only points this close to the bot can matter to one verb: collect reaches 32 blocks,
# and a point protects 8 blocks around it, with room to spare.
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


def near(points: list[dict[str, Any]], pos: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The overworld points within NEAR_BLOCKS of the bot, or every point while its
    position is unknown (none observed yet)."""
    if not pos or pos.get("x") is None or pos.get("z") is None:
        return points
    return [
        p
        for p in points
        if p["dim"] == "overworld"
        and abs(p["x"] - pos["x"]) <= NEAR_BLOCKS
        and abs(p["z"] - pos["z"]) <= NEAR_BLOCKS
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
