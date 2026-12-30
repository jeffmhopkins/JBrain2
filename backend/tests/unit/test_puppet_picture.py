"""Picture mode (video/puppet_picture.py) and the rig fence's pictures (video/puppets.py).
The image service and the vision read are faked (rule 5); the pictures are drawn here."""

from __future__ import annotations

import base64
import io
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image, ImageDraw

from jbrain.llm import LlmError
from jbrain.video import puppet_picture as pp
from jbrain.video import puppets

SKIN = (200, 150, 120)


def _face(*, closed: bool = False, fur: tuple[int, int, int] = SKIN) -> Image.Image:
    """A face on a plain ground: two eyes, open or shut, and a mouth line."""
    img = Image.new("RGB", (pp.SIDE, pp.SIDE), (230, 230, 220))
    d = ImageDraw.Draw(img)
    d.ellipse((96, 60, 416, 470), fill=fur)
    for cx in (190, 322):
        if closed:
            d.line((cx - 24, 170, cx + 24, 170), fill=(20, 20, 20), width=4)
        else:
            d.ellipse((cx - 24, 150, cx + 24, 190), fill=(255, 255, 255))
            d.ellipse((cx - 9, 161, cx + 9, 179), fill=(10, 10, 10))
    d.line((226, 330, 286, 330), fill=(90, 40, 40), width=4)
    return img


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def _jpeg_uri(img: Image.Image | None = None) -> str:
    out = io.BytesIO()
    (img or Image.new("RGB", (8, 8), "red")).save(out, format="JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def _rig(*pictures: str, extra: str = "") -> str:
    imgs = "".join(f'<image href="{p}" x="0" y="0" width="8" height="8"/>' for p in pictures)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g id="head">'
        f'{imgs}<circle id="eye-l" r="2"/><circle id="eye-r" r="2"/>'
        f'<rect id="mouth" x="1" y="1" width="9" height="4"/>{extra}</g></svg>'
    )


# ------------------------------------------------------------------ the fence's pictures


def test_a_jpeg_or_png_picture_passes_the_fence_and_keeps_its_href_on_a_page() -> None:
    jpeg = _jpeg_uri()
    png = "data:image/png;base64," + base64.b64encode(_png(Image.new("RGB", (4, 4)))).decode()
    out = puppets.sanitize_rig(_rig(jpeg, png))
    assert jpeg in out and png in out
    # A page key prefixes ids and #refs, never a picture.
    page = puppets.rig_for_page(out, "pk")
    assert jpeg in page and 'id="pk-eye-l"' in page


@pytest.mark.parametrize(
    "href",
    [
        "https://example.com/x.jpg",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "data:image/jpeg,raw",
        "data:image/jpeg;base64,!!!!",
        "data:image/jpeg;base64,AAAA=A==",
        "data:image/jpeg;base64,QUJD",
        "data:image/png;base64," + base64.b64encode(b"\xff\xd8\xff\xe0abc").decode(),
        "",
    ],
)
def test_a_picture_that_is_not_a_plain_jpeg_or_png_is_dropped(href: str) -> None:
    out = puppets.sanitize_rig(_rig(href))
    assert "<image" not in out and "example.com" not in out


def test_bad_base64_with_the_right_shape_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    import binascii

    def broken(*a: object, **k: object) -> bytes:
        raise binascii.Error("bad")

    monkeypatch.setattr(puppets.base64, "b64decode", broken)
    assert "<image" not in puppets.sanitize_rig(_rig(_jpeg_uri()))


def test_an_xlink_picture_is_read_too() -> None:
    rig = _rig().replace(
        "<circle id",
        f'<image xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="{_jpeg_uri()}"/><circle id',
        1,
    )
    assert 'href="data:image/jpeg' in puppets.sanitize_rig(rig)


def test_pictures_are_capped_in_number_and_size(monkeypatch: pytest.MonkeyPatch) -> None:
    uri = _jpeg_uri()
    with pytest.raises(puppets.RigError, match="at most 2 pictures"):
        puppets.sanitize_rig(_rig(uri, uri, uri))
    monkeypatch.setattr(puppets, "MAX_PICTURE_BYTES", 10)
    with pytest.raises(puppets.RigError, match="over 0 KB"):
        puppets.sanitize_rig(_rig(uri))


def _png_uri(w: int, h: int) -> str:
    out = io.BytesIO()
    Image.new("1", (8, 8)).save(out, format="PNG")
    data = bytearray(out.getvalue())
    # A header that lies about its size: the decompression bomb's trick.
    data[16:24] = w.to_bytes(4, "big") + h.to_bytes(4, "big")
    return "data:image/png;base64," + base64.b64encode(bytes(data)).decode()


def test_a_picture_that_declares_a_huge_size_is_refused() -> None:
    with pytest.raises(puppets.RigError, match="1024 pixels"):
        puppets.sanitize_rig(_rig(_png_uri(20000, 20000)))
    with pytest.raises(puppets.RigError, match="1024 pixels"):
        puppets.sanitize_rig(_rig(_jpeg_uri(Image.new("RGB", (1100, 4), "red"))))
    assert "<image" in puppets.sanitize_rig(_rig(_png_uri(512, 512)))


@pytest.mark.parametrize(
    "data",
    [
        b"\xff\xd8\xff\xe0\x00\x01",  # a segment shorter than its own length field
        b"\xff\xd8\xff\xe0\x00\x04ab\x00\x00\x00\x00",  # not a marker where one should be
        b"\xff\xd8\xff\xff\xd0\xff\xc0\x00\x11\x08",  # cut off inside the frame
        b"\xff\xd8\xff\xe0\x00\x04ab",  # segments that end without a frame
    ],
)
def test_a_jpeg_with_no_readable_frame_is_dropped(data: bytes) -> None:
    uri = "data:image/jpeg;base64," + base64.b64encode(data).decode()
    assert "<image" not in puppets.sanitize_rig(_rig(uri))


def test_a_png_with_no_header_is_dropped() -> None:
    uri = "data:image/png;base64," + base64.b64encode(b"\x89PNG\r\n\x1a\nshort").decode()
    assert "<image" not in puppets.sanitize_rig(_rig(uri))


def _patterned(fills: int, tile: str = "100", units: str = "userSpaceOnUse") -> str:
    shapes = "".join('<rect width="9" height="9" fill="url(#pp)"/>' for _ in range(fills))
    return _rig(
        extra=f'<defs><pattern id="pp" patternUnits="{units}" width="{tile}" height="{tile}">'
        f'<image href="{_jpeg_uri()}" width="8" height="8"/></pattern></defs>{shapes}'
    )


def test_patterns_are_capped_in_fills_and_tile_size() -> None:
    assert "<pattern" in puppets.sanitize_rig(_patterned(4))
    with pytest.raises(puppets.RigError, match="at most 4 shapes"):
        puppets.sanitize_rig(_patterned(5))
    with pytest.raises(puppets.RigError, match="under 16"):
        puppets.sanitize_rig(_patterned(1, tile="0.002"))
    with pytest.raises(puppets.RigError, match="under 16"):
        puppets.sanitize_rig(_patterned(1, tile="wide"))
    with pytest.raises(puppets.RigError, match="userSpaceOnUse"):
        puppets.sanitize_rig(_patterned(1, units="objectBoundingBox"))


@pytest.mark.parametrize(
    "where",
    [
        '<mask id="m"><rect width="9" height="9" fill="url(#pp)"/></mask>',
        '<clipPath id="c"><rect width="9" height="9" style="fill:url(#pp)"/></clipPath>',
        '<g id="tile"><rect width="9" height="9" fill="url(#pp)"/></g><use href="#tile"/>',
    ],
)
def test_a_pattern_fill_that_would_be_drawn_again_is_refused(where: str) -> None:
    rig = _rig(
        extra='<defs><pattern id="pp" patternUnits="userSpaceOnUse" width="99" height="99">'
        f'<image href="{_jpeg_uri()}" width="8" height="8"/></pattern></defs>{where}'
    )
    with pytest.raises(puppets.RigError, match="pattern|copy a picture"):
        puppets.sanitize_rig(rig)


def test_a_textured_face_is_stepped_down_to_fit() -> None:
    import random

    rnd = random.Random(4)
    noisy = Image.frombytes(
        "RGB", (512, 512), bytes(rnd.randrange(256) for _ in range(512 * 512 * 3))
    )
    data = base64.b64decode(pp._jpeg(noisy))
    assert len(data) <= puppets.MAX_PICTURE_BYTES


def test_a_copy_of_a_picture_is_refused() -> None:
    extra = '<use href="#pic"/>'
    rig = _rig(extra=extra).replace(
        "<circle id", f'<g id="pic"><image href="{_jpeg_uri()}"/></g><circle id', 1
    )
    with pytest.raises(puppets.RigError, match="may not copy a picture"):
        puppets.sanitize_rig(rig)


def test_a_pattern_may_not_point_elsewhere() -> None:
    rig = _rig(extra='<defs><pattern id="p" href="#eye-l"/></defs>')
    with pytest.raises(puppets.RigError, match="<use> may only point"):
        puppets.sanitize_rig(rig)


# ------------------------------------------------------------------ finding the parts


def test_the_eyes_are_where_the_blink_changed_the_picture() -> None:
    left, right = pp.find_eyes(_face(), _face(closed=True))
    assert 160 <= left.cx <= 220 and 292 <= right.cx <= 352
    assert 140 <= left.cy <= 200 and left.w < 80 and right.h < 70


def test_a_blink_that_changed_nothing_or_everything_falls_back_to_the_usual_spots() -> None:
    usual = pp._fallback_eyes()
    assert pp.find_eyes(_face(), _face()) == usual
    other = Image.new("RGB", (pp.SIDE, pp.SIDE), (0, 0, 0))
    assert pp.find_eyes(_face(), other) == usual


def test_specks_the_edit_scattered_are_not_eyes() -> None:
    specks = _face()
    d = ImageDraw.Draw(specks)
    for x in range(120, 400, 40):
        d.rectangle((x, 100, x + 2, 102), fill=(0, 0, 0))
    assert pp.find_eyes(_face(), specks) == pp._fallback_eyes()


def test_one_eye_band_with_nothing_in_it_is_none() -> None:
    blank = Image.new("L", (100, 100), 0)
    assert pp._eye_in(blank, 0, 50) is None


def test_the_mouth_is_guessed_under_the_eyes_and_sized_to_the_face() -> None:
    eyes = (pp.Box(166, 150, 214, 190), pp.Box(298, 150, 346, 190))
    guess = pp.guess_mouth(eyes)
    assert guess.cx == pytest.approx(256, abs=1) and guess.cy > 250
    # A found mouth wider than the face takes is pulled in; a dot is widened.
    wide = pp.mouth_rect(pp.Box(100, 300, 420, 340), eyes)
    dot = pp.mouth_rect(pp.Box(250, 318, 262, 322), eyes)
    assert wide.w == pytest.approx(132 * 1.1, abs=1) and dot.w == pytest.approx(132 * 0.45, abs=1)
    assert wide.h == pytest.approx(wide.w * 0.45, abs=1)


def test_the_mouth_shows_on_a_light_face_and_on_black_fur() -> None:
    rect = pp.Box(220, 310, 290, 340)
    light = pp.mouth_colors(_face(), rect)
    dark = pp.mouth_colors(_face(fur=(30, 30, 32)), rect)
    assert light["style"] == "lips" and dark["style"] == "lips"
    # Darker than the skin on a light face; lighter than the fur on a dark one.
    assert int(light["line"][1:3], 16) < SKIN[0]
    assert int(dark["line"][1:3], 16) > 30
    off = pp.mouth_colors(_face(), pp.Box(600, 600, 700, 700))
    assert puppets.is_color(off["line"])


def test_a_name_comes_from_the_words() -> None:
    assert pp.name_from("a black lab in watercolor, smiling") == "Black lab in watercolor"
    assert pp.name_from("The sea captain") == "Sea captain"
    assert pp.name_from("(watercolor)") == "Painted puppet"
    assert len(pp.name_from("x" * 200)) == puppets.NAME_MAX


def test_an_oblong_picture_is_squared_from_its_middle() -> None:
    wide = Image.new("RGB", (800, 400), (0, 0, 0))
    ImageDraw.Draw(wide).rectangle((200, 0, 600, 400), fill=(255, 0, 0))
    got = pp.square(_png(wide))
    corner = got.getpixel((5, 5))
    assert got.size == (pp.SIDE, pp.SIDE)
    assert isinstance(corner, tuple) and corner[0] > 200


def test_the_rig_is_a_safe_puppet_the_driver_can_play() -> None:
    face, blink = _face(), _face(closed=True)
    eyes = pp.find_eyes(face, blink)
    rig = pp.build_rig(face, blink, eyes, pp.mouth_rect(pp.guess_mouth(eyes), eyes))
    assert rig.count("<image") == 2 and 'fill="url(#open)"' in rig
    page = puppets.rig_for_page(rig, "pk")
    assert 'id="pk-mouth"' in page and "url(#pk-open)" in page


# ------------------------------------------------------------------ the vision read


class _Vision:
    def __init__(
        self, text: str = "", *, fails: bool = False, model: str = "qwen4-35b-a3b-v35-gufo"
    ) -> None:
        self.text, self.fails, self.model = text, fails, model
        self.calls: list[dict[str, Any]] = []

    async def complete(self, task: str, **kw: Any) -> Any:
        self.calls.append({"task": task, **kw})
        if self.fails:
            raise LlmError("the vision model is not loaded")
        return SimpleNamespace(text=self.text)

    async def effective_spec(self, task: str, strength: str, **kw: Any) -> tuple[str, str]:
        return "local", self.model


async def test_the_mouth_is_found_by_a_vision_read_in_the_picture_s_pixels() -> None:
    vision = _Vision('[{"bbox_2d": [440, 620, 560, 680], "label": "mouth"}]')
    got = await pp.find_mouth(vision, _face(), local_only=True)  # type: ignore[arg-type]
    assert got is not None and 200 < got.cx < 310 and 300 < got.cy < 360
    call = vision.calls[0]
    assert call["task"] == "agent.vision" and call["local_only"] is True
    assert "DATA" in call["system"] and call["images"][0].media_type == "image/jpeg"


@pytest.mark.parametrize(
    "vision",
    [
        _Vision("no mouth here"),
        _Vision(fails=True),
        _Vision('[{"bbox_2d": [0, 0, 1000, 1000]}]'),
        _Vision('[{"bbox_2d": [500, 500, 502, 501]}]'),
    ],
)
async def test_a_read_that_found_no_plausible_mouth_is_none(vision: _Vision) -> None:
    assert await pp.find_mouth(vision, _face(), local_only=False) is None  # type: ignore[arg-type]


async def test_a_box_that_maps_to_no_pixels_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pp, "to_pixels", lambda *a, **k: [])
    vision = _Vision('[{"bbox_2d": [440, 620, 560, 680]}]')
    assert await pp.find_mouth(vision, _face(), local_only=True) is None  # type: ignore[arg-type]


# ------------------------------------------------------------------ painting


class _Render:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
        self.calls.append(("generate", kw))
        return _png(_face()), None, None

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        self.calls.append(("edit", kw))
        return _png(_face(closed=True)), None


async def test_paint_says_each_step_and_makes_a_puppet() -> None:
    render, said = _Render(), []

    async def say(text: str) -> None:
        said.append(text)

    vision = _Vision('[{"bbox_2d": [440, 620, 560, 680]}]')
    got = await pp.paint(render, vision, "  a fox  in watercolor ", say=say, seed=3)  # type: ignore[arg-type]
    assert got.name == "Fox in watercolor" and got.seed == 3 and got.mouth["style"] == "lips"
    assert got.rig.count("<image") == 2 and got.motion["bob"] < 0.5
    gen, edit = render.calls
    assert gen[1]["prompt"].startswith("a fox in watercolor. ") and gen[1]["seed"] == 3
    assert edit[0] == "edit" and edit[1]["prompt"] == pp.BLINK
    assert edit[1]["source_bytes"].startswith(b"\x89PNG")
    assert [s.split("…")[0] for s in said] == [
        "Painting the face",
        "Painting it blinking",
        "Finding the mouth",
    ]


async def test_paint_guesses_the_mouth_when_none_is_found_and_says_so() -> None:
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    got = await pp.paint(_Render(), _Vision("nothing"), "a fox", say=say)  # type: ignore[arg-type]
    assert got.seed == 7 and any("No mouth found" in s for s in said)


async def test_paint_needs_words_and_says_when_the_rig_will_not_hold() -> None:
    async def say(text: str) -> None:
        return None

    with pytest.raises(pp.PaintError, match="Say what"):
        await pp.paint(_Render(), _Vision(), "   ", say=say)  # type: ignore[arg-type]


async def test_a_painting_too_big_for_a_rig_is_a_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    async def say(text: str) -> None:
        return None

    monkeypatch.setattr(puppets, "MAX_PICTURE_BYTES", 10)
    with pytest.raises(pp.PaintError, match="could not be made into a puppet"):
        await pp.paint(_Render(), _Vision(), "a fox", say=say)  # type: ignore[arg-type]
