"""Migration 0275 against real Postgres: `model_calls` is owner-only (CLAUDE.md rule 3), and the
window read the vitals page polls holds: a call is listed while it runs, grouped by who asked,
a creature named by its persona, and a row a dead process left open reads as stale."""

import asyncio
import contextlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from jbrain import model_calls, vitals_turns
from jbrain.audio import speech_calls
from jbrain.db.session import SessionContext, scoped_session
from tests.conftest import docker_available
from tests.integration.test_note_conversation_rls import owner_ctx
from tests.integration.test_rls import database_url  # noqa: F401

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]

OWNER = SessionContext(principal_kind="owner")
NON_OWNER = SessionContext(principal_kind="capability_token", domain_scopes=("general",))


@pytest.fixture
async def wired(database_url: str) -> AsyncIterator[async_sessionmaker]:  # noqa: F811
    engine: AsyncEngine = create_async_engine(database_url, poolclass=NullPool)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with scoped_session(maker, OWNER) as session:
        await session.execute(text("DELETE FROM app.model_calls"))
    model_calls.configure(maker, source="api")
    yield maker
    model_calls.reset()
    await engine.dispose()


async def _settled() -> None:
    await asyncio.gather(*model_calls._TASKS)  # noqa: SLF001 - wait for the narration to land


async def _until_open(maker: async_sessionmaker) -> None:
    for _ in range(100):
        async with scoped_session(maker, OWNER) as session:
            if (await session.execute(text("SELECT count(*) FROM app.model_calls"))).scalar():
                return
        await asyncio.sleep(0.01)


async def test_a_call_is_listed_while_it_runs_and_grouped_after(
    wired: async_sessionmaker,
) -> None:
    async with scoped_session(wired, OWNER) as session:
        persona = (
            await session.execute(
                text(
                    "INSERT INTO app.growbot_personas (name, soul) VALUES ('Dave', '{}')"
                    " RETURNING id"
                )
            )
        ).scalar()

    async with model_calls.track(
        model_calls.CREATURE, "think", model="qwen3-vl", persona_id=str(persona), robot="gb-a"
    ):
        await _until_open(wired)
        during = await model_calls.window(wired, OWNER, seconds=60)
        assert [(c["who"], c["label"], c["status"]) for c in during["calls"]] == [
            ("Dave", "think", "running")
        ]
        assert during["groups"][0]["running"] == 1
        assert [c["who"] for c in during["running"]] == ["Dave"]
    await _settled()
    async with model_calls.track(model_calls.CREATURE, "think", model="qwen3-vl", robot="gb-a"):
        pass
    async with model_calls.track(
        model_calls.BACKGROUND, "reading text in an image", model="test-model", local=False
    ):
        pass
    await _settled()

    found = await model_calls.window(wired, OWNER, seconds=60)
    assert [c["status"] for c in found["calls"]] == ["ok", "ok", "ok"]
    groups = {(g["caller"], g["who"]): g for g in found["groups"]}
    # No persona on the second think: it is named by its robot instead.
    assert groups[("creature", "Dave")]["calls"] == 1
    assert groups[("creature", "gb-a")]["calls"] == 1
    assert groups[("background", "")]["local"] is False
    assert all(g["running"] == 0 for g in found["groups"])


async def test_a_long_call_stays_listed_while_newer_ones_pile_up(
    wired: async_sessionmaker,
) -> None:
    """A twenty-minute video job is still pinning the GPU while a creature thinks a hundred
    times: it must stay in the running list and its group, not fall out of the newest rows."""
    long_ago = datetime.now(tz=UTC) - timedelta(minutes=20)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, caller, label, model) "
                "VALUES (:at, 'background', 'summarizing a video', 'm')"
            ),
            {"at": long_ago},
        )
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, caller, label, model, status) "
                "SELECT now() - make_interval(secs => g), now() - make_interval(secs => g) "
                "+ interval '1 second', 'creature', 'think', 'm', 'ok' "
                "FROM generate_series(1, 100) g"
            )
        )
    found = await model_calls.window(wired, OWNER, seconds=900)
    assert [c["label"] for c in found["running"]] == ["summarizing a video"]
    assert len(found["calls"]) == model_calls.RECENT_LIMIT
    video = next(g for g in found["groups"] if g["label"] == "summarizing a video")
    assert video["running"] == 1
    # It held the model for the whole fifteen minutes on screen, not the twenty it has run.
    assert 899_000 <= video["busy_ms"] <= 901_000


async def test_a_row_a_dead_process_left_open_stops_being_listed(
    wired: async_sessionmaker,
) -> None:
    abandoned = datetime.now(tz=UTC) - model_calls.STALE_AFTER - timedelta(minutes=1)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, caller, model) "
                "VALUES (:at, 'assistant', 'm')"
            ),
            {"at": abandoned},
        )
    found = await model_calls.window(wired, OWNER, seconds=900)
    assert (found["running"], found["calls"], found["groups"]) == ([], [], [])


async def test_a_restart_settles_its_own_leftovers_only(wired: async_sessionmaker) -> None:
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (caller, model, source) "
                "VALUES ('assistant', 'mine', 'api'), ('background', 'theirs', 'worker')"
            )
        )
    await model_calls.settle_orphans()
    found = await model_calls.window(wired, OWNER, seconds=900)
    assert [c["model"] for c in found["running"]] == ["theirs"]
    mine = next(c for c in found["calls"] if c["model"] == "mine")
    assert mine["status"] == "stopped"


async def test_prune_drops_rows_past_retention(wired: async_sessionmaker) -> None:
    old = datetime.now(tz=UTC) - model_calls.RETENTION - timedelta(hours=1)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, caller, model) "
                "VALUES (:at, :at, 'assistant', 'ancient')"
            ),
            {"at": old},
        )
    async with model_calls.track(model_calls.ASSISTANT, "x", model="recent"):
        pass
    await _settled()
    assert await model_calls.prune(wired, OWNER) == 1


async def test_prune_drops_live_text_a_settle_never_cleared(wired: async_sessionmaker) -> None:
    """A settle whose write failed, or an open row a dead process left, keeps no words."""
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, caller, model, live_text)"
                " VALUES (:now, :now, 'assistant', 'settled', 'a'),"
                " (:dead, NULL, 'assistant', 'dead', 'b'),"
                " (:now, NULL, 'assistant', 'running', 'c')"
            ),
            {"now": now, "dead": now - model_calls.STALE_AFTER - timedelta(minutes=1)},
        )
    await model_calls.prune(wired, OWNER)
    async with scoped_session(wired, OWNER) as session:
        kept = await session.execute(
            text("SELECT model FROM app.model_calls WHERE live_text IS NOT NULL")
        )
        assert kept.scalars().all() == ["running"]


async def test_a_group_shows_its_newest_preview_and_prune_drops_old_ones(
    wired: async_sessionmaker,
) -> None:
    """Migration 0354: a call keeps the opening of what it was asked, its group shows the
    newest one that has any, and the prune drops a preview no range on the page reaches."""
    # One turn's calls, since a lone assistant call is a card of its own.
    for asked in ("First question", "Second question", ""):
        with model_calls.about(preview=asked, turn="run-asks"):
            async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
                await asyncio.sleep(0.01)
        await _settled()
    found = await model_calls.window(wired, OWNER, seconds=60)
    (group,) = found["groups"]
    assert group["preview"] == "Second question"
    assert [c["preview"] for c in found["calls"]] == ["", "Second question", "First question"]
    old = datetime.now(tz=UTC) - model_calls.PREVIEW_RETENTION - timedelta(minutes=1)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text("UPDATE app.model_calls SET started_at = :old WHERE preview = 'First question'"),
            {"old": old},
        )
    await model_calls.prune(wired, OWNER)
    async with scoped_session(wired, OWNER) as session:
        kept = await session.execute(
            text("SELECT preview FROM app.model_calls WHERE preview <> '' ORDER BY preview")
        )
        assert kept.scalars().all() == ["Second question"]


async def test_a_turn_is_one_card_and_a_lone_call_its_own(wired: async_sessionmaker) -> None:
    """Migration 0357: a turn's calls share one card whatever their labels, two lone assistant
    calls that look alike stay two, and a creature's thinks still group as one."""
    with model_calls.about(kind="Chat", turn="run-1", preview="How long?"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
        async with model_calls.track(model_calls.ASSISTANT, "naming a chat", model="m"):
            pass
    for _ in range(2):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
        async with model_calls.track(model_calls.CREATURE, "think", model="m"):
            pass
    await _settled()
    found = await model_calls.window(wired, OWNER, seconds=60)
    cards = sorted((g["card"].split(":")[0], g["calls"]) for g in found["groups"])
    assert cards == [("", 2), ("call", 1), ("call", 1), ("turn", 2)]
    (turn,) = (g for g in found["groups"] if g["turn"] == "run-1")
    assert (turn["label"], turn["kind"], turn["preview"]) == ("assistant turn", "Chat", "How long?")
    assert {c["card"] for c in found["calls"] if c["turn"] == "run-1"} == {"turn:run-1"}


async def test_a_turns_peek_lists_its_calls_and_the_newest_words(
    wired: async_sessionmaker,
) -> None:
    """With no transcript to read (a sub-agent still running), the peek is the turn's calls."""
    with model_calls.about(kind="Sub-agent", turn="run-2", preview="Find the tides"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    await _settled()
    found = await vitals_turns.peek(wired, OWNER, "run-2")
    assert found is not None
    assert (found["asked"], found["source"], len(found["calls"])) == ("Find the tides", "calls", 1)
    assert found["rounds"] == []
    assert await vitals_turns.peek(wired, OWNER, "run-none") is None


async def _chat_turn(
    wired: async_sessionmaker,
    scopes: list[str],
    *,
    ref: str | None = None,
    parent_scopes: list[str] | None = None,
    switch: str = "",
    walled: bool = False,
    filed: bool = True,
) -> tuple[str, str]:
    """A chat reading `scopes` with one settled turn on record: its session and run ids.

    `ref` stands in for the calls' own (a task names itself, not its session);
    `parent_scopes` makes the chat a helper of a parent reading those; `switch` turns on
    the chat's `health_stats` or `location_access`; `walled` runs the calls in a walled
    scope; `filed=False` leaves the turn running, its transcript not yet written.
    """
    owner = await owner_ctx(wired)
    chat, run, parent = str(uuid.uuid4()), str(uuid.uuid4()), None
    wire = {
        "v": 1,
        "rounds": [
            {
                "text": "",
                "reasoning": "Check live traffic.",
                "calls": [{"id": "c1", "name": "route_time", "arguments": {"to": "Rockledge"}}],
            }
        ],
        "final": {"text": "About 24 minutes.", "reasoning": ""},
    }
    steps = [{"id": "c1", "name": "route_time", "result_brief": "24 min", "ok": True}]
    async with scoped_session(wired, owner) as s:
        if parent_scopes is not None:
            parent = str(uuid.uuid4())
            await s.execute(
                text(
                    "INSERT INTO app.agent_sessions (id, principal_id, agent, domain_scopes)"
                    " VALUES (CAST(:id AS uuid), :pid, 'jerv', :scopes)"
                ),
                {"id": parent, "pid": owner.principal_id, "scopes": parent_scopes},
            )
        await s.execute(
            text(
                "INSERT INTO app.agent_sessions"
                " (id, principal_id, agent, domain_scopes, parent_session_id, depth)"
                " VALUES (CAST(:id AS uuid), :pid, 'jerv', :scopes,"
                " CAST(:parent AS uuid), :depth)"
            ),
            {
                "id": chat,
                "pid": owner.principal_id,
                "scopes": scopes,
                "parent": parent,
                "depth": 0 if parent is None else 1,
            },
        )
        if switch:
            await s.execute(
                # A fixed column name, never a value.
                text(f"UPDATE app.agent_sessions SET {switch} = true WHERE id = :id"),  # noqa: S608
                {"id": uuid.UUID(chat)},
            )
        await s.execute(
            text(
                "INSERT INTO app.runs (id, session_id, kind, status, stop_reason, step_count,"
                " cost_tokens, prompt_version) VALUES (CAST(:id AS uuid), CAST(:sid AS uuid),"
                " 'agent', 'done', 'end_turn', 1, 10, 'v1')"
            ),
            {"id": run, "sid": chat},
        )
        if filed:
            await s.execute(
                text(
                    "INSERT INTO app.agent_turns (id, session_id, run_id, role, content)"
                    " VALUES (gen_random_uuid(), CAST(:sid AS uuid), CAST(:run AS uuid), 'user',"
                    " 'How long to Rockledge?')"
                ),
                {"sid": chat, "run": run},
            )
            await s.execute(
                text(
                    "INSERT INTO app.agent_turns"
                    " (id, session_id, run_id, role, content, tools, wire)"
                    " VALUES (gen_random_uuid(), CAST(:sid AS uuid), CAST(:run AS uuid),"
                    " 'assistant', 'About 24 minutes.', CAST(:tools AS jsonb),"
                    " CAST(:wire AS jsonb))"
                ),
                {"sid": chat, "run": run, "tools": json.dumps(steps), "wire": json.dumps(wire)},
            )
    with model_calls.about(
        kind="Chat", ref=ref or f"chat:{chat}", turn=run, preview="Labs?", walled=walled
    ):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    await _settled()
    return chat, run


async def test_a_settled_turns_peek_reads_its_rounds_from_the_transcript(
    wired: async_sessionmaker,
) -> None:
    _, run = await _chat_turn(wired, ["general"])
    found = await vitals_turns.peek(wired, OWNER, run)
    assert found is not None
    assert (found["asked"], found["source"], found["running"]) == (
        "How long to Rockledge?",
        "saved",
        False,
    )
    (round_,) = found["rounds"]
    assert round_["reasoning"] == "Check live traffic."
    assert [(t["name"], t["arg"], t["result"]) for t in round_["tools"]] == [
        ("route_time", "Rockledge", "24 min")
    ]
    assert found["answer"] == {"reasoning": "", "text": "About 24 minutes."}
    # Between rounds no call is open while tools run; the live handle keeps the sheet reading.
    again = await vitals_turns.peek(wired, OWNER, run, live_running=True)
    assert again is not None and again["running"] is True


async def test_a_firewalled_chats_peek_is_its_calls_alone(wired: async_sessionmaker) -> None:
    """Host telemetry holds no domain data: a chat reading health shows numbers, not words."""
    _, run = await _chat_turn(wired, ["general", "health"])
    found = await vitals_turns.peek(wired, OWNER, run)
    assert found is not None
    assert (found["asked"], found["source"], found["rounds"], found["answer"]) == (
        "",
        "calls",
        [],
        None,
    )
    (call,) = found["calls"]
    assert (call["preview"], call["live_text"]) == ("", None)


async def test_a_live_peek_names_its_stream_position_unless_its_chat_is_firewalled(
    wired: async_sessionmaker,
) -> None:
    """The sheet follows a live turn's own stream from `frames`; a walled turn's peek gives
    no position, so its words never reach the vitals screen that way either."""
    said = ([{"reasoning": "Thinking it over", "text": "", "tools": []}], None)
    _, run = await _chat_turn(wired, ["general"])
    open_ = await vitals_turns.peek(wired, OWNER, run, live_said=said, live_frames=5)
    assert open_ is not None
    assert (open_["source"], open_["frames"], open_["rounds"]) == ("live", 5, said[0])
    _, walled = await _chat_turn(wired, ["general", "health"])
    shut = await vitals_turns.peek(wired, OWNER, walled, live_said=said, live_frames=5)
    assert shut is not None
    assert (shut["source"], shut["frames"], shut["rounds"]) == ("calls", None, [])


@pytest.mark.parametrize(
    ("scopes", "ref", "parent_scopes"),
    [
        # A task's calls name the task; its transcript's session is what it read.
        (["general", "finance"], "task:7", None),
        # A helper reads nothing firewalled, but its parent wrote its brief.
        ([], None, ["general", "location"]),
    ],
    ids=["task", "helper"],
)
async def test_a_turn_firewalled_by_its_filed_or_parent_chat_peeks_as_calls(
    wired: async_sessionmaker,
    scopes: list[str],
    ref: str | None,
    parent_scopes: list[str] | None,
) -> None:
    _, run = await _chat_turn(wired, scopes, ref=ref, parent_scopes=parent_scopes)
    found = await vitals_turns.peek(wired, OWNER, run)
    assert found is not None
    assert (found["asked"], found["source"], found["rounds"]) == ("", "calls", [])


async def test_a_turn_naming_a_chat_that_is_gone_fails_closed(wired: async_sessionmaker) -> None:
    with model_calls.about(kind="Chat", ref=f"chat:{uuid.uuid4()}", turn="run-gone", preview="x"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    await _settled()
    found = await vitals_turns.peek(wired, OWNER, "run-gone")
    assert found is not None
    assert (found["asked"], found["calls"][0]["preview"]) == ("", "")


async def test_non_owner_sees_nothing_and_cannot_write(wired: async_sessionmaker) -> None:
    async with model_calls.track(model_calls.ASSISTANT, "x", model="m"):
        pass
    await _settled()
    async with scoped_session(wired, NON_OWNER) as session:
        count = (await session.execute(text("SELECT count(*) FROM app.model_calls"))).scalar()
    assert count == 0
    assert (await model_calls.window(wired, NON_OWNER, seconds=900))["calls"] == []
    with pytest.raises(ProgrammingError):
        async with scoped_session(wired, NON_OWNER) as session:
            await session.execute(
                text("INSERT INTO app.model_calls (caller, model) VALUES ('assistant', 'x')")
            )


async def test_a_described_call_settles_with_its_usage_and_speeds(
    wired: async_sessionmaker,
) -> None:
    """Migration 0297: the row says what the call was for and carries what the server
    reported, and the window reads speeds and per-feature totals back from it."""
    with model_calls.about(
        activity=model_calls.GAMES, kind="Campaign GM", subject="The Sunken Keep", ref="campaign:7"
    ):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m") as call:
            call.progress(10)
            call.usage(
                input_tokens=9000,
                output_tokens=300,
                cached_tokens=1000,
                prompt_ms=4000.0,
                decode_ms=6000.0,
            )
    async with model_calls.track(
        model_calls.BACKGROUND, "x", model="test-model", local=False
    ) as cloud:
        cloud.usage(input_tokens=10, output_tokens=5)
    await _settled()

    found = await model_calls.window(wired, OWNER, seconds=60)
    gm = next(c for c in found["calls"] if c["kind"] == "Campaign GM")
    assert (gm["activity"], gm["subject"], gm["ref"]) == ("games", "The Sunken Keep", "campaign:7")
    assert (gm["input_tokens"], gm["cached_tokens"], gm["output_tokens"]) == (9000, 1000, 300)
    assert (gm["prefill_tps"], gm["decode_tps"], gm["timed_by_engine"]) == (2000.0, 50.0, True)
    assert gm["live_tokens"] is None
    group = next(g for g in found["groups"] if g["kind"] == "Campaign GM")
    assert (group["prefill_tps"], group["decode_tps"]) == (2000.0, 50.0)
    by_activity = {a["activity"]: a for a in found["activities"]}
    # The cloud call counts as a call and never as time on the box.
    assert by_activity["jobs"]["cloud"] == 1
    assert by_activity["jobs"]["busy_ms"] == 0


async def test_attribution_splits_each_bucket_by_time_held(wired: async_sessionmaker) -> None:
    # On a whole minute, so the grid's buckets are [-2m, -1m), [-1m, now), [now, +1m).
    now = datetime.now(tz=UTC).replace(second=0, microsecond=0)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, caller, model, activity, local)"
                " VALUES (:a, :b, 'assistant', 'm', 'chat', true),"
                " (:c, :d, 'creature', 'm', 'games', true),"
                " (:c, :d, 'background', 'grok', 'jobs', false)"
            ),
            {
                # Chat: the last 30 s of the first minute and all of the second.
                "a": now - timedelta(seconds=150),
                "b": now - timedelta(seconds=60),
                # Games: 20 s inside the last minute. The cloud job beside it holds no GPU.
                "c": now - timedelta(seconds=40),
                "d": now - timedelta(seconds=20),
            },
        )
    found = await model_calls.attribution(wired, OWNER, seconds=180, buckets=3, now=now)
    assert found["step_ms"] == 60_000
    assert found["start_ms"] == int((now - timedelta(minutes=2)).timestamp() * 1000)
    chat = [round(v) for v in found["busy_s"]["chat"]]
    games = [round(v) for v in found["busy_s"]["games"]]
    assert chat == [60, 0, 0]
    assert games == [0, 20, 0]
    assert sum(found["busy_s"]["jobs"]) == 0


async def test_attribution_gives_image_and_music_renders_their_own_lanes(
    wired: async_sessionmaker,
) -> None:
    """A render holds the GPU with no model call behind it: its lane comes from the box's own
    render record, music told from images by its ACE-Step model."""
    now = datetime.now(tz=UTC).replace(second=0, microsecond=0)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(text("DELETE FROM app.box_events"))
        await session.execute(
            text(
                "INSERT INTO app.box_events (id, at, ended_at, kind, subject, status, source)"
                " VALUES (gen_random_uuid(), :a, :b, 'image_render', 'flux2-klein-4b', 'ok',"
                " 'api'),"
                " (gen_random_uuid(), :c, NULL, 'image_render', 'ace-step-1.5-turbo', 'running',"
                " 'api'),"
                " (gen_random_uuid(), :a, :b, 'model_load', 'qwen', 'ok', 'api')"
            ),
            {
                # The picture: from before the window to 30 s into its first minute. The track:
                # still running, the last 45 s.
                "a": now - timedelta(seconds=150),
                "b": now - timedelta(seconds=90),
                "c": now - timedelta(seconds=45),
            },
        )
    found = await model_calls.attribution(wired, OWNER, seconds=180, buckets=3, now=now)
    assert [round(v) for v in found["busy_s"]["images"]] == [30, 0, 0]
    assert [round(v) for v in found["busy_s"]["music"]] == [0, 45, 0]
    # A model load is still nobody's lane.
    assert sum(found["busy_s"]["chat"]) == 0


async def test_attribution_buckets_hold_still_between_reads(wired: async_sessionmaker) -> None:
    """The page's columns changed shape as it polled: each read started its grid at now minus
    the window, so every edge moved. Edges sit on whole steps of the clock now."""
    now = datetime.now(tz=UTC).replace(second=0, microsecond=0)
    first = await model_calls.attribution(
        wired, OWNER, seconds=600, buckets=60, now=now + timedelta(seconds=3.2)
    )
    later = await model_calls.attribution(
        wired, OWNER, seconds=600, buckets=60, now=now + timedelta(seconds=7.9)
    )
    assert first["start_ms"] == later["start_ms"]
    assert first["start_ms"] % 10_000 == 0


async def test_speed_reads_medians_per_model_and_names_the_slowest(
    wired: async_sessionmaker,
) -> None:
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, first_token_at, caller, model,"
                " status, input_tokens, cached_tokens, output_tokens, prompt_ms, decode_ms,"
                " kind) SELECT cast(:now AS timestamptz) - make_interval(secs => 60 * g),"
                " :now - make_interval(secs => 60 * g) + interval '10 seconds',"
                " :now - make_interval(secs => 60 * g) + interval '1 second',"
                " 'assistant', 'qwen', 'ok', 5000, 1000, 100 * g, 1000, 1000 * g,"
                " 'Chat ' || g FROM generate_series(1, 5) g"
            ),
            {"now": now},
        )
    found = await model_calls.speed(wired, OWNER, seconds=3600, buckets=6, now=now)
    (qwen,) = found["models"]
    assert qwen["calls"] == 5
    # Every call read 4,000 uncached tokens in a second and wrote 100 a second.
    assert (qwen["prefill_tps"], qwen["decode_tps"]) == (4000.0, 100.0)
    assert qwen["cache_reuse"] == 0.2
    # One point per call, oldest first, at its own start time: no buckets to fragment.
    assert [p["decode_tps"] for p in qwen["points"]] == [100.0] * 5
    assert [p["at_ms"] for p in qwen["points"]] == sorted(p["at_ms"] for p in qwen["points"])
    # Each point spans its call, so the graph can draw it as a step across the time it ran.
    assert all(p["end_ms"] - p["at_ms"] == 10_000 for p in qwen["points"])
    # And where it turned from reading to writing, so each line covers only its own phase.
    assert all(p["first_token_ms"] - p["at_ms"] == 1000 for p in qwen["points"])
    assert len(found["slowest"]) == 5


async def test_speed_thins_a_busy_models_points_across_the_whole_window(
    wired: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """More calls than the cap: one per bin of the clock is kept, so the graph's line
    spans the window instead of only its newest stretch, and holds still between polls."""
    monkeypatch.setattr(model_calls, "_SPEED_POINTS", 4)
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, first_token_at, caller, model,"
                " status, input_tokens, cached_tokens, output_tokens, prompt_ms, decode_ms,"
                " kind) SELECT cast(:now AS timestamptz) - make_interval(secs => 60 * g),"
                " :now - make_interval(secs => 60 * g) + interval '10 seconds',"
                " :now - make_interval(secs => 60 * g) + interval '1 second',"
                " 'assistant', 'thin', 'ok', 5000, 1000, 100, 1000, 1000,"
                " 'Chat ' || g FROM generate_series(1, 10) g"
            ),
            {"now": now},
        )
    found = await model_calls.speed(wired, OWNER, seconds=600, buckets=6, now=now)
    (thin,) = found["models"]
    starts = [p["at_ms"] for p in thin["points"]]
    # Ten calls a minute apart, ten minutes cut into 150 s bins on the clock: one call a
    # bin (a window's ends can each clip into a fifth), spread over the whole window, and
    # the newest call always kept.
    assert 3 <= len(starts) <= 5
    assert starts[0] <= model_calls._ms(now - timedelta(seconds=420))
    assert starts[-1] == model_calls._ms(now - timedelta(seconds=60))
    # A poll a few seconds later keeps the calls it kept before (less any that aged out).
    later = await model_calls.speed(
        wired, OWNER, seconds=600, buckets=6, now=now + timedelta(seconds=5)
    )
    assert set(p["at_ms"] for p in later["models"][0]["points"]) <= set(starts)


async def test_speed_keeps_calls_that_ran_at_once_when_it_thins(
    wired: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three helpers spawned together share a bin: thinning them to one drew one helper's
    speed on a line that adds up calls running at once (owner, 2026-12-20)."""
    monkeypatch.setattr(model_calls, "_SPEED_POINTS", 4)
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, ended_at, first_token_at, caller, model,"
                " status, input_tokens, cached_tokens, output_tokens, prompt_ms, decode_ms,"
                " kind) SELECT cast(:now AS timestamptz) - make_interval(secs => 100 - g),"
                " :now - make_interval(secs => 40),"
                " :now - make_interval(secs => 99 - g),"
                " 'assistant', 'helpers', 'ok', 5000, 1000, 1000, 1000, 50000,"
                " 'Helper ' || g FROM generate_series(1, 3) g"
            ),
            {"now": now},
        )
    found = await model_calls.speed(wired, OWNER, seconds=600, buckets=6, now=now)
    (helpers,) = found["models"]
    starts = sorted(p["at_ms"] for p in helpers["points"])
    assert starts == [model_calls._ms(now - timedelta(seconds=100 - g)) for g in (1, 2, 3)]


async def test_speed_reads_decode_per_column_from_each_calls_output_over_time(
    wired: async_sessionmaker,
) -> None:
    """A call that slowed as it wrote draws as a line that sinks, not one flat average."""
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, first_token_at, ended_at, caller,"
                " model, local, status, input_tokens, cached_tokens, output_tokens, prompt_ms,"
                " decode_ms, kind, token_trace) VALUES (:at, :ft, :end, 'assistant', 'slows',"
                " true, 'ok', 5000, 0, 2100, 1000, 60000, 'Chat', CAST(:trace AS jsonb))"
            ),
            {
                "at": now - timedelta(seconds=200),
                "ft": now - timedelta(seconds=199),
                "end": now - timedelta(seconds=139),
                # 50 tokens a second for 30 s, then 20 a second for 30 s.
                "trace": json.dumps([[1000, 0], [31000, 1500], [61000, 2100]]),
            },
        )
    found = await model_calls.speed(wired, OWNER, seconds=600, buckets=60, now=now)
    (slows,) = found["models"]
    cols = [v for v in slows["decode_cols"] if v is not None]
    assert found["step_ms"] == 10_000
    assert found["grid_start_ms"] % 10_000 == 0
    assert max(cols) == pytest.approx(50, abs=0.5)
    assert min(cols) == pytest.approx(20, abs=0.5)
    # Past eighteen hours a call's own average says as much, and every trace is not read.
    wide = await model_calls.speed(wired, OWNER, seconds=86_400, buckets=144, now=now)
    assert wide["models"][0]["decode_cols"] is None


async def test_a_call_keeps_its_output_over_time_for_its_speed_graph(
    wired: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migration 0299: the running count is kept as a trace, each point as read, ending on
    the server's own count at the settle."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.02)
    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m") as call:
        # The live sampler starts once the row's insert lands; a count reported before that
        # is never sampled, so on a loaded runner the trace began at 20, not 10.
        await _until_open(wired)
        for tokens in (10, 20, 30):
            call.progress(tokens)
            await asyncio.sleep(0.08)
        call.usage(input_tokens=500, output_tokens=60)
    await _settled()

    (found,) = (await model_calls.window(wired, OWNER, seconds=60))["calls"]
    trace = await model_calls.call_trace(wired, OWNER, uuid.UUID(found["id"]))
    assert trace is not None
    counts = [n for _ms, n in trace["points"]]
    assert counts == sorted(counts)
    assert counts[-1] == 60
    # Kept as read, not rescaled: 10, or 20 on a loaded runner (see above).
    assert counts[0] in (10, 20)
    assert await model_calls.call_trace(wired, NON_OWNER, uuid.UUID(found["id"])) is None


async def test_speed_follows_a_model_whose_only_call_is_still_writing(
    wired: async_sessionmaker,
) -> None:
    """A long first answer on a model with nothing finished in the window drew no decode line
    (owner, 2026-12-17): the running call's model is listed, last, with its columns."""
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "INSERT INTO app.model_calls (started_at, first_token_at, caller, model, local,"
                " status, kind, token_trace) VALUES (:at, :ft, 'assistant', 'writing', true,"
                " 'ok', 'Chat', CAST(:trace AS jsonb))"
            ),
            {
                "at": now - timedelta(seconds=120),
                "ft": now - timedelta(seconds=60),
                "trace": json.dumps([[60_000, 0], [90_000, 600], [119_000, 1180]]),
            },
        )
    found = await model_calls.speed(wired, OWNER, seconds=900, buckets=90, now=now)
    (writing,) = found["models"]
    assert (writing["model"], writing["local"], writing["calls"]) == ("writing", True, 0)
    cols = [v for v in writing["decode_cols"] if v is not None]
    assert cols and max(cols) == pytest.approx(20, abs=0.5)


async def test_a_running_call_reads_its_prompt_from_the_engine_until_its_usage(
    wired: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running row carries the prompt the slot reported, so its page shows a prompt and a
    prefill speed while it writes; the server's usage replaces it, and a call stopped with
    none keeps it."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.02)
    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m") as call:
        await _until_open(wired)
        # A prefill shorter than `_rate`'s 50 ms floor reads no speed by design, and a fast
        # database opens the row sooner than that.
        await asyncio.sleep(0.06)
        call.progress(10)
        call.prompt_seen(input_tokens=30_000, cached_tokens=12_000)
        running: dict[str, object] = {"input_tokens": None}
        for _ in range(100):
            (running,) = (await model_calls.window(wired, OWNER, seconds=60))["running"]
            if running["input_tokens"] is not None:
                break
            await asyncio.sleep(0.02)
        assert (running["input_tokens"], running["cached_tokens"]) == (30_000, 12_000)
        assert running["prefill_tps"] is not None
        call.failed("stopped")  # settles with no usage reported
    await _settled()
    (stopped,) = (await model_calls.window(wired, OWNER, seconds=60))["calls"]
    assert (stopped["input_tokens"], stopped["cached_tokens"]) == (30_000, 12_000)

    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m") as call:
        await _until_open(wired)
        call.progress(10)
        call.prompt_seen(input_tokens=30_000, cached_tokens=12_000)
        await asyncio.sleep(0.1)
        call.usage(input_tokens=31_000, output_tokens=40, cached_tokens=11_000)
    await _settled()
    newest = (await model_calls.window(wired, OWNER, seconds=60))["calls"][0]
    assert (newest["input_tokens"], newest["cached_tokens"]) == (31_000, 11_000)


async def test_a_running_call_shows_who_set_it_going_and_keeps_none_of_its_words(
    wired: async_sessionmaker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migration 0324: a debug-console call is listed and grouped as the token holder's. What
    a running call writes reaches Box vitals over the live hub alone (REAL_STREAMING_PLAN.md
    S5), never kept on its row, running or after."""
    monkeypatch.setattr(model_calls, "_LIVE_EVERY_SECONDS", 0.02)

    async def debug_job() -> None:
        model_calls.mark_via(model_calls.DEBUG_TOKEN)
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m") as call:
            await _until_open(wired)
            call.wrote("Let me look at the logs")
            call.progress(6)
            running: dict[str, object] = {"live_tokens": None}
            for _ in range(100):
                (running,) = (await model_calls.window(wired, OWNER, seconds=60))["running"]
                if running["live_tokens"]:
                    break
                await asyncio.sleep(0.02)
            assert (running["live_tokens"], running["live_text"], running["via"]) == (
                6,
                None,
                "debug token",
            )

    await asyncio.create_task(debug_job())
    async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
        pass
    await _settled()
    found = await model_calls.window(wired, OWNER, seconds=60)
    assert sorted(c["via"] for c in found["calls"]) == ["", "debug token"]
    assert all(c["live_text"] is None for c in found["calls"])
    assert sorted(g["via"] for g in found["groups"]) == ["", "debug token"]
    async with scoped_session(wired, OWNER) as session:
        kept = await session.execute(
            text("SELECT count(*) FROM app.model_calls WHERE live_text IS NOT NULL")
        )
        assert kept.scalar() == 0


async def test_streams_list_each_chat_and_helper_once_with_its_newest_prompt(
    wired: async_sessionmaker,
) -> None:
    """The Context sheet's streams on an engine that places no slot (Gufo): one row per chat or
    sub-agent (its ref), one per caller and label otherwise, each with its newest call's
    prompt, running ones first; another model's calls and calls past the window are left out."""
    gufo = "qwen4-35b-a3b-v35-gufo"

    def turn(model: str, ref: str) -> contextlib.AbstractAsyncContextManager[model_calls.Call]:
        helper = ref == "chat:kid-1"
        return model_calls.track(
            model_calls.ASSISTANT,
            "assistant turn",
            model=model,
            kind="Sub-agent" if helper else "Chat",
            subject="Sky",
            ref=ref,
            purpose="ISS passes" if helper else "",
        )

    for ref, used in (
        ("chat:sess-1", (50_000, 40_000)),
        ("chat:sess-1", (61_000, 57_000)),
        ("chat:kid-1", (28_000, 0)),
    ):
        async with turn(gufo, ref) as call:
            call.usage(input_tokens=used[0], output_tokens=10, cached_tokens=used[1])
        await _settled()
    async with model_calls.track(model_calls.BACKGROUND, "writing a wiki article", model=gufo):
        pass
    async with turn("other", "chat:sess-1"):
        pass
    await _settled()
    async with scoped_session(wired, OWNER) as session:
        await session.execute(
            text(
                "UPDATE app.model_calls SET started_at = now() - interval '3 hours',"
                " ended_at = now() - interval '3 hours' WHERE label = 'writing a wiki article'"
            )
        )
    async with turn(gufo, "chat:kid-1"):
        await _until_open(wired)
        found: list[dict[str, object]] = []
        for _ in range(100):
            found = await model_calls.streams(wired, OWNER, model=gufo, seconds=3600)
            if found and found[0]["running"]:
                break
            await asyncio.sleep(0.02)
        assert [(s["ref"], s["calls"], s["running"]) for s in found] == [
            ("chat:kid-1", 2, True),
            ("chat:sess-1", 2, False),
        ]
        # The running call has no prompt yet: the stream reads its last one.
        assert (found[0]["input_tokens"], found[0]["purpose"]) == (28_000, "ISS passes")
        assert (found[1]["input_tokens"], found[1]["cached_tokens"]) == (61_000, 57_000)
    await _settled()
    assert await model_calls.streams(wired, NON_OWNER, model=gufo, seconds=3600) == []


async def test_streams_skip_a_chats_naming_and_keep_its_title_and_place(
    wired: async_sessionmaker,
) -> None:
    """A chat's naming call shares its ref but is not its prompt; its first turn runs before
    it has a title, so the stream reads the newest call that has one; refs asked `first` lead
    however busy the engine; and an open call from before the window is not listed working."""
    gufo = "qwen4-35b-a3b-v35-gufo"
    for subject, task, used in (("Sky", "agent.turn", 60_000), ("", "session.title", 900)):
        async with model_calls.track(
            model_calls.ASSISTANT, "assistant turn", model=gufo, task=task, kind="Chat",
            subject=subject, ref="chat:sess-1",
        ) as call:  # fmt: skip
            call.usage(input_tokens=used, output_tokens=5, cached_tokens=0)
        await _settled()
    async with model_calls.track(
        model_calls.ASSISTANT, "assistant turn", model=gufo, kind="Chat", ref="chat:sess-1"
    ) as call:
        call.usage(input_tokens=61_000, output_tokens=5, cached_tokens=60_000)
    await _settled()
    for i in range(3):
        async with model_calls.track(model_calls.BACKGROUND, f"job {i}", model=gufo):
            pass
        await _settled()
    async with model_calls.track(model_calls.BACKGROUND, "orphan", model=gufo):
        for _ in range(100):
            async with scoped_session(wired, OWNER) as session:
                moved = await session.execute(
                    text(
                        "UPDATE app.model_calls SET started_at = now() - interval '90 minutes'"
                        " WHERE label = 'orphan'"
                    )
                )
            if cast("Any", moved).rowcount:
                break
            await asyncio.sleep(0.01)
        found = await model_calls.streams(
            wired, OWNER, model=gufo, seconds=3600, limit=2, first=("chat:sess-1",)
        )
    await _settled()
    (chat, job) = found
    assert (chat["ref"], chat["subject"], chat["calls"]) == ("chat:sess-1", "Sky", 2)
    assert (chat["input_tokens"], chat["cached_tokens"]) == (61_000, 60_000)
    assert job["label"] == "job 2" and not job["running"]


async def test_a_calls_cache_verdict_is_kept_and_traced_turn_by_turn(
    wired: async_sessionmaker,
) -> None:
    """Migration 0335: Gufo's verdict rides the call's row, and the cache trace reads each
    stream's turns oldest first with its fresh tokens totalled by miss reason."""
    evicted = {
        "cache_hit": False,
        "cache_miss_reason": "no_compatible_boundary",
        "cache_common_prefix_tokens": 180000,
        "cache_checkpoint_tokens": 30000,
    }
    turns = [
        (40000, 0, {"cache_hit": False, "cache_miss_reason": "no_checkpoint"}),
        (41000, 40000, {"cache_hit": True, "cache_restore_ms": 12.5}),
        (182000, 30000, evicted),
    ]
    for prompt, cached, verdict in turns:
        with model_calls.about(activity=model_calls.CHAT, kind="Chat", subject="t", ref="chat:1"):
            async with model_calls.track(model_calls.ASSISTANT, "turn", model="gufo") as call:
                call.usage(
                    input_tokens=prompt, output_tokens=10, cached_tokens=cached, cache=verdict
                )
        await _settled()
    async with model_calls.track(model_calls.BACKGROUND, "title", model="other") as other:
        other.usage(input_tokens=500, output_tokens=5)
    await _settled()

    found = await model_calls.cache_trace(wired, OWNER, seconds=3600, model="gufo")
    assert found["calls"] == 3
    (chat,) = found["streams"]
    assert chat["ref"] == "chat:1"
    assert [c["fresh_tokens"] for c in chat["calls"]] == [40000, 1000, 152000]
    assert chat["calls"][2]["cache"] == evicted
    assert found["by_reason"] == {
        "no_checkpoint": {"calls": 1, "fresh_tokens": 40000},
        "hit": {"calls": 1, "fresh_tokens": 1000},
        "no_compatible_boundary": {"calls": 1, "fresh_tokens": 152000},
    }
    everything = await model_calls.cache_trace(wired, OWNER, seconds=3600)
    assert everything["by_reason"]["unreported"] == {"calls": 1, "fresh_tokens": 500}
    assert (await model_calls.cache_trace(wired, NON_OWNER, seconds=3600))["calls"] == 0


async def test_the_cache_trace_narrows_to_one_chat_and_buckets_an_unexplained_miss(
    wired: async_sessionmaker,
) -> None:
    for ref in ("chat:a", "chat:b"):
        with model_calls.about(activity=model_calls.CHAT, kind="Chat", subject="t", ref=ref):
            async with model_calls.track(model_calls.ASSISTANT, "turn", model="gufo") as call:
                call.usage(
                    input_tokens=100, output_tokens=1, cached_tokens=0, cache={"cache_hit": False}
                )
        await _settled()
    found = await model_calls.cache_trace(wired, OWNER, seconds=3600, ref="chat:b")
    assert [s["ref"] for s in found["streams"]] == ["chat:b"]
    assert found["by_reason"] == {"miss": {"calls": 1, "fresh_tokens": 100}}
    assert not found["truncated"]
    capped = await model_calls.cache_trace(wired, OWNER, seconds=3600, limit=1)
    assert capped["calls"] == 1 and capped["truncated"]


async def test_speed_over_a_past_window_leaves_out_calls_after_it(
    wired: async_sessionmaker,
) -> None:
    """The graph dragged back reads a window ending in the past: a call made since must not
    count toward that window's medians, points or slowest."""
    now = datetime.now(tz=UTC)
    async with scoped_session(wired, OWNER) as session:
        for ago in (150, 10):
            await session.execute(
                text(
                    "INSERT INTO app.model_calls (started_at, ended_at, first_token_at, caller,"
                    " model, local, status, input_tokens, output_tokens, prompt_ms, decode_ms)"
                    " VALUES (cast(:at AS timestamptz), cast(:at AS timestamptz)"
                    " + interval '10 seconds', cast(:at AS timestamptz) + interval '1 second',"
                    " 'assistant', 'pastwin', true, 'ok', 4000, 100, 1000, 1000)"
                ),
                {"at": now - timedelta(minutes=ago)},
            )
    found = await model_calls.speed(
        wired, OWNER, seconds=3600, buckets=6, now=now - timedelta(hours=2)
    )
    (past,) = [m for m in found["models"] if m["model"] == "pastwin"]
    assert past["calls"] == 1
    assert len(past["points"]) == 1


async def test_the_ssd_view_reads_primes_and_daily_writes(wired: async_sessionmaker) -> None:
    """`disk_primes` names the keeper's primes for the owner's SSD view, each with whether it
    wrote; `disk_writes` totals what every on-box call queued for the SSD per local day."""
    now = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    rows = [
        # A prime that wrote jerv's prompt yesterday, and one that restored it from disk today
        # and still queued a copy of its own end: that one did not write the prompt.
        (now - timedelta(days=1), "jerv", 62_607, 2_000_000_000, "qwen"),
        (now - timedelta(minutes=5), "jerv", 62_607, 840, "qwen"),
        # Another model's prime is not this model's, but its write is the same SSD's.
        (now - timedelta(minutes=9), "jerv", 60_000, 500, "flash"),
        # Too old for the view.
        (now - timedelta(days=40), "jerv", 50_000, 7, "qwen"),
    ]
    async with scoped_session(wired, OWNER) as session:
        for at, subject, tokens, queued, model in rows:
            await session.execute(
                text(
                    "INSERT INTO app.model_calls (started_at, ended_at, caller, label, model, "
                    "local, status, subject, purpose, input_tokens, cache_trace) VALUES (:at, "
                    ":at, 'assistant', 'assistant turn', :model, true, 'ok', :subject, :purpose, "
                    ":tokens, CAST(:trace AS jsonb))"
                ),
                {
                    "at": at,
                    "model": model,
                    "subject": subject,
                    "purpose": "Saving a starting prompt to the SSD",
                    "tokens": tokens,
                    "trace": json.dumps(
                        {"cache_disk_queued_bytes": queued, "cache_disk_hit": queued == 840}
                    ),
                },
            )
    primes = await model_calls.disk_primes(
        wired, OWNER, model="qwen", purpose="Saving a starting prompt to the SSD", now=now
    )
    assert sorted((p["tokens"], p["wrote"]) for p in primes) == [(62_607, False), (62_607, True)]
    writes = await model_calls.disk_writes(wired, OWNER, tz="UTC", days=7, now=now)
    assert writes == {
        (now - timedelta(days=1)).date(): 2_000_000_000,
        now.date(): 1_340,
    }
    assert await model_calls.disk_writes(wired, NON_OWNER, tz="UTC", days=7, now=now) == {}


async def _call_of(maker: async_sessionmaker, run: str) -> str:
    async with scoped_session(maker, OWNER) as session:
        found = (
            await session.execute(
                text("SELECT id FROM app.model_calls WHERE turn = :t"), {"t": run}
            )
        ).scalar_one()
    return str(found)


async def test_a_call_s_live_words_reach_vitals_only_outside_the_firewall(
    wired: async_sessionmaker,
) -> None:
    """The calls' live stream (S5) rides NOTIFY, beneath RLS: a call is sent only once its row
    reads under the caller's scope and no chat it spoke for reads a firewalled domain."""
    _, open_run = await _chat_turn(wired, ["general"])
    _, walled_run = await _chat_turn(wired, ["general", "health"])
    open_call, walled_call = await _call_of(wired, open_run), await _call_of(wired, walled_run)
    assert await vitals_turns.call_shown(wired, OWNER, open_call) is True
    assert await vitals_turns.call_shown(wired, OWNER, walled_call) is False
    assert await vitals_turns.call_shown(wired, NON_OWNER, open_call) is False
    assert await vitals_turns.call_shown(wired, OWNER, str(uuid.uuid4())) is False
    assert await vitals_turns.call_shown(wired, OWNER, "not-an-id") is False


async def test_a_helper_under_a_firewalled_chat_is_walled_too(wired: async_sessionmaker) -> None:
    _, run = await _chat_turn(wired, ["general"], parent_scopes=["general", "finance"])
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False


async def test_a_job_s_call_never_reaches_vitals_live(wired: async_sessionmaker) -> None:
    """A worker job (an ingest, an EMR import) can read any domain with nothing on its row to
    say which, so its words are hidden however the call was scoped."""
    run = str(uuid.uuid4())
    with model_calls.about(ref="job:42", turn=run):
        async with model_calls.track(model_calls.BACKGROUND, "ingest", model="m"):
            pass
    with model_calls.about(activity=model_calls.JOBS, turn=f"{run}-bare"):
        async with model_calls.track(model_calls.BACKGROUND, "bare", model="m"):
            pass
    await _settled()
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False
    bare = await _call_of(wired, f"{run}-bare")
    assert await vitals_turns.call_shown(wired, OWNER, bare) is False


def _calls_alone(found: dict[str, Any] | None) -> bool:
    """A peek that shows a turn's numbers and none of its words."""
    assert found is not None
    words = [(c["preview"], c["live_text"]) for c in found["calls"]]
    shut = (found["asked"], found["source"], found["rounds"], found["answer"])
    return shut == ("", "calls", [], None) and all(w == ("", None) for w in words)


async def test_a_turn_walled_where_it_ran_hides_its_transcript_too(
    wired: async_sessionmaker,
) -> None:
    """A chat reading only `general` can still run walled (health statistics on this turn,
    a task granted location): the flag on its calls' rows hides what its transcript says."""
    _, run = await _chat_turn(wired, ["general"], walled=True)
    assert _calls_alone(await vitals_turns.peek(wired, OWNER, run))
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False


@pytest.mark.parametrize("switch", ["health_stats", "location_access"])
async def test_a_chat_with_health_or_location_on_is_walled(
    wired: async_sessionmaker, switch: str
) -> None:
    """A continuation or reminder in such a chat runs no walled scope of its own; the chat's
    switch is what walls it."""
    _, run = await _chat_turn(wired, ["general"], switch=switch)
    assert _calls_alone(await vitals_turns.peek(wired, OWNER, run))
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False


async def test_a_running_turn_is_walled_by_the_chat_its_run_names(
    wired: async_sessionmaker,
) -> None:
    """A task's calls name the task, not its chat, and a running turn has no transcript yet:
    the run row is what ties it to a chat that reads health."""
    _, run = await _chat_turn(wired, ["general", "health"], ref="task:7", filed=False)
    assert _calls_alone(await vitals_turns.peek(wired, OWNER, run))
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False
    _, open_run = await _chat_turn(wired, ["general"], ref="task:8", filed=False)
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, open_run)) is True


@pytest.mark.parametrize("ref", ["intake:5", "intake-submission:6"])
async def test_an_intake_s_call_never_reaches_vitals_live(
    wired: async_sessionmaker, ref: str
) -> None:
    run = str(uuid.uuid4())
    with model_calls.about(ref=ref, turn=run):
        async with model_calls.track(model_calls.BACKGROUND, "intake", model="m"):
            pass
    await _settled()
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, run)) is False


async def test_a_chat_a_walled_turn_spoke_in_stays_walled(wired: async_sessionmaker) -> None:
    """A "just once" health pass is spent when claimed, so the chat's next turn runs unwalled,
    but what the pass read is still in its context: that turn is walled as well."""
    chat, first = await _chat_turn(wired, ["general"], walled=True)
    assert await model_calls.walled_before(f"chat:{chat}") is True
    assert await model_calls.walled_before(f"chat:{uuid.uuid4()}") is False
    later = str(uuid.uuid4())
    owner = await owner_ctx(wired)
    async with scoped_session(wired, owner) as s:
        await s.execute(
            text(
                "INSERT INTO app.runs (id, session_id, kind, status, stop_reason, step_count,"
                " cost_tokens, prompt_version) VALUES (CAST(:id AS uuid), CAST(:sid AS uuid),"
                " 'agent', 'running', NULL, 0, 0, 'v1')"
            ),
            {"id": later, "sid": chat},
        )
    with model_calls.about(kind="Chat", ref=f"chat:{chat}", turn=later):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            pass
    await _settled()
    assert _calls_alone(await vitals_turns.peek(wired, OWNER, later))
    assert await vitals_turns.call_shown(wired, OWNER, await _call_of(wired, later)) is False
    assert first != later


async def _render(prompt: str, **about: Any) -> None:
    with model_calls.about(**about):
        async with model_calls.track(
            model_calls.RENDER,
            "image render",
            model="flux2-klein-4b",
            kind="image render",
            activity=model_calls.IMAGES,
            prompt=prompt,
            detail="1024×1024, 4 steps",
        ):
            await asyncio.sleep(0.01)
    await _settled()


async def test_a_render_lists_as_images_with_its_whole_prompt_and_no_speeds(
    wired: async_sessionmaker,
) -> None:
    """Migration 0447: a render is listed like a call (owner, 2027-01-01: "their prompt and
    where they're going, what model they're using"), under Images whoever asked, with its
    whole prompt and its size, and never as a language model in the speeds."""
    prompt = "a fox in snow\nwatercolor\nsoft light"
    await _render(
        prompt,
        activity=model_calls.CHAT,
        subject="Winter cards",
        purpose="jerv painting a picture",
        preview="make me a card",
    )
    found = await model_calls.window(wired, OWNER, seconds=60)
    (call,) = found["calls"]
    assert (call["caller"], call["activity"], call["kind"]) == ("render", "images", "image render")
    assert (call["subject"], call["purpose"]) == ("Winter cards", "jerv painting a picture")
    assert call["prompt"] == prompt
    # The card's two lines are the render's own prompt, not the chat message it came from.
    assert call["preview"] == "a fox in snow\nwatercolor"
    assert call["detail"] == "1024×1024, 4 steps"
    assert (call["input_tokens"], call["output_tokens"], call["decode_tps"]) == (None, None, None)
    assert [a["activity"] for a in found["activities"]] == ["images"]
    assert found["activities"][0]["busy_ms"] > 0
    speed = await model_calls.speed(wired, OWNER, seconds=60, buckets=6)
    assert speed["models"] == [] and speed["slowest"] == []


async def test_a_render_in_a_firewalled_scope_keeps_no_prompt(wired: async_sessionmaker) -> None:
    await _render("a picture of my bloodwork", walled=True)
    (call,) = (await model_calls.window(wired, OWNER, seconds=60))["calls"]
    assert (call["prompt"], call["preview"], call["detail"]) == ("", "", "1024×1024, 4 steps")


async def test_prune_drops_a_renders_prompt_with_its_preview(wired: async_sessionmaker) -> None:
    await _render("an old fox")
    old = datetime.now(tz=UTC) - model_calls.PREVIEW_RETENTION - timedelta(minutes=1)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(text("UPDATE app.model_calls SET started_at = :old"), {"old": old})
    await model_calls.prune(wired, OWNER)
    async with scoped_session(wired, OWNER) as session:
        kept = (await session.execute(text("SELECT prompt, preview FROM app.model_calls"))).one()
    assert tuple(kept) == ("", "")


async def test_attribution_draws_a_render_from_its_row_once(wired: async_sessionmaker) -> None:
    """A render with a row is drawn from the row, not again from the box's render record; one
    from before renders had rows (no row beside its record) is still drawn from the record."""
    now = datetime.now(tz=UTC).replace(second=0, microsecond=0)
    async with scoped_session(wired, OWNER) as session:
        await session.execute(text("DELETE FROM app.box_events"))
        await session.execute(
            text(
                "INSERT INTO app.model_calls"
                " (started_at, ended_at, caller, model, activity, local)"
                " VALUES (:a, :b, 'render', 'flux2-klein-4b', 'images', true),"
                " (:c, :d, 'render', 'yue2', 'music', true)"
            ),
            {
                "a": now - timedelta(seconds=150),
                "b": now - timedelta(seconds=90),
                "c": now - timedelta(seconds=50),
                "d": now - timedelta(seconds=20),
            },
        )
        await session.execute(
            text(
                "INSERT INTO app.box_events (id, at, ended_at, kind, subject, status, source)"
                " VALUES (gen_random_uuid(), :a, :b, 'image_render', 'flux2-klein-4b', 'ok',"
                " 'api'),"
                " (gen_random_uuid(), :c, :d, 'image_render', 'flux2-klein-4b', 'ok', 'api')"
            ),
            {
                # The first is the row's own record; the second an older render with no row.
                "a": now - timedelta(seconds=149),
                "b": now - timedelta(seconds=90),
                "c": now - timedelta(seconds=110),
                "d": now - timedelta(seconds=100),
            },
        )
    found = await model_calls.attribution(wired, OWNER, seconds=180, buckets=3, now=now)
    assert [round(v) for v in found["busy_s"]["images"]] == [40, 0, 0]
    # A YuE2 song is music by its row, though its model is not ACE-Step.
    assert [round(v) for v in found["busy_s"]["music"]] == [0, 30, 0]


async def test_a_render_a_chat_turn_made_counts_as_images_on_the_turns_card(
    wired: async_sessionmaker,
) -> None:
    """A chat's render sits on its turn's card, whose feature is Chat, but the legend's shares
    give its time to Images, and the card keeps what the turn was asked."""
    with model_calls.about(activity=model_calls.CHAT, turn="run-paint", preview="paint a fox"):
        async with model_calls.track(model_calls.ASSISTANT, "assistant turn", model="m"):
            await asyncio.sleep(0.01)
        await _settled()
        await _render("a fox in snow")
    found = await model_calls.window(wired, OWNER, seconds=60)
    (card,) = found["groups"]
    assert (card["card"], card["activity"], card["calls"]) == ("turn:run-paint", "chat", 2)
    assert card["preview"] == "paint a fox"
    shares = {a["activity"]: a for a in found["activities"]}
    assert set(shares) == {"chat", "images"}
    assert shares["images"]["calls"] == 1 and shares["images"]["busy_ms"] > 0


async def test_a_firewalled_chats_peek_keeps_no_render_prompt(wired: async_sessionmaker) -> None:
    """The chat's own firewall blanks a render's prompt even where the row slipped through."""
    chat, run = await _chat_turn(wired, ["general", "health"])
    await _render("a chart of my blood pressure", turn=run, ref=f"chat:{chat}")
    found = await vitals_turns.peek(wired, OWNER, run)
    assert found is not None
    assert all(c["prompt"] == "" and c["preview"] == "" for c in found["calls"])


async def test_a_qwen3_clip_keeps_neither_its_words_nor_a_failures_url(
    wired: async_sessionmaker,
) -> None:
    """A Qwen3 clip is listed by its length and voice; its words may be a firewalled chat's, so
    neither the turn's preview nor an HTTP error that quotes the `?text=` URL is kept."""
    with model_calls.about(preview="what was my blood pressure"):
        async with speech_calls.speaking("qwen3-ryan", "It was fine."):
            await asyncio.sleep(0.01)
        with contextlib.suppress(httpx.ConnectError):
            async with speech_calls.speaking("qwen3-ryan", "It was fine."):
                raise httpx.ConnectError("GET http://tts-stt/tts?text=It+was+fine.")
        async with speech_calls.speaking("kokoro-af_heart", "Not on the GPU."):
            pass
    await _settled()
    found = await model_calls.window(wired, OWNER, seconds=60)
    assert len(found["calls"]) == 2
    assert all(c["caller"] == "speech" and c["preview"] == "" for c in found["calls"])
    assert {c["error"] for c in found["calls"]} == {"", "ConnectError"}
    assert {c["detail"] for c in found["calls"]} == {"12 characters · ryan"}
    speed = await model_calls.speed(wired, OWNER, seconds=60, buckets=6)
    assert speed["models"] == []
