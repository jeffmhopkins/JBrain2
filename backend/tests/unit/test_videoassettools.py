"""jerv's `video_assets` handler (jbrain.agent.videoassettools).

Repos, blobs, speech and the beat analysis are faked (each has its own suite: the RLS tests for
the tables, test_video_audio_data.py, test_video_narration.py), so these pin the handler's own
contract: every id resolves under the chat's read context and never from a hash, the manifest it
saves has the V1 shape, kept assets keep their names, and every failure is a sentence.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import struct
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import numpy as np
import pytest
from PIL import Image

from jbrain.agent import videoassettools as vat
from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.narrationjobs import NarrationJobs
from jbrain.agent.readtools import TOOLS_DIR
from jbrain.agent.toolfile import load_tool
from jbrain.api import panel_agent
from jbrain.db.session import SessionContext
from jbrain.video import narration, recipes, render
from jbrain.video.audio_data import AudioAnalysis, AudioDataError, AudioTooLongError

CHAT = "11111111-1111-4111-8111-111111111111"
OTHER_CHAT = "22222222-2222-4222-8222-222222222222"
HIDDEN_CHAT = "33333333-3333-4333-8333-333333333333"
OWNER = SessionContext(principal_id="owner", principal_kind="owner")


def _jpeg(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), (90, 120, 150)).save(buf, format="JPEG")
    return buf.getvalue()


def _png(width: int, height: int) -> bytes:
    buf = io.BytesIO()
    Image.new("1", (width, height)).save(buf, format="PNG")
    return buf.getvalue()


def _wav(seconds: float, rate: int = 8000) -> bytes:
    frames = int(seconds * rate)
    body = b"\x00\x00" * frames
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(body))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<I", 16)
        + fmt
        + b"data"
        + struct.pack("<I", len(body))
        + body
    )


class _Blobs:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.data: dict[str, bytes] = {}

    async def put(self, data: bytes) -> str:
        return self.add(data)

    def add(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data
        # On disk too: a track is analyzed from its stored file.
        self.path_for(sha).write_bytes(data)
        return sha

    async def get(self, sha256: str) -> bytes:
        if sha256 not in self.data:
            raise FileNotFoundError(sha256)
        return self.data[sha256]

    async def exists(self, sha256: str) -> bool:
        return sha256 in self.data

    def path_for(self, sha256: str) -> Path:
        return self.root / sha256


@dataclass
class _Row:
    id: uuid.UUID
    blob_sha256: str
    media_type: str = "image/jpeg"
    bpm: int = 96
    lyric_check: dict | None = None


class _ById:
    """A repo keyed by id with the `get` / `get_by_prefix` pair the image and music repos have."""

    def __init__(self) -> None:
        self.rows: dict[str, _Row] = {}

    def add(self, row: _Row) -> _Row:
        self.rows[str(row.id)] = row
        return row

    async def get(self, _session: object, row_id: str) -> _Row | None:
        return self.rows.get(row_id)

    async def get_by_prefix(self, _session: object, prefix: str) -> _Row | None:
        found = [r for k, r in self.rows.items() if k.startswith(prefix)]
        return found[0] if len(found) == 1 else None

    async def get_in_crew(
        self, _session: object, prefix: str, *, chat: uuid.UUID, granted: frozenset[uuid.UUID]
    ) -> _Row | None:
        """What a builder reaches: rows its crew made (`crew`) or jerv handed over."""
        assert chat == uuid.UUID(CHAT)
        found = [
            r
            for k, r in self.rows.items()
            if k.startswith(prefix) and (k in self.crew or r.id in granted)
        ]
        return found[0] if len(found) == 1 else None

    @property
    def crew(self) -> set[str]:
        return self.__dict__.setdefault("_crew", set())


class _Attachments:
    """Owner-wide `get` (RLS scopes by domain, not by chat), chat-bound `get_by_prefix`."""

    def __init__(self) -> None:
        self.rows: dict[str, AttachmentInfo] = {}
        self.contexts: list[str] = []

    def add(self, att_id: str, sha: str, media_type: str, *, chat: str = CHAT, size: int = 0):
        self.rows[att_id] = AttachmentInfo(
            id=att_id,
            filename="f",
            media_type=media_type,
            size_bytes=size,
            sha256=sha,
            domain_code="general",
            session_id=chat,
        )

    async def session_read_context(self, owner: SessionContext, sid: str) -> SessionContext | None:
        self.contexts.append(sid)
        return None if sid == HIDDEN_CHAT else owner

    async def get(self, _ctx: object, att_id: str) -> AttachmentInfo | None:
        return self.rows.get(att_id)

    async def get_by_prefix(self, _ctx: object, sid: str, prefix: str) -> AttachmentInfo | None:
        found = [a for k, a in self.rows.items() if k.startswith(prefix) and a.session_id == sid]
        return found[0] if len(found) == 1 else None


@dataclass
class _Saved:
    id: uuid.UUID
    manifest: dict[str, Any]


class _InChat:
    """`VideoDraftRepo` / `GeneratedVideoRepo`'s `in_chat`: rows given newest first, per chat."""

    def __init__(self) -> None:
        self.rows: list[tuple[uuid.UUID, Any]] = []

    async def in_chat(self, _session: object, chat: uuid.UUID, *, limit: int) -> list[Any]:
        return [r for c, r in self.rows if c == chat][:limit]


class _Assets:
    def __init__(self) -> None:
        self.saved: list[tuple[uuid.UUID, _Saved]] = []

    async def latest(self, _session: object, chat: uuid.UUID) -> _Saved | None:
        mine = [s for c, s in self.saved if c == chat]
        return mine[-1] if mine else None

    async def save(self, _session: object, chat: uuid.UUID, manifest: dict) -> _Saved:
        row = _Saved(uuid.uuid4(), manifest)
        self.saved.append((chat, row))
        return row


def _analysis(duration: float = 120.0, bpm: float = 96.0, confidence: float = 0.8):
    beat = 60.0 / bpm if bpm else 0.0
    count = int((duration - 0.4) / beat) if beat else 0
    beats = [round(0.4 + i * beat, 3) for i in range(count)]
    frames = int(duration * 30)
    return AudioAnalysis(
        duration_s=duration,
        fps=30,
        bpm=bpm,
        beats=beats,
        downbeats=beats[::4],
        downbeat_confidence=confidence,
        rms=np.full(frames, 0.5),
        onset=np.zeros(frames),
        bands=np.zeros((frames, 16)),
        band_edges_hz=tuple(float(i) for i in range(17)),
    )


@dataclass
class _NarratorStore:
    """The settings narration reads off the store itself (the narrator and each voice's sound);
    the rest is owner_voice's. Read-aloud reads in Heart with a sound of its own."""

    narrator: str = ""
    values: dict[str, Any] = field(default_factory=dict)

    async def video_narrator_voice(self, _ctx: object) -> str:
        return self.narrator

    async def get(self, _ctx: object, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    async def upsert(self, _ctx: object, key: str, value: Any) -> None:
        self.values[key] = value

    async def brain_answer_voice(self, _ctx: object) -> str:
        return "kokoro-af_heart"

    async def brain_read_aloud_engine(self, _ctx: object) -> str:
        return "piper"

    async def brain_answer_speed(self, _ctx: object) -> float:
        return 1.3

    async def brain_answer_pitch(self, _ctx: object) -> float:
        return -2.0

    async def brain_answer_chorus(self, _ctx: object) -> bool:
        return True

    async def brain_answer_robot(self, _ctx: object) -> bool:
        return False


@dataclass
class _Env:
    blobs: _Blobs
    images: _ById
    music: _ById
    attachments: _Attachments
    assets: _Assets
    hints: list[float | None] = field(default_factory=list)
    spoken: list[dict[str, str]] = field(default_factory=list)
    analysis: Any = None
    probe: tuple[float | None, int | None, int | None] = (12.4, 1920, 1080)
    tts_url: str = "http://tts"
    drafts: _InChat = field(default_factory=_InChat)
    videos: _InChat = field(default_factory=_InChat)
    narrations: NarrationJobs = field(default_factory=NarrationJobs)
    # Set to hold every TTS call until released, so a background narration can be seen mid-way.
    gate: asyncio.Event | None = None
    # Each line's puppet mouth cues by its words; a line not here gets none.
    mouths: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    store: _NarratorStore = field(default_factory=_NarratorStore)

    def tool(self):
        async def analyze(_data: bytes, *, bpm_hint: float | None = None) -> AudioAnalysis:
            self.hints.append(bpm_hint)
            if isinstance(self.analysis, Exception):
                raise self.analysis
            return self.analysis or _analysis()

        async def fetch(params: dict[str, str]) -> bytes:
            if self.gate is not None:
                await self.gate.wait()
            self.spoken.append(params)
            return _wav(1.0 + len(params["text"]) / 20)

        async def probe(_path: Path):
            return self.probe

        async def mouth(_wav: bytes, text: str) -> list[dict[str, Any]] | None:
            return self.mouths.get(text)

        return vat.build_video_asset_handlers(
            blobs=cast(Any, self.blobs),
            maker=cast(Any, None),
            attachments=cast(Any, self.attachments),
            images=cast(Any, self.images),
            music=cast(Any, self.music),
            assets=cast(Any, self.assets),
            settings_store=cast(Any, self.store),
            tts_url=self.tts_url,
            tts_fetch=fetch,
            mouth_fetch=mouth,
            analyze=analyze,
            probe_clip=probe,
            drafts=cast(Any, self.drafts),
            videos=cast(Any, self.videos),
            narrations=self.narrations,
        )["video_assets"]

    async def call(self, chat: str | None = CHAT, **arguments: Any) -> ToolOutput:
        ctx = cast(ToolContext, _Ctx(agent_session_id=chat))
        return cast(ToolOutput, await self.tool()(arguments, ctx))

    def manifest(self) -> dict[str, Any]:
        return self.assets.saved[-1][1].manifest


@dataclass
class _Ctx:
    session: SessionContext = OWNER
    agent_session_id: str | None = CHAT
    emit_progress: Any = None
    depth: int = 0
    tree: Any = None
    helper: Any = None


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Env:
    @asynccontextmanager
    async def _scoped(_maker: object, _ctx: SessionContext):
        yield object()

    async def _voice(_store: object, _owner: SessionContext) -> panel_agent.Voice:
        return panel_agent.Voice(params={"voice": "owner_voice"}, lexicon={})

    monkeypatch.setattr("jbrain.agent.videoassettools.scoped_session", _scoped)
    monkeypatch.setattr("jbrain.agent.chat_images.scoped_session", _scoped)
    monkeypatch.setattr(panel_agent, "owner_voice", _voice)
    return _Env(_Blobs(tmp_path), _ById(), _ById(), _Attachments(), _Assets())


def _image(env: _Env, data: bytes, row_id: str) -> str:
    env.images.add(_Row(uuid.UUID(row_id), env.blobs.add(data)))
    return row_id


IMG1 = "aaaa0001-0000-4000-8000-000000000001"
IMG2 = "aaaa0002-0000-4000-8000-000000000002"
ATT_PHOTO = "bbbb0001-0000-4000-8000-000000000001"
ATT_SONG = "bbbb0002-0000-4000-8000-000000000002"
ATT_CLIP = "bbbb0003-0000-4000-8000-000000000003"
ATT_PDF = "bbbb0004-0000-4000-8000-000000000004"
MUSIC = "cccc0001-0000-4000-8000-000000000001"


# ---- the tool file ---------------------------------------------------------------------------


def test_tool_file_is_a_web_side_effecting_tool_with_no_enum() -> None:
    tf = load_tool(TOOLS_DIR / "video_assets.tool")
    assert tf.spec.name == "video_assets"
    assert tf.spec.permission == "web" and tf.spec.side_effecting is True
    props = tf.spec.params["properties"]
    assert set(props) == {
        "pictures",
        "clips",
        "audio",
        "more_audio",
        "narration",
        "keep",
        "stop_narration",
        "voice_of",
    }
    assert '"enum"' not in json.dumps(tf.spec.params)


# ---- pictures --------------------------------------------------------------------------------


async def test_photos_and_a_track_make_one_manifest_with_short_names(env: _Env) -> None:
    _image(env, _jpeg(400, 300), IMG1)
    env.attachments.add(ATT_PHOTO, env.blobs.add(_png(300, 400)), "image/png")
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)

    out = await env.call(pictures=[IMG1[:8], ATT_PHOTO], audio=ATT_SONG)

    m = env.manifest()
    assert [p["name"] for p in m["pictures"]] == ["p1.jpg", "p2.png"]
    assert m["pictures"][0] | {"sha256": "x"} == {
        "name": "p1.jpg",
        "sha256": "x",
        "media_type": "image/jpeg",
        "width": 400,
        "height": 300,
    }
    track = m["track"]
    assert track["name"] == "track.mp3" and track["media_type"] == "audio/mpeg"
    assert track["sha256"] == env.attachments.rows[ATT_SONG].sha256
    assert set(track) == {
        "name",
        "sha256",
        "media_type",
        "duration_s",
        "bpm",
        "beats",
        "downbeats",
        "downbeat_confidence",
        "audio_data_sha256",
        "body_s",
    }
    assert env.blobs.data[track["audio_data_sha256"]].startswith(b"window.__audio=")
    assert m["clips"] == [] and m["narration"] == []
    assert env.hints == [None]

    saved_id = str(env.assets.saved[-1][1].id)
    assert f"manifest_id {saved_id}" in out
    assert "p1.jpg 400x300 landscape; p2.png 300x400 portrait" in out
    assert "track.mp3 120.0 s (2:00), 96 BPM" in out and "bar every 2.50 s" in out
    assert "downbeat confidence 0.80" in out and ", …" in out
    assert out.strip().endswith("names under assets/.")
    assert out.view is None and out.result_brief == "2 pictures, track 2:00"


async def test_bar_list_is_bounded_whatever_the_track_length(env: _Env) -> None:
    env.music.add(_Row(uuid.UUID(MUSIC), env.blobs.add(b"flac"), "audio/flac", bpm=120))
    env.analysis = _analysis(duration=600.0, bpm=120.0)
    out = await env.call(audio=MUSIC)
    bars_line = next(line for line in out.splitlines() if line.startswith("Track"))
    assert bars_line.count(",") < 30 and len(out) < 1200
    assert "300 bars" in out


async def test_a_square_picture_and_a_repeat_is_not_added_twice(env: _Env) -> None:
    _image(env, _jpeg(500, 495), IMG1)
    out = await env.call(pictures=[IMG1, IMG1])
    assert [p["name"] for p in env.manifest()["pictures"]] == ["p1.jpg"]
    assert "500x495 square" in out


async def test_pictures_may_come_as_one_comma_string(env: _Env) -> None:
    _image(env, _jpeg(10, 20), IMG1)
    _image(env, _jpeg(20, 10), IMG2)
    await env.call(pictures=f"{IMG1[:8]}, {IMG2[:8]}")
    assert len(env.manifest()["pictures"]) == 2


async def test_another_chat_s_attachment_is_a_miss_by_full_id_and_prefix(env: _Env) -> None:
    env.attachments.add(ATT_PHOTO, env.blobs.add(_jpeg(10, 10)), "image/jpeg", chat=OTHER_CHAT)
    for given in (ATT_PHOTO, ATT_PHOTO[:8]):
        out = await env.call(pictures=[given])
        assert f"No picture {given} is in this chat" in out
    out = await env.call(audio=ATT_PHOTO)
    assert "No audio" in out
    assert env.assets.saved == []


async def test_a_chat_the_owner_cannot_see_reads_no_attachments(env: _Env) -> None:
    env.attachments.add(ATT_PHOTO, env.blobs.add(_jpeg(10, 10)), "image/jpeg", chat=HIDDEN_CHAT)
    for given in (ATT_PHOTO, ATT_PHOTO[:8]):
        assert "No picture" in await env.call(chat=HIDDEN_CHAT, pictures=[given])
        assert "No audio" in await env.call(chat=HIDDEN_CHAT, audio=given)
        assert "No video attachment" in await env.call(chat=HIDDEN_CHAT, clips=[given])
    assert HIDDEN_CHAT in env.attachments.contexts
    assert "video_assets works only inside a chat" in await env.call(chat="not-a-chat")


async def test_a_guess_that_is_not_an_id_is_a_miss(env: _Env) -> None:
    assert "No picture latest is in this chat" in await env.call(pictures=["latest"])
    assert "No audio latest" in await env.call(audio="latest")
    assert "No video attachment latest" in await env.call(clips=["latest"])


async def test_a_picture_whose_blob_is_gone(env: _Env) -> None:
    env.images.add(_Row(uuid.UUID(IMG1), "0" * 64))
    assert await env.call(pictures=[IMG1]) == f"Picture {IMG1} is no longer available on the box."


async def test_a_sha_is_never_accepted(env: _Env) -> None:
    data = _jpeg(10, 10)
    sha = env.blobs.add(data)
    args: list[dict[str, Any]] = [
        {"pictures": [sha]},
        {"audio": sha},
        {"clips": [f"sha256:{sha}"]},
    ]
    for arg in args:
        out = await env.call(**arg)
        assert "looks like a file hash, not an id" in out
    # Even a sha's leading part, as a prefix, names no row.
    out = await env.call(pictures=[sha[:12]])
    assert "No picture" in out
    assert env.assets.saved == []


async def test_a_non_image_attachment_or_track_is_the_wrong_kind(env: _Env) -> None:
    env.attachments.add(ATT_PDF, env.blobs.add(b"%PDF-1.7"), "application/pdf")
    out = await env.call(pictures=[ATT_PDF])
    assert out == f"{ATT_PDF} is application/pdf, not a picture."
    env.music.add(_Row(uuid.UUID(MUSIC), env.blobs.add(b"flac"), "audio/flac"))
    out = await env.call(pictures=[MUSIC[:8]])
    assert "is a music track, not a picture" in out


async def test_a_picture_attachment_whose_bytes_are_not_an_image(env: _Env) -> None:
    env.attachments.add(ATT_PHOTO, env.blobs.add(b"<html>"), "image/jpeg")
    out = await env.call(pictures=[ATT_PHOTO])
    assert out == f"{ATT_PHOTO} is image/jpeg, not a picture."
    _image(env, b"<html>", IMG1)
    out = await env.call(pictures=[IMG1])
    assert out == f"{IMG1} is not an image, not a picture."


async def test_a_broken_image_body_is_a_sentence(env: _Env) -> None:
    _image(env, b"\xff\xd8\xff" + b"\x00" * 40, IMG1)
    out = await env.call(pictures=[IMG1])
    assert out == f"Picture {IMG1} could not be read as an image."


async def test_a_picture_over_40_megapixels_is_refused(env: _Env) -> None:
    _image(env, _png(8000, 6000), IMG1)
    out = await env.call(pictures=[IMG1])
    assert "over 40 megapixels" in out


async def test_more_than_200_pictures_is_refused(env: _Env) -> None:
    out = await env.call(pictures=[f"{i:08x}" for i in range(201)])
    assert out == "`pictures` takes at most 200; 201 were given."


async def test_a_bad_list_is_a_sentence(env: _Env) -> None:
    assert await env.call(pictures=[1, 2]) == "`pictures` must be a list of ids."
    assert "must be a list of lines" in await env.call(narration=[3])
    assert await env.call(keep="maybe") == "`keep` must be true or false."


# ---- keep ------------------------------------------------------------------------------------


async def test_keep_appends_under_the_next_names_and_false_starts_over(env: _Env) -> None:
    _image(env, _jpeg(40, 30), IMG1)
    _image(env, _png(30, 40), IMG2)
    await env.call(pictures=[IMG1])
    first = env.manifest()
    await env.call(pictures=[IMG2], keep="true")
    kept = env.manifest()
    assert [p["name"] for p in kept["pictures"]] == ["p1.jpg", "p2.png"]
    assert kept["pictures"][0] == first["pictures"][0]
    assert first["pictures"] == [first["pictures"][0]]  # the old row is not mutated

    await env.call(pictures=[IMG2], keep=False)
    assert [p["name"] for p in env.manifest()["pictures"]] == ["p1.png"]


async def test_keep_is_per_chat(env: _Env) -> None:
    _image(env, _jpeg(40, 30), IMG1)
    _image(env, _jpeg(30, 40), IMG2)
    await env.call(chat=OTHER_CHAT, pictures=[IMG1])
    await env.call(pictures=[IMG2])
    assert [p["height"] for p in env.manifest()["pictures"]] == [40]


async def test_nothing_given_reports_the_current_assets_or_asks(env: _Env) -> None:
    out = await env.call()
    assert out.startswith("Give video_assets something to gather")
    _image(env, _jpeg(40, 30), IMG1)
    await env.call(pictures=[IMG1])
    out = await env.call()
    assert out.startswith("This chat has video assets") and "p1.jpg" in out
    assert len(env.assets.saved) == 1


async def test_nothing_given_lists_the_chats_pages_videos_and_script(env: _Env) -> None:
    """A plan's continuation starts from the plan alone, so the ids an earlier turn was handed
    are gone; asked with nothing, the tool names them, and the lines' words, again."""
    chat = uuid.UUID(CHAT)
    page = uuid.uuid4()
    video = uuid.uuid4()
    env.drafts.rows.append((chat, SimpleNamespace(id=page, origin="check", rounds=2)))
    env.drafts.rows.append(
        (uuid.uuid4(), SimpleNamespace(id=uuid.uuid4(), origin="check", rounds=0))
    )
    env.videos.rows.append(
        (chat, SimpleNamespace(id=video, title="Daily Briefing", status="ready", duration_s=128.0))
    )
    out = await env.call()
    assert out.startswith("Give video_assets something to gather")
    assert f"draft_id {page} (checked)" in out
    assert f"video_id {video} \u201cDaily Briefing\u201d (ready, 2:08)" in out
    assert out.count("draft_id") == 1

    await env.call(narration=["Good evening."])
    out = await env.call()
    assert out.startswith("This chat has video assets")
    assert '"Good evening."' in out and f"draft_id {page}" in out
    # A call that gathers something answers about what it saved, not the chat's history.
    out = await env.call(narration=["And finally."])
    assert "draft_id" not in out and '"And finally."' not in out


def test_the_per_kind_caps_fit_under_the_render_cap() -> None:
    total = vat.MAX_PICTURES + vat.MAX_CLIPS + narration.MAX_LINES + 1
    assert total <= render.MAX_ENTRIES


async def test_57_pictures_fit_in_one_video(env: _Env) -> None:
    ids = [f"dddd{n:04x}-0000-4000-8000-000000000000" for n in range(57)]
    for n, row_id in enumerate(ids):
        _image(env, _jpeg(10 + n, 10), row_id)
    await env.call(pictures=ids[:40])
    out = await env.call(pictures=ids[40:])
    assert out.startswith("Video assets saved")
    assert len(env.manifest()["pictures"]) == 57


async def test_keep_past_the_cap_is_refused(env: _Env) -> None:
    ids = [f"dddd{n:04x}-0000-4000-8000-000000000000" for n in range(200)]
    for n, row_id in enumerate(ids):
        _image(env, _jpeg(10 + n, 10), row_id)
    await env.call(pictures=ids)
    _image(env, _jpeg(9, 9), IMG1)
    out = await env.call(pictures=[IMG1])
    assert "at most 200 pictures" in out and "would be 201" in out and "keep=false" in out


async def test_no_chat_is_refused(env: _Env) -> None:
    out = await env.call(chat=None, pictures=[IMG1])
    assert out == "video_assets works only inside a chat; this run has none."


# ---- clips -----------------------------------------------------------------------------------


async def test_a_clip_gets_its_length_and_size(env: _Env) -> None:
    env.attachments.add(ATT_CLIP, env.blobs.add(b"mp4"), "video/mp4", size=3)
    out = await env.call(clips=[ATT_CLIP[:8]])
    clip = env.manifest()["clips"][0]
    assert clip["name"] == "c1.mp4" and clip["duration_s"] == 12.4
    assert clip["width"] == 1920 and clip["height"] == 1080
    assert "c1.mp4 12.4 s 1920x1080" in out


async def test_a_clip_without_a_readable_size_omits_it(env: _Env) -> None:
    env.attachments.add(ATT_CLIP, env.blobs.add(b"mov"), "video/quicktime")
    env.probe = (3.0, None, None)
    await env.call(clips=[ATT_CLIP])
    assert env.manifest()["clips"][0] == {
        "name": "c1.mov",
        "sha256": env.attachments.rows[ATT_CLIP].sha256,
        "media_type": "video/quicktime",
        "duration_s": 3.0,
    }


async def test_clip_failures_are_sentences(env: _Env) -> None:
    env.attachments.add(ATT_CLIP, env.blobs.add(b"mkv"), "video/x-matroska")
    assert "which the renderer cannot play" in await env.call(clips=[ATT_CLIP])
    env.attachments.add(ATT_CLIP, env.blobs.add(b"big"), "video/mp4", size=101 * 1024 * 1024)
    assert "over 100 MB" in await env.call(clips=[ATT_CLIP])
    env.attachments.add(ATT_CLIP, "f" * 64, "video/mp4")
    assert "no longer available" in await env.call(clips=[ATT_CLIP])
    env.attachments.add(ATT_CLIP, env.blobs.add(b"junk"), "video/mp4")
    env.probe = (None, None, None)
    assert "could not be read as a video" in await env.call(clips=[ATT_CLIP])
    env.attachments.add(ATT_SONG, env.blobs.add(b"mp3"), "audio/mpeg")
    assert await env.call(clips=[ATT_SONG]) == f"{ATT_SONG} is audio/mpeg, not a video clip."
    _image(env, _jpeg(4, 4), IMG1)
    assert "is a picture, not a video clip" in await env.call(clips=[IMG1])
    assert "No video attachment" in await env.call(clips=["deadbeef"])
    assert "takes at most 8" in await env.call(clips=[f"{i:08x}" for i in range(9)])


# ---- audio -----------------------------------------------------------------------------------


async def test_a_generated_track_hints_its_bpm_and_resolves_by_prefix(env: _Env) -> None:
    env.music.add(_Row(uuid.UUID(MUSIC), env.blobs.add(b"flac"), "audio/flac", bpm=84))
    await env.call(audio=MUSIC[:8])
    assert env.hints == [84.0]
    assert env.manifest()["track"]["name"] == "track.flac"


async def test_a_checked_song_s_sung_lines_reach_the_page_timed(env: _Env) -> None:
    check = {
        "state": "done",
        "lines": [
            {"n": 1, "text": "Neon rain", "section": "verse", "status": "sung",
             "start_ms": 12500, "end_ms": 15000},
            {"n": 2, "text": "Lost line", "section": "verse", "status": "skipped",
             "start_ms": None, "end_ms": None},
            {"n": 3, "text": "More than human", "section": "chorus", "status": "changed",
             "start_ms": 30000, "end_ms": 33250},
        ],
    }  # fmt: skip
    row = _Row(uuid.UUID(MUSIC), env.blobs.add(b"flac"), "audio/flac", lyric_check=check)
    env.music.add(row)
    out = await env.call(audio=MUSIC)
    assert "2 sung lines are timed for JBFX.lyrics" in out
    js = env.blobs.data[env.manifest()["track"]["audio_data_sha256"]].decode()
    data = json.loads(js.removeprefix("window.__audio=").rstrip().rstrip(";"))
    assert data["lyrics"] == [
        {"text": "Neon rain", "section": "verse", "start": 12.5, "end": 15.0},
        {"text": "More than human", "section": "chorus", "start": 30.0, "end": 33.25},
    ]


def test_an_unchecked_or_failed_song_times_no_lyrics() -> None:
    assert vat.sung_lines(None) == []
    assert vat.sung_lines({"state": "failed", "lines": []}) == []
    assert vat.sung_lines({"state": "running"}) == []


async def test_audio_failures_are_sentences(env: _Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _image(env, _jpeg(4, 4), IMG1)
    assert "is a picture, not audio" in await env.call(audio=IMG1)
    env.attachments.add(ATT_PDF, env.blobs.add(b"%PDF"), "application/pdf")
    assert await env.call(audio=ATT_PDF) == f"{ATT_PDF} is application/pdf, not a audio file."
    env.attachments.add(ATT_SONG, env.blobs.add(b"x"), "audio/wav", size=101 * 1024 * 1024)
    assert "over 100 MB" in await env.call(audio=ATT_SONG)
    env.attachments.add(ATT_SONG, "e" * 64, "audio/wav")
    assert "no longer available" in await env.call(audio=ATT_SONG)
    env.music.add(_Row(uuid.UUID(MUSIC), env.blobs.add(b"z" * 10), "audio/flac"))
    env.attachments.add(ATT_SONG, env.blobs.add(b"noise"), "audio/ogg")
    env.analysis = AudioDataError("ffmpeg could not read the audio: bad header")
    out = await env.call(audio=ATT_SONG)
    assert out.startswith("ffmpeg could not read the audio") and "Try another file" in out
    # Too long is no format problem: another file type would be refused the same way.
    env.analysis = AudioTooLongError("The audio is over 15 minutes.")
    out = await env.call(audio=ATT_SONG)
    assert "shorter track" in out and "Try another file" not in out
    # A generated track has no size column, so the cap is checked on its bytes.
    monkeypatch.setattr(vat, "MAX_MEDIA_BYTES", 5)
    assert "over 100 MB" in await env.call(audio=MUSIC)
    assert env.assets.saved == []


async def test_a_pulseless_track_says_so(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"speech"), "audio/x-m4a")
    env.analysis = _analysis(duration=30.0, bpm=0.0)
    out = await env.call(audio=ATT_SONG)
    assert "track.m4a 30.0 s (0:30), no steady beat" in out


async def test_weak_downbeats_are_flagged_and_bar_length_falls_back_to_tempo(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    weak = _analysis(duration=20.0, bpm=120.0, confidence=0.3)
    env.analysis = AudioAnalysis(**{**weak.__dict__, "downbeats": []})
    out = await env.call(audio=ATT_SONG)
    assert "0 bars" in out and "too few bars, so recipes cut evenly" in out
    assert "bar every 2.00 s" in out


# ---- narration -------------------------------------------------------------------------------


async def test_narration_speaks_in_the_owner_voice_and_lands_on_bars(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    out = await env.call(audio=ATT_SONG, narration=["Once upon a time.", "The end."])
    lines = env.manifest()["narration"]
    assert [n["name"] for n in lines] == ["n1.wav", "n2.wav"]
    assert [n["text"] for n in lines] == ["Once upon a time.", "The end."]
    assert all(env.blobs.data[n["sha256"]].startswith(b"RIFF") for n in lines)
    assert {p["voice"] for p in env.spoken} == {"owner_voice"}
    downbeats = set(env.manifest()["track"]["downbeats"])
    assert all(n["suggested_start_s"] in downbeats for n in lines)
    assert lines[0]["suggested_start_s"] < 60 < lines[1]["suggested_start_s"]
    assert "n1.wav 1.9 s suggested start" in out
    assert out.result_brief == "2 lines, track 2:00"


async def test_a_puppet_speaks_its_lines_in_its_own_voice(env: _Env) -> None:
    from jbrain.video import puppets

    tom = puppets.builtins()["tom"]
    await env.call(narration=["Ahoy there."], voice_of="tom")
    assert {p["voice"] for p in env.spoken} == {tom.voice}
    (line,) = env.manifest()["narration"]
    assert line["voice"] == tom.voice
    # A line in the owner's voice says so too, so a puppet can tell it isn't its own.
    await env.call(narration=["Read aloud."])
    assert env.manifest()["narration"][-1]["voice"] == "owner_voice"
    refused = await env.call(narration=["Hi."], voice_of="nobody")
    assert "Nothing was gathered." in refused


async def test_a_narrator_of_its_own_speaks_a_video_apart_from_read_aloud(env: _Env) -> None:
    env.store.narrator = "qwen3-ryan"
    await env.call(narration=["Our story."])
    assert {p["voice"] for p in env.spoken} == {"qwen3-ryan"}
    # Read-aloud's sound is its own voice's, not the narrator's.
    assert all("pitch" not in p and "chorus" not in p for p in env.spoken)
    # The narrator speaks with its own voice's sound, on either chip.
    env.store.values["voice_sounds"] = {"qwen3-ryan": {"pitch": 3.0, "robot": True}}
    env.store.narrator = "qwen3-npu-ryan"
    await env.call(narration=["Chapter two."])
    assert env.spoken[-1]["pitch"] == "3.0" and env.spoken[-1]["robot"] == "1"
    assert "chorus" not in env.spoken[-1]
    # A puppet's own voice still wins.
    await env.call(narration=["Ahoy."], voice_of="tom")
    assert env.spoken[-1]["voice"] != "qwen3-ryan"


async def test_recorded_lines_come_back_as_one_card_of_only_the_new_lines(env: _Env) -> None:
    first = await env.call(narration=["First line."])
    assert first.view is not None and first.view.view == "narration_lines"
    out = await env.call(narration=["Second line.", "Third line."])
    assert out.view is not None
    data = out.view.data
    assert data["manifest_id"] in out
    assert [(n["name"], n["text"]) for n in data["lines"]] == [
        ("n2.wav", "Second line."),
        ("n3.wav", "Third line."),
    ]
    assert all(n["duration_s"] > 0 for n in data["lines"])
    # By name only: no digest, no URL (invariant #9).
    assert "sha256" not in str(data) and "/api/" not in str(data)
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    assert (await env.call(audio=ATT_SONG)).view is None


async def test_a_line_keeps_its_puppet_mouth_cues(env: _Env) -> None:
    env.mouths["Tom here."] = [{"start": 0.0, "end": 0.3, "value": "C"}]
    await env.call(narration=["Tom here.", "No lips."])
    first, second = env.manifest()["narration"]
    assert first["mouth"] == [{"start": 0.0, "end": 0.3, "value": "C"}]
    assert "mouth" not in second


async def test_a_line_keeps_the_arm_gestures_its_tags_scripted(env: _Env) -> None:
    await env.call(narration=["[wave] Tom here.", "No arms."])
    assert sorted(p["text"] for p in env.spoken) == ["No arms.", "Tom here."]
    first, second = env.manifest()["narration"]
    assert first["text"] == "Tom here." and "gestures" not in second
    assert first["gestures"] == [{"start": 0.0, "gesture": "wave"}]
    assert "gestures wave at 0.0 s" in str(await env.call())


async def test_narration_without_a_track_spreads_over_its_own_length(env: _Env) -> None:
    out = await env.call(narration="Hello there.")
    (line,) = env.manifest()["narration"]
    total = line["duration_s"] + 2 * vat._NARRATION_AIR_S
    assert 0 < line["suggested_start_s"] < total - line["duration_s"] + 0.01
    assert out.result_brief == "1 line"


async def test_kept_narration_gets_new_starts_when_a_track_arrives(env: _Env) -> None:
    await env.call(narration=["First line."])
    before = env.manifest()["narration"][0]["suggested_start_s"]
    await env.call(narration=["Second line."])
    assert [n["name"] for n in env.manifest()["narration"]] == ["n1.wav", "n2.wav"]
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    await env.call(audio=ATT_SONG)
    after = env.manifest()["narration"]
    assert after[0]["name"] == "n1.wav" and after[0]["suggested_start_s"] != before
    assert len(env.spoken) == 2


async def test_no_speech_service_is_a_sentence_and_saves_nothing(env: _Env) -> None:
    env.tts_url = ""
    tool = vat.build_video_asset_handlers(
        blobs=cast(Any, env.blobs),
        maker=cast(Any, None),
        attachments=cast(Any, env.attachments),
        images=cast(Any, env.images),
        music=cast(Any, env.music),
        assets=cast(Any, env.assets),
        settings_store=cast(Any, _NarratorStore()),
        tts_url="",
    )["video_assets"]
    out = await tool({"narration": ["Hi."]}, cast(ToolContext, _Ctx()))
    assert out == (
        "This box has no speech service configured. The video can still be made without narration."
    )
    assert env.assets.saved == []


async def test_too_many_narration_lines_in_total_is_refused_before_speaking(env: _Env) -> None:
    await env.call(narration=[f"Line {i}." for i in range(40)])
    spoken = len(env.spoken)
    out = await env.call(narration=["One more."])
    assert out.startswith("A video takes at most 40 narration lines; with the 40 kept")
    assert "keep=false" in out
    assert len(env.spoken) == spoken and len(env.assets.saved) == 1


async def test_more_assets_than_a_render_takes_is_refused_before_speaking(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The per-kind caps keep the total under the render's; a lower one shows the check bites.
    monkeypatch.setattr(vat, "MAX_ENTRIES", 64)
    for n in range(40):
        row_id = f"dddd{n:04x}-0000-4000-8000-000000000000"
        _image(env, _jpeg(10 + n, 10), row_id)
    await env.call(pictures=[f"dddd{n:04x}-0000-4000-8000-000000000000" for n in range(40)])
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    out = await env.call(audio=ATT_SONG, narration=[f"Line {i}." for i in range(24)])
    assert out.startswith("A video takes at most 64 assets in all") and "would be 65" in out
    assert env.spoken == [] and env.hints == [] and len(env.assets.saved) == 1
    fits = await env.call(audio=ATT_SONG, narration=[f"Line {i}." for i in range(23)])
    assert fits.startswith("Video assets saved")


async def test_a_long_track_spreads_narration_only_over_what_a_recipe_plays(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    env.analysis = _analysis(duration=600.0, bpm=120.0)
    await env.call(audio=ATT_SONG, narration=["One.", "Two.", "Three."])
    lines = env.manifest()["narration"]
    assert lines[-1]["suggested_start_s"] + lines[-1]["duration_s"] <= recipes.AUTO_CAP_S
    assert lines[-1]["suggested_start_s"] > recipes.AUTO_CAP_S / 2


async def test_progress_is_shown_for_the_slow_steps(env: _Env) -> None:
    seen: list[str] = []
    env.attachments.add(ATT_SONG, env.blobs.add(b"song"), "audio/mpeg")
    ctx = cast(
        ToolContext,
        _Ctx(emit_progress=lambda _s, _t, _p, label: seen.append(label)),
    )
    await env.tool()({"audio": ATT_SONG, "narration": ["Hi."]}, ctx)
    assert seen == ["Finding the track's beats and bars", "Speaking 1 narration line(s)"]


# ---- the default clip probe ------------------------------------------------------------------


async def test_probe_clip_reads_duration_and_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[list[str]] = []

    async def duration(_path: Path) -> float:
        return 4.5

    async def run(cmd: list[str], *, timeout_s: float):
        calls.append(cmd)
        return 0, b"1280x720\n", b""

    monkeypatch.setattr(vat, "probe_duration_s", duration)
    monkeypatch.setattr(vat, "run_media_proc", run)
    assert await vat._probe_clip(tmp_path / "c") == (4.5, 1280, 720)
    assert "-protocol_whitelist" in calls[0]

    async def fails(cmd: list[str], *, timeout_s: float):
        raise TimeoutError

    monkeypatch.setattr(vat, "run_media_proc", fails)
    assert await vat._probe_clip(tmp_path / "c") == (4.5, None, None)

    async def garbage(cmd: list[str], *, timeout_s: float):
        return 1, b"", b"error"

    monkeypatch.setattr(vat, "run_media_proc", garbage)
    assert await vat._probe_clip(tmp_path / "c") == (4.5, None, None)


async def test_a_bed_whose_music_stops_early_is_named_in_every_summary(env: _Env) -> None:
    # The owner's 90 s bed that "likely contains a lot of silence" (2026-12-20).
    a = _analysis(duration=90.0)
    rms = np.concatenate([np.full(30 * 50, 0.6), np.zeros(30 * 40)])
    env.analysis = AudioAnalysis(**{**a.__dict__, "rms": rms})
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)

    out = await env.call(audio=ATT_SONG)

    assert env.manifest()["track"]["silences"] == [[50.0, 90.0]]
    assert "WARNING, the track is silent at 0:50.0-1:30.0: its music stops at 0:50.0" in out
    again = await env.call()
    assert "its music stops at 0:50.0" in again


async def test_a_bed_that_plays_through_carries_no_silences(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)
    out = await env.call(audio=ATT_SONG)
    assert "silences" not in env.manifest()["track"] and "WARNING" not in out


async def test_a_tracks_fades_and_how_to_repeat_it_are_in_the_summary(env: _Env) -> None:
    # A generated song: 8 s rising in, a body, and 15 s fading away (owner, 2026-12-28: the
    # repeats of a short track dipped through both fades).
    a = _analysis(duration=60.0)
    t = np.arange(60 * 30) / 30
    rms = np.full(len(t), 0.5)
    rms[t < 8] = 0.5 * 10 ** (-40 * (1 - t[t < 8] / 8) / 20)
    late = t > 45
    rms[late] = 0.5 * 10 ** (-50 * (t[late] - 45) / 15 / 20)
    env.analysis = AudioAnalysis(**{**a.__dict__, "rms": rms})
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)

    out = await env.call(audio=ATT_SONG)

    start, end = env.manifest()["track"]["body_s"]
    assert 6.5 < start < 8.0 and 45.5 < end < 47.0
    assert "Its music fades in until 0:07" in out and "starts fading out at 0:4" in out
    assert 'data-crossfade="S" on the later copy' in out
    assert "data-crossfade" in await env.call()


async def test_a_bed_that_is_only_a_faint_noise_floor_is_silent(env: _Env) -> None:
    a = _analysis(duration=30.0)
    env.analysis = AudioAnalysis(**{**a.__dict__, "rms": np.full(900, 0.6), "peak_dbfs": -80.0})
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)
    out = await env.call(audio=ATT_SONG)
    assert env.manifest()["track"]["silences"] == [[0.0, 30.0]]
    assert "WARNING, the track is silent at 0:00.0-0:30.0." in out


# ---- a builder's gathering (BUILDER_AGENTS_PLAN B4c) ------------------------------------------

CHILD = "dddd0001-0000-4000-8000-000000000001"


def _builder(handover: set[str] | None = None) -> ToolContext:
    from types import SimpleNamespace

    from jbrain.agent.tree import TreeState

    tree = TreeState()
    tree.handover |= handover or set()
    return cast(
        ToolContext,
        _Ctx(agent_session_id=CHILD, depth=1, tree=tree, helper=SimpleNamespace(chat=CHAT)),
    )


async def test_a_builder_gathers_only_its_crews_work_and_what_jerv_handed_it(env: _Env) -> None:
    crew_pic = _image(env, _jpeg(400, 300), IMG1)
    env.images.crew.add(crew_pic)
    owners_pic = _image(env, _jpeg(320, 240), IMG2)
    env.attachments.add(ATT_PHOTO, env.blobs.add(_png(300, 400)), "image/png")
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)
    env.music.add(_Row(uuid.UUID(MUSIC), env.blobs.add(b"ID3 track"), "audio/mpeg"))
    tool = env.tool()

    for args, said in (
        ({"pictures": [owners_pic]}, "jerv handed over"),
        ({"pictures": [ATT_PHOTO]}, "jerv handed over"),
        ({"audio": ATT_SONG}, "No track with that id is yours to use"),
        ({"audio": MUSIC}, "No track with that id is yours to use"),
    ):
        out = str(await tool(args, _builder()))
        assert said in out, (args, out)
        # No hint names what kind of thing the owner's id is.
        assert "is a picture" not in out and "is a music track" not in out
    assert env.assets.saved == []

    handed = _builder({f"img:{owners_pic}", f"att:{ATT_PHOTO}", f"music:{MUSIC}"})
    await tool({"pictures": [crew_pic[:8], owners_pic, ATT_PHOTO], "audio": MUSIC}, handed)
    chat, saved = env.assets.saved[-1]
    # The manifest is the builder's own session's, as its pages and renders are.
    assert chat == uuid.UUID(CHILD)
    assert len(saved.manifest["pictures"]) == 3 and saved.manifest["track"] is not None
    # A handed-over upload is read in jerv's chat, where it was attached.
    assert CHAT in env.attachments.contexts


# ---- long narration in the background ---------------------------------------------------------

# Over BACKGROUND_SPEECH_S at 16 characters a second: 12 lines of 100 characters is 75 s.
_LONG = [f"Line {i}: " + "word " * 19 for i in range(12)]


async def _landed(env: _Env) -> None:
    (pending,) = env.narrations.pending_for(uuid.UUID(CHAT))
    await asyncio.wait_for(pending.ended.wait(), timeout=5)


def test_predicted_speech_follows_length_and_the_owner_s_speed() -> None:
    lines = ["x" * 160]
    assert vat.predicted_speech_s(lines, None) == pytest.approx(10.0)
    fast = panel_agent.Voice(params={"voice": "v", "speed": "2.0"}, lexicon={})
    assert vat.predicted_speech_s(lines, fast) == pytest.approx(5.0)
    odd = panel_agent.Voice(params={"voice": "v", "speed": "quick"}, lexicon={})
    assert vat.predicted_speech_s(lines, odd) == pytest.approx(10.0)
    assert vat.predicted_speech_s([], None) == 0.0
    assert vat.predicted_speech_s(_LONG, None) > vat.BACKGROUND_SPEECH_S


async def test_a_short_narration_still_speaks_inside_the_call(env: _Env) -> None:
    out = await env.call(narration=[f"Line {i}." for i in range(40)])
    assert out.startswith("Video assets saved")
    assert env.narrations.pending_for(uuid.UUID(CHAT)) == []


async def test_a_long_narration_returns_at_once_and_saves_when_it_lands(env: _Env) -> None:
    _image(env, _jpeg(40, 30), IMG1)
    env.gate = asyncio.Event()
    out = await env.call(pictures=[IMG1], narration=_LONG)
    assert out.startswith("Speaking 12 narration lines in the background: about 1 min")
    assert out.result_brief == "Speaking 12 lines in the background"
    assert env.assets.saved == []

    status = await env.call()
    assert status.startswith("The narration of 12 lines is still being spoken: 0 of 12 done")
    refused = await env.call(narration=["One more."])
    assert refused.startswith("Nothing was gathered:") and "stop_narration" in refused

    env.gate.set()
    await _landed(env)
    m = env.manifest()
    assert [p["name"] for p in m["pictures"]] == ["p1.jpg"]
    assert [n["name"] for n in m["narration"]] == [f"n{i}.wav" for i in range(1, 13)]
    assert all("suggested_start_s" in n for n in m["narration"])

    handed = await env.call()
    assert handed.startswith("Video assets saved")
    assert handed.view is not None and len(handed.view.data["lines"]) == 12
    # Handed over once: the next look reports the chat's assets as usual.
    assert (await env.call()).startswith("This chat has video assets")


async def test_the_wait_ends_with_a_sentence_saying_how_it_ended(env: _Env) -> None:
    await env.call(narration=_LONG)
    (pending,) = env.narrations.pending_for(uuid.UUID(CHAT))
    await asyncio.wait_for(pending.ended.wait(), timeout=5)
    assert "spoken and saved" in pending.outcome()


async def test_stop_narration_drops_it_and_saves_nothing(env: _Env) -> None:
    env.gate = asyncio.Event()
    await env.call(narration=_LONG)
    out = await env.call(stop_narration=True)
    assert out.startswith("Stopped the narration")
    assert env.assets.saved == [] and env.narrations.pending_for(uuid.UUID(CHAT)) == []
    # Nothing is handed over later for a narration jerv itself dropped.
    assert (await env.call()).startswith("Give video_assets something")
    assert (await env.call(stop_narration=True)).startswith("No narration is being spoken")
    assert (await env.call(stop_narration="maybe")) == "`stop_narration` must be true or false."


async def test_a_background_narration_that_fails_says_so_once(env: _Env) -> None:
    async def broken(_params: dict[str, str]) -> bytes:
        raise httpx.ConnectError("down")

    tool = vat.build_video_asset_handlers(
        blobs=cast(Any, env.blobs),
        maker=cast(Any, None),
        attachments=cast(Any, env.attachments),
        images=cast(Any, env.images),
        music=cast(Any, env.music),
        assets=cast(Any, env.assets),
        settings_store=cast(Any, _NarratorStore()),
        tts_url="http://tts",
        tts_fetch=broken,
        narrations=env.narrations,
    )["video_assets"]
    ctx = cast(ToolContext, _Ctx())
    await tool({"narration": _LONG}, ctx)
    (pending,) = env.narrations.pending_for(uuid.UUID(CHAT))
    await asyncio.wait_for(pending.ended.wait(), timeout=5)
    assert "did not finish: The speech service failed" in pending.outcome()
    assert env.assets.saved == []
    _image(env, _jpeg(40, 30), IMG1)
    out = await tool({"pictures": [IMG1]}, ctx)
    assert out.startswith("An earlier narration did not finish: The speech service failed")
    assert "Video assets saved" in out
    assert not (await tool({"pictures": [IMG1]}, ctx)).startswith("An earlier")


async def test_a_long_narration_is_refused_up_front_without_a_speech_service(env: _Env) -> None:
    tool = vat.build_video_asset_handlers(
        blobs=cast(Any, env.blobs),
        maker=cast(Any, None),
        attachments=cast(Any, env.attachments),
        images=cast(Any, env.images),
        music=cast(Any, env.music),
        assets=cast(Any, env.assets),
        settings_store=cast(Any, _NarratorStore()),
        tts_url="",
        narrations=env.narrations,
    )["video_assets"]
    out = await tool({"narration": _LONG}, cast(ToolContext, _Ctx()))
    assert out.startswith("This box has no speech service configured.")
    assert env.narrations.pending_for(uuid.UUID(CHAT)) == []
    over = await env.call(narration=["x" * 1001] * 2)
    assert over == (
        "A narration line is over 1000 characters. The video can still be made without narration."
    )
    # Counted as spoken, tags out: a tags-only line is empty, and tags never push one over.
    empty = await env.call(narration=["x" * 1000, "[wave] [shrug]"] * 2)
    assert empty == "A narration line is empty. The video can still be made without narration."
    assert vat.predicted_speech_s(["[wave] " + "x" * 16], None) == vat.predicted_speech_s(
        ["x" * 16], None
    )


async def test_a_builder_speaks_a_long_narration_inside_the_call(env: _Env) -> None:
    ctx = cast(ToolContext, _Ctx(depth=1))
    out = await env.tool()({"narration": _LONG}, ctx)
    assert out.startswith("Video assets saved")
    assert len(env.manifest()["narration"]) == 12
    assert env.narrations.pending_for(uuid.UUID(CHAT)) == []


async def test_a_stop_mid_speech_saves_nothing(env: _Env) -> None:
    env.gate = asyncio.Event()
    await env.call(narration=_LONG)
    for _ in range(5):
        await asyncio.sleep(0)
    out = await env.call(stop_narration=True)
    assert out.startswith("Stopped the narration")
    env.gate.set()
    await asyncio.sleep(0)
    assert env.assets.saved == []


async def test_a_stop_that_lands_during_the_save_keeps_what_was_saved(env: _Env) -> None:
    saving, release = asyncio.Event(), asyncio.Event()
    save = env.assets.save

    async def slow_save(session: object, chat: uuid.UUID, manifest: dict) -> _Saved:
        saving.set()
        await release.wait()
        return await save(session, chat, manifest)

    env.assets.save = slow_save  # type: ignore[method-assign]
    await env.call(narration=_LONG)
    await asyncio.wait_for(saving.wait(), timeout=5)
    # Two stops close together: the second cancel must not cut the save either.
    stopping = asyncio.ensure_future(env.call(stop_narration=True))
    again = asyncio.ensure_future(env.call(stop_narration=True))
    await asyncio.sleep(0)
    release.set()
    out = await stopping
    assert out.startswith("The narration had already been spoken and saved. Video assets saved")
    assert out.view is not None and len(out.view.data["lines"]) == 12
    assert "already been spoken and saved" in await again
    assert len(env.manifest()["narration"]) == 12


async def test_a_gathering_call_takes_a_finished_narration_without_a_note(env: _Env) -> None:
    await env.call(narration=_LONG)
    await _landed(env)
    _image(env, _jpeg(40, 30), IMG1)
    out = await env.call(pictures=[IMG1])
    assert out.startswith("Video assets saved")
    assert len(env.manifest()["narration"]) == 12
    assert (await env.call()).startswith("This chat has video assets")


# ---- songs that follow the soundtrack (2026-12-28) ---------------------------------------------

ATT_SONG2 = "bbbb0005-0000-4000-8000-000000000005"


async def test_more_audio_follows_the_soundtrack_as_track2(env: _Env) -> None:
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)
    env.attachments.add(ATT_SONG2, env.blobs.add(b"fLaC bytes"), "audio/flac", size=10)

    out = await env.call(audio=ATT_SONG, more_audio=[ATT_SONG2])

    m = env.manifest()
    assert m["track"]["name"] == "track.mp3"
    [more] = m["more_tracks"]
    assert more["name"] == "track2.flac" and more["duration_s"] == m["track"]["duration_s"]
    # Each song keeps its own audio data, so a master mixed at build can lay its sung lines out.
    assert env.blobs.data[more["audio_data_sha256"]].startswith(b"window.__audio=")
    assert "Then: track2.flac" in out and "the mix crossfades each join" in out
    # Kept by a later call that gathers something else, cleared by an empty list.
    _image(env, _jpeg(50, 40), IMG1)
    await env.call(pictures=[IMG1])
    assert [t["name"] for t in env.manifest()["more_tracks"]] == ["track2.flac"]
    await env.call(more_audio=[])
    assert env.manifest()["more_tracks"] == []


async def test_more_audio_needs_a_soundtrack(env: _Env) -> None:
    env.attachments.add(ATT_SONG2, env.blobs.add(b"fLaC bytes"), "audio/flac", size=10)
    out = await env.call(more_audio=[ATT_SONG2])
    assert "give `audio` first" in out


async def test_ids_with_the_chats_kind_tag_are_read(env: _Env) -> None:
    """find_artifacts names an upload `att:<id>`, and the model copies it so: on the box the
    first video_assets call of a song video refused both tracks (2026-12-29)."""
    env.attachments.add(ATT_SONG, env.blobs.add(b"ID3 mp3 bytes"), "audio/mpeg", size=13)
    env.attachments.add(ATT_SONG2, env.blobs.add(b"fLaC bytes"), "audio/flac", size=10)

    await env.call(audio=f"att:{ATT_SONG}", more_audio=[f"att:{ATT_SONG2}"])

    m = env.manifest()
    assert m["track"]["name"] == "track.mp3"
    assert [t["name"] for t in m["more_tracks"]] == ["track2.flac"]
