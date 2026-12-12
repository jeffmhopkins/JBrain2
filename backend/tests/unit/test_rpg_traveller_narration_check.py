"""The narration check (TRAVELLER_TABLE_MEMORY_PLAN.md §6): a rule-based pass after a referee
turn flags figures no tool call or roll backs, and a dead roster NPC who speaks; the referee
gets one correction a turn, a second miss is only logged. Every name and line is invented."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from structlog.testing import capture_logs

from jbrain.llm.types import AssistantMessage, LlmTurn, UserMessage
from jbrain.rpg.store import NoteRow
from jbrain.rpg.traveller.narration_check import flags, note
from tests.unit.test_rpg_runner import CTX, call, settle, turn
from tests.unit.test_rpg_traveller_npcs import BOSS, PERSONAS
from tests.unit.test_rpg_traveller_runner import Books, TStore, make, world


def test_unbacked_money_damage_and_time_are_flagged_and_backed_ones_pass() -> None:
    said = "She hands over Cr500. He takes 6 points of damage. Three days later they land."
    got = flags(said, called=(), backing="", dead=())
    assert len(got) == 3 and "Cr500" in got[0] and "6 points" in got[1] and "Three days" in got[2]
    assert flags(said, called={"credits", "apply_damage", "pass_time"}, backing="", dead=()) == []
    # The engine's own figures, from a roll just before or this turn's results, are not news.
    rolled = '{"t": "roll", "damage": 6, "text": "paid 500"}'
    assert flags(said, called=(), backing=rolled, dead=()) == [got[2]]
    assert (
        flags("Nothing costs a thing here; 1,200 credits", called=(), backing="1200", dead=()) == []
    )


def test_talk_quotes_balances_and_future_plans_are_not_flagged() -> None:
    said = (
        'You still have Cr12,000. "I will pay 500 credits," Ines says. In 3 days of travel you'
        " reach Pell. Ines kneels over Dock Boss and says goodbye. The hull costs MCr2."
    )
    assert (
        flags(said, called=(), backing="Ship account: Cr12,000\nPrice 2000000", dead=["Dock Boss"])
        == []
    )
    # Digits glued to a name back nothing: a seat "s2" is not two credits.
    assert flags("Cr2 changes hands.", called=(), backing='{"seat": "s2"}', dead=()) != []
    assert flags("Dr. Vex. asks why.", called=(), backing="", dead=["Dr. Vex."]) != []


def test_a_looping_model_costs_the_check_nothing() -> None:
    started = time.perf_counter()
    flags("1," * 200_000 + " credits", called=(), backing="1," * 200_000, dead=["Vex"])
    dead = [f"Vex{i}" for i in range(10)]
    flags("Vex3" + " " * 6000 + "x", called=(), backing="", dead=dead)
    flags("Vex3" + "\n" * 6000, called=(), backing="", dead=dead)
    flags("Cr" + "1" * 5000, called=(), backing="", dead=())
    assert time.perf_counter() - started < 1


def test_the_sheet_backs_a_sum_it_shows_but_never_a_damage_figure() -> None:
    sheet = "Ines STR 7(+0) DEX 9(+1) END 6. Gun Combat 1. Turns 6 of 40. Credits: Cr2,500."
    said = "Ines takes 6 points of damage. She has Cr2,500 left."
    assert flags(said, called=(), backing="", dead=(), sums=sheet) == [
        '"takes 6 points" but no attack or apply_damage call dealt it'
    ]


def test_a_dead_npc_who_speaks_is_flagged_but_one_who_is_spoken_of_is_not() -> None:
    assert flags('Dock Boss says, "Again?"', called=(), backing="", dead=["Dock Boss"]) == [
        "Dock Boss speaks, but the roster has them dead"
    ]
    assert (
        flags("Dock Boss lies still. Ines says nothing.", called=(), backing="", dead=["Dock Boss"])
        == []
    )
    assert "Do not repeat your narration." in note(["x"])


@dataclass
class Narrator:
    """A referee whose turns say given words; seats declare."""

    script: list[tuple[str, list[Any]]]
    calls: list[dict[str, Any]] = field(default_factory=list)
    errors: list[bool] = field(default_factory=list)

    async def converse(self, task: str, **kw: Any) -> LlmTurn:
        self.calls.append(kw)
        if "referee of a Traveller game" in kw["system"]:
            last = kw["messages"][-1]
            if hasattr(last, "results"):
                self.errors += [r.is_error for r in last.results]
            text, script = (
                self.script.pop(0) if self.script else ("", [call("end_game", summary="x")])
            )
            return turn(text, *script)
        return turn("", call("declare", text="I wait."))

    def asked(self) -> list[str]:
        """Each user message the referee was sent after its opening, once (a turn's later calls
        send the turn's history again)."""
        return list(
            dict.fromkeys(
                [
                    m.text
                    for c in self.calls
                    if "referee of a Traveller game" in c["system"]
                    for m in c["messages"][1:]
                    if isinstance(m, UserMessage)
                ]
            )
        )


async def _play(
    script: list[tuple[str, list[Any]]], store: TStore | None = None
) -> tuple[Narrator, TStore]:
    store = store or TStore()
    if not store.campaigns_:
        world(store)
    llm = Narrator(script)
    r = make(llm, store, Books())  # type: ignore[arg-type]
    number = await r.create_game(CTX, 7, kind="starter", title="Open", seats=PERSONAS)
    store.games_[number]["state"]["scene"]["number"] = 1
    await r.start(CTX, number)
    await settle(r)
    return llm, store


async def test_an_unbacked_sum_gets_one_correction_and_the_call_settles_it() -> None:
    with capture_logs() as logs:
        llm, _ = await _play(
            [
                ("The broker slides Cr500 across the table.", []),
                ("", [call("credits", seat="s1", change="gain", amount=500, why="Pay.")]),
                ("", [call("end_game", summary="Paid.")]),
            ]
        )
    corrections = [a for a in llm.asked() if a.startswith("A check of your last words")]
    assert len(corrections) == 1 and "Cr500" in corrections[0]
    assert llm.errors == [False]
    assert not [e for e in logs if e["event"] == "rpg.narration_unbacked"]


async def test_a_second_miss_is_only_logged_and_play_goes_on() -> None:
    with capture_logs() as logs:
        llm, _ = await _play(
            [
                ("He takes 6 points of damage.", []),
                ("Yes, 6 points of damage.", []),
                ("", [call("end_game", summary="Over.")]),
            ]
        )
    assert len([a for a in llm.asked() if a.startswith("A check")]) == 1
    missed = [e for e in logs if e["event"] == "rpg.narration_unbacked"]
    assert len(missed) == 1 and missed[0]["corrected"] is True


async def test_a_dead_roster_npc_speaking_is_flagged() -> None:
    store = TStore()
    world(store)
    await _play(
        [
            (
                "",
                [
                    call("npc_add", name="Dock Boss", wants="w", known="k", stats=BOSS),
                    call("start_combat", npcs=[{"name": "Dock Boss", "npc": "dock-boss"}], why="w"),
                    call("apply_damage", target="dock-boss", points=40, why="A fall."),
                    call("end_combat", summary="Over."),
                    call("end_game", summary="Over."),
                ],
            )
        ],
        store,
    )
    llm, _ = await _play([('Dock Boss says, "Not again."', [])], store)
    assert any("Dock Boss speaks" in a for a in llm.asked())


async def test_a_refused_call_backs_nothing() -> None:
    llm, _ = await _play(
        [
            (
                "Ines pays the broker Cr90000.",
                [call("credits", seat="s1", change="spend", amount=90000, why="Pay.")],
            ),
            ("", []),
            ("", [call("end_game", summary="Over.")]),
        ]
    )
    assert llm.errors[0] is True
    assert any(a.startswith("A check") and "Cr90000" in a for a in llm.asked())


def _sent(llm: Narrator) -> list[Any]:
    return [m for c in llm.calls if "referee" in c["system"] for m in c["messages"]]


async def test_a_flag_after_a_silent_round_never_sends_an_empty_assistant_message() -> None:
    llm, store = await _play(
        [
            ("The broker slides you Cr500.", [call("gm_note", text="The broker is nervous.")]),
            ("", []),
            ("", [call("end_game", summary="Over.")]),
        ]
    )
    assert any(a.startswith("A check") for a in llm.asked())
    assert not [
        m for m in _sent(llm) if isinstance(m, AssistantMessage) and not m.text and not m.tool_calls
    ]
    # The note is the referee's alone: never in the transcript or the state players see.
    game = next(iter(store.games_.values()))
    assert "A check of your last words" not in json.dumps(game["transcript"])
    assert "A check of your last words" not in json.dumps(game["state"])


async def test_a_turn_that_hands_the_spotlight_on_is_only_logged() -> None:
    with capture_logs() as logs:
        llm, _ = await _play(
            [
                ("The broker slides you Cr500.", [call("spotlight", seat="s1")]),
                ("", [call("end_game", summary="Over.")]),
            ]
        )
    assert not any(a.startswith("A check") for a in llm.asked())
    missed = [e for e in logs if e["event"] == "rpg.narration_unbacked"]
    assert len(missed) == 1 and missed[0]["corrected"] is False


async def test_the_owner_s_log_never_names_a_dead_npc() -> None:
    with capture_logs() as logs:
        await _play(
            [('Dock Boss says, "Not again." She sees nothing.', [call("spotlight", seat="s1")])],
            _dead_boss_store(),
        )
    missed = [e for e in logs if e["event"] == "rpg.narration_unbacked"]
    assert missed and missed[0]["flags"] == ["a dead roster NPC speaks"]


def _dead_boss_store() -> TStore:
    store = TStore()
    world(store)
    store.notes_.append(
        NoteRow(
            99,
            7,
            None,
            "npc",
            "gm",
            {"npc": "dock-boss", "name": "Dock Boss", "stats": {"upp": "777777", "dead": True}},
        )
    )
    return store


async def test_a_flag_the_referee_rightly_took_as_talk_is_not_logged_as_a_miss() -> None:
    with capture_logs() as logs:
        llm, _ = await _play(
            [
                ("The broker asks Cr500 for the berth.", []),
                ("Go on, then.", []),
                ("", [call("end_game", summary="Over.")]),
            ]
        )
    assert len([a for a in llm.asked() if a.startswith("A check")]) == 1
    assert not [e for e in logs if e["event"] == "rpg.narration_unbacked"]


async def test_whitespace_alone_is_never_sent_as_the_referee_s_words() -> None:
    llm, _ = await _play(
        [
            ("The broker slides you Cr500.", [call("gm_note", text="The broker is nervous.")]),
            ("\n\n", []),
            ("", [call("end_game", summary="Over.")]),
        ]
    )
    assert any(a.startswith("A check") for a in llm.asked())
    assert not [
        m
        for m in _sent(llm)
        if isinstance(m, AssistantMessage) and not m.text.strip() and not m.tool_calls
    ]


async def test_a_call_refused_after_the_note_is_logged_as_a_miss() -> None:
    with capture_logs() as logs:
        llm, _ = await _play(
            [
                ("Ines pays the broker Cr90000.", []),
                ("", [call("credits", seat="s1", change="spend", amount=90000, why="Pay.")]),
                ("", []),
                ("", [call("end_game", summary="Over.")]),
            ]
        )
    assert llm.errors[0] is True
    assert [e["corrected"] for e in logs if e["event"] == "rpg.narration_unbacked"] == [True]
