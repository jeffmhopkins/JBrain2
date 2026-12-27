"""The widget library's routes (WIDGETS_PLAN.md, "Widget library") with the library, the chat's
widgets and the runner faked: owner-only, the save card's Save (stale is 409, a name the library
holds is `taken`), an add that reads the item under the target chat's context (a firewalled item
is a plain 409), only into a Dave chat, runs once and posts its card as a box card, Remove, the
preview, the debug token's read-only list, and the library's small rules (description, topic,
name, the save card's data). Its SQL and firewall are tests/integration/test_widget_library_pg.py.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.session import AgentSessionInfo, read_context
from jbrain.agent.widgetcontrols import parse_controls
from jbrain.agent.widgetlibrary import (
    LibraryFile,
    LibraryItem,
    LibraryRefused,
    NameTaken,
    check_description,
    check_topic,
    save_card,
    slug,
    what_goes,
)
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    Source,
    StaleProposal,
    Widget,
    WidgetFile,
    free_name,
    library_digest,
)
from jbrain.agent.widgettools import WidgetRun
from jbrain.api import debug_widgets
from tests.unit.test_agent_api import (  # noqa: F401
    FakeAgentSessions,
    FakeAuthRepo,
    FakeTranscript,
    chat_attachments,
    chat_blobs,
    client,
    login,
    repo,
    runlog,
    sessions_store,
    transcript,
)
from tests.unit.test_debug_api import _auth, _state, debug_client  # noqa: F401 - fixture

SID = "6f1c1f9e-0000-4000-8000-000000000001"
HEALTH_SID = "6f1c1f9e-0000-4000-8000-000000000002"
CODER_SID = "6f1c1f9e-0000-4000-8000-000000000003"
WID = "6f1c1f9e-0000-4000-8000-0000000000aa"
LID = "6f1c1f9e-0000-4000-8000-0000000000bb"
NOW = datetime(2026, 12, 27, 18, 0, tzinfo=UTC)
GENERAL = read_context("owner-1", ("general",))
HEALTH = read_context("owner-1", ("health",))


def _sees(ctx: Any, item: LibraryItem) -> bool:
    return not ctx.owner_scoped or item.domain_code in ctx.domain_scopes


FEED = "https://api.wheretheiss.at/v1/satellites/25544"
WIDGET = Widget(
    id=WID,
    session_id=SID,
    name="wheres-the-iss",
    sources=(Source("iss.json", FEED),),
    code="print(1)",
    approved_at=NOW,
    title="Where's the ISS",
    files=(WidgetFile("land.txt", "att-1", "world-land.txt", 11_000),),
    pad=True,
    last_image_id="img-1",
)
ITEM = LibraryItem(
    id=LID,
    domain_code="general",
    name="wheres-the-iss",
    title="Where's the ISS",
    description="The station on a world map.",
    topic="Space",
    code="print(1)",
    sources=(Source("iss.json", FEED),),
    controls=parse_controls(
        [
            {"type": "number", "name": "zoom", "label": "Zoom", "min": 1, "max": 4, "step": 1},
            {"type": "button", "label": "Now", "action": "now"},
        ]
    ),
    width=720,
    theme="dark",
    alert_template=None,
    alert_hold=1,
    files=(LibraryFile("land.txt", "ab" * 32, "world-land.txt", 11_000, "text/plain"),),
    preview_sha256="cd" * 32,
    source_session_id=SID,
    source_widget_id=WID,
    source_digest=library_digest(WIDGET),
    created_at=NOW,
    updated_at=NOW,
)


class FakeWidgets:
    async def chat(self, ctx: Any, session_id: str):  # type: ignore[no-untyped-def]
        if session_id == SID:
            return (GENERAL, "general")
        if session_id in (HEALTH_SID, CODER_SID):
            return (HEALTH, "health")
        return None

    async def locate(self, ctx: Any, widget_id: str) -> str | None:
        return SID if widget_id == WID else None

    async def get(self, ctx: Any, session_id: str, widget_id: str) -> Widget | None:
        return replace(WIDGET, id=widget_id, session_id=session_id)


class FakeRepo:
    def __init__(self) -> None:
        self.items: dict[str, LibraryItem] = {LID: ITEM}
        self.calls: list[tuple[Any, ...]] = []

    async def list(self, ctx: Any, *, query: str = "", topic: str = "", limit: int = 200):  # type: ignore[no-untyped-def]
        self.calls.append(("list", ctx, query, topic))
        rows = [
            (i, 2) for i in self.items.values() if not isinstance(ctx, str) or i.domain_code in ctx
        ]
        return [r for r in rows if query.lower() in r[0].title.lower()]

    async def get(self, ctx: Any, item_id: str) -> LibraryItem | None:
        item = self.items.get(item_id)
        if item is None:
            return None
        return item if _sees(ctx, item) else None

    async def chats(self, ctx: Any, item_id: str) -> list[tuple[str, str]]:
        return [(SID, "ISS night")]

    async def chat_title(self, ctx: Any, session_id: str) -> str | None:
        return "ISS night"

    async def from_widget(self, ctx: Any, widget_id: str) -> LibraryItem | None:
        return ITEM if widget_id == WID else None

    async def remove(self, ctx: Any, item_id: str) -> bool:
        self.calls.append(("remove", item_id))
        return self.items.pop(item_id, None) is not None


class FakeLibrary:
    def __init__(self) -> None:
        self.repo = FakeRepo()
        self.saved: list[dict[str, Any]] = []
        self.added: list[tuple[str, str | None, Any]] = []
        self.refuse: Exception | None = None

    async def save(self, owner: Any, widget_id: str, **kw: Any) -> LibraryItem:
        self.saved.append({"widget_id": widget_id, **kw})
        if self.refuse is not None:
            raise self.refuse
        if kw["digest"] != library_digest(WIDGET):
            raise StaleProposal("This widget changed since this card.")
        return replace(ITEM, title=kw["title"])

    async def add(self, owner, item, session_id, scoped, domain, *, approved_by):  # type: ignore[no-untyped-def]
        self.added.append((session_id, approved_by, scoped))
        if self.refuse is not None:
            raise self.refuse
        widget = replace(
            WIDGET, id="w-new", session_id=session_id, library_id=item.id, pad=False, files=()
        )

        class Added:
            pass

        out = Added()
        out.widget = widget  # type: ignore[attr-defined]
        out.files = ()  # type: ignore[attr-defined]
        return out

    async def preview(self, ctx: Any, item_id: str) -> bytes | None:
        return b"\x89PNG" if item_id == LID else None


class FakeRunner:
    def __init__(self) -> None:
        self.runs: list[str] = []

    async def run(self, ctx: Any, scoped: Any, widget: Widget, **kw: Any) -> WidgetRun:
        self.runs.append(widget.id)
        return WidgetRun(image_id="img-2", fetched_at=NOW.isoformat())


class ShownTranscript(FakeTranscript):
    def __init__(self) -> None:
        super().__init__()
        self.shown: list[dict[str, Any]] = []

    async def record_shown(self, ctx: Any, **kw: Any) -> None:
        self.shown.append(kw)


@pytest.fixture
def library(client: TestClient, sessions_store: FakeAgentSessions) -> FakeLibrary:  # noqa: F811
    fake = FakeLibrary()
    state = client.app.state  # type: ignore[attr-defined]
    state.widget_library = fake
    state.widgets = FakeWidgets()
    state.widget_runner = FakeRunner()
    state.agent_transcript = ShownTranscript()
    for sid, agent, scopes in (
        (SID, "jerv", ()),
        (HEALTH_SID, "jerv", ("health",)),
        (CODER_SID, "coder", ()),
    ):
        sessions_store.add(
            AgentSessionInfo(
                id=sid,
                title="chat",
                status="active",
                domain_scopes=scopes,
                subject_ids=(),
                created_at=NOW,
                last_active_at=NOW,
                agent=agent,
            )
        )
    return fake


BASE = "/api/agent/widget-library"


def test_the_library_routes_require_the_owner(
    client: TestClient,  # noqa: F811
    library: FakeLibrary,
) -> None:
    for method, path in (
        ("get", BASE),
        ("post", BASE),
        ("get", f"{BASE}/{LID}"),
        ("get", f"{BASE}/{LID}/preview"),
        ("post", f"{BASE}/{LID}/add"),
        ("delete", f"{BASE}/{LID}"),
        ("get", f"{BASE}/from-widget/{WID}"),
    ):
        assert getattr(client, method)(path).status_code == 401, path
    assert library.saved == [] and library.added == []


def test_the_list_reads_the_owners_whole_library_or_a_chats_own(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    body = client.get(BASE).json()
    [row] = body["items"]
    assert row["title"] == "Where's the ISS" and row["hosts"] == ["api.wheretheiss.at"]
    assert row["files"] == [{"name": "land.txt", "filename": "world-land.txt", "size": 11000}]
    assert (row["inputs"], row["buttons"], row["used_in"]) == (1, 1, 2)
    assert body["topics"] == ["Space"] and body["max"] == 200
    # A chat's sheet reads under that chat's own context.
    client.get(BASE, params={"session_id": SID, "q": "iss"})
    assert library.repo.calls[-2][1:] == (GENERAL, "iss", "")
    assert client.get(BASE, params={"session_id": "nope"}).status_code == 404


def test_save_is_bound_to_the_card_and_a_taken_name_offers_replace(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    body = {"widget_id": WID, "digest": library_digest(WIDGET), "title": "ISS", "topic": "space"}
    got = client.post(BASE, json=body)
    assert got.status_code == 200 and got.json()["item"]["title"] == "ISS"
    assert library.saved[-1]["replace_id"] is None
    stale = client.post(BASE, json=body | {"digest": "0" * 64})
    assert stale.status_code == 409 and "changed" in stale.json()["detail"]
    assert client.post(BASE, json=body | {"digest": "abc"}).status_code == 422
    library.refuse = NameTaken(ITEM)
    taken = client.post(BASE, json=body).json()
    assert taken == {"item": None, "taken": {"id": LID, "title": "Where's the ISS"}}
    library.refuse = None
    client.post(BASE, json=body | {"replace_id": LID})
    assert library.saved[-1]["replace_id"] == LID
    library.refuse = LibraryRefused("description must not name a site or address.")
    assert client.post(BASE, json=body).status_code == 422
    library.refuse = LookupError("no such widget")
    assert client.post(BASE, json=body).status_code == 404
    assert client.post(BASE, json=body | {"replace_id": "nope"}).status_code == 404


def test_a_save_cards_state_and_a_widgets_page(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    saved = client.get(f"{BASE}/from-widget/{WID}").json()
    assert saved["item"]["id"] == LID and saved["digest"] == library_digest(WIDGET)
    assert client.get(f"{BASE}/from-widget/{LID}").status_code == 404
    page = client.get(f"{BASE}/{LID}").json()
    assert page["chats"] == [{"id": SID, "title": "ISS night"}]
    assert page["saved_from"] == {"id": SID, "title": "ISS night"}
    assert page["input_labels"] == ["Zoom"] and page["used_in"] == 1
    assert client.get(f"{BASE}/{WID}").status_code == 404
    pic = client.get(f"{BASE}/{LID}/preview")
    assert pic.status_code == 200 and pic.headers["content-type"] == "image/png"
    assert client.get(f"{BASE}/{WID}/preview").status_code == 404


def test_an_add_is_the_owners_approval_runs_once_and_posts_its_card(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    got = client.post(f"{BASE}/{LID}/add", json={"session_id": SID})
    assert got.status_code == 200
    assert got.json() == {
        "widget_id": "w-new",
        "session_id": SID,
        "name": "wheres-the-iss",
        "title": "Where's the ISS",
        "ran": True,
        "error": None,
    }
    assert library.added == [(SID, "owner_card", GENERAL)]
    state = client.app.state  # type: ignore[attr-defined]
    assert state.widget_runner.runs == ["w-new"]
    [shown] = state.agent_transcript.shown
    assert shown["session_id"] == SID
    assert shown["continuation"]["widget_added"] == "Where's the ISS"
    [step] = shown["steps"]
    assert step["view"]["view"] == "widget_card" and step["view"]["data"]["image_id"] == "img-2"


def test_an_add_is_refused_across_a_firewall_outside_a_dave_chat_and_past_the_cap(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    library.repo.items[LID] = replace(ITEM, domain_code="health")
    walled = client.post(f"{BASE}/{LID}/add", json={"session_id": SID})
    assert walled.status_code == 409 and "health chat" in walled.json()["detail"]
    assert library.added == []
    assert client.post(f"{BASE}/{LID}/add", json={"session_id": HEALTH_SID}).status_code == 200
    coder = client.post(f"{BASE}/{LID}/add", json={"session_id": CODER_SID})
    assert coder.status_code == 422
    assert client.post(f"{BASE}/{WID}/add", json={"session_id": SID}).status_code == 404
    other = "6f1c1f9e-0000-4000-8000-000000000009"
    assert client.post(f"{BASE}/{LID}/add", json={"session_id": other}).status_code == 404
    library.refuse = LibraryRefused(f"this chat already holds {MAX_WIDGETS_PER_CHAT} widgets")
    capped = client.post(f"{BASE}/{LID}/add", json={"session_id": HEALTH_SID})
    assert capped.status_code == 409 and "already holds" in capped.json()["detail"]


def test_remove_is_owner_only_and_says_when_nothing_was_there(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    assert client.delete(f"{BASE}/{LID}").json() == {"removed": True}
    assert client.delete(f"{BASE}/{LID}").status_code == 404
    assert client.delete(f"{BASE}/nope").status_code == 404


def test_the_library_is_not_on_a_box_without_it(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    client.app.state.widget_library = None  # type: ignore[attr-defined]
    assert client.get(BASE).status_code == 503


# --- the debug token's read-only list ---------------------------------------------------------


@pytest.fixture
def _owner(monkeypatch: pytest.MonkeyPatch) -> None:
    async def owner(maker: Any) -> str:
        return "owner-1"

    monkeypatch.setattr(debug_widgets, "owner_principal_id", owner)


def test_the_debug_list_shows_hosts_names_and_sizes_only(
    debug_client: tuple[TestClient, str],  # noqa: F811
    _owner: None,
) -> None:
    web, key = debug_client
    path = "/api/debug/widget-library"
    assert web.get(path).status_code == 401
    state = _state(web)
    state.widget_library = None
    assert web.get(path, headers=_auth(key)).status_code == 503
    state.widget_library = FakeLibrary()
    body = web.get(path, headers=_auth(key)).json()
    [row] = body["items"]
    assert row["hosts"] == ["api.wheretheiss.at"]
    assert row["files"] == [{"name": "land.txt", "size": 11000}]
    assert row["used_in"] == 2 and row["topic"] == "Space"
    # No code, no description, no address.
    assert "code" not in row and "description" not in row and FEED not in str(body)
    assert web.post(path, headers=_auth(key)).status_code in (401, 405)


# --- the library's small rules -------------------------------------------------------------


def test_a_description_is_one_line_naming_no_site() -> None:
    assert check_description(None) == ""
    assert check_description("  The station\n on a map ") == "The station on a map"
    with pytest.raises(LibraryRefused, match="site"):
        check_description("from api.wheretheiss.at")
    with pytest.raises(LibraryRefused, match="200"):
        check_description("x" * 201)


def test_a_topic_is_one_short_word() -> None:
    assert check_topic("space") == "Space"
    assert check_topic(None) == "" and check_topic("  ") == ""
    for bad in ("a" * 17, "Space!", "1st"):
        with pytest.raises(LibraryRefused):
            check_topic(bad)


def test_names_file_under_a_slug_and_a_chat_never_loses_one() -> None:
    assert slug("Where's the ISS", "fallback") == "wheres-the-iss"
    assert slug("!!!", "fallback") == "fallback"
    assert len(slug("x" * 80, "f")) == 40
    assert free_name("iss", set()) == "iss"
    assert free_name("iss", {"iss", "iss-2"}) == "iss-3"
    assert free_name("a" * 40, {"a" * 40}) == "a" * 38 + "-2"
    taken = {"iss"} | {f"iss-{n}" for n in range(2, MAX_WIDGETS_PER_CHAT + 3)}
    assert free_name("iss", taken).startswith("widget-")


def test_the_save_card_shows_what_goes_and_binds_the_widget_as_it_is() -> None:
    card = save_card(
        WIDGET,
        title="Where's the ISS",
        description="d",
        topic="Space",
        pad_files=["home-location.json"],
        existing=ITEM,
    )
    data = card.data
    assert card.view == "widget_library_save" and data["digest"] == library_digest(WIDGET)
    assert data["existing"] == {"id": LID, "title": "Where's the ISS"}
    goes = data["goes"]
    assert goes["sources"] == [{"name": "iss.json", "host": "api.wheretheiss.at"}]
    assert goes["files"] == [{"name": "land.txt", "filename": "world-land.txt", "size": 11000}]
    assert goes["pad"] and goes["pad_files"] == ["home-location.json"]
    assert what_goes(replace(WIDGET, pad=False), [])["pad"] is False
    # Anything the save would copy changes the digest; the owner's values do not.
    assert library_digest(replace(WIDGET, code="print(2)")) != library_digest(WIDGET)
    assert library_digest(replace(WIDGET, pad=False)) != library_digest(WIDGET)
    assert library_digest(replace(WIDGET, width=800)) != library_digest(WIDGET)
    assert library_digest(replace(WIDGET, control_values={"z": 1})) == library_digest(WIDGET)
