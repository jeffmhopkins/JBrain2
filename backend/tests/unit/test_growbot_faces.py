"""Whose face is in the creature's newest look (docs/plans/FACE_ID_PLAN.md): how a face is
matched to a person's profile photo, the line the turn gets, the photo routes, and the lane's
step that never holds a turn up. The columns themselves are pinned against real Postgres in
tests/integration/test_growbot_voices_pg.py."""

from __future__ import annotations

import asyncio
import base64
import io
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from jbrain.api import growbot_llm, growbot_voices
from jbrain.api.deps import current_debug_principal, owner_only
from jbrain.auth.service import PrincipalInfo
from jbrain.growbot.faces import Spot, annotate, face_words, look_size, newest_look, where
from jbrain.growbot.voices import (
    FACE_DIM,
    FACE_FLOOR,
    FACE_NEAR,
    MAX_PHOTOS,
    Match,
    PhotosFull,
    Voice,
    VoiceRefused,
    best_face,
    face_scores,
    near_face,
    unit,
)
from jbrain.vision.rapidocr import FacePrint, FacePrintsUnavailable, RapidOcrClient, face_prints

OWNER = PrincipalInfo(id="o1", kind="owner", label="owner")
_ID = "0b7c2f4e-1a2b-4c3d-8e9f-0a1b2c3d4e5f"
_AT = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
_JPEG = b"\xff\xd8\xff\xe0" + bytes(60)
_LOOK = "data:image/jpeg;base64," + base64.b64encode(b"look").decode()


def _axis(i: int) -> list[float]:
    v = [0.0] * FACE_DIM
    v[i] = 1.0
    return v


def _face(i: int) -> FacePrint:
    return FacePrint((0, 0, 10, 10), 0.9, tuple(_axis(i)))


def _m(name: str, score: float) -> Match:
    return Match(voice_id=f"id-{name}", name=name, score=score)


# -- matching -------------------------------------------------------------------------------


def test_a_face_is_named_a_maybe_or_no_one() -> None:
    known = {("a", "Jeff"): [_axis(0)], ("b", "Quorra"): [_axis(1)], ("c", "None yet"): []}
    ranked = face_scores(_axis(0), known)
    assert ranked[0].name == "Jeff" and ranked[0].score == 1.0
    assert [m.name for m in ranked] == ["Jeff", "Quorra"]
    assert best_face(ranked) == ranked[0] and near_face(ranked) is None
    maybe = [_m("Jeff", (FACE_FLOOR + FACE_NEAR) / 2), _m("Quorra", 0.05)]
    assert best_face(maybe) is None and near_face(maybe) == maybe[0]
    assert near_face([_m("Jeff", FACE_NEAR - 0.01)]) is None
    # Two photos this close to one face (sisters, say): neither is named.
    assert best_face([_m("Quorra", 0.6), _m("Tamsin", 0.58)]) is None
    with pytest.raises(VoiceRefused):
        unit([1.0] * 3, FACE_DIM)


def test_a_face_is_matched_against_the_mean_of_a_persons_photos() -> None:
    # Two photos at two angles: a face between them scores better on the mean than on either.
    known = {("a", "Jeff"): [_axis(0), _axis(1)]}
    between = [0.0] * FACE_DIM
    between[0] = between[1] = 1.0
    assert face_scores(between, known)[0].score == 1.0
    assert face_scores(_axis(0), known)[0].score == round(2**-0.5, 4)


# -- the turn's line ------------------------------------------------------------------------


def _turn(*content: Any) -> list[Any]:
    return [
        {"role": "system", "content": "you are a robot"},
        {"role": "user", "content": [{"type": "image_url", "image_url": {"url": _LOOK}}]},
        {"role": "assistant", "content": "hi"},
        {"role": "user", "content": list(content)},
    ]


def test_the_newest_look_is_the_last_picture_of_the_last_user_message() -> None:
    newer = "data:image/png;base64," + base64.b64encode(b"newer").decode()
    msgs = _turn(
        {"type": "image_url", "image_url": {"url": _LOOK}},
        {"type": "text", "text": "what do you see"},
        {"type": "image_url", "image_url": {"url": newer}},
    )
    assert newest_look(msgs) == (3, b"newer")
    # A last message with no picture means this turn took none: an older look is not news.
    assert newest_look(_turn({"type": "text", "text": "hello"})) is None
    assert newest_look([{"role": "user", "content": "plain"}]) is None
    bad = _turn({"type": "image_url", "image_url": {"url": "https://example.com/x.jpg"}})
    assert newest_look(bad) is None


def test_the_line_names_faces_and_says_it_is_not_certain() -> None:
    assert face_words([]) == ""
    two = face_words([Spot("maybe", "Tamsin", across=0.8), Spot("maybe", "Quorra", across=0.2)])
    assert "Quorra's (their photo is the first picture after this)" in two
    assert "Tamsin's (their photo is the second picture after this)" in two
    line = face_words(
        [
            Spot("stranger", where="on the right", across=0.9),
            Spot("named", "Jeff", "on the left, close up", 0.1),
            Spot("maybe", "Quorra", "in the middle", 0.5),
        ]
    )
    assert line.startswith(
        "the faces in your newest look: Jeff's face, one you know, on the left, close up;"
        " a face that may be Quorra's (their photo is the next picture), in the middle;"
        " a face you don't know, on the right ("
    )
    assert "usually right when it names someone" in line


def test_where_a_face_sits_is_said_in_the_pictures_own_words() -> None:
    size = (320, 240)
    assert where((10, 40, 90, 140), size) == ("on the left, close up", 0.15625)
    assert where((140, 100, 180, 140), size)[0] == "in the middle"
    assert where((290, 100, 310, 120), size)[0] == "on the right, farther back"
    assert where((10, 40, 90, 140), None) == ("", 0.5)
    pic = io.BytesIO()
    Image.new("RGB", (320, 240)).save(pic, "JPEG")
    assert look_size(pic.getvalue()) == (320, 240)
    assert look_size(b"look") is None
    turned = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (320, 240)).save(turned, "JPEG", exif=exif)
    assert look_size(turned.getvalue()) == (240, 320)


def _fakes(
    faces: list[FacePrint], ranks: dict[int, list[Match]], photos: dict[str, bytes]
) -> dict[str, Any]:
    async def prints(_pic: bytes) -> Sequence[FacePrint]:
        return faces

    async def rank(vec: Sequence[float]) -> list[Match]:
        return ranks[list(vec).index(1.0)]

    async def photo(vid: str) -> bytes | None:
        return photos.get(vid)

    return {"prints": prints, "rank": rank, "photo": photo}


async def test_the_turn_gets_the_line_and_a_maybe_gets_the_photo_to_compare() -> None:
    msgs = _turn({"type": "image_url", "image_url": {"url": _LOOK}})
    ranks = {
        0: [_m("Jeff", 0.7), _m("Quorra", 0.1)],
        1: [_m("Quorra", 0.3), _m("Jeff", 0.05)],
        2: [_m("Jeff", 0.1), _m("Quorra", 0.05)],
    }
    out, seen = await annotate(
        msgs, **_fakes([_face(0), _face(1), _face(2)], ranks, {"id-Quorra": b"photo"})
    )
    assert seen is not None and seen.row() == {
        "faces": 3,
        "named": ["Jeff"],
        "maybe": ["Quorra"],
        "strangers": 1,
    }
    last = out[-1]["content"]
    assert last[0] == msgs[-1]["content"][0]
    assert last[1]["type"] == "text" and "Jeff's face" in last[1]["text"]
    # A look that isn't a real picture has no size, so no face is placed.
    assert "on the left" not in last[1]["text"]
    assert (
        last[2]["image_url"]["url"]
        == "data:image/jpeg;base64," + base64.b64encode(b"photo").decode()
    )
    # Everything ahead of the newest message is untouched, so the cached prefix holds.
    assert out[:-1] == msgs[:-1] and msgs[-1]["content"] == [msgs[-1]["content"][0]]


async def test_each_face_is_placed_in_the_look_it_was_found_in() -> None:
    pic = io.BytesIO()
    Image.new("RGB", (320, 240)).save(pic, "JPEG")
    look = "data:image/jpeg;base64," + base64.b64encode(pic.getvalue()).decode()
    msgs = _turn({"type": "image_url", "image_url": {"url": look}})
    faces = [
        FacePrint((250, 100, 280, 125), 0.9, tuple(_axis(1))),
        FacePrint((20, 30, 110, 150), 0.9, tuple(_axis(0))),
    ]
    ranks = {0: [_m("Jeff", 0.7)], 1: [_m("Jeff", 0.1)]}
    out, _seen = await annotate(msgs, **_fakes(faces, ranks, {}))
    assert out[-1]["content"][1]["text"].startswith(
        "the faces in your newest look: Jeff's face, one you know, on the left, close up;"
        " a face you don't know, on the right, farther back ("
    )
    # Two maybes found right to left: the line and their photos both go left to right.
    ranks = {0: [_m("Quorra", 0.3)], 1: [_m("Tamsin", 0.3)]}
    photos = {"id-Quorra": b"q", "id-Tamsin": b"t"}
    out, _seen = await annotate(msgs, **_fakes(faces, ranks, photos))
    text, first, second = out[-1]["content"][1:]
    assert text["text"].index("Quorra's") < text["text"].index("Tamsin's")
    assert "Quorra's (their photo is the first picture after this), on the left" in text["text"]
    assert first["image_url"]["url"].endswith(base64.b64encode(b"q").decode())
    assert second["image_url"]["url"].endswith(base64.b64encode(b"t").decode())
    # A maybe whose photo is gone keeps its place, as a face it doesn't know.
    out, _seen = await annotate(msgs, **_fakes(faces, ranks, {"id-Tamsin": b"t"}))
    assert out[-1]["content"][1]["text"].startswith(
        "the faces in your newest look: a face you don't know, on the left, close up;"
        " a face that may be Tamsin's (their photo is the next picture), on the right"
    )


async def test_nothing_is_added_without_faces_or_photos() -> None:
    msgs = _turn({"type": "image_url", "image_url": {"url": _LOOK}})
    assert await annotate(msgs, **_fakes([], {}, {})) == (msgs, None)
    # No photo taught yet: nobody was compared, so no face is a stranger.
    assert await annotate(msgs, **_fakes([_face(0)], {0: []}, {})) == (msgs, None)
    # A maybe whose photo has gone is only a face it doesn't know.
    out, seen = await annotate(msgs, **_fakes([_face(0)], {0: [_m("Jeff", 0.3)]}, {}))
    assert seen is not None and seen.maybe == [] and seen.strangers == 1
    assert "a face you don't know" in out[-1]["content"][-1]["text"]


# -- the lane's step ------------------------------------------------------------------------


class _Store:
    def __init__(self) -> None:
        self.ranked: list[Match] = []
        self.photos: dict[int, bytes] = {}
        self.set: list[tuple[str, bytes, list[float]]] = []

    async def list(self, ctx: Any) -> list[Voice]:
        return [self._voice()]

    async def rank_faces(self, ctx: Any, face: Sequence[float]) -> list[Match]:
        return self.ranked

    async def faces_known(self, ctx: Any) -> bool:
        return bool(self.ranked)

    async def photo(self, ctx: Any, voice_id: str, photo_id: int | None = None) -> bytes | None:
        if voice_id != _ID or not self.photos:
            return None
        if photo_id is None:
            return self.photos[max(self.photos)]
        return self.photos.get(photo_id)

    def _voice(self) -> Voice:
        ids = tuple(sorted(self.photos, reverse=True))
        return Voice(
            id=_ID,
            name="Quorra",
            samples=3,
            seconds=9.5,
            created_at=_AT,
            last_heard_at=None,
            photo_at=_AT if ids else None,
            photo_ids=ids,
        )

    async def add_photo(
        self, ctx: Any, voice_id: str, jpeg: bytes, face: Sequence[float]
    ) -> Voice | None:
        if voice_id != _ID:
            return None
        unit(face, FACE_DIM)
        if len(self.photos) >= MAX_PHOTOS:
            raise PhotosFull("full")
        self.set.append((voice_id, jpeg, list(face)))
        self.photos[max(self.photos, default=0) + 1] = jpeg
        return self._voice()

    async def delete_photo(self, ctx: Any, voice_id: str, photo_id: int) -> Voice | None:
        if voice_id != _ID or self.photos.pop(photo_id, None) is None:
            return None
        return self._voice()


def _sidecar(faces: list[Any], status: int = 200, delay: float = 0.0) -> Any:
    async def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/faces/prints"
        if delay:
            await asyncio.sleep(delay)
        return httpx.Response(status, json={"faces": faces, "width": 10, "height": 10})

    return RapidOcrClient("http://rapidocr", transport=httpx.MockTransport(handle))


def _req(store: _Store | None, client: Any) -> Any:
    state = type("S", (), {"growbot_voices": store, "rapidocr": client})()
    return type("R", (), {"app": type("A", (), {"state": state})()})()


def _row(i: int) -> dict[str, Any]:
    return {"box": [0, 0, 5, 5], "score": 0.9, "print": _axis(i)}


async def test_the_lane_names_the_face_and_a_slow_or_broken_sidecar_costs_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _Store()
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.8)]
    msgs = _turn({"type": "image_url", "image_url": {"url": _LOOK}})
    out, seen = await growbot_llm._faces(_req(store, _sidecar([_row(0)])), msgs)  # noqa: SLF001
    assert seen is not None and seen.named == ["Quorra"] and "Quorra" in str(out[-1])
    assert await growbot_llm._faces(_req(store, _sidecar([], 500)), msgs) == (msgs, None)  # noqa: SLF001
    assert await growbot_llm._faces(_req(None, _sidecar([])), msgs) == (msgs, None)  # noqa: SLF001
    # No photo taught: the sidecar is never asked.
    store.ranked = []
    asked = _sidecar([], 500)
    assert await growbot_llm._faces(_req(store, asked), msgs) == (msgs, None)  # noqa: SLF001
    store.ranked = [Match(voice_id=_ID, name="Quorra", score=0.8)]
    monkeypatch.setattr(growbot_llm, "FACES_BUDGET_S", 0.05)
    slow = _req(store, _sidecar([_row(0)], delay=1.0))
    assert await growbot_llm._faces(slow, msgs) == (msgs, None)  # noqa: SLF001


async def test_the_client_reads_the_sidecars_prints() -> None:
    got = await face_prints(_sidecar([_row(3), {"box": [1], "print": []}, "junk"]), b"jpeg")
    assert len(got) == 1 and got[0].vector[3] == 1.0 and got[0].box == (0, 0, 5, 5)
    with pytest.raises(FacePrintsUnavailable):
        await face_prints(RapidOcrClient(""), b"jpeg")
    with pytest.raises(FacePrintsUnavailable):
        await face_prints(_sidecar([], 400), b"jpeg")


# -- the photo routes -----------------------------------------------------------------------


def _app(store: _Store, client: Any) -> TestClient:
    app = FastAPI()
    app.include_router(growbot_voices.router, prefix="/api")
    app.include_router(growbot_voices.debug_router, prefix="/api")
    app.state.growbot_voices = store
    app.state.rapidocr = client
    app.dependency_overrides[owner_only] = lambda: OWNER
    app.dependency_overrides[current_debug_principal] = lambda: OWNER
    return TestClient(app)


def test_a_person_keeps_up_to_five_photos_each_with_its_largest_faces_print() -> None:
    store = _Store()
    client = _app(store, _sidecar([_row(5), _row(6)]))
    photos = f"/api/growbot/voices/{_ID}/photos"
    got = client.post(photos, content=_JPEG)
    assert got.status_code == 200 and got.json()["photo_ids"] == [1]
    assert got.json()["photo_at"] is not None
    assert store.set == [(_ID, _JPEG, _axis(5))]
    newer = _JPEG + b"2"
    assert client.post(photos, content=newer).json()["photo_ids"] == [2, 1]
    # The avatar is the newest; any one can be fetched by its id.
    newest = client.get(f"/api/growbot/voices/{_ID}/photo")
    assert newest.status_code == 200 and newest.content == newer
    assert newest.headers["content-type"] == "image/jpeg"
    assert "no-store" in newest.headers["cache-control"]
    assert client.get(f"{photos}/1").content == _JPEG
    for _ in range(MAX_PHOTOS - 2):
        assert client.post(photos, content=_JPEG).status_code == 200
    # Full: refused before the sidecar is woken.
    asked = len(store.set)
    full = client.post(photos, content=_JPEG)
    assert full.status_code == 409 and "remove one" in full.json()["detail"]
    assert len(store.set) == asked
    assert client.delete(f"{photos}/2").json()["photo_ids"] == [5, 4, 3, 1]
    assert client.get(f"{photos}/2").status_code == 404
    assert client.delete(f"{photos}/2").status_code == 404
    # Not a JPEG, too big, an unknown person: refused before the sidecar is asked.
    assert client.post(photos, content=b"\x89PNG....").status_code == 400
    big = _JPEG + bytes(growbot_voices.PHOTO_IN_MAX_BYTES)
    assert client.post(photos, content=big).status_code == 413
    assert client.post("/api/growbot/voices/nope/photos", content=_JPEG).status_code == 404
    assert client.get("/api/growbot/voices/nope/photo").status_code == 404
    # An id past a bigint is refused at the door, never a database error.
    assert client.get(f"{photos}/{2**63}").status_code == 422
    assert client.delete(f"{photos}/0").status_code == 422


def test_a_print_the_sidecar_got_wrong_is_the_boxs_fault_not_the_photos() -> None:
    bad = {"box": [0, 0, 5, 5], "score": 0.9, "print": [0.0] * FACE_DIM}
    got = _app(_Store(), _sidecar([bad])).post(f"/api/growbot/voices/{_ID}/photos", content=_JPEG)
    assert got.status_code == 502


def test_a_photo_with_no_face_or_no_sidecar_is_refused_in_words() -> None:
    store = _Store()
    url = f"/api/growbot/voices/{_ID}/photos"
    unread = _app(store, _sidecar([], 400)).post(url, content=_JPEG)
    assert unread.status_code == 400 and "couldn't read" in unread.json()["detail"]
    big = _JPEG + bytes(400_000)
    assert _app(store, _sidecar([_row(0)])).post(url, content=big).status_code == 413
    got = _app(store, _sidecar([])).post(url, content=_JPEG)
    assert got.status_code == 422 and "no face" in got.json()["detail"]
    assert _app(store, _sidecar([], 503)).post(url, content=_JPEG).status_code == 503
    assert _app(store, None).post(url, content=_JPEG).status_code == 503
    assert store.set == []


def test_the_camera_test_names_each_face_in_a_frame() -> None:
    store = _Store()
    store.ranked = [_m("Quorra", 0.7), _m("Jeff", 0.1)]
    client = _app(store, _sidecar([_row(0), _row(1)]))
    got = client.post("/api/growbot/faces/identify", content=_JPEG).json()["faces"]
    assert [(f["name"], f["maybe"]) for f in got] == [("Quorra", None), ("Quorra", None)]
    assert client.post("/api/growbot/faces/identify", content=b"png").status_code == 400
    assert _app(store, None).post("/api/growbot/faces/identify", content=_JPEG).status_code == 503


def test_a_debug_token_scores_each_face_in_a_picture() -> None:
    store = _Store()
    store.ranked = [_m("Quorra", 0.3), _m("Jeff", 0.1)]
    got = _app(store, _sidecar([_row(0)])).post("/api/debug/growbot/faces/identify", content=_JPEG)
    assert got.json() == {
        "faces": [
            {
                "box": [0, 0, 5, 5],
                "name": None,
                "maybe": "Quorra",
                "scores": [{"name": "Quorra", "score": 0.3}, {"name": "Jeff", "score": 0.1}],
            }
        ]
    }
