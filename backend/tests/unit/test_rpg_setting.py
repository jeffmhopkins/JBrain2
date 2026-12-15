"""Setting packs: the built-in one loads, and a bad pack is refused with a reason."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from jbrain.rpg import setting as s
from jbrain.rpg.engine import new_character

GOOD = {
    "id": "t",
    "name": "Test Reach",
    "premise": "A place.",
    "ship": {"name": "Tub", "systems": {"drive": 1, "comms": 1, "weapons": 0}},
    "playbooks": [{"name": "Pilot", "blurb": "Flies.", "abilities": ["Steady hands"]}],
    "factions": [{"name": "F", "about": "Wants."}],
    "places": [{"name": "P", "about": "Is."}],
    "starter_hooks": [
        {"id": "h", "title": "H", "pitch": "Go.", "clocks": [{"name": "Doom", "segments": 4}]}
    ],
}


def pack(**changes: object) -> str:
    # Through JSON so a repeated object is written twice, not as a YAML alias, which packs refuse.
    return yaml.safe_dump(json.loads(json.dumps({**GOOD, **changes})))


def test_the_built_in_setting_loads_and_makes_characters() -> None:
    settings = s.load_settings()
    reach = settings["kestrel_reach"]
    assert reach.ship_systems == {"drive": 2, "comms": 1, "weapons": 1}
    assert "Pilot" in reach.playbook_names and len(reach.starter_hooks) >= 2
    assert reach.playbook("Pilot").abilities
    assert reach.gm_notes
    c = new_character(
        "Rook", "Pilot", {"fly": 2, "scan": 2, "sneak": 2, "charm": 1}, reach.playbook_names
    )
    assert c.playbook == "Pilot"
    with pytest.raises(s.SettingError):
        reach.playbook("Bard")


def test_a_good_pack_parses() -> None:
    got = s.parse_setting(pack())
    assert got.starter_hooks[0].clocks == (("Doom", 4),) and got.gm_notes == ""


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ("x" * (s.MAX_PACK_CHARS + 1), "larger than"),
        ("a: [", "not valid YAML"),
        ("- 1", "not a mapping"),
        (pack(name=""), "missing `name`"),
        (pack(ship={"name": "x"}), "ship"),
        (pack(ship={"name": "x", "systems": {"drive": 4, "comms": 1, "weapons": 1}}), "0 to 3"),
        (pack(playbooks=[]), "non-empty list"),
        (pack(playbooks=[{"name": "A", "blurb": "b"}]), "at least one ability"),
        (pack(playbooks=[{"name": "A", "blurb": "b", "abilities": ["x"]}] * 2), "unique"),
        (pack(starter_hooks=[GOOD["starter_hooks"][0]] * 2), "unique"),  # type: ignore[index]
        (pack(starter_hooks=[{"id": "h", "title": "H", "pitch": "p", "clocks": ["x"]}]), "mapping"),
        (
            pack(
                starter_hooks=[
                    {
                        "id": "h",
                        "title": "H",
                        "pitch": "p",
                        "clocks": [{"name": "c", "segments": 5}],
                    }
                ]
            ),
            "4, 6, 8 or 12",
        ),
        (
            pack(
                starter_hooks=[
                    {
                        **GOOD["starter_hooks"][0],
                        "clocks": [  # type: ignore[index]
                            {"name": "c", "segments": 12}
                        ],
                    }
                ]
            ),
            "4, 6 or 8",
        ),
    ],
)
def test_a_bad_pack_is_refused_with_a_reason(text: str, match: str) -> None:
    with pytest.raises(s.SettingError, match=match):
        s.parse_setting(text)


def test_a_pack_s_look_is_one_line_of_its_art_block() -> None:
    assert s.parse_setting(pack()).look == ""
    got = s.parse_setting(pack(art={"look": "  Frost on steel,\n sodium-orange light. "}))
    assert got.look == "Frost on steel, sodium-orange light."
    # Always its own sentence, so it never runs on into a scene's words.
    assert s.parse_setting(pack(art={"look": "frost on steel"})).look == "frost on steel."
    assert s.parse_setting(pack(art={"look": None})).look == ""


def test_a_pack_s_mood_and_places_are_words_to_paint() -> None:
    got = s.parse_setting(
        traveller(
            starter_hooks=GOOD["starter_hooks"],
            art={
                "mood": [{"id": "feel", "words": " A frozen\n corridor. "}],
                "places": [
                    {"id": "hub", "name": "The Hub", "words": "Dead screens.", "chapter": "h"},
                    {"id": "dock", "name": "The Dock", "words": "An open bay."},
                ],
            },
        )
    )
    assert got.art.mood == (s.ArtPiece("feel", "A frozen corridor."),)
    assert got.art.places == (
        s.ArtPiece("hub", "Dead screens.", "The Hub", "h"),
        s.ArtPiece("dock", "An open bay.", "The Dock"),
    )
    # Only a Traveller game pins a chapter, so a dice-pool pack's places name none.
    chaptered = {"places": [{"id": "hub", "name": "Hub", "words": "w", "chapter": "h"}]}
    with pytest.raises(s.SettingError, match="no chapter"):
        s.parse_setting(pack(art=chaptered))


@pytest.mark.parametrize(
    ("art", "match"),
    [
        ("cold", "`art` must be a mapping"),
        ({"look": 3}, "`look` must be text"),
        ({"look": "x" * (s.ART_LOOK_MAX + 1)}, "at most"),
        # A key no wave reads fails loudly here rather than being lost.
        ({"look": "x", "scenes": []}, "not `scenes`"),
        ({"mood": "x"}, "list of mappings"),
        ({"mood": [{"id": f"m{i}", "words": "w"} for i in range(3)]}, "at most 2"),
        ({"mood": [{"id": "Bad Id", "words": "w"}]}, "lower-case"),
        ({"mood": [{"id": "m1", "words": "w"}, {"id": "m1", "words": "v"}]}, "unique"),
        ({"mood": [{"id": "m1", "words": "x" * (s.ART_WORDS_MAX + 1)}]}, "at most"),
        ({"places": [{"id": "hub", "words": "w"}]}, "missing `name`"),
        ({"places": [{"id": "hub", "name": "x" * 121, "words": "w"}]}, "at most"),
        ({"places": [{"id": "hub", "name": "Hub", "words": "w", "chapter": "nope"}]}, "no chapter"),
    ],
)
def test_a_bad_art_block_is_refused(art: object, match: str) -> None:
    with pytest.raises(s.SettingError, match=match):
        s.parse_setting(pack(art=art))


def test_pack_ids_must_match_their_files(tmp_path: Path) -> None:
    (tmp_path / "other.yaml").write_text(pack(), encoding="utf-8")
    with pytest.raises(s.SettingError, match="file name"):
        s.load_settings(tmp_path)


PLOT = {
    "id": "p",
    "kind": "mid",
    "title": "P",
    "pitch": "Go.",
    "thread": {"name": "T", "pitch": "Long."},
}


def test_plots_carry_their_kind_sessions_clocks_and_thread() -> None:
    got = s.parse_setting(
        pack(plots=[PLOT, {"id": "o", "kind": "one_off", "title": "O", "pitch": "Quick."}]),
        private=True,
    )
    mid, one = got.plots
    assert (mid.kind, mid.sessions, mid.thread) == ("mid", 2, s.Thread("T", "Long."))
    assert (one.sessions, one.thread, one.clocks) == (1, None, ())
    assert got.private and got.credit == ""
    reach = s.load_settings()["kestrel_reach"]
    assert {p.kind for p in reach.plots} == set(s.PLOT_KINDS)
    assert all(p.thread for p in reach.plots if p.kind == "end")


@pytest.mark.parametrize(
    ("plot", "match"),
    [
        ({**PLOT, "kind": "starter"}, "`kind` is one of"),
        ({**PLOT, "sessions": 4}, "2 to 3 sessions"),
        ({**PLOT, "sessions": True}, "2 to 3 sessions"),
        ({**PLOT, "kind": "end", "sessions": 3, "thread": None}, "names one"),
        ({**PLOT, "kind": "one_off", "sessions": 1}, "opens no thread"),
        ({**PLOT, "thread": "T"}, "must be a mapping"),
        ({**PLOT, "id": "h"}, "ids must be unique"),
    ],
)
def test_a_bad_plot_is_refused(plot: dict, match: str) -> None:
    with pytest.raises(s.SettingError, match=match):
        s.parse_setting(pack(plots=[plot]))


def test_plots_must_be_a_list_of_mappings() -> None:
    with pytest.raises(s.SettingError, match="list of mappings"):
        s.parse_setting(pack(plots=["x"]))


def test_a_pack_may_not_use_aliases_or_unreadable_values() -> None:
    bomb = "a: &a [x, x]\nb: &b [*a, *a]\ngm_notes: *b\n"
    with pytest.raises(s.SettingError, match="anchors or aliases"):
        s.parse_setting(bomb)
    with pytest.raises(s.SettingError, match="too large"):
        s.parse_setting("n: " + "9" * 5000)
    with pytest.raises(s.SettingError, match="`gm_notes` must be text"):
        s.parse_setting(pack(gm_notes=["x"]))
    with pytest.raises(s.SettingError, match="list of names"):
        s.parse_setting(pack(playbooks=[{"name": "A", "blurb": "b", "abilities": [["x"]]}]))


CAST = [
    {"id": "a", "name": "Ana", "faction": "F", "known": "A pilot.", "wants": "W", "notes": "N"},
    {"id": "b", "name": "Bo"},
]


def test_hooks_and_plots_carry_their_own_secrets_and_cast() -> None:
    got = s.parse_setting(
        pack(
            cast=CAST,
            starter_hooks=[{**GOOD["starter_hooks"][0], "gm_notes": "Hid.", "cast": ["a"]}],  # type: ignore[index]
            plots=[{**PLOT, "gm_notes": "Deep.", "cast": ["a", "b"]}],
        )
    )
    hook, plot = got.starter_hooks[0], got.plots[0]
    assert (hook.gm_notes, hook.cast, plot.gm_notes) == ("Hid.", ("a",), "Deep.")
    assert got.source("h") is hook and got.source("p") is plot and got.source("x") is None
    assert [c.name for c in got.cast_of(plot)] == ["Ana", "Bo"]
    assert got.cast[0] == s.CastMember("a", "Ana", "F", "A pilot.", "W", "N")
    assert got.cast[1] == s.CastMember("b", "Bo", "", "", "", "")
    assert s.parse_setting(pack()).cast == ()


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"cast": "x"}, "list of mappings"),
        ({"cast": [{"id": "a"}]}, "missing `name`"),
        ({"cast": CAST + [CAST[0]]}, "cast ids must be unique"),
        ({"cast": [{**CAST[0], "wants": ["x"]}]}, "`wants` must be text"),
        ({"plots": [{**PLOT, "cast": "a"}]}, "list of cast ids"),
        ({"plots": [{**PLOT, "cast": ["ghost"]}]}, "names cast not in the pack: ghost"),
        ({"cast": [{"id": "x", "name": "N" * 121}]}, "past 120 characters"),
        ({"cast": [{"id": "x", "name": "N", "notes": "n" * 1001}]}, "a field past 1000"),
        ({"cast": [{"id": f"c{i}", "name": f"N{i}"} for i in range(201)]}, "at most 200"),
        ({"cast": [{"id": "x", "name": "!!"}, {"id": "y", "name": "??"}]}, "differ by more"),
        ({"plots": [{**PLOT, "gm_notes": "n" * 12_001}]}, "past 12000 characters"),
    ],
)
def test_a_bad_cast_is_refused(changes: dict, match: str) -> None:
    with pytest.raises(s.SettingError, match=match):
        s.parse_setting(pack(**changes))


def test_the_pure_python_loader_refuses_aliases_where_libyaml_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(s, "_CLoader", None)
    with pytest.raises(s.SettingError, match="anchors or aliases"):
        s.parse_setting("a: &a [x, x]\nb: *a\n")
    assert s.parse_setting(pack()).name == "Test Reach"


def test_a_pack_nested_past_the_parsers_depth_is_refused() -> None:
    with pytest.raises(s.SettingError, match="nested too deeply|not valid YAML"):
        s.parse_setting("a: " + "[" * 5_000)


def test_deep_nesting_is_refused_before_libyaml_can_overflow_its_stack() -> None:
    # Run apart: a regression would kill the process with SIGSEGV, not fail an assertion.
    code = (
        "from jbrain.rpg import setting as s\n"
        "assert s._CLoader is not None\n"
        "for text in ('[' * 100000 + ']' * 100000, 'a: {' * 50000 + '}' * 50000):\n"
        "    try:\n"
        "        s.read_yaml(text, 'x', 10**7)\n"
        "    except s.SettingError as exc:\n"
        "        assert 'nested too deeply' in str(exc), exc\n"
        "    else:\n"
        "        raise AssertionError('parsed')\n"
        "print('ok')\n"
    )
    got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert got.returncode == 0 and got.stdout.strip() == "ok", got.stderr[-2000:]
    # The top mapping is one level: the cap holds exactly MAX_DEPTH.
    lists = s.MAX_DEPTH - 1
    assert "a" in s.read_yaml("a: " + "[" * lists + "]" * lists, "x", 10_000)
    with pytest.raises(s.SettingError, match="nested too deeply"):
        s.read_yaml("a: " + "[" * (lists + 1) + "]" * (lists + 1), "x", 10_000)


TRAVELLER = {
    "id": "lanes",
    "name": "Far Lanes",
    "ruleset": "traveller",
    "rules_pack": "starwright_rules",
    "premise": "An invented crew.",
}


def traveller(**changes: object) -> str:
    return yaml.safe_dump({**TRAVELLER, **changes})


def test_a_pack_runs_on_the_dice_pool_rules_unless_it_names_another() -> None:
    assert s.parse_setting(pack()).ruleset == "fitd"
    got = s.parse_setting(traveller(ship={"name": "The Kettle"}))
    assert got.ruleset == "traveller" and got.rules_pack == "starwright_rules"
    assert got.ship_name == "The Kettle" and got.ship_systems == {}
    assert got.playbooks == () and got.starter_hooks == () and got.factions == ()
    assert s.parse_setting(traveller()).ship_name == ""


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (pack(ruleset="gurps"), "`ruleset` is one of"),
        (pack(rules_pack="x"), "only a Traveller setting"),
        (traveller(rules_pack=None), "missing `rules_pack`"),
        (traveller(rules_pack="../core"), "a rules pack's id"),
        (traveller(ship={"name": "K", "systems": {"drive": 1}}), "no FitD systems"),
        (traveller(ship="K"), "`ship` must be a mapping"),
        (traveller(playbooks=GOOD["playbooks"]), "a career, not a playbook"),
    ],
)
def test_a_bad_traveller_setting_is_refused(text: str, match: str) -> None:
    with pytest.raises(s.SettingError, match=match):
        s.parse_setting(text)


def test_a_traveller_setting_names_its_books_and_a_chapter_its_sections() -> None:
    raw = {
        "id": "far_lanes",
        "name": "Far Lanes",
        "ruleset": "traveller",
        "rules_pack": "starwright_rules",
        "premise": "An invented crew.",
        "books": ["far_book", "far_book_two"],
        "starter_hooks": [
            {"id": "open", "title": "Open", "pitch": "Go.", "sections": ["Arrival,  p4"]}
        ],
        "plots": [
            {"id": "m", "kind": "one_off", "title": "M", "pitch": "P.", "sections": ["Dock, p5"]}
        ],
    }
    got = s.parse_setting(yaml.safe_dump(raw))
    assert got.books == ("far_book", "far_book_two")
    assert got.starter_hooks[0].sections == ("Arrival, p4",)
    assert got.plots[0].sections == ("Dock, p5",)
    for change, match in (
        ({"books": ["Bad Id"]}, "book ids"),
        ({"books": "far_book"}, "list of names"),
        ({"books": [f"b{i:02d}" for i in range(41)]}, "at most 40"),
    ):
        with pytest.raises(s.SettingError, match=match):
            s.parse_setting(yaml.safe_dump({**raw, **change}))
    fitd = yaml.safe_load((Path(s.__file__).parent / "settings" / "kestrel_reach.yaml").read_text())
    with pytest.raises(s.SettingError, match="only a Traveller setting reads"):
        s.parse_setting(yaml.safe_dump({**fitd, "books": ["far_book"]}))
