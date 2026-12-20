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

import io
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from PIL import Image

from jbrain.agent import casttools as C
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.proposals import LeafRefused, NodeRow, ProposalRow
from jbrain.api import cast_notices as cast_api
from jbrain.cast.service import CastRefused, CastView, TvOutcome
from jbrain.db.session import SessionContext
from jbrain.settings_store import SqlSettingsStore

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
    )
    return handlers["cast_to_tv"]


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
    assert out.view == f"view:{uuid.UUID(int=1)}"
    (sent,) = casts.sent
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


def _executor(casts: FakeCasts) -> Any:
    return C.cast_executor(
        casts,  # type: ignore[arg-type]
        maker=None,  # type: ignore[arg-type]
        blobs=FakeBlobs(),  # type: ignore[arg-type]
        images=FakeImages(),  # type: ignore[arg-type]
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


class FakeStore:
    def __init__(self) -> None:
        self.values: dict[str, Any] = {}

    async def get(self, _ctx: Any, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    async def upsert(self, _ctx: Any, key: str, value: Any) -> None:
        self.values[key] = value

    async def cast_granted(self, ctx: Any, chat_id: str | None, tv_id: str) -> bool:
        return await SqlSettingsStore.cast_granted(self, ctx, chat_id, tv_id)  # type: ignore[arg-type]

    async def grant_cast(self, ctx: Any, chat_id: str, tv_id: str) -> None:
        await SqlSettingsStore.grant_cast(self, ctx, chat_id, tv_id)  # type: ignore[arg-type]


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
    assert not await store.cast_granted(None, CHAT, PARENTS)
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_P), _req(store), OWNER)
    assert await store.cast_granted(None, CHAT, PARENTS)
    assert not await store.cast_granted(None, CHAT, BIG)  # another TV asks again
    assert not await store.cast_granted(None, "chat-2", PARENTS)  # another chat asks again
    assert not await store.cast_granted(None, None, PARENTS)
    now[0] += 6 * 24 * 3600
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_B), _req(store), OWNER)
    assert await store.cast_granted(None, CHAT, PARENTS)
    now[0] += 2 * 24 * 3600
    assert not await store.cast_granted(None, CHAT, PARENTS)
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
    assert not await store.cast_granted(None, CHAT, PARENTS)
    await cast_api.owner_grant(cast_api.GrantIn(proposal_id=CARD_B), _req(store), OWNER)
    assert store.values["cast_tv_grants"].keys() == {"chat-2"}
