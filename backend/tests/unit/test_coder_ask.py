"""The Coder agent's question for the owner: the one check both the MCP route and the
translator apply to model-written arguments (`jbrain.coder.ask`)."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.coder.ask import AskError, parse_ask


def _ask(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "question": "  Which\\nway? ".replace("\\n", "\n"),
        "options": [{"label": "Left", "description": None}, {"label": "Right"}],
        "recommended": 0,
    }
    return {**base, **over}


def test_a_good_question_is_normalised() -> None:
    assert parse_ask(_ask()) == {
        "question": "Which way?",
        "options": [{"label": "Left", "description": ""}, {"label": "Right", "description": ""}],
        "recommended": 0,
    }


@pytest.mark.parametrize(
    ("raw", "why"),
    [
        ("nope", "must be an object"),
        (_ask(question=""), "`question` must be non-empty"),
        (_ask(question="x" * 601), "over 600"),
        (_ask(options="ab"), "2 to 4 options"),
        (_ask(options=[{"label": "a"}] * 5), "2 to 4 options"),
        (_ask(options=["a", "b"]), "an object with a `label`"),
        (_ask(options=[{"label": "a"}, {"label": 3}]), "`label` must be non-empty"),
        (_ask(options=[{"label": "a"}, {"label": "b", "description": "d" * 241}]), "over 240"),
        (_ask(options=[{"label": "Same"}, {"label": "same"}]), "must differ"),
        (_ask(options=[{"label": "a"}, {"label": " /undo"}]), "must not start with /"),
        (_ask(recommended=2), "`recommended`"),
        (_ask(recommended=True), "`recommended`"),
        (_ask(recommended="0"), "`recommended`"),
    ],
)
def test_a_bad_question_says_why(raw: object, why: str) -> None:
    with pytest.raises(AskError, match=why):
        parse_ask(raw)
