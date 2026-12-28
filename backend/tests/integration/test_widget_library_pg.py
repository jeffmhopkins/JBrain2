"""The box-wide widget library against real Postgres (WIDGETS_PLAN.md, "Widget library"): the RLS
isolation CLAUDE.md rule 3 asks of the new table (an item saved from a health chat is seen only
where health is), the save bound to the card's digest, the pad and the owner's values never
packed, the files copied as the library's own (so deleting the chat it came from keeps them),
an add that makes an approved copy with its files as the chat's attachments, the cap, the name
held per domain with Replace, Remove that keeps the chats' copies, and the tool's three actions
end to end (find from loose words; a tainted add asks; a clean owner turn adds outright).
"""

import io
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.chat_images import persist_chat_image
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.remindertools import owner_turn
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.widgetcontrols import parse_controls
from jbrain.agent.widgetlibrary import (
    LibraryRefused,
    LibraryRepo,
    NameTaken,
    WidgetLibrary,
    save_card,
    save_digest,
)
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    Source,
    StaleProposal,
    WidgetFile,
    WidgetRefused,
    WidgetRepo,
    library_digest,
)
from jbrain.agent.widgettools import WidgetRunner, build_widget_handlers
from jbrain.db.session import SessionContext, scoped_session
from jbrain.htmlrender import Rendered
from jbrain.models.images import GeneratedImageRepo
from jbrain.models.pad import JERV_SCOPE, PadRepo
from jbrain.pysandbox import Ran
from jbrain.storage import FsBlobStore
from tests.conftest import docker_available
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
FEED = "https://api.wheretheiss.at/v1/satellites/25544"
CONTROLS = parse_controls(
    [{"type": "number", "name": "zoom", "label": "Zoom", "min": 1, "max": 4, "step": 1}]
)


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 4), "black").save(out, format="PNG")
    return out.getvalue()


class Box:
    """The repos and the store one test works against."""

    def __init__(self, maker: async_sessionmaker, tmp_path: Path) -> None:  # noqa: F811
        self.maker = maker
        self.sessions = AgentSessionRepo(maker)
        self.widgets = WidgetRepo(maker, self.sessions)
        self.attachments = TurnAttachmentRepo(maker, self.sessions)
        self.blobs = FsBlobStore(tmp_path)
        self.images = GeneratedImageRepo()
        self.repo = LibraryRepo(maker)
        self.library = WidgetLibrary(
            self.repo, self.widgets, maker, self.blobs, self.images, self.attachments
        )

    async def owner(self) -> tuple[str, SessionContext]:
        pid = await _owner_principal(self.maker)
        owner = SessionContext(principal_id=pid, principal_kind="owner")
        # The library is box-wide and the database outlives a test: each starts with it empty.
        async with scoped_session(self.maker, owner) as session:
            await session.execute(text("DELETE FROM app.widget_library"))
        return pid, owner

    async def chat(self, owner: SessionContext, scopes: tuple[str, ...]) -> tuple[str, Any, str]:
        info = await self.sessions.create(owner, domain_scopes=list(scopes), agent="jerv")
        resolved = await self.widgets.chat(owner, info.id)
        assert resolved is not None
        return info.id, resolved[0], resolved[1]

    async def widget(
        self,
        owner: SessionContext,
        session_id: str,
        scoped: SessionContext,
        domain: str,
        *,
        name: str = "wheres-the-iss",
        pad: bool = False,
        with_file: bool = True,
    ):  # type: ignore[no-untyped-def]
        files: tuple[WidgetFile, ...] = ()
        if with_file:
            write = await self.attachments.session_write_context(owner, session_id)
            assert write is not None
            att_ctx, att_domain = write
            sha = await self.blobs.put(b"0 0 coast\n")
            att = await self.attachments.add(
                att_ctx,
                session_id,
                sha256=sha,
                filename="world-land.txt",
                media_type="text/plain",
                size_bytes=10,
                domain_code=att_domain,
            )
            files = (WidgetFile("land.txt", att.id, att.filename, att.size_bytes),)
        saved = await self.widgets.save(
            scoped,
            session_id,
            domain_code=domain,
            name=name,
            sources=(Source("iss.json", FEED),),
            code="print(1)",
            pad=pad,
            width=640,
            theme="dark",
            outright=True,
            now=NOW,
            controls=CONTROLS,
            alert_template="ISS over {place}",
            alert_hold=2,
            files=files,
            title="Where's the ISS",
        )
        image = await persist_chat_image(
            self.maker,
            scoped,
            self.blobs,
            self.images,
            data=_png(),
            provenance="widget",
            model="htmlrender",
            prompt="widget",
            agent_session_id=session_id,
        )
        await self.widgets.record_run(
            scoped, saved.widget.id, now=NOW, error=None, result={}, image_id=str(image.id)
        )
        widget = await self.widgets.get(scoped, session_id, saved.widget.id)
        assert widget is not None
        # The owner's own setting, which must never travel.
        widget = await self.widgets.set_values(scoped, session_id, widget.id, {"zoom": 3}, now=NOW)
        assert widget is not None and widget.control_values == {"zoom": 3}
        return widget


@pytest.fixture
def box(maker: async_sessionmaker, tmp_path: Path) -> Box:  # noqa: F811
    return Box(maker, tmp_path)


async def _save(box: Box, owner: SessionContext, widget, **kw: Any):  # type: ignore[no-untyped-def]
    return await box.library.save(
        owner,
        widget.id,
        digest=kw.pop("digest", library_digest(widget)),
        title=kw.pop("title", "Where's the ISS"),
        description=kw.pop("description", "The station on a world map."),
        topic=kw.pop("topic", "space"),
        replace_id=kw.pop("replace_id", None),
        image_id=kw.pop("image_id", None),
        now=kw.pop("now", NOW),
    )


async def _images_in(box: Box, scoped: SessionContext, session_id: str) -> int:
    async with scoped_session(box.maker, scoped) as session:
        n = await session.scalar(
            text("SELECT count(*) FROM app.generated_images WHERE agent_session_id = :id"),
            {"id": session_id},
        )
        return int(n or 0)


async def test_a_health_chats_library_widget_stays_behind_the_health_firewall(box: Box) -> None:
    pid, owner = await box.owner()
    session_id, health, domain = await box.chat(owner, ("health",))
    widget = await box.widget(owner, session_id, health, domain)
    item = await _save(box, owner, widget)
    assert item.domain_code == "health"

    assert [i.id for i, _ in await box.repo.list(owner)] == [item.id]
    assert [i.id for i, _ in await box.repo.list(health)] == [item.id]
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    for other in (
        read_context(pid, ("general",)),
        read_context(pid, ("finance",)),
        UNSCOPED,
        token,
    ):
        assert await box.repo.list(other) == []
        assert await box.repo.get(other, item.id) is None
        assert await box.repo.find(other, item.id[:8]) is None
        assert await box.repo.named(other, "health", item.name) is None
        assert not await box.repo.remove(other, item.id)
        async with scoped_session(box.maker, other) as session:
            seen = await session.execute(
                text("SELECT code FROM app.widget_library WHERE id = :id"), {"id": item.id}
            )
            assert seen.first() is None
    # A general chat can't add it, however it asks.
    general_id, general, general_domain = await box.chat(owner, ())
    assert await box.repo.get(general, item.id) is None
    assert await box.repo.get(health, item.id) is not None
    # A scoped principal can't stamp a library row into a domain it doesn't hold.
    with pytest.raises(ProgrammingError):
        async with scoped_session(box.maker, read_context(pid, ("general",))) as session:
            await session.execute(
                text(
                    "INSERT INTO app.widget_library (id, domain_code, name, title, code)"
                    " VALUES (gen_random_uuid(), 'health', 'x', 'X', 'print(1)')"
                )
            )
    assert general_domain == "general" and general_id


async def test_a_save_is_bound_to_the_card_and_packs_no_pad_and_no_values(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    async with scoped_session(box.maker, scoped) as session:
        await PadRepo().put(
            session,
            uuid.UUID(session_id),
            "home-location.json",
            '{"home": "47.6101"}',
            scope=JERV_SCOPE,
        )
    widget = await box.widget(owner, session_id, scoped, domain, pad=True)
    assert await box.library.pad_names(owner, session_id) == ["home-location.json"]
    with pytest.raises(StaleProposal):
        await _save(box, owner, widget, digest="0" * 64)
    item = await _save(box, owner, widget)
    assert (item.title, item.topic, item.name) == ("Where's the ISS", "Space", "wheres-the-iss")
    assert item.controls == CONTROLS and item.alert_hold == 2 and item.width == 640
    async with scoped_session(box.maker, owner) as session:
        row = (
            (
                await session.execute(
                    text("SELECT * FROM app.widget_library WHERE id = :id"), {"id": item.id}
                )
            )
            .mappings()
            .one()
        )
    # No pad column, no pad text, no value the owner set: the row holds none of them.
    assert "pad" not in row and "control_values" not in row
    assert "47.6101" not in str(dict(row)) and "home" not in str(dict(row))
    # A re-save of the widget makes the old card's Save stale.
    await box.widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name=widget.name,
        sources=widget.sources,
        code="print(2)",
        pad=True,
        width=640,
        theme="dark",
        outright=True,
        now=NOW,
        controls=CONTROLS,
        alert_template="ISS over {place}",
        alert_hold=2,
        files=widget.files,
    )
    with pytest.raises(StaleProposal):
        await _save(box, owner, widget)
    # A widget waiting for its OK can't be saved at all.
    asked = await box.widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name="new-one",
        sources=(),
        code="print(1)",
        pad=False,
        width=720,
        theme="dark",
        outright=False,
        now=NOW,
    )
    with pytest.raises(LibraryRefused):
        await _save(box, owner, asked.widget, title="New")


async def test_files_are_the_librarys_own_and_outlive_the_chat(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    widget = await box.widget(owner, session_id, scoped, domain)
    item = await _save(box, owner, widget)
    [copied] = item.files
    assert (copied.name, copied.filename, copied.size) == ("land.txt", "world-land.txt", 10)
    assert item.preview_sha256 is not None
    assert item.source_session_id == session_id

    async with scoped_session(box.maker, owner) as session:
        await session.execute(
            text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": session_id}
        )
    kept = await box.repo.get(owner, item.id)
    assert kept is not None and kept.source_session_id is None and kept.source_widget_id is None
    assert await box.blobs.get(copied.sha256) == b"0 0 coast\n"
    assert await box.library.preview(owner, item.id) == _png()

    # Added to a new chat, its file is that chat's own attachment and its picture that chat's.
    target, target_ctx, target_domain = await box.chat(owner, ())
    copy = await box.library.add(
        owner, kept, target, target_ctx, target_domain, approved_by="owner_turn"
    )
    assert copy.approved and copy.approved_by == "owner_turn" and copy.library_id == item.id
    # The saved widget's code was the owner's, and so is the copy's, added outright.
    assert kept.code_by_owner and copy.code_by_owner
    assert not copy.pad and copy.control_values == {} and copy.values == {"zoom": 1}
    assert copy.title == "Where's the ISS" and copy.alert_hold == 2
    [f] = copy.files
    att_ctx = await box.attachments.session_read_context(owner, target)
    assert att_ctx is not None
    info = await box.attachments.get(att_ctx, f.attachment_id)
    assert info is not None and info.session_id == target and info.shelved
    assert await box.blobs.get(info.sha256) == b"0 0 coast\n"
    assert copy.last_image_id is not None
    # Dave added it in his own turn, so nothing waits to tell him at his next.
    assert await box.widgets.take_answers(target_ctx, target) == []


async def test_an_add_respects_the_cap_takes_a_free_name_and_remove_keeps_the_copies(
    box: Box,
) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    widget = await box.widget(owner, session_id, scoped, domain)
    item = await _save(box, owner, widget)
    # Added to the chat it came from, it doesn't overwrite the widget there.
    again = await box.library.add(owner, item, session_id, scoped, domain, approved_by="owner_turn")
    assert again.name == "wheres-the-iss-2"
    for _ in range(MAX_WIDGETS_PER_CHAT - 2):
        await box.library.add(owner, item, session_id, scoped, domain, approved_by="owner_turn")
    before = await box.attachments.list_for_session(scoped, session_id)
    images_before = await _images_in(box, scoped, session_id)
    with pytest.raises(WidgetRefused, match="already holds"):
        await box.library.add(owner, item, session_id, scoped, domain, approved_by="owner_turn")
    # The refused add copied no file and no picture in: they go in only after the widget.
    assert len(await box.attachments.list_for_session(scoped, session_id)) == len(before)
    assert await _images_in(box, scoped, session_id) == images_before
    assert [c for c, _ in await box.repo.chats(owner, item.id)] == [session_id]
    # Four copies in one chat are used in one chat, not four.
    [(_, used)] = await box.repo.list(owner)
    assert used == 1
    other, other_ctx, other_domain = await box.chat(owner, ())
    await box.library.add(owner, item, other, other_ctx, other_domain, approved_by=None)
    [(_, used)] = await box.repo.list(owner)
    assert used == 2

    assert await box.repo.remove(owner, item.id)
    left = await box.widgets.list(scoped, session_id)
    assert len(left) == MAX_WIDGETS_PER_CHAT and all(w.library_id is None for w in left)


async def test_a_name_is_held_per_domain_and_replace_writes_over_it(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    widget = await box.widget(owner, session_id, scoped, domain)
    first = await _save(box, owner, widget)
    with pytest.raises(NameTaken) as taken:
        await _save(box, owner, widget, description="again")
    assert taken.value.existing.id == first.id
    replaced = await _save(box, owner, widget, description="again", replace_id=first.id)
    assert replaced.id == first.id and replaced.description == "again"
    other = await _save(box, owner, widget, title="ISS tracker")
    assert other.name == "iss-tracker"
    # The same name from a health chat is its own item: a general save never meets it.
    hid, health, hdomain = await box.chat(owner, ("health",))
    hwidget = await box.widget(owner, hid, health, hdomain)
    hitem = await _save(box, owner, hwidget)
    assert hitem.name == "wheres-the-iss"
    assert await box.repo.from_widget(scoped, widget.id) is not None
    # Replace writes only over the item of that name in that domain: never another name's,
    # and never across the firewall.
    with pytest.raises(LibraryRefused, match="isn't the library widget"):
        await _save(box, owner, widget, title="Something else", replace_id=first.id)
    with pytest.raises(LibraryRefused):
        await _save(box, owner, widget, replace_id=hitem.id)
    kept = await box.repo.get(owner, hitem.id)
    assert kept is not None and kept.domain_code == "health"


@pytest.fixture
def owners_turn() -> Iterator[None]:
    token = owner_turn.set(True)
    yield
    owner_turn.reset(token)


class Sandbox:
    async def run(self, code: str, **kw: Any) -> Ran:
        return Ran(ok=True, stdout='{"values": {"n": 1}}', files={})


async def test_the_tools_library_actions(box: Box, owners_turn: None) -> None:
    pid, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    widget = await box.widget(owner, session_id, scoped, domain)
    runner = WidgetRunner(
        box.widgets,
        None,
        Sandbox(),  # type: ignore[arg-type]
        None,  # type: ignore[arg-type]
        box.maker,
        box.blobs,
        box.images,
        attachments=box.attachments,
    )
    tool = build_widget_handlers(box.widgets, runner, library=box.library)["widget"]

    def ctx(session: str = session_id, **kw: Any) -> ToolContext:
        return ToolContext(
            session=owner,
            scopes=(),
            agent_session_id=session,
            agent_tools=frozenset({"widget", "web_fetch"}),
            **kw,
        )

    card = await tool(
        {
            "action": "library_save",
            "name": widget.name,
            "title": "Where's the ISS",
            "description": "The station on a world map.",
            "topic": "space",
        },
        ctx(),
    )
    assert isinstance(card, ToolOutput) and card.view is not None
    assert card.view.view == "widget_library_save"
    assert card.view.data["digest"] == library_digest(widget)
    assert card.view.data["goes"]["files"] == [
        {"name": "land.txt", "filename": "world-land.txt", "size": 10}
    ]
    # Even the owner's clean turn only shows the card: nothing is saved until his tap.
    assert await box.repo.list(owner) == []
    refused = await tool(
        {"action": "library_save", "name": widget.name, "description": "see https://x.example"},
        ctx(),
    )
    assert "site" in str(refused)

    item = await _save(box, owner, widget)
    # The owner's loose words, a typo in them, find it, and say what matched.
    found = await tool({"action": "library_find", "query": "the statoin's maps"}, ctx())
    assert isinstance(found, ToolOutput) and item.id[:8] in found
    assert "api.wheretheiss.at" in found and "matched statoin, map (description)" in found
    every = await tool({"action": "library_find"}, ctx())
    assert item.id[:8] in every and "newest first" in every
    nothing = await tool({"action": "library_find", "query": "tides"}, ctx())
    assert "No widget" in str(nothing)

    target, target_ctx, _ = await box.chat(owner, ())
    # A turn not the owner's own gets an ask card, as a new widget's save would.
    token = owner_turn.set(False)
    try:
        asked = await tool({"action": "library_add", "id": item.id[:8]}, ctx(target))
    finally:
        owner_turn.reset(token)
    assert isinstance(asked, ToolOutput) and asked.view is not None
    assert asked.view.view == "widget_approval" and asked.result_brief == "asked"
    assert asked.view.data["reason"] == "not_owner"
    [pending] = await box.widgets.list(target_ctx, target)
    assert not pending.approved and pending.waiting and pending.library_id == item.id
    # The owner's own turn adds it outright, even after outside text: its addresses were
    # allowed when he saved it, and nothing read can change them.
    added = await tool(
        {"action": "library_add", "id": item.id}, ctx(target, outside_reads=["web_fetch"])
    )
    assert isinstance(added, ToolOutput) and added.result_brief == "added"
    names = {w.name: w for w in await box.widgets.list(target_ctx, target)}
    assert names["wheres-the-iss-2"].approved_by == "owner_turn"
    assert names["wheres-the-iss-2"].sources == item.sources
    # A health chat's item is not found from a general chat.
    hid, health, hdomain = await box.chat(owner, ("health",))
    hitem = await _save(box, owner, await box.widget(owner, hid, health, hdomain, name="h"))
    missing = await tool({"action": "library_add", "id": hitem.id}, ctx(target))
    assert "No library widget" in str(missing)
    assert pid


async def test_a_chat_seeing_several_domains_gets_only_its_own_stamps_items(
    box: Box, owners_turn: None
) -> None:
    pid, owner = await box.owner()
    hid, health, hdomain = await box.chat(owner, ("health",))
    hitem = await _save(box, owner, await box.widget(owner, hid, health, hdomain))
    assert hitem.domain_code == "health"
    # A chat that sees several firewalled domains is stamped its most sensitive one (health,
    # then finance, then location), so a Brain chat holding health finds a health item. One
    # stamped another domain must not take it in, though RLS alone would let it through.
    both_id, both, both_domain = await box.chat(owner, ("general", "health", "finance"))
    assert both_domain == "health"
    assert [m.item.id for m in await box.repo.search(both, "", domain=both_domain)] == [hitem.id]
    assert both_id
    mid, mixed, mdomain = await box.chat(owner, ("finance", "location"))
    assert mdomain == "finance"
    widened = read_context(pid, ("health", "finance", "location"))
    assert await box.repo.get(widened, hitem.id) is not None
    assert await box.repo.search(mixed, "", domain=mdomain) == []
    assert await box.repo.find(mixed, hitem.id[:8], domain=mdomain) is None
    with pytest.raises(LibraryRefused, match="saved from a health chat"):
        await box.library.add(owner, hitem, mid, mixed, mdomain, approved_by="owner_turn")
    assert await box.widgets.list(mixed, mid) == []
    tool = build_widget_handlers(box.widgets, None, library=box.library)["widget"]  # type: ignore[arg-type]
    ctx = ToolContext(
        session=owner,
        scopes=(),
        agent_session_id=mid,
        agent_tools=frozenset({"widget", "web_fetch"}),
    )
    found = await tool({"action": "library_find"}, ctx)
    assert hitem.id[:8] not in found and "empty for this chat" in found
    assert "No library widget" in await tool({"action": "library_add", "id": hitem.id}, ctx)
    # The health chat itself finds and adds it.
    assert [m.item.id for m in await box.repo.search(health, "", domain=hdomain)] == [hitem.id]
    assert pid


async def test_the_save_packs_the_picture_the_card_showed(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    widget = await box.widget(owner, session_id, scoped, domain)
    shown = widget.last_image_id
    assert shown is not None
    # A later run (a watch, every few minutes) draws a new picture between card and tap.
    newer = Image.new("RGB", (8, 4), "white")
    out = io.BytesIO()
    newer.save(out, format="PNG")
    later = await persist_chat_image(
        box.maker,
        scoped,
        box.blobs,
        box.images,
        data=out.getvalue(),
        provenance="widget",
        model="htmlrender",
        prompt="widget",
        agent_session_id=session_id,
    )
    await box.widgets.record_run(
        scoped, widget.id, now=NOW, error=None, result={}, image_id=str(later.id)
    )
    item = await _save(box, owner, widget, image_id=shown)
    assert await box.library.preview(owner, item.id) == _png()
    # A picture from another chat is never packed, whatever id the card sends.
    oid, other, odomain = await box.chat(owner, ())
    foreign = await persist_chat_image(
        box.maker,
        other,
        box.blobs,
        box.images,
        data=out.getvalue(),
        provenance="widget",
        model="htmlrender",
        prompt="widget",
        agent_session_id=oid,
    )
    again = await _save(box, owner, widget, title="ISS two", image_id=str(foreign.id))
    assert again.preview_sha256 is None and odomain


async def test_the_box_wide_cap_counts_every_domain(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    from jbrain.agent import widgetlibrary

    _, owner = await box.owner()
    monkeypatch.setattr(widgetlibrary, "MAX_ITEMS", 1)
    hid, health, hdomain = await box.chat(owner, ("health",))
    await _save(box, owner, await box.widget(owner, hid, health, hdomain))
    gid, general, gdomain = await box.chat(owner, ())
    gwidget = await box.widget(owner, gid, general, gdomain)
    # The general chat sees none of the health item, but the box is full.
    assert await box.repo.list(general) == []
    with pytest.raises(LibraryRefused, match="holds 1 widgets"):
        await _save(box, owner, gwidget)
    # A refused description copies nothing either.
    with pytest.raises(LibraryRefused, match="site"):
        await _save(box, owner, gwidget, description="from https://x.example")


async def test_the_pad_files_its_code_opens_travel_into_the_new_chats_pad(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    async with scoped_session(box.maker, scoped) as session:
        for name, content in (
            ("spacex-logo.b64", "aGVsbG8="),
            ("home-location.json", '{"home": "47.6101"}'),
        ):
            await PadRepo().put(session, uuid.UUID(session_id), name, content, scope=JERV_SCOPE)
    widget = await box.widget(owner, session_id, scoped, domain, pad=True)
    saved = await box.widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name=widget.name,
        sources=widget.sources,
        code="logo = open('spacex-logo.b64').read()\nprint(1)",
        pad=True,
        width=widget.width,
        theme=widget.theme,
        outright=True,
        now=NOW,
        controls=widget.controls,
        alert_template=widget.alert_template,
        alert_hold=widget.alert_hold,
        files=widget.files,
    )
    widget = saved.widget
    card = save_card(
        widget,
        title="t",
        description="",
        topic="",
        pad_files=await box.library.pad_names(owner, session_id),
        existing=None,
        pad_going=await box.library.pad_going(owner, widget),
    )
    goes = card.data["goes"]
    assert goes["pad_goes"] == [{"name": "spacex-logo.b64", "size": 8}]
    assert goes["pad_files"] == ["home-location.json"]
    # The Save is bound to the pad text the card showed: the widget's digest alone is stale,
    # and so is the card's once that file is rewritten.
    with pytest.raises(StaleProposal):
        await _save(box, owner, widget)
    async with scoped_session(box.maker, scoped) as session:
        await PadRepo().put(
            session, uuid.UUID(session_id), "spacex-logo.b64", "c3dhcA==", scope=JERV_SCOPE
        )
    with pytest.raises(StaleProposal):
        await _save(box, owner, widget, digest=card.data["digest"])
    async with scoped_session(box.maker, scoped) as session:
        await PadRepo().put(
            session, uuid.UUID(session_id), "spacex-logo.b64", "aGVsbG8=", scope=JERV_SCOPE
        )
    item = await _save(box, owner, widget, digest=card.data["digest"])
    assert item.source_digest == card.data["digest"]
    assert [(f.name, f.pad) for f in item.files] == [("land.txt", False), ("spacex-logo.b64", True)]
    # Only the file the code opens went: the rest of the pad never did.
    async with scoped_session(box.maker, owner) as session:
        row = (
            await session.execute(
                text("SELECT files::text FROM app.widget_library WHERE id = :id"), {"id": item.id}
            )
        ).scalar_one()
    assert "home-location" not in row

    target, target_ctx, target_domain = await box.chat(owner, ())
    copy = await box.library.add(
        owner, item, target, target_ctx, target_domain, approved_by="owner_turn"
    )
    assert copy.pad and [f.name for f in copy.files] == ["land.txt"]
    async with scoped_session(box.maker, target_ctx) as session:
        pads = PadRepo()
        chat = uuid.UUID(target)
        assert await pads.get(session, chat, "spacex-logo.b64", scope=JERV_SCOPE) == "aGVsbG8="
        assert await pads.get(session, chat, "home-location.json", scope=JERV_SCOPE) is None
    # A second copy in the same chat finds the same text there and leaves it.
    again = await box.library.add(
        owner, item, target, target_ctx, target_domain, approved_by="owner_turn"
    )
    assert again.pad
    # A chat whose pad holds a different file of that name refuses, leaving no widget.
    other, other_ctx, other_domain = await box.chat(owner, ())
    async with scoped_session(box.maker, other_ctx) as session:
        await PadRepo().put(session, uuid.UUID(other), "spacex-logo.b64", "mine", scope=JERV_SCOPE)
    # After outside text the owner's own turn asks for a copy that turns the pad on.
    tool = build_widget_handlers(box.widgets, None, library=box.library)["widget"]  # type: ignore[arg-type]
    token = owner_turn.set(True)
    try:
        asked = await tool(
            {"action": "library_add", "id": item.id},
            ToolContext(
                session=owner,
                scopes=(),
                agent_session_id=target,
                agent_tools=frozenset({"widget", "web_fetch"}),
                outside_reads=["web_fetch"],
            ),
        )
    finally:
        owner_turn.reset(token)
    assert isinstance(asked, ToolOutput) and asked.result_brief == "asked"
    assert asked.view is not None and asked.view.data["reason"] == "outside"
    assert "reads this chat's pad" in asked
    with pytest.raises(LibraryRefused, match="different spacex-logo.b64"):
        await box.library.add(owner, item, other, other_ctx, other_domain, approved_by="owner_turn")
    assert await box.widgets.list(other_ctx, other) == []
    # Nor any of its files or its picture: the clash is found before anything is copied.
    assert await box.attachments.list_for_session(other_ctx, other) == []
    assert await _images_in(box, other_ctx, other) == 0


async def test_a_brain_chats_widget_never_reaches_a_chat_without_its_firewall(
    box: Box, owners_turn: None
) -> None:
    """A Brain chat holds several scopes. Stamped `general`, as `artifact_domain` stamps any
    chat of several, its library widget (pad files and picture included) was found and
    copied by a Research chat, which has the web. It is stamped `health` now."""
    pid, owner = await box.owner()
    bid, brain, bdomain = await box.chat(owner, ("general", "health"))
    assert bdomain == "health"
    item = await _save(box, owner, await box.widget(owner, bid, brain, bdomain))
    assert item.domain_code == "health"
    for scopes in ((), ("general",), ("general", "finance")):
        cid, chat, cdomain = await box.chat(owner, scopes)
        assert cdomain != "health"
        assert await box.repo.search(chat, "", domain=cdomain) == []
        assert await box.repo.find(chat, item.id[:8], domain=cdomain) is None
        with pytest.raises(LibraryRefused):
            await box.library.add(owner, item, cid, chat, cdomain, approved_by="owner_turn")
    assert pid


class Drawing:
    """The sandbox and renderer a Refresh runs through: what each got, and a picture to keep."""

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.calls: list[dict[str, Any]] = []
        self.configured = True

    async def run(self, code: str, **kw: Any) -> Ran:
        self.calls.append({"code": code, **kw})
        if not self.ok:
            return Ran(ok=False, stderr="KeyError: 'net'", error="exit 1")
        return Ran(ok=True, stdout='{"html": "<b>T-1</b>"}', files={"spacex-logo.b64": "gone"})

    async def render(self, html: str, **kw: Any) -> Any:
        out = io.BytesIO()
        Image.new("RGB", (8, 4), "white").save(out, format="PNG")
        return Rendered(png=out.getvalue(), width=8, height=4, clipped=False)


async def test_a_refresh_runs_the_item_alone_and_keeps_its_new_picture(box: Box) -> None:
    _, owner = await box.owner()
    session_id, scoped, domain = await box.chat(owner, ())
    async with scoped_session(box.maker, scoped) as session:
        await PadRepo().put(
            session, uuid.UUID(session_id), "spacex-logo.b64", "aGVsbG8=", scope=JERV_SCOPE
        )
    widget = await box.widget(owner, session_id, scoped, domain, pad=True)
    saved = await box.widgets.save(
        scoped,
        session_id,
        domain_code=domain,
        name=widget.name,
        sources=(),
        code="logo = open('spacex-logo.b64').read()\nprint(1)",
        pad=True,
        width=widget.width,
        theme=widget.theme,
        outright=True,
        now=NOW,
        controls=widget.controls,
        files=widget.files,
    )
    going = await box.library.pad_going(owner, saved.widget)
    item = await _save(box, owner, saved.widget, digest=save_digest(saved.widget, going))
    old = await box.library.preview(owner, item.id)
    assert old == _png() and item.preview_at is not None

    before = await box.widgets.get(scoped, session_id, saved.widget.id)
    assert before is not None
    drawing = Drawing()
    runner = WidgetRunner(
        box.widgets,
        None,
        drawing,  # type: ignore[arg-type]
        drawing,  # type: ignore[arg-type]
        box.maker,
        box.blobs,
        box.images,
    )
    fresh, error = await box.library.refresh(owner, item.id, runner)
    assert error is None
    assert fresh.preview_at is not None and fresh.preview_at > item.preview_at
    assert fresh.updated_at == item.updated_at and fresh.source_digest == item.source_digest
    assert (await box.library.preview(owner, item.id)) not in (None, old)
    [call] = drawing.calls
    # The library's own copies of its file and pad file, and the inputs' defaults.
    assert call["artifacts"]["land.txt"] == b"0 0 coast\n"
    assert call["files"] == {"spacex-logo.b64": "aGVsbG8="}
    assert b'"zoom": 1' in call["artifacts"]["controls.json"]
    # Nothing a run changes is kept, and no chat gets a picture or a run from it.
    async with scoped_session(box.maker, scoped) as session:
        kept = await PadRepo().get(
            session, uuid.UUID(session_id), "spacex-logo.b64", scope=JERV_SCOPE
        )
    assert kept == "aGVsbG8="
    assert await _images_in(box, scoped, session_id) == 1
    chat_copy = await box.widgets.get(scoped, session_id, saved.widget.id)
    assert chat_copy is not None and chat_copy.last_run_at == before.last_run_at

    # A failed run keeps the picture it had and says why.
    failing = Drawing(ok=False)
    runner_fail = WidgetRunner(
        box.widgets,
        None,
        failing,  # type: ignore[arg-type]
        failing,  # type: ignore[arg-type]
        box.maker,
        box.blobs,
        box.images,
    )
    same, why = await box.library.refresh(owner, item.id, runner_fail)
    assert why is not None and "KeyError" in why and same.preview_at == fresh.preview_at

    # A Replace that lands while a refresh runs keeps its own picture: the run drew old code.
    replaced = await _save(
        box,
        owner,
        saved.widget,
        digest=save_digest(saved.widget, going),
        replace_id=item.id,
        now=datetime(2026, 12, 29, 9, 0, tzinfo=UTC),
    )
    stale = await box.repo.set_preview(
        owner, item.id, "ef" * 32, datetime.now(UTC), drawn_from=fresh.updated_at
    )
    assert stale is not None and stale.preview_sha256 == replaced.preview_sha256

    # A health item is not refreshed from a context that can't see health.
    hid, health, hdomain = await box.chat(owner, ("health",))
    hitem = await _save(box, owner, await box.widget(owner, hid, health, hdomain, name="h"))
    general = read_context(owner.principal_id, ("general",))
    with pytest.raises(LookupError):
        await box.library.refresh(general, hitem.id, runner)
    with pytest.raises(LookupError):
        await box.library.refresh(owner, str(uuid.uuid4()), runner)
