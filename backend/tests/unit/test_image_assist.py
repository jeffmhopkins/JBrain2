"""The Image launcher's writing help: FLUX.2 [klein]'s guide in the prompts, Random's starting
points, Expand built on the owner's words, Change revising them, the references named for an
edit, and the route's refusals. The model is faked."""

from __future__ import annotations

import random
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from jbrain.api import image_assist
from jbrain.image_gen import assist
from jbrain.llm.errors import LlmError
from jbrain.music.assist import AssistError

OWNER: Any = SimpleNamespace(id="owner-1", kind="owner", subject_id="")


class _Llm:
    def __init__(self, *answers: str | Exception) -> None:
        self.answers = list(answers)
        self.calls: list[dict[str, Any]] = []

    async def converse(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(text=answer)


def _request(llm: object | None) -> Any:
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(llm_router=llm)))


async def test_random_prompt_draws_starting_points_and_follows_the_guide() -> None:
    llm = _Llm("A red fox stands in fresh snow at the edge of a pine forest.")
    text = await assist.draft_prompt(llm, idea="", aspect="tall", rng=random.Random(3))
    assert text.startswith("A red fox")
    call = llm.calls[0]
    # The agent's own model, thinking off, on the workshop slot.
    assert call["task"] == "agent.turn" and call["effort_override"] == "none"
    system = call["system"]
    assert "Starting points" in system and "a tall 9:16 frame" in system
    assert "Subject first" in system and "no negative prompt" in system
    assert call["messages"][0].text == "Write the prompt."


async def test_expand_rewrites_the_owners_prompt_without_random_points() -> None:
    llm = _Llm('Prompt: "A blonde woman casts a line from a Florida pier at sunset."')
    idea = "Blonde woman fishing in Florida at sunset"
    text = await assist.draft_prompt(llm, idea=idea)
    # The label and quotes the model wrapped it in are dropped.
    assert text == "A blonde woman casts a line from a Florida pier at sunset."
    assert "Starting points" not in llm.calls[0]["system"]
    assert "a square 1:1 frame" in llm.calls[0]["system"]
    assert f"My idea:\n{idea}" in llm.calls[0]["messages"][0].text


async def test_an_unknown_aspect_composes_for_a_square() -> None:
    llm = _Llm("A heron.")
    await assist.draft_prompt(llm, idea="a heron", aspect="banner")
    assert "a square 1:1 frame" in llm.calls[0]["system"]


@pytest.mark.parametrize(
    ("count", "said"),
    [
        (0, "No reference images"),
        (1, "the reference is the second"),
        (2, "the references are the second and the third"),
    ],
)
async def test_an_edit_names_its_references(count: int, said: str) -> None:
    llm = _Llm("Change the sky to a storm. Keep everything else the same.")
    await assist.draft_instruction(llm, idea="", references=count, rng=random.Random(1))
    system = llm.calls[0]["system"]
    assert said in system
    assert "A starting point" in system and "You can't see the picture" in system


async def test_change_revises_the_owners_instruction_by_their_direction() -> None:
    llm = _Llm("Make the sky a violet dusk. Keep the boat as it is.")
    body = image_assist.AssistIn(
        field="instruction", mode="edit", text="make the sky stormy", change="dusk, not storm"
    )
    out = await image_assist.assist_image(body, OWNER, _request(llm))
    assert out.text.startswith("Make the sky")
    ask = llm.calls[0]["messages"][0].text
    assert "The change:\ndusk, not storm" in ask
    assert "My edit instruction:\nmake the sky stormy" in ask


async def test_the_route_expands_a_prompt_for_its_frame() -> None:
    llm = _Llm("A lighthouse on a sea stack.")
    body = image_assist.AssistIn(field="prompt", mode="expand", text="lighthouse", aspect="wide")
    out = await image_assist.assist_image(body, OWNER, _request(llm))
    assert out.text == "A lighthouse on a sea stack."
    assert "a wide 16:9 frame" in llm.calls[0]["system"]


async def test_random_ignores_what_the_field_holds() -> None:
    llm = _Llm("Restyle it as a watercolor.")
    body = image_assist.AssistIn(field="instruction", mode="random", text="old words")
    await image_assist.assist_image(body, OWNER, _request(llm))
    assert llm.calls[0]["messages"][0].text == "Write the edit instruction."


async def test_an_empty_answer_is_asked_again_then_refused() -> None:
    llm = _Llm("", "```\n```")
    with pytest.raises(AssistError):
        await assist.draft_prompt(llm, idea="x")
    assert len(llm.calls) == 2


def test_an_overlong_answer_is_cut_at_a_sentence() -> None:
    assert assist.clean("One fox. Two foxes in snow.", 20) == "One fox."
    assert assist.clean("one two three four", 9) == "one two"
    assert assist.clean("Instruction: add fog", 100) == "add fog"
    # Quoted in-picture text at both ends is not a wrap.
    quoted = '"OPEN LATE" glows above a door that reads "BAR"'
    assert assist.clean(quoted, 100) == quoted


@pytest.mark.parametrize(
    ("llm", "body", "status"),
    [
        (None, {"field": "prompt", "mode": "random"}, 503),
        (_Llm(), {"field": "prompt", "mode": "expand", "text": "  "}, 400),
        (_Llm(), {"field": "instruction", "mode": "edit", "text": "fog", "change": " "}, 400),
        (_Llm(), {"field": "instruction", "mode": "edit", "change": "more"}, 400),
        (_Llm("", ""), {"field": "prompt", "mode": "random"}, 502),
        (_Llm(LlmError("down")), {"field": "instruction", "mode": "random"}, 503),
    ],
)
async def test_the_route_refuses_cleanly(llm: object, body: dict, status: int) -> None:
    with pytest.raises(HTTPException) as exc:
        await image_assist.assist_image(image_assist.AssistIn(**body), OWNER, _request(llm))
    assert exc.value.status_code == status
