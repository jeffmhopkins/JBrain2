"""The `news_briefing` tool (jbrain.agent.news_briefing): the briefing engine on its own door,
with its save path, framing and phases moved out of deep_research. All deps faked."""

from __future__ import annotations

from typing import Any

import pytest

from jbrain.agent import news_briefing
from jbrain.agent.contracts import ToolProgressEvent
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.news_briefing import (
    NEWS_BRIEFING_TOOL,
    NewsBriefingRef,
    NewsBriefingService,
    finalize_sources,
)
from jbrain.agent.research_presets import date_variables, render_preset
from jbrain.db.session import SessionContext
from tests.unit.test_daily_briefing import _FakeFeeds, _FakeRouter, _feed_item, _full_report

CTX = ToolContext(session=SessionContext(principal_kind="owner"), scopes=())
_FEEDS = {"space": [_feed_item("https://nasa.gov/a", body="X" * 500)]}


def _service(
    responses: list[str] | None = None, *, feeds: dict | None = None, maker: Any = None
) -> NewsBriefingService:
    return NewsBriefingService(
        router=_FakeRouter(responses or [_full_report()]),  # type: ignore[arg-type]
        maker=maker,
        feeds=_FakeFeeds(_FEEDS if feeds is None else feeds),  # type: ignore[arg-type]
    )


@pytest.fixture
def saved(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    calls: list[dict] = []

    async def fake_persist(maker: object, **kw: object) -> None:
        calls.append(kw)

    async def no_tz(self: NewsBriefingService, ctx: ToolContext) -> None:
        return None

    monkeypatch.setattr(news_briefing, "persist_report", fake_persist)
    monkeypatch.setattr(NewsBriefingService, "owner_tz", no_tz)
    return calls


async def test_brief_writes_and_saves_under_its_own_tool(saved: list[dict]) -> None:
    events: list[object] = []
    ctx = ToolContext(
        session=SessionContext(principal_kind="owner"), scopes=(), emit_event=events.append
    )
    out = await _service(maker=object()).brief(ctx, {})
    assert isinstance(out, ToolOutput)
    assert "## Space Industry" in out and "## Sources" in out
    assert out.view is not None and out.view.view == "deep_research_report"
    assert out.view.data["web_sources"] == [
        {"url": "https://nasa.gov/a", "title": "Feed https://nasa.gov/a"}
    ]
    assert len(saved) == 1
    row = saved[0]
    assert row["tool"] == NEWS_BRIEFING_TOOL
    assert row["retention_days"] == 7
    assert row["question"].startswith("Daily news briefing for ")
    phases = [e for e in events if isinstance(e, ToolProgressEvent)]
    assert phases and all(e.phases == ["Gather", "Read", "Write"] for e in phases)


async def test_a_briefing_needs_no_sub_agent_tree(saved: list[dict]) -> None:
    # A headless task runs without the fan-out opt-in, so the tool must not refuse there.
    assert CTX.tree is None
    out = await _service().brief(CTX, {})
    assert not str(out).startswith("Refused")


@pytest.mark.parametrize("preset", ["candidate_profile", "nope", 3])
async def test_only_a_briefing_preset_runs(saved: list[dict], preset: object) -> None:
    out = await _service().brief(CTX, {"preset": preset})
    assert str(out).startswith("Refused: unknown briefing") and "daily_news" in str(out)
    assert saved == []


async def test_variables_must_be_an_object(saved: list[dict]) -> None:
    out = await _service().brief(CTX, {"variables": ["x"]})
    assert str(out).startswith("Refused: `variables` must be an object")


async def test_an_empty_gather_is_refused_not_saved(saved: list[dict]) -> None:
    out = await _service(feeds={}).brief(CTX, {})
    assert str(out).startswith("Refused") and "no usable articles" in str(out)
    assert saved == []


async def test_a_failed_writer_is_refused_not_saved(saved: list[dict]) -> None:
    svc = NewsBriefingService(
        router=_FakeRouter(["", ""], stop_reason="max_tokens", reasoning="t" * 3000),  # type: ignore[arg-type]
        feeds=_FakeFeeds(_FEEDS),  # type: ignore[arg-type]
        maker=object(),  # type: ignore[arg-type]
    )
    out = await svc.brief(CTX, {})
    assert "writer failed to produce" in str(out)
    assert saved == []


async def test_a_marker_past_the_registry_is_dropped(saved: list[dict]) -> None:
    out = await _service([_full_report() + "\n\nAnd more [^9]."]).brief(CTX, {})
    assert "[^9]" not in str(out)


async def test_a_failed_save_is_swallowed_unless_required(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(maker: object, **kw: object) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(news_briefing, "persist_report", boom)
    rp = render_preset("daily_news", {"today": "Thu", "now": "Thu 6am"})
    svc = _service(maker=object())
    out = await svc.run(CTX, rp, tool=NEWS_BRIEFING_TOOL)
    assert "## Sources" in str(out)
    with pytest.raises(RuntimeError):
        await _service(maker=object()).run(CTX, rp, tool=NEWS_BRIEFING_TOOL, require_persist=True)


async def test_no_db_skips_the_save_and_the_zone_read() -> None:
    svc = _service()
    assert await svc.owner_tz(CTX) is None
    out = await svc.brief(CTX, {})
    assert "## Sources" in str(out)


async def test_a_zone_read_failure_falls_back_to_utc() -> None:
    # A maker that cannot open a session: the settings read raises, the briefing still runs.
    assert await _service(maker=object()).owner_tz(CTX) is None


async def test_deep_research_daily_news_delegates_and_keeps_its_row(saved: list[dict]) -> None:
    from jbrain.agent.deep_research import DeepResearchService

    rp = render_preset("daily_news", {"today": "Thu", "now": "Thu 6am"})
    svc = DeepResearchService(
        router=_FakeRouter([_full_report()]),  # type: ignore[arg-type]
        spawn=object(),  # type: ignore[arg-type]
        maker=object(),  # type: ignore[arg-type]
        feeds=_FakeFeeds(_FEEDS),  # type: ignore[arg-type]
    )
    out = await svc._run_briefing(CTX, rp)
    assert isinstance(out, ToolOutput) and out.view is not None
    assert str(out).startswith(f"DEEP RESEARCH REPORT — {rp.question}\n")
    assert "\n(complexity: deep; 1 sub-agent finding(s); gap round skipped" in str(out)
    assert [r["tool"] for r in saved] == ["deep_research"]
    row = saved[0]
    assert (row["complexity"], row["rounds"], row["sub_agents"]) == ("deep", 1, 1)
    assert (row["analyzed"], row["revised"], row["truncated"]) == (False, False, False)
    assert (row["source_mode"], row["retention_days"]) == ("web", 7)
    assert [s["read"] for s in row["sources"]] == [True]
    data = out.view.data
    assert (data["sub_agents"], data["rounds"]) == (1, 1)
    assert data["children"][0]["persona"] == "research_fetch"


async def test_an_unbound_ref_refuses() -> None:
    assert (await NewsBriefingRef()({}, CTX)).startswith("Refused")


def test_date_variables_carry_today_and_now() -> None:
    v = date_variables("America/New_York")
    assert set(v) == {"today", "now"}
    assert v["today"].split(",")[0] == v["now"].split(",")[0]  # the same weekday


def test_finalize_sources_is_shared_with_deep_research() -> None:
    from jbrain.agent import deep_research

    assert deep_research._finalize_sources is finalize_sources
