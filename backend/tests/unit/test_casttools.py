"""Jerv's `cast_to_tv` (agent/casttools.py), its card's executor, and the "This chat" grant.

What is pinned: the owner's words name a TV ("my parents' TV" is "Parents"); a TV in use is
refused before any card; without a grant each cast waits on a card that names one TV and
carries the frame drawn now, and nothing reaches the TVs; a grant from that card lets the chat
cast to that TV, and only that TV, without asking; an approved card casts its own frame and a
TV that turned busy since holds the card rather than reporting it cast. The cast service and
the stores are faked; the record and the CHECK are test_cast_notice_pg's and
test_proposal_kinds_pg's.
"""

from __future__ import annotations

import hashlib
import io
import tempfile
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from PIL import Image

from jbrain.agent import casttools as C
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.proposals import LeafRefused, NodeRow, ProposalRow
from jbrain.api import cast_notices as cast_api
from jbrain.cameras.config import CameraConfig
from jbrain.cast.screens import NOT_SEEN_YET
from jbrain.cast.service import CastRefused, CastView, ControlOut, TvOutcome, VolumeOut
from jbrain.db.session import SessionContext
from jbrain.settings_store import SqlSettingsStore
from jbrain.stream import ChannelVideo, StreamError

PARENTS, BIG, TWINS, DEN = "tv-parents", "tv-big", "tv-twins", "tv-den"
TVS = [
    {"id": BIG, "name": "Big TV", "state": "idle", "why": "nothing open"},
    {"id": PARENTS, "name": "Parents", "state": "standby", "why": "off"},
    {"id": TWINS, "name": "Twins Room", "state": "busy", "why": "Netflix open"},
    {"id": DEN, "name": "Den", "state": "unknown", "why": "not connected"},
]
CHAT = "chat-1"
OWNER_CTX = SessionContext(principal_id="owner-1", principal_kind="owner")


def _png(w: int = 640, h: int = 480) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (40, 90, 200)).save(buf, format="PNG")
    return buf.getvalue()


class FakeCasts:
    def __init__(self, outcome: str = "shown", why: str = "") -> None:
        self.sent: list[dict[str, Any]] = []
        self.outcome, self.why = outcome, why
        self.down = False

    async def tvs(self) -> dict[str, Any]:
        if self.down:
            raise HTTPException(503, detail="cast sidecar unreachable")
        return {"tvs": TVS}

    async def send(self, **kw: Any) -> CastView:
        self.sent.append(kw)
        tv = kw["tv_ids"][0]
        name = next(t["name"] for t in TVS if t["id"] == tv)
        return CastView(
            "n1",
            kw["sender"],
            kw["title"],
            kw["body"],
            kw["seconds"],
            datetime.now(UTC),
            None,
            [TvOutcome(tv, name, self.outcome, self.why, "c1")],
        )

    async def play(self, **kw: Any) -> CastView:
        # A video's clip is a file that is gone once the cast returns: keep what it held.
        if isinstance(kw.get("clip"), Path):
            kw["clip"] = kw["clip"].read_bytes()
        self.sent.append({"play": True, **kw})
        tv = kw["tv_ids"][0]
        name = next(t["name"] for t in TVS if t["id"] == tv)
        return CastView(
            "n2",
            kw["sender"],
            kw["title"],
            "",
            round(kw["clip_seconds"]),
            datetime.now(UTC),
            None,
            [TvOutcome(tv, name, self.outcome, self.why, "c2")],
        )

    async def youtube(self, **kw: Any) -> CastView:
        self.sent.append({"youtube": True, **kw})
        tv = kw["tv_ids"][0]
        name = next(t["name"] for t in TVS if t["id"] == tv)
        return CastView(
            "n3",
            kw["sender"],
            kw["title"],
            "",
            kw["seconds"],
            datetime.now(UTC),
            None,
            [TvOutcome(tv, name, self.outcome, self.why, "c3")],
        )

    async def live(self, **kw: Any) -> CastView:
        self.sent.append({"live": True, **kw})
        tv = kw["tv_ids"][0]
        name = next(t["name"] for t in TVS if t["id"] == tv)
        return CastView(
            "n4",
            kw["sender"],
            f"{kw['camera_name']} · live",
            "",
            kw["seconds"],
            datetime.now(UTC),
            None,
            [TvOutcome(tv, name, self.outcome, self.why, "c4")],
        )

    def live_now(self) -> list[Any]:
        return list(getattr(self, "up", []))


class FakeProposals:
    def __init__(self, fail: bool = False) -> None:
        self.staged: list[tuple[SessionContext, Any]] = []
        self.fail = fail

    async def stage(self, ctx: SessionContext, *, principal_id: str, spec: Any) -> str:
        if self.fail:
            raise RuntimeError("db down")
        self.staged.append((ctx, spec))
        return "prop-1"


class Grants:
    def __init__(self, *allowed: tuple[str, str]) -> None:
        self.allowed = set(allowed)

    async def __call__(self, _ctx: SessionContext, chat: str | None, tv: str) -> bool:
        return (chat or "", tv) in self.allowed


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The frames kept as chat images; the picture any id resolves to is one blue PNG."""
    frames: list[bytes] = []

    async def persist(*_a: Any, data: bytes, **_kw: Any) -> Any:
        frames.append(data)
        return SimpleNamespace(id=uuid.UUID(int=len(frames)))

    async def resolve(image_id: str, attachment_id: str, **_kw: Any) -> Any:
        if image_id == "missing":
            return "No generated image with that id is in this chat."
        return _png(), "sha"

    monkeypatch.setattr(C, "persist_chat_image", persist)
    monkeypatch.setattr(C, "resolve_source", resolve)
    monkeypatch.setattr(C, "chat_image_view", lambda row: f"view:{row.id}")
    return frames


def _tool(
    casts: FakeCasts | None = None,
    grants: Grants | None = None,
    proposals: FakeProposals | None = None,
    fetch: Any = None,
    speak: Any = None,
    youtube: Any = None,
    cameras: Any = None,
    live_streams: Any = None,
    live_search: Any = None,
    briefings: Any = None,
) -> Any:
    async def meta() -> str:
        return "Jerv · via jbrain · 13:05"

    handlers = C.build_cast_handlers(
        casts or FakeCasts(),  # type: ignore[arg-type]
        maker=None,  # type: ignore[arg-type]
        blobs=None,  # type: ignore[arg-type]
        images=None,  # type: ignore[arg-type]
        attachments=None,  # type: ignore[arg-type]
        granted=grants or Grants(),
        meta=meta,
        proposals=FakeProposals() if proposals is None else proposals,  # type: ignore[arg-type]
        fetch=fetch,
        speak=speak,
        youtube=youtube,
        cameras=cameras,
        live_streams=live_streams or _no_lookup,
        live_search=live_search or _no_lookup,
        briefings=briefings,
    )
    return handlers["cast_to_tv"]


def _no_lookup(_target: str) -> list[ChannelVideo]:
    raise AssertionError("no live lookup expected")


def _ctx(chat: str | None = CHAT) -> ToolContext:
    return ToolContext(session=OWNER_CTX, scopes=(), agent_session_id=chat)


def _text(out: str | ToolOutput) -> str:
    return str(out)


@pytest.mark.parametrize(
    ("said", "tv"),
    [
        ("Parents", PARENTS),
        ("parents TV", PARENTS),
        ("my parents' TV", PARENTS),
        ("the parent's television", PARENTS),
        ("big tv", BIG),
        ("twins", TWINS),
        (BIG, BIG),
    ],
)
def test_the_owners_words_name_one_tv(said: str, tv: str) -> None:
    got = C.match_tv(TVS, said)
    assert isinstance(got, dict) and got["id"] == tv


@pytest.mark.parametrize("said", ["kitchen", "tv", ""])
def test_a_name_that_is_no_one_tv_lists_them(said: str) -> None:
    got = C.match_tv(TVS, said)
    assert isinstance(got, str) and "'Parents'" in got and "'Big TV'" in got


def test_two_tvs_that_fit_are_not_guessed_between() -> None:
    two = [{"id": "a", "name": "Kids Room"}, {"id": "b", "name": "Kids Den"}]
    assert isinstance(C.match_tv(two, "kids"), str)


async def test_no_tv_lists_them_with_what_each_would_do(kept: list[bytes]) -> None:
    out = _text(await _tool()({}, _ctx()))
    assert "Big TV: on and idle" in out
    assert "Parents: off (a cast would wake it" in out
    assert "Twins Room: in use (Netflix open)" in out
    assert "Den: not reachable" in out
    assert kept == []


async def test_a_cast_waits_on_a_card_for_that_one_tv(kept: list[bytes]) -> None:
    casts, cards = FakeCasts(), FakeProposals()
    out = await _tool(casts, proposals=cards)({"tv": "parents TV", "image_id": "img-1"}, _ctx())
    assert isinstance(out, ToolOutput) and out.proposal is not None
    assert out.proposal.kind == "cast" and "waiting on their approval" in str(out)
    assert casts.sent == []  # nothing reaches a TV before the owner says so
    ((stager, spec),) = cards.staged
    assert spec.kind == "cast" and spec.session_id == CHAT and spec.title == "Cast to Parents"
    # Jerv's chat reads no knowledge base, so the card files under `general` alone.
    assert spec.domain == "general" and stager.domain_scopes == ("general",)
    (node,) = spec.nodes
    assert node.op == C.CAST_OP
    assert node.preview["tv_id"] == PARENTS and node.preview["woke"] is True
    assert node.preview["image"] == str(uuid.UUID(int=1))
    # A picture alone is held to the screen whole: a 1920x1080 frame, kept for the card.
    (frame,) = kept
    assert Image.open(io.BytesIO(frame)).size == (1920, 1080)


async def test_words_with_the_picture_are_drawn_onto_the_frame(kept: list[bytes]) -> None:
    cards = FakeProposals()
    await _tool(proposals=cards)(
        {"tv": "Big TV", "image_id": "img-1", "title": "Dinner", "body": "Come down"}, _ctx()
    )
    preview = cards.staged[0][1].nodes[0].preview
    assert preview["title"] == "Dinner" and preview["text"] == "Come down"
    assert preview["woke"] is False
    assert Image.open(io.BytesIO(kept[0])).size == (1920, 1080)


async def test_a_granted_tv_casts_at_once_and_says_how_it_went(kept: list[bytes]) -> None:
    casts, cards = FakeCasts(outcome="woke"), FakeProposals()
    tool = _tool(casts, Grants((CHAT, PARENTS)), cards)
    out = await tool({"tv": "Parents", "image_id": "img-1", "seconds": 999}, _ctx())
    assert isinstance(out, ToolOutput) and out.proposal is None
    assert "woke it" in str(out) and "stays on" in str(out)
    assert out.view is None  # the frame stays out of the chat unless asked
    shown = await tool({"tv": "Parents", "image_id": "img-1", "show": True}, _ctx())
    assert isinstance(shown, ToolOutput) and shown.view == f"view:{uuid.UUID(int=2)}"
    sent = casts.sent[0]
    assert sent["tv_ids"] == [PARENTS] and sent["sender"] == "jerv"
    assert sent["frame"] == kept[0] and sent["seconds"] == 300
    assert cards.staged == []


async def test_a_grant_is_for_that_tv_in_that_chat_only(kept: list[bytes]) -> None:
    casts, cards = FakeCasts(), FakeProposals()
    tool = _tool(casts, Grants((CHAT, PARENTS)), cards)
    await tool({"tv": "Big TV", "image_id": "img-1"}, _ctx())
    await tool({"tv": "Parents", "image_id": "img-1"}, _ctx("chat-2"))
    await tool({"tv": "Parents", "image_id": "img-1"}, _ctx(None))
    assert casts.sent == [] and len(cards.staged) == 3


@pytest.mark.parametrize(("outcome", "said"), [("skipped", "didn't take it"), ("failed", "failed")])
async def test_a_granted_cast_the_tv_turned_down_says_so(
    kept: list[bytes], outcome: str, said: str
) -> None:
    casts = FakeCasts(outcome=outcome, why="Netflix open")
    out = await _tool(casts, Grants((CHAT, BIG)))({"tv": "Big TV", "title": "Hi"}, _ctx())
    assert isinstance(out, ToolOutput) and said in str(out) and out.result_brief == "not shown"


@pytest.mark.parametrize("tv", ["Twins Room", "Den"])
async def test_a_tv_that_would_not_take_it_is_refused_before_any_card(
    kept: list[bytes], tv: str
) -> None:
    cards = FakeProposals()
    out = await _tool(proposals=cards)({"tv": tv, "image_id": "img-1"}, _ctx())
    assert isinstance(out, str) and out.startswith("Not cast")
    assert cards.staged == [] and kept == []


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"tv": "Big TV"}, "Give a picture"),
        ({"tv": "Big TV", "body": "x"}, "under a `title`"),
        ({"tv": "Big TV", "image_id": "a", "attachment_id": "b"}, "not both"),
        ({"tv": "Big TV", "image_id": "missing"}, "No generated image"),
        ({"tv": "Big TV", "title": "x" * 121}, "at most 120 bytes"),
        ({"tv": "Big TV", "title": "Hi", "seconds": "soon"}, "whole number"),
        ({"tv": "Kitchen", "title": "Hi"}, "No one TV"),
    ],
)
async def test_a_bad_call_is_told_what_to_fix(
    kept: list[bytes], args: dict[str, Any], said: str
) -> None:
    out = await _tool()(args, _ctx())
    assert isinstance(out, str) and said in out and kept == []


async def test_the_tvs_down_is_said_plainly(kept: list[bytes]) -> None:
    casts = FakeCasts()
    casts.down = True
    out = await _tool(casts)({"tv": "Parents", "title": "Hi"}, _ctx())
    assert isinstance(out, str) and "can't be reached" in out


async def test_a_card_that_cannot_be_put_casts_nothing(kept: list[bytes]) -> None:
    casts = FakeCasts()
    out = await _tool(casts, proposals=FakeProposals(fail=True))(
        {"tv": "Big TV", "title": "Hi"}, _ctx()
    )
    assert isinstance(out, str) and "couldn't be made" in out and casts.sent == []
    no_owner = ToolContext(session=SessionContext(principal_kind="owner"), scopes=())
    out = await _tool(casts)({"tv": "Big TV", "title": "Hi"}, no_owner)
    assert isinstance(out, str) and "needs the owner's approval" in out and casts.sent == []


# ---- the approved card ------------------------------------------------------------------------


class FakeImages:
    async def get(self, _session: Any, image_id: str) -> Any:
        return SimpleNamespace(blob_sha256="sha-frame") if image_id == "img-1" else None


class FakeBlobs:
    async def get(self, sha: str) -> bytes:
        assert sha == "sha-frame"
        return b"the frame"


@pytest.fixture
def no_db(monkeypatch: pytest.MonkeyPatch) -> None:
    @asynccontextmanager
    async def session(*_a: Any) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(C, "scoped_session", session)


def _card(kind: str = "cast", **preview: Any) -> tuple[ProposalRow, NodeRow]:
    p = {"tv_id": PARENTS, "image": "img-1", "title": "", "text": "", "seconds": 45, **preview}
    return (
        ProposalRow("p1", kind, "staged", "general", "Cast to Parents", None, CHAT),
        NodeRow("n1", None, "leaf", C.CAST_OP, "Cast to Parents", p, (), "approved"),
    )


def _executor(casts: FakeCasts, cameras: Any = None, briefings: Any = None) -> Any:
    return C.cast_executor(
        casts,  # type: ignore[arg-type]
        maker=None,  # type: ignore[arg-type]
        blobs=FakeBlobs(),  # type: ignore[arg-type]
        images=FakeImages(),  # type: ignore[arg-type]
        cameras=cameras,
        briefings=briefings,
    )


async def test_an_approved_card_casts_its_own_frame(no_db: None) -> None:
    casts = FakeCasts()
    await _executor(casts)(OWNER_CTX, *_card())
    (sent,) = casts.sent
    assert sent["frame"] == b"the frame" and sent["tv_ids"] == [PARENTS]
    assert sent["seconds"] == 45 and sent["title"] == "A picture from Jerv"


async def test_a_tv_busy_since_the_card_holds_it(no_db: None) -> None:
    with pytest.raises(LeafRefused, match="Netflix open"):
        await _executor(FakeCasts("skipped", "Netflix open"))(OWNER_CTX, *_card())


@pytest.mark.parametrize(
    ("card", "said"),
    [
        (_card(kind="jcontrol"), "not a cast card"),
        (_card(tv_id=""), "no TV"),
        (_card(image="img-2"), "gone"),
    ],
)
async def test_a_card_that_is_not_a_whole_cast_casts_nothing(
    no_db: None, card: tuple[ProposalRow, NodeRow], said: str
) -> None:
    casts = FakeCasts()
    with pytest.raises(LeafRefused, match=said):
        await _executor(casts)(OWNER_CTX, *card)
    assert casts.sent == []


async def test_a_refused_send_holds_the_card(no_db: None, monkeypatch: pytest.MonkeyPatch) -> None:
    casts = FakeCasts()

    async def refuse(**_kw: Any) -> CastView:
        raise CastRefused("bad_picture", status=415)

    monkeypatch.setattr(casts, "send", refuse)
    with pytest.raises(LeafRefused, match="can't be read"):
        await _executor(casts)(OWNER_CTX, *_card())


async def test_other_leaves_are_not_its_business(no_db: None) -> None:
    casts = FakeCasts()
    prop, node = _card()
    await _executor(casts)(
        OWNER_CTX, prop, NodeRow("n2", None, "leaf", "add_note", "x", {}, (), "approved")
    )
    assert casts.sent == []


# ---- "This chat" ------------------------------------------------------------------------------


#: The fake store reads no session.
NO_CTX: Any = None


class FakeStore(SqlSettingsStore):
    """The real grant logic over a dict instead of the settings table."""

    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, ctx: Any, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    async def upsert(self, ctx: Any, key: str, value: Any) -> None:
        self.values[key] = value


CARD_P = str(uuid.UUID(int=11))
CARD_B = str(uuid.UUID(int=12))
CARD_MC = str(uuid.UUID(int=13))
CARD_LOOSE = str(uuid.UUID(int=14))
CARD_DONE = str(uuid.UUID(int=15))
CARD_TWO = str(uuid.UUID(int=16))
CARD_NONE = str(uuid.UUID(int=17))


class FakeCards:
    rows: dict[str, tuple[str, str | None, str, list[str]]] = {  # noqa: RUF012
        CARD_P: ("cast", CHAT, "staged", [PARENTS]),
        CARD_B: ("cast", "chat-2", "staged", [BIG]),
        CARD_MC: ("minecraft", CHAT, "staged", [PARENTS]),
        CARD_LOOSE: ("cast", None, "staged", [PARENTS]),
        CARD_DONE: ("cast", CHAT, "enacted", [PARENTS]),
        CARD_TWO: ("cast", CHAT, "staged", [PARENTS, BIG]),
    }

    async def load(self, _ctx: Any, proposal_id: str) -> tuple[Any, list[Any]]:
        if proposal_id not in self.rows:
            raise ValueError("no such proposal")
        kind, chat, status, tvs = self.rows[proposal_id]
        nodes = [
            NodeRow(f"n{i}", None, "leaf", C.CAST_OP, "Cast", {"tv_id": tv}, (), "pending")
            for i, tv in enumerate(tvs)
        ]
        return ProposalRow(proposal_id, kind, status, "general", "Cast", None, chat), nodes


OWNER: Any = SimpleNamespace(id="o", label="owner", kind="owner")


def _req(store: FakeStore) -> Any:
    state = SimpleNamespace(settings_store=store, agent_proposals=FakeCards())
    return SimpleNamespace(app=SimpleNamespace(state=state))


async def test_this_chat_lets_that_chat_cast_to_that_tv_for_a_week(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from jbrain import settings_store as store_mod

    now = [1000.0]
    monkeypatch.setattr(store_mod.time, "time", lambda: now[0])
    store = FakeStore()
    assert not await store.cast_granted(NO_CTX, CHAT, PARENTS)
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_P), _req(store), OWNER)
    assert await store.cast_granted(NO_CTX, CHAT, PARENTS)
    assert not await store.cast_granted(NO_CTX, CHAT, BIG)  # another TV asks again
    assert not await store.cast_granted(NO_CTX, "chat-2", PARENTS)  # another chat asks again
    assert not await store.cast_granted(NO_CTX, None, PARENTS)
    now[0] += 6 * 24 * 3600
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_B), _req(store), OWNER)
    assert await store.cast_granted(NO_CTX, CHAT, PARENTS)
    now[0] += 2 * 24 * 3600
    assert not await store.cast_granted(NO_CTX, CHAT, PARENTS)
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_B), _req(store), OWNER)
    assert store.values["cast_tv_grants"].keys() == {"chat-2"}  # expired, dropped


@pytest.mark.parametrize(
    ("card", "status"),
    [
        (CARD_MC, 404),
        (CARD_LOOSE, 404),
        (CARD_TWO, 404),
        (CARD_NONE, 404),
        ("not-a-uuid", 404),
        (CARD_DONE, 409),
    ],
)
async def test_a_grant_needs_a_waiting_one_tv_cast_card_from_a_chat(card: str, status: int) -> None:
    store = FakeStore()
    with pytest.raises(HTTPException) as err:
        await cast_api.owner_grant(cast_api.GrantIn(proposal_id=card), _req(store), OWNER)
    assert err.value.status_code == status and store.values == {}


@pytest.mark.parametrize(
    "stored", [None, "x", [1], {CHAT: True}, {CHAT: {PARENTS: "9e99"}}, {CHAT: {PARENTS: True}}]
)
async def test_junk_grants_allow_nothing(stored: Any) -> None:
    store = FakeStore()
    if stored is not None:
        store.values["cast_tv_grants"] = stored
    assert not await store.cast_granted(NO_CTX, CHAT, PARENTS)
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_B), _req(store), OWNER)
    assert store.values["cast_tv_grants"].keys() == {"chat-2"}


# ---- sound and motion (K3) --------------------------------------------------------------------

FILES = {
    "music:abcd1234": [("music-abcd1234.mp3", b"the track")],
    "genvideo:feed1234": [("video-feed1234.mp4", b"the film")],
    "img:cafe1234": [("img-cafe1234.png", None)],
    "att:0123abcd": [("clip.mov", b"a phone video")],
    "narr:x": [("a.wav", b"1"), ("b.wav", b"2")],
    "att:doc": [("notes.pdf", b"%PDF")],
}


_STORE = Path(tempfile.mkdtemp(prefix="casttools-test-"))


def _stored(data: bytes) -> Path:
    """The file the blob store would hand back for `data`."""
    path = _STORE / hashlib.sha256(data).hexdigest()
    path.write_bytes(data)
    return path


def _bytes(data: bytes | Path) -> bytes:
    return data.read_bytes() if isinstance(data, Path) else data


async def fake_fetch(ctx: ToolContext, ref: str, limit: int) -> Any:
    # Sized against a video's cap: a picture or track is held to its own after it is found.
    assert limit == C.VIDEO_MAX_BYTES
    got = FILES.get(ref)
    if got is None:
        return f"artifacts: no artifact {ref} found; find_artifacts lists this chat's."
    return [(n, _stored(_png() if d is None else d)) for n, d in got]


@pytest.fixture
def clips(monkeypatch: pytest.MonkeyPatch, kept: list[bytes]) -> list[tuple[str, Any]]:
    """ffmpeg faked: what each clip was made from."""
    made: list[tuple[str, Any]] = []

    async def duration(data: bytes | Path) -> float | None:
        return None if _bytes(data) == b"broken" else 42.4

    async def first_frame(data: bytes | Path) -> bytes:
        made.append(("poster", _bytes(data)))
        return _png(1920, 1080)

    async def still(frame: bytes, sound: bytes, hold_s: float | None = None) -> Any:
        made.append(("still", sound))
        if hold_s is not None:
            made.append(("hold", hold_s))
        return C.K.Clip(b"MP4 still", 42.4)

    async def video(data: bytes | Path, root: Path) -> Any:
        assert isinstance(data, Path), "a video is never read into memory"
        made.append(("video", _bytes(data)))
        out = root / "out.mp4"
        out.write_bytes(b"MP4 film")
        return C.K.FileClip(out, 42.4)

    monkeypatch.setattr(C.K, "duration", duration)
    monkeypatch.setattr(C.K, "first_frame", first_frame)
    monkeypatch.setattr(C.K, "still_with_sound", still)
    monkeypatch.setattr(C.K, "video", video)
    return made


async def say_aloud(words: str) -> bytes:
    return b"WAV:" + words.encode()


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("img-1.png", "picture"),
        ("music-1.flac", "sound"),
        ("video-1.mp4", "video"),
        ("song.M4A", "sound"),
        ("clip.mov", "video"),
        ("photo.jpeg", "picture"),
        ("notes.pdf", None),
    ],
)
def test_an_artifact_is_known_by_its_name(name: str, kind: str | None) -> None:
    assert C.media_kind(name) == kind


async def test_a_track_waits_on_a_card_that_says_it_plays(clips: list[Any]) -> None:
    casts, cards = FakeCasts(), FakeProposals()
    tool = _tool(casts, proposals=cards, fetch=fake_fetch)
    out = await tool({"tv": "Parents", "artifact": "music:abcd1234"}, _ctx())
    assert isinstance(out, ToolOutput) and out.proposal is not None and casts.sent == []
    node = cards.staged[0][1].nodes[0]
    assert node.label == "Cast to Parents, with sound"
    assert node.preview["sound"] == "music:abcd1234" and node.preview["video"] == ""
    # The track's 42.4 s after the picture's lead-in.
    assert node.preview["runs_s"] == 47
    # Nothing to look at was given, so the TV shows a plain card while it plays.
    assert node.preview["title"] == "Now playing"
    assert clips == []  # the clip is made when the owner approves, not before


async def test_a_video_shows_its_first_frame_on_the_card(clips: list[Any]) -> None:
    cards = FakeProposals()
    await _tool(proposals=cards, fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "genvideo:feed1234"}, _ctx()
    )
    node = cards.staged[0][1].nodes[0]
    assert node.label == "Play a video on Big TV" and node.preview["video"] == "genvideo:feed1234"
    assert clips == [("poster", b"the film")]


async def test_a_granted_video_plays_at_once(clips: list[Any]) -> None:
    casts = FakeCasts()
    out = await _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "att:0123abcd"}, _ctx()
    )
    assert "showing on Big TV" in str(out)
    (sent,) = casts.sent
    assert sent["play"] and sent["clip"] == b"MP4 film" and sent["tv_ids"] == [BIG]
    assert sent["title"] == "A video from Jerv" and sent["clip_seconds"] == 42.4
    assert ("video", b"a phone video") in clips


async def test_a_video_over_the_picture_cap_still_plays_from_disk(
    clips: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Parents TV, 2026-12-27: a 542 MB render was over the 512 MB everything was once held
    to. Only what is read into memory keeps that cap; a video is streamed from its file."""
    monkeypatch.setattr(C, "MEDIA_MAX_BYTES", 4)
    casts = FakeCasts()
    out = await _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "genvideo:feed1234"}, _ctx()
    )
    assert "showing on Big TV" in str(out)
    assert ("video", b"the film") in clips


async def test_a_track_over_its_cap_is_refused_with_the_true_cap(
    clips: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(C, "MEDIA_MAX_BYTES", 4 * 2**20)
    FILES["music:big"] = [("music-big.mp3", b"x" * (5 * 2**20))]
    try:
        out = await _tool(FakeCasts(), Grants((CHAT, BIG)), fetch=fake_fetch)(
            {"tv": "Big TV", "artifact": "music:big"}, _ctx()
        )
    finally:
        del FILES["music:big"]
    assert out == "music:big is 5 MB, over the 4 MB a sound can be."
    assert clips == []


async def test_a_clip_over_what_a_tv_takes_is_refused_and_its_file_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept: list[Path] = []

    async def video(data: bytes | Path, root: Path) -> Any:
        out = root / "out.mp4"
        out.write_bytes(b"x" * 10)
        kept.append(out)
        return C.K.FileClip(out, 3.0)

    monkeypatch.setattr(C.K, "video", video)
    monkeypatch.setattr(C, "VIDEO_MAX_BYTES", 9)
    with pytest.raises(C.K.ClipError, match="over the 0 MB a TV takes"):
        await C._play(FakeCasts(), BIG, "t", b"frame", None, _stored(b"film"))  # type: ignore[arg-type]
    assert kept and not kept[0].exists()


async def test_an_announcement_is_spoken_over_its_own_words(clips: list[Any]) -> None:
    casts = FakeCasts()
    tool = _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch, speak=say_aloud)
    await tool({"tv": "Big TV", "say": "Dinner is ready"}, _ctx())
    (sent,) = casts.sent
    assert sent["play"] and sent["title"] == "From Jerv"
    assert clips == [("still", b"WAV:Dinner is ready")]


async def test_an_announcement_holds_its_picture_for_the_seconds_given(
    clips: list[Any],
) -> None:
    casts = FakeCasts()
    tool = _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch, speak=say_aloud)
    await tool({"tv": "Big TV", "image_id": "img-1", "say": "Leave at nine", "seconds": 90}, _ctx())
    assert clips == [("still", b"WAV:Leave at nine"), ("hold", 90)]


async def test_an_announcement_without_seconds_ends_with_its_words(clips: list[Any]) -> None:
    tool = _tool(FakeCasts(), Grants((CHAT, BIG)), fetch=fake_fetch, speak=say_aloud)
    await tool({"tv": "Big TV", "image_id": "img-1", "say": "Hi"}, _ctx())
    assert clips == [("still", b"WAV:Hi")]


async def test_an_announcement_card_keeps_its_hold_for_the_approval(clips: list[Any]) -> None:
    cards = FakeProposals()
    tool = _tool(proposals=cards, fetch=fake_fetch, speak=say_aloud)
    await tool({"tv": "Parents", "image_id": "img-1", "say": "Bedtime", "seconds": 120}, _ctx())
    node = cards.staged[0][1].nodes[0]
    # The card says how long the TV is taken: the hold, not the 42 s of speech.
    assert node.preview["hold_s"] == 120 and node.preview["runs_s"] == 120


async def test_an_announcement_card_shows_the_words(clips: list[Any]) -> None:
    cards = FakeProposals()
    tool = _tool(proposals=cards, fetch=fake_fetch, speak=say_aloud)
    await tool({"tv": "Parents", "image_id": "img-1", "say": "Bedtime"}, _ctx())
    node = cards.staged[0][1].nodes[0]
    assert node.label == "Say this on Parents"
    assert node.preview["say"] == "Bedtime" and node.preview["body"] == "Bedtime"


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"artifact": "genvideo:feed1234", "title": "x"}, "plays as it is"),
        ({"artifact": "genvideo:feed1234", "say": "hi"}, "not both"),
        ({"artifact": "music:abcd1234", "say": "hi"}, "not both"),
        ({"artifact": "img:cafe1234", "image_id": "img-1"}, "not both"),
        ({"artifact": "narr:x"}, "several files"),
        ({"artifact": "att:doc"}, "not a picture"),
        ({"artifact": "music:nope"}, "no artifact music:nope"),
        ({"say": "x" * 1001}, "at most 1000"),
    ],
)
async def test_a_bad_sound_or_video_is_told_what_to_fix(
    clips: list[Any], args: dict[str, Any], said: str
) -> None:
    cards = FakeProposals()
    out = await _tool(proposals=cards, fetch=fake_fetch, speak=say_aloud)(
        {"tv": "Big TV", **args}, _ctx()
    )
    assert isinstance(out, str) and said in out and cards.staged == []


async def test_an_artifact_picture_casts_like_image_id(clips: list[Any]) -> None:
    cards = FakeProposals()
    await _tool(proposals=cards, fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "img:cafe1234"}, _ctx()
    )
    node = cards.staged[0][1].nodes[0]
    assert node.label == "Cast to Big TV" and node.preview["runs_s"] is None


async def test_no_voice_or_no_reader_refuses_plainly(clips: list[Any]) -> None:
    async def mute(_w: str) -> bytes:
        from jbrain.jpanel.notice import NoticeRefused

        raise NoticeRefused("tts_unavailable", 503)

    out = await _tool(fetch=fake_fetch, speak=mute)({"tv": "Big TV", "say": "hi"}, _ctx())
    assert "can't speak" in str(out)
    out = await _tool()({"tv": "Big TV", "say": "hi"}, _ctx())
    assert "can't speak" in str(out)
    out = await _tool()({"tv": "Big TV", "artifact": "music:abcd1234"}, _ctx())
    assert "can't be read here" in str(out)


def _media_executor(casts: FakeCasts, speak: Any = say_aloud) -> Any:
    return C.cast_executor(
        casts,  # type: ignore[arg-type]
        maker=None,  # type: ignore[arg-type]
        blobs=FakeBlobs(),  # type: ignore[arg-type]
        images=FakeImages(),  # type: ignore[arg-type]
        fetch=fake_fetch,
        speak=speak,
    )


async def test_an_approved_track_is_read_again_and_played(no_db: None, clips: list[Any]) -> None:
    casts = FakeCasts()
    await _media_executor(casts)(OWNER_CTX, *_card(sound="music:abcd1234"))
    assert clips == [("still", b"the track")]
    assert casts.sent[0]["play"] and casts.sent[0]["poster"] == b"the frame"


async def test_an_approved_video_and_announcement_play(no_db: None, clips: list[Any]) -> None:
    casts = FakeCasts()
    await _media_executor(casts)(OWNER_CTX, *_card(video="genvideo:feed1234"))
    await _media_executor(casts)(OWNER_CTX, *_card(say="Lights out"))
    assert clips == [("video", b"the film"), ("still", b"WAV:Lights out")]


async def test_an_approved_announcement_keeps_its_hold(no_db: None, clips: list[Any]) -> None:
    casts = FakeCasts()
    await _media_executor(casts)(OWNER_CTX, *_card(say="Leave now", hold_s=90))
    # A card is stored data: a hold past the still's ceiling is clamped, and junk is dropped.
    await _media_executor(casts)(OWNER_CTX, *_card(say="Gas", hold_s=10_000))
    await _media_executor(casts)(OWNER_CTX, *_card(say="Hi", hold_s="soon"))
    assert clips == [
        ("still", b"WAV:Leave now"),
        ("hold", 90),
        ("still", b"WAV:Gas"),
        ("hold", C.SECONDS_MAX),
        ("still", b"WAV:Hi"),
    ]


@pytest.mark.parametrize(
    ("preview", "said"),
    [
        ({"video": "music:abcd1234"}, "not the sound the card named"),
        ({"sound": "music:nope"}, "no artifact"),
    ],
)
async def test_an_approved_clip_that_no_longer_reads_is_held(
    no_db: None, clips: list[Any], preview: dict[str, Any], said: str
) -> None:
    casts = FakeCasts()
    with pytest.raises(LeafRefused, match=said):
        await _media_executor(casts)(OWNER_CTX, *_card(**preview))
    assert casts.sent == []


async def test_a_clip_the_tv_turned_down_is_held(no_db: None, clips: list[Any]) -> None:
    with pytest.raises(LeafRefused, match="didn't take it"):
        await _media_executor(FakeCasts("skipped", "Netflix open"))(OWNER_CTX, *_card(say="hi"))
    with pytest.raises(LeafRefused, match="can't speak"):
        await _media_executor(FakeCasts(), speak=None)(OWNER_CTX, *_card(say="hi"))


# ---- what is up now, and taking it down ---------------------------------------------------------


def _view(
    nid: str, title: str, on: list[tuple[str, str]], seconds: int, ago: int, stopped: bool = False
) -> CastView:
    now = datetime.now(UTC)
    names = {t["id"]: t["name"] for t in TVS}
    return CastView(
        nid,
        "jerv",
        title,
        "",
        seconds,
        now - timedelta(seconds=ago),
        now if stopped else None,
        [TvOutcome(tv, names[tv], outcome, "", "c") for tv, outcome in on],
    )


class LiveCasts(FakeCasts):
    """A TV any notice went to reads busy (the sidecar's word for our own card too), unless
    `idle` says the screen has since gone back to idle."""

    def __init__(
        self,
        views: list[CastView],
        stopped: dict[str, bool] | None = None,
        idle: tuple[str, ...] = (),
        broken: bool = False,
    ) -> None:
        super().__init__()
        self.views = views
        self.stopped = {} if stopped is None else stopped
        self.stops: list[tuple[str, list[str] | None]] = []
        self.volumes: list[tuple[str, str, int | None]] = []
        self.level: int | None = 40
        self.refuse_volume = ""
        self.controls: list[tuple[str, str, str, float | None]] = []
        self.refuse_control = ""
        went = {t.tv_id for v in views for t in v.tvs if t.outcome in ("shown", "woke")}
        self.busy = (went | {TWINS}) - set(idle)
        self.broken = broken

    async def tvs(self) -> dict[str, Any]:
        return {
            "tvs": [{**t, "state": "busy" if t["id"] in self.busy else t["state"]} for t in TVS]
        }

    async def history(self, limit: int) -> list[CastView]:
        assert limit == C.LIVE_LOOKBACK
        if self.broken:
            raise RuntimeError("db down")
        return self.views

    async def stop(self, notice_id: str, tv_ids: list[str] | None = None) -> dict[str, bool] | None:
        self.stops.append((notice_id, tv_ids))
        return self.stopped

    async def control(
        self, notice_id: str, tv_id: str, op: str, seconds: float | None = None
    ) -> ControlOut | None:
        self.controls.append((notice_id, tv_id, op, seconds))
        if self.refuse_control:
            return ControlOut(done=False, why=self.refuse_control, player={})
        player = {"player_state": "PAUSED" if op == "pause" else "PLAYING"}
        return ControlOut(
            done=True, why="", player={**player, "position": 100.0, "duration": 600.0}
        )

    async def volume(self, notice_id: str, tv_id: str, level: int | None) -> VolumeOut | None:
        self.volumes.append((notice_id, tv_id, level))
        if level is None:
            return VolumeOut(set=False, volume=self.level)
        if self.refuse_volume:
            return VolumeOut(set=False, volume=self.level, why=self.refuse_volume)
        self.level = level
        return VolumeOut(set=True, volume=level)


VIEWS = [
    _view("aaaa1111-0000", "Dinner", [(PARENTS, "woke"), (TWINS, "skipped")], 3600, 10),
    _view("bbbb2222-0000", "Song", [(BIG, "shown")], 3600, 30),
    _view("cccc3333-0000", "Old", [(BIG, "shown")], 30, 600),  # its time is over
    _view("dddd4444-0000", "Gone", [(DEN, "shown")], 300, 5, stopped=True),
    _view("eeee5555-0000", "Never", [(TWINS, "skipped")], 300, 5),  # no TV took it
]


async def test_status_says_what_is_up_and_for_how_long() -> None:
    out = str(await _tool(LiveCasts(VIEWS))({"action": "status"}, _ctx()))
    assert "Big TV: in use" in out
    assert "“Dinner” on Parents, from Jerv, " in out and "(notice aaaa1111)" in out
    assert "“Song” on Big TV" in out and "bbbb2222" in out
    for gone in ("Old", "Gone", "Never"):
        assert f"“{gone}”" not in out
    empty = str(await _tool(LiveCasts([]))({"action": "status"}, _ctx()))
    assert "Nothing the box cast is up" in empty


async def test_stop_takes_down_the_newest_up_on_that_tv() -> None:
    casts = LiveCasts(VIEWS, stopped={PARENTS: True})
    out = await _tool(casts)({"action": "stop", "tv": "parents TV"}, _ctx())
    assert casts.stops == [("aaaa1111-0000", None)] and casts.sent == []
    assert str(out) == "Took “Dinner” down from Parents."


async def test_stop_by_notice_and_a_tv_that_moved_on() -> None:
    casts = LiveCasts(VIEWS, stopped={BIG: False})
    out = str(await _tool(casts)({"action": "stop", "notice": "BBBB2222"}, _ctx()))
    assert casts.stops == [("bbbb2222-0000", None)]
    assert "Big TV had already moved on" in out and "Took" not in out


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"action": "stop", "tv": "Twins Room"}, "Nothing the box cast is up on Twins Room"),
        ({"action": "stop", "notice": "cccc3333"}, "No one notice"),
        ({"action": "stop"}, "Name the `tv` or the `notice`"),
        ({"action": "stop", "tv": "Kitchen"}, "No one TV"),
        ({"action": "dance"}, "`action` is cast"),
    ],
)
async def test_stop_that_finds_nothing_takes_nothing_down(args: dict[str, Any], said: str) -> None:
    casts = LiveCasts(VIEWS)
    out = str(await _tool(casts)(args, _ctx()))
    assert said in out and casts.stops == []


# ---- changing what is up, in place -----------------------------------------------------------

# Song (on Big TV) is the box's; Twins Room is busy with a notice of the box's on it too.
UPDATABLE = [
    *VIEWS,
    _view("ffff6666-0000", "Score", [(TWINS, "shown")], 300, 20),
]


async def test_an_update_waits_on_a_card_that_says_it_replaces(kept: list[bytes]) -> None:
    casts, cards = LiveCasts(UPDATABLE), FakeProposals()
    out = await _tool(casts, proposals=cards)(
        {"action": "update", "tv": "Twins Room", "title": "Score 2-1"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and out.proposal is not None and casts.sent == []
    (node,) = cards.staged[0][1].nodes
    assert node.label == "Update what's on Twins Room" and node.preview["replace"] is True


async def test_a_granted_update_replaces_in_place(kept: list[bytes]) -> None:
    casts = LiveCasts(UPDATABLE)
    await _tool(casts, Grants((CHAT, BIG)))(
        {"action": "update", "tv": "Big TV", "title": "Next"}, _ctx()
    )
    (sent,) = casts.sent
    assert sent["replace"] is True and sent["tv_ids"] == [BIG]


async def test_an_update_with_nothing_up_is_an_ordinary_cast(kept: list[bytes]) -> None:
    casts = LiveCasts([])
    tool = _tool(casts, Grants((CHAT, BIG), (CHAT, TWINS)))
    await tool({"action": "update", "tv": "Big TV", "title": "Hi"}, _ctx())
    assert casts.sent[0]["replace"] is False
    # A TV busy with something not the box's is still never interrupted.
    out = str(await tool({"action": "update", "tv": "Twins Room", "title": "Hi"}, _ctx()))
    assert "Netflix open" in out and len(casts.sent) == 1
    assert "Name the `tv`" in str(await tool({"action": "update"}, _ctx()))


async def test_only_the_newest_notice_on_a_tv_is_up() -> None:
    newer = _view("abab7777-0000", "Next", [(BIG, "shown")], 300, 3)
    out = str(await _tool(LiveCasts([*VIEWS, newer]))({"action": "status"}, _ctx()))
    assert "“Next” on Big TV" in out and "“Song”" not in out
    casts = LiveCasts([*VIEWS, newer], stopped={BIG: True})
    await _tool(casts)({"action": "stop", "tv": "Big TV"}, _ctx())
    assert casts.stops == [("abab7777-0000", None)]


async def test_a_newer_notice_since_gone_still_says_the_older_one_left() -> None:
    # Both went to Parents and Big TV; a later short one went to Big TV and is over now.
    both = _view("acac8888-0000", "Both", [(PARENTS, "shown"), (BIG, "shown")], 300, 60)
    short = _view("adad9999-0000", "Short", [(BIG, "shown")], 10, 30)
    casts = LiveCasts([both, short], stopped={PARENTS: True})
    out = str(await _tool(casts)({"action": "status"}, _ctx()))
    assert "“Both” on Parents, from" in out
    assert "Nothing the box cast is up on Big TV" in str(
        await _tool(casts)({"action": "stop", "tv": "Big TV"}, _ctx())
    )
    assert casts.stops == []


async def test_stop_by_tv_leaves_the_notices_other_tvs_up() -> None:
    both = _view("acac8888-0000", "Both", [(PARENTS, "shown"), (BIG, "shown")], 300, 60)
    casts = LiveCasts([both], stopped={PARENTS: True})
    out = str(await _tool(casts)({"action": "stop", "tv": "Parents"}, _ctx()))
    assert casts.stops == [("acac8888-0000", [PARENTS])] and "from Parents" in out


async def test_a_tv_back_to_idle_has_nothing_up_and_no_update_replaces(kept: list[bytes]) -> None:
    casts = LiveCasts(VIEWS, idle=(BIG,))
    out = str(await _tool(casts)({"action": "status"}, _ctx()))
    assert "“Song”" not in out
    await _tool(casts, Grants((CHAT, BIG)))(
        {"action": "update", "tv": "Big TV", "title": "Hi"}, _ctx()
    )
    assert casts.sent[0]["replace"] is False


@pytest.mark.parametrize("action", ["status", "stop", "update"])
async def test_an_unreadable_record_is_said_plainly(action: str) -> None:
    out = str(
        await _tool(LiveCasts(VIEWS, broken=True))({"action": action, "tv": "Big TV"}, _ctx())
    )
    assert "can't be read right now" in out


async def test_a_blank_notice_names_nothing() -> None:
    casts = LiveCasts([VIEWS[1]])
    out = str(await _tool(casts)({"action": "stop", "notice": "   "}, _ctx()))
    assert "Name the `tv` or the `notice`" in out and casts.stops == []


async def test_an_approved_update_replaces(no_db: None) -> None:
    casts = FakeCasts()
    await _executor(casts)(OWNER_CTX, *_card(replace=True))
    assert casts.sent[0]["replace"] is True
    casts = FakeCasts()
    await _executor(casts)(OWNER_CTX, *_card())
    assert casts.sent[0]["replace"] is False


# --- YouTube: the TV's own app plays it, live or not -------------------------------------------

STREAM = "Xq3sZr7Kp0w"


@pytest.mark.parametrize(
    ("link", "video_id"),
    [
        (f"https://www.youtube.com/watch?v={STREAM}", STREAM),
        (f"https://www.youtube.com/watch?app=desktop&v={STREAM}&t=30s", STREAM),
        (f"youtube.com/watch?v={STREAM}", STREAM),
        (f"https://m.youtube.com/watch?v={STREAM}", STREAM),
        (f"https://youtu.be/{STREAM}?si=abc", STREAM),
        (f"https://www.youtube.com/live/{STREAM}?feature=share", STREAM),
        (f"https://youtube.com/shorts/{STREAM}", STREAM),
        (f"https://www.youtube-nocookie.com/embed/{STREAM}", STREAM),
        (STREAM, STREAM),
        ("https://www.youtube.com/@NASASpaceflight/live", None),
        ("https://www.youtube.com/watch?v=short", None),
        (f"https://evil.example/watch?v={STREAM}", None),
        (f"https://youtube.com.evil.example/watch?v={STREAM}", None),
        ("", None),
    ],
)
def test_a_youtube_link_is_known_by_its_video(link: str, video_id: str | None) -> None:
    assert C.youtube_id(link) == video_id


class FakeYouTube:
    def __init__(self, title: str | None = "Starship Flight 16", down: bool = False) -> None:
        self.title, self.down = title, down

    async def meta(self, video_id: str) -> Any:
        if self.down:
            raise C.YouTubeUnavailable("offline")
        return None if self.title is None else SimpleNamespace(title=self.title, author="NSF")

    async def thumbnail(self, video_id: str) -> bytes | None:
        if self.down:
            raise C.YouTubeUnavailable("offline")
        buf = io.BytesIO()
        Image.new("RGB", (480, 360), (200, 30, 30)).save(buf, format="JPEG")
        return buf.getvalue()


async def test_a_youtube_link_waits_on_a_card_titled_from_youtube(kept: list[bytes]) -> None:
    casts, proposals = FakeCasts(), FakeProposals()
    tool = _tool(casts, proposals=proposals, youtube=FakeYouTube())
    out = await tool(
        {"tv": "big tv", "youtube": f"https://www.youtube.com/watch?v={STREAM}"}, _ctx()
    )
    assert "approval card" in _text(out) and casts.sent == []
    ((_, spec),), (frame,) = proposals.staged, kept
    (node,) = spec.nodes
    assert node.label == "Play YouTube on Big TV"
    p = node.preview
    assert p["youtube"] == STREAM and p["title"] == "Starship Flight 16"
    assert p["text"] == "NSF · on YouTube" and p["seconds"] == 43200
    assert Image.open(io.BytesIO(frame)).size == (1920, 1080)


async def test_a_granted_youtube_link_plays_at_once(kept: list[bytes]) -> None:
    casts = FakeCasts()
    tool = _tool(casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube())
    out = await tool({"tv": "Big TV", "youtube": f"https://youtu.be/{STREAM}"}, _ctx())
    assert "playing on Big TV in the TV's YouTube app" in _text(out)
    assert "12 h" in _text(out)
    (sent,) = casts.sent
    assert sent["youtube"] and sent["video_id"] == STREAM and sent["seconds"] == 43200
    assert sent["title"] == "Starship Flight 16" and sent["poster"] == kept[0]


async def test_a_youtube_cast_may_be_held_shorter_and_renamed(kept: list[bytes]) -> None:
    casts = FakeCasts()
    tool = _tool(casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube())
    await tool({"tv": "Big TV", "youtube": STREAM, "seconds": 1800, "title": "Launch!"}, _ctx())
    (sent,) = casts.sent
    assert sent["seconds"] == 1800 and sent["title"] == "Launch!"


@pytest.mark.parametrize("fetcher", [None, FakeYouTube(title=None), FakeYouTube(down=True)])
async def test_a_video_youtube_wont_describe_still_casts(kept: list[bytes], fetcher: Any) -> None:
    casts = FakeCasts()
    tool = _tool(casts, grants=Grants((CHAT, BIG)), youtube=fetcher)
    out = await tool({"tv": "Big TV", "youtube": STREAM}, _ctx())
    assert "playing" in _text(out)
    assert casts.sent[0]["title"] == C.YOUTUBE_FALLBACK_TITLE


async def test_a_youtube_video_asked_for_on_a_loop_is_cast_to_loop(kept: list[bytes]) -> None:
    casts = FakeCasts()
    tool = _tool(casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube())
    out = await tool({"tv": "Big TV", "youtube": STREAM, "loop": True}, _ctx())
    assert "starts over each time it ends" in _text(out)
    assert casts.sent[0]["loop"] is True
    # Not asked: it plays once, as ever.
    await tool({"tv": "Big TV", "youtube": STREAM}, _ctx())
    assert casts.sent[1]["loop"] is False


async def test_a_looping_youtube_card_keeps_its_loop_through_approval(
    kept: list[bytes], no_db: None
) -> None:
    casts, proposals = FakeCasts(), FakeProposals()
    tool = _tool(casts, proposals=proposals, youtube=FakeYouTube())
    await tool({"tv": "big tv", "youtube": STREAM, "loop": True}, _ctx())
    ((_, spec),) = proposals.staged
    assert spec.nodes[0].preview["loop"] is True
    await _executor(casts)(OWNER_CTX, *_card(youtube=STREAM, loop=True))
    assert casts.sent[-1]["loop"] is True
    await _executor(casts)(OWNER_CTX, *_card(youtube=STREAM))
    assert casts.sent[-1]["loop"] is False


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"youtube": "https://www.youtube.com/playlist?list=PL1"}, "isn't a YouTube video"),
        ({"youtube": "https://vimeo.com/123"}, "isn't a YouTube video"),
        ({"youtube": STREAM, "image_id": "img-1"}, "give `youtube` alone"),
        ({"youtube": STREAM, "say": "Liftoff"}, "give `youtube` alone"),
        ({"youtube": STREAM, "seconds": "soon"}, "whole number"),
    ],
)
async def test_a_bad_youtube_call_is_told_what_to_fix(
    kept: list[bytes], args: dict[str, Any], said: str
) -> None:
    casts, proposals = FakeCasts(), FakeProposals()
    out = await _tool(casts, proposals=proposals)({"tv": "Big TV", **args}, _ctx())
    assert said in _text(out) and casts.sent == [] and proposals.staged == []


async def test_a_youtube_link_never_goes_over_a_tv_in_use(kept: list[bytes]) -> None:
    casts, proposals = FakeCasts(), FakeProposals()
    tool = _tool(casts, grants=Grants((CHAT, TWINS)), proposals=proposals)
    out = await tool({"tv": "twins", "youtube": STREAM}, _ctx())
    assert "Not cast" in _text(out) and casts.sent == [] and proposals.staged == []


async def test_an_approved_youtube_card_plays_its_video(no_db: None) -> None:
    casts = FakeCasts()
    await _executor(casts)(
        OWNER_CTX, *_card(youtube=STREAM, title="Starship Flight 16", seconds=43200)
    )
    (sent,) = casts.sent
    assert sent["video_id"] == STREAM and sent["poster"] == b"the frame"
    assert sent["seconds"] == 43200 and sent["tv_ids"] == [PARENTS]


async def test_a_youtube_card_with_a_bad_id_or_a_busy_tv_is_held(no_db: None) -> None:
    with pytest.raises(LeafRefused, match="video id"):
        await _executor(FakeCasts())(OWNER_CTX, *_card(youtube="../../etc"))
    busy = FakeCasts(outcome="skipped", why="Netflix · playing")
    with pytest.raises(LeafRefused, match="Netflix"):
        await _executor(busy)(OWNER_CTX, *_card(youtube=STREAM))


async def test_a_task_windows_grant_runs_out_and_covers_each_tv_named() -> None:
    store = FakeStore()
    await SqlSettingsStore.grant_casts(store, OWNER_CTX, "chat-a", ["kitchen", "den"], 600)  # type: ignore[arg-type]
    assert await store.cast_granted(OWNER_CTX, "chat-a", "kitchen")
    assert await store.cast_granted(OWNER_CTX, "chat-a", "den")
    assert not await store.cast_granted(OWNER_CTX, "chat-b", "kitchen")
    await SqlSettingsStore.grant_casts(store, OWNER_CTX, "chat-a", ["kitchen"], -1)  # type: ignore[arg-type]
    assert not await store.cast_granted(OWNER_CTX, "chat-a", "kitchen")


# --- a camera's live picture (LAN_CAMERAS_PLAN.md W3d) ---

PORCH = CameraConfig(id="a1b2c3d4e5f6", name="Porch", host="192.168.1.40", user="u", password="p")


async def _cams(_ctx: SessionContext) -> list[CameraConfig]:
    return [PORCH, CameraConfig("b1", "Living room", "192.168.1.41", "u", "p")]


async def test_a_camera_waits_on_a_card_that_names_it_live(kept: list[bytes]) -> None:
    proposals, casts = FakeProposals(), FakeCasts()
    out = await _tool(casts, proposals=proposals, cameras=_cams)(
        {"tv": "Big TV", "camera": "porch"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and out.proposal is not None
    ((_, spec),) = proposals.staged
    (node,) = spec.nodes
    assert spec.title == "Cast Porch live to Big TV"
    assert node.preview["camera"] == PORCH.id and node.preview["seconds"] == 300
    assert node.preview["body"] == "Porch camera, live, for 5 min"
    assert casts.sent == [] and len(kept) == 1


async def test_a_camera_asks_on_a_card_even_for_a_tv_this_chat_may_cast_to(
    kept: list[bytes],
) -> None:
    """A "This chat" grant was for pictures and words; a live camera is more than that."""
    proposals, casts = FakeProposals(), FakeCasts()
    out = await _tool(casts, grants=Grants((CHAT, BIG)), proposals=proposals, cameras=_cams)(
        {"tv": "Big TV", "camera": "Porch", "seconds": 99999}, _ctx()
    )
    assert isinstance(out, ToolOutput) and out.proposal is not None and casts.sent == []
    ((_, spec),) = proposals.staged
    assert spec.nodes[0].preview["seconds"] == C.LIVE_SECONDS_MAX


async def test_a_camera_asks_on_a_card_even_with_all_tvs_on_in_this_chat(
    kept: list[bytes],
) -> None:
    """The chat's Settings "All TVs" frees pictures and words, never a live camera."""
    store = FakeStore()
    store.values["cast_tv_always"] = {CHAT: {"all": True, "tvs": []}}
    assert await store.cast_granted(NO_CTX, CHAT, BIG)
    proposals, casts = FakeProposals(), FakeCasts()
    granted: Any = store.cast_granted
    tool = _tool(casts, grants=granted, proposals=proposals, cameras=_cams)
    out = await tool({"tv": "Big TV", "camera": "Porch"}, _ctx())
    assert isinstance(out, ToolOutput) and out.proposal is not None and casts.sent == []
    out = await tool({"tv": "Big TV", "title": "Lunch"}, _ctx())
    assert getattr(out, "proposal", None) is None and len(casts.sent) == 1


def test_a_camera_card_says_how_the_tv_took_it() -> None:
    view = CastView(
        "n", "jerv", "Porch · live", "", 600, datetime.now(UTC), None,
        [TvOutcome(PARENTS, "Parents", "woke", "", "c")],
    )  # fmt: skip
    said, shown = C.live_words(view)
    assert shown and "was off" in said and "10 min" in said
    view.tvs[0] = TvOutcome(BIG, "Big TV", "shown", "", "c")
    assert "live on Big TV for 10 min" in C.live_words(view)[0]


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"camera": "garage"}, "No camera called 'garage'"),
        ({"camera": "Porch", "say": "hi"}, "give `camera` alone"),
        ({"camera": "Porch", "seconds": "soon"}, "whole number"),
    ],
)
async def test_a_bad_camera_call_is_told_what_to_fix(
    kept: list[bytes], args: dict[str, Any], said: str
) -> None:
    casts = FakeCasts()
    out = await _tool(casts, cameras=_cams)({"tv": "Big TV", **args}, _ctx())
    assert said in _text(out) and casts.sent == []


async def test_no_cameras_wired_says_so(kept: list[bytes]) -> None:
    out = await _tool()({"tv": "Big TV", "camera": "Porch"}, _ctx())
    assert "no cameras" in _text(out)


async def test_a_camera_to_a_busy_tv_is_refused_before_any_card(kept: list[bytes]) -> None:
    proposals = FakeProposals()
    out = await _tool(proposals=proposals, cameras=_cams)(
        {"tv": "Twins", "camera": "Porch"}, _ctx()
    )
    assert "never goes over" in _text(out) and proposals.staged == []


async def test_an_approved_camera_card_goes_live(no_db: None) -> None:
    casts = FakeCasts()
    await _executor(casts, _cams)(
        OWNER_CTX, *_card(camera=PORCH.id, camera_name="Old name", seconds=600)
    )
    (sent,) = casts.sent
    assert sent["live"] and sent["camera_id"] == PORCH.id and sent["seconds"] == 600
    assert sent["poster"] == b"the frame" and sent["tv_ids"] == [PARENTS]
    # Named as the camera is now, not as the card was written.
    assert sent["camera_name"] == "Porch" and sent["replace"] is None


async def test_an_approved_card_for_a_camera_since_removed_casts_nothing(no_db: None) -> None:
    casts = FakeCasts()
    with pytest.raises(LeafRefused, match="no longer set up"):
        await _executor(casts, _cams)(OWNER_CTX, *_card(camera="c0ffee000000"))
    with pytest.raises(LeafRefused, match="no longer set up"):
        await _executor(casts)(OWNER_CTX, *_card(camera=PORCH.id))
    assert casts.sent == []


async def test_an_approved_camera_card_the_tv_turned_down_is_held(no_db: None) -> None:
    with pytest.raises(LeafRefused, match="Netflix open"):
        await _executor(FakeCasts("skipped", "Netflix open"), _cams)(
            OWNER_CTX, *_card(camera=PORCH.id, camera_name="Porch")
        )


async def test_a_stored_card_with_a_bad_camera_id_casts_nothing(no_db: None) -> None:
    casts = FakeCasts()
    with pytest.raises(LeafRefused, match="camera"):
        await _executor(casts, _cams)(OWNER_CTX, *_card(camera="../x", camera_name="Porch"))
    assert casts.sent == []


async def test_a_camera_update_takes_the_place_of_the_live_one_there(no_db: None) -> None:
    casts = FakeCasts()
    casts.up = [SimpleNamespace(notice_id="old-live", casts={PARENTS: "c9"})]  # type: ignore[attr-defined]
    await _executor(casts, _cams)(
        OWNER_CTX, *_card(camera=PORCH.id, camera_name="Porch", replace=True)
    )
    assert casts.sent[0]["replace"] == "old-live"


async def test_a_camera_update_over_a_still_replaces_whatever_is_up(no_db: None) -> None:
    casts = FakeCasts()
    await _executor(casts, _cams)(
        OWNER_CTX, *_card(camera=PORCH.id, camera_name="Porch", replace=True)
    )
    assert casts.sent[0]["replace"] is True


def _live(vid: str, title: str, status: str = "is_live", channel: str = "") -> ChannelVideo:
    return ChannelVideo(vid, title, f"https://www.youtube.com/watch?v={vid}", status, channel)


@pytest.mark.parametrize(
    "channel", ["@NASASpaceflight", "https://www.youtube.com/@NASASpaceflight/live"]
)
async def test_a_channel_casts_the_one_stream_it_has_live(kept: list[bytes], channel: str) -> None:
    asked: list[str] = []

    def streams(ref: str) -> list[ChannelVideo]:
        asked.append(ref)
        return [_live(STREAM, "Starbase Live"), _live("Past0000001", "Old", "was_live")]

    casts = FakeCasts()
    tool = _tool(casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube(), live_streams=streams)
    out = await tool({"tv": "Big TV", "youtube": channel}, _ctx())
    assert asked == ["@NASASpaceflight"]
    assert "playing on Big TV" in _text(out)
    assert casts.sent[0]["video_id"] == STREAM


async def test_a_channel_with_several_streams_lists_them(kept: list[bytes]) -> None:
    def streams(_ref: str) -> list[ChannelVideo]:
        return [_live("ISSlive0001", "ISS"), _live("ISSlivHD001", "ISS in HD")]

    casts, proposals = FakeCasts(), FakeProposals()
    out = _text(
        await _tool(casts, proposals=proposals, live_streams=streams)(
            {"tv": "Big TV", "youtube": "@NASA"}, _ctx()
        )
    )
    assert "@NASA has 2 streams live now" in out
    assert "https://www.youtube.com/watch?v=ISSlivHD001" in out
    assert casts.sent == [] and proposals.staged == []


async def test_a_quiet_channel_says_nothing_is_live_and_what_is_next(kept: list[bytes]) -> None:
    def streams(_ref: str) -> list[ChannelVideo]:
        return [
            _live("Crew14laun1", "Crew-14 Launch", "is_upcoming"),
            _live("Old00000001", "Old", "was_live"),
        ]

    out = _text(await _tool(live_streams=streams)({"tv": "Big TV", "youtube": "@NASA"}, _ctx()))
    assert "nothing is live on @NASA right now" in out
    assert "Crew-14 Launch" in out and "Old" not in out.split("Coming up")[1]


async def test_words_list_live_streams_with_their_channels(kept: list[bytes]) -> None:
    asked: list[str] = []

    def search(words: str) -> list[ChannelVideo]:
        asked.append(words)
        return [
            _live("Spacelive01", "Starbase Live", channel="NASASpaceflight"),
            _live("ISSlive0001", "ISS", channel="NASA"),
            _live("Replay00001", "Replay", "was_live", "Someone"),
        ]

    casts = FakeCasts()
    out = _text(
        await _tool(casts, live_search=search)(
            {"tv": "Big TV", "youtube": "NASA space flight"}, _ctx()
        )
    )
    assert asked == ["NASA space flight"]
    assert "Starbase Live · NASASpaceflight · https://www.youtube.com/watch?v=Spacelive01" in out
    assert "ISS · NASA" in out and "Replay" not in out
    assert "ask which" in out and casts.sent == []


async def test_words_nothing_live_matches(kept: list[bytes]) -> None:
    out = _text(
        await _tool(live_search=lambda _w: [])({"tv": "Big TV", "youtube": "quiet thing"}, _ctx())
    )
    assert 'nothing live on YouTube matches "quiet thing"' in out


async def test_a_live_lookup_youtube_refuses_says_so(kept: list[bytes]) -> None:
    def down(_ref: str) -> list[ChannelVideo]:
        raise StreamError("that YouTube page couldn't be listed")

    out = _text(await _tool(live_streams=down)({"tv": "Big TV", "youtube": "@NASA"}, _ctx()))
    assert "YouTube wouldn't list @NASA's streams" in out and "no such channel" in out


async def test_a_live_lookup_that_stalls_gives_up(
    kept: list[bytes], monkeypatch: pytest.MonkeyPatch
) -> None:
    import time

    monkeypatch.setattr(C, "LIVE_LOOKUP_S", 0.05)

    def slow(_ref: str) -> list[ChannelVideo]:
        time.sleep(0.3)
        return []

    out = _text(await _tool(live_streams=slow)({"tv": "Big TV", "youtube": "@NASA"}, _ctx()))
    assert "YouTube didn't answer within 0.05 s" in out


async def test_a_failed_search_says_youtube_couldnt_be_searched(kept: list[bytes]) -> None:
    def down(_w: str) -> list[ChannelVideo]:
        raise StreamError("that YouTube page couldn't be listed")

    out = _text(await _tool(live_search=down)({"tv": "Big TV", "youtube": "nasa live"}, _ctx()))
    assert "YouTube couldn't be searched just now" in out


@pytest.mark.parametrize("words", ["BBC News 24/7", "Dr. Phil live"])
async def test_words_with_a_dot_or_slash_are_still_words(kept: list[bytes], words: str) -> None:
    asked: list[str] = []

    def search(w: str) -> list[ChannelVideo]:
        asked.append(w)
        return []

    await _tool(live_search=search)({"tv": "Big TV", "youtube": words}, _ctx())
    assert asked == [words]


async def test_a_one_word_name_youtube_has_no_video_under_is_searched(kept: list[bytes]) -> None:
    casts = FakeCasts()

    def search(w: str) -> list[ChannelVideo]:
        assert w == "SkyNewsLive"
        return [_live(STREAM, "Sky News Live", channel="Sky News")]

    tool = _tool(
        casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube(title=None), live_search=search
    )
    out = _text(await tool({"tv": "Big TV", "youtube": "SkyNewsLive"}, _ctx()))
    assert "Sky News Live · Sky News" in out and casts.sent == []
    assert "cast youtube.com/watch?v=SkyNewsLive instead" in out


async def test_a_bare_id_nothing_live_matches_still_casts_as_the_id(kept: list[bytes]) -> None:
    # oEmbed also misses a real video whose embedding is off: with nothing live by that name,
    # it is cast as the id it is.
    casts = FakeCasts()
    tool = _tool(
        casts,
        grants=Grants((CHAT, BIG)),
        youtube=FakeYouTube(title=None),
        live_search=lambda _w: [],
    )
    out = _text(await tool({"tv": "Big TV", "youtube": "AbCdEfGhIjK"}, _ctx()))
    assert "playing" in out and casts.sent[0]["video_id"] == "AbCdEfGhIjK"


async def test_a_bare_id_is_cast_when_the_search_is_down(kept: list[bytes]) -> None:
    def down(_w: str) -> list[ChannelVideo]:
        raise StreamError("that YouTube page couldn't be listed")

    casts = FakeCasts()
    tool = _tool(
        casts, grants=Grants((CHAT, BIG)), youtube=FakeYouTube(title=None), live_search=down
    )
    out = _text(await tool({"tv": "Big TV", "youtube": "AbCdEfGhIjK"}, _ctx()))
    assert "playing" in out and casts.sent[0]["video_id"] == "AbCdEfGhIjK"


async def test_a_handle_with_another_tab_is_refused(kept: list[bytes]) -> None:
    out = _text(await _tool()({"tv": "Big TV", "youtube": "@NASA/videos"}, _ctx()))
    assert "isn't a YouTube video, channel or search" in out


# ---- the TV's volume, while the box's cast is up ---------------------------------------------


async def test_volume_reads_then_sets_the_tv_the_box_has_up() -> None:
    casts = LiveCasts(VIEWS)
    tool = _tool(casts)
    out = str(await tool({"action": "volume", "tv": "parents TV"}, _ctx()))
    assert out == "Parents's volume is 40 out of 100."
    out = str(await tool({"action": "volume", "tv": "Parents", "level": 20}, _ctx()))
    assert out == "Set Parents's volume from 40 to 20 out of 100."
    out = str(await tool({"action": "volume", "tv": "Parents", "change": -30}, _ctx()))
    assert out == "Set Parents's volume from 20 to 0 out of 100."
    assert casts.volumes[-1] == ("aaaa1111-0000", PARENTS, 0) and casts.sent == []


async def test_volume_is_never_touched_under_somebody_elses_show() -> None:
    casts = LiveCasts(VIEWS)
    out = str(await _tool(casts)({"action": "volume", "tv": "Twins Room", "level": 90}, _ctx()))
    assert "Nothing the box cast is up on Twins Room" in out and casts.volumes == []


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"level": 120}, "`level` must be a whole number (0 to 100)"),
        ({"level": "loud"}, "`level` must be"),
        ({"level": 0.5}, "`level` must be"),
        ({"level": True}, "`level` must be"),
        ({"level": "50.5"}, "`level` must be"),
        ({"level": float("inf")}, "`level` must be"),
        ({"change": -101}, "`change` must be a whole number (-100 to 100)"),
        ({"level": 10, "change": 5}, "not both"),
        ({"tv": ""}, "Name the `tv`"),
        ({"tv": "Kitchen"}, "No one TV"),
    ],
)
async def test_a_bad_volume_call_is_told_what_to_fix(args: dict[str, Any], said: str) -> None:
    casts = LiveCasts(VIEWS)
    out = str(await _tool(casts)({"action": "volume", "tv": "Parents", **args}, _ctx()))
    assert said in out and casts.volumes == []


@pytest.mark.parametrize(
    ("why", "said"),
    [("fixed", "only its own remote"), ("not_ours", "no longer on its screen"), ("x", "wasn't")],
)
async def test_a_refused_volume_change_says_why(why: str, said: str) -> None:
    casts = LiveCasts(VIEWS)
    casts.refuse_volume = why
    out = str(await _tool(casts)({"action": "volume", "tv": "Parents", "level": 5}, _ctx()))
    assert out.startswith("Parents's volume is unchanged") and said in out


async def test_status_lists_each_tvs_volume() -> None:
    casts = LiveCasts(VIEWS)
    tvs = [{**t, "reading": {"volume_level": 0.55, "volume_muted": t["id"] == BIG}} for t in TVS]

    async def listed() -> dict[str, Any]:
        return {
            "tvs": [{**t, "state": "busy" if t["id"] in casts.busy else t["state"]} for t in tvs]
        }

    casts.tvs = listed  # type: ignore[method-assign]
    out = str(await _tool(casts)({"action": "status"}, _ctx()))
    assert "- Parents: in use (off), won't take it; volume 55\n" in out
    assert "- Big TV: in use (nothing open), won't take it; volume 55, muted" in out


# ---- the remote: pause, resume, seek, mute ---------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        (90, 90.0),
        ("90", 90.0),
        ("1:30", 90.0),
        ("1:02:03", 3723.0),
        ("-0:30", -30.0),
        ("-45", -45.0),
        (None, None),
    ],
)
def test_a_time_is_seconds_or_a_clock(raw: Any, want: float | None) -> None:
    assert C.clock_seconds(raw) == want


@pytest.mark.parametrize("raw", ["1:75", "soon", True, float("nan"), 10**7, "1:60:00"])
def test_a_time_that_is_none_is_refused(raw: Any) -> None:
    assert isinstance(C.clock_seconds(raw), str)


async def test_the_remote_pauses_resumes_and_seeks_the_tv_the_box_has_up() -> None:
    casts = LiveCasts(VIEWS)
    tool = _tool(casts)
    out = str(await tool({"action": "pause", "tv": "Parents"}, _ctx()))
    assert out == "Paused “Dinner” on Parents; it's paused at 1:40 of 10:00."
    await tool({"action": "resume", "tv": "Parents"}, _ctx())
    await tool({"action": "seek", "tv": "Parents", "to": "2:00"}, _ctx())
    await tool({"action": "seek", "tv": "Parents", "by": "-30"}, _ctx())
    await tool({"action": "mute", "tv": "Parents"}, _ctx())
    assert [c[2:] for c in casts.controls] == [
        ("pause", None),
        ("play", None),
        ("seek", 120.0),
        ("jump", -30.0),
        ("mute", None),
    ]
    assert {c[:2] for c in casts.controls} == {("aaaa1111-0000", PARENTS)}


@pytest.mark.parametrize(
    ("args", "said"),
    [
        ({"action": "seek", "tv": "Parents"}, "give `to`"),
        ({"action": "seek", "tv": "Parents", "to": 5, "by": 5}, "give `to`"),
        ({"action": "seek", "tv": "Parents", "to": "-1:00"}, "not below 0"),
        ({"action": "seek", "tv": "Parents", "to": "later"}, "a clock"),
        ({"action": "pause"}, "Name the `tv`"),
        ({"action": "pause", "tv": "Twins Room"}, "Nothing the box cast is up on Twins Room"),
    ],
)
async def test_a_remote_call_that_cannot_go_says_why(args: dict[str, Any], said: str) -> None:
    casts = LiveCasts(VIEWS)
    out = str(await _tool(casts)(args, _ctx()))
    assert said in out and casts.controls == []


async def test_the_remote_loops_and_unloops_the_video_the_box_has_up() -> None:
    casts = LiveCasts(VIEWS)
    tool = _tool(casts)
    out = str(await tool({"action": "loop", "tv": "Parents"}, _ctx()))
    assert out.startswith("Looping “Dinner” on Parents")
    out = str(await tool({"action": "unloop", "tv": "Parents"}, _ctx()))
    assert out.startswith("Stopped looping “Dinner” on Parents")
    assert [c[2:] for c in casts.controls] == [("loop", None), ("unloop", None)]


async def test_a_loop_the_tv_cannot_do_says_why() -> None:
    casts = LiveCasts(VIEWS)
    casts.refuse_control = "cant_loop"
    out = str(await _tool(casts)({"action": "loop", "tv": "Parents"}, _ctx()))
    assert "only a YouTube video, or a video or track cast with loop, loops" in out


def test_a_looping_player_says_so() -> None:
    player = {"player_state": "PLAYING", "position": 30.0, "duration": 120.0, "loop": True}
    assert C.player_words(player) == "playing at 0:30 of 2:00, on a loop"


async def test_a_refused_remote_button_says_why() -> None:
    casts = LiveCasts(VIEWS)
    casts.refuse_control = "cant_seek"
    out = str(await _tool(casts)({"action": "seek", "tv": "Parents", "by": 30}, _ctx()))
    assert out.startswith("Not done on Parents:") and "live stream" in out


async def test_status_says_where_each_cast_is_playing() -> None:
    casts = LiveCasts(VIEWS)
    reading = {"player_state": "PLAYING", "media_position": 65.0, "media_duration": 3700.0}
    tvs = [{**t, "reading": reading if t["id"] == PARENTS else {}} for t in TVS]

    async def listed() -> dict[str, Any]:
        return {
            "tvs": [{**t, "state": "busy" if t["id"] in casts.busy else t["state"]} for t in tvs]
        }

    casts.tvs = listed  # type: ignore[method-assign]
    out = str(await _tool(casts)({"action": "status"}, _ctx()))
    assert "(notice aaaa1111); playing at 1:05 of 1:01:40" in out


@pytest.mark.parametrize("words", [C.outcome_words, C.youtube_words, C.live_words])
def test_a_cast_the_tv_has_not_shown_yet_is_never_said_to_be_up(words: Any) -> None:
    """The Parents TV, 2026-12-25: jerv said "It's up" over a TV that had closed the clip."""
    view = CastView(
        "n",
        "jerv",
        "A video",
        "",
        200,
        datetime.now(UTC),
        None,
        [TvOutcome("tv1", "Parents", "woke", NOT_SEEN_YET, "c")],
    )
    said, shown = words(view)
    assert "hasn't shown it playing yet" in said and "Don't say it's up" in said
    assert shown is True


# --- a briefing read aloud (cast/briefing.py) ---

REPORT_ID = "0b6f5a0e-2d1c-4b7e-9a51-3c2d1e0f9a88"
BRIEF = "Good evening.\n\n## Weather\nRain tonight.\n\n## Space\nA launch Friday.\n"


class FakeBriefings:
    def __init__(self, refuse: str | None = None) -> None:
        self.started: list[dict[str, Any]] = []
        self.refuse = refuse
        self.jobs: dict[str, Any] = {}

    @staticmethod
    def slide(title: str, stories: list[Any], k: int) -> bytes:
        return f"slide {k} of {len(stories)}: {title}".encode()

    def start(self, **kw: Any) -> Any:
        if self.refuse:
            raise CastRefused(self.refuse)
        self.started.append(kw)
        return SimpleNamespace(id="job-1")

    def for_notice(self, notice_id: str) -> Any:
        return self.jobs.get(notice_id)


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The library: one briefing, written in this chat."""
    seen: dict[str, Any] = {"fetched": []}
    record = SimpleNamespace(id=REPORT_ID, question="Daily news, Dec 27", report_md=BRIEF)

    async def fetch(_maker: Any, ref: str, *, principal_id: str = "") -> Any:
        seen["fetched"].append(ref)
        return record if ref in (REPORT_ID, "Daily news, Dec 27") else None

    async def for_session(_maker: Any, *, session_id: str, limit: int, principal_id: str) -> Any:
        if session_id != CHAT:
            return []
        return [
            SimpleNamespace(id="other", tool="deep_research"),
            SimpleNamespace(id=REPORT_ID, tool="news_briefing"),
        ]

    async def library(_maker: Any, *, limit: int, principal_id: str = "") -> Any:
        return [SimpleNamespace(id="newest-any")], 1

    async def newest(_maker: Any, *, tool: str, principal_id: str = "") -> Any:
        assert tool == "news_briefing"
        return seen.get("newest_brief")

    monkeypatch.setattr(C, "fetch_report", fetch)
    monkeypatch.setattr(C, "latest_report_id", newest)
    monkeypatch.setattr(C, "list_reports_for_session", for_session)
    monkeypatch.setattr(C, "list_reports", library)
    return seen


async def test_a_briefing_waits_on_a_card_naming_the_report(
    kept: list[bytes], reports: dict[str, Any]
) -> None:
    proposals, casts, brief = FakeProposals(), FakeCasts(), FakeBriefings()
    out = await _tool(casts, proposals=proposals, briefings=brief)(
        {"tv": "Big TV", "briefing": "latest"}, _ctx()
    )
    assert isinstance(out, ToolOutput) and out.proposal is not None
    ((_, spec),) = proposals.staged
    (node,) = spec.nodes
    assert spec.title == "Play the briefing on Big TV"
    # "latest" is this chat's newest briefing, passing over a newer research report.
    assert node.preview["briefing"] == REPORT_ID and reports["fetched"] == [REPORT_ID]
    assert "3 stories" in node.preview["body"]
    assert kept == [b"slide 0 of 3: Daily news, Dec 27"]
    assert brief.started == [] and casts.sent == []


async def test_a_granted_tv_starts_the_briefing_at_once(
    kept: list[bytes], reports: dict[str, Any]
) -> None:
    brief = FakeBriefings()
    tool = _tool(grants=Grants((CHAT, BIG)), briefings=brief)
    out = await tool({"tv": "Big TV", "briefing": REPORT_ID}, _ctx())
    assert "Getting the briefing ready for Big TV" in _text(out)
    assert brief.started == [
        {"report_md": BRIEF, "title": "Daily news, Dec 27", "tv_id": BIG, "sender": "jerv"}
    ]


async def test_latest_outside_this_chat_is_the_newest_briefing_anywhere(
    kept: list[bytes], reports: dict[str, Any]
) -> None:
    reports["newest_brief"] = REPORT_ID
    brief = FakeBriefings()
    tool = _tool(grants=Grants(("elsewhere", BIG)), briefings=brief)
    await tool({"tv": "Big TV", "briefing": "latest"}, _ctx("elsewhere"))
    assert brief.started[0]["report_md"] == BRIEF
    assert reports["fetched"] == [REPORT_ID]


async def test_with_no_briefing_anywhere_latest_is_the_librarys_newest(
    kept: list[bytes], reports: dict[str, Any]
) -> None:
    out = await _tool(grants=Grants(("elsewhere", BIG)), briefings=FakeBriefings())(
        {"tv": "Big TV", "briefing": "latest"}, _ctx("elsewhere")
    )
    assert reports["fetched"] == ["newest-any"] and "No report found" in _text(out)


@pytest.mark.parametrize(
    ("args", "brief", "said"),
    [
        ({"briefing": "nope"}, FakeBriefings(), "No report found"),
        ({"briefing": "latest", "say": "hi"}, FakeBriefings(), "give `briefing` alone"),
        ({"briefing": "latest"}, None, "can't be read aloud"),
        ({"briefing": "latest"}, FakeBriefings(refuse="too_long"), "runs past the 30 minutes"),
    ],
)
async def test_a_briefing_that_cant_go_says_why(
    kept: list[bytes], reports: dict[str, Any], args: dict[str, Any], brief: Any, said: str
) -> None:
    tool = _tool(grants=Grants((CHAT, BIG)), briefings=brief)
    out = await tool({"tv": "Big TV", **args}, _ctx())
    assert said in _text(out)


async def test_a_briefing_never_goes_over_a_tv_in_use(
    kept: list[bytes], reports: dict[str, Any]
) -> None:
    brief = FakeBriefings()
    out = await _tool(grants=Grants((CHAT, TWINS)), briefings=brief)(
        {"tv": "twins", "briefing": "latest"}, _ctx()
    )
    assert "Not cast" in _text(out) and brief.started == []


async def test_an_approved_briefing_card_reads_the_report_again(
    no_db: None, reports: dict[str, Any]
) -> None:
    brief = FakeBriefings()
    await _executor(FakeCasts(), briefings=brief)(OWNER_CTX, *_card(briefing=REPORT_ID))
    assert brief.started == [
        {"report_md": BRIEF, "title": "Daily news, Dec 27", "tv_id": PARENTS, "sender": "jerv"}
    ]


@pytest.mark.parametrize(
    ("ref", "brief", "said"),
    [
        ("not-a-uuid", FakeBriefings(), "not a report id"),
        ("1b6f5a0e-2d1c-4b7e-9a51-3c2d1e0f9a88", FakeBriefings(), "gone"),
        (REPORT_ID, None, "can't be read aloud"),
        (REPORT_ID, FakeBriefings(refuse="tts_unavailable"), "can't speak"),
    ],
)
async def test_a_briefing_card_that_cant_go_is_held(
    no_db: None, reports: dict[str, Any], ref: str, brief: Any, said: str
) -> None:
    with pytest.raises(LeafRefused, match=said):
        await _executor(FakeCasts(), briefings=brief)(OWNER_CTX, *_card(briefing=ref))


def test_status_lists_where_each_story_of_a_briefing_starts() -> None:
    view = CastView("n9", "jerv", "Daily news", "", 900, datetime.now(UTC), None, [])
    brief = FakeBriefings()
    brief.jobs["n9"] = SimpleNamespace(titles=["Intro", "Weather"], chapters=[5.0, 95.5])
    words = C.chapter_words(brief, [(view, 600, frozenset({BIG}))])  # type: ignore[arg-type]
    assert (
        words
        == "“Daily news” is a briefing; seek `to` a story's start: 1 Intro 0:05, 2 Weather 1:35."
    )
    assert C.chapter_words(None, [(view, 600, frozenset({BIG}))]) == ""


# ---- a video on a loop (2026-12-29) --------------------------------------------------------------
# On the box, two takes of a song were meant to loop on the Parents' TV: jerv set a reminder to
# cast it again each time it ended, and the TV, still reading "playing", refused the recast.


async def test_a_granted_video_asked_for_on_a_loop_is_cast_to_loop(clips: list[Any]) -> None:
    casts = FakeCasts()
    out = await _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "genvideo:feed1234", "loop": True}, _ctx()
    )
    (sent,) = casts.sent
    assert sent["play"] and sent["loop"] is True
    assert "on a loop" in str(out) and "No reminder is needed" in str(out)


async def test_a_video_not_asked_to_loop_is_cast_once(clips: list[Any]) -> None:
    casts = FakeCasts()
    await _tool(casts, Grants((CHAT, BIG)), fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "genvideo:feed1234"}, _ctx()
    )
    assert casts.sent[0]["loop"] is False


async def test_a_still_is_never_looped() -> None:
    out = await _tool(fetch=fake_fetch)({"tv": "Big TV", "title": "Hi", "loop": True}, _ctx())
    assert "a still doesn't end" in str(out)


async def test_a_loop_rides_the_card_to_the_approved_cast(no_db: None, clips: list[Any]) -> None:
    cards = FakeProposals()
    await _tool(proposals=cards, fetch=fake_fetch)(
        {"tv": "Big TV", "artifact": "genvideo:feed1234", "loop": True}, _ctx()
    )
    node = cards.staged[0][1].nodes[0]
    assert node.preview["loop"] is True and node.label == "Play a video on Big TV, on a loop"
    casts = FakeCasts()
    await _media_executor(casts)(OWNER_CTX, *_card(video="genvideo:feed1234", loop=True))
    await _media_executor(casts)(OWNER_CTX, *_card(video="genvideo:feed1234"))
    assert [s["loop"] for s in casts.sent] == [True, False]
