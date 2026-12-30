"""jerv's `puppets` and `generate_puppet` tools (agent/puppettools.py). The table is faked
here (its RLS and SQL are tests/integration/test_puppets_pg.py's) and the model is faked
(rule 5)."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.puppettools import OPTIONAL_PUPPET_TOOLS, build_puppet_handlers
from jbrain.db.session import SessionContext
from jbrain.video import puppet_gen as gen
from jbrain.video import puppet_store, puppets
from jbrain.video.puppet_store import PuppetLimit, StoredPuppet
from tests.unit.test_puppet_gen import _answer, _Router

OWNER = SessionContext(principal_id="owner-1", principal_kind="owner")


class FakeRepo:
    def __init__(self) -> None:
        self.rows: dict[str, StoredPuppet] = {}
        self.full = False

    def add(self, name: str, *, kept: bool) -> str:
        key = str(uuid.uuid4())
        self.rows[key] = StoredPuppet(
            puppet=replace(puppets.builtins()["tom"], key=key, name=name, locked=False),
            prompt=f"{name.lower()} words",
            kept=kept,
            created_at=datetime.now(UTC),
        )
        return key

    async def list(self, ctx: object, *, drafts: bool = False) -> list[StoredPuppet]:
        return [p for p in self.rows.values() if p.kept or drafts]

    async def get(self, ctx: object, puppet_id: str) -> StoredPuppet | None:
        return self.rows.get(puppet_id)

    async def update(self, ctx: object, puppet_id: str, *, kept: bool) -> StoredPuppet | None:
        if puppet_id not in self.rows:
            return None
        self.rows[puppet_id] = replace(self.rows[puppet_id], kept=kept)
        return self.rows[puppet_id]

    async def count(self, ctx: object) -> int:
        return puppet_store.MAX_PUPPETS if self.full else len(self.rows)

    async def add_draft(self, ctx: object, drawn: puppets.Puppet, prompt: str) -> StoredPuppet:
        if self.full:
            raise PuppetLimit(PuppetLimit.sentence())
        key = self.add(drawn.name, kept=False)
        self.rows[key] = replace(self.rows[key], prompt=prompt)
        return self.rows[key]


def _ctx() -> ToolContext:
    return ToolContext(session=OWNER, scopes=())


def _tools(router: Any = None, repo: FakeRepo | None = None) -> tuple[dict, FakeRepo]:
    repo = repo or FakeRepo()
    tools = build_puppet_handlers(maker=object(), router=router, repo=repo)  # type: ignore[arg-type]
    return tools, repo


async def test_the_list_starts_with_tom_and_scout_and_drafts_are_asked_for() -> None:
    tools, repo = _tools()
    kept = repo.add("Kelp", kept=True)
    draft = repo.add("Drafty", kept=False)
    out = await tools["puppets"]({}, _ctx())
    assert isinstance(out, ToolOutput)
    lines = str(out).splitlines()
    assert lines[0].startswith("- Tinker Tom (id tom, built in; voice kokoro-am_michael")
    assert lines[1].startswith("- Scout (id scout, built in")
    assert f"id {kept}, kept" in str(out) and draft not in str(out)
    assert "presenter {puppet: <id>}" in str(out) and "drafts=true" in str(out)
    with_drafts = str(await tools["puppets"]({"drafts": True}, _ctx()))
    assert f"id {draft}, draft" in with_drafts and "keep=true" in with_drafts


async def test_one_puppet_is_looked_up_by_its_id() -> None:
    tools, repo = _tools()
    kept = repo.add("Kelp", kept=True)
    one = str(await tools["puppets"]({"puppet_id": kept}, _ctx()))
    assert one.startswith(f"- Kelp (id {kept}, kept") and 'drawn from "kelp words"' in one
    assert "Tinker Tom" in str(await tools["puppets"]({"puppet_id": "tom"}, _ctx()))
    for missing in ("bob", str(uuid.uuid4())):
        assert "There is no puppet" in str(await tools["puppets"]({"puppet_id": missing}, _ctx()))


async def test_generate_draws_a_draft_whose_id_a_video_takes() -> None:
    router = _Router(_answer())
    tools, repo = _tools(router)
    out = await tools["generate_puppet"]({"words": "a kettle captain"}, _ctx())
    (key,) = repo.rows
    assert isinstance(out, ToolOutput) and out.result_brief == "Captain Kettle"
    out = str(out)
    assert out.startswith("Drew a draft puppet:\n- Captain Kettle (id " + key + ", draft")
    assert "presenter {puppet: <id>}" in out and "keep=true" in out
    assert router.calls[0]["user_text"] == "a kettle captain"


async def test_a_draft_is_kept_when_asked() -> None:
    tools, repo = _tools()
    draft = repo.add("Drafty", kept=False)
    out = await tools["puppets"]({"puppet_id": draft, "keep": True}, _ctx())
    assert isinstance(out, ToolOutput) and out.startswith("Kept, so it is no longer swept:")
    assert repo.rows[draft].kept and f"id {draft}, kept" in out
    assert "goes with a puppet_id" in await tools["puppets"]({"keep": True}, _ctx())
    assert "built in and always kept" in await tools["puppets"](
        {"puppet_id": "tom", "keep": True}, _ctx()
    )
    for missing in ("bob", str(uuid.uuid4()), "urn:uuid:" + draft):
        said = await tools["puppets"]({"puppet_id": missing, "keep": True}, _ctx())
        assert "nothing was changed" in said


async def test_a_drawing_already_running_is_said_and_nothing_saved() -> None:
    assert gen.claim()
    try:
        tools, repo = _tools(_Router(_answer()))
        out = await tools["generate_puppet"]({"words": "a kettle"}, _ctx())
    finally:
        gen.release()
    assert "already being drawn" in out and out.endswith("Nothing was saved.") and not repo.rows


async def test_generate_refines_a_puppet_it_starts_from() -> None:
    router = _Router(_answer())
    tools, _ = _tools(router)
    await tools["generate_puppet"]({"words": "greener", "start_from": "scout"}, _ctx())
    assert '"name": "Scout"' in router.calls[0]["user_text"]
    gone = await tools["generate_puppet"](
        {"words": "greener", "start_from": str(uuid.uuid4())}, _ctx()
    )
    assert "no puppet" in gone and "Nothing was drawn." in gone
    assert len(router.calls) == 1


@pytest.mark.parametrize(
    ("args", "says"),
    [
        ({}, "words must say"),
        ({"words": "   "}, "words must say"),
        ({"words": "x" * 1001}, "1000 at most"),
    ],
)
async def test_generate_checks_its_words(args: dict, says: str) -> None:
    router = _Router(_answer())
    tools, _ = _tools(router)
    assert says in await tools["generate_puppet"](args, _ctx())
    assert router.calls == []


async def test_a_full_box_is_refused_before_the_model_draws() -> None:
    router = _Router(_answer())
    repo = FakeRepo()
    repo.full = True
    tools, _ = _tools(router, repo)
    assert await tools["generate_puppet"]({"words": "a kettle"}, _ctx()) == PuppetLimit.sentence()
    assert router.calls == []


async def test_a_failed_drawing_saves_nothing_and_says_so() -> None:
    tools, repo = _tools(_Router('{"name": "x"}'))
    out = await tools["generate_puppet"]({"words": "a kettle"}, _ctx())
    assert "failed twice" in out and out.endswith("Nothing was saved.") and repo.rows == {}

    class _Down:
        async def complete(self, task: str, **kw: Any) -> Any:
            raise RuntimeError("gpu fell over")

    tools, repo = _tools(_Down())
    out = await tools["generate_puppet"]({"words": "a kettle"}, _ctx())
    assert out.startswith("The model could not draw it; nothing was saved.") and repo.rows == {}


async def test_a_limit_hit_while_drawing_saves_nothing() -> None:
    repo = FakeRepo()

    class _Fills(_Router):
        async def complete(self, task: str, **kw: Any) -> Any:
            repo.full = True  # another drawing landed meanwhile
            return await super().complete(task, **kw)

    tools, _ = _tools(_Fills(_answer()), repo)
    out = await tools["generate_puppet"]({"words": "a kettle"}, _ctx())
    assert PuppetLimit.sentence() in out and out.endswith("Nothing was saved.")


def test_without_a_model_only_the_list_is_offered() -> None:
    tools, _ = _tools(None)
    assert set(tools) == {"puppets"} and set(_tools(_Router(_answer()))[0]) == OPTIONAL_PUPPET_TOOLS


async def test_the_cast_card_shows_only_when_asked_and_carries_ids_alone() -> None:
    tools, repo = _tools()
    kept = repo.add("Kelp", kept=True)
    draft = repo.add("Drafty", kept=False)
    quiet = await tools["puppets"]({}, _ctx())
    assert isinstance(quiet, ToolOutput) and quiet.view is None
    shown = await tools["puppets"]({"show": True, "drafts": True}, _ctx())
    assert isinstance(shown, ToolOutput) and shown.view is not None
    assert shown.view.view == "puppet_cast"
    # Ids only: the card reads each puppet fresh, so nothing of a rig rides in the chat.
    assert shown.view.data == {"ids": ["tom", "scout", kept, draft], "focus": None}
    one = await tools["puppets"]({"puppet_id": kept, "show": True}, _ctx())
    assert isinstance(one, ToolOutput) and one.view is not None
    assert one.view.data == {"ids": [kept], "focus": kept}
    assert (await tools["puppets"]({"puppet_id": "tom"}, _ctx())).view is None  # type: ignore[union-attr]


async def test_a_new_drawing_shows_talking_unless_asked_not_to() -> None:
    tools, repo = _tools(_Router(_answer(), _answer()))
    out = await tools["generate_puppet"]({"words": "  a kettle captain "}, _ctx())
    assert isinstance(out, ToolOutput) and out.view is not None
    (key,) = repo.rows
    assert out.view.view == "puppet_draft"
    assert out.view.data == {"id": key, "words": "a kettle captain"}
    assert "Keep and Try again" in str(out)
    quiet = await tools["generate_puppet"]({"words": "a kettle captain", "show": False}, _ctx())
    assert isinstance(quiet, ToolOutput) and quiet.view is None
    assert "Ask the owner whether to keep it" in str(quiet)


async def test_a_refined_drawing_keeps_its_base_for_try_again() -> None:
    tools, _ = _tools(_Router(_answer()))
    out = await tools["generate_puppet"]({"words": "green beard", "start_from": "tom"}, _ctx())
    assert isinstance(out, ToolOutput) and out.view is not None
    assert out.view.data["start_from"] == "tom"
