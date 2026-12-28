"""The bot's protected points and saved-place lookup (MINECRAFT_BOT_PLAN §B1a,
`jbrain.minecraft.bot`): every saved place, beacon, gate and bed the box knows keeps
`collect` 8 blocks away, and a place name becomes coordinates before the wrapper sees it."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.minecraft import bot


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
    ]
    assert bot.protected_points(saved, marks, spawns) == [
        {"dim": "overworld", "x": 70, "y": 71, "z": 12},
        {"dim": "overworld", "x": 1, "y": None, "z": 2},
        {"dim": "nether", "x": -5, "y": 40, "z": 9},
        {"dim": "overworld", "x": 10, "y": 64, "z": 10},
    ]
    many = [{"dim": "overworld", "x": i, "y": 64, "z": 0} for i in range(600)]
    assert len(bot.protected_points(many, {}, [])) == 600  # never cut: the route refuses


def test_only_overworld_points_near_the_bot_are_sent() -> None:
    points = [
        {"dim": "overworld", "x": 10, "y": 64, "z": 40},
        {"dim": "overworld", "x": 10, "y": 64, "z": 60},
        {"dim": "nether", "x": 0, "y": 64, "z": 0},
    ]
    assert bot.near(points, {"x": 0, "y": 64, "z": 0}) == points[:1]
    assert bot.near(points, None) == points
    assert bot.near(points, {"y": 3}) == points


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
