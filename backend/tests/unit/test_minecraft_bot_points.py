"""The bot's protected points and saved-place lookup (MINECRAFT_BOT_PLAN §B1a,
`jbrain.minecraft.bot`): every saved place, beacon, gate and bed the box knows keeps
`collect` 8 blocks away, and a place name becomes coordinates before the wrapper sees it."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.minecraft import bot


def _at(x: int) -> dict[str, Any]:
    return {"dim": "overworld", "x": x, "y": 64, "z": 0}


def test_every_kind_of_point_counts_once_and_no_bed_is_no_point() -> None:
    saved = [
        {"name": "Home", "dim": "overworld", "x": 70, "y": 71, "z": 12},
        {"name": "Roof", "dim": "overworld", "x": 1, "y": None, "z": 2},
    ]
    marks = {
        "beacons": [{"dim": "overworld", "x": 70, "y": 71, "z": 12}],
        "gates": [{"id": 3, "dim": "nether", "x": -5, "y": 40, "z": 9}],
    }
    spawns = [
        {"kind": "bed", "dim": "overworld", "x": 10, "y": 64, "z": 10},
        {"kind": "none", "dim": None, "x": None, "y": None, "z": None},
        {"kind": "other", "dim": "mars", "x": 1, "y": 1, "z": 1},
        # The bot's own bed is its home, never a point that keeps it away.
        {"kind": "bed", "xuid": "name:JB-Bot", "gamertag": "JB-Bot", **_at(40)},
        {"kind": "bed", "xuid": "name:JB-Bot(2)", "gamertag": "JB-Bot(2)", **_at(41)},
        {"kind": "bed", "xuid": "name:JB-Botany", "gamertag": "JB-Botany", **_at(42)},
        # A signed-in player (an xuid) is protected whatever their name.
        {"kind": "bed", "xuid": "2535", "gamertag": "JB-Bot", **_at(43)},
    ]
    assert bot.protected_points(saved, marks, spawns) == [
        {"dim": "overworld", "x": 70, "y": 71, "z": 12},
        {"dim": "overworld", "x": 1, "y": None, "z": 2},
        {"dim": "nether", "x": -5, "y": 40, "z": 9},
        {"dim": "overworld", "x": 10, "y": 64, "z": 10},
        {"dim": "overworld", "x": 42, "y": 64, "z": 0},
        {"dim": "overworld", "x": 43, "y": 64, "z": 0},
    ]
    many = [{"dim": "overworld", "x": i, "y": 64, "z": 0} for i in range(600)]
    assert len(bot.protected_points(many, {}, [])) == 600  # never cut: the route refuses


def test_only_points_near_the_bot_in_its_dimension_are_sent() -> None:
    points = [
        {"dim": "overworld", "x": 10, "y": 64, "z": 48},
        {"dim": "overworld", "x": 10, "y": 64, "z": 49},
        {"dim": "nether", "x": 0, "y": 64, "z": 0},
    ]
    assert bot.near(points, {"dim": "overworld", "x": 0, "z": 0}) == points[:1]
    assert bot.near(points, {"dim": "nether", "x": 5, "z": 5}) == points[2:]


def test_where_the_bot_stands_is_read_from_its_observation_or_not_at_all() -> None:
    obs = {"pos": {"x": 3.5, "y": 64, "z": -2}, "dim": "the_end"}
    assert bot.spot_of(obs) == {"dim": "the_end", "x": 3.5, "z": -2}
    for bad in (
        None,
        "obs",
        {"pos": {"x": 1, "z": 2}},
        {"pos": {"x": 1, "z": 2}, "dim": "mars"},
        {"pos": [1, 2, 3], "dim": "overworld"},
        {"pos": {"x": "1", "z": 2}, "dim": "overworld"},
        {"pos": {"x": False, "z": 2}, "dim": "overworld"},
    ):
        assert bot.spot_of(bad) is None


async def test_gather_reads_places_markers_and_spawns_for_one_world(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    def reader(key: str, value: Any):
        async def read(_maker: Any, world: str) -> Any:
            asked.append(f"{key}:{world}")
            return value

        return read

    monkeypatch.setattr(
        bot.places,
        "for_world",
        reader("places", {"places": [{"dim": "overworld", "x": 1, "y": 2, "z": 3}]}),
    )
    monkeypatch.setattr(bot.markers, "for_world", reader("markers", {"beacons": [], "gates": []}))
    monkeypatch.setattr(
        bot.spawnpoints,
        "for_world",
        reader("spawns", {"spawns": [{"kind": "bed", "dim": "overworld", "x": 4, "y": 5, "z": 6}]}),
    )
    got = await bot.gather(object(), "castle")  # type: ignore[arg-type]
    assert [p["x"] for p in got] == [1, 4]
    assert asked == ["places:castle", "markers:castle", "spawns:castle"]


def test_a_place_is_found_by_name_and_owner() -> None:
    saved = [
        {"name": "Home", "gamertag": "BlockyFox", "dim": "overworld", "x": 1, "y": 2, "z": 3},
        {"name": "home", "gamertag": "Mira_P", "dim": "overworld", "x": 4, "y": None, "z": 6},
        {"name": "Mine", "gamertag": "Mira_P", "dim": "overworld", "x": 7, "y": 8, "z": 9},
    ]
    assert bot.find_place(saved, "MINE", None)["x"] == 7
    assert bot.find_place(saved, "home", "blockyfox") == {
        "name": "Home",
        "dim": "overworld",
        "x": 1,
        "y": 2,
        "z": 3,
    }
    with pytest.raises(ValueError, match="BlockyFox, Mira_P"):
        bot.find_place(saved, "home", None)
    with pytest.raises(LookupError):
        bot.find_place(saved, "Mine", "BlockyFox")
