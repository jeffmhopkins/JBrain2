"""A chat's music renders beside the turn (agent/musicrenders.py): the registry records a
render's steps and end, fails in the tool's words, stops on request and keeps a finish that won,
notifies the owner of jerv's own track only, refuses a full queue and forgets an old render; the
tools return as the render starts with a card naming the row it will be, follow it, stop it, and
keep another chat's render out of reach; the card's routes report and stop one."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException

from jbrain.agent import musicmaketools
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers, render_failure
from jbrain.agent.musicrenders import STOPPED, ChatMusicRenders, MusicQueueFull
from jbrain.api import music_render
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import OnProgress
from jbrain.image_gen.render import NoRoomError
from jbrain.models.music import GeneratedMusic
from tests.unit.test_musicmaketools import _row

CHAT = uuid.UUID("11111111-0000-4000-8000-000000000001")
OTHER = uuid.UUID("22222222-0000-4000-8000-000000000002")
OWNER = SessionContext(principal_id="owner", principal_kind="owner")


class _Bus:
    def __init__(self) -> None:
        self.notes: list[Any] = []

    def publish(self, note: Any) -> None:
        self.notes.append(note)


def _renders(**kw: Any) -> ChatMusicRenders:
    return ChatMusicRenders(failure=render_failure, **kw)


async def _made(on_progress: OnProgress) -> GeneratedMusic:
    on_progress(3, 8, None)
    return _row()


# --- The registry ------------------------------------------------------------------------


async def test_a_render_records_its_steps_and_its_track_and_notifies() -> None:
    bus = _Bus()
    renders = _renders(notify=cast(Any, bus))
    key = uuid.uuid4()
    started = renders.start(OWNER, _made, chat=CHAT, row_id=key, title="Quiet Orbit")
    assert started.state == "rendering" and renders.get(key) is started
    assert await renders.wait(key, 5)
    assert (started.state, started.done, started.total) == ("done", 3, 8)
    assert started.row is not None
    (note,) = bus.notes
    assert (note.kind, note.title, note.ref) == (
        "music_ready",
        "Track ready: Quiet Orbit",
        str(CHAT),
    )


async def test_a_builders_track_notifies_no_one_and_a_failure_is_the_tools_words() -> None:
    bus = _Bus()
    renders = _renders(notify=cast(Any, bus))

    async def no_room(_p: OnProgress) -> GeneratedMusic:
        raise NoRoomError("Not enough memory beside the language model.")

    key = uuid.uuid4()
    renders.start(OWNER, no_room, chat=CHAT, row_id=key, notify=False)
    await renders.wait(key, 5)
    found = renders.get(key)
    assert found is not None and found.state == "failed"
    assert found.error.startswith("Not enough memory") and "nothing was unloaded" in found.error
    assert bus.notes == []


async def test_a_crash_reads_as_failed_never_running() -> None:
    renders = _renders()

    async def crash(_p: OnProgress) -> GeneratedMusic:
        raise RuntimeError("bug")

    key = uuid.uuid4()
    renders.start(OWNER, crash, chat=CHAT, row_id=key)
    await renders.wait(key, 5)
    found = renders.get(key)
    assert found is not None and found.state == "failed" and found.error


async def test_stop_cancels_a_running_render_and_says_nothing() -> None:
    bus = _Bus()
    renders = _renders(notify=cast(Any, bus))
    gate = asyncio.Event()

    async def slow(_p: OnProgress) -> GeneratedMusic:
        await gate.wait()
        return _row()

    key = uuid.uuid4()
    renders.start(OWNER, slow, chat=CHAT, row_id=key)
    await asyncio.sleep(0)
    assert await renders.stop(key) is True
    found = renders.get(key)
    assert found is not None and (found.state, found.error) == ("stopped", STOPPED)
    assert bus.notes == []
    # Ended already: a second stop finds nothing to do.
    assert await renders.stop(key) is False
    assert await renders.stop(uuid.uuid4()) is False
    assert await renders.wait(uuid.uuid4(), 0) is True


async def test_stop_keeps_a_track_that_finished_first() -> None:
    renders = _renders()
    key = uuid.uuid4()
    renders.start(OWNER, _made, chat=CHAT, row_id=key)
    await renders.wait(key, 5)
    assert await renders.stop(key) is False
    found = renders.get(key)
    assert found is not None and found.state == "done"


async def test_a_full_queue_is_refused_and_an_old_render_forgotten() -> None:
    now = [0.0]
    renders = _renders(max_active=1, keep_s=10, clock=lambda: now[0])
    gate = asyncio.Event()

    async def slow(_p: OnProgress) -> GeneratedMusic:
        await gate.wait()
        return _row()

    first = uuid.uuid4()
    renders.start(OWNER, slow, chat=CHAT, row_id=first)
    with pytest.raises(MusicQueueFull):
        renders.start(OWNER, slow, chat=CHAT, row_id=uuid.uuid4())
    gate.set()
    await renders.wait(first, 5)
    assert renders.find(str(first)[:8]) is not None
    now[0] = 11.0
    assert renders.get(first) is None
    await renders.close()


async def test_find_says_when_a_prefix_is_ambiguous() -> None:
    renders = _renders()
    a = uuid.UUID("abcdef01-0000-4000-8000-000000000001")
    b = uuid.UUID("abcdef01-0000-4000-8000-000000000002")
    renders.start(OWNER, _made, chat=CHAT, row_id=a)
    renders.start(OWNER, _made, chat=CHAT, row_id=b)
    assert renders.find("abcdef01") == "2 music renders start abcdef01; give more of the id."
    assert renders.find("abcdef01-0000-4000-8000-000000000002") is renders.get(b)
    await renders.close()


# --- The tools ---------------------------------------------------------------------------


class _Render:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.gate: asyncio.Event | None = None

    async def usable_music_models(self) -> list[str]:
        return []

    async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
        self.calls.append(kw)
        if kw["on_progress"] is not None:
            kw["on_progress"](40, 100, None)
        if self.gate is not None:
            await self.gate.wait()
        return _row(id=kw.get("row_id") or uuid.uuid4(), agent_session_id=CHAT)


class _NoBlobs:
    async def get(self, sha256: str) -> bytes:
        raise FileNotFoundError(sha256)


@dataclass
class _Ctx:
    session: SessionContext = field(default_factory=lambda: OWNER)
    emit_progress: Any = None
    agent_session_id: str | None = str(CHAT)
    depth: int = 0
    tree: Any = None
    helper: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return cast(ToolContext, _Ctx(**kw))


class _Session:
    """A session answering the parent lookup: OTHER is a builder session of CHAT."""

    async def scalar(self, _stmt: Any) -> uuid.UUID | None:
        return CHAT


@pytest.fixture
def scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake(_maker: Any, _ctx: Any) -> AsyncIterator[_Session]:
        yield _Session()

    monkeypatch.setattr(musicmaketools, "scoped_session", fake)


class _Repo:
    def __init__(self) -> None:
        self.rows: dict[str, GeneratedMusic] = {}

    async def get(self, _s: Any, music_id: str) -> GeneratedMusic | None:
        return self.rows.get(music_id)

    async def get_by_prefix(self, _s: Any, prefix: str) -> GeneratedMusic | None:
        hits = [r for k, r in self.rows.items() if k.startswith(prefix)]
        return hits[0] if len(hits) == 1 else None

    async def find_by_title(self, _s: Any, _title: str) -> list[GeneratedMusic]:
        return []


def _tools(render: _Render, renders: ChatMusicRenders, repo: _Repo | None = None) -> Any:
    return build_music_make_handlers(
        cast(Any, render),
        cast(Any, _NoBlobs()),
        cast(Any, repo or _Repo()),
        cast(Any, object()),
        renders=renders,
    )


async def test_generate_music_returns_as_the_render_starts_with_its_card(scoped: None) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient, calm", "seconds": 60}, _ctx())
    assert isinstance(out, ToolOutput) and out.result_brief == "rendering"
    assert "music_status" in out and "stop_music" in out and "notified" in out
    assert out.view is not None and out.view.data["status"] == "rendering"
    key = uuid.UUID(out.view.data["music_id"])
    await asyncio.sleep(0)
    # The row is made under the id the card already names.
    assert render.calls[0]["row_id"] == key and render.calls[0]["in_library"] is False
    status = await tools["music_status"]({"music_id": str(key)[:8]}, _ctx())
    assert "still rendering (40% done)" in status
    # A track still rendering can't be used yet, and the tool says to wait, not that it's missing.
    early = await tools["track_levels"]({"music_id": str(key)}, _ctx())
    assert "still rendering" in early
    render.gate.set()
    await renders.wait(key, 5)
    made = await tools["music_status"]({"music_id": str(key)}, _ctx())
    assert isinstance(made, ToolOutput) and "Track made and shown" in made and made.view is None
    await renders.close()


async def test_stop_music_ends_a_render_and_leaves_a_finished_one(scoped: None) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    key = out.view.data["music_id"]
    await asyncio.sleep(0)
    stopped = await tools["stop_music"]({"music_id": key}, _ctx())
    assert isinstance(stopped, ToolOutput) and stopped.result_brief == "stopped"
    status = await tools["music_status"]({"music_id": key}, _ctx())
    assert "was stopped before it finished" in status
    again = await tools["stop_music"]({"music_id": key}, _ctx())
    assert again == f"Track {key} is not rendering ({STOPPED}): nothing to stop."
    render.gate = None
    done = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    done_key = done.view.data["music_id"]
    await renders.wait(uuid.UUID(done_key), 5)
    kept = await tools["stop_music"]({"music_id": done_key}, _ctx())
    assert "had already finished" in kept
    await renders.close()


async def test_another_chats_render_is_out_of_reach_but_jerv_sees_its_builders(
    scoped: None,
) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    builder = _ctx(agent_session_id=str(OTHER), depth=1)
    out = await tools["generate_music"]({"prompt": "ambient"}, builder)
    key = out.view.data["music_id"]
    assert "notified" not in out
    # jerv's own turn: the builder's session is a child of its chat (the fake session says so).
    assert "still rendering" in await tools["music_status"]({"music_id": key}, _ctx())
    jervs = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    miss = "No music render with that id is in this chat."
    jkey = jervs.view.data["music_id"]
    assert await tools["stop_music"]({"music_id": jkey}, builder) == miss
    assert await tools["music_status"]({"music_id": "abc"}, _ctx()) == (
        "music_id must be a music_id from this chat, or its first 8+ characters."
    )
    assert await tools["music_status"]({"music_id": key}, _ctx(agent_session_id=None)) == (
        "Music renders are made in a chat; this turn has none."
    )
    await renders.close()


async def test_a_forgotten_render_answers_from_its_row_or_says_it_was_lost(
    scoped: None,
) -> None:
    repo = _Repo()
    stored = _row(id=uuid.uuid4(), agent_session_id=CHAT)
    repo.rows[str(stored.id)] = stored
    tools = _tools(_Render(), _renders(), repo)
    made = await tools["music_status"]({"music_id": str(stored.id)}, _ctx())
    assert isinstance(made, ToolOutput) and "Track made and shown" in made
    lost = await tools["music_status"]({"music_id": str(uuid.uuid4())}, _ctx())
    assert "lost" in lost


async def test_without_a_chat_the_render_still_waits_inside_the_call() -> None:
    render, renders = _Render(), _renders()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx(agent_session_id=None))
    assert isinstance(out, ToolOutput) and "Track made and shown" in out
    assert renders.find("0") is None


# --- The card's routes -------------------------------------------------------------------


def _request(renders: ChatMusicRenders | None, repo: _Repo) -> Any:
    return SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                music_renders=renders, generated_music_repo=repo, session_maker=object()
            )
        )
    )


@pytest.fixture
def route_scoped(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def fake(_maker: Any, _ctx: Any) -> AsyncIterator[object]:
        yield object()

    monkeypatch.setattr(music_render, "scoped_session", fake)
    monkeypatch.setattr(music_render, "ctx_for", lambda _o: OWNER)


async def test_the_card_route_reports_a_render_then_its_track(route_scoped: None) -> None:
    renders, repo = _renders(), _Repo()
    gate = asyncio.Event()

    async def slow(on_progress: OnProgress) -> GeneratedMusic:
        on_progress(2, 8, None)
        await gate.wait()
        return _row()

    key = uuid.uuid4()
    renders.start(OWNER, slow, chat=CHAT, row_id=key)
    await asyncio.sleep(0)
    owner: Any = object()
    running = await music_render.get_chat_render(str(key), owner, _request(renders, repo))
    assert (running["state"], running["done"], running["total"], running["track"]) == (
        "rendering",
        2,
        8,
        None,
    )
    gate.set()
    await renders.wait(key, 5)
    stored = _row(id=key)
    repo.rows[str(key)] = stored
    done = await music_render.get_chat_render(str(key), owner, _request(renders, repo))
    assert done["state"] == "done" and done["track"]["music_id"] == str(key)
    # Forgotten here (a restart) but stored: the row answers. Neither: a 404 the card reads.
    assert (await music_render.get_chat_render(str(key), owner, _request(None, repo)))[
        "state"
    ] == "done"
    for bad in (str(uuid.uuid4()), "nope"):
        with pytest.raises(HTTPException) as exc:
            await music_render.get_chat_render(bad, owner, _request(renders, repo))
        assert exc.value.status_code == 404


async def test_the_cards_stop_ends_a_render(route_scoped: None) -> None:
    renders, repo = _renders(), _Repo()
    gate = asyncio.Event()

    async def slow(_p: OnProgress) -> GeneratedMusic:
        await gate.wait()
        return _row()

    key = uuid.uuid4()
    renders.start(OWNER, slow, chat=CHAT, row_id=key)
    await asyncio.sleep(0)
    owner: Any = object()
    assert await music_render.stop_chat_render(str(key), owner, _request(renders, repo)) == {
        "stopped": True
    }
    stopped = await music_render.get_chat_render(str(key), owner, _request(renders, repo))
    assert (stopped["state"], stopped["error"]) == ("stopped", STOPPED)
    for bad in (str(uuid.uuid4()), "nope"):
        with pytest.raises(HTTPException):
            await music_render.stop_chat_render(bad, owner, _request(renders, repo))
