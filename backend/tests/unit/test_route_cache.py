"""tests/route_cache.py must change what an app COSTS to build, never what it does."""

from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel

from tests import route_cache

router = APIRouter()


class Item(BaseModel):
    n: int


def who() -> str:
    return "real"


def _gate() -> None:
    return None


@router.post("/item/{key}")
def post_item(key: str, item: Item, name: Annotated[str, Depends(who)]) -> dict[str, object]:
    return {"key": key, "n": item.n, "who": name}


def _app(**kwargs: object) -> FastAPI:
    app = FastAPI()
    app.include_router(router, **kwargs)  # type: ignore[arg-type]
    return app


def _route(app: FastAPI) -> APIRoute:
    (route,) = [r for r in app.routes if isinstance(r, APIRoute)]
    return route


def test_a_second_app_reuses_the_first_ones_models_and_still_validates() -> None:
    first, second = _app(), _app()
    assert _route(first) is not _route(second)
    assert _route(first).dependant is _route(second).dependant
    client = TestClient(second)
    assert client.post("/item/a", json={"n": 2}).json() == {"key": "a", "n": 2, "who": "real"}
    assert client.post("/item/a", json={"n": "x"}).status_code == 422


def test_dependency_overrides_stay_with_their_own_app() -> None:
    first, second = _app(), _app()
    second.dependency_overrides[who] = lambda: "stand-in"
    assert TestClient(first).post("/item/a", json={"n": 1}).json()["who"] == "real"
    assert TestClient(second).post("/item/a", json={"n": 1}).json()["who"] == "stand-in"


def test_a_route_included_differently_is_built_differently() -> None:
    plain, gated = _app(), _app(prefix="/x", dependencies=[Depends(_gate)])
    assert _route(gated).path == "/x/item/{key}"
    assert [d.call for d in _route(gated).dependant.dependencies] == [_gate, who]
    assert [d.call for d in _route(plain).dependant.dependencies] == [who]


def test_equal_but_different_arguments_do_not_share_a_route() -> None:
    assert route_cache._key({"a": 1}) != route_cache._key({"a": True})
    assert route_cache._key([1]) != route_cache._key((1,))


def test_editing_one_apps_route_does_not_reach_the_next_app() -> None:
    _route(_app()).tags.append("mine")
    assert _route(_app()).tags == []


def test_an_endpoint_made_inside_a_function_is_never_kept() -> None:
    before = len(route_cache._built)
    app = FastAPI()

    @app.get("/local")
    def local() -> str:
        return "ok"

    assert TestClient(app).get("/local").json() == "ok"
    assert len(route_cache._built) == before
