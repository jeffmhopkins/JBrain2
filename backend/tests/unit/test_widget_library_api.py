"""The widget library's routes (WIDGETS_PLAN.md, "Widget library") with the library, the chat's
widgets and the runner faked: owner-only, the save card's Save (stale is 409, a name the library
holds is `taken`), no add route (Dave adds), the page's search ranked as `library_find` ranks,
Remove, the preview, the debug token's read-only list, and the library's small rules
(description, topic, name, the save card's data, the loose-words ranking). Its SQL and
firewall are tests/integration/test_widget_library_pg.py.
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
    rank,
    save_card,
    slug,
    what_goes,
)
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    Source,
    StaleProposal,
    Widget,
    WidgetBusy,
    WidgetFile,
    free_name,
    library_digest,
)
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
    code_by_owner=True,
    source_session_id=SID,
    source_widget_id=WID,
    source_digest=library_digest(WIDGET),
    created_at=NOW,
    updated_at=NOW,
)
AIRSPACE = replace(
    ITEM,
    id="b",
    name="airspace-sweep",
    title="Airspace sweep",
    topic="Radio",
    description="Planes overhead near the pad, by flight and height.",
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

    async def list(self, ctx: Any, *, topic: str = "", domain: str | None = None):  # type: ignore[no-untyped-def]
        self.calls.append(("list", ctx, topic))
        return [(i, 2) for i in self.items.values() if not topic or i.topic == topic]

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
        self.refuse: Exception | None = None

    async def save(self, owner: Any, widget_id: str, **kw: Any) -> LibraryItem:
        self.saved.append({"widget_id": widget_id, **kw})
        if self.refuse is not None:
            raise self.refuse
        if kw["digest"] != library_digest(WIDGET):
            raise StaleProposal("This widget changed since this card.")
        return replace(ITEM, title=kw["title"])

    async def preview(self, ctx: Any, item_id: str) -> bytes | None:
        return b"\x89PNG" if item_id == LID else None

    async def refresh(
        self, owner: Any, item_id: str, runner: Any
    ) -> tuple[LibraryItem, str | None]:
        if self.refuse is not None:
            raise self.refuse
        item = self.repo.items.get(item_id)
        if item is None:
            raise LookupError("no such library widget")
        if runner == "failing":
            return item, "the code failed: KeyError"
        return replace(item, preview_at=NOW), None


@pytest.fixture
def library(client: TestClient, sessions_store: FakeAgentSessions) -> FakeLibrary:  # noqa: F811
    fake = FakeLibrary()
    state = client.app.state  # type: ignore[attr-defined]
    state.widget_library = fake
    state.widgets = FakeWidgets()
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
        ("delete", f"{BASE}/{LID}"),
        ("get", f"{BASE}/from-widget/{WID}"),
        ("post", f"{BASE}/{LID}/refresh"),
    ):
        assert getattr(client, method)(path).status_code == 401, path
    assert library.saved == []


def test_the_list_is_the_owners_whole_library_searched_as_dave_searches(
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
    assert library.repo.calls[-1][0::2] == ("list", "")
    library.repo.items["b"] = AIRSPACE
    found = client.get(BASE, params={"q": "space statoin"}).json()
    assert [i["title"] for i in found["items"]][0] == "Where's the ISS"
    assert [i["title"] for i in client.get(BASE, params={"q": "planes"}).json()["items"]] == [
        "Airspace sweep"
    ]
    # A topic chip narrows the rows; the chips stay every topic.
    radio = client.get(BASE, params={"topic": "Radio"}).json()
    assert [i["title"] for i in radio["items"]] == ["Airspace sweep"]
    assert radio["topics"] == ["Radio", "Space"]


def test_there_is_no_owner_add_dave_adds(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    assert client.post(f"{BASE}/{LID}/add", json={"session_id": SID}).status_code in (404, 405)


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


def test_refresh_keeps_a_new_picture_or_says_why_not(
    client: TestClient,  # noqa: F811
    repo: FakeAuthRepo,  # noqa: F811
    library: FakeLibrary,
) -> None:
    login(client, repo)
    state = client.app.state  # type: ignore[attr-defined]
    state.widget_runner = None
    assert client.post(f"{BASE}/{LID}/refresh").status_code == 503
    state.widget_runner = "ok"
    got = client.post(f"{BASE}/{LID}/refresh").json()
    assert got["error"] is None and got["item"]["preview_at"] == NOW.isoformat()
    assert got["item"]["chats"] == [{"id": SID, "title": "ISS night"}]
    state.widget_runner = "failing"
    failed = client.post(f"{BASE}/{LID}/refresh").json()
    assert failed["error"] == "the code failed: KeyError" and failed["item"]["preview_at"] is None
    assert client.post(f"{BASE}/{WID}/refresh").status_code == 404
    assert client.post(f"{BASE}/nope/refresh").status_code == 404
    library.refuse = WidgetBusy("Where's the ISS is already refreshing.")
    busy = client.post(f"{BASE}/{LID}/refresh")
    assert busy.status_code == 409 and "already refreshing" in busy.json()["detail"]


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


# --- library_find's loose words ---------------------------------------------------------------

ISS = replace(
    ITEM, description="The International Space Station's place now, drawn on a world map."
)
TIDES = replace(
    ITEM,
    id="c",
    name="tide-times",
    title="Tide times",
    topic="Weather",
    description="High and low water at the harbor this week.",
)
SHELF = [(ISS, 1), (AIRSPACE, 0), (TIDES, 3)]


def _top(query: str) -> list[str]:
    return [m.item.title for m in rank(SHELF, query)]


def test_the_owners_loose_words_find_the_widget_he_means() -> None:
    assert _top("space station map")[0] == "Where's the ISS"
    assert _top("planes near the pad") == ["Airspace sweep"]
    assert _top("Where's the ISS?") == ["Where's the ISS"]
    # Case, punctuation and plurals don't stop a match, nor does a typo.
    assert _top("TIDE") == ["Tide times"]
    assert _top("airspce sweap") == ["Airspace sweep"]
    assert _top("the space staton")[0] == "Where's the ISS"
    # One word starting another is a match ("harb" for harbor).
    assert _top("harb") == ["Tide times"]


def test_a_match_says_why_and_noise_is_left_out() -> None:
    [found] = rank(SHELF, "planes near the pad")
    assert found.reason == "plane, near, pad (description)" and found.used_in == 0
    assert rank(SHELF, "the cat's thing") == []
    assert rank(SHELF, "zzzz qqqq") == []


def test_no_words_lists_the_whole_library_as_given() -> None:
    assert [m.item.title for m in rank(SHELF, "")] == [
        "Where's the ISS",
        "Airspace sweep",
        "Tide times",
    ]
    assert [m.item.title for m in rank(SHELF, "the", limit=2)] == [
        "Where's the ISS",
        "Airspace sweep",
    ]
    assert all(m.reason == "" for m in rank(SHELF, ""))
