"""The Traveller rules pack: a good pack parses into its glossary, skills, tables and sections, a
bad one is refused with a reason, and the library keeps packs as the private settings are kept.

Every name and line here is invented: no book text is ever committed (plan §1)."""

from __future__ import annotations

import copy
import json
from typing import Any

import pytest
import yaml

from jbrain.rpg import setting as s
from jbrain.rpg.traveller import pack as p
from tests.unit.test_rpg_campaign import CTX, Blobs, Kv

GOOD: dict[str, Any] = {
    "kind": "rules",
    "ruleset": "traveller",
    "id": "starwright_rules",
    "name": "Starwright Rules",
    "edition": 2031,
    "credit": "An invented pack for tests.",
    "glossary": [
        {
            "id": "fold_drive",
            "term": "Fold drive",
            "aka": ["fold", "F-drive"],
            "kind": "tech",
            "summary": "Moves a ship between two places in a week of folded time.",
            "pages": "12-13",
            "see": ["fold_limit"],
        },
        {
            "id": "fold_limit",
            "term": "Fold limit",
            "kind": "rule",
            "summary": "How close to a mass a fold may start.",
            "pages": 14,
        },
    ],
    "skills": [
        {
            "id": "hull_welding",
            "name": "Hull Welding",
            "summary": "Joining plates in vacuum.",
            "pages": "40",
            "specialities": [{"id": "arc", "name": "Arc"}, {"id": "cold", "name": "Cold"}],
        },
        {"id": "star_reading", "name": "Star Reading", "summary": "Charts.", "pages": "41"},
    ],
    "tables": [
        {
            "id": "mishap",
            "name": "Mishap",
            "pages": "50",
            "dice": "2D",
            "rows": [
                {"roll": "2-", "text": "Lose a finger."},
                {"roll": "3-6", "text": "A scar."},
                {"roll": "7", "text": "Nothing."},
                {"roll": "8+", "text": "A story."},
            ],
        }
    ],
    "careers": [
        {
            "id": "hauler",
            "name": "Hauler",
            "pages": "60-62",
            "qualification": {"characteristic": "END", "target": 6},
            "events": {2: {"text": "A long haul."}, 12: {"text": "A bonus."}},
            "since": "2031-01-02",
        }
    ],
    "packages": [{"id": "crew", "name": "Crew", "skills": ["Hull Welding", "Star Reading"]}],
}


def text(**changes: Any) -> str:
    # Through JSON so a repeated object is written twice, not as a YAML alias, which packs refuse.
    return yaml.safe_dump(json.loads(json.dumps({**GOOD, **changes})))


def test_a_good_pack_parses() -> None:
    raw = yaml.safe_dump(GOOD)
    assert "'2031-01-02'" in raw
    # Unquoted, YAML reads a date.
    got = p.parse_rules_pack(raw.replace("'2031-01-02'", "2031-01-02"))
    assert got.id == "starwright_rules" and got.edition == "2031" and got.private
    assert [e.id for e in got.glossary] == ["fold_drive", "fold_limit"]
    assert got.glossary[1].pages == "14" and got.glossary[0].aka == ("fold", "F-drive")
    assert got.counts() == {
        "glossary": 2,
        "skills": 2,
        "tables": 1,
        "education": 0,
        "careers": 1,
        "equipment": 0,
        "weapons": 0,
        "armour": 0,
        "vehicles": 0,
        "spacecraft": 0,
        "trade": 0,
        "packages": 1,
        "benefit_items": 0,
        "reference_tables": 0,
        "uwp": 0,
    }
    hauler = got.section("careers")["hauler"]
    # YAML's integer keys and dates come out as JSON would hold them.
    assert set(hauler["events"]) == {"2", "12"} and hauler["since"] == "2031-01-02"
    assert got.section("nothing") == {}
    json.dumps({k: dict(v) for k, v in got.sections.items()}, default=dict)


def test_glossary_terms_are_found_by_any_name_in_any_case() -> None:
    got = p.parse_rules_pack(text())
    assert got.term("FOLD DRIVE") is got.term("f-drive") is got.term("fold_drive")
    assert got.term(" fold  limit ") is not None and got.term("warp") is None
    assert [e.id for e in got.find_terms("fold")] == ["fold_drive", "fold_limit"]
    assert [e.id for e in got.find_terms("mass")] == ["fold_limit"]
    assert [e.id for e in got.find_terms("drive")] == ["fold_drive"]
    assert len(got.find_terms("")) == 2 and got.find_terms("fold", limit=1)[0].id == "fold_drive"
    assert got.term("fold_drive").to_dict()["see"] == ["fold_limit"]  # type: ignore[union-attr]


def test_a_skill_is_found_by_name_ignoring_its_speciality() -> None:
    got = p.parse_rules_pack(text())
    welding = got.skill("hull welding (arc)")
    assert welding is not None and welding is got.skill("Hull Welding") is got.skill("hull_welding")
    assert [sp.name for sp in welding.specialities] == ["Arc", "Cold"]
    assert welding.to_dict()["specialities"][0] == {"id": "arc", "name": "Arc", "summary": ""}
    assert got.skill("Sword Swallowing") is None


def test_a_dice_table_reads_open_ended_rows() -> None:
    mishap = p.parse_rules_pack(text()).table("mishap")
    assert mishap is not None and mishap.dice == "2D"
    assert [mishap.row(n).text for n in (-3, 2, 5, 7, 8, 15)] == [  # type: ignore[union-attr]
        "Lose a finger.",
        "Lose a finger.",
        "A scar.",
        "Nothing.",
        "A story.",
        "A story.",
    ]
    assert p.parse_rules_pack(text()).table("nope") is None
    named = copy.deepcopy(GOOD["tables"])
    named[0]["dice"] = "2D-7+Size"
    assert p.parse_rules_pack(text(tables=named)).tables[0].dice == "2D-7+Size"
    lookup = [{"id": "bands", "name": "Bands", "rows": [{"roll": "Close", "dm": -1}]}]
    got = p.parse_rules_pack(text(reference_tables=lookup))
    assert got.section("reference_tables")["bands"]["rows"][0]["dm"] == -1
    gap = copy.deepcopy(GOOD["tables"])
    gap[0]["rows"] = [{"roll": "2-3", "text": "Low."}, {"roll": "-1", "text": "Negative."}]
    assert p.parse_rules_pack(text(tables=gap)).tables[0].row(9) is None


def _with(path: str, value: Any) -> str:
    """GOOD with one field changed, by a dotted path such as "glossary.0.kind"."""
    raw = copy.deepcopy(GOOD)
    *parents, last = path.split(".")
    node: Any = raw
    for key in parents:
        node = node[int(key)] if isinstance(node, list) else node[key]
    if isinstance(node, list):
        node[int(last)] = value
    else:
        node[last] = value
    return yaml.safe_dump(json.loads(json.dumps(raw)))


@pytest.mark.parametrize(
    ("raw", "match"),
    [
        (text(kind="setting"), "`kind` must be rules"),
        (text(ruleset="fitd"), "`ruleset` must be traveller"),
        (text(id="Bad"), "`id` is 2 to 40"),
        (text(name=None), "missing `name`"),
        (text(chapters=[]), "unknown section 'chapters'"),
        (text(glossary={"a": 1}), "list of mappings"),
        (_with("glossary.0.kind", "magic"), "`kind` is one of"),
        (_with("glossary.0.id", "Fold Drive"), "lower-case letters"),
        (_with("glossary.0.pages", "twelve"), '`pages` is like "56"'),
        (_with("glossary.0.summary", "x" * 801), "past 800"),
        (_with("glossary.0.see", ["nowhere"]), "`see` names no entry 'nowhere'"),
        (_with("glossary.0.aka", ["fold limit"]), "names both"),
        (_with("glossary.0.aka", [3]), "list of names"),
        (_with("glossary.1.id", "fold_drive"), "used twice"),
        (_with("skills.1.name", "hull welding"), "used twice"),
        (_with("skills.0.specialities.1.id", "arc"), "used twice"),
        (_with("tables.0.dice", "3d6"), "`dice` is like"),
        (_with("tables.0.rows", []), "needs rows"),
        (_with("tables.0.rows.0.roll", "two"), "`roll` is like"),
        (_with("tables.0.rows.0.roll", "5-3"), "runs backwards"),
        (_with("tables.0.rows.2.roll", "6"), "overlap"),
        (_with("careers.0.id", "hauler!"), "lower-case"),
        (_with("careers.0.name", ""), "missing `name`"),
        (_with("packages.0.pages", "x"), "`pages`"),
        (text(packages=[GOOD["packages"][0], GOOD["packages"][0]]), "used twice"),
    ],
)
def test_a_bad_pack_is_refused_with_a_reason(raw: str, match: str) -> None:
    with pytest.raises(p.RulesPackError, match=match):
        p.parse_rules_pack(raw)


def test_a_pack_is_read_as_safely_as_a_setting() -> None:
    assert issubclass(p.RulesPackError, s.SettingError)
    with pytest.raises(s.SettingError, match="anchors or aliases"):
        p.parse_rules_pack("a: &a [x, x]\nb: [*a, *a]\n")
    with pytest.raises(s.SettingError, match="larger than"):
        p.parse_rules_pack("x" * (p.MAX_PACK_CHARS + 1))
    with pytest.raises(s.SettingError, match="not a mapping"):
        p.parse_rules_pack("- a\n")
    with pytest.raises(p.RulesPackError, match="holds a bytes"):
        p.parse_rules_pack(text() + "\nedition_note: !!binary aGk=\n")
    with pytest.raises(p.RulesPackError, match="not a number"):
        p.parse_rules_pack(text() + "\nx: .nan\n")
    deep: Any = "leaf"
    for _ in range(20):
        deep = {"d": deep}
    careers = [{**GOOD["careers"][0], "deep": deep}]
    with pytest.raises(p.RulesPackError, match="nested too deeply"):
        p.parse_rules_pack(text(careers=careers))


# ---------- the library ----------


async def test_the_library_keeps_reads_and_forgets_packs() -> None:
    kv, blobs = Kv(), Blobs()
    lib = p.RulesLibrary(blobs, kv)
    assert await lib.all(CTX) == {} and await lib.get(CTX, "starwright_rules") is None
    added = await lib.add(CTX, text())
    assert set(kv.held[p.PACKS_KEY]) == {"starwright_rules"}
    # A fresh library (a restart) parses it back from storage.
    again = p.RulesLibrary(blobs, kv)
    got = await again.get(CTX, "starwright_rules")
    assert got is not None and got == added
    assert set(await again.all(CTX)) == {"starwright_rules"}
    view = p.pack_view(got)
    assert view["ruleset"] == "traveller" and view["counts"]["glossary"] == 2
    assert await again.remove(CTX, "starwright_rules")
    assert not await again.remove(CTX, "starwright_rules")
    assert await again.get(CTX, "starwright_rules") is None


async def test_a_reupload_replaces_the_pack_and_its_cache() -> None:
    lib = p.RulesLibrary(Blobs(), Kv())
    await lib.add(CTX, text())
    await lib.add(CTX, text(name="Starwright Rules, Revised"))
    assert len(lib._parsed) == 1  # noqa: SLF001
    got = await lib.get(CTX, "starwright_rules")
    assert got is not None and got.name == "Starwright Rules, Revised"


async def test_the_library_is_capped_and_skips_what_it_cannot_read() -> None:
    kv, blobs = Kv(), Blobs()
    kv.held[p.PACKS_KEY] = {f"p{i:02d}": f"{i:064x}" for i in range(p.PACKS_MAX)}
    lib = p.RulesLibrary(blobs, kv)
    with pytest.raises(p.LibraryFullError, match="at most"):
        await lib.add(CTX, text())
    # Index entries whose blobs are gone, one that is no digest, and one that no longer parses.
    bad = await blobs.put(b"kind: setting\n")
    kv.held[p.PACKS_KEY] = {"gone": "0" * 64, "evil": "../../etc/passwd", "bad": bad}
    assert await lib.all(CTX) == {}
    assert await lib.get(CTX, "evil") is None
    kv.held[p.PACKS_KEY] = "not a mapping"
    assert await lib.all(CTX) == {}
    with pytest.raises(p.RulesPackError):
        await lib.add(CTX, "kind: setting\n")


def test_a_table_row_keeps_what_it_does_beside_its_words() -> None:
    rows = [
        {
            "roll": "2-",
            "text": "Lose a finger.",
            "effects": [{"characteristic": "DEX", "change": -1}],
        },
        {"roll": "3+", "text": "Hauled.", "career": "hauler", "assignment": "any"},
    ]
    table = {**GOOD["tables"][0], "rows": rows}
    got = p.parse_rules_pack(text(tables=[table])).tables[0]
    assert got.rows[0].fields == {"effects": [{"characteristic": "DEX", "change": -1}]}
    assert got.rows[1].fields == {"career": "hauler", "assignment": "any"}
    assert got.rows[1].text == "Hauled."
