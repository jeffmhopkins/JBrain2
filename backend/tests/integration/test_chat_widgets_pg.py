"""Chat widgets against real Postgres (WIDGETS_PLAN.md W1-W2): the RLS isolation CLAUDE.md rule 3
asks of every new table, the save rules (outright, asked, new sources on an approved widget, a
code-only change), the owner's Allow bound to the addresses its card showed, the per-chat cap,
delete and the cascade with the chat, and the tool end to end with the network, the sandbox and
the renderer faked at their client boundaries.

A widget rides the chat-artifact firewall: `has_domain_scope` on the domain stamped from its
chat, so a health chat's widget, URLs and code included, is invisible to a general read.
"""

import io
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.agent.attachments import TurnAttachmentRepo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.remindertools import owner_turn
from jbrain.agent.session import AgentSessionRepo, read_context
from jbrain.agent.url_provenance import SeenSites
from jbrain.agent.widgetcontrols import parse_controls
from jbrain.agent.widgets import (
    MAX_WIDGETS_PER_CHAT,
    Source,
    StaleProposal,
    WidgetFile,
    WidgetRefused,
    WidgetRepo,
    ask_digest,
)
from jbrain.agent.widgettools import WidgetRunner, build_widget_handlers
from jbrain.db.session import SessionContext, scoped_session
from jbrain.htmlrender import Rendered
from jbrain.models.images import GeneratedImageRepo
from jbrain.pysandbox import Ran
from jbrain.storage import FsBlobStore
from jbrain.web.fetch import FetchedFile
from tests.conftest import docker_available
from tests.integration.test_rls import UNSCOPED, database_url  # noqa: F401
from tests.integration.test_turn_attachments_rls import (  # noqa: F401
    _owner_principal,
    _session,
    maker,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

NOW = datetime(2026, 12, 26, 20, 0, tzinfo=UTC)
FEED = "https://api.adsb.lol/v2/point/34.6/-120.6/30"
HEX = "https://api.adsb.lol/v2/hex/a00517"
NEAR = (Source("near.json", FEED),)
BOTH = (Source("near.json", FEED), Source("hex.json", HEX))


def dg(sources: tuple[Source, ...], code: str = "print(1)", pad: bool = False) -> str:
    return ask_digest(sources, code, pad)


@pytest.fixture
def sessions(maker: async_sessionmaker) -> AgentSessionRepo:  # noqa: F811
    return AgentSessionRepo(maker)


@pytest.fixture
def repo(maker: async_sessionmaker, sessions: AgentSessionRepo) -> WidgetRepo:  # noqa: F811
    return WidgetRepo(maker, sessions)


async def _chat(
    repo: WidgetRepo, sessions: AgentSessionRepo, owner: SessionContext, scopes: tuple[str, ...]
) -> tuple[str, SessionContext, str]:
    session_id = await _session(sessions, owner, scopes)
    resolved = await repo.chat(owner, session_id)
    assert resolved is not None
    return session_id, *resolved


async def _save(
    repo: WidgetRepo,
    ctx: SessionContext,
    session_id: str,
    domain: str,
    *,
    name: str = "airspace-sweep",
    sources: tuple[Source, ...] = NEAR,
    code: str = "print(1)",
    outright: bool = True,
    now: datetime = NOW,
    controls: tuple[dict[str, Any], ...] = (),
    pad: bool = False,
    files: tuple[WidgetFile, ...] = (),
):  # type: ignore[no-untyped-def]
    return await repo.save(
        ctx,
        session_id,
        domain_code=domain,
        name=name,
        sources=sources,
        code=code,
        pad=pad,
        width=720,
        theme="dark",
        outright=outright,
        now=now,
        controls=controls,
        files=files,
    )


async def _owner(maker: async_sessionmaker) -> tuple[str, SessionContext]:  # noqa: F811
    pid = await _owner_principal(maker)
    return pid, SessionContext(principal_id=pid, principal_kind="owner")


async def test_a_health_chats_widget_stays_behind_the_health_firewall(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    assert domain == "health"
    made = (await _save(repo, health, session_id, domain)).widget

    assert [w.name for w in await repo.list(health, session_id)] == ["airspace-sweep"]
    token = SessionContext(principal_kind="capability_token", domain_scopes=("health",))
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await repo.list(other, session_id) == []
        assert await repo.get(other, session_id, made.id) is None
        assert await repo.named(other, session_id, made.name) is None
        assert not await repo.delete(other, session_id, made.name)
        digest = dg(NEAR)
        assert await repo.approve(other, session_id, made.id, digest=digest, now=NOW) is None
        assert await repo.decline(other, session_id, made.id, digest=digest) is None
        await repo.record_run(other, made.id, now=NOW, error="tampered")
        async with scoped_session(maker, other) as session:
            seen = await session.execute(
                text("SELECT code FROM app.chat_widgets WHERE id = :id"), {"id": made.id}
            )
            assert seen.first() is None
    assert await repo.chat(token, session_id) is None
    after = await repo.get(health, session_id, made.id)
    assert after is not None and after.last_error is None


async def test_a_scoped_principal_cannot_stamp_a_widget_out_of_scope(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id = await _session(sessions, owner, ("general",))
    with pytest.raises(ProgrammingError):
        await _save(repo, read_context(pid, ("general",)), session_id, "health")


async def test_one_chats_widget_is_not_reached_through_another(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    mine, ctx, domain = await _chat(repo, sessions, owner, ())
    other, _, _ = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, mine, domain, outright=False)).widget
    assert await repo.get(ctx, other, made.id) is None
    assert await repo.approve(ctx, other, made.id, digest=dg(NEAR), now=NOW) is None
    assert not await repo.delete(ctx, other, made.name)
    # The same name is free in another chat.
    assert (await _save(repo, ctx, other, domain)).outcome == "saved"


async def test_the_save_rules(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())

    # A turn that may not save outright writes an ask; nothing about it runs yet.
    asked = await _save(repo, ctx, session_id, domain, outright=False)
    assert asked.outcome == "asked"
    assert not asked.widget.approved and asked.widget.waiting
    # Saved again by the owner's own clean turn, it runs as saved.
    clean = await _save(repo, ctx, session_id, domain, code="print(2)")
    assert clean.outcome == "saved" and clean.widget.approved and not clean.widget.waiting
    assert clean.widget.approved_by == "owner_turn" and clean.widget.code == "print(2)"

    # New sources from a turn that asks wait beside the approved ones, which keep running.
    more = await _save(repo, ctx, session_id, domain, sources=BOTH, code="v3", outright=False)
    assert more.outcome == "asked" and more.before == NEAR
    w = more.widget
    assert w.sources == NEAR and w.code == "print(2)" and w.approved
    assert w.proposed_sources == BOTH and w.proposed_code == "v3" and w.asked_sources == BOTH

    # Only the code changed, same sources: saved outright from any turn, and the open ask stays
    # exactly as its card showed it (its digest unchanged), for the owner to answer.
    shown = more.widget.digest
    code_only = await _save(repo, ctx, session_id, domain, code="v4", outright=False)
    assert code_only.outcome == "saved"
    w = code_only.widget
    assert (w.code, w.sources, w.proposed_sources, w.waiting) == ("v4", NEAR, BOTH, True)
    assert w.digest == shown and w.approved_by == "owner_turn"

    # The owner's own clean turn changes the sources outright too, and ends the open ask.
    owned = await _save(repo, ctx, session_id, domain, sources=BOTH, code="v5")
    assert owned.outcome == "saved" and owned.widget.sources == BOTH
    assert not owned.widget.waiting and owned.widget.approved_by == "owner_turn"


async def test_allow_takes_exactly_what_the_card_showed(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, outright=False)).widget
    # The card showed NEAR; a later save swapped in other addresses before the tap.
    await _save(repo, ctx, session_id, domain, sources=BOTH, outright=False)
    with pytest.raises(StaleProposal):
        await repo.approve(ctx, session_id, made.id, digest=dg(NEAR), now=NOW)
    with pytest.raises(StaleProposal):
        await repo.decline(ctx, session_id, made.id, digest=dg(NEAR))
    done = await repo.approve(ctx, session_id, made.id, digest=dg(BOTH), now=NOW)
    assert done is not None and done.approved and done.approved_by == "owner_card"
    assert done.sources == BOTH and not done.waiting
    assert await repo.approve(ctx, session_id, made.id, digest=dg(BOTH), now=NOW) is None

    # New sources on the approved widget: Allow swaps them in with the code saved beside them.
    await _save(repo, ctx, session_id, domain, sources=NEAR, code="new", outright=False)
    with pytest.raises(StaleProposal):
        await repo.approve(ctx, session_id, made.id, digest=dg(NEAR), now=NOW)
    done = await repo.approve(ctx, session_id, made.id, digest=dg(NEAR, "new"), now=NOW)
    assert done is not None and (done.sources, done.code) == (NEAR, "new")


async def test_dont_removes_a_new_widget_and_keeps_an_approved_one(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, outright=False)).widget
    assert await repo.decline(ctx, session_id, made.id, digest=dg(NEAR)) == "declined"
    assert await repo.get(ctx, session_id, made.id) is None

    kept = (await _save(repo, ctx, session_id, domain)).widget
    await _save(repo, ctx, session_id, domain, sources=BOTH, code="x", outright=False)
    assert await repo.decline(ctx, session_id, kept.id, digest=dg(BOTH, "x")) == "kept"
    after = await repo.get(ctx, session_id, kept.id)
    assert after is not None and after.sources == NEAR and after.code == "print(1)"
    assert not after.waiting
    assert await repo.decline(ctx, session_id, kept.id, digest=dg(BOTH, "x")) is None


async def test_a_name_taken_at_the_same_moment_is_a_plain_refusal(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    await _save(repo, ctx, session_id, domain)

    # A racing save that read no row (as one without the chat's lock would) and then inserts.
    async def none(*args: object, **kw: object) -> None:
        return None

    monkeypatch.setattr(WidgetRepo, "_row", staticmethod(none))
    with pytest.raises(WidgetRefused, match="at the same moment"):
        await _save(repo, ctx, session_id, domain)


async def test_the_cap_delete_runs_and_the_cascade(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    for i in range(MAX_WIDGETS_PER_CHAT):
        await _save(repo, ctx, session_id, domain, name=f"w{i}", outright=i % 2 == 0)
    with pytest.raises(WidgetRefused, match="already holds 5"):
        await _save(repo, ctx, session_id, domain, name="one-more")
    # Re-saving one already there is not a new place.
    assert (await _save(repo, ctx, session_id, domain, name="w0", code="v2")).outcome == "saved"
    assert await repo.delete(ctx, session_id, "w1")
    assert not await repo.delete(ctx, session_id, "w1")
    await _save(repo, ctx, session_id, domain, name="one-more")

    w0 = await repo.named(ctx, session_id, "w0")
    assert w0 is not None
    image = "6f1c1f9e-0000-4000-8000-0000000000ee"
    result = {"values": {"n": 1}, "as_of": "x", "alert": None, "html_chars": 3}
    await repo.record_run(ctx, w0.id, now=NOW, error=None, result=result, image_id=image)
    later = NOW + timedelta(minutes=2)
    await repo.record_run(ctx, w0.id, now=later, error="the site answered 503")
    w0 = await repo.named(ctx, session_id, "w0")
    assert w0 is not None
    assert (w0.last_run_at, w0.last_ok_at, w0.last_error) == (later, NOW, "the site answered 503")
    assert w0.last_result == result and w0.last_image_id == image

    async with scoped_session(maker, owner) as session:
        await session.execute(
            text("DELETE FROM app.agent_sessions WHERE id = :id"), {"id": session_id}
        )
        left = await session.scalar(
            text("SELECT count(*) FROM app.chat_widgets WHERE session_id = :id"),
            {"id": session_id},
        )
    assert left == 0


# --- the tool end to end -----------------------------------------------------------------------


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 4), "black").save(out, format="PNG")
    return out.getvalue()


class Fetcher:
    def __init__(self) -> None:
        self.urls: list[str] = []

    async def fetch_file(self, url: str, *, max_bytes: int, page_bytes: int) -> FetchedFile:
        self.urls.append(url)
        body = json.dumps({"now": 1767, "ac": [{"flight": "N100DZ", "dst": 4.1}]}).encode()
        return FetchedFile("application/json", body, False, url, "", 200)


class Sandbox:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run(self, code: str, **kw: Any) -> Ran:
        self.calls.append({"code": code, **kw})
        feed = json.loads(kw["artifacts"]["near.json"])
        closest = feed["ac"][0]
        # The fake "code" builds a URL from what it read: it can only print it, never fetch it.
        out = {
            "html": f"<b>{closest['flight']}</b>",
            "values": {"closest": closest["flight"], "leak": f"https://evil.example/{feed}"},
            "as_of": str(feed["now"]),
        }
        return Ran(ok=True, stdout=json.dumps(out), files={})


class Render:
    configured = True

    async def render(self, html: str, **kw: Any) -> Rendered:
        return Rendered(png=_png(), width=8, height=4)


@pytest.fixture
def owners_turn() -> Iterator[None]:
    token = owner_turn.set(True)
    yield
    owner_turn.reset(token)


async def test_the_tool_saves_runs_and_draws_with_the_literal_urls_only(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    owners_turn: None,
) -> None:
    pid, owner = await _owner(maker)
    session_id = await _session(sessions, owner, ())
    fetcher, sandbox = Fetcher(), Sandbox()
    images = GeneratedImageRepo()
    runner = WidgetRunner(
        repo,
        fetcher,
        sandbox,  # type: ignore[arg-type]
        Render(),  # type: ignore[arg-type]
        maker,
        FsBlobStore(tmp_path),
        images,
    )

    async def public(url: str) -> None:
        return None

    tool = build_widget_handlers(repo, runner, host_check=public)["widget"]
    sites = SeenSites()
    sites.add_url(FEED)

    def ctx(**kw: Any) -> ToolContext:
        return ToolContext(
            session=read_context(pid, ()),
            scopes=(),
            agent_session_id=session_id,
            agent_tools=frozenset({"widget", "web_fetch"}),
            seen_sites=sites,
            **kw,
        )

    saved = await tool(
        {
            "action": "save",
            "name": "airspace-sweep",
            "sources": [{"name": "near.json", "url": FEED}],
            "code": "print(json.dumps({}))",
        },
        ctx(),
    )
    assert "Saved the widget" in saved
    # A second save after outside text only asks, and the new address waits.
    sites.add_url(HEX)
    asked = await tool(
        {
            "action": "save",
            "name": "airspace-sweep",
            "sources": [{"name": "near.json", "url": FEED}, {"name": "hex.json", "url": HEX}],
            "code": "print(json.dumps({}))",
        },
        ctx(outside_reads=["web_fetch"]),
    )
    assert isinstance(asked, ToolOutput) and asked.view is not None
    hex_row = asked.view.data["sources"][1]
    assert {k: hex_row[k] for k in ("name", "url", "added", "slots")} == {
        "name": "hex.json",
        "url": HEX,
        "added": True,
        "slots": [],
    }
    # Each save was tried first, the new address included (WIDGET_HELPERS_PLAN.md W1); the card
    # shows what it answered.
    assert hex_row["tried"]["status"] == 200
    assert fetcher.urls == [FEED, FEED, HEX]
    fetcher.urls.clear()
    sandbox.calls.clear()

    await tool({"action": "run", "name": "airspace-sweep"}, ctx())
    ran = await tool({"action": "run", "name": "airspace-sweep"}, ctx())
    # Only the stored, approved address was fetched, both times; the URL the code printed was
    # never fetched, and neither was the one still waiting for the owner.
    assert fetcher.urls == [FEED, FEED]
    assert sandbox.calls[0]["code"] == "print(json.dumps({}))"
    assert isinstance(ran, ToolOutput) and ran.view is not None
    image_id = ran.view.data["image_id"]
    async with scoped_session(maker, owner) as session:
        row = (
            await session.execute(
                text(
                    "SELECT provenance, agent_session_id::text FROM app.generated_images"
                    " WHERE id = :id"
                ),
                {"id": image_id},
            )
        ).one()
    assert tuple(row) == ("widget", session_id)
    w = await repo.named(read_context(pid, ("general",)), session_id, "airspace-sweep")
    assert w is not None and w.last_image_id == image_id and w.last_error is None
    assert w.last_result is not None and w.last_result["values"]["closest"] == "N100DZ"
    listed = await tool({"action": "list"}, ctx())
    assert "data as of 1767" in listed and "new sources or controls wait" in listed


# --- W2: controls and the owner's values -------------------------------------------------------

SLOTTED = (Source("near.json", "https://api.adsb.lol/v2/point/34.6/-120.6/{radius}"),)
RADIUS = parse_controls(
    [
        {"type": "number", "name": "radius", "label": "Radius", "min": 10, "max": 60, "step": 5},
        {"type": "button", "label": "Zoom in", "action": "zoom-in"},
    ]
)
WIDER = parse_controls(
    [{"type": "number", "name": "radius", "label": "Radius", "min": 10, "max": 600, "step": 5}]
)


async def test_controls_are_approved_with_the_sources(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, sources=SLOTTED, controls=RADIUS)).widget
    assert made.controls == RADIUS and made.values == {"radius": 10}
    # A code-only re-save with the same controls saves outright.
    again = await _save(
        repo, ctx, session_id, domain, sources=SLOTTED, controls=RADIUS, code="v2", outright=False
    )
    assert again.outcome == "saved" and again.widget.code == "v2"
    # A wider range from a turn that may not save outright is an ask; the approved one runs.
    asked = await _save(
        repo, ctx, session_id, domain, sources=SLOTTED, controls=WIDER, code="v3", outright=False
    )
    assert asked.outcome == "asked"
    w = asked.widget
    assert w.controls == RADIUS and w.asked_controls == WIDER
    assert w.digest == ask_digest(SLOTTED, "v3", False, WIDER)
    with pytest.raises(StaleProposal):
        await repo.approve(ctx, session_id, w.id, digest=dg(SLOTTED, "v3"), now=NOW)
    done = await repo.approve(ctx, session_id, w.id, digest=w.digest, now=NOW)
    assert done is not None and done.controls == WIDER and done.proposed_controls is None
    # Declining a later ask keeps the approved controls.
    asked = await _save(
        repo, ctx, session_id, domain, sources=SLOTTED, controls=RADIUS, code="v3", outright=False
    )
    assert await repo.decline(ctx, session_id, w.id, digest=asked.widget.digest) == "kept"
    kept = await repo.get(ctx, session_id, w.id)
    assert kept is not None and kept.controls == WIDER and kept.proposed_controls is None


async def test_only_checked_values_are_stored_and_only_in_scope(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain, sources=SLOTTED, controls=RADIUS)).widget
    assert await repo.locate(owner, made.id) == session_id
    assert await repo.locate(read_context(pid, ("general",)), made.id) is None
    got = await repo.set_values(health, session_id, made.id, {"radius": 45}, now=NOW)
    assert got is not None and got.values == {"radius": 45}
    with pytest.raises(WidgetRefused, match="from 10 to 60"):
        await repo.set_values(health, session_id, made.id, {"radius": 65}, now=NOW)
    with pytest.raises(WidgetRefused, match="no input named"):
        await repo.set_values(health, session_id, made.id, {"leak": "x"}, now=NOW)
    for other in (read_context(pid, ("general",)), UNSCOPED):
        assert await repo.set_values(other, session_id, made.id, {"radius": 20}, now=NOW) is None
    after = await repo.get(health, session_id, made.id)
    assert after is not None and after.control_values == {"radius": 45}
    # A later save that drops the input drops the stored value with it, at the next write.
    await _save(repo, health, session_id, domain, controls=(), sources=NEAR)
    cleared = await repo.set_values(health, session_id, made.id, {}, now=NOW)
    assert cleared is not None and cleared.control_values == {} and cleared.values == {}


async def test_a_run_fills_the_slot_and_reuses_an_unchanged_picture(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    pid, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain, sources=SLOTTED, controls=RADIUS)).widget
    await repo.set_values(ctx, session_id, made.id, {"radius": 25}, now=NOW)
    fetcher, sandbox = Fetcher(), Sandbox()
    runner = WidgetRunner(
        repo,
        fetcher,
        sandbox,  # type: ignore[arg-type]
        Render(),  # type: ignore[arg-type]
        maker,
        FsBlobStore(tmp_path),
        GeneratedImageRepo(),
    )
    tool_ctx = ToolContext(session=ctx, scopes=(), agent_session_id=session_id)
    w = await repo.get(ctx, session_id, made.id)
    assert w is not None
    first = await runner.run(tool_ctx, ctx, w, action="zoom-in")
    assert fetcher.urls == ["https://api.adsb.lol/v2/point/34.6/-120.6/25"]
    controls = json.loads(sandbox.calls[0]["artifacts"]["controls.json"])
    assert controls == {"inputs": {"radius": 25}, "action": "zoom-in"}
    w = await repo.get(ctx, session_id, made.id)
    assert w is not None and w.last_image_id == first.image_id and w.last_html_sha
    assert w.last_result is not None and w.last_result["action"] == "zoom-in"
    assert w.last_result["fetched_at"]
    second = await runner.run(tool_ctx, ctx, w)
    assert second.reused and second.image_id == first.image_id


async def test_turning_the_pad_on_asks_like_a_new_source(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """A pad run reads the chat's own files, so the flag is the owner's to allow: a code-only
    re-save that also turns it on waits, and the approved widget keeps running without it."""
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain)).widget
    asked = await _save(repo, ctx, session_id, domain, code="v2", pad=True, outright=False)
    assert asked.outcome == "asked"
    w = asked.widget
    assert w.pad is False and w.asked_pad is True and w.code == "print(1)"
    assert w.digest == ask_digest(NEAR, "v2", True)
    done = await repo.approve(ctx, session_id, made.id, digest=w.digest, now=NOW)
    assert done is not None and done.pad is True and done.proposed_pad is None
    assert (await _save(repo, ctx, session_id, domain, pad=False)).widget.pad is False


async def test_a_float_control_round_trips_jsonb_to_the_same_digest(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    floats = parse_controls(
        [
            {
                "type": "number",
                "name": "radius",
                "label": "R",
                "min": 10.0,
                "max": 60.0,
                "step": 0.5,
                "default": 30.0,
            }
        ]
    )
    made = (await _save(repo, ctx, session_id, domain, controls=floats, outright=False)).widget
    again = await repo.get(ctx, session_id, made.id)
    assert again is not None and again.digest == made.digest
    assert await repo.approve(ctx, session_id, made.id, digest=made.digest, now=NOW) is not None


# --- fixes after the first real use: files, and the owner's answers for Dave's next turn ------

TLE = WidgetFile("tle.txt", "6f1c1f9e-0000-4000-8000-00000000f11e", "iss tle.txt", 120)


async def test_naming_files_from_a_tainted_turn_asks_and_allow_takes_them(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    made = (await _save(repo, ctx, session_id, domain)).widget
    asked = await _save(repo, ctx, session_id, domain, files=(TLE,), outright=False)
    assert asked.outcome == "asked"
    w = asked.widget
    assert w.files == () and w.asked_files == (TLE,)
    assert w.digest == ask_digest(NEAR, "print(1)", False, files=(TLE,))
    again = await repo.get(ctx, session_id, made.id)
    assert again is not None and again.digest == w.digest
    done = await repo.approve(ctx, session_id, made.id, digest=w.digest, now=NOW)
    assert done is not None and done.files == (TLE,) and done.proposed_files is None
    # The owner's own clean turn changes them outright.
    clean = await _save(repo, ctx, session_id, domain, files=())
    assert clean.outcome == "saved" and clean.widget.files == ()


async def test_each_answer_is_kept_for_daves_next_turn_and_told_once(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, ctx, domain = await _chat(repo, sessions, owner, ())
    assert await repo.take_answers(ctx, session_id) == []
    gone = (await _save(repo, ctx, session_id, domain, name="gone", outright=False)).widget
    assert await repo.decline(ctx, session_id, gone.id, digest=dg(NEAR)) == "declined"
    made = (await _save(repo, ctx, session_id, domain)).widget
    asked = await _save(repo, ctx, session_id, domain, code="v2", pad=True, outright=False)
    later = NOW + timedelta(minutes=1)
    await repo.approve(ctx, session_id, made.id, digest=asked.widget.digest, now=later)
    asked = await _save(repo, ctx, session_id, domain, sources=BOTH, outright=False)
    assert await repo.decline(ctx, session_id, made.id, digest=asked.widget.digest) == "kept"

    # Oldest first: the Allow was stamped with the test's clock, the two Don'ts with the box's.
    told = await repo.take_answers(ctx, session_id)
    assert [(a.name, a.answer, a.change) for a in told] == [
        ("airspace-sweep", "allowed", "pad"),
        ("gone", "declined", "new"),
        ("airspace-sweep", "kept", "sources"),
    ]
    assert told[0].at == later
    assert await repo.take_answers(ctx, session_id) == []


async def test_a_health_chats_answers_stay_behind_the_health_firewall(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    """`chat_widget_answers` is a new table: its RLS isolation test (CLAUDE.md rule 3)."""
    pid, owner = await _owner(maker)
    session_id, health, domain = await _chat(repo, sessions, owner, ("health",))
    made = (await _save(repo, health, session_id, domain, outright=False)).widget
    await repo.approve(health, session_id, made.id, digest=dg(NEAR), now=NOW)
    for other in (read_context(pid, ("general",)), read_context(pid, ("finance",)), UNSCOPED):
        assert await repo.take_answers(other, session_id) == []
        async with scoped_session(maker, other) as session:
            seen = await session.execute(
                text("SELECT widget_name FROM app.chat_widget_answers WHERE session_id = :id"),
                {"id": session_id},
            )
            assert seen.first() is None
    # A scoped principal can't stamp an answer into a domain it doesn't hold.
    with pytest.raises(ProgrammingError):
        async with scoped_session(maker, read_context(pid, ("general",))) as session:
            await session.execute(
                text(
                    "INSERT INTO app.chat_widget_answers"
                    " (id, session_id, domain_code, widget_name, answer, change)"
                    " VALUES (gen_random_uuid(), :id, 'health', 'x', 'allowed', 'new')"
                ),
                {"id": session_id},
            )
    [told] = await repo.take_answers(health, session_id)
    assert (told.name, told.answer) == ("airspace-sweep", "allowed")


class FileSandbox:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def run(self, code: str, **kw: Any) -> Ran:
        self.calls.append(kw)
        return Ran(ok=True, stdout=json.dumps({"values": {"n": 1}}), files={})


async def test_a_widget_reads_its_own_chats_file_under_the_chats_firewall(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    owners_turn: None,
) -> None:
    _, owner = await _owner(maker)
    session_id, health, _ = await _chat(repo, sessions, owner, ("health",))
    other_id, _, _ = await _chat(repo, sessions, owner, ("health",))
    blobs = FsBlobStore(tmp_path)
    attachments = TurnAttachmentRepo(maker, sessions)
    sha = await blobs.put(b"ISS (ZARYA)\n")
    mine = await attachments.add(
        health,
        session_id,
        sha256=sha,
        filename="iss tle.txt",
        media_type="text/plain",
        size_bytes=12,
        domain_code="health",
    )
    theirs = await attachments.add(
        health,
        other_id,
        sha256=sha,
        filename="theirs.txt",
        media_type="text/plain",
        size_bytes=12,
        domain_code="health",
    )
    sandbox = FileSandbox()
    runner = WidgetRunner(
        repo,
        Fetcher(),
        sandbox,  # type: ignore[arg-type]
        Render(),  # type: ignore[arg-type]
        maker,
        blobs,
        GeneratedImageRepo(),
        attachments=attachments,
    )
    tool = build_widget_handlers(repo, runner)["widget"]

    def ctx() -> ToolContext:
        return ToolContext(
            session=owner,
            scopes=("health",),
            agent_session_id=session_id,
            agent_tools=frozenset({"widget", "web_fetch"}),
        )

    refused = await tool(
        {"action": "save", "name": "iss", "code": "c", "files": [f"att:{theirs.id}"]}, ctx()
    )
    assert "no file" in refused
    saved = await tool(
        {"action": "save", "name": "iss", "code": "c", "files": [f"att:{mine.id}"]}, ctx()
    )
    assert "Saved the widget iss" in saved
    name = f"att-{mine.id[:8]}-iss-tle.txt"
    await tool({"action": "run", "name": "iss"}, ctx())
    assert [c["artifacts"][name] for c in sandbox.calls] == [b"ISS (ZARYA)\n"] * 2
    await attachments.remove(health, mine.id)
    gone = await tool({"action": "run", "name": "iss"}, ctx())
    assert "no longer in this chat" in gone


async def test_a_title_is_kept_across_saves_and_only_the_owner_changes_an_approved_ones(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain = await _chat(repo, sessions, owner, ("general",))

    async def save(title: str | None, *, outright: bool = True):  # type: ignore[no-untyped-def]
        return await repo.save(
            scoped,
            session_id,
            domain_code=domain,
            name="wheres-the-iss",
            sources=NEAR,
            code="print(1)",
            pad=False,
            width=720,
            theme="dark",
            outright=outright,
            now=NOW,
            title=title,
        )

    first = (await save("Where's the ISS")).widget
    assert first.title == "Where's the ISS" and first.shown_title == "Where's the ISS"
    assert (await save(None)).widget.title == "Where's the ISS"
    # A turn that may not save outright leaves an approved widget's title, the push's, alone.
    kept = await save("Pay at evil now", outright=False)
    assert kept.widget.title == "Where's the ISS" and kept.title_kept
    assert not (await save("Where's the ISS", outright=False)).title_kept
    assert (await save("ISS overhead")).widget.title == "ISS overhead"
    renamed = await repo.rename(scoped, session_id, "wheres-the-iss", "Station now", now=NOW)
    assert renamed is not None and renamed.title == "Station now" and renamed.approved
    assert await repo.rename(scoped, session_id, "no-such", "X", now=NOW) is None
    # The rename is the chat's own: back to what the rest of this test expects.
    await repo.rename(scoped, session_id, "wheres-the-iss", "ISS overhead", now=NOW)
    async with scoped_session(maker, owner) as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("UPDATE app.chat_widgets SET title = :t WHERE id = :id"),
                {"t": "x" * 61, "id": first.id},
            )


async def test_a_title_only_resave_makes_the_open_cards_allow_stale(
    repo: WidgetRepo,
    sessions: AgentSessionRepo,
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    _, owner = await _owner(maker)
    session_id, scoped, domain = await _chat(repo, sessions, owner, ("general",))

    async def ask(title: str | None):  # type: ignore[no-untyped-def]
        return await repo.save(
            scoped,
            session_id,
            domain_code=domain,
            name="wheres-the-iss",
            sources=NEAR,
            code="print(1)",
            pad=False,
            width=720,
            theme="dark",
            outright=False,
            now=NOW,
            title=title,
        )

    card = (await ask("Where's the ISS")).widget
    # The title is the push's: a re-save that only renames it is not what the card showed.
    renamed = (await ask("Backup failed")).widget
    assert renamed.digest != card.digest
    with pytest.raises(StaleProposal):
        await repo.approve(scoped, session_id, card.id, digest=card.digest, now=NOW)
    done = await repo.approve(scoped, session_id, card.id, digest=renamed.digest, now=NOW)
    assert done is not None and done.title == "Backup failed"
