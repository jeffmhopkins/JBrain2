"""The editor's "say it" (tasks/rule_words.py): the model's answer matched to the owner's own
places and Tiles on the box, a bad piece dropped and said, and the route that serves it. The
model is faked."""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from jbrain.api import tasks as tasks_api
from jbrain.api.tasks import RuleWordsBody
from jbrain.llm.errors import LlmError
from jbrain.tasks import rule_words
from jbrain.tasks.rule_words import Named, draft_from, match
from tests.unit.test_tasks_api import PRINCIPAL

HOME = Named(id="place-home", name="Home")
WORK = Named(id="place-work", name="Work (Main St)")
KEYS = Named(id="tile-keys", name="Keys")
WALLET = Named(id="tile-wallet", name="Wallet")
SAID = {
    "transition": "exit",
    "place": "home",
    "who": "me",
    "days": [3, 4, 5],
    "from": "05:00",
    "until": "12:00",
    "tiles": [{"name": "my keys", "is": "behind"}],
    "assumed": ["the morning read as 5 AM to noon"],
}


def test_names_match_what_the_owner_saved() -> None:
    assert match("home", [HOME, WORK]) == HOME
    assert match("work", [HOME, WORK]) == WORK
    assert match("the gym", [HOME, WORK]) is None
    # Two equally good matches are no match: the owner picks.
    assert match("o", [HOME, WORK]) is None


def test_his_example_becomes_the_pieces() -> None:
    draft = draft_from(SAID, [HOME, WORK], [KEYS, WALLET])
    assert draft.transition == "exit" and draft.place_entity_id == "place-home"
    assert draft.place_tile_uuid is None
    assert draft.conditions == {
        "all": [
            {"kind": "days", "days": [3, 4, 5]},
            {"kind": "between", "from": "05:00", "until": "12:00"},
            {"kind": "tile", "tile": "tile-keys", "is": "behind"},
        ]
    }
    assert draft.assumed == ["the morning read as 5 AM to noon"] and draft.unknown == []


def test_a_tile_can_be_who_moves_and_unknown_names_are_said() -> None:
    raw = {**SAID, "who": "wallet", "place": "the gym", "tiles": [{"name": "bag", "is": "behind"}]}
    draft = draft_from(raw, [HOME], [KEYS, WALLET])
    assert draft.place_tile_uuid == "tile-wallet" and draft.place_entity_id is None
    assert draft.unknown == ["the gym", "bag"]


def test_a_piece_the_model_got_wrong_is_dropped_not_the_rule() -> None:
    raw = {**SAID, "from": "25:00", "tiles": [], "days": [0, 1, 2, 3, 4, 5, 6]}
    draft = draft_from(raw, [HOME], [])
    # Every day is no day rule; a broken window is left out and said.
    assert draft.conditions is None
    assert any("couldn't read" in a for a in draft.assumed)


class _Router:
    def __init__(self, text: str = "", fail: bool = False) -> None:
        self.text, self.fail = text, fail
        self.seen: list[str] = []

    async def complete(self, task, *, system, user_text, json_schema, max_tokens):  # type: ignore[no-untyped-def]
        assert task == rule_words.TASK and json_schema
        self.seen.append(user_text)
        if self.fail:
            raise LlmError("down")
        return SimpleNamespace(text=self.text)


@pytest.mark.asyncio
async def test_only_his_words_reach_the_model_never_his_places() -> None:
    router = _Router(json.dumps(SAID))
    draft = await rule_words.rule_from_words(
        router,  # type: ignore[arg-type]
        "  when I leave home  wed to fri ",
        places=[HOME],
        tiles=[KEYS],
    )
    assert router.seen == ["when I leave home wed to fri"]
    assert draft.place_entity_id == "place-home"


@pytest.mark.asyncio
async def test_an_unreadable_answer_is_an_empty_draft() -> None:
    draft = await rule_words.rule_from_words(_Router("not json"), "x", places=[], tiles=[])  # type: ignore[arg-type]
    assert draft.conditions is None and draft.place_entity_id is None


def _request(router: _Router) -> SimpleNamespace:
    class Places:
        async def places(self, ctx):  # type: ignore[no-untyped-def]
            return [
                SimpleNamespace(place_entity_id="place-home", name="Home", enabled=True),
                SimpleNamespace(place_entity_id="place-old", name="Old home", enabled=False),
            ]

    class Store:
        async def tile_trackers(self, ctx):  # type: ignore[no-untyped-def]
            return [{"tile_uuid": "tile-keys", "name": "Keys"}]

    state = SimpleNamespace(location_repo=Places(), settings_store=Store(), llm_router=router)
    return SimpleNamespace(app=SimpleNamespace(state=state))


@pytest.mark.asyncio
async def test_the_route_reads_his_words_against_his_own_places_and_tiles() -> None:
    out = await tasks_api.rule_from_words(
        _request(_Router(json.dumps(SAID))),  # type: ignore[arg-type]
        PRINCIPAL,  # type: ignore[arg-type]
        RuleWordsBody(words="when I leave home"),
    )
    assert out.place_entity_id == "place-home" and out.transition == "exit"
    assert out.conditions and out.conditions["all"][-1]["tile"] == "tile-keys"


@pytest.mark.asyncio
async def test_a_model_that_is_down_says_so_in_words() -> None:
    with pytest.raises(HTTPException) as down:
        await tasks_api.rule_from_words(
            _request(_Router(fail=True)),  # type: ignore[arg-type]
            PRINCIPAL,  # type: ignore[arg-type]
            RuleWordsBody(words="when I leave home"),
        )
    assert down.value.status_code == 503 and "build it below" in down.value.detail


def test_a_reply_off_its_schema_reads_as_nothing_rather_than_failing() -> None:
    draft = draft_from({"days": "weekdays", "tiles": "keys", "assumed": 3}, [HOME], [KEYS])
    assert draft.conditions is None and draft.assumed == []


def test_a_tile_it_could_not_match_as_who_keeps_the_editors_pick() -> None:
    assert draft_from({**SAID, "who": "bag"}, [HOME], [KEYS]).who_is_me is False
    assert draft_from(SAID, [HOME], [KEYS]).who_is_me is True
