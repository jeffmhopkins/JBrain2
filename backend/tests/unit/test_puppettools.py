"""jerv's `puppets` and `generate_puppet` tools (agent/puppettools.py). The table is faked
here (its RLS and SQL are tests/integration/test_puppets_pg.py's) and the model is faked
(rule 5)."""

from __future__ import annotations

import io
import uuid
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.agent import puppettools as pt
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.puppettools import OPTIONAL_PUPPET_TOOLS, build_puppet_handlers
from jbrain.db.session import SessionContext
from jbrain.htmlrender import HtmlRenderError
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

    async def update(
        self, ctx: object, puppet_id: str, *, name: str | None = None, kept: bool | None = None
    ) -> StoredPuppet | None:
        if puppet_id not in self.rows:
            return None
        row = self.rows[puppet_id]
        if kept is not None:
            row = replace(row, kept=kept)
        if name is not None:
            row = replace(row, puppet=replace(row.puppet, name=name))
        self.rows[puppet_id] = row
        return row

    async def count(self, ctx: object) -> int:
        return puppet_store.MAX_PUPPETS if self.full else len(self.rows)

    async def add_draft(
        self, ctx: object, drawn: puppets.Puppet, prompt: str, *, change_of: str | None = None
    ) -> StoredPuppet:
        if self.full:
            raise PuppetLimit(PuppetLimit.sentence())
        key = self.add(drawn.name, kept=False)
        base = self.rows.get(change_of or "")
        parent = (base.parent or change_of) if base is not None else None
        self.rows[key] = replace(self.rows[key], prompt=prompt, parent=parent)
        return self.rows[key]

    async def save_over(self, ctx: object, change_id: str) -> StoredPuppet | None:
        change = self.rows.get(change_id)
        if change is None or change.parent is None:
            return None
        target = self.rows[change.parent]
        name = target.puppet.name
        self.rows[change.parent] = replace(
            target, puppet=replace(change.puppet, key=target.puppet.key, name=name), kept=True
        )
        del self.rows[change_id]
        return self.rows[change.parent]


def _ctx() -> ToolContext:
    return ToolContext(session=OWNER, scopes=())


def _png() -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (780, 915), "#1d1f24").save(out, format="PNG")
    return out.getvalue()


class FakeRender:
    def __init__(self, *, configured: bool = True, fails: bool = False) -> None:
        self.configured = configured
        self.fails = fails
        self.pages: list[str] = []

    async def render(self, html: str, **kw: Any) -> Any:
        self.pages.append(html)
        if self.fails:
            raise HtmlRenderError("the renderer is down")
        return SimpleNamespace(png=_png(), width=780, height=915, clipped=False)


def _tools(
    router: Any = None, repo: FakeRepo | None = None, render: Any = None
) -> tuple[dict, FakeRepo]:
    repo = repo or FakeRepo()
    tools = build_puppet_handlers(
        maker=object(),  # type: ignore[arg-type]
        router=router,
        htmlrender=render,
        repo=repo,  # type: ignore[arg-type]
    )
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
    assert "go with a puppet_id" in await tools["puppets"]({"keep": True}, _ctx())
    assert "built in and always kept" in await tools["puppets"](
        {"puppet_id": "tom", "keep": True}, _ctx()
    )
    for missing in ("bob", str(uuid.uuid4()), "urn:uuid:" + draft):
        said = await tools["puppets"]({"puppet_id": missing, "keep": True}, _ctx())
        assert "nothing was changed" in said


async def test_keeping_a_change_saves_it_over_its_puppet() -> None:
    tools, repo = _tools(_Router(_answer()))
    pete = repo.add("Pete", kept=True)
    made = await tools["generate_puppet"](
        {"words": "a red hat", "start_from": pete, "show": False}, _ctx()
    )
    assert isinstance(made, ToolOutput)
    (change,) = [k for k, r in repo.rows.items() if r.parent == pete]
    assert f"an unsaved change to {pete}" in made
    out = await tools["puppets"]({"puppet_id": change, "keep": True}, _ctx())
    assert isinstance(out, ToolOutput) and f"id {pete}, kept" in out
    assert change not in repo.rows and repo.rows[pete].puppet.name == "Pete"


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


async def test_a_seeing_model_gets_the_puppet_as_a_picture() -> None:
    render = FakeRender()
    tools, repo = _tools(render=render)
    key = repo.add("Baylor", kept=False)
    ctx = replace(_ctx(), can_see_images=True)
    out = await tools["puppets"]({"puppet_id": key, "look": True}, ctx)
    assert isinstance(out, ToolOutput) and len(out.images) == 1
    # Sized for the turn model the way every tool's picture is.
    assert out.images[0].media_type == "image/jpeg"
    assert "attached" in out and "start_from" in out
    # The rig went through the page fence, under its own key, to the renderer only.
    (page,) = render.pages
    assert 'id="look"' in page and out.view is None
    # Only the rig's own root takes the stage size, not an svg nested inside it.
    assert "body>svg{" in page


async def test_a_blind_model_gets_a_vision_read_in_words() -> None:
    router = _Router("The collar floats above the neck.")
    tools, _ = _tools(router=router, render=FakeRender())
    out = await tools["puppets"](
        {"puppet_id": "tom", "look": True, "question": "does the collar sit right?"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and out.images == ()
    assert "The collar floats above the neck." in out
    call = router.calls[0]
    assert call["task"] == "agent.vision" and call["user_text"] == "does the collar sit right?"
    assert len(call["images"]) == 1 and "DATA" in call["system"]


@pytest.mark.parametrize(
    ("render", "router", "says"),
    [
        (None, None, "no picture renderer"),
        (FakeRender(configured=False), None, "no picture renderer"),
        (FakeRender(fails=True), None, "didn't render"),
        (FakeRender(), None, "no vision model"),
        (FakeRender(), _Router(""), "came back empty"),
    ],
)
async def test_a_look_that_cannot_happen_says_why(render: Any, router: Any, says: str) -> None:
    tools, _ = _tools(router=router, render=render)
    out = await tools["puppets"]({"puppet_id": "tom", "look": True}, _ctx())
    assert says in out


async def test_a_vision_model_that_fails_says_so() -> None:
    from jbrain.llm import LlmError

    class Down(_Router):
        async def complete(self, task: str, **kw: Any) -> Any:
            raise LlmError("the vision model is not loaded")

    tools, _ = _tools(router=Down("x"), render=FakeRender())
    out = await tools["puppets"]({"puppet_id": "tom", "look": True}, _ctx())
    assert "Couldn't look at Tinker Tom" in out


async def test_a_saved_puppet_is_renamed_and_a_built_in_is_not() -> None:
    tools, repo = _tools()
    key = repo.add("New puppet", kept=False)
    out = await tools["puppets"]({"puppet_id": key, "name": "Baylor the Lab"}, _ctx())
    assert "Renamed" in out and repo.rows[key].puppet.name == "Baylor the Lab"
    assert "keeps its name" in await tools["puppets"]({"puppet_id": "tom", "name": "X"}, _ctx())
    assert "plain words" in await tools["puppets"]({"puppet_id": key, "name": "  "}, _ctx())
    missing = str(uuid.uuid4())
    assert "no saved puppet" in await tools["puppets"]({"puppet_id": missing, "name": "Y"}, _ctx())
    assert "go with a puppet_id" in await tools["puppets"]({"name": "Z"}, _ctx())


async def test_rename_keep_and_look_go_together() -> None:
    tools, repo = _tools(render=FakeRender())
    key = repo.add("New puppet", kept=False)
    ctx = replace(_ctx(), can_see_images=True)
    out = await tools["puppets"](
        {"puppet_id": key, "name": "Baylor", "keep": True, "look": True}, ctx
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 1 and "Baylor" in out
    assert repo.rows[key].kept and repo.rows[key].puppet.name == "Baylor"


async def test_a_blind_model_s_looks_share_the_turn_s_look_budget() -> None:
    from jbrain.agent.loop import ToolCallBudget

    router = _Router("Fine.")
    tools, _ = _tools(router=router, render=FakeRender())
    ctx = replace(_ctx(), canvas_look_budget=ToolCallBudget(limit=1))
    first = await tools["puppets"]({"puppet_id": "tom", "look": True}, ctx)
    second = await tools["puppets"]({"puppet_id": "tom", "look": True}, ctx)
    assert "Fine." in first and "used all your looks" in second and len(router.calls) == 1


async def test_a_picture_that_wont_shrink_falls_back_to_a_vision_read() -> None:
    render = FakeRender()

    async def broken(html: str, **kw: Any) -> Any:
        return SimpleNamespace(png=b"not a png", width=1, height=1, clipped=False)

    render.render = broken  # type: ignore[method-assign]
    router = _Router("A gray head.")
    tools, _ = _tools(router=router, render=render)
    out = await tools["puppets"](
        {"puppet_id": "tom", "look": True}, replace(_ctx(), can_see_images=True)
    )
    assert isinstance(out, ToolOutput) and out.images == () and "A gray head." in out


async def test_keep_and_look_on_a_built_in_still_looks() -> None:
    tools, _ = _tools(render=FakeRender())
    out = await tools["puppets"](
        {"puppet_id": "tom", "keep": True, "look": True}, replace(_ctx(), can_see_images=True)
    )
    assert isinstance(out, ToolOutput) and len(out.images) == 1


async def test_a_painted_puppet_is_not_redrawn_as_a_drawing() -> None:
    router = _Router(_answer())
    tools, repo = _tools(router)
    key = repo.add("Painted fox", kept=True)
    repo.rows[key] = replace(
        repo.rows[key], puppet=replace(repo.rows[key].puppet, rig="<svg><image/></svg>")
    )
    out = await tools["generate_puppet"]({"words": "greener", "start_from": key}, _ctx())
    assert "painted" in out and "Nothing was drawn." in out and router.calls == []


def test_a_waist_up_puppet_is_listed_with_the_gestures_its_lines_can_script() -> None:
    scout = puppets.builtins()["scout"]
    arms = '<g id="figure"></g><image id="pose-wave"/><image id="pose-wave-mid"/>'
    arms += '<image id="pose-point"/>'
    body = replace(scout, rig=scout.rig.replace('<g id="head"', arms + '<g id="head"', 1))
    assert pt._line(body, kind="kept").endswith(", waist-up, gestures [point] [wave])")
    bare = replace(scout, rig=scout.rig.replace('<g id="head"', '<g id="figure"></g><g id="head"'))
    assert "gestures none yet" in pt._line(bare, kind="kept")
    assert "waist-up" not in pt._line(scout, kind="built in")
