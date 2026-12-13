"""A Coder chat's attached files: resolved under the session's firewall, uploaded into
the sandbox in order, noted for the agent, and bound to the owner's recorded message."""

from __future__ import annotations

import base64
import importlib.util
import io
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from jbrain.agent.attachments import AttachmentInfo
from jbrain.coder import attachments as ca
from jbrain.coder.sessions import CoderRefused
from jbrain.db.session import SessionContext

CTX = SessionContext(principal_id="o", domain_scopes=("general",))
ROW: Any = SimpleNamespace(model="text-only")
SEEING: Any = SimpleNamespace(model="sees")


CHAT = "chat-1"


def _info(
    n: int,
    name: str,
    media: str = "text/plain",
    size: int = 10,
    session_id: str = CHAT,
    turn_id: str | None = None,
) -> AttachmentInfo:
    return AttachmentInfo(
        f"00000000-0000-0000-0000-{n:012d}",
        name,
        media,
        size,
        f"sha{n}",
        "g",
        session_id=session_id,
        turn_id=turn_id,
    )


class Repo:
    def __init__(self, *infos: AttachmentInfo) -> None:
        self.rows = {i.id: i for i in infos}
        self.bound: list[tuple[list[str], str]] = []

    async def get(self, _ctx: SessionContext, attachment_id: str) -> AttachmentInfo | None:
        return self.rows.get(attachment_id)

    async def bind_to_turn(self, _ctx: SessionContext, ids: list[str], turn_id: str) -> None:
        self.bound.append((ids, turn_id))


class Blobs:
    def __init__(self, **stored: bytes) -> None:
        self.stored = stored

    async def get(self, sha: str) -> bytes:
        if sha == "gone":
            raise FileNotFoundError(sha)
        return self.stored.get(sha, sha.encode())


async def _resolve(repo: Repo, ids: list[str], blobs: Blobs | None = None) -> ca.CoderAttachments:
    return await ca.CoderAttachments.resolve(
        Any,  # type: ignore[arg-type]
        repo,  # type: ignore[arg-type]
        blobs or Blobs(),  # type: ignore[arg-type]
        CTX,
        CHAT,
        ids,
    )


async def test_files_go_up_in_order_and_the_agent_is_told_where(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = _info(1, "crash.log", size=2048), _info(2, "shot.png", "image/png", 3 * 1024 * 1024)
    repo = Repo(a, b)
    sent: list[tuple[str, bytes]] = []

    async def upload(_deps: Any, _row: Any, name: str, data: bytes) -> str:
        sent.append((name, data))
        return f"/home/coder/uploads/{name}"

    monkeypatch.setattr(ca, "upload_file", upload)
    attach = await _resolve(repo, [a.id, b.id, a.id])
    note, images = await attach.upload(ROW)
    assert sent == [("crash.log", b"sha1"), ("shot.png", b"sha2")]
    assert images == []
    assert note == (
        "\n\nThe owner attached these files; they are in the sandbox at:\n"
        "- /home/coder/uploads/crash.log (text/plain, 2 KB)\n"
        "- /home/coder/uploads/shot.png (image/png, 3.0 MB)"
    )
    await attach.bind("turn-1")
    assert repo.bound == [([a.id, b.id], "turn-1")]


def test_sizes_read_plainly() -> None:
    assert ca._size(12) == "12 B"


async def test_nothing_to_upload_is_no_note() -> None:
    assert await (await _resolve(Repo(), [])).upload(ROW) == ("", [])


@pytest.mark.parametrize(
    ("ids", "status"),
    [
        (["not-a-uuid"], 404),
        (["00000000-0000-0000-0000-0000000000ff"], 404),
        ([f"00000000-0000-0000-0000-{n:012d}" for n in range(11)], 400),
    ],
)
async def test_unknown_or_too_many_files_are_refused(ids: list[str], status: int) -> None:
    with pytest.raises(CoderRefused) as exc:
        await _resolve(Repo(), ids)
    assert exc.value.status == status


async def test_a_file_from_another_chat_or_an_earlier_message_is_refused() -> None:
    # RLS scopes by domain, not by chat: the chat and the binding are checked here.
    other = _info(1, "theirs.txt", session_id="chat-2")
    bound = _info(2, "old.txt", turn_id="t0")
    for info in (other, bound):
        with pytest.raises(CoderRefused) as exc:
            await _resolve(Repo(info), [info.id])
        assert exc.value.status == 404


async def test_a_file_no_longer_stored_refuses_the_turn() -> None:
    info = AttachmentInfo(
        "00000000-0000-0000-0000-000000000001",
        "a.txt",
        "text/plain",
        1,
        "gone",
        "g",
        session_id=CHAT,
    )
    attach = await _resolve(Repo(info), [info.id])
    with pytest.raises(CoderRefused) as exc:
        await attach.upload(ROW)
    assert exc.value.status == 410 and "a.txt is no longer stored" in exc.value.detail


async def test_a_file_the_sandbox_refuses_refuses_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(*_a: Any) -> str:
        raise CoderRefused(502, "the sandbox did not take a.txt: full")

    monkeypatch.setattr(ca, "upload_file", refuse)
    attach = await _resolve(Repo(_info(1, "a.txt")), [_info(1, "a.txt").id])
    with pytest.raises(CoderRefused, match="full"):
        await attach.upload(ROW)


_spec = importlib.util.spec_from_file_location(
    "png_decode_for_attachments",
    Path(__file__).resolve().parents[3] / "deploy" / "coder" / "decode" / "png_decode.py",
)
assert _spec is not None and _spec.loader is not None
_DECODER: Any = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_DECODER)


# --- images the model is shown ----------------------------------------------------------------


def _encode(img: Image.Image, fmt: str, **kw: Any) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **kw)
    return buf.getvalue()


def _shown(data: str) -> Image.Image:
    img = Image.open(io.BytesIO(base64.b64decode(data)))
    img.load()
    return img


@pytest.fixture
def placed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    names: list[str] = []

    async def upload(_deps: Any, _row: Any, name: str, _data: bytes) -> str:
        names.append(name)
        return f"/home/coder/uploads/{name}"

    monkeypatch.setattr(ca, "upload_file", upload)
    monkeypatch.setattr(ca.local_catalog, "supports_vision", lambda model: model == "sees")
    return names


async def test_an_image_is_shown_to_a_model_that_sees_as_a_small_rgb_png(
    placed: list[str],
) -> None:
    # A phone photo: a JPEG stored landscape with EXIF saying "rotate 90", and a PNG with
    # transparency. The model gets each upright, on white, as an RGB PNG within the caps.
    exif = Image.Exif()
    exif[0x0112] = 6
    photo = _encode(Image.new("RGB", (3000, 2000), "red"), "JPEG", exif=exif)
    clear = _encode(Image.new("RGBA", (40, 20), (0, 0, 255, 0)), "PNG")
    a, b, c = (
        _info(1, "photo.jpg", "image/jpeg"),
        _info(2, "logo.png", "image/png"),
        _info(3, "a.txt"),
    )
    attach = await _resolve(Repo(a, b, c), [a.id, b.id, c.id], Blobs(sha1=photo, sha2=clear))
    note, images = await attach.upload(SEEING)
    assert placed == ["photo.jpg", "logo.png", "a.txt"]
    assert note.splitlines()[-3:] == [
        f"- /home/coder/uploads/photo.jpg (image/jpeg, 10 B; {ca.SHOWN})",
        f"- /home/coder/uploads/logo.png (image/png, 10 B; {ca.SHOWN})",
        "- /home/coder/uploads/a.txt (text/plain, 10 B)",
    ]
    upright, logo = (_shown(i) for i in images)
    assert upright.format == "PNG" and upright.mode == "RGB"
    assert upright.size == (800, 1200)
    pixel = upright.getpixel((400, 600))
    assert isinstance(pixel, tuple) and pixel[0] > 240
    assert logo.size == (40, 20) and logo.mode == "RGB"
    assert logo.getpixel((0, 0)) == (255, 255, 255)


async def test_a_model_that_cannot_see_is_told_so_and_shown_nothing(placed: list[str]) -> None:
    png = _encode(Image.new("RGB", (8, 8)), "PNG")
    a = _info(1, "shot.png", "image/png")
    note, images = await (await _resolve(Repo(a), [a.id], Blobs(sha1=png))).upload(ROW)
    assert images == [] and note.endswith(f"10 B; {ca.NOT_SHOWN_NO_VISION})")


async def test_past_the_image_cap_and_unreadable_images_are_not_shown(placed: list[str]) -> None:
    png = _encode(Image.new("RGB", (8, 8)), "PNG")
    infos = [_info(n, f"{n}.png", "image/png") for n in range(1, ca.MAX_PROMPT_IMAGES + 3)]
    stored = {f"sha{n}": png for n in range(2, ca.MAX_PROMPT_IMAGES + 3)}
    stored["sha1"] = b"\x89PNG\r\n\x1a\n not really"
    attach = await _resolve(Repo(*infos), [i.id for i in infos], Blobs(**stored))
    note, images = await attach.upload(SEEING)
    words = [line.rsplit("; ", 1)[-1].rstrip(")") for line in note.splitlines()[3:]]
    # An unreadable image counts as tried: a message decodes at most the cap.
    assert words == [
        ca.NOT_SHOWN_UNREADABLE,
        *[ca.SHOWN] * (ca.MAX_PROMPT_IMAGES - 1),
        ca.NOT_SHOWN_TOO_MANY,
        ca.NOT_SHOWN_TOO_MANY,
    ]
    assert len(images) == ca.MAX_PROMPT_IMAGES - 1


def test_a_tall_image_fits_the_decoder_s_height() -> None:
    out = ca.model_png(_encode(Image.new("RGB", (100, 5000)), "PNG"))
    assert out is not None and Image.open(io.BytesIO(out)).size == (24, 1200)


def test_an_image_whose_png_is_too_big_is_shrunk_until_it_fits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    noise = Image.frombytes("RGB", (1000, 1000), random.Random(0).randbytes(3_000_000))
    data = _encode(noise, "PNG")
    monkeypatch.setattr(ca, "IMAGE_MAX_PNG_BYTES", 400 * 1024)
    out = ca.model_png(data)
    assert out is not None and len(out) <= 400 * 1024
    assert max(Image.open(io.BytesIO(out)).size) < 1000
    monkeypatch.setattr(ca, "IMAGE_MAX_PNG_BYTES", 10)
    assert ca.model_png(data) is None


def test_bytes_that_are_not_a_web_image_or_a_bomb_are_never_decoded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert ca.model_png(b"%PDF-1.7") is None
    opened: list[object] = []
    monkeypatch.setattr(ca.ImageOps, "exif_transpose", lambda *a: opened.append(a))
    for size in ((8000, 6000), (6000, 5000)):  # past chat_images' cap, then this one's
        assert ca.model_png(_encode(Image.new("1", size), "PNG")) is None
    assert opened == []


@pytest.mark.parametrize(
    "img",
    [
        Image.new("RGBA", (300, 200), (10, 20, 30, 128)),
        Image.new("P", (50, 40)),
        Image.new("LA", (20, 30)),
        Image.new("I;16", (16, 16)),
        Image.new("RGB", (2500, 900), "green"),
    ],
)
def test_what_the_model_is_shown_is_what_the_supervisor_s_decoder_takes(img: Image.Image) -> None:
    # The route re-encodes every image through deploy/coder/decode; a PNG it refused
    # would reach the model only as "[an image left out: ...]".
    out = ca.model_png(_encode(img, "PNG"))
    assert out is not None
    width, height, rgb = _DECODER.decode(out)
    assert width <= 1280 and height <= 1200 and len(rgb) == width * height * 3
