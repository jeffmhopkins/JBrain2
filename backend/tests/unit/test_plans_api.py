"""The Plan API is owner-only (JERV_PLANNING_TOOL_PLAN.md). The router carries
`Depends(owner_only)`, which rejects an unauthenticated / non-owner caller BEFORE any
handler or DB access — so these guard checks need no database. The owner happy-path (a
real approve/edit round-trip) is covered by the RLS integration test."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jbrain.api.plans import _cancel_live_turn
from jbrain.config import Settings
from jbrain.main import create_app
from tests.unit.fakes import FakeAuthRepo


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = Settings(
        secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none"
    )
    app = create_app(settings)
    with TestClient(app) as test_client:
        app.state.auth_repo = FakeAuthRepo()
        yield test_client


def test_plan_endpoints_require_an_authenticated_owner(client: TestClient) -> None:
    # Every plan route — read AND the state-changing ones — 401s an unauthenticated
    # caller at the router dependency, before the handler runs. The `approve` gate (the
    # one transition jerv can't make itself) is the security-critical one.
    assert client.get("/api/plans/s-1").status_code == 401
    assert client.get("/api/plans/session/s-1/active").status_code == 401
    assert client.post("/api/plans/s-1/approve").status_code == 401
    assert client.post("/api/plans/s-1/edit", json={"body": "x"}).status_code == 401
    assert client.post("/api/plans/s-1/stop").status_code == 401
    assert client.post("/api/plans/s-1/continue").status_code == 401


class _FakeLive:
    def __init__(self, session_id: str, done: bool = False) -> None:
        self.session_id = session_id
        self.done = done
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


def _req(live_turns: object) -> Any:
    # A stand-in for the FastAPI Request `_cancel_live_turn` reads `.app.state.live_turns` off;
    # typed Any so it satisfies the `Request` parameter without a real app.
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(live_turns=live_turns)))


def test_cancel_live_turn_cancels_only_the_running_turn_for_this_session() -> None:
    # Stop reaches the in-flight continuation for THIS conversation…
    mine = _FakeLive("sess-1")
    other = _FakeLive("sess-2")  # a different chat's turn is untouched
    done = _FakeLive("sess-1", done=True)  # an already-finished turn isn't re-canceled
    _cancel_live_turn(_req({"a": mine, "b": other, "c": done}), "sess-1")
    assert mine.cancelled is True
    assert other.cancelled is False
    assert done.cancelled is False


def test_cancel_live_turn_is_a_no_op_without_a_registry() -> None:
    # Some test apps don't wire live_turns; Stop must not blow up.
    _cancel_live_turn(_req(None), "sess-1")
    _cancel_live_turn(_req({}), "sess-1")


def test_approve_compares_the_write_the_owner_saw() -> None:
    from datetime import UTC, datetime

    from jbrain.api.plans import _same_instant

    stored = datetime(2026, 12, 13, 16, 0, 0, 123456, tzinfo=UTC)
    assert _same_instant(stored, stored.isoformat()) is True
    assert _same_instant(stored, "2026-12-13T16:00:01+00:00") is False
    assert _same_instant(stored, "not a time") is None


def test_a_chain_is_spent_on_hops_tokens_or_time() -> None:
    from datetime import UTC, datetime, timedelta

    from jbrain.models.plan import (
        BACKGROUND_LIMITS,
        FOREGROUND_LIMITS,
        AgentSessionPlan,
        chain_spent,
    )

    now = datetime(2026, 12, 13, tzinfo=UTC)

    def plan(**kw: object) -> AgentSessionPlan:
        base: dict[str, object] = {
            "continuations_used": 0,
            "chain_tokens": 0,
            "chain_started_at": None,
            "background": False,
        }
        return AgentSessionPlan(**{**base, **kw})

    assert not chain_spent(plan(), now)
    assert chain_spent(plan(continuations_used=FOREGROUND_LIMITS.hops), now)
    assert chain_spent(plan(chain_tokens=FOREGROUND_LIMITS.tokens), now)
    old = now - timedelta(seconds=FOREGROUND_LIMITS.seconds)
    assert chain_spent(plan(chain_started_at=old), now)
    # The same spend is within a background plan's larger ceilings.
    assert not chain_spent(
        plan(background=True, chain_tokens=FOREGROUND_LIMITS.tokens, chain_started_at=old), now
    )
    assert chain_spent(plan(background=True, continuations_used=BACKGROUND_LIMITS.hops), now)
