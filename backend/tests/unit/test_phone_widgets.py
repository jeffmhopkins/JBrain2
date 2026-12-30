"""The Android app's home-screen widget routes (api/phone_widgets.py, WIDGETS_PLAN.md W5).

They take no session, so they must refuse anything the owner site's guard didn't vouch for and
any page riding the phone's key in the WebView; past that they read the library as the owner and
run an item as the library page's Refresh does. The library itself is faked as in
test_widget_library_api.py."""

import base64
from dataclasses import replace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.widgets import WidgetBusy
from tests.unit.test_owner_devices import PHONE, _site
from tests.unit.test_phone_logs import auth, client, owner_session  # noqa: F401 - fixtures
from tests.unit.test_widget_library_api import ITEM, LID, NOW, FakeLibrary

PNG = base64.b64encode(b"\x89PNG").decode("ascii")


@pytest.fixture
def library(client: TestClient) -> FakeLibrary:  # noqa: F811
    fake = FakeLibrary()
    state = cast(Any, client.app).state
    state.widget_library = fake
    state.widget_runner = "runner"
    return fake


def _post(c: TestClient, path: str, headers: dict[str, str] | None = None) -> Any:
    return c.post(path, json={}, headers=_site(PHONE) if headers is None else headers)


@pytest.mark.usefixtures("library")
def test_only_the_app_on_an_enrolled_phone_may_ask(client: TestClient, owner_session: str) -> None:  # noqa: F811
    paths = ("list", f"{LID}/picture", f"{LID}/refresh")
    for path in (f"/api/app/widgets/{p}" for p in paths):
        # Off the owner site there is no phone, whatever a session says.
        assert client.post(path, json={}).status_code == 403
        cookie = {"cookie": f"jbrain_session={owner_session}"}
        assert client.post(path, json={}, headers=cookie).status_code == 403
        assert _post(client, path, _site("c" * 64)).status_code == 403
        # A page in the WebView carries the phone's key but announces itself.
        page = {**_site(PHONE), "origin": "https://owner.jbrain.home.arpa"}
        assert _post(client, path, page).status_code == 403
        form = {**_site(PHONE), "content-type": "text/plain"}
        assert client.post(path, content=b"{}", headers=form).status_code == 415


@pytest.mark.usefixtures("library")
def test_the_picker_lists_the_library(client: TestClient) -> None:  # noqa: F811
    resp = _post(client, "/api/app/widgets/list")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "items": [{"id": LID, "title": ITEM.title, "topic": "Space", "has_preview": True}]
    }


def test_a_picture_without_running(client: TestClient, library: FakeLibrary) -> None:  # noqa: F811
    library.repo.items[LID] = replace(ITEM, preview_at=NOW)
    resp = _post(client, f"/api/app/widgets/{LID}/picture")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "id": LID,
        "title": ITEM.title,
        "preview_at": NOW.isoformat(),
        "png": PNG,
        "error": None,
    }
    assert _post(client, "/api/app/widgets/not-an-id/picture").status_code == 404
    other = "6f1c1f9e-0000-4000-8000-0000000000cc"
    assert _post(client, f"/api/app/widgets/{other}/picture").status_code == 404


def test_refresh_runs_it_and_answers_the_new_picture(
    client: TestClient,  # noqa: F811
    library: FakeLibrary,
) -> None:
    resp = _post(client, f"/api/app/widgets/{LID}/refresh")
    assert resp.status_code == 200, resp.text
    assert resp.json()["preview_at"] == NOW.isoformat()
    assert resp.json()["png"] == PNG
    assert resp.json()["error"] is None


def test_a_failed_refresh_keeps_the_old_picture_and_says_why(
    client: TestClient,  # noqa: F811
    library: FakeLibrary,
) -> None:
    cast(Any, client.app).state.widget_runner = "failing"
    body = _post(client, f"/api/app/widgets/{LID}/refresh").json()
    assert body["png"] == PNG
    assert body["error"] == "the code failed: KeyError"


def test_a_refresh_already_running_answers_the_picture_it_has(
    client: TestClient,  # noqa: F811
    library: FakeLibrary,
) -> None:
    library.refuse = WidgetBusy("already running")
    resp = _post(client, f"/api/app/widgets/{LID}/refresh")
    assert resp.status_code == 200, resp.text
    assert resp.json()["png"] == PNG
    assert resp.json()["error"] is None


def test_no_sandbox_answers_the_picture_it_has(client: TestClient, library: FakeLibrary) -> None:  # noqa: F811
    cast(Any, client.app).state.widget_runner = None
    body = _post(client, f"/api/app/widgets/{LID}/refresh").json()
    assert body["png"] == PNG
    assert "sandbox" in body["error"]


def test_refresh_of_no_such_item_is_404(client: TestClient, library: FakeLibrary) -> None:  # noqa: F811
    other = "6f1c1f9e-0000-4000-8000-0000000000cc"
    assert _post(client, f"/api/app/widgets/{other}/refresh").status_code == 404
    cast(Any, client.app).state.widget_runner = None
    assert _post(client, f"/api/app/widgets/{other}/refresh").status_code == 404


def test_no_library_on_this_box_is_503(client: TestClient) -> None:  # noqa: F811
    cast(Any, client.app).state.widget_library = None
    assert _post(client, "/api/app/widgets/list").status_code == 503
