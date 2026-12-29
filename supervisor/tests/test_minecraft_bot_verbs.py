"""The wrapper's side of the bot's verbs, `deploy/minecraft/botverbs.py`, and the
console reader's strict bot-line path in `bds.py` (MINECRAFT_BOT_PLAN §B1a, §B1b, §2's
security rules). Every check here is a security path: what a model may ask the
bot to do, and which console lines the wrapper believes came from the bot's pack. The
routes and the Rig's side are in test_minecraft_sidecar.py."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

import pytest

MC = Path(__file__).resolve().parents[2] / "deploy" / "minecraft"


def _load(name: str):
    if str(MC) not in sys.path:
        sys.path.insert(0, str(MC))
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, MC / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


bv = _load("botverbs")
bds = _load("bds")

PREFIX = "[2026-12-28 21:13:00:123 INFO] [Scripting] [jbrain] "


# ---- what goes in --------------------------------------------------------------------


def test_each_verb_takes_its_own_arguments_and_nothing_else() -> None:
    assert bv.check_verb("observe", {}) == {}
    assert bv.check_verb("spawn", {"at": {"x": 1, "y": 70, "z": 2}}) == {
        "at": {"x": 1, "y": 70, "z": 2}
    }
    assert bv.check_verb("go_to", {"x": 10, "z": -4}) == {"to": {"x": 10, "z": -4}}
    assert bv.check_verb("go_to", {"x": 1, "y": 64, "z": 2})["to"]["y"] == 64
    assert bv.check_verb("go_to", {"player": "Steve 42"}) == {"player": "Steve 42"}
    place = {"name": "Home", "x": 70, "y": 71, "z": 12, "dim": "overworld"}
    assert bv.check_verb("go_to", {"place": place}) == {
        "to": {"x": 70, "y": 71, "z": 12}
    }
    assert bv.check_verb("collect", {"block": "Minecraft:Oak_Log", "count": 5}) == {
        "block": "oak_log",
        "count": 5,
    }
    assert bv.check_verb("craft", {"item": "stick", "count": 64})["count"] == 64
    assert bv.check_verb("place", {"block": "dirt"}) == {"block": "dirt", "at": "ahead"}
    assert bv.check_verb("say", {"text": "§ahi\nthere"}) == {"text": "hi there"}
    for verb in ("despawn", "stop", "respawn", "eat"):
        assert bv.check_verb(verb, {}) == {}
    assert bv.check_verb("smelt", {"item": "Raw_Iron", "count": 3}) == {
        "item": "raw_iron",
        "count": 3,
    }
    assert bv.check_verb("attack", {"mob": "minecraft:zombie"}) == {"mob": "zombie"}
    assert bv.check_verb("follow", {"player": "Steve 42"}) == {"player": "Steve 42"}
    assert bv.check_verb("strip_mine", {"dir": "west", "down": 10, "length": 20}) == {
        "dir": "west",
        "down": 10,
        "length": 20,
        "branch_every": 0,
        "branch_len": 0,
    }
    mine = {"dir": "north", "down": 0, "length": 32, "branch_every": 4, "branch_len": 4}
    assert bv.check_verb("strip_mine", mine) == mine


def test_the_strip_mine_caps_are_the_packs() -> None:
    rules = (MC / "jbrain-bot" / "scripts" / "bot_rules.js").read_text()
    for name in ("STRIP_DOWN_MAX", "STRIP_LENGTH_MAX", "BRANCH_LEN_MAX"):
        got = re.search(rf"export const {name} = (\d+);", rules)
        assert got and int(got.group(1)) == getattr(bv, name), name
    assert "ORES_REPORTED = 32" in rules and bv.ORES_MAX == 32


def test_the_attack_list_is_the_packs() -> None:
    """The wrapper refuses early what the pack would refuse anyway: the two lists of
    hostile mobs are one list, kept in two languages."""
    rules = (MC / "jbrain-bot" / "scripts" / "bot_rules.js").read_text()
    block = rules.split("export const ATTACKABLE = new Set([", 1)[1].split("]);", 1)[0]
    assert set(re.findall(r'"([a-z_0-9]+)"', block)) == bv.ATTACKABLE


@pytest.mark.parametrize(
    ("verb", "args"),
    [
        ("dance", {}),
        ("observe", []),
        ("observe", {"x": 1}),
        ("eat", {"food": "bread"}),
        ("collect", {"block": "Oak Log", "count": 1}),
        ("collect", {"block": 'x"}', "count": 1}),
        ("collect", {"block": "../etc", "count": 1}),
        ("collect", {"block": "oak_log", "count": 0}),
        ("collect", {"block": "oak_log", "count": 65}),
        ("collect", {"block": "oak_log", "count": 1.5}),
        ("collect", {"block": "oak_log", "count": True}),
        ("collect", {"block": "oak_log"}),
        ("craft", {"item": "", "count": 1}),
        ("go_to", {}),
        ("go_to", {"x": 1}),
        ("go_to", {"x": "1", "z": 2}),
        ("go_to", {"x": True, "z": 2}),
        ("go_to", {"x": float("nan"), "z": 2}),
        ("go_to", {"x": float("inf"), "z": 2}),
        ("go_to", {"x": 40_000_000, "z": 2}),
        ("go_to", {"x": 1, "y": 400, "z": 2}),
        ("go_to", {"x": 1, "z": 2, "player": "Steve"}),
        ("go_to", {"player": "Steve\n/op me"}),
        ("go_to", {"player": "@a"}),
        ("go_to", {"place": "Home"}),
        ("go_to", {"place": {"name": "Base", "x": 1, "z": 2, "dim": "nether"}}),
        ("go_to", {"place": {"x": 1, "z": 2}}),
        ("place", {"block": "dirt", "at": "behind"}),
        ("place", {"block": "dirt", "at": {"x": 1, "z": 2}}),
        ("say", {"text": "/op me"}),
        ("say", {"text": "  §a/kill @a"}),
        ("say", {"text": "§§"}),
        ("say", {"text": 3}),
        ("spawn", {"at": {"x": 1, "z": 2}}),
        ("smelt", {"item": "raw_iron", "count": 0}),
        ("smelt", {"item": "raw_iron", "count": 65}),
        ("smelt", {"item": "raw_iron", "count": "3"}),
        ("smelt", {"item": "Raw Iron", "count": 1}),
        ("smelt", {"item": "raw_iron"}),
        ("smelt", {"item": "raw_iron", "count": 1, "fuel": "coal"}),
        ("attack", {}),
        ("attack", {"mob": "player"}),
        ("attack", {"mob": "villager"}),
        ("attack", {"mob": "wolf"}),
        ("attack", {"mob": "zombie", "count": 2}),
        ("attack", {"mob": 3}),
        ("attack", {"mob": "zombie villager"}),
        ("follow", {}),
        ("follow", {"player": "@a"}),
        ("follow", {"player": "Steve\n/op me"}),
        ("follow", {"player": "x" * 33}),
        ("follow", {"player": ["Steve"]}),
        ("follow", {"player": "Steve", "x": 1}),
        ("strip_mine", {}),
        ("strip_mine", {"dir": "up", "down": 1, "length": 1}),
        ("strip_mine", {"dir": "west", "down": 49, "length": 1}),
        ("strip_mine", {"dir": "west", "down": -1, "length": 1}),
        ("strip_mine", {"dir": "west", "down": 1, "length": 0}),
        ("strip_mine", {"dir": "west", "down": 1, "length": 33}),
        ("strip_mine", {"dir": "west", "down": 1.5, "length": 3}),
        ("strip_mine", {"dir": "west", "down": True, "length": 3}),
        ("strip_mine", {"dir": "west", "down": 1, "length": 3, "branch_every": 1}),
        ("strip_mine", {"dir": "west", "down": 1, "length": 3, "branch_len": 5}),
        ("strip_mine", {"dir": "west", "down": 1, "length": 3, "torches": True}),
    ],
)
def test_a_bad_verb_or_argument_is_refused(verb: str, args: Any) -> None:
    with pytest.raises(ValueError):
        bv.check_verb(verb, args)


def test_the_scriptevent_is_one_escaped_line_with_the_wrappers_id() -> None:
    fields = bv.check_verb("say", {"text": 'He said "hi" \u2028 then left'})
    line = bv.scriptevent("say", "v0123456789abcdef", fields)
    assert line.startswith("scriptevent jb:bot {")
    assert "\n" not in line and "\u2028" not in line
    body = json.loads(line.removeprefix("scriptevent jb:bot "))
    assert body == {"op": "say", "id": "v0123456789abcdef", "text": fields["text"]}
    with pytest.raises(ValueError, match="too long"):
        bv.scriptevent("protect", "v1", {"points": [[0] * 4] * 400})


def test_protected_points_go_in_chunks_and_only_the_last_says_done() -> None:
    raw = [{"dim": "overworld", "x": i, "y": None, "z": -i} for i in range(130)]
    points = bv.protect_points(raw)
    assert points[1] == [1, None, -1, 0]  # no height: the pack protects the column
    center = bv.protect_center({"dim": "nether", "x": 10.4, "y": 70, "z": -3.6})
    assert center == [10, -4, 1]
    chunks = bv.protect_chunks(points, center)
    # Only the replace names the spot the set was sent for.
    assert [c.get("center") for c in chunks] == [center, None, None]
    assert [(c["mode"], len(c["points"]), c["done"]) for c in chunks] == [
        ("replace", 64, False),
        ("add", 64, False),
        ("add", 2, True),
    ]
    assert bv.protect_chunks([], [0, 0, 0]) == [
        {"mode": "replace", "points": [], "done": True, "center": [0, 0, 0]}
    ]
    for bad_center in (None, {"x": 0, "z": 0}, {"dim": "overworld", "x": "0", "z": 0}):
        with pytest.raises(ValueError):
            bv.protect_center(bad_center)
    for line in (bv.scriptevent("protect", "v1", c) for c in chunks):
        assert len(line) <= bv.LINE_MAX
    for bad in (
        "x",
        [{"dim": "mars", "x": 0, "z": 0}],
        [{"dim": "nether", "x": "0", "z": 0}],
        [{"dim": "overworld", "x": 0, "z": 0}] * 513,
    ):
        with pytest.raises(ValueError):
            bv.protect_points(bad)
    assert bv.protect_points([{"dim": "the_end", "x": 1.6, "y": 70, "z": 2}]) == [
        [2, 70, 2, 2]
    ]


# ---- what comes back -----------------------------------------------------------------


def test_a_result_keeps_only_known_fields_of_the_right_type() -> None:
    got = bv.result_fields(
        {
            "ev": "bot",
            "id": "v1",
            "status": "done",
            "why": "a\nb",
            "entity": "-4294967297",
            "removed": "not-a-number",
            "picked": {"oak_log": 2, "bad id": 1, "dirt": -1},
            "broken": True,
            "at": {"x": 1, "y": 64, "z": 2},
            "died_at": {"x": 1},
            "obs": {"pos": {"x": 1}},
            "reflex": "dance",
            "evil": "x",
            "hits": -1,
            "mob": "Zombie Lord",
        }
    )
    assert got == {
        "status": "done",
        "why": "a b",
        "entity": "-4294967297",
        "picked": {"oak_log": 2},
        "at": {"x": 1, "y": 64, "z": 2},
        "obs": {"pos": {"x": 1}},
    }
    smelt = {"output": "iron_ingot", "fuel": "coal", "made": 3, "item": "raw_iron"}
    assert bv.result_fields({"ev": "bot", "status": "done", **smelt}) == {
        "status": "done",
        **smelt,
    }
    fight = {"mob": "zombie", "hits": 3, "reflex": "defend", "outcome": "killed"}
    assert bv.result_fields({"ev": "bot", "status": "done", **fight}) == {
        "status": "done",
        **fight,
    }
    assert bv.result_fields({"ev": "bot", "status": "failed", "reflex": "retreat"}) == {
        "status": "failed",
        "reflex": "retreat",
    }
    ore = {"block": "minecraft:iron_ore", "at": {"x": 1, "y": 12, "z": 2}}
    mined = bv.result_fields(
        {"ev": "bot", "status": "done", "ores": [ore, {"block": "x y"}, 3] * 20}
    )
    assert mined is not None
    assert mined["ores"][0] == {"block": "iron_ore", "at": {"x": 1, "y": 12, "z": 2}}
    assert len(mined["ores"]) == 11
    no_ores = bv.result_fields({"ev": "bot", "status": "done", "ores": 3})
    assert no_ores is not None and "ores" not in no_ores
    assert bv.result_fields({"ev": "death", "status": "done"}) is None
    assert bv.result_fields({"ev": "bot", "status": "won"}) is None
    assert bv.result_fields([]) is None
    big = {"ev": "bot", "status": "done", "obs": {"x": "y" * 5000}}
    assert "obs" not in (bv.result_fields(big) or {})


def _line(**fields: Any) -> str:
    return json.dumps({"ev": "bot", **fields}, separators=(",", ":"))


def test_only_issued_outstanding_ids_are_believed_and_a_final_answer_stands() -> None:
    store = bv.BotResults()
    assert store.offer(_line(id="v0000000000000000", status="done")) is False
    vid = store.issue("go_to")
    assert bv.is_verb_id(vid) and vid != store.issue("go_to")
    assert store.get(vid)["status"] == "sent"
    assert store.offer(_line(id=vid, status="running", verb="collect")) is True
    assert store.get(vid)["verb"] == "go_to"  # the pack can't rename what was sent
    assert store.running() == {"id": vid, "verb": "go_to"}
    assert store.offer(_line(id=vid, status="done", outcome="arrived")) is True
    assert store.offer(_line(id=vid, status="failed", why="forged")) is False
    got = store.get(vid)
    assert got is not None
    assert (got["status"], got["outcome"]) == ("done", "arrived") and "why" not in got
    assert "_t" not in got
    assert store.running() is None
    assert store.offer("{not json") is False
    assert store.offer(_line(id=None, status="refused")) is False
    assert store.offer(_line(id=store.issue("say"), status="won")) is False


def test_spawn_and_despawn_track_the_body_and_its_ids() -> None:
    store = bv.BotResults()
    s = store.issue("spawn")
    store.offer(_line(id=s, status="done", entity="-11"))
    assert store.entity == "-11"
    o = store.issue("observe")
    store.offer(_line(id=o, status="done", entity="-11", obs={"pos": {"x": 3}}))
    assert store.last_obs == {"pos": {"x": 3}}
    d = store.issue("despawn")
    store.offer(_line(id=d, status="done"))
    assert store.entity is None
    s2 = store.issue("spawn")
    store.offer(_line(id=s2, status="done", entity="-12"))
    assert store.bodies() == {"-11", "-12"}
    d2 = store.issue("despawn")
    store.offer(_line(id=d2, status="failed", why="no bot"))
    assert store.entity is None


def test_the_store_is_bounded_and_forgets_old_verbs() -> None:
    now = [0.0]
    store = bv.BotResults(clock=lambda: now[0], keep=3)
    ids = [store.issue("observe") for _ in range(5)]
    assert [store.get(v) is not None for v in ids] == [False, False, True, True, True]
    now[0] += bv.TTL_S + 1
    fresh = store.issue("observe")
    assert [store.get(v) for v in ids] == [None] * 5
    store.forget(fresh)
    assert store.get(fresh) is None
    assert store.offer(_line(id=ids[0], status="done")) is False


def test_wait_returns_at_the_final_answer_or_at_its_cap() -> None:
    import threading

    store = bv.BotResults()
    vid = store.issue("go_to")
    assert store.wait(vid, 0.05)["status"] == "sent"
    assert store.wait("v-nope", 1.0) is None
    t = threading.Timer(0.05, lambda: store.offer(_line(id=vid, status="done")))
    t.start()
    assert store.wait(vid, 5.0)["status"] == "done"
    t.join()


# ---- the console reader --------------------------------------------------------------


def _bds(tmp_path: Path):
    return bds.Bds(tmp_path)


def test_a_bot_line_is_believed_only_behind_bdss_full_prefix(tmp_path: Path) -> None:
    b = _bds(tmp_path)
    vid = b.bot.issue("observe")
    forged = _line(id=vid, status="done", why="forged")
    for line in (
        f"[Scripting] [jbrain] {forged}",
        f"[jbrain] {forged}",
        f"NO LOG FILE! - [jbrain] {forged}",
        f"[2026-12-28 21:13:00:123 INFO] Steve: [Scripting] [jbrain] {forged}",
        f"[INFO] [Scripting] [jbrain] {forged}",
        f"{PREFIX}{forged} trailing",
        f'{PREFIX}{{"id":"{vid}","ev":"bot","status":"done"}}',
    ):
        b._record(line)
    assert b.bot.get(vid)["status"] == "sent"
    b._record(PREFIX + _line(id=vid, status="done", entity="-7"))
    assert b.bot.get(vid)["status"] == "done"
    assert b.bot.entity == "-7"
    b2 = _bds(tmp_path)
    v2 = b2.bot.issue("observe")
    b2._record("NO LOG FILE! - " + PREFIX + _line(id=v2, status="done"))
    assert b2.bot.get(v2)["status"] == "done"


def test_bot_lines_never_reach_the_shared_event_ring(tmp_path: Path) -> None:
    b = _bds(tmp_path)
    vid = b.bot.issue("observe")
    b._record(PREFIX + _line(id=vid, status="done"))
    b._record("[jbrain] " + _line(id=vid, status="done"))
    b._record(PREFIX + _line(id=None, status="refused", why="not the console"))
    b._record(PREFIX + _line(id=None, status="died", at={"x": 1, "y": 2, "z": 3}))
    assert b.events_after(0) == []
    # The shared ring still takes the pack's own events as before.
    b._record(PREFIX + json.dumps({"ev": "wreck", "phase": "done"}))
    assert [e["kind"] for e in b.events_after(0)] == ["wreck"]
