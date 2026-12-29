"""Cast notices end to end against real Postgres (JPANEL_CAST_PLAN.md K1, migration 0250).

The sidecar is an `httpx.MockTransport` holding one TV in each state the gate knows, so what
is pinned is the box's side: each TV's outcome is what the sidecar said at the instant of
casting (`shown`, `woke` for a TV that was off, `skipped` with the gate's words, `failed`),
the record reads back the same through the owner's and the debug token's routes, Take it down
asks only for the casts that are ours, a week-old notice is swept with its frame, and both
tables are the owner's alone (CLAUDE.md #3).
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.cast import service as cast_service
from jbrain.cast import sidecar as cast_sidecar
from jbrain.cast.screens import COULDNT_PLAY
from jbrain.cast.service import CastService
from jbrain.cast.sidecar import Sidecar
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.main import create_app
from tests.conftest import docker_available
from tests.integration.test_rls import OWNER, UNSCOPED, database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

Maker = async_sessionmaker[AsyncSession]
EVERY_SCOPE = SessionContext(
    principal_kind="capability_token",
    domain_scopes=("general", "health", "finance", "location"),
)
IDLE = "00000000-0000-4000-8000-000000000001"
OFF = "00000000-0000-4000-8000-000000000002"
NETFLIX = "00000000-0000-4000-8000-000000000003"
BROKEN = "00000000-0000-4000-8000-000000000004"
GONE = "00000000-0000-4000-8000-000000000005"
NAMES = {IDLE: "Big TV", OFF: "Parents", NETFLIX: "Twins room", BROKEN: "Den"}


class Secrets:
    def read(self, name: str) -> bytes | None:
        return b"cast-tok" if name == "cast" else None


@dataclass
class FakeSidecar:
    """The sidecar's routes, one TV per gate state."""

    casts: list[dict[str, Any]] = field(default_factory=list)
    stops: list[tuple[str, str]] = field(default_factory=list)
    volumes: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    controls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    #: tv -> (on_screen, state) to report instead: by default each TV shows its last cast.
    screen: dict[str, tuple[str | None, str]] = field(default_factory=dict)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer cast-tok"
        path = request.url.path
        if path == "/tvs":
            tvs = []
            for k, v in NAMES.items():
                last = [c for c in self.casts if c["tv"] == k]
                on, state = self.screen.get(
                    k,
                    (f"cast-{k[-1]}" if last else None, "standby" if k == OFF else "idle"),
                )
                tvs.append(
                    {
                        "id": k,
                        "name": v,
                        "state": state,
                        "on_screen": on,
                        "found_at": 0,
                        "reading": {
                            "volume_level": 0.3,
                            "volume_control": "attenuation",
                            "player_state": "PLAYING",
                            "media_position": 42.5,
                            "media_duration": 600.0,
                            "can_pause": True,
                            "can_seek": True,
                        },
                    }
                )
            return httpx.Response(200, json={"tvs": tvs, "ignored": []})
        tv, leaf = path.removeprefix("/tvs/").split("/")
        if leaf == "play":
            # A clip is its own body, with its length and title in the query (K3).
            assert request.content[4:8] == b"ftyp"
            body = {
                "seconds": int(request.url.params["seconds"]),
                "title": request.url.params["title"],
                "clip": len(request.content),
                "replace": request.url.params.get("replace") == "1",
                "loop": request.url.params.get("loop") == "1",
            }
        else:
            body = json.loads(request.content)
        if leaf == "control":
            self.controls.append((tv, body))
            player = {
                "state": "PAUSED",
                "position": 42.5,
                "duration": 600.0,
                "can_seek": True,
                "live": True,
                "live_start": 0.0,
                "live_end": 60.5,
                "loop": body["op"] == "loop",
                "can_loop": True,
            }
            return httpx.Response(200, json={"id": tv, "done": True, "player": player})
        if leaf == "volume":
            self.volumes.append((tv, body))
            if "level" not in body:
                return httpx.Response(200, json={"id": tv, "set": False, "volume": 0.3})
            return httpx.Response(200, json={"id": tv, "set": True, "volume": body["level"]})
        if leaf == "stop":
            self.stops.append((tv, body["cast_id"]))
            return httpx.Response(200, json={"id": tv, "stopped": tv == IDLE})
        self.casts.append({"tv": tv, **body})
        if tv == NETFLIX:
            return httpx.Response(
                409, json={"error": "not idle", "state": "busy", "why": "Netflix open"}
            )
        if tv == BROKEN:
            return httpx.Response(500, json={"error": "RuntimeError: socket closed"})
        before = ("standby", "standby") if tv == OFF else ("idle", "home screen")
        if body.get("replace"):
            before = ("ours", "replaced what the box had up")
        return httpx.Response(
            202,
            json={
                "id": tv,
                "state_before": before[0],
                "why_before": before[1],
                "seconds": body["seconds"],
                "cast_id": f"cast-{tv[-1]}",
            },
        )


@pytest.fixture
async def maker(database_url: str) -> AsyncIterator[Maker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(sessions, OWNER) as s:
        await s.execute(text("DELETE FROM app.cast_notice"))
        await s.commit()
    yield sessions
    await engine.dispose()


@dataclass
class Box:
    client: TestClient
    owner: dict[str, str]
    dbg: dict[str, str]
    sidecar: FakeSidecar
    maker: Maker
    blob_dir: Path

    def as_owner(self) -> TestClient:
        self.client.cookies.clear()
        self.client.cookies.update(self.owner)
        return self.client


@pytest.fixture
def box(
    database_url: str,  # noqa: F811
    maker: Maker,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Box]:
    repo = SqlAuthRepo(maker)
    owner_key = asyncio.run(service.rotate_owner_key(repo))
    debug_key, _ = asyncio.run(service.mint_capability(repo, "claude", ttl_hours=1))
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=database_url,
            debug_access_enabled=True,
            blob_dir=str(tmp_path),
        )
    )
    fake = FakeSidecar()
    monkeypatch.setattr(cast_sidecar, "_transport", httpx.MockTransport(fake))
    with TestClient(app) as client:
        client.post("/api/auth/session", json={"owner_key": owner_key, "device_label": "t"})
        owner = dict(client.cookies)
        app.state.cast_notices = CastService(
            maker,
            app.state.blob_store,
            Sidecar(Secrets(), "http://cast.test"),  # type: ignore[arg-type]
        )
        client.cookies.clear()
        yield Box(
            client=client,
            owner=owner,
            dbg={"Authorization": f"Bearer {debug_key}"},
            sidecar=fake,
            maker=maker,
            blob_dir=tmp_path,
        )


def _png_b64(w: int = 640, h: int = 480) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 200)).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _by_tv(notice: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["tv_id"]: t for t in notice["tvs"]}


def test_each_tv_takes_the_notice_as_the_sidecar_found_it(box: Box) -> None:
    resp = box.as_owner().post(
        "/api/cast/send",
        json={
            "tv_ids": [IDLE, OFF, NETFLIX, BROKEN, GONE, IDLE],
            "title": "Dinner is ready",
            "body": "Come down now",
            "seconds": 45,
        },
    )
    assert resp.status_code == 200, resp.text
    notice = resp.json()
    assert notice["sender"] == "owner"
    tvs = _by_tv(notice)
    assert tvs[IDLE] == {"tv_id": IDLE, "name": "Big TV", "outcome": "shown", "why": "home screen"}
    assert tvs[OFF]["outcome"] == "woke" and tvs[OFF]["why"] == "was off"
    assert tvs[NETFLIX]["outcome"] == "skipped" and tvs[NETFLIX]["why"] == "Netflix open"
    # The exception's own text stays in the box's log, never in what the owner reads.
    assert tvs[BROKEN]["outcome"] == "failed" and tvs[BROKEN]["why"] == COULDNT_PLAY
    assert tvs[GONE] == {
        "tv_id": GONE,
        "name": "TV",
        "outcome": "skipped",
        "why": "not on the network",
    }
    # One cast per TV the sidecar knows, the duplicate folded; every one the same PNG frame.
    assert sorted(c["tv"] for c in box.sidecar.casts) == sorted([IDLE, OFF, NETFLIX, BROKEN])
    frames = {c["image_b64"] for c in box.sidecar.casts}
    assert len(frames) == 1
    png = base64.b64decode(frames.pop())
    assert Image.open(io.BytesIO(png)).size == (1920, 1080)
    assert {c["seconds"] for c in box.sidecar.casts} == {45}
    assert {c["title"] for c in box.sidecar.casts} == {"Dinner is ready"}

    # The record reads back the same, and the frame is the one the TVs fetched.
    again = box.as_owner().get(f"/api/cast/{notice['id']}").json()
    assert _by_tv(again) == tvs
    frame = box.as_owner().get(f"/api/cast/{notice['id']}/frame")
    assert frame.status_code == 200
    assert frame.content == png
    assert "immutable" in frame.headers["cache-control"]
    sent = box.as_owner().get("/api/cast/sent").json()
    assert [n["id"] for n in sent["notices"]] == [notice["id"]]
    assert sent["kept_s"] == 7 * 24 * 3600
    # Sent asks for the whole kept week at once; past that it is a refusal, not a slow read.
    assert box.as_owner().get("/api/cast/sent?limit=500").status_code == 200
    assert box.as_owner().get("/api/cast/sent?limit=501").status_code == 422


def test_take_it_down_asks_only_for_the_casts_that_are_ours(box: Box) -> None:
    notice = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE, OFF, NETFLIX], "title": "Bed time"})
        .json()
    )
    out = box.as_owner().post(f"/api/cast/{notice['id']}/stop").json()
    # The skipped TV was never ours; the sidecar says the woken one was taken over since.
    assert out["stopped"] == {IDLE: True, OFF: False}
    assert sorted(box.sidecar.stops) == sorted([(IDLE, "cast-1"), (OFF, "cast-2")])
    assert box.as_owner().get(f"/api/cast/{notice['id']}").json()["stopped_at"] is not None


def test_a_picture_is_drawn_and_a_bad_one_is_refused_before_anything_is_cast(box: Box) -> None:
    ok = box.as_owner().post(
        "/api/cast/send",
        json={
            "tv_ids": [IDLE],
            "title": "Look",
            "body": "the new puppy",
            "picture_b64": _png_b64(),
        },
    )
    assert ok.status_code == 200, ok.text
    box.sidecar.casts.clear()
    bad = box.as_owner().post(
        "/api/cast/send",
        json={"tv_ids": [IDLE], "title": "Look", "picture_b64": base64.b64encode(b"no").decode()},
    )
    assert bad.status_code == 415
    assert bad.json()["detail"]["reason"] == "bad_picture"
    garbled = box.as_owner().post(
        "/api/cast/send", json={"tv_ids": [IDLE], "title": "Look", "picture_b64": "%%%"}
    )
    assert garbled.status_code == 422
    assert box.sidecar.casts == []


def test_a_frame_the_phone_drew_is_cast_as_drawn(box: Box) -> None:
    buf = io.BytesIO()
    Image.new("RGB", (1920, 1080), (200, 40, 40)).save(buf, format="JPEG")
    resp = box.as_owner().post(
        "/api/cast/send",
        json={
            "tv_ids": [IDLE],
            "title": "Look at this",
            "frame_b64": base64.b64encode(buf.getvalue()).decode(),
        },
    )
    assert resp.status_code == 200, resp.text
    sent = base64.b64decode(box.sidecar.casts[0]["image_b64"])
    assert sent.startswith(b"\xff\xd8\xff")
    shown = Image.open(io.BytesIO(sent)).convert("RGB")
    assert shown.size == (1920, 1080) and shown.getpixel((960, 540))[0] > 150  # type: ignore[index]
    frame = box.as_owner().get(f"/api/cast/{resp.json()['id']}/frame")
    assert frame.headers["content-type"] == "image/jpeg"
    bad = box.as_owner().post(
        "/api/cast/send", json={"tv_ids": [IDLE], "title": "x", "frame_b64": "%%%"}
    )
    assert bad.status_code == 422
    assert bad.json()["detail"]["field"] == "frame_b64"


@pytest.mark.parametrize(
    ("body", "status", "reason"),
    [
        ({"title": "   "}, 422, "bad_field"),
        ({"title": "é" * 61}, 422, "too_long"),
        ({"title": "ok", "body": "x" * 601}, 422, "too_long"),
    ],
)
def test_a_bad_notice_is_refused_at_the_door(
    box: Box, body: dict[str, Any], status: int, reason: str
) -> None:
    resp = box.as_owner().post("/api/cast/send", json={"tv_ids": [IDLE], **body})
    assert resp.status_code == status
    assert resp.json()["detail"]["reason"] == reason
    assert box.sidecar.casts == []


def test_preview_draws_the_frame_and_casts_nothing(box: Box) -> None:
    resp = box.as_owner().post("/api/cast/preview", json={"title": "Dinner", "body": "now"})
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(resp.content)).size == (1920, 1080)
    assert box.sidecar.casts == []


def test_the_tvs_come_live_from_the_sidecar(box: Box) -> None:
    tvs = box.as_owner().get("/api/cast/tvs").json()["tvs"]
    assert {t["id"] for t in tvs} == set(NAMES)


def test_an_unknown_notice_is_not_found(box: Box) -> None:
    owner = box.as_owner()
    assert owner.get("/api/cast/not-a-uuid").status_code == 404
    missing = "00000000-0000-4000-8000-0000000000ff"
    assert owner.get(f"/api/cast/{missing}").status_code == 404
    assert owner.get(f"/api/cast/{missing}/frame").status_code == 404
    assert owner.post(f"/api/cast/{missing}/stop").status_code == 404


def test_the_routes_are_the_owners(box: Box) -> None:
    box.client.cookies.clear()
    assert box.client.get("/api/cast/sent").status_code == 401
    assert box.client.get("/api/cast/now").status_code == 401
    assert (
        box.client.post("/api/cast/send", json={"tv_ids": [IDLE], "title": "x"}).status_code == 401
    )
    chat = "00000000-0000-4000-8000-0000000000aa"
    assert box.client.get(f"/api/cast/chat/{chat}").status_code == 401
    assert box.client.put(f"/api/cast/chat/{chat}/all", json={"on": True}).status_code == 401
    assert box.client.put(f"/api/cast/chat/{chat}/tv/{IDLE}", json={"on": True}).status_code == 401


def test_a_debug_token_casts_as_jbrain_test_and_reads_the_record(box: Box) -> None:
    box.client.cookies.clear()
    resp = box.client.post(
        "/api/debug/cast/send", headers=box.dbg, json={"tv_ids": [IDLE], "title": "Test"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["sender"] == "debug"
    sent = box.client.get("/api/debug/cast/sent", headers=box.dbg).json()
    assert [n["sender"] for n in sent["notices"]] == ["debug"]


def test_a_week_old_notice_is_swept_with_its_frame(box: Box) -> None:
    old = box.as_owner().post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Old"}).json()
    sha = _owner_scalar(box.maker, "SELECT frame_sha256 FROM app.cast_notice")
    assert list(box.blob_dir.rglob(sha))
    _owner_exec(
        box.maker,
        "UPDATE app.cast_notice SET created_at = now() - interval '8 days'",
    )
    sent = box.as_owner().get("/api/cast/sent").json()
    assert sent["notices"] == []
    assert box.as_owner().get(f"/api/cast/{old['id']}").status_code == 404
    assert _owner_scalar(box.maker, "SELECT count(*) FROM app.cast_notice_tv") == 0
    assert not list(box.blob_dir.rglob(sha))


def _owner_exec(maker: Maker, sql: str) -> None:
    async def run() -> None:
        async with scoped_session(maker, OWNER) as s:
            await s.execute(text(sql))
            await s.commit()

    asyncio.run(run())


def _owner_scalar(maker: Maker, sql: str) -> Any:
    async def run() -> Any:
        async with scoped_session(maker, OWNER) as s:
            return (await s.execute(text(sql))).scalar_one()

    return asyncio.run(run())


# ---- RLS: both tables are the owner's alone --------------------------------------------------


async def _seed(maker: Maker) -> str:
    async with scoped_session(maker, OWNER) as s:
        nid = (
            await s.execute(
                text(
                    "INSERT INTO app.cast_notice (sender, title, body, frame_sha256, seconds)"
                    " VALUES ('owner', 't', '', :sha, 30) RETURNING id"
                ),
                {"sha": "a" * 64},
            )
        ).scalar_one()
        await s.execute(
            text(
                "INSERT INTO app.cast_notice_tv (notice_id, tv_id, tv_name, outcome, why)"
                " VALUES (:n, :tv, 'Big TV', 'shown', '')"
            ),
            {"n": nid, "tv": IDLE},
        )
        await s.commit()
    return str(nid)


@pytest.mark.parametrize("ctx", [UNSCOPED, EVERY_SCOPE], ids=["unscoped", "every-scope"])
async def test_no_one_but_the_owner_reads_or_writes_a_notice(
    maker: Maker, ctx: SessionContext
) -> None:
    nid = await _seed(maker)
    async with scoped_session(maker, ctx) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.cast_notice"))).scalar_one() == 0
        assert (await s.execute(text("SELECT count(*) FROM app.cast_notice_tv"))).scalar_one() == 0
        # Deletes nothing: the owner's count below is still 1.
        await s.execute(text("DELETE FROM app.cast_notice"))
        await s.commit()
    for sql, params in (
        (
            "INSERT INTO app.cast_notice (sender, title, body, frame_sha256, seconds)"
            " VALUES ('owner', 'x', '', :sha, 30)",
            {"sha": "b" * 64},
        ),
        (
            "INSERT INTO app.cast_notice_tv (notice_id, tv_id, tv_name, outcome, why)"
            " VALUES (CAST(:n AS uuid), 'x', 'x', 'shown', '')",
            {"n": nid},
        ),
    ):
        async with scoped_session(maker, ctx) as s:
            with pytest.raises((DBAPIError, ProgrammingError)):
                await s.execute(text(sql), params)
    async with scoped_session(maker, OWNER) as s:
        assert (await s.execute(text("SELECT count(*) FROM app.cast_notice"))).scalar_one() == 1
        assert (await s.execute(text("SELECT count(*) FROM app.cast_notice_tv"))).scalar_one() == 1


def test_jervs_cast_waits_on_the_owners_card_and_this_chat_frees_that_tv(box: Box) -> None:
    """agent/casttools.py end to end: the card is staged under the real CHECK, enacting it
    casts the frame it shows, and "This chat" frees that one TV in that chat."""
    from jbrain.agent.casttools import build_cast_handlers
    from jbrain.agent.loop import ToolContext
    from jbrain.agent.proposals import ProposalRepo
    from jbrain.settings_store import SqlSettingsStore

    state = box.client.app.state  # type: ignore[attr-defined]

    chat = str(uuid.uuid4())

    async def owner_with_a_chat() -> str:
        async with scoped_session(box.maker, SessionContext(principal_kind="owner")) as s:
            got = await s.execute(
                text("SELECT id FROM app.principals WHERE kind = 'owner' AND revoked_at IS NULL")
            )
            pid = str(got.scalar_one())
        owner = SessionContext(principal_id=pid, principal_kind="owner")
        async with scoped_session(box.maker, owner) as s:
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes)"
                    " VALUES (:id, :pid, 'jerv', '{}')"
                ),
                {"id": chat, "pid": pid},
            )
            await s.commit()
        return pid

    async def meta() -> str:
        return "Jerv · via jbrain · 13:05"

    def call(args: dict[str, Any]) -> Any:
        async def go() -> Any:
            return await tool(args, ctx)

        return asyncio.run(go())

    pid = asyncio.run(owner_with_a_chat())
    tool = build_cast_handlers(
        state.cast_notices,
        maker=box.maker,
        blobs=state.blob_store,
        images=state.agent_image_repo,
        attachments=state.turn_attachments,
        # On the test's own NullPool maker: the app's pooled engine belongs to the client's
        # loop, and these run under asyncio.run (test_images_render_pg says the same).
        granted=SqlSettingsStore(box.maker).cast_granted,
        meta=meta,
        proposals=ProposalRepo(box.maker),
    )["cast_to_tv"]
    ctx = ToolContext(
        session=SessionContext(principal_id=pid, principal_kind="owner"),
        scopes=(),
        agent_session_id=chat,
    )

    out = call({"tv": "parents TV", "title": "Dinner is ready"})
    card = out.proposal  # type: ignore[attr-defined]
    assert card is not None and card.kind == "cast" and box.sidecar.casts == []
    owner = box.as_owner()
    tree = owner.get(f"/api/proposals/{card.proposal_id}").json()
    (leaf,) = [n for n in tree["nodes"] if n["type"] == "leaf"]
    assert leaf["preview"]["tv_id"] == OFF and leaf["preview"]["woke"] is True

    resp = owner.post(
        f"/api/proposals/{card.proposal_id}/nodes/{leaf['id']}/decision",
        json={"decision": "approve"},
    )
    assert resp.status_code == 204, resp.text
    enacted = owner.post(f"/api/proposals/{card.proposal_id}/enact").json()
    assert enacted["enacted"] == [leaf["id"]], enacted
    (cast,) = box.sidecar.casts
    assert cast["tv"] == OFF and cast["title"] == "Dinner is ready"
    # A settled card grants nothing.
    late = owner.post("/api/cast/grant", json={"proposal_id": card.proposal_id})
    assert late.status_code == 409

    # "This chat" on a waiting card for Big TV: the next cast there goes straight out.
    out = call({"tv": "Big TV", "title": "Lunch"})
    second = out.proposal  # type: ignore[attr-defined]
    resp = owner.post("/api/cast/grant", json={"proposal_id": second.proposal_id})
    assert resp.status_code == 204, resp.text
    out = call({"tv": "Big TV", "title": "Lunch"})
    assert out.proposal is None and "showing on Big TV" in out  # type: ignore[attr-defined]
    assert [c["tv"] for c in box.sidecar.casts] == [OFF, IDLE]
    # Parents was cast through a card, never granted: it still asks.
    out = call({"tv": "Parents", "title": "Again"})
    assert out.proposal is not None  # type: ignore[attr-defined]


def test_a_clip_plays_to_its_end_and_is_kept_with_its_poster(box: Box) -> None:
    """K3: a clip with sound runs past a still's five minutes (migration 0331), each TV is sent
    the MP4 itself, and the record keeps the poster as its frame."""
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64
    poster = base64.b64decode(_png_b64())
    view = asyncio.run(
        box.client.app.state.cast_notices.play(  # type: ignore[attr-defined]
            sender="jerv",
            title="Song",
            poster=poster,
            clip=mp4,
            clip_seconds=1000.2,
            tv_ids=[IDLE, NETFLIX],
        )
    )
    assert view.seconds == 1011
    outcomes = {t.tv_id: t.outcome for t in view.tvs}
    assert outcomes == {IDLE: "shown", NETFLIX: "skipped"}
    assert {c["tv"]: c["seconds"] for c in box.sidecar.casts} == {IDLE: 1011, NETFLIX: 1011}
    assert {c["clip"] for c in box.sidecar.casts} == {len(mp4)}
    frame = box.as_owner().get(f"/api/cast/{view.id}/frame")
    assert frame.status_code == 200
    assert Image.open(io.BytesIO(frame.content)).size == (1920, 1080)


def test_an_update_asks_the_sidecar_to_replace_and_reads_as_shown(box: Box) -> None:
    """An update rides both routes as `replace`; a TV that had the box's own notice up reads
    "shown, updated in place", not the sidecar's "ours"."""
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64
    still = asyncio.run(
        svc.send(
            sender="jerv",
            tv_ids=[IDLE],
            title="Next",
            body="",
            picture=None,
            seconds=30,
            meta="Jerv",
            replace=True,
        )
    )
    clip = asyncio.run(
        svc.play(
            sender="jerv",
            title="Song",
            poster=base64.b64decode(_png_b64()),
            clip=mp4,
            clip_seconds=20,
            tv_ids=[IDLE],
            replace=True,
        )
    )
    plain = asyncio.run(
        svc.send(
            sender="jerv", tv_ids=[IDLE], title="Hi", body="", picture=None, seconds=30, meta="J"
        )
    )
    assert [c["replace"] for c in box.sidecar.casts] == [True, True, False]
    for view in (still, clip):
        (tv,) = view.tvs
        assert (tv.outcome, tv.why) == ("shown", "updated in place")
    assert plain.tvs[0].why == "home screen"


def test_a_clip_cast_to_loop_asks_for_the_loops_ceiling(box: Box) -> None:
    """A video on a loop plays until it is stopped, so its record and the sidecar's timer run
    to the loop's ceiling, not the clip's length (box, 2026-12-29)."""
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    mp4 = b"\x00\x00\x00\x18ftypisom" + b"\x00" * 64
    poster = base64.b64decode(_png_b64())
    for loop in (True, False):
        asyncio.run(
            svc.play(
                sender="jerv",
                title="Song",
                poster=poster,
                clip=mp4,
                clip_seconds=20,
                tv_ids=[IDLE],
                loop=loop,
            )
        )
    looped, once = box.sidecar.casts[-2:]
    assert looped["loop"] is True and looped["seconds"] == cast_service.LOOP_SECONDS_MAX
    assert once["loop"] is False and once["seconds"] < 60


def test_taking_it_down_from_one_tv_leaves_the_rest_and_the_notice_open(box: Box) -> None:
    """Jerv's stop by TV quits that TV alone; the notice is only closed once it is quit on all."""
    notice = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE, OFF], "title": "Bed time"})
        .json()
    )
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    out = asyncio.run(svc.stop(notice["id"], tv_ids=[IDLE]))
    assert out == {IDLE: True} and box.sidecar.stops == [(IDLE, "cast-1")]
    view = asyncio.run(svc.get(notice["id"]))
    assert view is not None and view.stopped_at is None


def test_a_youtube_video_is_sent_by_id_and_kept_for_hours(box: Box) -> None:
    """A YouTube cast goes to each TV's own YouTube app as its id alone; it may stay up for a
    launch's hours (migration 0341), and the record keeps the poster as its frame."""
    view = asyncio.run(
        box.client.app.state.cast_notices.youtube(  # type: ignore[attr-defined]
            sender="jerv",
            title="Starship Flight 16",
            poster=base64.b64decode(_png_b64()),
            video_id="Xq3sZr7Kp0w",
            seconds=12 * 3600,
            tv_ids=[OFF, NETFLIX],
        )
    )
    assert view.seconds == 43200
    assert {t.tv_id: t.outcome for t in view.tvs} == {OFF: "woke", NETFLIX: "skipped"}
    assert {c["tv"]: (c["video_id"], c["seconds"]) for c in box.sidecar.casts} == {
        OFF: ("Xq3sZr7Kp0w", 43200),
        NETFLIX: ("Xq3sZr7Kp0w", 43200),
    }
    # Played once unless asked: the sidecar is only told to loop when it should.
    assert all("loop" not in c for c in box.sidecar.casts)
    frame = box.as_owner().get(f"/api/cast/{view.id}/frame")
    assert frame.status_code == 200


def test_a_youtube_video_asked_to_loop_tells_each_tv_to_loop(box: Box) -> None:
    asyncio.run(
        box.client.app.state.cast_notices.youtube(  # type: ignore[attr-defined]
            sender="jerv",
            title="Excavator song",
            poster=base64.b64decode(_png_b64()),
            video_id="Xq3sZr7Kp0w",
            seconds=12 * 3600,
            tv_ids=[OFF],
            loop=True,
        )
    )
    (sent,) = box.sidecar.casts
    assert sent["video_id"] == "Xq3sZr7Kp0w" and sent["loop"] is True


def test_a_camera_goes_live_by_its_stream_name_and_more_time_takes_its_place(box: Box) -> None:
    """A camera's live picture (LAN_CAMERAS_PLAN.md W3d): each TV is sent the camera's stream
    name alone, the record keeps a plain card when there is no still, only the TVs that took it
    are listed live, +5 min recasts over its own casts and closes the old record, and Stop ends
    it."""
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    view = asyncio.run(
        svc.live(
            sender="owner",
            camera_id="a1b2c3d4e5f6",
            camera_name="Porch",
            poster=None,
            seconds=99999,
            tv_ids=[IDLE, OFF, NETFLIX],
            meta="Dad",
        )
    )
    assert view.title == "Porch · live" and view.seconds == 7200
    assert {t.tv_id: t.outcome for t in view.tvs} == {
        IDLE: "shown",
        OFF: "woke",
        NETFLIX: "skipped",
    }
    assert {c["tv"]: (c["src"], c["seconds"]) for c in box.sidecar.casts} == {
        IDLE: ("cam_a1b2c3d4e5f6", 7200),
        OFF: ("cam_a1b2c3d4e5f6", 7200),
        NETFLIX: ("cam_a1b2c3d4e5f6", 7200),
    }
    assert "replace" not in box.sidecar.casts[0]
    frame = box.as_owner().get(f"/api/cast/{view.id}/frame")
    assert frame.status_code == 200
    (up,) = svc.live_now()
    assert up.notice_id == view.id and up.casts == {IDLE: "cast-1", OFF: "cast-2"}

    box.sidecar.casts.clear()
    more = asyncio.run(
        svc.live(
            sender="owner",
            camera_id="a1b2c3d4e5f6",
            camera_name="Porch",
            poster=frame.content,
            seconds=300,
            tv_ids=[IDLE, OFF],
            replace=view.id,
        )
    )
    assert {c["tv"]: c["replace"] for c in box.sidecar.casts} == {
        IDLE: "cast-1",
        OFF: "cast-2",
    }
    assert [u.notice_id for u in svc.live_now()] == [more.id]
    old = asyncio.run(svc.get(view.id))
    assert old is not None and old.stopped_at is not None

    asyncio.run(svc.stop(more.id))
    assert svc.live_now() == []
    assert sorted(box.sidecar.stops) == sorted([(IDLE, "cast-1"), (OFF, "cast-2")])


def test_more_time_on_a_live_cast_that_is_gone_is_refused(box: Box) -> None:
    from jbrain.cast.service import CastRefused

    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    with pytest.raises(CastRefused) as err:
        asyncio.run(
            svc.live(
                sender="owner",
                camera_id="a1b2c3d4e5f6",
                camera_name="Porch",
                poster=None,
                seconds=60,
                tv_ids=[IDLE],
                replace=str(uuid.uuid4()),
            )
        )
    assert err.value.reason == "not_live" and box.sidecar.casts == []


def test_a_live_cast_that_no_tv_took_is_not_listed_live(box: Box) -> None:
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    view = asyncio.run(
        svc.live(
            sender="owner",
            camera_id="a1b2c3d4e5f6",
            camera_name="Porch",
            poster=None,
            seconds=60,
            tv_ids=[NETFLIX, BROKEN],
        )
    )
    assert {t.outcome for t in view.tvs} == {"skipped", "failed"}
    assert svc.live_now() == []


def test_a_tv_that_moves_off_a_live_camera_leaves_only_that_tv(box: Box) -> None:
    """jerv updating one TV of a camera live on two leaves the other live and listed, and its
    record open; a still put up in its place on the last TV ends it."""
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    first = asyncio.run(
        svc.live(
            sender="owner",
            camera_id="a1b2c3d4e5f6",
            camera_name="Porch",
            poster=None,
            seconds=300,
            tv_ids=[IDLE, OFF],
        )
    )
    asyncio.run(
        svc.live(
            sender="jerv",
            camera_id="b1",
            camera_name="Garage",
            poster=None,
            seconds=300,
            tv_ids=[IDLE],
            replace=first.id,
        )
    )
    by_notice = {u.notice_id: set(u.casts) for u in svc.live_now()}
    assert by_notice[first.id] == {OFF}
    old = asyncio.run(svc.get(first.id))
    assert old is not None and old.stopped_at is None

    asyncio.run(
        svc.send(
            sender="jerv",
            tv_ids=[OFF],
            title="Dinner",
            body="",
            picture=None,
            seconds=30,
            meta="J",
            replace=True,
        )
    )
    assert first.id not in {u.notice_id for u in svc.live_now()}


def test_now_lists_each_tv_showing_a_cast_and_stop_by_tv_takes_it_off(box: Box) -> None:
    """The floating cast button's read (docs/mocks/cast-float/): one row per TV that took a
    cast still within its time, the newest on each TV, and a Stop by TV drops that row alone."""
    first = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE, OFF, NETFLIX], "title": "Bed time"})
        .json()
    )
    later = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Teeth", "seconds": 60})
        .json()
    )
    now = box.as_owner().get("/api/cast/now").json()["casts"]
    # The skipped TV never showed it; the newer notice replaced the older on the Big TV.
    assert [(c["tv_id"], c["notice_id"], c["title"]) for c in now] == [
        (IDLE, later["id"], "Teeth"),
        (OFF, first["id"], "Bed time"),
    ]
    assert now[0]["tv_name"] == "Big TV" and now[0]["sender"] == "owner"
    assert now[0]["kind"] == "cast"
    ends = datetime.fromisoformat(now[0]["until"]) - datetime.fromisoformat(now[0]["started_at"])
    assert ends.total_seconds() == 60

    out = box.as_owner().post(f"/api/cast/{first['id']}/stop", json={"tv_ids": [OFF]})
    assert out.status_code == 200 and box.sidecar.stops == [(OFF, "cast-2")]
    assert box.as_owner().get(f"/api/cast/{first['id']}").json()["stopped_at"] is None
    now = box.as_owner().get("/api/cast/now").json()["casts"]
    assert [c["tv_id"] for c in now] == [IDLE]

    box.as_owner().post(f"/api/cast/{later['id']}/stop")
    assert box.as_owner().get("/api/cast/now").json()["casts"] == []


def test_now_drops_a_cast_whose_time_is_up(box: Box) -> None:
    notice = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Bed time", "seconds": 30})
        .json()
    )
    _owner_exec(
        box.maker,
        "UPDATE app.cast_notice SET created_at = now() - interval '31 seconds'"
        f" WHERE id = '{notice['id']}'",
    )
    assert box.as_owner().get("/api/cast/now").json()["casts"] == []


def test_a_bad_stop_body_is_refused(box: Box) -> None:
    notice = box.as_owner().post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Bed"}).json()
    resp = box.as_owner().post(f"/api/cast/{notice['id']}/stop", json={"tv_ids": []})
    assert resp.status_code == 422
    assert box.sidecar.stops == []


def test_now_reads_a_live_camera_as_live(box: Box) -> None:
    svc = box.client.app.state.cast_notices  # type: ignore[attr-defined]
    view = asyncio.run(
        svc.live(
            sender="owner",
            camera_id="a1b2c3d4e5f6",
            camera_name="Porch",
            poster=None,
            seconds=600,
            tv_ids=[IDLE],
            meta="Dad",
        )
    )
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert (row["notice_id"], row["kind"], row["title"]) == (view.id, "live", "Porch · live")


def test_stopping_every_tv_one_by_one_closes_the_notice(box: Box) -> None:
    """The floating button always stops by TV; off every TV it reached, the notice is closed
    in the record too, so Sent stops offering Take it down and a restart can't bring it back."""
    notice = (
        box.as_owner()
        .post("/api/cast/send", json={"tv_ids": [IDLE, OFF, NETFLIX], "title": "Bed time"})
        .json()
    )
    box.as_owner().post(f"/api/cast/{notice['id']}/stop", json={"tv_ids": [IDLE]})
    assert box.as_owner().get(f"/api/cast/{notice['id']}").json()["stopped_at"] is None
    box.as_owner().post(f"/api/cast/{notice['id']}/stop", json={"tv_ids": [OFF]})
    assert box.as_owner().get(f"/api/cast/{notice['id']}").json()["stopped_at"] is not None
    box.client.app.state.cast_notices._ended.clear()  # type: ignore[attr-defined]
    assert box.as_owner().get("/api/cast/now").json()["casts"] == []


def test_the_doors_own_cast_is_recorded_and_every_live_cast_is_camera_activity(box: Box) -> None:
    """W3e: the door's switch casts as 'motion' (the column takes it now), and every live cast
    writes a 'cast' row in that camera's Activity naming the TVs and how long, and the ones
    that didn't take it."""
    from jbrain.cameras.activity import CameraActivityRepo

    activity = CameraActivityRepo(box.maker)
    svc = CastService(
        box.maker,
        box.client.app.state.blob_store,  # type: ignore[attr-defined]
        Sidecar(Secrets(), "http://cast.test"),  # type: ignore[arg-type]
        activity=activity,
    )
    camera = "d00rcast0001"
    view = asyncio.run(
        svc.live(
            sender="motion",
            camera_id=camera,
            camera_name="Porch",
            poster=None,
            seconds=180,
            tv_ids=[IDLE, NETFLIX],
        )
    )
    assert view.sender == "motion"
    assert {t.tv_id: t.outcome for t in view.tvs} == {IDLE: "shown", NETFLIX: "skipped"}
    (row,) = asyncio.run(activity.list(OWNER, camera_id=camera))
    assert (row.kind, row.actor, row.action, row.ok) == ("cast", "motion", "live", True)
    assert row.detail.startswith("On ") and "for 3:00" in row.detail
    assert "; " in row.detail  # the busy TV is named as skipped


def test_now_ends_a_cast_the_remote_took_off_and_never_revives_it(
    box: Box, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The floating button hides a row once `ended_at` is set: the sidecar no longer reads
    our cast on that TV, here because somebody turned it off."""
    box.as_owner().post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Bed time"})
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert (row["on_screen"], row["ended_at"], row["ended_why"]) == ("yes", None, None)

    box.sidecar.screen[IDLE] = (None, "standby")
    # One reading gone is not enough: an ad break or a reconnect reads so for a moment.
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert (row["on_screen"], row["ended_at"]) == ("yes", None)
    monkeypatch.setattr(cast_service, "END_AFTER", timedelta(0))
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert row["on_screen"] == "no" and row["ended_why"] == "turned off or closed"
    ended = row["ended_at"]
    assert ended is not None

    # A reading that flickers back must not bring the row back.
    del box.sidecar.screen[IDLE]
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert (row["on_screen"], row["ended_at"]) == ("no", ended)


def test_now_reads_a_tv_it_cannot_see_as_unknown_not_ended(box: Box) -> None:
    box.as_owner().post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Bed time"})
    box.sidecar.screen[IDLE] = ("unknown", "unknown")
    (row,) = box.as_owner().get("/api/cast/now").json()["casts"]
    assert (row["on_screen"], row["ended_at"]) == ("unknown", None)


def test_a_tvs_volume_moves_only_while_the_notice_is_on_it(box: Box) -> None:
    """The cast button's slider and Jerv's `volume`: the TV's level is read with what is up,
    set through the sidecar under that TV's own cast id, and never for a notice taken down."""
    owner = box.as_owner()
    notice = owner.post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Fire"}).json()
    (row,) = owner.get("/api/cast/now").json()["casts"]
    assert (row["volume"], row["volume_fixed"]) == (30, False)
    path = f"/api/cast/{notice['id']}/volume"
    out = owner.post(path, json={"tv_id": IDLE, "level": 15}).json()
    assert out == {"id": notice["id"], "tv_id": IDLE, "set": True, "volume": 15, "why": ""}
    assert box.sidecar.volumes == [(IDLE, {"cast_id": "cast-1", "level": 0.15})]
    read = owner.post(path, json={"tv_id": IDLE}).json()
    assert read["volume"] == 30 and read["set"] is False
    assert owner.post(path, json={"tv_id": IDLE, "level": 101}).status_code == 422
    assert owner.post(path, json={"tv_id": IDLE, "level": True}).status_code == 422
    assert owner.post(path, json={"tv_id": OFF, "level": 10}).status_code == 404
    other = "/api/cast/00000000-0000-4000-8000-0000000000ff/volume"
    assert owner.post(other, json={"tv_id": IDLE, "level": 10}).status_code == 404
    owner.post(f"/api/cast/{notice['id']}/stop")
    gone = owner.post(path, json={"tv_id": IDLE, "level": 90}).json()
    assert (gone["set"], gone["why"]) == (False, "not_ours")
    assert len(box.sidecar.volumes) == 2
    box.client.cookies.clear()
    assert box.client.post(path, json={"tv_id": IDLE, "level": 10}).status_code == 401


def test_the_remote_works_the_player_of_a_tv_the_notice_is_on(box: Box) -> None:
    owner = box.as_owner()
    notice = owner.post("/api/cast/send", json={"tv_ids": [IDLE], "title": "Fire"}).json()
    (row,) = owner.get("/api/cast/now").json()["casts"]
    assert (row["player_state"], row["position"], row["duration"]) == ("PLAYING", 42.5, 600.0)
    assert row["can_seek"] is True and row["muted"] is False
    path = f"/api/cast/{notice['id']}/control"
    out = owner.post(path, json={"tv_id": IDLE, "op": "pause"}).json()
    assert out["done"] is True and out["player"]["player_state"] == "PAUSED"
    assert (out["player"]["live"], out["player"]["live_end"]) == (True, 60.5)
    assert row["live"] is False and row["live_start"] is None
    assert row["loop"] is False and out["player"]["loop"] is False
    owner.post(path, json={"tv_id": IDLE, "op": "jump", "seconds": -30})
    looped = owner.post(path, json={"tv_id": IDLE, "op": "loop"}).json()
    assert looped["done"] is True and looped["player"]["loop"] is True
    assert looped["player"]["can_loop"] is True and row["can_loop"] is False
    assert box.sidecar.controls == [
        (IDLE, {"cast_id": "cast-1", "op": "pause"}),
        (IDLE, {"cast_id": "cast-1", "op": "jump", "seconds": -30.0}),
        (IDLE, {"cast_id": "cast-1", "op": "loop"}),
    ]
    for bad in (
        {"tv_id": IDLE, "op": "eject"},
        {"tv_id": IDLE, "op": "seek"},
        {"tv_id": IDLE, "op": "seek", "seconds": 10**6},
        {"tv_id": IDLE, "op": "seek", "seconds": True},
        {"tv_id": IDLE, "op": "seek", "seconds": -5},
    ):
        assert owner.post(path, json=bad).status_code == 422
    assert owner.post(path, json={"tv_id": OFF, "op": "play"}).status_code == 404
    owner.post(f"/api/cast/{notice['id']}/stop")
    gone = owner.post(path, json={"tv_id": IDLE, "op": "play"}).json()
    assert (gone["done"], gone["why"]) == (False, "not_ours")
    assert len(box.sidecar.controls) == 3
