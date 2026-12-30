"""A chat's pad (agent/padtools.py): reading by line, editing in place, `pad:<name>` in any
tool's arguments, and run_python working on the same files. The table's RLS and round trip are
tested against real Postgres in `test_chat_pad_pg.py`; here an in-memory repo stands in, with
the model's own limit checks (`check_put`), so every refusal is the one the model gets."""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from jbrain.agent import padtools, pythontools
from jbrain.agent.agents import JERV_TOOLS
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.padtools import (
    PAD_SOURCE,
    EditError,
    apply_edits,
    build_pad_handlers,
    find_lines,
    read_lines,
    with_pad_refs,
)
from jbrain.agent.pythontools import build_python_handlers
from jbrain.agent.readtools import TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.agent.toolregistry import load_registry
from jbrain.db.session import SessionContext
from jbrain.models.pad import (
    JERV_SCOPE,
    MAX_FILE_BYTES,
    MAX_FILES,
    MAX_TOTAL_BYTES,
    PadError,
    check_name,
)
from jbrain.pysandbox import PySandboxClient
from tests.unit.pad_fakes import FakePad

CHAT = uuid.uuid4()
PAD_TOOLS = ("pad_read", "pad_write", "pad_edit", "pad_delete")


@asynccontextmanager
async def _no_db(*_args: object, **_kwargs: object):  # type: ignore[no-untyped-def]
    yield None


@pytest.fixture(autouse=True)
def _session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(padtools, "scoped_session", _no_db)
    monkeypatch.setattr(pythontools, "scoped_session", _no_db)


def _ctx(
    chat: uuid.UUID | None = CHAT, tools: frozenset[str] = frozenset(PAD_TOOLS)
) -> ToolContext:
    return ToolContext(
        session=SessionContext(principal_id="p", principal_kind="owner"),
        scopes=(),
        agent_session_id=str(chat) if chat else None,
        agent_tools=tools,
    )


def _tools(pad: FakePad) -> dict[str, Any]:
    return build_pad_handlers(None, pad)  # type: ignore[arg-type]


# --- Editing --------------------------------------------------------------------------------


def test_edits_apply_in_order_or_not_at_all() -> None:
    assert (
        apply_edits("a b c", [{"find": "b", "replace": "B"}, {"find": "B c", "replace": "x"}])
        == "a x"
    )
    with pytest.raises(EditError, match="occurs 2 times in the file"):
        apply_edits("a a", [{"find": "a", "replace": "b"}])
    with pytest.raises(EditError, match="does not occur in the page"):
        apply_edits("a", [{"find": "z", "replace": "b"}], "page")
    for bad in ([], "x", [1], [{"find": "", "replace": "x"}], [{"find": "a"}]):
        with pytest.raises(EditError):
            apply_edits("a", bad)


async def test_a_file_is_written_appended_edited_and_read_back_by_line() -> None:
    pad = FakePad()
    tools = _tools(pad)
    out = await tools["pad_write"]({"name": "video.html", "content": "one\ntwo\n"}, _ctx())
    assert "Wrote video.html (version 1): now 2 lines" in str(out) and '"pad:video.html"' in str(
        out
    )
    out = await tools["pad_write"](
        {"name": "video.html", "content": "three\n", "append": True}, _ctx()
    )
    assert "Added to video.html (version 2): now 3 lines" in str(out)
    out = await tools["pad_edit"](
        {"name": "video.html", "edits": [{"find": "three", "replace": "THREE"}]}, _ctx()
    )
    assert "1 change(s) at line(s) 3" in str(out)
    assert pad.files[CHAT]["video.html"] == "one\ntwo\nTHREE\n"
    out = str(await tools["pad_read"]({"name": "video.html", "start": 2, "lines": 1}, _ctx()))
    assert "lines 2-2 of 3" in out and "    2| two" in out and "start=3" in out
    out = str(await tools["pad_read"]({"name": "video.html", "find": "THREE"}, _ctx()))
    assert "    3| THREE" in out
    listing = str(await tools["pad_read"]({}, _ctx()))
    assert "1 of 24 files" in listing and "video.html: 3 lines" in listing


async def test_an_edit_that_misses_changes_nothing() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"a.md": "x y"}
    out = await _tools(pad)["pad_edit"](
        {"name": "a.md", "edits": [{"find": "x", "replace": "X"}, {"find": "q", "replace": "Q"}]},
        _ctx(),
    )
    assert "Nothing was changed" in str(out)
    assert pad.files[CHAT]["a.md"] == "x y"


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ({"name": "a.md"}, "content must be the file's text"),
        ({"name": "a.md", "content": ""}, "content must be the file's text"),
        ({"name": "../etc/x", "content": "x"}, "plain file name"),
        ({"name": "a/b.md", "content": "x"}, "plain file name"),
        ({"name": "big.md", "content": "x" * (MAX_FILE_BYTES + 1)}, "over 1 MB"),
    ],
)
async def test_a_bad_write_is_refused_with_a_sentence(arguments: dict, said: str) -> None:
    pad = FakePad()
    assert said in str(await _tools(pad)["pad_write"](arguments, _ctx()))
    assert not pad.files.get(CHAT)


async def test_the_pad_holds_a_bounded_number_of_files() -> None:
    pad = FakePad()
    pad.files[CHAT] = {f"f{i}.txt": "x" for i in range(MAX_FILES)}
    tools = _tools(pad)
    assert "most it may" in str(
        await tools["pad_write"]({"name": "new.txt", "content": "y"}, _ctx())
    )
    # Overwriting one it holds is still fine.
    assert "Wrote f0.txt (version" in str(
        await tools["pad_write"]({"name": "f0.txt", "content": "y"}, _ctx())
    )


async def test_no_chat_no_pad_and_missing_files_are_named() -> None:
    pad = FakePad()
    tools = _tools(pad)
    for name in PAD_TOOLS:
        assert "belongs to a chat" in str(await tools[name]({"name": "a.md"}, _ctx(None)))
    assert "The pad is empty" in str(await tools["pad_read"]({}, _ctx()))
    assert "no file a.md" in str(await tools["pad_read"]({"name": "a.md"}, _ctx()))
    out = await tools["pad_edit"](
        {"name": "a.md", "edits": [{"find": "a", "replace": "b"}]}, _ctx()
    )
    assert "no file a.md" in str(out)


async def test_one_chat_never_reads_another_chats_pad() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"a.md": "mine"}
    other = uuid.uuid4()
    assert "no file a.md" in str(await _tools(pad)["pad_read"]({"name": "a.md"}, _ctx(other)))


def test_a_read_is_bounded_however_long_the_lines() -> None:
    text = "\n".join("x" * 5000 for _ in range(300))
    out = read_lines("min.html", text, 1, 400)
    assert len(out) < 30_000 and "more characters" in out and "[more: pad_read with start=" in out
    assert read_lines("e.md", "", 1, 10) == "e.md is empty."
    assert "lines 3-3 of 3" in read_lines("a", "1\n2\n3", 99, 10)
    assert "No line of a contains" in find_lines("a", "x", "q")
    many = find_lines("a", "\n".join("hit" for _ in range(50)), "hit")
    assert "[and 10 more]" in many


def test_names_are_plain() -> None:
    for good in ("video.html", "notes.md", "make_shots.py", "a-b.1"):
        assert check_name(good) == good
    for bad in ("", ".hidden", "a/b", "../x", "x" * 65, "a b", None, 3):
        with pytest.raises(PadError):
            check_name(bad)


# --- pad:<name> in any tool's arguments -------------------------------------------------------


async def test_a_pad_reference_is_swapped_for_the_files_text_at_any_depth() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"video.html": "<html>page</html>", "card.html": "<b>hi</b>"}
    seen: list[dict] = []

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        seen.append(arguments)
        return "ran"

    wrapped = with_pad_refs("check_video", tool, None, pad)  # type: ignore[arg-type]
    out = await wrapped(
        {
            "html": "pad:video.html",
            "ops": [{"op": "html", "html": "pad:card.html"}],
            "note": "see pad:video.html for it",
            "count": 3,
        },
        _ctx(),
    )
    assert out == "ran"
    assert seen[0]["html"] == "<html>page</html>"
    assert seen[0]["ops"][0]["html"] == "<b>hi</b>"
    # Only a whole value is a reference; a sentence that mentions one is left as written.
    assert seen[0]["note"] == "see pad:video.html for it"
    assert seen[0]["count"] == 3


async def test_check_video_is_told_which_pad_file_its_html_came_from() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"video.html": "<html>page</html>"}
    pad.versions[(CHAT, "video.html")] = {1: "<html>old</html>"}
    seen: list[dict] = []

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        seen.append(arguments)
        return "ran"

    check = with_pad_refs("check_video", tool, None, pad)  # type: ignore[arg-type]
    await check({"html": "pad:video.html"}, _ctx())
    await check({"html": "pad:video.html@1"}, _ctx())
    # A model cannot name the source itself: with inline html there is none.
    await check({"html": "<html>x</html>", PAD_SOURCE: "video.html"}, _ctx())
    assert [a.get(PAD_SOURCE) for a in seen] == ["video.html", "video.html", None]
    other = with_pad_refs("write_document", tool, None, pad)  # type: ignore[arg-type]
    await other({"html": "pad:video.html"}, _ctx())
    assert PAD_SOURCE not in seen[-1]


async def test_a_reference_to_a_missing_file_refuses_the_call() -> None:
    called = False

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        nonlocal called
        called = True
        return "ran"

    wrapped = with_pad_refs("write_document", tool, None, FakePad())  # type: ignore[arg-type]
    out = await wrapped({"markdown": "pad:gone.md"}, _ctx())
    assert "write_document did not run: the pad has no file gone.md" in out
    assert not called


async def test_arguments_without_a_reference_pass_through_untouched() -> None:
    async def tool(arguments: dict, ctx: ToolContext) -> dict:
        return arguments

    wrapped = with_pad_refs("t", tool, None, FakePad())  # type: ignore[arg-type]
    args = {"html": "pad:x.html"}
    # Outside a chat there is no pad, so the literal reaches the tool, which says what it can.
    assert await wrapped(args, _ctx(None)) is args
    plain = {"q": "hello"}
    assert await wrapped(plain, _ctx()) is plain


def test_every_registered_tool_takes_pad_references() -> None:
    async def noop(arguments: dict, ctx: ToolContext) -> str:
        return ""

    names = {p.stem for p in TOOLS_DIR.glob("pad_*.tool")}
    assert names == set(PAD_TOOLS)
    wrapped: list[str] = []
    registry = load_registry(
        TOOLS_DIR,
        {n: noop for n in names},
        optional=frozenset(p.stem for p in TOOLS_DIR.glob("*.tool")) - names,
        wrap=lambda name, handler: (wrapped.append(name), handler)[1],
    )
    assert registry.names() == names and sorted(wrapped) == sorted(names)


def test_the_pad_tools_are_jervs_and_web_class() -> None:
    assert set(PAD_TOOLS) <= JERV_TOOLS
    for name in PAD_TOOLS:
        assert load_tool(TOOLS_DIR / f"{name}.tool").spec.permission == "web"


# --- run_python on the pad ----------------------------------------------------------------------


def _sandbox(seen: list[dict], body: dict) -> PySandboxClient:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=body)

    return PySandboxClient("http://pysandbox:8000", transport=httpx.MockTransport(handler))


async def test_run_python_with_the_pad_sends_its_files_and_saves_what_changed() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"video.html": "<!-- SHOTS -->"}
    seen: list[dict] = []
    client = _sandbox(seen, {"ok": True, "files": {"video.html": "<div>1</div>\n", "s.py": "x"}})
    run = build_python_handlers(client, object(), pad)["run_python"]  # type: ignore[arg-type]
    out = str(await run({"code": "...", "pad": True}, _ctx()))
    assert seen[0]["files"] == {"video.html": "<!-- SHOTS -->"}
    assert "pad: saved video.html (1 lines, 13 B), s.py (1 lines, 1 B)." in out
    assert pad.files[CHAT] == {"video.html": "<div>1</div>\n", "s.py": "x"}


async def test_a_file_changed_during_the_run_is_not_saved_over() -> None:
    """The owner restored a version while the code ran: the run's result is refused, not laid
    over the restore."""
    pad = FakePad()
    await pad.put(None, CHAT, "v.md", "one", scope=JERV_SCOPE)

    def handler(request: httpx.Request) -> httpx.Response:
        pad.files[CHAT]["v.md"] = "restored"
        pad.versions[(CHAT, "v.md")][2] = "restored"
        return httpx.Response(200, json={"ok": True, "files": {"v.md": "from the run"}})

    client = PySandboxClient("http://pysandbox:8000", transport=httpx.MockTransport(handler))
    run = build_python_handlers(client, object(), pad)["run_python"]  # type: ignore[arg-type]
    out = str(await run({"code": "...", "pad": True}, _ctx()))
    assert "nothing was saved" in out and pad.files[CHAT]["v.md"] == "restored"


async def test_run_python_without_the_pad_sends_no_files() -> None:
    seen: list[dict] = []
    run = build_python_handlers(_sandbox(seen, {"ok": True, "result": "2"}))["run_python"]
    out = str(await run({"code": "1 + 1"}, _ctx()))
    assert "files" not in seen[0] and "pad:" not in out


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"ok": True}, "older and returned no files"),
        ({"ok": False, "error": "TimeoutError"}, "failed before its files came back"),
        ({"ok": True, "files": {}}, "no file was made or changed"),
        ({"ok": True, "files": {"x.md": "y" * (MAX_FILE_BYTES + 1)}}, "nothing was saved"),
    ],
)
async def test_run_python_says_what_became_of_the_pad(body: dict, said: str) -> None:
    pad = FakePad()
    run = build_python_handlers(_sandbox([], body), object(), pad)["run_python"]  # type: ignore[arg-type]
    assert said in str(await run({"code": "pass", "pad": True}, _ctx()))
    assert not pad.files.get(CHAT)


async def test_run_python_with_the_pad_outside_a_chat_runs_nothing() -> None:
    seen: list[dict] = []
    run = build_python_handlers(_sandbox(seen, {"ok": True}), object(), FakePad())["run_python"]  # type: ignore[arg-type]
    assert "needs a chat with a pad" in str(await run({"code": "pass", "pad": True}, _ctx(None)))
    # A persona without pad_read has no pad, though it holds run_python.
    no_pad = _ctx(tools=frozenset({"run_python"}))
    assert "needs a chat with a pad" in str(await run({"code": "pass", "pad": True}, no_pad))
    assert not seen


# --- Versions ---------------------------------------------------------------------------------


async def test_every_save_is_a_version_to_read_diff_and_restore() -> None:
    pad = FakePad()
    tools = _tools(pad)
    await tools["pad_write"]({"name": "v.html", "content": "a\nb\nc\n"}, _ctx())
    out = str(
        await tools["pad_edit"](
            {"name": "v.html", "edits": [{"find": "b", "replace": "B"}]}, _ctx()
        )
    )
    assert "(version 2)" in out and "diff=1" in out
    # A save that changes nothing is not a version.
    await tools["pad_write"]({"name": "v.html", "content": "a\nB\nc\n"}, _ctx())
    history = str(await tools["pad_read"]({"name": "v.html", "history": True}, _ctx()))
    assert history.index("version 2:") < history.index("version 1:")
    assert 'content="pad:v.html@N"' in history
    assert "by pad_edit, 1 change(s)" in history and "by pad_write" in history
    diff = str(await tools["pad_read"]({"name": "v.html", "diff": 1}, _ctx()))
    assert "--- v.html version 1" in diff and "-b" in diff and "+B" in diff
    old = str(await tools["pad_read"]({"name": "v.html", "version": 1}, _ctx()))
    assert "v.html version 1, lines 1-3" in old and "    2| b" in old
    same = str(await tools["pad_read"]({"name": "v.html", "diff": 2}, _ctx()))
    assert same == "v.html version 2 and v.html are the same."
    assert "no version 9" in str(await tools["pad_read"]({"name": "v.html", "diff": 9}, _ctx()))
    assert "no v.html version 9" in str(
        await tools["pad_read"]({"name": "v.html", "version": 9}, _ctx())
    )
    restore = with_pad_refs("pad_write", tools["pad_write"], None, pad)  # type: ignore[arg-type]
    out = str(await restore({"name": "v.html", "content": "pad:v.html@1"}, _ctx()))
    assert "(version 3)" in out and pad.files[CHAT]["v.html"] == "a\nb\nc\n"
    gone = str(await restore({"name": "v.html", "content": "pad:v.html@7"}, _ctx()))
    assert "the pad has no v.html version 7" in gone


async def test_only_the_last_versions_are_kept() -> None:
    pad = FakePad()
    tools = _tools(pad)
    for i in range(25):
        await tools["pad_write"]({"name": "a.md", "content": f"v{i}"}, _ctx())
    kept = pad.versions[(CHAT, "a.md")]
    assert sorted(kept) == list(range(6, 26))


async def test_run_python_reads_earlier_versions_beside_the_pad() -> None:
    pad = FakePad()
    await pad.put(None, CHAT, "v.html", "old section", scope=JERV_SCOPE)
    await pad.put(None, CHAT, "v.html", "new", scope=JERV_SCOPE)
    seen: list[dict] = []
    run = build_python_handlers(_sandbox(seen, {"ok": True, "files": {}}), object(), pad)[  # type: ignore[arg-type]
        "run_python"
    ]
    await run({"code": "pass", "versions": ["v.html@1"]}, _ctx())
    assert seen[0]["versions"] == {"v.html@1": "old section"}
    assert seen[0]["files"] == {"v.html": "new"}
    out = str(await run({"code": "pass", "versions": ["v.html@9"]}, _ctx()))
    assert "no 'v.html@9'" in out and len(seen) == 1
    out = str(await run({"code": "pass", "versions": ["v.html"]}, _ctx()))
    assert "give name@N" in out and len(seen) == 1


async def test_a_persona_without_the_pad_cannot_reach_it_through_a_reference() -> None:
    pad = FakePad()
    pad.files[CHAT] = {"secret.md": "kept"}

    async def tool(arguments: dict, ctx: ToolContext) -> dict:
        return arguments

    wrapped = with_pad_refs("canvas", tool, None, pad)  # type: ignore[arg-type]
    args = {"text": "pad:secret.md"}
    assert await wrapped(args, _ctx(tools=frozenset({"canvas"}))) is args
    assert await wrapped(args, _ctx()) == {"text": "kept"}


def test_tools_whose_name_is_a_pad_file_are_never_expanded() -> None:
    async def tool(arguments: dict, ctx: ToolContext) -> dict:
        return arguments

    for name in ("pad_read", "pad_edit", "pad_delete"):
        assert with_pad_refs(name, tool, None, FakePad()) is tool  # type: ignore[arg-type]
    assert with_pad_refs("pad_write", tool, None, FakePad()) is not tool  # type: ignore[arg-type]


def test_a_crew_note_passes_a_reference_as_written() -> None:
    """A note between the crew is never swapped for a file's text, where it would read as
    instructions (docs/archive/BUILDER_AGENTS_PLAN.md §4.2)."""

    async def tool(arguments: dict, ctx: ToolContext) -> dict:
        return arguments

    for name in ("ask_jerv", "report_progress", "tell_helper"):
        assert with_pad_refs(name, tool, None, FakePad()) is tool  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["spawn_subagent", "message_helper"])
async def test_a_brief_or_a_message_to_a_helper_refuses_a_reference(name: str) -> None:
    """A helper cannot open jerv's pad: a brief that is a reference is refused rather than
    swapped in as the brief or passed on as a name the helper can do nothing with."""
    pad = FakePad()
    pad.files[CHAT] = {"brief.md": "find the prices"}
    called = False

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        nonlocal called
        called = True
        return "ran"

    wrapped = with_pad_refs(name, tool, None, pad)  # type: ignore[arg-type]
    out = await wrapped({"tasks": [{"brief": "pad:brief.md"}]}, _ctx())
    assert "a helper opens only the desk" in out and not called
    assert await wrapped({"tasks": [{"brief": "find the prices"}]}, _ctx()) == "ran"


@pytest.mark.parametrize(
    "name", ["web_search", "web_fetch", "fetch_image", "save_file", "browse", "news", "t"]
)
async def test_a_tool_that_can_send_its_arguments_away_refuses_a_reference(name: str) -> None:
    pad = FakePad()
    pad.files[CHAT] = {"notes.md": "the owner's notes"}
    called = False

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        nonlocal called
        called = True
        return "ran"

    wrapped = with_pad_refs(name, tool, None, pad)  # type: ignore[arg-type]
    out = await wrapped({"url": "pad:notes.md"}, _ctx())
    assert out.startswith(f"{name} did not run: it takes no pad: reference") and not called
    # Deep in the arguments too, since the swap reaches any depth.
    out = await wrapped({"opts": [{"q": "pad:notes.md"}]}, _ctx())
    assert "takes no pad: reference" in out and not called
    # A sentence that mentions a file is not a reference, so it runs.
    assert await wrapped({"q": "see pad:notes.md"}, _ctx()) == "ran"


def test_only_tools_that_build_on_the_box_take_references() -> None:
    """The exact set, so a tool joins it only by a reviewed change; and none of them reaches the
    network by a URL it is given."""
    tools = {p.stem for p in TOOLS_DIR.glob("*.tool")}
    assert tools >= padtools.TAKES_REFS
    assert {
        "pad_write",
        "canvas",
        "write_document",
        "make_pdf",
        "run_python",
        "calculate",
        "check_video",
        "make_video",
        "read_video",
        "video_assets",
        "generate_image",
        "edit_image",
        "generate_music",
        "edit_music",
        "make_loop",
        "track_score",
        "save_report",
        "plan",
        "update_task",
        "name_artifact",
    } == padtools.TAKES_REFS
    for name in padtools.TAKES_REFS:
        props = load_tool(TOOLS_DIR / f"{name}.tool").spec.params.get("properties", {})
        assert not {"url", "urls", "query"} & set(props), name


async def test_an_edit_that_changes_nothing_says_so() -> None:
    pad = FakePad()
    tools = _tools(pad)
    await tools["pad_write"]({"name": "n.md", "content": "same"}, _ctx())
    out = str(
        await tools["pad_edit"](
            {"name": "n.md", "edits": [{"find": "same", "replace": "same"}]}, _ctx()
        )
    )
    assert out.startswith("n.md is unchanged (version 1)")


async def test_delete_takes_the_file_and_its_versions() -> None:
    pad = FakePad()
    tools = _tools(pad)
    await tools["pad_write"]({"name": "d.md", "content": "one"}, _ctx())
    await tools["pad_write"]({"name": "d.md", "content": "two"}, _ctx())
    assert (
        str(await tools["pad_delete"]({"name": "d.md"}, _ctx())) == "Deleted d.md and its versions."
    )
    assert "d.md" not in pad.files[CHAT] and (CHAT, "d.md") not in pad.versions
    assert "nothing was deleted" in await tools["pad_delete"]({"name": "d.md"}, _ctx())
    assert "this turn has none" in await tools["pad_delete"]({"name": "d.md"}, _ctx(None))


async def test_the_pad_has_a_budget_in_all_and_versions_is_not_a_name() -> None:
    pad = FakePad()
    tools = _tools(pad)
    big = "x" * MAX_FILE_BYTES
    for i in range(MAX_TOTAL_BYTES // MAX_FILE_BYTES):
        await tools["pad_write"]({"name": f"f{i}", "content": big}, _ctx())
    out = str(await tools["pad_write"]({"name": "one-more", "content": "y"}, _ctx()))
    assert "over 8 MB in all" in out and "one-more" not in pad.files[CHAT]
    # Rewriting a file counts its new size, not both.
    assert "Wrote f0" in str(await tools["pad_write"]({"name": "f0", "content": big}, _ctx()))
    with pytest.raises(PadError):
        check_name("versions")


# --- Long inline text moves to the pad ------------------------------------------------------


async def test_long_inline_markup_is_kept_in_the_pad_and_the_tool_runs_on_it() -> None:
    pad = FakePad()
    seen: list[dict] = []

    async def tool(arguments: dict, ctx: ToolContext) -> ToolOutput:
        seen.append(arguments)
        return ToolOutput("canvas cv1 · 2 element(s)", result_brief="drawn")

    svg = "<svg>" + "x" * padtools.LONG_INLINE_CHARS + "</svg>"
    wrapped = with_pad_refs("canvas", tool, None, pad)  # type: ignore[arg-type]
    out = await wrapped(
        {"ops": [{"op": "html", "html": "<b>title</b>"}, {"op": "html", "html": svg}]}, _ctx()
    )
    # The tool got the text itself; the pad now holds it under a name the result gives.
    assert seen[0]["ops"][1]["html"] == svg
    assert seen[0]["ops"][0]["html"] == "<b>title</b>"
    [file] = pad.files[CHAT]
    assert file.startswith("canvas-ops-1-html-") and file.endswith(".html")
    assert pad.files[CHAT][file] == svg
    assert isinstance(out, ToolOutput)
    assert out.result_brief == "drawn"
    assert out.startswith("canvas cv1")
    assert f'"pad:{file}"' in out and "pad_edit" in out

    # The same text again is the same file; another figure's is a file of its own, so the
    # first figure's file still holds what the note said it does.
    title = {"op": "html", "html": "<b>t</b>"}
    await wrapped({"ops": [title, {"op": "html", "html": svg}]}, _ctx())
    other = svg.replace("x", "o")
    await wrapped({"ops": [title, {"op": "html", "html": other}]}, _ctx())
    assert pad.files[CHAT][file] == svg
    assert sorted(pad.files[CHAT].values()) == sorted([svg, other])


async def test_short_text_references_and_the_sum_tools_are_left_inline() -> None:
    pad = FakePad()
    long = "y" * padtools.LONG_INLINE_CHARS
    pad.files[CHAT] = {"page.html": long}

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        return "ran"

    for name, args in (
        ("canvas", {"ops": [{"op": "html", "html": "<b>short</b>"}]}),
        ("canvas", {"ops": [{"op": "html", "html": "pad:page.html"}]}),
        ("calculate", {"expression": long}),
        ("pad_write", {"name": "a.txt", "content": long}),
    ):
        out = await with_pad_refs(name, tool, None, pad)(args, _ctx())  # type: ignore[arg-type]
        assert out == "ran" or name == "pad_write"
    assert set(pad.files[CHAT]) <= {"page.html", "a.txt"}


async def test_a_tool_that_takes_no_reference_and_a_turn_without_the_pad_keep_it_inline() -> None:
    pad = FakePad()
    long = "z" * padtools.LONG_INLINE_CHARS

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        return arguments["body"]

    # message_chat's text can leave the box, so it is never turned into a reference.
    assert await with_pad_refs("message_chat", tool, None, pad)({"body": long}, _ctx()) == long  # type: ignore[arg-type]
    assert (
        await with_pad_refs("write_document", tool, None, pad)(  # type: ignore[arg-type]
            {"body": long}, _ctx(tools=frozenset())
        )
        == long
    )
    assert CHAT not in pad.files


async def test_check_video_keeps_its_draft_tied_to_the_file_its_long_html_was_moved_to() -> None:
    pad = FakePad()
    seen: list[dict] = []

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        seen.append(arguments)
        return "checked"

    page = "<html>" + "v" * padtools.LONG_INLINE_CHARS + "</html>"
    out = await with_pad_refs("check_video", tool, None, pad)({"html": page}, _ctx())  # type: ignore[arg-type]
    assert seen[0]["html"] == page
    source = seen[0][PAD_SOURCE]
    assert source.startswith("check_video-html-") and pad.files[CHAT][source] == page
    assert out.startswith("checked") and f"pad:{source}" in out
    # A second page sent inline is not tied to the first page's file.
    await with_pad_refs("check_video", tool, None, pad)({"html": page + " "}, _ctx())  # type: ignore[arg-type]
    assert seen[1][PAD_SOURCE] != source


async def test_a_full_pad_runs_the_call_as_written() -> None:
    pad = FakePad()
    pad.files[CHAT] = {f"f{i}.txt": "a" for i in range(MAX_FILES)}

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        return arguments["markdown"][:3]

    long = "m" * padtools.LONG_INLINE_CHARS
    out = await with_pad_refs("write_document", tool, None, pad)({"markdown": long}, _ctx())  # type: ignore[arg-type]
    assert out == "mmm"


async def test_a_helpers_long_text_and_an_edit_pair_stay_inline() -> None:
    pad = FakePad()
    long = "h" * padtools.LONG_INLINE_CHARS

    async def tool(arguments: dict, ctx: ToolContext) -> str:
        return "ran"

    wrapped = with_pad_refs("check_video", tool, None, pad)  # type: ignore[arg-type]
    out = await wrapped({"draft_id": "d1", "edits": [{"find": long, "replace": long}]}, _ctx())
    assert out == "ran" and CHAT not in pad.files
