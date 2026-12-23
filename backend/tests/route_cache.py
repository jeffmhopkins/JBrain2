"""Build each FastAPI route once per test process, not once per test.

`create_app` includes well over a hundred routers, and FastAPI re-derives every route's
dependency graph and pydantic models each time: about a second of CPU, which the API tests
paid for every test and which was the largest single cost of the backend suite. All of it is
a pure function of the route's own arguments, except `dependency_overrides_provider` (the app
the route belongs to). So the first app in a process is built for real, and a later one
copies the derived state and rebuilds only the handler, bound to ITS app: overrides and
`app.state` stay per app.

Anything this cannot key exactly (an unhashable argument, an endpoint made inside a function)
is built the ordinary way.
"""

from collections.abc import Hashable
from typing import Any

from fastapi.datastructures import DefaultPlaceholder
from fastapi.routing import APIRoute, request_response

_real_init = APIRoute.__init__
_built: dict[Hashable, dict[str, Any]] = {}


def _key(value: Any) -> Hashable:
    if isinstance(value, DefaultPlaceholder):
        return ("default", _key(value.value))
    if isinstance(value, dict):
        return ("dict", tuple((k, _key(v)) for k, v in value.items()))
    if isinstance(value, list | tuple):
        return (type(value), tuple(_key(v) for v in value))
    if isinstance(value, set | frozenset):
        return ("set", frozenset(value))
    hash(value)
    # The type too: 1 == True, and equal is not the same argument.
    return (type(value), value)


def _copy(value: Any) -> Any:
    """A fresh container, so one app's edit to a route cannot reach another's."""
    return value.copy() if isinstance(value, list | dict | set) else value


def _init(
    self: APIRoute,
    path: str,
    endpoint: Any,
    *,
    dependency_overrides_provider: Any = None,
    **kwargs: Any,
) -> None:
    key: Hashable | None = None
    # A closure is a new endpoint each time it is made: caching it would only leak it.
    if "<locals>" not in getattr(endpoint, "__qualname__", "<locals>"):
        try:
            key = (type(self), path, endpoint, _key(kwargs))
            state = _built.get(key)
        except TypeError:
            key = state = None
        if state is not None:
            self.__dict__.update({k: _copy(v) for k, v in state.items()})
            self.dependency_overrides_provider = dependency_overrides_provider
            self.app = request_response(self.get_route_handler())
            return
    _real_init(
        self,
        path,
        endpoint,
        dependency_overrides_provider=dependency_overrides_provider,
        **kwargs,
    )
    if key is not None:
        _built[key] = {
            k: _copy(v)
            for k, v in self.__dict__.items()
            if k not in ("app", "dependency_overrides_provider")
        }


def install() -> None:
    APIRoute.__init__ = _init  # type: ignore[method-assign]
