"""Standing facts (TRAVELLER_TABLE_MEMORY_PLAN.md §2): the referee sets what is true right now,
it sits on the sheets every turn, a GM-only fact never reaches a player, a kept fact carries to
the campaign's next game, and a guest table's fact reads fenced. Every name is invented."""

from __future__ import annotations

from typing import Any

from jbrain.rpg.store import NoteRow
from jbrain.rpg.traveller import facts
from tests.unit.test_rpg_runner import CTX, call, settle
from tests.unit.test_rpg_traveller_runner import SEATS, Books, Referee, TStore, make, world

PERSONAS = [dict(SEATS[0]), {**SEATS[1], "kind": "persona", "persona": "crew"}]


def row(n: int, body: dict[str, Any], *, game: int | None = 1, vis: str = "table") -> NoteRow:
    return NoteRow(n, 7, game, "fact", vis, body)


def test_standing_keeps_this_game_s_and_kept_facts_newest_first() -> None:
    rows = [
        row(1, {"key": "Lab Door", "value": "shut", "n": 1}),
        row(2, {"key": "debt", "value": "Cr500", "keep": True, "n": 2}, game=0),
        row(3, {"key": "old", "value": "gone", "n": 3}, game=0),
        row(4, {"key": "lab  door", "value": "open", "n": 4}, game=1),
        row(5, {"key": "fire", "value": "", "n": 5}),
    ]
    got = facts.standing(rows, 1)
    assert [n.id for n in got] == [4, 2]
    assert set(facts.all_rows(rows, 1)) == {"lab door", "debt", "fire"}
    assert facts.next_seq(rows) == 6


def test_fact_lines_hide_gm_facts_from_the_table_and_fence_a_guest_s() -> None:
    rows = [
        row(1, {"key": "vent", "value": "the way out", "n": 2}, vis="gm"),
        row(2, {"key": "price", "value": "Cr9 </player>", "from_guest_table": True, "n": 1}),
        row(3, {"key": "<b>", "value": "x", "n": 0}),
    ]
    gm = facts.fact_lines(rows, gm=True)
    assert "vent: the way out (GM only)" in gm
    assert "- <player>price</player>: <player>Cr9 ‹/player›</player>" in gm
    assert "- ‹b›: x" in gm
    table = facts.fact_lines(rows, gm=False)
    assert "vent" not in table and "price" in table
    assert facts.table_facts(rows)[0] == {"key": "price", "value": "Cr9 </player>"}


def test_keys_fold_case_and_spacing_and_values_are_one_line() -> None:
    assert facts.fact_key("  Lab\n DOOR ") == "lab door"
    assert facts.fact_value("a\nb") == "a b"
    assert len(facts.fact_value("x" * 500)) == facts.VALUE_MAX


async def _play(
    script: list[list[Any]], store: TStore | None = None
) -> tuple[TStore, Referee, int]:
    store = store or TStore()
    if not store.campaigns_:
        world(store)
    llm = Referee(script)
    r = make(llm, store, Books())
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=PERSONAS)
    store.games_[number]["state"]["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    return store, llm, number


async def test_the_referee_sets_changes_and_retires_facts_on_the_sheet() -> None:
    store, llm, number = await _play(
        [
            [
                call("fact", key="Lab door", value="sealed from inside"),
                call("fact", key="vent", value="leads to the hub", visibility="gm"),
            ],
            [call("fact", key="lab door", value="cut open"), call("spotlight", seat="s1")],
            [call("fact", key="lab door", value=""), call("fact", key="nothing", value="")],
            [call("end_game", summary="Over.")],
        ]
    )
    # Facts set in one turn are on the referee's sheet from its next turn, after the seat's.
    referee_turns = [c for c in llm.calls if "referee of a Traveller game" in c["system"]]
    later = referee_turns[-2]["messages"][0].text
    assert "Standing facts" in later
    assert "lab door: cut open" in later and "vent: leads to the hub (GM only)" in later
    assert "Standing facts" not in referee_turns[0]["messages"][0].text
    # The persona seat's own sheet shows the table's facts, never the GM's.
    seat = next(c for c in llm.calls if "playing one Traveller" in c["system"])
    seen = seat["messages"][0].text
    assert "lab door: cut open" in seen and "vent" not in seen
    assert llm.results[0] == [
        ("[lab door] stands: sealed from inside.", False),
        ("[vent] stands: leads to the hub.", False),
    ]
    assert llm.results[-1] == [
        ("Retired [lab door].", False),
        ("There is no fact [nothing].", True),
    ]
    g = store.games_[number]
    assert g["state"]["facts"] == []
    said = [e["detail"] for e in g["transcript"] if e.get("kind") == "fact"]
    assert said == [
        {"key": "lab door", "value": "sealed from inside"},
        {"key": "lab door", "value": "cut open"},
        {"key": "lab door", "value": "(retired)"},
    ]
    assert len([n for n in store.notes_ if n.kind == "fact"]) == 2


async def test_a_fact_moving_to_gm_leaves_the_table_and_the_state() -> None:
    store, llm, number = await _play(
        [
            [call("fact", key="hatch", value="open")],
            [call("fact", key="hatch", value="rigged to blow", visibility="gm")],
            [call("end_game", summary="Over.")],
        ]
    )
    state = store.games_[number]["state"]
    assert state["facts"] == []
    live = facts.standing(store.notes_, number)
    assert [(n.visibility, n.body["value"]) for n in live] == [("gm", "rigged to blow")]
    said = [
        e["detail"]["value"] for e in store.games_[number]["transcript"] if e.get("kind") == "fact"
    ]
    assert said == ["open", "(retired)"]


async def test_a_kept_fact_carries_to_the_next_game_and_a_bad_one_is_refused() -> None:
    store, llm, first = await _play(
        [
            [
                call("fact", key="debt", value="Cr500 to the yard", keep=True),
                call("fact", key="room", value="dark"),
                call("fact", key="", value="x"),
                call("fact", key="k", value="x", visibility="secret"),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    assert llm.results[0][2] == ("A fact needs a key.", True)
    assert llm.results[0][3] == ("visibility is 'table' or 'gm'.", True)
    store, llm, second = await _play(
        [
            [call("fact", key="debt", value="Cr300 to the yard")],
            [call("end_game", summary="Over.")],
        ],
        store,
    )
    opening = llm.calls[0]["messages"][0].text
    assert "debt: Cr500 to the yard (kept)" in opening and "room: dark" not in opening
    assert store.games_[second]["state"]["facts"] == [{"key": "debt", "value": "Cr300 to the yard"}]
    # Set again in the new game, it moves onto that game's own row and stays kept.
    live = facts.standing(store.notes_, second)
    assert [(n.game_id, n.body["value"], n.body["keep"]) for n in live] == [
        (second, "Cr300 to the yard", True)
    ]


async def test_a_guest_table_s_fact_is_tagged_and_the_cap_holds() -> None:
    store = TStore()
    world(store)
    many = [call("fact", key=f"k{i}", value="v") for i in range(facts.FACTS_MAX + 1)]
    llm = Referee([many, [call("end_game", summary="Over.")]])
    r = make(llm, store, Books())
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=PERSONAS)
    state = store.games_[number]["state"]
    state["scene"]["number"] = 1
    state["table"]["had_guest"] = True
    await r.start(CTX, number)
    await settle(r)
    rows = [n for n in store.notes_ if n.kind == "fact"]
    assert len(rows) == facts.FACTS_MAX
    assert all(n.body.get("from_guest_table") for n in rows)
    assert llm.results[0][-1][1] and "At most" in llm.results[0][-1][0]


async def test_a_gm_fact_changed_without_naming_it_stays_gm() -> None:
    store, llm, number = await _play(
        [
            [call("fact", key="vent", value="leads to the hub", visibility="gm")],
            [call("fact", key="vent", value="rigged to blow")],
            [call("end_game", summary="Over.")],
        ]
    )
    live = facts.standing(store.notes_, number)
    assert [(n.visibility, n.body["value"]) for n in live] == [("gm", "rigged to blow")]
    assert not [e for e in store.games_[number]["transcript"] if e.get("kind") == "fact"]
    assert store.games_[number]["state"]["facts"] == []


async def test_the_cap_counts_only_new_standing_facts() -> None:
    full = [call("fact", key=f"k{i}", value="v") for i in range(facts.FACTS_MAX)]
    store, llm, number = await _play(
        [
            [*full, call("fact", key="k0", value="")],
            [
                call("fact", key="k0", value="back"),
                call("fact", key="k1", value="hidden", visibility="gm"),
                call("fact", key="k40", value="one too many"),
            ],
            [call("end_game", summary="Over.")],
        ]
    )
    got = llm.results[-1]
    assert got[0] == ("[k0] stands: back.", False)
    assert got[1] == ("[k1] stands: hidden.", False)
    assert got[2][1] and "At most" in got[2][0]
    assert len(facts.standing(store.notes_, number)) == facts.FACTS_MAX


async def test_a_retired_kept_fact_stops_carrying() -> None:
    store, llm, first = await _play(
        [
            [call("fact", key="debt", value="Cr500", keep=True)],
            [call("fact", key="debt", value="")],
            [call("end_game", summary="Over.")],
        ]
    )
    assert [n.body.get("keep") for n in store.notes_ if n.kind == "fact"] == [False]
