"""The owner's puppets against real Postgres (migration 0427): RLS isolation per CLAUDE.md
rule 3, the repo's draft, keep, rename, sweep and delete, and /api/puppets end to end with the
model and the speech service faked (PUPPETS_PLAN.md §4, P2).

A puppet is `general`: a full owner and a general-scoped session read and write it; a
health-only session, a device key and an unscoped session see nothing and write nothing.
"""

import asyncio
import base64
import json
import time
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import CursorResult, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker

from jbrain.api import puppets as puppets_api
from jbrain.api.deps import current_principal
from jbrain.auth import service
from jbrain.auth.repo import SqlAuthRepo
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, device_context, scoped_session
from jbrain.llm import local_catalog
from jbrain.main import create_app
from jbrain.video import puppet_gen, puppet_picture, puppet_store
from jbrain.video import puppets as pp
from jbrain.video.puppet_store import PuppetLimit, PuppetRepo
from tests.conftest import docker_available
from tests.integration.test_location_rls import _device, maker  # noqa: F401
from tests.integration.test_rls import OWNER, UNSCOPED, database_url, scoped_owner  # noqa: F401
from tests.unit.test_video_puppets import RIG, _wav

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not docker_available(), reason="requires a Docker daemon"),
]


def _drawn(name: str = "Kettle") -> pp.Puppet:
    return pp.Puppet(
        key="draft",
        name=name,
        rig=RIG,
        mouth={"style": "beak", "line": "#112233", "fill": "#445566", "tongue": "#778899"},
        voice="kokoro-bm_george",
        speed=1.2,
        seed=42,
    )


async def test_only_a_general_scope_sees_or_writes_puppets(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = PuppetRepo(maker)
    mine = await repo.add_draft(OWNER, _drawn(), "a kettle with a face")
    general = scoped_owner("general")
    seen = await repo.get(general, mine.puppet.key)
    assert seen is not None and seen.puppet.name == "Kettle" and not seen.kept
    assert seen.prompt == "a kettle with a face" and seen.puppet.voice == "kokoro-bm_george"
    made = await repo.add_draft(general, _drawn("Theirs"), "x")
    assert made.puppet.key in {p.puppet.key for p in await repo.list(OWNER, drafts=True)}
    # A Research chat reads no domains, yet the owner's own puppets are his to see there.
    research = scoped_owner()
    assert mine.puppet.key in {p.puppet.key for p in await repo.list(research, drafts=True)}
    assert (await repo.add_draft(research, _drawn("Asked"), "x")).puppet.name == "Asked"
    assert await repo.get(research, mine.puppet.key) is not None

    dev_pid, dev_sid = await _device(maker, "phone")
    others: list[SessionContext] = [
        scoped_owner("health"),
        UNSCOPED,
        # Narrowed but not the owner: the widening is the owner's alone.
        replace(scoped_owner(), principal_kind="device"),
        device_context(dev_pid, dev_sid),
    ]
    for ctx in others:
        assert await repo.get(ctx, mine.puppet.key) is None, ctx
        assert await repo.list(ctx, drafts=True) == [], ctx
        assert await repo.update(ctx, mine.puppet.key, kept=True) is None, ctx
        assert await repo.delete(ctx, mine.puppet.key) is False, ctx
        with pytest.raises(DBAPIError):
            await repo.add_draft(ctx, _drawn(), "x")
        async with scoped_session(maker, ctx) as s:
            done = cast(
                CursorResult[Any],
                await s.execute(
                    text("UPDATE app.puppets SET name = 'x' WHERE id = cast(:id AS uuid)"),
                    {"id": mine.puppet.key},
                ),
            )
            assert done.rowcount == 0, ctx
    still = await repo.get(OWNER, mine.puppet.key)
    assert still is not None and still.puppet.name == "Kettle"


async def test_drafts_are_kept_renamed_swept_and_deleted(
    maker: async_sessionmaker,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = PuppetRepo(maker)
    a = await repo.add_draft(OWNER, _drawn("A"), "first")
    b = await repo.add_draft(OWNER, _drawn("B"), "second")
    kept = await repo.update(OWNER, a.puppet.key, kept=True, name="  Sir   A ")
    assert kept is not None and kept.kept and kept.puppet.name == "Sir A"
    listed = {p.puppet.key for p in await repo.list(OWNER)}
    assert a.puppet.key in listed and b.puppet.key not in listed
    # A day-old draft goes at the next sweep; a kept puppet of any age stays.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.puppets SET updated_at = now() - interval '25 hours'"
                 " WHERE id IN (cast(:a AS uuid), cast(:b AS uuid))"),
            {"a": a.puppet.key, "b": b.puppet.key},
        )  # fmt: skip
    await repo.sweep(OWNER)
    assert await repo.get(OWNER, b.puppet.key) is None
    assert await repo.get(OWNER, a.puppet.key) is not None
    # Un-keeping an old puppet gives it a fresh day as a draft, not an instant sweep.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.puppets SET updated_at = now() - interval '30 hours'"
                 " WHERE id = cast(:a AS uuid)"),
            {"a": a.puppet.key},
        )  # fmt: skip
    unkept = await repo.update(OWNER, a.puppet.key, kept=False)
    assert unkept is not None and not unkept.kept
    await repo.sweep(OWNER)
    assert a.puppet.key in {p.puppet.key for p in await repo.list(OWNER, drafts=True)}
    assert await repo.update(OWNER, a.puppet.key, kept=True) is not None
    # The table holds a rig as big as the fence does: a waist-up puppet's rig with its arm poses
    # is over the 200,000 characters it once refused, and giving a puppet arms failed on save.
    big = pp.MAX_RIG_BYTES - 1000
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.puppets SET rig = rig || repeat(' ', :n) WHERE id = cast(:a AS uuid)"),
            {"a": a.puppet.key, "n": big},
        )
    async with scoped_session(maker, OWNER) as s:
        with pytest.raises(IntegrityError):
            await s.execute(
                text("UPDATE app.puppets SET rig = repeat('x', :n) WHERE id = cast(:a AS uuid)"),
                {"a": a.puppet.key, "n": 640_001},
            )
    # A row the fence now refuses is never drawn.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.puppets SET rig = '<svg/>' WHERE id = cast(:a AS uuid)"),
            {"a": a.puppet.key},
        )
    assert await repo.get(OWNER, a.puppet.key) is None
    assert a.puppet.key not in {p.puppet.key for p in await repo.list(OWNER)}
    assert await repo.delete(OWNER, a.puppet.key) is True
    async with scoped_session(maker, OWNER) as s:
        count = (await s.execute(text("SELECT count(*) FROM app.puppets"))).scalar_one()
    assert await repo.count(OWNER) == count
    monkeypatch.setattr(puppet_store, "MAX_PUPPETS", count)
    with pytest.raises(PuppetLimit):
        await repo.add_draft(OWNER, _drawn(), "one too many")
    # Control characters never reach a row: Postgres would refuse a NUL.
    monkeypatch.setattr(puppet_store, "MAX_PUPPETS", count + 1)
    odd = await repo.add_draft(OWNER, _drawn("Sir\x00\u202e Kettle"), "a\x00 kettle")
    assert odd.puppet.name == "Sir Kettle" and odd.prompt == "a kettle"


async def test_a_change_is_saved_over_its_puppet_or_as_a_new_one(
    maker: async_sessionmaker,  # noqa: F811
) -> None:
    repo = PuppetRepo(maker)
    pup = await repo.add_draft(OWNER, _drawn("Pete"), "a clay man")
    await repo.update(OWNER, pup.puppet.key, kept=True)
    hat = replace(_drawn("Pete"), voice="kokoro-af_sky", seed=9)
    made = await repo.add_draft(OWNER, hat, "a red hat", change_of=pup.puppet.key)
    assert made.parent == pup.puppet.key and not made.kept
    # Under the puppet's name, whatever the redraw called it.
    renamed = await repo.add_draft(OWNER, _drawn("Sir Pete"), "x", change_of=pup.puppet.key)
    assert renamed.puppet.name == "Pete"
    # A built-in or a puppet gone meanwhile starts a puppet rather than failing the drawing.
    assert (await repo.add_draft(OWNER, _drawn(), "x", change_of="tom")).parent is None
    gone = "00000000-0000-0000-0000-000000000000"
    assert (await repo.add_draft(OWNER, _drawn(), "x", change_of=gone)).parent is None
    # One change at a time: a second replaces the first.
    first = await repo.add_draft(OWNER, _drawn("Pete"), "a blue hat", change_of=pup.puppet.key)
    change = await repo.add_draft(OWNER, hat, "a red hat", change_of=first.puppet.key)
    assert change.parent == pup.puppet.key and await repo.get(OWNER, first.puppet.key) is None
    # A draft not kept yet is no puppet to modify: its change is a new draft.
    loose = await repo.add_draft(OWNER, _drawn("Loose"), "loose")
    assert (await repo.add_draft(OWNER, _drawn(), "x", change_of=loose.puppet.key)).parent is None
    # A change waits for Save or Discard: the sweep leaves it, and the list still shows it.
    async with scoped_session(maker, OWNER) as s:
        await s.execute(
            text("UPDATE app.puppets SET updated_at = now() - interval '30 hours'"
                 " WHERE id = cast(:id AS uuid)"),
            {"id": change.puppet.key},
        )  # fmt: skip
    await repo.sweep(OWNER)
    assert change.puppet.key in {p.puppet.key for p in await repo.list(OWNER, drafts=True)}
    # Save: the puppet keeps its id and name and takes the change's look and voice.
    over = await repo.save_over(OWNER, change.puppet.key)
    assert over is not None and over.puppet.key == pup.puppet.key and over.kept
    assert over.puppet.name == "Pete" and over.prompt == "a red hat"
    assert over.puppet.voice == "kokoro-af_sky" and over.puppet.seed == 9
    assert await repo.get(OWNER, change.puppet.key) is None
    # Only a change saves over anything; another session's can't.
    assert await repo.save_over(OWNER, pup.puppet.key) is None
    other = await repo.add_draft(OWNER, _drawn("Pete"), "a cape", change_of=pup.puppet.key)
    assert await repo.save_over(scoped_owner("health"), other.puppet.key) is None
    # Deleting the puppet takes its unsaved change with it.
    assert await repo.delete(OWNER, pup.puppet.key)
    assert await repo.get(OWNER, other.puppet.key) is None
    # Save as new: a puppet of its own.
    base = await repo.add_draft(OWNER, _drawn("Base"), "base")
    await repo.update(OWNER, base.puppet.key, kept=True)
    cape = await repo.add_draft(OWNER, _drawn("Base"), "a cape", change_of=base.puppet.key)
    own = await repo.update(OWNER, cape.puppet.key, kept=True, detach=True, name="Caped")
    assert own is not None and own.parent is None and own.puppet.name == "Caped"
    assert await repo.delete(OWNER, base.puppet.key)
    assert await repo.get(OWNER, cape.puppet.key) is not None


class _Router:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.delay = 0.0
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        await asyncio.sleep(self.delay)
        if self.reply == "boom":
            raise RuntimeError("down")
        return SimpleNamespace(text=self.reply)


def _drawn_job(client: TestClient, body: dict[str, Any]) -> dict[str, Any]:
    """Start a drawing and poll it to its end, as the screen does."""
    started = client.post("/api/puppets/generate", json=body)
    assert started.status_code == 202, started.text
    return _wait(client, started.json()["job_id"])


def _wait(client: TestClient, job_id: str) -> dict[str, Any]:
    for _ in range(200):
        job = client.get(f"/api/puppets/jobs/{job_id}").json()
        if job["status"] != "drawing":
            return job
        time.sleep(0.02)
    raise AssertionError("the drawing never finished")


def _answer(name: str = "Captain Kettle") -> str:
    return json.dumps(
        {
            "name": name,
            "svg": RIG,
            "mouth": {"style": "lips", "line": "#112233", "fill": "#445566", "tongue": "#778899"},
            "voice": "kokoro-af_sky",
            "speed": 1.0,
            "motion": {"bob": 0.4, "blink": 0.5, "brow": 0.5},
        }
    )


async def test_the_puppets_api_end_to_end(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    said: list[tuple[str, str]] = []

    async def say(puppet: pp.Puppet, words: str) -> puppets_api.Said:
        said.append((puppet.voice, words))
        return b"RIFFwav", 1.5, [{"start": 0.0, "end": 1.0, "value": "B"}], None

    app.dependency_overrides[puppets_api.puppet_speaker] = lambda: say
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        router = _Router(_answer())
        app.state.llm_router = router
        first = client.get("/api/puppets").json()
        assert [p["id"] for p in first["puppets"][:2]] == ["tom", "scout"]
        assert first["puppets"][0]["locked"] and "kokoro-af_heart" in first["voices"]

        made = _drawn_job(client, {"words": "a kettle captain", "model": "not-a-catalog-id"})
        assert made["status"] == "done", made
        draft = made["puppet"]
        # An unknown model id is dropped, never routed.
        assert router.calls[-1]["spec_override"] is None
        assert draft["name"] == "Captain Kettle" and draft["kept"] is False
        assert draft["voice"] == "kokoro-af_sky" and 'id="mouth"' in draft["rig"]
        # The screen inlines `svg`, its parts prefixed by a key of the puppet's own.
        assert draft["key"] == "p" + draft["id"].replace("-", "")[:14]
        assert f'id="{draft["key"]}-mouth"' in draft["svg"]
        assert f'id="{draft["key"]}t-mouth"' in draft["thumb"]
        assert draft["id"] not in [p["id"] for p in client.get("/api/puppets").json()["puppets"]]
        listed = client.get("/api/puppets", params={"drafts": True}).json()["puppets"]
        assert draft["id"] in [p["id"] for p in listed]
        # A try the screen was not open for is still there to read and resume.
        recent = client.get("/api/puppets/jobs").json()["jobs"]
        assert recent[0]["job_id"] == made["job_id"] and recent[0]["status"] == "done"
        assert recent[0]["seconds"] >= 0 and recent[0]["started_at"]

        model = local_catalog.CATALOG[0]
        refined = _drawn_job(
            client, {"words": "same, but green", "start_from": "tom", "model": model.id}
        )
        assert refined["status"] == "done"
        assert router.calls[-1]["spec_override"] == model.spec
        assert "Tinker Tom" in router.calls[-1]["user_text"]
        # One drawing at a time: a double tap is refused, not queued.
        router.delay = 0.3
        first_tap = client.post("/api/puppets/generate", json={"words": "a cat"})
        assert first_tap.status_code == 202
        assert client.post("/api/puppets/generate", json={"words": "a cat"}).status_code == 409
        router.delay = 0.0
        assert _wait(client, first_tap.json()["job_id"])["status"] == "done"
        # Stop ends the drawing on the box, saves nothing, and frees the hold for the next one.
        before = len(client.get("/api/puppets", params={"drafts": True}).json()["puppets"])
        router.delay = 30.0
        long = client.post("/api/puppets/generate", json={"words": "a slow cat"}).json()
        stopped = client.post(f"/api/puppets/jobs/{long['job_id']}/stop")
        assert stopped.status_code == 200 and stopped.json()["status"] == "stopped"
        assert stopped.json()["puppet"] is None
        router.delay = 0.0
        assert _drawn_job(client, {"words": "a quick cat"})["status"] == "done"
        after = client.get("/api/puppets", params={"drafts": True}).json()["puppets"]
        assert len(after) == before + 1
        # Stopping one that already ended changes nothing.
        again = client.post(f"/api/puppets/jobs/{long['job_id']}/stop").json()
        assert again["status"] == "stopped"
        assert client.post("/api/puppets/jobs/nope/stop").status_code == 404
        # jerv's generate_puppet holds the same one drawing: the screen is told, not queued.
        assert puppet_gen.claim()
        try:
            assert client.post("/api/puppets/generate", json={"words": "a cat"}).status_code == 409
        finally:
            puppet_gen.release()
        assert client.get("/api/puppets/jobs/nope").status_code == 404
        assert (
            client.post(
                "/api/puppets/generate", json={"words": "x", "start_from": "nope"}
            ).status_code
            == 404
        )

        kept = client.patch(f"/api/puppets/{draft['id']}", json={"kept": True, "name": "Kettle"})
        assert kept.json()["kept"] and kept.json()["name"] == "Kettle"
        assert client.get(f"/api/puppets/{draft['id']}").json()["name"] == "Kettle"
        assert client.get("/api/puppets/tom").json()["name"] == "Tinker Tom"
        assert client.get("/api/puppets/nope").status_code == 404
        assert client.patch("/api/puppets/tom", json={"name": "x"}).status_code == 409
        assert client.delete("/api/puppets/scout").status_code == 409
        # A change is the puppet modified: saved over it (its id kept), or as a new puppet.
        assert refined["puppet"]["change_of"] is None
        change = _drawn_job(client, {"words": "a red scarf", "start_from": draft["id"]})["puppet"]
        assert change["change_of"] == draft["id"] and not change["kept"]
        # A change to the change is still a change to the puppet.
        again = _drawn_job(client, {"words": "bluer", "start_from": change["id"]})["puppet"]
        assert again["change_of"] == draft["id"]
        saved = client.post(f"/api/puppets/{again['id']}/save")
        assert saved.status_code == 200 and saved.json()["id"] == draft["id"]
        assert saved.json()["name"] == "Kettle" and saved.json()["prompt"] == "bluer"
        assert client.get(f"/api/puppets/{again['id']}").status_code == 404
        assert client.post(f"/api/puppets/{draft['id']}/save").status_code == 404
        # The change it replaced is gone: a puppet has one change at a time.
        assert client.get(f"/api/puppets/{change['id']}").status_code == 404
        change = _drawn_job(client, {"words": "a scarf", "start_from": draft["id"]})["puppet"]
        own = client.patch(
            f"/api/puppets/{change['id']}", json={"kept": True, "detach": True, "name": "Scarf"}
        ).json()
        assert own["change_of"] is None and own["kept"] and own["name"] == "Scarf"
        assert client.delete(f"/api/puppets/{change['id']}").status_code == 204
        # Its own voice, from the roster the list carries; one outside it is refused.
        voices = client.get("/api/puppets").json()["voices"]
        assert "kokoro-bm_george" in voices
        stray = client.patch(f"/api/puppets/{draft['id']}", json={"voice": "kokoro-nobody"})
        assert stray.status_code == 422
        # A Qwen3 speaker or one of the owner's own voices the box lists is kept too, past the
        # table's check; one it doesn't list (a model gone, a clone not the owner's) is not.
        mine = "qwen3-npu-clone-" + str(uuid.uuid4())

        async def roster(*_a: object) -> dict[str, Any]:
            return {"voices": [*pp.VOICES, "qwen3-ryan", "qwen3-npu-ryan", mine], "names": {}}

        monkeypatch.setattr(puppets_api, "voice_roster", roster)
        assert "qwen3-ryan" in client.get("/api/puppets").json()["voices"]
        unlisted = client.patch(f"/api/puppets/{draft['id']}", json={"voice": "qwen3-dylan"})
        assert unlisted.status_code == 422
        for qwen in ("qwen3-ryan", "qwen3-npu-ryan", mine):
            took = client.patch(f"/api/puppets/{draft['id']}", json={"voice": qwen})
            assert took.status_code == 200 and took.json()["voice"] == qwen
            assert client.get(f"/api/puppets/{draft['id']}").json()["voice"] == qwen
        for bad in ("qwen3-Ryan!", "qwen3-clone-nope", "elevenlabs-x"):
            assert (
                client.patch(f"/api/puppets/{draft['id']}", json={"voice": bad}).status_code == 422
            )
        assert (
            client.patch(f"/api/puppets/{draft['id']}", json={"voice": "kokoro-af_sky"}).json()[
                "voice"
            ]
            == "kokoro-af_sky"
        )

        spoken = client.post(f"/api/puppets/{draft['id']}/say", json={"text": " Hello  there "})
        assert spoken.status_code == 200
        body = spoken.json()
        assert base64.b64decode(body["audio"]) == b"RIFFwav" and body["cues"][0]["value"] == "B"
        assert said[-1] == ("kokoro-af_sky", "Hello there")
        assert body["gestures"] == []
        assert client.post("/api/puppets/scout/say", json={"text": "hi"}).status_code == 200
        assert said[-1][0] == "kokoro-af_bella"
        # A voice picked for it is the one it then speaks in.
        voiced = client.patch(f"/api/puppets/{draft['id']}", json={"voice": "kokoro-bm_george"})
        assert voiced.json()["voice"] == "kokoro-bm_george"
        client.post(f"/api/puppets/{draft['id']}/say", json={"text": "Hi"})
        assert said[-1] == ("kokoro-bm_george", "Hi")

        assert (
            client.post(f"/api/puppets/{draft['id']}/say", json={"text": "   "}).status_code == 422
        )
        # A line of gestures alone has nothing to say.
        shrug = client.post(f"/api/puppets/{draft['id']}/say", json={"text": "[shrug] "})
        assert shrug.status_code == 422

        # With Qwen3 on the box, a new puppet speaks in one of its speakers.
        async def qwen_roster(*_: object) -> dict[str, object]:
            return {"voices": ["kokoro-bm_george", "qwen3-ryan", "qwen3-vivian"], "names": {}}

        monkeypatch.setattr(puppets_api, "_voices", qwen_roster)
        qwen = _drawn_job(client, {"words": "a second kettle captain"})["puppet"]
        assert qwen["voice"] in ("qwen3-ryan", "qwen3-vivian")

        router.reply = "not json"
        bad = _drawn_job(client, {"words": "a robot"})
        assert bad["status"] == "failed" and "failed twice" in bad["error"]
        router.reply = "boom"
        down = _drawn_job(client, {"words": "a robot"})
        assert down["status"] == "failed" and "could not draw" in down["error"]

        assert client.delete(f"/api/puppets/{draft['id']}").status_code == 204
        assert client.delete(f"/api/puppets/{draft['id']}").status_code == 404
        gone = "00000000-0000-0000-0000-000000000000"
        assert client.get(f"/api/puppets/{gone}").status_code == 404
        assert client.patch(f"/api/puppets/{gone}", json={"kept": True}).status_code == 404
        assert client.post(f"/api/puppets/{gone}/say", json={"text": "hi"}).status_code == 404

    app.dependency_overrides[puppets_api.puppet_speaker] = lambda: None
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        assert client.post("/api/puppets/tom/say", json={"text": "hi"}).status_code == 503


async def test_a_voice_is_described_and_made_for_a_puppet(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.audio import voice_clones as vc

    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(
            secure_cookies=False,
            database_url=database_url,
            blob_dir=str(tmp_path),
            brain_tts_url="http://tts",
        )
    )
    designed: list[str] = []

    async def design(base: str, description: str) -> tuple[bytes, float]:
        designed.append(description)
        return _wav(14.0), 14.0

    monkeypatch.setattr(vc, "design_sample", design)
    monkeypatch.setattr(puppets_api, "qwen_installed", lambda settings, model_id: True)
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        router = _Router(_answer())
        app.state.llm_router = router
        draft = _drawn_job(client, {"words": "a kettle captain"})["puppet"]

        router.reply = '{"description": "A gravelly old sea captain, slow and warm."}'
        started = client.post(f"/api/puppets/{draft['id']}/voice/describe", json={})
        assert started.status_code == 202 and started.json()["kind"] == "describe"
        described = _wait(client, started.json()["job_id"])
        assert described["status"] == "done"
        assert described["description"] == "A gravelly old sea captain, slow and warm."
        # Grown from who the puppet is when the owner gave no words of their own.
        assert draft["name"] in router.calls[-1]["user_text"]

        made = client.post(
            f"/api/puppets/{draft['id']}/voice/design",
            json={"description": "A gravelly old sea captain."},
        )
        assert made.status_code == 202
        done = _wait(client, made.json()["job_id"])
        assert done["status"] == "done", done
        assert designed == ["A gravelly old sea captain."]
        voice = done["puppet"]["voice"]
        assert voice.startswith("qwen3-clone-")
        assert client.get(f"/api/puppets/{draft['id']}").json()["voice"] == voice
        mine = client.get("/api/brain/voice-clones").json()
        assert [c["name"] for c in mine] == [draft["name"]]

        # A puppet deleted while its voice is made leaves no voice behind.
        router.reply = _answer()
        doomed = _drawn_job(client, {"words": "a doomed captain"})["puppet"]

        async def design_then_delete(base: str, description: str) -> tuple[bytes, float]:
            assert client.delete(f"/api/puppets/{doomed['id']}").status_code == 204
            return _wav(14.0), 14.0

        monkeypatch.setattr(vc, "design_sample", design_then_delete)
        lost = client.post(f"/api/puppets/{doomed['id']}/voice/design", json={"description": "x"})
        assert _wait(client, lost.json()["job_id"])["status"] == "failed"
        assert len(client.get("/api/brain/voice-clones").json()) == 1

        # A locked puppet keeps its voice; a gone one is a 404; nothing to make is refused.
        assert client.post("/api/puppets/tom/voice/describe", json={}).status_code == 409
        gone = "00000000-0000-0000-0000-000000000000"
        assert client.post(f"/api/puppets/{gone}/voice/describe", json={}).status_code == 404
        empty = {"description": "   "}
        assert (
            client.post(f"/api/puppets/{draft['id']}/voice/design", json=empty).status_code == 422
        )
        monkeypatch.setattr(puppets_api, "qwen_installed", lambda settings, model_id: False)
        refused = client.post(f"/api/puppets/{draft['id']}/voice/design", json={"description": "x"})
        assert refused.status_code == 503
        # A description the model couldn't write fails the job with a sentence.
        router.reply = "not json"
        failed = client.post(f"/api/puppets/{draft['id']}/voice/describe", json={"idea": "sly"})
        assert _wait(client, failed.json()["job_id"])["status"] == "failed"
        assert router.calls[-1]["user_text"].count("sly") == 1


async def test_only_the_owner_reaches_the_puppets(
    database_url: str,  # noqa: F811
    tmp_path: Path,
) -> None:
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    app.dependency_overrides[current_principal] = lambda: PrincipalInfo(
        id=str(uuid.uuid4()), kind="capability", label="a token"
    )
    with TestClient(app) as client:
        for method, path, body in (
            ("GET", "/api/puppets", None),
            ("GET", "/api/puppets/tom", None),
            ("POST", "/api/puppets/generate", {"words": "a cat"}),
            ("GET", "/api/puppets/jobs/x", None),
            ("PATCH", f"/api/puppets/{uuid.uuid4()}", {"kept": True}),
            ("DELETE", f"/api/puppets/{uuid.uuid4()}", None),
            ("POST", "/api/puppets/tom/say", {"text": "hi"}),
        ):
            got = client.request(method, path, json=body)
            assert got.status_code == 403, (method, path, got.status_code)


class _PaintRender:
    """The image service, faked as the painter's own tests fake it, or refusing."""

    def __init__(self, *, refuse: Exception | None = None) -> None:
        from tests.unit.test_puppet_picture import _Render

        self.refuse, self.inner = refuse, _Render()

    async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
        if self.refuse is not None:
            raise self.refuse
        return await self.inner.render_generate(**kw)

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        return await self.inner.render_edit(**kw)


class _VisionRouter(_Router):
    async def effective_spec(self, task: str, strength: str, **kw: Any) -> tuple[str, str]:
        return "local", "qwen4-35b-a3b-v35-gufo"


async def test_a_puppet_is_painted_in_picture_mode(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    from jbrain.image_gen.render import NoRoomError

    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        app.state.llm_router = _VisionRouter('[{"bbox_2d": [440, 620, 560, 680]}]')
        app.state.image_render = None
        body = {"words": "a fox with big ears", "mode": "picture"}
        # Without an image model it is refused before anything is held.
        assert client.post("/api/puppets/generate", json=body).status_code == 409
        app.state.image_render = _PaintRender()
        assert (
            client.post("/api/puppets/generate", json={**body, "start_from": "tom"}).status_code
            == 422
        )
        made = _drawn_job(client, body)
        assert made["status"] == "done", made
        draft = made["puppet"]
        assert draft["name"] == "Fox with big ears" and draft["rig"].count("<image") == 10
        assert draft["prompt"] == "a fox with big ears" and draft["mouth"]["style"] == "painted"
        assert f'id="{draft["key"]}-mouth"' in draft["svg"]
        # Each step streamed as the job's thinking.
        assert "Painting the face" in made["thinking"] and "Finding the mouth" in made["thinking"]
        # The hold was let go: another can start.
        assert puppet_gen.claim()
        puppet_gen.release()
        # The language model can't redraw a painting; the image model changes it instead.
        redrawn = client.post(
            "/api/puppets/generate", json={"words": "greener", "start_from": draft["id"]}
        )
        assert redrawn.status_code == 422 and "painted" in redrawn.text
        assert puppet_gen.claim()
        puppet_gen.release()
        edit = {"mode": "picture", "start_from": draft["id"]}
        assert client.post("/api/puppets/generate", json=edit).status_code == 422
        stray = {"mode": "picture", "mouth": "ah", "words": "x"}
        assert client.post("/api/puppets/generate", json=stray).status_code == 422
        both = {**edit, "mouth": "ah", "area": [180, 280, 330, 400], "words": "x"}
        assert client.post("/api/puppets/generate", json=both).status_code == 422
        drawn_mouth = {"start_from": "tom", "mouth": "ah", "words": ""}
        refused_mouth = client.post("/api/puppets/generate", json=drawn_mouth)
        assert refused_mouth.status_code == 422 and "painted" in refused_mouth.text
        drawn_base = {**edit, "start_from": "tom", "words": "greener"}
        assert client.post("/api/puppets/generate", json=drawn_base).status_code == 422
        one = _drawn_job(client, {**edit, "mouth": "ah", "words": "show less teeth"})
        assert one["status"] == "done", one
        again = one["puppet"]
        assert again["id"] != draft["id"] and again["name"] == draft["name"]
        assert again["voice"] == draft["voice"] and "mouth-ah" in again["rig"]
        assert client.get(f"/api/puppets/{draft['id']}").json()["rig"] == draft["rig"]
        moved = _drawn_job(client, {**edit, "area": [180, 280, 330, 400]})
        assert moved["status"] == "done", moved
        assert 'y="368"' in moved["puppet"]["rig"]
        hatted = _drawn_job(client, {**edit, "words": "add a red hat"})
        assert hatted["status"] == "done" and "Changing the face" in hatted["thinking"]
        # A box with no room says so as the try's reason.
        app.state.image_render = _PaintRender(refuse=NoRoomError("needs 26 GB, 10 free"))
        refused = _drawn_job(client, body)
        assert refused["status"] == "failed" and "26 GB" in refused["error"]
        assert puppet_gen.claim()
        puppet_gen.release()


async def test_a_waist_up_puppet_is_painted_and_a_head_only_one_given_arms(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    from tests.unit.test_puppet_body import _cutout
    from tests.unit.test_puppet_body import _Render as _BodyRender

    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        app.state.llm_router = _VisionRouter('[{"bbox_2d": [440, 620, 560, 680]}]')
        app.state.image_render = _PaintRender()
        head = _drawn_job(client, {"words": "a man", "mode": "picture"})["puppet"]
        assert client.patch(f"/api/puppets/{head['id']}", json={"kept": True}).status_code == 200
        # A drawing, a photo or a mouth change can't be waist up.
        for wrong in (
            {"words": "a man", "framing": "waist"},
            {"words": "a man", "mode": "picture", "framing": "waist", "photo": "aGk="},
            {"mode": "picture", "framing": "waist", "start_from": head["id"], "mouth": "ah"},
            {"mode": "picture", "framing": "waist", "start_from": head["id"], "words": "x"},
        ):
            assert client.post("/api/puppets/generate", json=wrong).status_code == 422, wrong
        assert puppet_gen.claim()
        puppet_gen.release()
        body = _BodyRender()
        app.state.image_render = body
        import jbrain.video.puppet_picture as picture

        real = picture.cutout_fetcher
        picture.cutout_fetcher = lambda url: _cutout  # type: ignore[assignment]
        try:
            app.state.settings.brain_tts_url = "http://tts"
            waist = _drawn_job(client, {"words": "a man", "mode": "picture", "framing": "waist"})
            assert waist["status"] == "done", waist
            assert 'id="figure"' in waist["puppet"]["rig"] and "pose-wave" in waist["puppet"]["rig"]
            assert "Painting it waving" in waist["thinking"]
            arms = _drawn_job(
                client, {"mode": "picture", "framing": "waist", "start_from": head["id"]}
            )
        finally:
            picture.cutout_fetcher = real  # type: ignore[assignment]
        assert arms["status"] == "done", arms
        given = arms["puppet"]
        # A change of the puppet, with its name and voice, saved over it or as a new one.
        assert given["change_of"] == head["id"] and given["voice"] == head["voice"]
        assert given["motion"]["bob"] == 0
        assert (
            'id="figure"' in given["rig"] and "Painting the rest of the figure" in arms["thinking"]
        )
        again = _drawn_job(
            client, {"mode": "picture", "framing": "waist", "start_from": given["id"]}
        )
        assert again["status"] == "failed" and "already has arms" in again["error"]
        assert puppet_gen.claim()
        puppet_gen.release()


async def test_a_felt_puppet_is_painted_from_a_photo(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    import base64
    import io

    from PIL import Image

    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    app = create_app(
        Settings(secure_cookies=False, database_url=database_url, blob_dir=str(tmp_path))
    )
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        app.state.llm_router = _VisionRouter('[{"bbox_2d": [440, 620, 560, 680]}]')
        app.state.image_render = _PaintRender()
        out = io.BytesIO()
        Image.new("RGB", (64, 48), (90, 60, 40)).save(out, format="JPEG")
        photo = base64.b64encode(out.getvalue()).decode()
        # Nothing to go on, a photo for a drawing, and a photo that isn't base64 are refused.
        assert client.post("/api/puppets/generate", json={"mode": "felt"}).status_code == 422
        drawing = {"words": "x", "photo": photo}
        assert client.post("/api/puppets/generate", json=drawing).status_code == 422
        bad = {"mode": "felt", "photo": "not base64!"}
        assert client.post("/api/puppets/generate", json=bad).status_code == 422
        made = _drawn_job(client, {"mode": "felt", "photo": photo})
        assert made["status"] == "done", made
        draft = made["puppet"]
        assert draft["name"] == "Photo puppet" and draft["mouth"]["style"] == "painted"
        assert "mouth-eh" in draft["rig"] and "mouth-mm" not in draft["rig"]
        assert "Turning the photo into the puppet" in made["thinking"]
        assert puppet_gen.claim()
        puppet_gen.release()
        # A voice for it is grown from who its face shows, not from "Photo puppet", and still
        # after it is renamed.
        renamed = client.patch(f"/api/puppets/{draft['id']}", json={"name": "Nan"})
        assert renamed.status_code == 200
        router = cast(_VisionRouter, app.state.llm_router)
        router.calls.clear()
        router.reply = '{"who": "an old woman", "description": "A bright, quick voice."}'
        asked = client.post(f"/api/puppets/{draft['id']}/voice/describe", json={})
        described = _wait(client, asked.json()["job_id"])
        assert described["status"] == "done" and "Looking at who it is" in described["thinking"]
        read, grown = router.calls[0], router.calls[-1]
        assert read["user_text"] == puppet_picture.WHO_ASK
        assert "an old woman" in grown["user_text"] and "Nan" in grown["user_text"]
        # The owner's own idea is grown from as it is, with no read.
        router.calls.clear()
        own = client.post(f"/api/puppets/{draft['id']}/voice/describe", json={"idea": "sly"})
        assert _wait(client, own.json()["job_id"])["status"] == "done"
        assert all(c["user_text"] != puppet_picture.WHO_ASK for c in router.calls)
        # A read that breaks leaves the voice grown from the name.
        router.calls.clear()
        real = router.complete

        async def broken(task: str, **kw: Any) -> Any:
            if kw.get("user_text") == puppet_picture.WHO_ASK:
                raise RuntimeError("the vision model fell over")
            return await real(task, **kw)

        router.complete = broken  # type: ignore[method-assign]
        fell = client.post(f"/api/puppets/{draft['id']}/voice/describe", json={})
        assert _wait(client, fell.json()["job_id"])["status"] == "done"
        router.complete = real  # type: ignore[method-assign]
        cartoon = _drawn_job(client, {"mode": "cartoon", "words": "a dog"})
        assert cartoon["status"] == "done" and "mouth-fv" in cartoon["puppet"]["rig"], cartoon
        assert puppet_gen.claim()
        puppet_gen.release()
        comic = _drawn_job(client, {"mode": "comic", "words": "a hero"})
        assert comic["status"] == "done" and "mouth-fv" in comic["puppet"]["rig"], comic
        assert puppet_gen.claim()
        puppet_gen.release()


async def test_a_painting_asks_the_speech_service_for_its_cutout(
    database_url: str,  # noqa: F811
    maker: async_sessionmaker,  # noqa: F811
    tmp_path: Path,
) -> None:
    """With a speech service set, the cutout is asked for first; one that can't be reached
    leaves the painting to the screen, and the puppet is still made."""
    key = await service.rotate_owner_key(SqlAuthRepo(maker))
    settings = Settings(
        secure_cookies=False,
        database_url=database_url,
        blob_dir=str(tmp_path),
        brain_tts_url="http://127.0.0.1:9",
    )
    app = create_app(settings)
    with TestClient(app) as client:
        login = client.post("/api/auth/session", json={"owner_key": key, "device_label": "t"})
        assert login.status_code < 300, login.text
        app.state.llm_router = _VisionRouter('[{"bbox_2d": [440, 620, 560, 680]}]')
        app.state.image_render = _PaintRender()
        made = _drawn_job(client, {"words": "a fox with big ears", "mode": "picture"})
        assert made["status"] == "done", made
        assert "Taking the background off" in made["thinking"]
        assert "screen to cut out" in made["thinking"]
        assert puppet_gen.claim()
        puppet_gen.release()
