"""Chat-turn attachments API with fakes and a real (tmp-dir) blob store: upload /
download / delete, the session-scope domain rule, and the vision capability endpoint.
"""

import asyncio
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jbrain.agent.attachments import AttachmentInfo, attachment_scopes, domain_for_session
from jbrain.agent.session import AgentSessionInfo, read_context
from jbrain.auth import service as auth_service
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.main import create_app
from jbrain.storage import FsBlobStore
from tests.unit.fakes import FakeAuthRepo, FakeSettingsStore


@dataclass
class FakeAgentSessions:
    """Just enough of AgentSessionRepo for the attachments endpoints: create and get."""

    sessions: dict[str, AgentSessionInfo] = field(default_factory=dict)

    def add(self, scopes: tuple[str, ...], agent: str = "curator") -> str:
        sid = str(uuid.uuid4())
        self.sessions[sid] = AgentSessionInfo(
            id=sid,
            title="",
            status="active",
            domain_scopes=scopes,
            subject_ids=(),
            created_at=datetime.now(UTC),
            last_active_at=datetime.now(UTC),
            agent=agent,
        )
        return sid

    async def get(self, ctx: SessionContext, session_id: str) -> AgentSessionInfo | None:
        return self.sessions.get(session_id)


@dataclass
class FakeTurnAttachments:
    sessions: FakeAgentSessions
    rows: dict[str, AttachmentInfo] = field(default_factory=dict)
    # Each add records the (session_id, domain_code, ctx scopes) so tests can assert
    # the firewall scope chosen and that the write ran under the narrowed context.
    added: list[tuple[str, str, tuple[str, ...]]] = field(default_factory=list)
    # The cached analyze_video result by attachment id (real repo: the analysis column).
    cache: dict[str, dict] = field(default_factory=dict)

    async def session_read_context(
        self, owner_ctx: SessionContext, session_id: str
    ) -> SessionContext | None:
        info = self.sessions.sessions.get(session_id)
        if info is None:
            return None
        # Mirror the real repo: the write/read context carries the session's scopes
        # PLUS the stamped domain, so an empty/multi-scope session can reach its own
        # 'general'-stamped files (see attachment_scopes).
        return read_context(owner_ctx.principal_id, attachment_scopes(info.domain_scopes))

    async def add(
        self,
        ctx: SessionContext,
        session_id: str,
        *,
        sha256: str,
        filename: str,
        media_type: str,
        size_bytes: int,
        domain_code: str,
        shelved: bool = False,
    ) -> AttachmentInfo:
        info = AttachmentInfo(
            id=str(uuid.uuid4()),
            filename=filename,
            media_type=media_type,
            size_bytes=size_bytes,
            sha256=sha256,
            domain_code=domain_code,
            session_id=session_id,
            shelved=shelved,
        )
        self.rows[info.id] = info
        self.added.append((session_id, domain_code, tuple(ctx.domain_scopes)))
        return info

    async def get(self, ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)

    async def pending_shelf(self, ctx: SessionContext, session_id: str) -> list[AttachmentInfo]:
        return [
            a
            for a in self.rows.values()
            if a.session_id == session_id and a.shelved and a.turn_id is None
        ]

    async def remove(self, ctx: SessionContext, attachment_id: str) -> str | None:
        return attachment_id if self.rows.pop(attachment_id, None) is not None else None

    async def frame_thumb(
        self, ctx: SessionContext, attachment_id: str, thumb_id: str
    ) -> str | None:
        cached = self.cache.get(attachment_id)
        if cached is None:
            return None
        members = {f.get("thumb_id") for f in cached.get("frames", []) if isinstance(f, dict)}
        return thumb_id if thumb_id in members else None


@pytest.fixture(autouse=True)
def _no_disk_floor(monkeypatch: pytest.MonkeyPatch) -> None:
    # A CI runner's disk is no box's: the floor gets its own test.
    from jbrain.api import chat_attachments

    monkeypatch.setattr(chat_attachments, "SHELF_FREE_FLOOR_BYTES", 0)


@pytest.fixture
def client(
    tmp_path: Path,
) -> Iterator[tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore]]:
    settings = Settings(
        secure_cookies=False,
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        blob_dir=str(tmp_path),
        local_llm_enabled=True,
        local_llm_model="test-model",
    )
    app = create_app(settings)
    sessions = FakeAgentSessions()
    repo = FakeTurnAttachments(sessions)
    store = FakeSettingsStore()
    auth_repo = FakeAuthRepo()
    with TestClient(app) as c:
        app.state.auth_repo = auth_repo
        app.state.agent_sessions = sessions
        app.state.turn_attachments = repo
        app.state.settings_store = store
        app.state.blob_store = FsBlobStore(tmp_path)
        key = asyncio.run(auth_service.rotate_owner_key(auth_repo))
        assert (
            c.post("/api/auth/session", json={"owner_key": key, "device_label": "t"}).status_code
            == 204
        )
        yield c, sessions, repo, store


def test_upload_download_delete_roundtrip(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, _repo, _ = client
    sid = sessions.add(("health",))
    up = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("scan.png", b"\x89PNG fake", "image/png")},
    )
    assert up.status_code == 201
    att = up.json()
    assert att["filename"] == "scan.png"
    assert att["media_type"] == "image/png"

    down = c.get(f"/api/chat-attachments/{att['id']}")
    assert down.status_code == 200
    assert down.content == b"\x89PNG fake"
    assert down.headers["content-type"].startswith("image/png")
    # An attachment's bytes never change, so the phone keeps them and a revalidation is a 304.
    assert down.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert down.headers["x-content-type-options"] == "nosniff"
    again = c.get(
        f"/api/chat-attachments/{att['id']}", headers={"If-None-Match": down.headers["etag"]}
    )
    assert again.status_code == 304 and again.content == b""

    assert c.delete(f"/api/chat-attachments/{att['id']}").status_code == 204
    assert c.get(f"/api/chat-attachments/{att['id']}").status_code == 404
    assert c.delete(f"/api/chat-attachments/{att['id']}").status_code == 404


def test_frame_thumbnail_served_only_for_a_member_id(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    """A frame thumbnail is served only when the requested blob sha is one of the
    attachment's analyzed frames; a foreign sha is never served by the endpoint."""
    c, sessions, repo, _ = client
    blobs = c.app.state.blob_store  # type: ignore[attr-defined]
    sid = sessions.add(("general",))
    up = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")},
    )
    att = up.json()
    thumb_sha = asyncio.run(blobs.put(b"\xff\xd8thumbnail-bytes"))
    repo.cache[att["id"]] = {
        "summary": "a clip",
        "frames": [{"t_ms": 0, "caption": "title", "thumb_id": thumb_sha}],
        "transcript": None,
    }

    # A member thumb is served as a JPEG.
    ok = c.get(f"/api/chat-attachments/{att['id']}/thumb/{thumb_sha}")
    assert ok.status_code == 200
    assert ok.content == b"\xff\xd8thumbnail-bytes"
    assert ok.headers["content-type"].startswith("image/jpeg")

    # A sha that isn't one of THIS attachment's frames is never served (the firewall —
    # the endpoint would otherwise be a blob-by-sha read across the domain boundary).
    assert c.get(f"/api/chat-attachments/{att['id']}/thumb/{'aa' * 32}").status_code == 404
    # An unknown attachment (no cached analysis) misses too.
    assert c.get(f"/api/chat-attachments/{uuid.uuid4()}/thumb/{thumb_sha}").status_code == 404


def test_upload_to_missing_session_404(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, _, _, _ = client
    resp = c.post(
        f"/api/sessions/{uuid.uuid4()}/attachments",
        files={"file": ("x.txt", b"x", "text/plain")},
    )
    assert resp.status_code == 404


def test_single_domain_session_stamps_that_domain(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    sid = sessions.add(("finance",))
    c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("r.pdf", b"%PDF", "application/pdf")},
    )
    session_id, domain_code, ctx_scopes = repo.added[-1]
    assert session_id == sid
    # The file inherits the session's single firewall, and the write ran under it.
    assert domain_code == "finance"
    assert ctx_scopes == ("finance",)


def test_multi_and_empty_scope_sessions_stamp_general(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    multi = sessions.add(("health", "finance"))
    empty = sessions.add(())
    c.post(f"/api/sessions/{multi}/attachments", files={"file": ("a.txt", b"a", "text/plain")})
    c.post(f"/api/sessions/{empty}/attachments", files={"file": ("b.txt", b"b", "text/plain")})
    assert repo.added[-2][1] == "general"  # multi-domain → general
    assert repo.added[-1][1] == "general"  # empty (Jerv/Teacher) → general
    # The write ran under a context that INCLUDES 'general' (the stamped domain), or the
    # real repo's INSERT WITH CHECK has_domain_scope('general') would 500. (The
    # integration test exercises the actual RLS enforcement; here we prove the wiring.)
    assert "general" in repo.added[-2][2]  # multi-scope ctx widened to reach 'general'
    assert repo.added[-1][2] == ("general",)  # empty-scope ctx is exactly 'general'


def test_chat_attachments_require_auth(tmp_path: Path) -> None:
    settings = Settings(
        secure_cookies=False, database_url="postgresql+asyncpg://nobody@localhost:1/none"
    )
    app = create_app(settings)
    with TestClient(app) as anon:
        app.state.auth_repo = FakeAuthRepo()
        assert anon.get(f"/api/chat-attachments/{uuid.uuid4()}").status_code == 401
        assert anon.get("/api/chat/capabilities").status_code == 401


def test_capabilities_default_model_supports_vision(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, _, _, _ = client
    # The box default is the served Gufo model, which sees images; no ComfyUI configured.
    resp = c.get("/api/chat/capabilities")
    assert resp.status_code == 200
    # Its interactive-session cap rides along so the meter can seed a fresh chat.
    assert resp.json() == {
        "supports_vision": True,
        "can_analyze_images": True,  # analyze_image is wired unconditionally at startup
        "context_window": 1_048_576,
    }


def test_capabilities_describe_the_model_a_stale_pick_runs_on(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, _, _, store = client
    # A stored pick Gufo does not serve runs on the served model, so the paperclip and the
    # meter describe that model, not the pick.
    store.values["llm_task_overrides"] = {"agent.turn": {"spec": "local:text-only-model"}}
    assert c.get("/api/chat/capabilities").json() == {
        "supports_vision": True,
        "can_analyze_images": True,
        "context_window": 1_048_576,
    }


def test_capabilities_report_analyze_from_the_wired_registry(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    """can_analyze_images mirrors whether the analyze_image handler was actually wired
    at startup (app.state, set in main.py), not the model's vision. Its predecessor
    (can_edit_images) went hardcoded-False when the agent-side edit tools were removed and
    silently took the research paperclip with it; reporting the surviving capability is the
    regression's pin."""
    c, _, _, _ = client
    c.app.state.chat_can_analyze_images = False  # type: ignore[attr-defined]
    assert c.get("/api/chat/capabilities").json() == {
        "supports_vision": True,
        "can_analyze_images": False,
        "context_window": 1_048_576,
    }


def test_upload_rejects_disallowed_media_type(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    sid = sessions.add(("health",))
    # An executable (or any type off the conversion allowlist) is refused with 415 and
    # never stored — it would have no chat-send conversion path.
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("evil.exe", b"MZ\x90", "application/x-msdownload")},
    )
    assert resp.status_code == 415
    assert repo.added == []  # nothing was written


def test_a_coder_chat_takes_any_file_but_stores_an_unknown_type_as_bytes(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    # A Coder chat's files go into its sandbox for the agent's own tools, so a zip or a
    # source file is fine; a type with no conversion is never served as itself.
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="coder")
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("page.html", b"<script>", "text/html")},
    )
    assert resp.status_code == 201
    assert resp.json()["media_type"] == "application/octet-stream"
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("shot.png", b"\x89PNG", "image/png")},
    )
    assert resp.json()["media_type"] == "image/png"
    assert len(repo.added) == 2


def test_a_coder_chat_file_is_capped_at_the_sandbox_upload_size(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.api import chat_attachments

    monkeypatch.setattr(chat_attachments, "UPLOAD_MAX_BYTES", 4)
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="coder")
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("big.bin", b"12345", "application/zip")},
    )
    assert resp.status_code == 413
    assert repo.added == []


def test_upload_accepts_an_allowlisted_type(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, _repo, _ = client
    sid = sessions.add(("health",))
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("notes.md", b"# hi", "text/markdown")},
    )
    assert resp.status_code == 201


def test_upload_accepts_a_video_type(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    # Video joins the allowlist so jerv can transcribe it (the gateway extracts the
    # audio track); the player card plays the clip itself.
    c, sessions, _repo, _ = client
    sid = sessions.add(("health",))
    resp = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")},
    )
    assert resp.status_code == 201


def test_domain_for_session_helper() -> None:
    assert domain_for_session(("health",)) == "health"
    assert domain_for_session(()) == "general"
    assert domain_for_session(("a", "b")) == "general"


def test_a_shelved_file_is_stored_streamed_and_listed_until_a_turn_holds_it(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="jerv")
    film = b"\x00\x00\x00\x18ftypmp42" + b"x" * 3_000_000
    up = c.post(f"/api/sessions/{sid}/shelf", files={"file": ("beach.mp4", film, "video/mp4")})
    assert up.status_code == 201
    att = up.json()
    assert att["shelved"] is True
    assert att["size_bytes"] == len(film)
    # Spooled in chunks, but the blob is the whole file.
    assert c.get(f"/api/chat-attachments/{att['id']}").content == film
    assert repo.added == [(sid, "general", ("general",))]
    assert [a["id"] for a in c.get(f"/api/sessions/{sid}/shelf").json()] == [att["id"]]
    # A plain upload is not on the shelf's pending list: it goes with its message.
    c.post(f"/api/sessions/{sid}/attachments", files={"file": ("a.png", b"\x89PNG", "image/png")})
    assert len(c.get(f"/api/sessions/{sid}/shelf").json()) == 1


def test_the_shelf_says_which_files_a_task_handed_its_run(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="jerv")
    c.post(f"/api/sessions/{sid}/shelf", files={"file": ("mine.md", b"# mine", "text/markdown")})
    copy = AttachmentInfo(
        id=str(uuid.uuid4()),
        filename="guide.md",
        media_type="text/markdown",
        size_bytes=6,
        sha256="0" * 64,
        domain_code="general",
        session_id=sid,
        shelved=True,
        from_task=str(uuid.uuid4()),
    )
    repo.rows[copy.id] = copy
    got = {a["filename"]: a["from_task"] for a in c.get(f"/api/sessions/{sid}/shelf").json()}
    assert got == {"mine.md": False, "guide.md": True}


def test_a_shelved_file_over_the_cast_cap_is_refused(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from jbrain.api import chat_attachments

    monkeypatch.setattr(chat_attachments, "SHELF_MAX_BYTES", 4)
    monkeypatch.setattr(chat_attachments, "_FORM_SLACK", 0)
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="jerv")
    resp = c.post(f"/api/sessions/{sid}/shelf", files={"file": ("a.mp4", b"12345", "video/mp4")})
    # Refused on its declared length, before the body is read: nothing reaches the blobs.
    assert resp.status_code == 413
    assert repo.added == []
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_a_shelved_file_longer_than_it_said_is_refused_and_leaves_no_blob(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from jbrain.api import chat_attachments

    # The envelope's slack lets a body past the cap through the length check; the copy's own
    # count still stops it, and the spooled part never becomes a blob.
    monkeypatch.setattr(chat_attachments, "SHELF_MAX_BYTES", 4)
    c, sessions, repo, _ = client
    sid = sessions.add((), agent="jerv")
    resp = c.post(f"/api/sessions/{sid}/shelf", files={"file": ("a.mp4", b"12345", "video/mp4")})
    assert resp.status_code == 413
    assert repo.added == []
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_the_shelf_keeps_the_disk_floor_and_a_cap_on_unsent_files(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.api import chat_attachments

    c, sessions, repo, _ = client
    sid = sessions.add((), agent="jerv")
    up = {"file": ("a.mp4", b"1", "video/mp4")}
    monkeypatch.setattr(chat_attachments, "SHELF_FREE_FLOOR_BYTES", 1 << 62)
    assert c.post(f"/api/sessions/{sid}/shelf", files=up).status_code == 507
    monkeypatch.setattr(chat_attachments, "SHELF_FREE_FLOOR_BYTES", 0)
    monkeypatch.setattr(chat_attachments, "SHELF_MAX_PENDING", 1)
    assert c.post(f"/api/sessions/{sid}/shelf", files=up).status_code == 201
    full = c.post(f"/api/sessions/{sid}/shelf", files=up)
    assert full.status_code == 409 and "send a message" in full.json()["detail"]
    assert len(repo.added) == 1


def test_the_shelf_refuses_what_a_chat_cannot_hold(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, repo, _ = client
    jerv = sessions.add((), agent="jerv")
    bad = c.post(
        f"/api/sessions/{jerv}/shelf", files={"file": ("a.exe", b"MZ", "application/x-msdownload")}
    )
    assert bad.status_code == 415
    up = {"file": ("a.mp4", b"1", "video/mp4")}
    for agent in ("coder", "note_ingest", "builder"):
        other = sessions.add((), agent=agent)
        assert c.post(f"/api/sessions/{other}/shelf", files=up).status_code == 409
    assert c.post(f"/api/sessions/{jerv}/shelf", data={"x": "1"}).status_code in (411, 422)
    missing = c.post(
        f"/api/sessions/{uuid.uuid4()}/shelf", files={"file": ("a.mp4", b"1", "video/mp4")}
    )
    assert missing.status_code == 404
    assert c.get(f"/api/sessions/{uuid.uuid4()}/shelf").status_code == 404
    assert repo.added == []


def test_a_photo_upload_has_a_small_version_and_a_broken_pdf_none(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    import io

    from PIL import Image

    c, sessions, _repo, _ = client
    sid = sessions.add(("general",))
    buf = io.BytesIO()
    Image.new("RGB", (3000, 2000), (10, 120, 200)).save(buf, format="JPEG")
    photo = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("beach.jpg", buf.getvalue(), "image/jpeg")},
    ).json()
    small = c.get(f"/api/chat-attachments/{photo['id']}/small/640")
    assert small.status_code == 200 and small.headers["content-type"] == "image/webp"
    with Image.open(io.BytesIO(small.content)) as img:
        assert img.size == (640, 427)
    assert len(small.content) < len(buf.getvalue())

    pdf = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("doc.pdf", b"%PDF-1.7 x", "application/pdf")},
    ).json()
    assert c.get(f"/api/chat-attachments/{pdf['id']}/small/640").status_code == 404
    assert c.get(f"/api/chat-attachments/{uuid.uuid4()}/small/640").status_code == 404


def _pdf(pages: int = 2, *, password: str = "") -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        # The second page is landscape, so the layout must carry each page's own shape.
        page = doc.new_page(width=612 if i % 2 == 0 else 792, height=792 if i % 2 == 0 else 612)
        page.insert_text((72, 72), f"Page {i + 1}")
    if password:
        aes: int = pymupdf.PDF_ENCRYPT_AES_256  # type: ignore[attr-defined]
        data = doc.tobytes(encryption=aes, user_pw=password)
    else:
        data = doc.tobytes()
    doc.close()
    return data


def test_a_pdf_reads_as_a_layout_and_page_pictures_for_the_viewer(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    import io

    from PIL import Image

    c, sessions, _repo, _ = client
    sid = sessions.add(("general",))
    pdf = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("report.pdf", _pdf(), "application/pdf")},
    ).json()
    base = f"/api/chat-attachments/{pdf['id']}"
    assert c.get(f"{base}/pdf").json() == {"pages": 2, "sizes": [[612.0, 792.0], [792.0, 612.0]]}

    page = c.get(f"{base}/pdf/2/1280")
    assert page.status_code == 200 and page.headers["content-type"] == "image/webp"
    assert page.headers["cache-control"].startswith("private")
    with Image.open(io.BytesIO(page.content)) as img:
        assert img.size[0] == 1280 and abs(img.size[1] - 612 * 1280 / 792) <= 1
    # Asked again with its ETag, it is not drawn or sent twice.
    again = c.get(f"{base}/pdf/2/1280", headers={"If-None-Match": page.headers["etag"]})
    assert again.status_code == 304

    # The first page is its small version, so a shelf tile and a chat card show the document.
    small = c.get(f"{base}/small/640")
    assert small.status_code == 200 and small.headers["content-type"] == "image/webp"

    # Only the two widths, only real pages.
    assert c.get(f"{base}/pdf/3/1280").status_code == 404
    assert c.get(f"{base}/pdf/0/1280").status_code == 404
    assert c.get(f"{base}/pdf/1/999").status_code == 404


def test_the_pdf_routes_serve_only_a_pdf_the_lookup_finds(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, _repo, _ = client
    sid = sessions.add(("general",))
    text = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("notes.md", b"# hi", "text/markdown")},
    ).json()
    # A file that isn't a PDF, or one the RLS-scoped lookup doesn't find, has no pages.
    assert c.get(f"/api/chat-attachments/{text['id']}/pdf").status_code == 404
    assert c.get(f"/api/chat-attachments/{text['id']}/pdf/1/1280").status_code == 404
    assert c.get(f"/api/chat-attachments/{uuid.uuid4()}/pdf").status_code == 404
    assert c.get(f"/api/chat-attachments/{uuid.uuid4()}/pdf/1/1280").status_code == 404


def test_a_locked_or_broken_pdf_says_so_instead_of_drawing(
    client: tuple[TestClient, FakeAgentSessions, FakeTurnAttachments, FakeSettingsStore],
) -> None:
    c, sessions, _repo, _ = client
    sid = sessions.add(("general",))
    locked = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("locked.pdf", _pdf(password="pw"), "application/pdf")},
    ).json()
    got = c.get(f"/api/chat-attachments/{locked['id']}/pdf")
    assert got.status_code == 422 and "password" in got.json()["detail"]
    assert c.get(f"/api/chat-attachments/{locked['id']}/pdf/1/1280").status_code == 404
    broken = c.post(
        f"/api/sessions/{sid}/attachments",
        files={"file": ("broken.pdf", b"%PDF-1.7 x", "application/pdf")},
    ).json()
    assert c.get(f"/api/chat-attachments/{broken['id']}/pdf").status_code == 422


def test_the_pdf_routes_require_auth(tmp_path: Path) -> None:
    settings = Settings(
        secure_cookies=False,
        database_url="postgresql+asyncpg://nobody@localhost:1/none",
        blob_dir=str(tmp_path),
    )
    with TestClient(create_app(settings)) as c:
        aid = uuid.uuid4()
        assert c.get(f"/api/chat-attachments/{aid}/pdf").status_code == 401
        assert c.get(f"/api/chat-attachments/{aid}/pdf/1/1280").status_code == 401


def test_a_failure_that_may_pass_is_forgotten_and_the_memory_is_capped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain.api import pdf_pages

    monkeypatch.setattr(pdf_pages, "_failures", type(pdf_pages._failures)())
    monkeypatch.setattr(pdf_pages, "_REMEMBERED", 3)
    clock = [1000.0]
    monkeypatch.setattr(pdf_pages.time, "monotonic", lambda: clock[0])
    pdf_pages._remember("bad", "not a readable PDF", busy=False)
    pdf_pages._remember("slow", "the PDF took too long to read", busy=True)
    clock[0] += pdf_pages._BUSY_SECONDS + 1
    # A bad file stays known; a read that only timed out is tried again.
    assert pdf_pages._failure("bad") == "not a readable PDF"
    assert pdf_pages._failure("slow") is None
    for key in ("a", "b", "c"):
        pdf_pages._remember(key, "x", busy=False)
    assert pdf_pages._failure("bad") is None and pdf_pages._failure("c") == "x"
