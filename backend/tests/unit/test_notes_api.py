"""Notes API surface with a fake repo and a real (tmp-dir) blob store."""

import asyncio
import dataclasses
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from jbrain.auth import keys
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.notes.service import (
    AttachmentInfo,
    ClarificationInfo,
    ClarificationsAltered,
    ExtractInfo,
    NoteInfo,
    NoteUpdate,
    UnknownDomain,
)
from jbrain.storage import FsBlobStore
from tests.unit.fakes import FakeAuthRepo, FakePrincipal

KNOWN_DOMAINS = {"general", "health", "finance", "location"}


@dataclass
class FakeJobQueue:
    enqueued: list[tuple[str, dict]] = field(default_factory=list)
    # (kind, payload_field, value) triples the queue reports as in flight.
    active: set[tuple[str, str, str]] = field(default_factory=set)
    # Note ids the queue reports as having outstanding ocr_attachment work.
    active_ocr_notes: set[str] = field(default_factory=set)

    async def enqueue(self, ctx: SessionContext, kind: str, payload: dict) -> str:
        self.enqueued.append((kind, payload))
        return str(uuid.uuid4())

    async def has_active(
        self,
        ctx: SessionContext,
        kind: str,
        *,
        payload_field: str,
        value: str,
        statuses: tuple[str, ...] = ("queued", "running"),
    ) -> bool:
        return (kind, payload_field, value) in self.active

    async def has_active_ocr_for_note(self, ctx: SessionContext, note_id: str) -> bool:
        return note_id in self.active_ocr_notes

    async def has_active_analysis(self, ctx: SessionContext, note_id: str) -> bool:
        return ("integrate_note", "note_id", note_id) in self.active


@pytest.fixture(autouse=True)
def no_live_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    """The re-run route's second refusal reads `app.note_conversations`, and these tests
    run against no database. Held at "no live thread" so every case below is about the
    branch it names; the refusal itself is asserted by overriding this."""
    import jbrain.api.notes as notes_api

    async def _none(*_a: object, **_k: object) -> str | None:
        return None

    monkeypatch.setattr(notes_api, "_live_conversation", _none)


@dataclass
class FakeNotesRepo:
    notes: list[NoteInfo] = field(default_factory=list)
    extracts: dict[str, list[ExtractInfo]] = field(default_factory=dict)
    # note_id -> its D6 clarification blocks, for the eraser routes.
    clarifications: dict[str, list[ClarificationInfo]] = field(default_factory=dict)
    # Records the attachment-intent hint each create carried, for plumbing assertions
    # (NoteInfo is capture-input, not serialized output, so the count lives here).
    attachments_expected: list[int] = field(default_factory=list)

    async def create_note(
        self,
        ctx: SessionContext,
        *,
        client_id: str,
        domain: str,
        destination: str | None,
        body: str,
        created_at: datetime | None = None,
        tz_offset_minutes: int | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
        accuracy_m: float | None = None,
        attachments_expected: int = 0,
    ) -> tuple[NoteInfo, bool]:
        if domain not in KNOWN_DOMAINS:
            raise UnknownDomain(domain)
        for n in self.notes:
            if n.client_id == client_id:
                return n, False
        self.attachments_expected.append(attachments_expected)
        note = NoteInfo(
            id=str(uuid.uuid4()),
            client_id=client_id,
            domain=domain,
            destination=destination,
            body=body,
            created_at=created_at or datetime.now(UTC) + timedelta(seconds=len(self.notes)),
            tz_offset_minutes=tz_offset_minutes,
            latitude=latitude,
            longitude=longitude,
            accuracy_m=accuracy_m,
        )
        self.notes.append(note)
        return note, True

    async def update_note(
        self, ctx: SessionContext, note_id: str, changes: NoteUpdate
    ) -> NoteInfo | None:
        if changes.domain is not None and changes.domain not in KNOWN_DOMAINS:
            raise UnknownDomain(changes.domain)
        # The real repo raises this when the PATCH body is not the note's composed text
        # with its D6 clarification blocks intact; the marker stands in for that here.
        if changes.body is not None and "MANGLED-BLOCKS" in changes.body:
            raise ClarificationsAltered(note_id)
        for i, n in enumerate(self.notes):
            if n.id == note_id:
                updated = dataclasses.replace(
                    n,
                    body=changes.body if changes.body is not None else n.body,
                    domain=changes.domain if changes.domain is not None else n.domain,
                    destination=None
                    if changes.clear_destination
                    else changes.destination
                    if changes.destination is not None
                    else n.destination,
                    ingest_state="pending",
                )
                self.notes[i] = updated
                return updated
        return None

    async def delete_note(self, ctx: SessionContext, note_id: str) -> bool:
        before = len(self.notes)
        self.notes = [n for n in self.notes if n.id != note_id]
        return len(self.notes) < before

    async def set_hidden(self, ctx: SessionContext, note_id: str, hidden: bool) -> bool:
        for i, n in enumerate(self.notes):
            if n.id == note_id:
                self.notes[i] = dataclasses.replace(n, hidden=hidden)
                return True
        return False

    async def list_notes(
        self, ctx: SessionContext, *, limit: int, before: datetime | None
    ) -> list[NoteInfo]:
        rows = sorted(
            (n for n in self.notes if not n.hidden), key=lambda n: n.created_at, reverse=True
        )
        if before is not None:
            rows = [n for n in rows if n.created_at < before]
        return rows[:limit]

    async def get_note(self, ctx: SessionContext, note_id: str) -> NoteInfo | None:
        for n in self.notes:
            if n.id == note_id:
                return n
        return None

    async def add_attachment(
        self,
        ctx: SessionContext,
        *,
        note_id: str,
        sha256: str,
        filename: str,
        media_type: str,
        size_bytes: int,
    ) -> AttachmentInfo | None:
        for n in self.notes:
            if n.id == note_id:
                info = AttachmentInfo(
                    id=str(uuid.uuid4()),
                    filename=filename,
                    media_type=media_type,
                    size_bytes=size_bytes,
                    sha256=sha256,
                )
                n.attachments.append(info)
                return info
        return None

    async def get_attachment(
        self, ctx: SessionContext, attachment_id: str
    ) -> AttachmentInfo | None:
        for n in self.notes:
            for a in n.attachments:
                if a.id == attachment_id:
                    return a
        return None

    async def remove_attachment(self, ctx: SessionContext, attachment_id: str) -> str | None:
        for n in self.notes:
            for a in n.attachments:
                if a.id == attachment_id:
                    n.attachments.remove(a)
                    return n.id
        return None

    async def list_extracts(
        self, ctx: SessionContext, attachment_id: str
    ) -> list[ExtractInfo] | None:
        if await self.get_attachment(ctx, attachment_id) is None:
            return None
        return self.extracts.get(attachment_id, [])

    async def list_clarifications(
        self, ctx: SessionContext, note_id: str
    ) -> list[ClarificationInfo] | None:
        if await self.get_note(ctx, note_id) is None:
            return None
        return list(self.clarifications.get(note_id, []))

    async def delete_clarification(
        self, ctx: SessionContext, note_id: str, clarification_id: str
    ) -> NoteInfo | None:
        blocks = self.clarifications.get(note_id, [])
        kept = [b for b in blocks if b.id != clarification_id]
        if len(kept) == len(blocks):
            return None
        self.clarifications[note_id] = kept
        return await self.get_note(ctx, note_id)


@pytest.fixture
def client(tmp_path: Path) -> Iterator[tuple[TestClient, FakeNotesRepo, FakeJobQueue]]:
    settings = Settings(
        secure_cookies=False,
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        blob_dir=str(tmp_path),
    )
    app = create_app(settings)
    repo = FakeNotesRepo()
    auth_repo = FakeAuthRepo()
    jobs = FakeJobQueue()
    with TestClient(app) as test_client:
        app.state.auth_repo = auth_repo
        app.state.notes_repo = repo
        app.state.blob_store = FsBlobStore(tmp_path)
        app.state.job_queue = jobs
        key = asyncio.run(auth_service.rotate_owner_key(auth_repo))
        assert (
            test_client.post(
                "/api/auth/session", json={"owner_key": key, "device_label": "t"}
            ).status_code
            == 204
        )
        yield test_client, repo, jobs


def test_notes_require_auth(tmp_path: Path) -> None:
    settings = Settings(
        secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none"
    )
    app = create_app(settings)
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get("/api/notes").status_code == 401
        assert anon.post("/api/notes", json={"client_id": "x", "body": "y"}).status_code == 401


def test_create_note_is_idempotent_on_client_id(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _repo, _jobs = client
    payload = {"client_id": "abc", "domain": "general", "body": "hello"}
    first = c.post("/api/notes", json=payload)
    second = c.post("/api/notes", json=payload)
    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["id"] == second.json()["id"]


def test_create_note_persists_client_capture_time_and_offset(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    # Bug 2: the offline outbox sends its own capture instant + UTC offset so
    # the extraction anchor is the note's local time, not server flush time.
    c, repo, _ = client
    resp = c.post(
        "/api/notes",
        json={
            "client_id": "tz1",
            "body": "evening note",
            "created_at": "2026-06-10T17:11:00-07:00",
            "tz_offset_minutes": -420,
        },
    )
    assert resp.status_code == 201
    out = resp.json()
    assert out["tz_offset_minutes"] == -420
    assert out["created_at"].startswith("2026-06-10T17:11:00")
    assert repo.notes[0].tz_offset_minutes == -420


def test_create_note_rejects_unknown_domain(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    resp = c.post("/api/notes", json={"client_id": "x", "domain": "nope", "body": "y"})
    assert resp.status_code == 400


def test_create_note_forwards_attachment_intent_hint(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    # The capture race fix: the client declares how many attachments follow so
    # ingest defers integration until they land. Absent = 0 (integrate now).
    c, repo, _ = client
    c.post(
        "/api/notes",
        json={"client_id": "hint1", "body": "photo coming", "attachments_expected": 2},
    )
    assert repo.attachments_expected == [2]
    c.post("/api/notes", json={"client_id": "hint2", "body": "plain"})
    assert repo.attachments_expected == [2, 0]
    # Out-of-range is rejected (the Field bounds), never silently stored.
    assert (
        c.post(
            "/api/notes", json={"client_id": "hint3", "body": "x", "attachments_expected": -1}
        ).status_code
        == 422
    )


def test_list_notes_pagination(client: tuple[TestClient, FakeNotesRepo, FakeJobQueue]) -> None:
    c, _, _ = client
    for i in range(5):
        c.post("/api/notes", json={"client_id": f"n{i}", "body": f"note {i}"})
    page = c.get("/api/notes", params={"limit": 3}).json()
    assert len(page["notes"]) == 3
    assert page["next_cursor"] is not None
    rest = c.get("/api/notes", params={"limit": 3, "before": page["next_cursor"]}).json()
    assert len(rest["notes"]) == 2
    assert rest["next_cursor"] is None
    bodies = [n["body"] for n in page["notes"] + rest["notes"]]
    assert bodies == [f"note {i}" for i in (4, 3, 2, 1, 0)]


def test_attachment_upload_and_download_roundtrip(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    note = c.post("/api/notes", json={"client_id": "a1", "body": "with file"}).json()
    up = c.post(
        f"/api/notes/{note['id']}/attachments",
        files={"file": ("lab.pdf", b"%PDF-fake", "application/pdf")},
    )
    assert up.status_code == 201
    att = up.json()
    assert att["filename"] == "lab.pdf"

    down = c.get(f"/api/attachments/{att['id']}")
    assert down.status_code == 200
    assert down.content == b"%PDF-fake"
    assert down.headers["content-type"].startswith("application/pdf")

    listed = c.get("/api/notes").json()["notes"][0]
    assert listed["attachments"][0]["filename"] == "lab.pdf"


def test_get_note_by_id(client: tuple[TestClient, FakeNotesRepo, FakeJobQueue]) -> None:
    c, _, _ = client
    created = c.post("/api/notes", json={"client_id": "g1", "body": "fetch me"}).json()
    got = c.get(f"/api/notes/{created['id']}")
    assert got.status_code == 200
    assert got.json()["body"] == "fetch me"
    assert c.get(f"/api/notes/{uuid.uuid4()}").status_code == 404


def test_attachment_to_missing_note_404(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    resp = c.post(
        f"/api/notes/{uuid.uuid4()}/attachments", files={"file": ("x.txt", b"x", "text/plain")}
    )
    assert resp.status_code == 404


def _files(root: Path) -> set[Path]:
    return {p for p in root.rglob("*") if p.is_file()}


def test_an_upload_to_an_invisible_note_stores_no_blob(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue], tmp_path: Path
) -> None:
    # The note is resolved before the blob is written; a refused upload left the bytes
    # orphaned on disk.
    c, _, _ = client
    before = _files(tmp_path)
    resp = c.post(
        f"/api/notes/{uuid.uuid4()}/attachments",
        files={"file": ("x.txt", b"never stored", "text/plain")},
    )
    assert resp.status_code == 404
    assert _files(tmp_path) == before


@pytest.mark.parametrize("kind", ["device_key", "jcode_share_link", "intake_link"])
def test_a_non_owner_session_cannot_upload_and_stores_no_blob(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue], tmp_path: Path, kind: str
) -> None:
    c, _, _ = client
    note = c.post("/api/notes", json={"client_id": f"up-{kind}", "body": "x"}).json()
    before = _files(tmp_path)
    auth_repo = cast(FakeAuthRepo, cast(FastAPI, c.app).state.auth_repo)
    auth_repo.principals.append(FakePrincipal(id="p-x", kind=kind, key_hash="k", label="x"))
    asyncio.run(auth_repo.create_session("p-x", keys.hash_token("tok-x"), "x"))
    resp = c.post(
        f"/api/notes/{note['id']}/attachments",
        files={"file": ("x.txt", b"never stored", "text/plain")},
        headers={"cookie": "jbrain_session=tok-x"},
    )
    assert resp.status_code == 403
    assert _files(tmp_path) == before


def test_remove_attachment_reingests_note(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _repo, jobs = client
    note = c.post("/api/notes", json={"client_id": "ra1", "body": "with file"}).json()
    att = c.post(
        f"/api/notes/{note['id']}/attachments",
        files={"file": ("x.txt", b"x", "text/plain")},
    ).json()
    jobs.enqueued.clear()

    assert c.delete(f"/api/attachments/{att['id']}").status_code == 204
    assert ("ingest_note", {"note_id": note["id"]}) in jobs.enqueued
    assert c.get(f"/api/attachments/{att['id']}").status_code == 404
    assert c.delete(f"/api/attachments/{uuid.uuid4()}").status_code == 404


def test_download_missing_attachment_404(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    assert c.get(f"/api/attachments/{uuid.uuid4()}").status_code == 404


def test_note_responses_expose_ingest_state(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    created = c.post("/api/notes", json={"client_id": "s1", "body": "state"}).json()
    assert created["ingest_state"] == "pending"
    listed = c.get("/api/notes").json()["notes"][0]
    assert listed["ingest_state"] == "pending"


def test_note_responses_expose_analyzed(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, repo, _ = client
    # Fresh notes can't have an analysis row yet: create + list say so.
    created = c.post("/api/notes", json={"client_id": "an1", "body": "analyze me"}).json()
    assert created["analyzed"] is False
    assert c.get("/api/notes").json()["notes"][0]["analyzed"] is False

    # Once the integrate_note job lands its note_analysis row, every read path
    # (list, single note, PATCH echo) carries analyzed=true.
    repo.notes[0] = dataclasses.replace(repo.notes[0], analyzed=True)
    assert c.get("/api/notes").json()["notes"][0]["analyzed"] is True
    assert c.get(f"/api/notes/{created['id']}").json()["analyzed"] is True
    patched = c.patch(f"/api/notes/{created['id']}", json={"body": "edited"}).json()
    assert patched["analyzed"] is True


def test_note_responses_expose_provenance(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, repo, _ = client
    # A captured note defaults to human provenance on every read path.
    created = c.post("/api/notes", json={"client_id": "pv1", "body": "mine"}).json()
    assert created["provenance"] == "human"
    assert c.get("/api/notes").json()["notes"][0]["provenance"] == "human"

    # An agent-authored note (enacted from a Proposal) carries provenance="agent"
    # — the stream's "assistant" tag reads this, not the body.
    repo.notes[0] = dataclasses.replace(repo.notes[0], provenance="agent")
    assert c.get("/api/notes").json()["notes"][0]["provenance"] == "agent"
    assert c.get(f"/api/notes/{created['id']}").json()["provenance"] == "agent"


def test_create_note_emits_a_single_ingest_event_and_no_direct_enqueue(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # W2·C cutover: create_note no longer enqueues ingest_note directly — it emits a
    # note.created event the engine dispatcher drives to the ingest pipeline. Assert:
    # (1) NO direct ingest enqueue, (2) exactly one note.created event emitted on a
    # fresh insert, (3) the idempotent retry emits nothing more, (4) the event payload
    # carries the id only, never note content.
    from jbrain.api import notes as notes_api

    emitted: list[dict] = []

    async def fake_emit(maker, ctx, **kw):  # noqa: ANN001, ANN202
        emitted.append(kw)
        return "ev-1"

    monkeypatch.setattr(notes_api.wf_events, "emit_event", fake_emit)

    c, _, jobs = client
    payload = {"client_id": "q1", "body": "index me"}
    note = c.post("/api/notes", json=payload).json()
    c.post("/api/notes", json=payload)  # idempotent retry must not re-emit

    # The engine owns ingestion now: no ingest_note enqueued straight from the API.
    assert jobs.enqueued == []
    # Exactly one note.created event, carrying the id only (never the body).
    assert len(emitted) == 1
    assert emitted[0]["type"] == notes_api.wf_events.NOTE_CREATED
    assert emitted[0]["payload"] == {"note_id": note["id"]}
    assert "index me" not in str(emitted)


def test_attachment_upload_enqueues_reingestion(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    note = c.post("/api/notes", json={"client_id": "q2", "body": "n"}).json()
    jobs.enqueued.clear()
    up = c.post(
        f"/api/notes/{note['id']}/attachments",
        files={"file": ("a.txt", b"text", "text/plain")},
    )
    assert up.status_code == 201
    assert jobs.enqueued == [("ingest_note", {"note_id": note["id"]})]


def test_patch_note_updates_fields_and_reingests(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    note = c.post(
        "/api/notes", json={"client_id": "p1", "body": "old", "destination": "Inbox"}
    ).json()
    jobs.enqueued.clear()
    resp = c.patch(f"/api/notes/{note['id']}", json={"body": "new", "domain": "health"})
    assert resp.status_code == 200
    updated = resp.json()
    assert updated["body"] == "new"
    assert updated["domain"] == "health"
    assert updated["destination"] == "Inbox"  # untouched fields survive
    assert updated["ingest_state"] == "pending"  # edit invalidates the index
    assert jobs.enqueued == [("ingest_note", {"note_id": note["id"]})]


def test_patch_note_can_clear_destination(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    note = c.post(
        "/api/notes", json={"client_id": "p2", "body": "b", "destination": "Inbox"}
    ).json()
    cleared = c.patch(f"/api/notes/{note['id']}", json={"destination": None}).json()
    assert cleared["destination"] is None
    # Omitting the key leaves whatever is there.
    untouched = c.patch(f"/api/notes/{note['id']}", json={"body": "c"}).json()
    assert untouched["destination"] is None


def test_patch_note_unknown_domain_400(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    note = c.post("/api/notes", json={"client_id": "p3", "body": "b"}).json()
    assert c.patch(f"/api/notes/{note['id']}", json={"domain": "nope"}).status_code == 400


def test_patch_that_mangles_clarification_blocks_409s_and_reingests_nothing(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    """Nothing is written and no re-ingest is queued: the composed text the editor sent
    back did not end in the note's own blocks, and both other readings of that string
    lose data (store it and the blocks double; cut at the marker and a body that merely
    contains the marker is truncated)."""
    c, _, jobs = client
    note = c.post("/api/notes", json={"client_id": "p9", "body": "b"}).json()
    jobs.enqueued.clear()
    resp = c.patch(f"/api/notes/{note['id']}", json={"body": "MANGLED-BLOCKS"})
    assert resp.status_code == 409
    assert jobs.enqueued == []


def test_patch_missing_note_404(client: tuple[TestClient, FakeNotesRepo, FakeJobQueue]) -> None:
    c, _, jobs = client
    jobs.enqueued.clear()
    assert c.patch(f"/api/notes/{uuid.uuid4()}", json={"body": "x"}).status_code == 404
    assert jobs.enqueued == []  # no re-ingest for a note we couldn't touch


def test_delete_note_204_then_404(client: tuple[TestClient, FakeNotesRepo, FakeJobQueue]) -> None:
    c, _, _ = client
    note = c.post("/api/notes", json={"client_id": "d1", "body": "bye"}).json()
    assert c.delete(f"/api/notes/{note['id']}").status_code == 204
    assert all(n["id"] != note["id"] for n in c.get("/api/notes").json()["notes"])
    assert c.delete(f"/api/notes/{note['id']}").status_code == 404


def test_hide_drops_note_from_stream_then_unhide_restores(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    note = c.post("/api/notes", json={"client_id": "h1", "body": "keep but hide"}).json()
    assert note["hidden"] is False
    jobs.enqueued.clear()

    assert c.post(f"/api/notes/{note['id']}/hide").status_code == 204
    # Gone from the stream, but not re-ingested (visibility ≠ content change).
    assert all(n["id"] != note["id"] for n in c.get("/api/notes").json()["notes"])
    assert jobs.enqueued == []
    # Still directly fetchable — the note is searchable, just not streamed.
    assert c.get(f"/api/notes/{note['id']}").json()["hidden"] is True

    assert c.post(f"/api/notes/{note['id']}/unhide").status_code == 204
    assert any(n["id"] == note["id"] for n in c.get("/api/notes").json()["notes"])


def test_hide_unhide_missing_note_404(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    assert c.post(f"/api/notes/{uuid.uuid4()}/hide").status_code == 404
    assert c.post(f"/api/notes/{uuid.uuid4()}/unhide").status_code == 404


def test_note_out_strips_location_for_non_owner() -> None:
    # The serializer is the SOLE defense for note GPS (it rides note rows across
    # all domains, so the domain RLS firewall doesn't gate it).
    from jbrain.api.notes import note_out

    n = NoteInfo(
        id="n1",
        client_id="c1",
        domain="general",
        destination=None,
        body="here",
        created_at=datetime.now(UTC),
        tz_offset_minutes=None,
        latitude=47.6,
        longitude=-122.3,
        accuracy_m=10.0,
    )
    owner_view = note_out(n, include_location=True)
    assert (owner_view.latitude, owner_view.longitude, owner_view.accuracy_m) == (
        47.6,
        -122.3,
        10.0,
    )
    scoped_view = note_out(n, include_location=False)
    assert scoped_view.latitude is None
    assert scoped_view.longitude is None
    assert scoped_view.accuracy_m is None


def test_non_owner_principals_never_reach_a_note_read(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    """Note GPS rides every domain, so the serializer strips it for non-owners
    (`test_note_out_strips_location_for_non_owner`); the router's owner gate now refuses
    such a principal before any read path runs at all."""
    from jbrain.api.deps import current_principal

    c, _, _ = client
    created = c.post(
        "/api/notes",
        json={"client_id": "locx", "body": "here", "latitude": 47.6, "longitude": -122.3},
    ).json()
    assert created["latitude"] == 47.6  # owner sees it on write

    app = cast(FastAPI, c.app)
    app.dependency_overrides[current_principal] = lambda: auth_service.PrincipalInfo(
        id="cap-1", kind="capability_token", label="scoped"
    )
    try:
        assert c.get(f"/api/notes/{created['id']}").status_code == 403
        assert c.get("/api/notes").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_create_note_stores_location_verbatim(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    created = c.post(
        "/api/notes",
        json={
            "client_id": "loc1",
            "body": "here",
            "latitude": 47.6097,
            "longitude": -122.3331,
            "accuracy_m": 12.5,
        },
    ).json()
    assert (created["latitude"], created["longitude"], created["accuracy_m"]) == (
        47.6097,
        -122.3331,
        12.5,
    )
    # Location is optional and defaults to absent.
    bare = c.post("/api/notes", json={"client_id": "loc2", "body": "nowhere"}).json()
    assert bare["latitude"] is None and bare["longitude"] is None and bare["accuracy_m"] is None


@pytest.mark.parametrize(
    "patch",
    [
        {"latitude": 91},
        {"latitude": -90.5},
        {"longitude": 180.1},
        {"longitude": -181},
        {"accuracy_m": -1},
    ],
)
def test_create_note_rejects_out_of_range_location(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue], patch: dict
) -> None:
    c, _, _ = client
    payload = {"client_id": "locbad", "body": "x", "latitude": 0, "longitude": 0, **patch}
    assert c.post("/api/notes", json=payload).status_code == 422


def test_failed_attachment_upload_does_not_enqueue(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    jobs.enqueued.clear()
    resp = c.post(
        f"/api/notes/{uuid.uuid4()}/attachments", files={"file": ("x.txt", b"x", "text/plain")}
    )
    assert resp.status_code == 404
    assert jobs.enqueued == []


def _upload_image(c: TestClient, client_id: str = "img1") -> tuple[str, str]:
    note = c.post("/api/notes", json={"client_id": client_id, "body": "photo"}).json()
    att = c.post(
        f"/api/notes/{note['id']}/attachments",
        files={"file": ("receipt.png", b"\x89PNG fake", "image/png")},
    ).json()
    return note["id"], att["id"]


def test_extracts_endpoint_serves_the_vision_cache(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, repo, _ = client
    _, att_id = _upload_image(c)
    # Empty cache reads as an empty list, not a 404 — the row exists.
    assert c.get(f"/api/attachments/{att_id}/extracts").json() == {"extracts": []}

    when = datetime(2026, 6, 11, 9, 0, tzinfo=UTC)
    repo.extracts[att_id] = [
        ExtractInfo(
            kind="ocr",
            text="Total: $41.20",
            tool="local:test-model",
            confidence=0.7,
            created_at=when,
        ),
        ExtractInfo(
            kind="caption",
            text="A crumpled receipt.",
            tool="local:test-model",
            confidence=0.6,
            created_at=when,
        ),
    ]
    out = c.get(f"/api/attachments/{att_id}/extracts").json()
    assert [(e["kind"], e["text"], e["tool"], e["confidence"]) for e in out["extracts"]] == [
        ("ocr", "Total: $41.20", "local:test-model", 0.7),
        ("caption", "A crumpled receipt.", "local:test-model", 0.6),
    ]
    assert out["extracts"][0]["created_at"].startswith("2026-06-11")

    assert c.get(f"/api/attachments/{uuid.uuid4()}/extracts").status_code == 404


def test_analyze_attachment_enqueues_a_full_mode_job(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    _, att_id = _upload_image(c)
    jobs.enqueued.clear()

    resp = c.post(f"/api/attachments/{att_id}/analyze")
    assert resp.status_code == 202
    assert resp.json()["job_id"]
    # The override rides the payload: full analysis regardless of the setting.
    assert jobs.enqueued == [("ocr_attachment", {"attachment_id": att_id, "mode": "full"})]


def _indexed_note(c: TestClient, repo: FakeNotesRepo, client_id: str = "rn1") -> str:
    note = c.post("/api/notes", json={"client_id": client_id, "body": "re-run me"}).json()
    for i, n in enumerate(repo.notes):
        if n.id == note["id"]:
            repo.notes[i] = dataclasses.replace(n, ingest_state="indexed")
    return note["id"]


def test_analyze_note_enqueues_the_note_conversation(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    """The PWA's re-run button, repointed in R3 with the `integration_state` flip.

    `note_converse` and not `integrate_note`: the conversation is what writes that state
    now, so a re-run of the analyzer would move the graph without moving the column the
    stream chip and the integration reconciler read — and would aim the owner's only
    no-terminal re-analysis lever at a producer the next wave deletes (CLAUDE.md #10)."""
    c, repo, jobs = client
    note_id = _indexed_note(c, repo)
    jobs.enqueued.clear()

    resp = c.post(f"/api/notes/{note_id}/analyze")
    assert resp.status_code == 202
    assert resp.json()["job_id"]
    # A plain note_converse job — no special re-run kind, no mode payload.
    assert jobs.enqueued == [("note_converse", {"note_id": note_id})]


def test_analyze_note_404_unknown(client: tuple[TestClient, FakeNotesRepo, FakeJobQueue]) -> None:
    c, _, jobs = client
    jobs.enqueued.clear()
    assert c.post(f"/api/notes/{uuid.uuid4()}/analyze").status_code == 404
    assert jobs.enqueued == []


def test_analyze_note_409_when_analysis_in_flight(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, repo, jobs = client
    note_id = _indexed_note(c, repo)
    jobs.active.add(("note_converse", "note_id", note_id))
    jobs.enqueued.clear()

    resp = c.post(f"/api/notes/{note_id}/analyze")
    assert resp.status_code == 409
    assert "already queued" in resp.json()["detail"]
    assert jobs.enqueued == []


def test_the_thread_route_hands_back_the_notes_conversation_whatever_state(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The note screen's door into a thread nobody is waiting on (O16).

    Deliberately NOT the live-thread lookup beside it: the thread the owner needs when he
    has something to add is the SETTLED one — the pass finished, it recorded a pile of
    facts, one is wrong, and nothing is asking him anything — and that is exactly the
    thread `live_for_note` answers None for. Until this route the only door was a stream
    row's ask chip, which appears only while a thread WAITS, so the moment he most wants to
    speak was the moment there was nowhere to speak (CLAUDE.md #10)."""
    import jbrain.api.notes as notes_api
    from jbrain.models.note_conversation import NoteThread

    c, repo, _ = client
    note_id = _indexed_note(c, repo)

    moved = datetime(2026, 9, 15, 8, 5, tzinfo=UTC)

    async def _settled(*_a: object, **_k: object) -> NoteThread:
        return NoteThread(
            session_id="sess-note", agent="note_ingest", state="settled", updated_at=moved
        )

    monkeypatch.setattr(notes_api, "_note_thread", _settled)
    body = c.get(f"/api/notes/{note_id}/thread").json()
    assert body == {
        "session_id": "sess-note",
        "agent": "note_ingest",
        "state": "settled",
        # The stamp the note screen polls on. `state` alone cannot tell it a whole pass
        # ran between two polls (settled -> running -> settled reads `settled` both
        # times), so the route has to carry when the thread last moved.
        # Pydantic's `Z` form, not `isoformat`'s `+00:00`. Spelled literally because the
        # PWA compares this as an opaque STRING — a same-instant change of spelling would
        # read as a thread that moved, and reload the transcript on every poll.
        "updated_at": "2026-09-15T08:05:00Z",
    }


def test_the_thread_route_is_null_for_a_note_with_no_conversation(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Null, not 404: "this note has no thread" is an ordinary state of an ordinary note
    (captured seconds ago, ingest still pending), and the screen hides the affordance
    rather than showing an error. A note that does not exist — or one outside this
    principal's scopes, which reads the same through the notes repo — is still a 404."""
    import jbrain.api.notes as notes_api

    c, repo, _ = client
    note_id = _indexed_note(c, repo)

    async def _none(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(notes_api, "_note_thread", _none)
    assert c.get(f"/api/notes/{note_id}/thread").json() is None
    assert c.get(f"/api/notes/{uuid.uuid4()}/thread").status_code == 404


def test_analyze_note_409_when_the_notes_thread_is_already_live(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refusal that has no job behind it, and the reason it is worth a database read.

    `note_converse` declines outright for a note that already has a live thread
    (`already_live`), so without this the owner taps re-run, gets a 202 and a job id, and
    nothing whatever happens — including on a thread parked on a question he has not
    answered, where re-reading is not what he wants anyway. A silent no-op is the failure
    CLAUDE.md #10 exists to stop, and it would look exactly like a working button."""
    import jbrain.api.notes as notes_api

    c, repo, jobs = client
    note_id = _indexed_note(c, repo)
    jobs.enqueued.clear()

    async def _live(*_a: object, **_k: object) -> str | None:
        return "running"

    monkeypatch.setattr(notes_api, "_live_conversation", _live)
    resp = c.post(f"/api/notes/{note_id}/analyze")
    assert resp.status_code == 409
    assert "already queued" in resp.json()["detail"]
    assert jobs.enqueued == []


def test_analyze_note_409_on_a_waiting_thread_says_it_is_waiting_on_him(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same refusal, and a different sentence, because the generic one is FALSE here.

    A thread parked on `ask_owner` has nothing queued and nothing running: it is waiting
    on HIM, in the note's own conversation, and that is the one live state he can do
    something about. Telling him "analysis already queued or running" sends him back to a
    button that will keep refusing — the silent-dead-end failure CLAUDE.md #10 exists to
    stop, wearing a 409."""
    import jbrain.api.notes as notes_api

    c, repo, jobs = client
    note_id = _indexed_note(c, repo)
    jobs.enqueued.clear()

    async def _waiting(*_a: object, **_k: object) -> str | None:
        return "waiting_on_owner"

    monkeypatch.setattr(notes_api, "_live_conversation", _waiting)
    resp = c.post(f"/api/notes/{note_id}/analyze")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert "waiting on your answer" in detail
    assert "queued" not in detail
    assert jobs.enqueued == []


def test_analyze_note_409_while_pipeline_owns_sequencing(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, repo, jobs = client
    # Fresh notes are ingest_state='pending': the pipeline will analyze anyway.
    note = c.post("/api/notes", json={"client_id": "rn-pend", "body": "still ingesting"}).json()
    jobs.enqueued.clear()
    resp = c.post(f"/api/notes/{note['id']}/analyze")
    assert resp.status_code == 409
    assert "analysis will run automatically" in resp.json()["detail"]

    # Indexed but with OCR outstanding: same refusal — the gate sequences it.
    note_id = _indexed_note(c, repo, client_id="rn-ocr")
    jobs.active_ocr_notes.add(note_id)
    jobs.enqueued.clear()
    resp = c.post(f"/api/notes/{note_id}/analyze")
    assert resp.status_code == 409
    assert "analysis will run automatically" in resp.json()["detail"]
    assert jobs.enqueued == []


def test_analyze_attachment_404_unknown_409_in_flight(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, jobs = client
    assert c.post(f"/api/attachments/{uuid.uuid4()}/analyze").status_code == 404

    _, att_id = _upload_image(c)
    jobs.active.add(("ocr_attachment", "attachment_id", att_id))
    jobs.enqueued.clear()
    assert c.post(f"/api/attachments/{att_id}/analyze").status_code == 409
    assert jobs.enqueued == []  # the duplicate guard never double-enqueues


def test_the_clarification_eraser_is_owner_only_on_both_verbs(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    """W2 recorded the limit before either route existed: `append_clarification` enqueues
    its own `ingest_note` and `app.jobs` is `is_owner()` RLS, so a capability-token
    caller gets a raw `ProgrammingError` rather than a refusal — "so W3 must not offer
    this behind a token-authenticated surface".

    Under `PrincipalDep` it did. The DELETE was fail-closed only by accident, as a 500
    instead of a 403; the GET had no backstop at all and let an intake-link principal
    enumerate Jeff's question-and-answer pairs for any note in its scope. A clarification
    is his own words about a health or finance note.
    """
    from jbrain.api.deps import current_principal

    c, repo, _ = client
    created = c.post("/api/notes", json={"client_id": "clar1", "body": "Ran the 10k."}).json()
    repo.clarifications[created["id"]] = [
        ClarificationInfo(
            id="b1",
            seq=1,
            kind="answer",
            question="Which Sarah?",
            answer="my sister — reachable on 555-0148",
            created_at=datetime.now(UTC),
        )
    ]

    # The owner reads and erases.
    listed = c.get(f"/api/notes/{created['id']}/clarifications")
    assert listed.status_code == 200
    assert [b["id"] for b in listed.json()] == ["b1"]

    app = cast(FastAPI, c.app)
    app.dependency_overrides[current_principal] = lambda: auth_service.PrincipalInfo(
        id="cap-1", kind="capability_token", label="scoped"
    )
    try:
        assert c.get(f"/api/notes/{created['id']}/clarifications").status_code == 403
        assert c.delete(f"/api/notes/{created['id']}/clarifications/b1").status_code == 403
    finally:
        app.dependency_overrides.clear()

    # Refused, not merely errored: the block is still there for the owner to erase.
    assert [b.id for b in repo.clarifications[created["id"]]] == ["b1"]
    erased = c.delete(f"/api/notes/{created['id']}/clarifications/b1")
    assert erased.status_code == 200
    assert repo.clarifications[created["id"]] == []


def test_erasing_a_block_that_is_not_there_is_a_404_not_a_500(
    client: tuple[TestClient, FakeNotesRepo, FakeJobQueue],
) -> None:
    c, _, _ = client
    created = c.post("/api/notes", json={"client_id": "clar2", "body": "Ran the 10k."}).json()
    assert c.delete(f"/api/notes/{created['id']}/clarifications/nope").status_code == 404
    # An unclarified note lists an empty set rather than 404ing — the PWA asks for every
    # note it opens, and "no blocks" is an answer.
    assert c.get(f"/api/notes/{created['id']}/clarifications").json() == []
    assert (
        c.get("/api/notes/00000000-0000-0000-0000-000000000000/clarifications").status_code == 404
    )
