"""The intake conversation: Jerv's reply is split into what the owner reads and the build it
proposes, a build reaches the owner only once the engine passes it, a refused one goes back to
the model once with the reason, and accepting lays the owner's edits over the proposal."""

from __future__ import annotations

import json
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.llm.slot_roles import SlotRole
from jbrain.llm.types import AssistantMessage, LlmMessage, UserMessage
from jbrain.rpg.engine import RuleError
from jbrain.rpg.intake import (
    TURNS_MAX,
    IntakeError,
    accept,
    split_reply,
    system_prompt,
    take_turn,
)
from jbrain.rpg.setting import load_settings

REACH = load_settings()["kestrel_reach"]
GOOD = {
    "name": "Mara Quill",
    "playbook": "Mechanic",
    "actions": {"fix": 2, "patch": 2, "hack": 1, "wreck": 1, "sense": 1},
    "ability": "Junkyard genius",
    "look": "Oil-dark hands, a welding visor pushed up",
    "drive": "Keep the Magpie flying",
    "flaw": "Trusts machines over people",
    "voice": "Short, dry, mutters to engines",
    "history": "Grew up in Halvard's yards. Left when Corvex bought them.",
}


def fenced(build: dict[str, Any], prose: str = "Here's Mara.") -> str:
    return f"{prose}\n\n```json\n{json.dumps(build)}\n```"


class _Llm:
    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    async def converse(
        self,
        task: str,
        *,
        system: str,
        messages: Sequence[LlmMessage],
        max_tokens: int = 0,
        slot_role: SlotRole | None = None,
    ) -> Any:
        self.calls.append(
            {"task": task, "system": system, "messages": list(messages), "role": slot_role}
        )
        return SimpleNamespace(text=self.replies.pop(0))


def test_the_prompt_names_the_settings_playbooks_and_abilities() -> None:
    system = system_prompt(REACH)
    assert "Kestrel Reach" in system and "Junkyard genius" in system
    assert "scan, hack, patch, fix" in system and "{{" not in system


@pytest.mark.parametrize(
    ("reply", "prose", "build"),
    [
        (fenced(GOOD), "Here's Mara.", GOOD),
        ('Mara.\n{"name": "Mara"}', "Mara.", {"name": "Mara"}),
        ('{"name": "Mara"}', "", {"name": "Mara"}),
        ("What does she want most?", "What does she want most?", None),
        ("Here.\n```json\n{not json}\n```", "Here.\n```json\n{not json}\n```", None),
        ("Here.\n```json\n[1, 2]\n```", "Here.\n```json\n[1, 2]\n```", None),
        ('{"a": 1} and {"b": 2}', '{"a": 1} and {"b": 2}', None),
        ("Ends with a brace }", "Ends with a brace }", None),
    ],
)
def test_a_reply_splits_into_prose_and_build(
    reply: str, prose: str, build: dict[str, Any] | None
) -> None:
    assert split_reply(reply) == (prose, build)


async def test_a_question_then_a_proposal_the_engine_passed() -> None:
    llm = _Llm("What gets her into trouble?", fenced({**GOOD, "playbook": "mechanic"}))
    first = await take_turn(llm, REACH, [], None, "  A mechanic who talks to engines  ")
    assert first.reply == "What gets her into trouble?" and first.proposal is None
    assert first.messages == [
        {"role": "owner", "text": "A mechanic who talks to engines"},
        {"role": "jerv", "text": "What gets her into trouble?"},
    ]
    second = await take_turn(llm, REACH, first.messages, None, "She trusts machines")
    assert second.reply == "Here's Mara." and second.proposal is not None
    # Stored as the setting spells it, with only the actions that have dots.
    assert second.proposal["playbook"] == "Mechanic" and second.proposal["drive"] == GOOD["drive"]
    assert sum(second.proposal["actions"].values()) == 7
    call = llm.calls[1]
    assert call["task"] == "agent.turn" and call["role"] is SlotRole.WORKSHOP
    assert [type(m) for m in call["messages"]] == [UserMessage, AssistantMessage, UserMessage]
    # The model keeps its JSON in the stored conversation, so it sees what it proposed.
    assert "```json" in second.messages[-1]["text"]


async def test_a_refused_build_goes_back_once_with_the_reason() -> None:
    bad = {**GOOD, "actions": {"fix": 3, "patch": 2, "hack": 2}}
    llm = _Llm(fenced(bad, "Mara, first try."), fenced(GOOD, "Fixed: no 3s."))
    turn = await take_turn(llm, REACH, [], None, "A mechanic")
    assert turn.proposal is not None and turn.reply == "Fixed: no 3s."
    told = llm.calls[1]["messages"][-1]
    assert isinstance(told, UserMessage) and "0 to 2" in told.text
    assert "Fixed: no 3s." in turn.messages[-1]["text"]


@pytest.mark.parametrize("second", ["Sorry, no idea.", fenced({**GOOD, "ability": "Fireball"})])
async def test_a_build_still_refused_keeps_the_last_good_one(second: str) -> None:
    earlier = {"name": "Old", "playbook": "Pilot"}
    llm = _Llm(fenced({**GOOD, "playbook": "Wizard"}, "Mara."), second)
    turn = await take_turn(llm, REACH, [], earlier, "Make her a wizard")
    assert turn.proposal == earlier
    assert turn.reply.startswith("Mara.") and "broke the rules" in turn.reply
    assert "not a playbook" in turn.reply


async def test_an_empty_reply_asks_again() -> None:
    turn = await take_turn(_Llm(""), REACH, [], None, "hi")
    assert "say that again" in turn.reply and turn.messages[-1]["text"] == turn.reply


@pytest.mark.parametrize(
    ("text", "turns", "says"),
    [("   ", 0, "Say something"), ("x" * 4001, 0, "4000"), ("more", TURNS_MAX, "run long")],
)
async def test_a_message_the_intake_cannot_take(text: str, turns: int, says: str) -> None:
    history = [{"role": "owner", "text": "a"}, {"role": "jerv", "text": "b"}] * turns
    llm = _Llm()
    with pytest.raises(IntakeError, match=says):
        await take_turn(llm, REACH, history, None, text)
    assert llm.calls == []


def test_accepting_lays_the_edits_over_the_proposal() -> None:
    sheet, story = accept(REACH, GOOD, {"name": "Mara Vell", "flaw": "Never sleeps"})
    assert sheet["name"] == "Mara Vell" and sheet["abilities"] == ["Junkyard genius"]
    assert story["flaw"] == "Never sleeps" and story["voice"] == GOOD["voice"]
    with pytest.raises(IntakeError, match="hasn't proposed"):
        accept(REACH, None, None)
    with pytest.raises(RuleError, match="not stress"):
        accept(REACH, GOOD, {"stress": 0})
    with pytest.raises(RuleError, match="7 action dots"):
        accept(REACH, GOOD, {"actions": {"fix": 2}})
