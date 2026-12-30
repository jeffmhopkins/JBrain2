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
from jbrain.agent.crew import HelperCrew
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.musicmaketools import build_music_make_handlers, render_failure
from jbrain.agent.musicrenders import STOPPED, ChatMusicRenders, MusicQueueFull, where
from jbrain.api import music_render
from jbrain.db.session import SessionContext
from jbrain.image_gen import stage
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


async def test_a_render_says_what_it_does_before_its_first_step_and_for_how_long() -> None:
    # The owner's five-minute "Waiting for the music model" (2026-12-22): the load and the
    # planner now reach the card, with their own count or the time spent at them.
    now = [100.0]
    renders = _renders(clock=lambda: now[0])
    seen: list[str] = []
    gate = asyncio.Event()

    async def run(on_progress: OnProgress) -> GeneratedMusic:
        stage.report("Loading the model", before_start=True)
        stage.report_load(6.24, 16.0)
        render = renders.get(key)
        assert render is not None
        now[0] += 83
        seen.append(where(render, renders.stage_seconds(render)))
        stage.report("Planning the track", done=824, total=2400, before_start=True)
        seen.append(where(render, renders.stage_seconds(render)))
        on_progress(1, 8, None)
        seen.append(where(render, renders.stage_seconds(render)))
        # A late load reading can't put the card back to loading once the steps run.
        stage.report("Loading the model", before_start=True)
        stage.report_load(16.0, 16.0)
        seen.append(where(render, renders.stage_seconds(render)))
        stage.report("Decoding", done=10, total=40)
        seen.append(where(render, renders.stage_seconds(render)))
        await gate.wait()
        return _row()

    key = uuid.uuid4()
    started = renders.start(OWNER, run, chat=CHAT, row_id=key)
    assert where(started, renders.stage_seconds(started)) == "Starting"
    await asyncio.sleep(0)
    assert seen == [
        "Loading the model, 6.2 of 16 GB loaded, 1m 23s so far",
        "Planning the track, 34%",
        "Composing, step 1 of 8",
        "Composing, step 1 of 8",
        "Decoding, 25%",
    ]
    gate.set()
    assert await renders.wait(key, 5)
    # Outside a render's task a report goes nowhere, and never raises.
    stage.report("Loading the model")
    stage.report_load(1.0, 2.0)


async def test_a_yue2_phase_shows_beside_its_percent() -> None:
    renders = _renders()
    key = uuid.uuid4()
    gate = asyncio.Event()

    async def run(on_progress: OnProgress) -> GeneratedMusic:
        stage.report("Writing the score")
        on_progress(12, 100, None)
        await gate.wait()
        return _row()

    render = renders.start(OWNER, run, chat=CHAT, row_id=key)
    await asyncio.sleep(0)
    assert where(render, 0) == "Writing the score, 12% done"
    gate.set()
    await renders.wait(key, 5)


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


async def test_a_chats_running_tracks_end_its_wait_and_say_how() -> None:
    gate = asyncio.Event()

    async def held(on_progress: OnProgress) -> GeneratedMusic:
        await gate.wait()
        return _row()

    renders = _renders()
    key = uuid.uuid4()
    renders.start(OWNER, held, chat=CHAT, row_id=key, title="Quiet Orbit")
    assert renders.pending_for(uuid.uuid4()) == []
    (pending,) = renders.pending_for(CHAT)
    assert not pending.ended.is_set()
    gate.set()
    await asyncio.wait_for(pending.ended.wait(), timeout=1)
    assert pending.outcome() == (
        f'the track "Quiet Orbit" ({str(key)[:8]}) you started is finished; music_status has it.'
    )
    # Once it has landed, a new wait no longer waits on it.
    assert renders.pending_for(CHAT) == []


async def test_a_failed_or_stopped_track_says_so_when_it_ends_a_wait() -> None:
    gate = asyncio.Event()

    async def dies(on_progress: OnProgress) -> GeneratedMusic:
        await gate.wait()
        raise NoRoomError("no room")

    async def held(on_progress: OnProgress) -> GeneratedMusic:
        await asyncio.Event().wait()
        raise AssertionError

    renders = _renders()
    bad, stopped = uuid.uuid4(), uuid.uuid4()
    renders.start(OWNER, dies, chat=CHAT, row_id=bad)
    renders.start(OWNER, held, chat=CHAT, row_id=stopped)
    first, second = renders.pending_for(CHAT)
    gate.set()
    await asyncio.wait_for(first.ended.wait(), timeout=1)
    assert first.outcome().startswith(f"the track {str(bad)[:8]} you started failed: ")
    await renders.stop(stopped)
    assert second.outcome() == (
        f"the track {str(stopped)[:8]} you started was stopped before it finished."
    )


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
    assert renders.matching(str(first)[:8]) == [renders.get(first)]
    now[0] = 11.0
    assert renders.get(first) is None
    await renders.close()


async def test_a_stop_that_lands_as_the_track_is_stored_keeps_it() -> None:
    stored = _row()

    async def find_row(_ctx: SessionContext, row_id: uuid.UUID) -> GeneratedMusic | None:
        return stored if row_id == key else None

    renders = _renders(find_row=find_row)
    gate = asyncio.Event()

    async def storing(_p: OnProgress) -> GeneratedMusic:
        # The row is committed; the cancel lands before the call returns it.
        await gate.wait()
        return stored

    key = uuid.uuid4()
    renders.start(OWNER, storing, chat=CHAT, row_id=key)
    await asyncio.sleep(0)
    assert await renders.stop(key) is False
    found = renders.get(key)
    assert found is not None and (found.state, found.row) == ("done", stored)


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
    crew: Any = None


def _ctx(**kw: Any) -> ToolContext:
    return cast(ToolContext, _Ctx(**kw))


# The child sessions of CHAT the fake database knows: OTHER is a builder of CHAT unless a test
# says it is an unrelated chat.
CREW: set[uuid.UUID] = {OTHER}


class _Rows:
    def __init__(self, ids: set[uuid.UUID]) -> None:
        self.ids = ids

    def all(self) -> list[tuple[uuid.UUID]]:
        return [(i,) for i in self.ids]


class _Session:
    async def execute(self, _stmt: Any) -> _Rows:
        return _Rows(set(CREW))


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
    assert "still rendering (Composing, 40% done)" in status
    # A track still rendering can't be used yet, and the tool says to wait, not that it's missing.
    early = await tools["track_levels"]({"music_id": str(key)}, _ctx())
    assert "still rendering" in early
    render.gate.set()
    await renders.wait(key, 5)
    made = await tools["music_status"]({"music_id": str(key)}, _ctx())
    assert isinstance(made, ToolOutput) and "Track made and shown" in made and made.view is None
    await renders.close()


async def test_music_status_waits_until_the_track_is_made(scoped: None) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    key = out.view.data["music_id"]
    await asyncio.sleep(0)
    shown: list[str] = []
    waiting = asyncio.ensure_future(
        tools["music_status"](
            {"music_id": key, "wait_s": 1800},
            _ctx(emit_progress=lambda *a: shown.append(str(a[-1]))),
        )
    )
    await asyncio.sleep(0.01)
    assert not waiting.done() and shown == ["Waiting for the track to finish"]
    render.gate.set()
    made = await asyncio.wait_for(waiting, timeout=1)
    assert isinstance(made, ToolOutput) and "Track made and shown" in made
    await renders.close()


async def test_music_status_wait_ends_when_the_owner_writes(scoped: None) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    key = out.view.data["music_id"]
    await asyncio.sleep(0)
    crew = HelperCrew()
    waiting = asyncio.ensure_future(
        tools["music_status"]({"music_id": key, "wait_s": 1800}, _ctx(crew=crew))
    )
    await asyncio.sleep(0.01)
    crew.stir.set()
    early = await asyncio.wait_for(waiting, timeout=1)
    assert isinstance(early, ToolOutput) and early.result_brief == "news came in"
    assert "Stopped waiting" in early
    # The render runs on; only the wait ended.
    running = renders.get(uuid.UUID(key))
    assert running is not None and running.state == "rendering"
    render.gate.set()
    await renders.close()


async def test_music_status_with_a_short_wait_says_it_is_still_rendering(scoped: None) -> None:
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    key = out.view.data["music_id"]
    await asyncio.sleep(0)
    status = await tools["music_status"]({"music_id": key, "wait_s": "0.5"}, _ctx())
    assert "still rendering (Composing, 40% done)" in status and "wait_s" in status
    render.gate.set()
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
    # A builder asking for jerv's running track by id learns nothing of it, not even that it
    # is rendering: the crew's own miss.
    assert "still rendering" not in await tools["track_levels"]({"music_id": jkey}, builder)
    await renders.close()


async def test_an_unrelated_chats_render_is_a_miss_even_for_jerv(
    scoped: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tests.unit.test_music_renders as me

    monkeypatch.setattr(me, "CREW", set())
    render, renders = _Render(), _renders()
    render.gate = asyncio.Event()
    tools = _tools(render, renders)
    theirs = await tools["generate_music"]({"prompt": "ambient"}, _ctx(agent_session_id=str(OTHER)))
    key = theirs.view.data["music_id"]
    miss = "No music render with that id is in this chat."
    assert await tools["stop_music"]({"music_id": key}, _ctx()) == miss
    assert "still rendering" not in await tools["track_levels"]({"music_id": key}, _ctx())
    await renders.close()


async def test_an_ambiguous_prefix_counts_only_this_chats_renders(scoped: None) -> None:
    render, renders = _Render(), _renders()
    gate = render.gate = asyncio.Event()
    tools = _tools(render, renders)
    run: Any = lambda _p: gate.wait()  # noqa: E731 - a render that never lands
    for n, chat in ((1, CHAT), (2, CHAT), (3, OTHER)):
        renders.start(
            OWNER, run, chat=chat, row_id=uuid.UUID(f"abcdef01-0000-4000-8000-00000000000{n}")
        )
    out = await tools["music_status"]({"music_id": "abcdef01"}, _ctx(depth=1))
    assert out == "2 music renders in this chat start abcdef01; give more of the id."
    await renders.close()


async def test_a_render_refused_before_the_gpu_hands_its_cap_place_back(scoped: None) -> None:
    class _NoRoom(_Render):
        async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
            raise NoRoomError("Not enough memory.")

    renders = _renders()
    tools = _tools(_NoRoom(), renders)
    tree = SimpleNamespace(renders_by={}, crew_renders=0)
    builder = _ctx(agent_session_id=str(OTHER), depth=1, tree=tree)
    out = await tools["generate_music"]({"prompt": "ambient"}, builder)
    assert tree.crew_renders == 1
    await renders.wait(uuid.UUID(out.view.data["music_id"]), 5)
    assert (tree.crew_renders, tree.renders_by[str(OTHER)]) == (0, 0)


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
    assert renders.matching("") == []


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
    assert (running["label"], running["stage_total"], running["stage_s"]) == ("", 0, 0)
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


class _Checker:
    """The lyric check: wanted for a sung track, started once it is stored."""

    def __init__(self) -> None:
        self.started: list[str] = []

    @staticmethod
    def wants(row: GeneratedMusic) -> bool:
        return bool(row.lyrics)

    def start(self, _ctx: SessionContext, music_id: str) -> None:
        self.started.append(music_id)


async def test_a_sung_track_reports_its_lyric_check_once_it_is_in(scoped: None) -> None:
    class _Sung(_Render):
        async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
            return _row(id=kw["row_id"], lyrics="la la la\nla la", agent_session_id=CHAT)

    repo, checker, renders = _Repo(), _Checker(), _renders()
    tools: Any = build_music_make_handlers(
        cast(Any, _Sung()),
        cast(Any, _NoBlobs()),
        cast(Any, repo),
        cast(Any, object()),
        lyric_checker=cast(Any, checker),
        renders=renders,
    )
    out = await tools["generate_music"]({"prompt": "pop", "lyrics": "la la la"}, _ctx())
    key = out.view.data["music_id"]
    await renders.wait(uuid.UUID(key), 5)
    assert checker.started == [key]
    checking = await tools["music_status"]({"music_id": key}, _ctx())
    assert "listening to the track" in checking
    repo.rows[key] = _row(
        id=uuid.UUID(key), lyric_check={"state": "done", "lines": [], "sung": 1.0}
    )
    checked = await tools["music_status"]({"music_id": key}, _ctx())
    assert "listening to the track" not in checked and "Track made and shown" in checked


async def test_a_failed_render_and_a_refused_one_are_sentences(scoped: None) -> None:
    class _Broken(_Render):
        async def music(self, ctx: SessionContext, **kw: Any) -> GeneratedMusic:
            raise NoRoomError("Not enough memory.")

    renders = _renders(max_active=1)
    tools = _tools(_Broken(), renders)
    out = await tools["generate_music"]({"prompt": "ambient"}, _ctx())
    key = out.view.data["music_id"]
    await renders.wait(uuid.UUID(key), 5)
    failed = await tools["music_status"]({"music_id": key}, _ctx())
    assert isinstance(failed, ToolOutput) and failed.result_brief == "failed" and failed.failed
    assert failed.startswith("Not enough memory.")
    # A full queue starts nothing and hands the crew's cap place back.
    gate = asyncio.Event()
    renders.start(OWNER, lambda _p: gate.wait(), chat=CHAT, row_id=uuid.uuid4())  # type: ignore[arg-type,return-value]
    tree = SimpleNamespace(renders_by={}, crew_renders=0)
    builder = _ctx(agent_session_id=str(OTHER), depth=1, tree=tree)
    full = await tools["generate_music"]({"prompt": "ambient"}, builder)
    assert full.startswith("Nothing was started:") and tree.crew_renders == 0
    # A builder past its caps is refused before anything starts.
    tree.crew_renders = 99
    capped = await tools["generate_music"]({"prompt": "ambient"}, builder)
    assert capped.startswith("Nothing was rendered")
    await renders.close()
