"""Waist-up painted puppets with arm poses (PUPPET_GESTURES_PLAN.md), with the image service
and the vision model faked: a drawn figure stands in for every painting."""

from __future__ import annotations

import io
import re
from types import SimpleNamespace
from typing import Any, cast

import pytest
from PIL import Image, ImageDraw

from jbrain.video import puppet_body as pb
from jbrain.video import puppet_picture as pp
from jbrain.video import puppets
from tests.unit.test_puppet_picture import _png, _Vision

W, H = 768, 1024


def _vision(text: str = "", **kw: Any) -> Any:
    """The vision fake, typed as the router the painter wants."""
    return _Vision(text, **kw)


GROUND = (128, 128, 128)
SKIN = (205, 160, 120)
SHIRT = (30, 35, 60)
# Where the fake figure keeps its face, in the tall picture's pixels.
MOUTH_C = (384, 282)
MOUTHS = {
    "mm": (26, 7),
    "ee": (26, 6),
    "eh": (20, 11),
    "ah": (18, 18),
    "oh": (14, 14),
    "oo": (8, 8),
    "fv": (22, 5),
}
# The arm on the right of the picture, at rest and in each pose, as a box.
RIGHT_ARM = {
    "rest": (523, 360, 568, 800),
    "wave": (560, 140, 610, 420),
    "wave-mid": (540, 260, 600, 430),
    "explain": (430, 560, 600, 610),
    "explain-mid": (480, 600, 590, 700),
    "point": (523, 330, 740, 372),
    "point-mid": (523, 360, 700, 420),
    "shrug": (560, 360, 680, 400),
    "shrug-mid": (540, 380, 640, 460),
    "together": (390, 600, 560, 650),
    "together-mid": (430, 620, 570, 720),
}


def _figure(
    *, closed: bool = False, mouth: str | None = None, pose: str = "rest", face_off: int = 0
) -> Image.Image:
    """A figure painted head to hips on a plain ground: a head with eyes and a mouth, a
    shirt, and arms, the right one in `pose`; `face_off` moves the face as a bad edit would."""
    img = Image.new("RGB", (W, H), GROUND)
    d = ImageDraw.Draw(img)
    d.rectangle((250, 340, 518, H), fill=SHIRT)
    d.rectangle((200, 360, 245, 800), fill=SKIN)
    d.rectangle(RIGHT_ARM[pose], fill=SKIN)
    d.ellipse((284 + face_off, 90, 484 + face_off, 350), fill=SKIN)
    for cx in (332, 436):
        cx += face_off
        if closed:
            d.line((cx - 20, 190, cx + 20, 190), fill=(20, 20, 20), width=4)
        else:
            d.ellipse((cx - 20, 174, cx + 20, 206), fill=(255, 255, 255))
            d.ellipse((cx - 8, 182, cx + 8, 198), fill=(10, 10, 10))
    x, y = MOUTH_C
    if mouth is None:
        d.line((x - 22, y, x + 22, y), fill=(90, 40, 40), width=3)
    else:
        rx, ry = MOUTHS[mouth]
        d.ellipse((x - rx, y - ry, x + rx, y + ry), fill=(60, 10, 20))
    return img


def _pose_of(prompt: str) -> str | None:
    for name, g in pb.GESTURES.items():
        if prompt.startswith(g.prompt):
            return name
        if prompt.startswith(g.mid):
            return f"{name}-mid"
    return None


class _Render:
    """The image service, faked: the figure, then each edit as its prompt asks, cropped to the
    medium shot when the source is one."""

    def __init__(self, *, bad: dict[str, int] | None = None, cut: bool = True) -> None:
        # Where the medium shot starts: with no cutout, at the picture's top.
        self.cut = cut
        # How many tries of a pose move the face before one doesn't.
        self.bad = dict(bad or {})
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def render_generate(self, **kw: Any) -> tuple[bytes, Any, Any]:
        self.calls.append(("generate", kw))
        return _png(_figure()), None, None

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        self.calls.append(("edit", kw))
        prompt = kw["prompt"]
        with Image.open(io.BytesIO(kw["source_bytes"])) as src:
            size = src.size
        if pb.ARMS.split("{")[0] in prompt:
            return _png(_figure()), None
        if prompt == pp.BLINK:
            img = _figure(closed=True)
        elif (pose := _pose_of(prompt)) is not None:
            off = 0
            if self.bad.get(pose, 0) > 0:
                self.bad[pose] -= 1
                off = 12
            img = _figure(pose=pose, face_off=off)
        else:
            name = next(n for n, ask in pp.SHAPES.items() if prompt.startswith(ask))
            img = _figure(mouth=name)
        if size != (W, H):
            top = _top() if self.cut else 0
            img = img.crop((0, top, W, top + size[1]))
        return _png(img), None


def _top() -> int:
    # Where the medium shot starts, as the fake's figure and cutout make it.
    fig = _figure()
    matte = _matte_of(fig).resize((pp.SIDE, pp.SIDE)).resize(fig.size, Image.Resampling.LANCZOS)
    return pb.medium_shot(fig, matte).y1


def _matte_of(img: Image.Image) -> Image.Image:
    """The figure's cutout: whatever isn't the ground."""
    gray = img.convert("RGB")
    px = gray.load()
    assert px is not None
    out = Image.new("L", gray.size, 0)
    o = out.load()
    assert o is not None
    for y in range(0, gray.height):
        for x in range(0, gray.width):
            if px[x, y] != GROUND:
                o[x, y] = 255
    return out


async def _cutout(img: Image.Image) -> Image.Image | None:
    # The speech service hands its cutout back square, whatever it was given.
    return _matte_of(img).resize((pp.SIDE, pp.SIDE))


async def _quiet(text: str) -> None:
    return None


GESTURES = ("wave", "point")


async def _paint(render: Any = None, **kw: Any) -> puppets.Puppet:
    kw.setdefault("gestures", GESTURES)
    return await pb.paint(
        render or _Render(),
        _vision(),
        " a bearded man ",
        say=_quiet,
        seed=4,
        cutout=_cutout,
        **kw,
    )


def _ids(rig: str) -> list[str]:
    return re.findall(r' id="([^"]+)"', rig)


async def test_a_waist_up_puppet_is_painted_with_its_poses_over_the_body() -> None:
    render, said = _Render(), []

    async def say(text: str) -> None:
        said.append(text)

    got = await pb.paint(
        render,
        _vision(),
        "a bearded man",
        say=say,
        seed=4,
        cutout=_cutout,
        gestures=GESTURES,
    )
    rig = got.rig
    assert got.name == "Bearded man" and got.mouth == {"style": "painted"}
    assert got.motion["bob"] < 0.15
    ids = _ids(rig)
    for part in ("head", "figure", "cut", "holes", "eye-l", "eye-r", "mouth"):
        assert part in ids
    for pose in ("wave", "wave-mid", "point", "point-mid"):
        assert {f"pose-{pose}", f"hole-{pose}", f"pm-{pose}"} <= set(ids)
    assert all(f"mouth-{n}" in ids for n in pp.SHAPES)
    assert 'viewBox="0 0 512 600"' in rig
    assert rig.count("<image") <= puppets.MAX_PICTURES
    gen = render.calls[0]
    assert gen[0] == "generate" and gen[1]["aspect"] == "portrait"
    assert gen[1]["prompt"] == f"a bearded man, {pp.STYLE}. {pb.BODY_FRAMING}"
    # Every edit after the painting is of the medium shot, never the tall picture.
    shot = [c for c in render.calls[1:]]
    assert shot and all(c[1]["source_bytes"] == shot[0][1]["source_bytes"] for c in shot)
    assert any(s.startswith("Painting it waving") for s in said)
    assert puppets.sanitize_rig(rig) == rig


async def test_the_mouth_lies_on_the_face_in_the_stage_s_units() -> None:
    rig = (await _paint()).rig
    m = re.search(r'<rect id="mouth" x="([\d.]+)" y="([\d.]+)" width="([\d.]+)"', rig)
    assert m is not None
    x, y, w = (float(v) for v in m.groups())
    shot = pb.medium_shot(_figure(), _matte_of(_figure()))
    k = pb.WIDTH / W
    top = pb.VIEW_H - shot.h * k
    mx, my = MOUTH_C[0] * k, top + (MOUTH_C[1] - shot.y1) * k
    assert x < mx < x + w and y < my < y + 60


async def test_the_body_sits_on_the_stage_s_bottom_edge() -> None:
    rig = (await _paint()).rig
    body = re.search(
        r'<g id="figure"[^>]*><image href="[^"]+" x="0" y="([\d.]+)" width="512"'
        r' height="([\d.]+)"',
        rig,
    )
    assert body is not None
    assert float(body.group(1)) + float(body.group(2)) == pytest.approx(pb.VIEW_H, abs=0.05)


async def test_a_pose_that_moved_the_face_is_painted_again_then_left_out() -> None:
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    # The wave moves the face once: its second try is kept. The point, always: left out.
    render = _Render(bad={"wave": 1, "point": 9, "point-mid": 9})
    rig = (
        await pb.paint(
            render,
            _vision(),
            "a man",
            say=say,
            seed=4,
            cutout=_cutout,
            gestures=GESTURES,
        )
    ).rig
    ids = _ids(rig)
    assert "pose-wave" in ids and "pose-point" not in ids and "pose-point-mid" not in ids
    assert any("moved the face" in s for s in said)
    assert any("point pose never came right" in s for s in said)
    seeds = [c[1]["seed"] for c in render.calls if _pose_of(c[1]["prompt"]) == "wave"]
    assert seeds == [4, 5]


async def test_a_pose_the_check_says_is_wrong_is_painted_again() -> None:
    class _Strict(_Vision):
        async def complete(self, task: str, **kw: Any) -> Any:
            self.calls.append({"task": task, **kw})
            ask = kw["user_text"]
            wrong = ask.startswith(pb.POSE_CHECK.split("{")[0]) and "waving" in ask
            from types import SimpleNamespace

            text = '{"shape": false, "same": true, "changed": "no wave"}' if wrong else ""
            return SimpleNamespace(text=text)

    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    rig = (
        await pb.paint(
            _Render(), cast(Any, _Strict()), "a man", say=say, cutout=_cutout, gestures=("wave",)
        )
    ).rig
    assert "pose-wave" not in _ids(rig)
    assert any("isn't right (no wave)" in s for s in said)


async def test_with_no_cutout_the_figure_keeps_its_ground() -> None:
    rig = (
        await pb.paint(_Render(cut=False), _vision(), "a man", say=_quiet, gestures=("wave",))
    ).rig
    assert "pose-wave" in _ids(rig) and puppets.sanitize_rig(rig) == rig


def test_a_pose_hole_is_flush_at_the_stage_s_edges() -> None:
    body = _figure().crop((0, 52, W, 782))
    pose = _figure(pose="point").crop((0, 52, W, 782))
    white = Image.new("L", body.size, 255)
    part = pb.pose_part("point", body, pose, white, white)
    assert part is not None and part.box.x2 < W
    # A pose running off the picture's right edge keeps its box there, and its hole with it.
    edge = Image.new("RGB", body.size, GROUND)
    ImageDraw.Draw(edge).rectangle((600, 100, W, 200), fill=SKIN)
    part = pb.pose_part("edge", Image.new("RGB", body.size, GROUND), edge, white, white)
    assert part is not None and part.box.x2 == W


def test_a_pose_that_changed_too_little_is_no_part() -> None:
    body = _figure()
    white = Image.new("L", body.size, 255)
    assert pb.pose_part("wave", body, body.copy(), white, white) is None


def test_the_medium_shot_starts_over_the_head() -> None:
    fig = _figure()
    shot = pb.medium_shot(fig, _matte_of(fig))
    assert shot.y1 == 90 - round(pb.CROP_ABOVE * W)
    assert shot.h == round(pb.CROP_TALL * W) and shot.w == W
    # With no cutout it starts at the top; it never runs past the picture.
    assert pb.medium_shot(fig, None).y1 == 0
    short = Image.new("RGB", (W, 700), GROUND)
    assert pb.medium_shot(short, None).y2 == 700


def test_the_eyes_are_found_where_a_blink_of_the_whole_picture_changed_it() -> None:
    eyes = pb.eyes_in(_figure(), _figure(closed=True))
    assert eyes is not None and 300 < eyes.x1 < 320 and 450 < eyes.x2 < 470
    # A change like a whole arm's, or none, is no pair of eyes.
    assert pb.eyes_in(_figure(), _figure()) is None
    assert pb.eyes_in(_figure(), _figure(pose="wave")) is None


def test_the_face_s_square_puts_its_eyes_where_a_close_up_has_them() -> None:
    eyes = pp.Box(312, 174, 456, 206)
    frame = pb.frame_from_eyes(eyes, (W, 730))
    assert frame.w == frame.h == round(eyes.w / pb.EYE_SPAN)
    assert frame.cx == pytest.approx(eyes.cx, abs=1)
    # Near an edge it shifts in, never out of the picture, and is never bigger than it.
    edge = pb.frame_from_eyes(pp.Box(0, 0, 144, 30), (W, 730))
    assert edge.x1 == 0 and edge.y1 == 0
    huge = pb.frame_from_eyes(pp.Box(0, 0, 700, 30), (W, 730))
    assert huge.w == 730
    face = pb.frame_from_face(pp.Box(284, 90, 484, 350), (W, 730))
    assert face.w == round(200 / pb.FACE_SPAN)


async def test_the_face_is_found_by_a_vision_read_when_the_blink_shows_no_eyes() -> None:
    vision: Any = _Vision('[{"bbox_2d": [370, 120, 630, 480], "label": "face"}]')
    got = await pb.find_face(vision, _figure(), local_only=True)
    assert got is not None and 250 < got.cx < 520
    assert "DATA" in vision.calls[0]["system"]


@pytest.mark.parametrize(
    "vision",
    [
        _Vision("none"),
        _Vision(fails=True),
        _Vision('[{"bbox_2d": [0, 0, 1000, 1000]}]'),
        _Vision('[{"bbox_2d": [400, 900, 500, 990]}]'),
    ],
)
async def test_a_read_that_found_no_face_on_a_figure_is_none(vision: Any) -> None:
    assert await pb.find_face(vision, _figure(), local_only=True) is None


async def test_a_face_read_that_maps_to_no_pixels_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pb, "to_pixels", lambda *a, **k: [])
    vision: Any = _Vision('[{"bbox_2d": [370, 120, 630, 480]}]')
    assert await pb.find_face(vision, _figure(), local_only=True) is None


class _Blinkless(_Render):
    """A painter whose blinks change nothing, so the eyes can't be read off them."""

    async def render_edit(self, **kw: Any) -> tuple[bytes, Any]:
        if kw["prompt"] == pp.BLINK:
            with Image.open(io.BytesIO(kw["source_bytes"])) as src:
                return _png(src.convert("RGB")), None
        return await super().render_edit(**kw)


async def test_with_no_eyes_in_the_blink_the_face_is_read_then_or_refused() -> None:
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    vision: Any = _Vision('[{"bbox_2d": [370, 110, 630, 450], "label": "face"}]')
    rig = (await pb.paint(_Blinkless(), vision, "a man", say=say, cutout=_cutout, gestures=())).rig
    assert "figure" in _ids(rig) and "Finding the face…\n" in said
    with pytest.raises(pp.PaintError, match="couldn't find the face"):
        await pb.paint(_Blinkless(), _vision("none"), "a man", say=_quiet, gestures=())


async def test_no_words_is_a_sentence() -> None:
    with pytest.raises(pp.PaintError, match="Say what"):
        await pb.paint(_Render(), _vision(), "  ", say=_quiet)


async def test_a_rig_the_fence_refuses_is_a_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(puppets, "MAX_PICTURES", 3)
    with pytest.raises(pp.PaintError, match="could not be made into a puppet"):
        await _paint()


async def test_a_head_only_puppet_is_given_arms_from_its_own_face() -> None:
    head = pp.build_rig(
        _figure().crop((234, 40, 534, 340)).resize((pp.SIDE, pp.SIDE)),
        _figure(closed=True).crop((234, 40, 534, 340)).resize((pp.SIDE, pp.SIDE)),
        (pp.Box(150, 150, 240, 215), pp.Box(272, 150, 362, 215)),
        pp.Box(200, 300, 312, 380),
        {"ah": _figure(mouth="ah").crop((234, 40, 534, 340)).resize((pp.SIDE, pp.SIDE))},
    )
    render = _Render()
    rig = await pb.add_arms(
        render,
        _vision(),
        head,
        say=_quiet,
        seed=2,
        cutout=_cutout,
        gestures=("wave",),
    )
    assert pb.is_body_rig(rig) and "pose-wave" in _ids(rig)
    arms = render.calls[0][1]
    # A face the vision model can't read says nothing of who it is.
    want = pb.ARMS.format(style=pp.STYLE) + pb.ARMS_CLOTHES + pp.DRESSED
    assert arms["prompt"] == want and arms["seed"] == 2
    assert "beard" not in arms["prompt"] and "glasses" not in arms["prompt"]
    # It carries its look, so a change to it is painted in the same one.
    assert pp.look_of(rig) is pp.CLAY
    with Image.open(io.BytesIO(arms["source_bytes"])) as canvas:
        assert canvas.size == pb.ARMS_CANVAS
    with pytest.raises(pp.PaintError, match="already has arms"):
        await pb.add_arms(render, _vision(), rig, say=_quiet)


async def test_a_comic_puppet_is_given_arms_in_comic_not_clay() -> None:
    face = _figure().crop((234, 40, 534, 340)).resize((pp.SIDE, pp.SIDE))
    eyes = (pp.Box(150, 150, 240, 215), pp.Box(272, 150, 362, 215))
    head = pp.build_rig(face, face, eyes, pp.Box(200, 300, 312, 380), {"ah": face})
    # One that says it is comic, and one from before rigs said, whose face reads as comic.
    for rig, vision in (
        (pp.mark_look(head, pp.COMIC), _vision()),
        (head, _vision('{"look": "comic"}')),
    ):
        render = _Render()
        out = await pb.add_arms(render, vision, rig, say=_quiet, cutout=_cutout, gestures=())
        want = pb.ARMS.format(style=pp.COMIC_STYLE) + pb.ARMS_CLOTHES + pp.DRESSED
        assert render.calls[0][1]["prompt"] == want
        assert pp.look_of(out) is pp.COMIC


async def test_a_waist_up_puppet_is_not_repainted_as_a_face() -> None:
    rig = (await _paint(gestures=())).rig
    with pytest.raises(pp.PaintError, match="waist-up puppet can't be repainted"):
        await pp.repaint(_Render(), _vision(), rig, "bigger ears", say=_quiet)


async def test_a_waist_up_rig_keeps_its_marker_on_a_page() -> None:
    rig = (await _paint(gestures=("wave",))).rig
    page = puppets.rig_for_page(rig, "jeff")
    assert pb.is_body_rig(page) and "pose-wave" in page


async def test_an_in_between_that_never_comes_right_leaves_its_pose() -> None:
    rig = (await _paint(_Render(bad={"wave-mid": 9}), gestures=("wave",))).rig
    ids = _ids(rig)
    assert "pose-wave" in ids and "pose-wave-mid" not in ids


async def test_a_cutout_that_kept_nothing_like_a_figure_is_not_used() -> None:
    async def empty(img: Image.Image) -> Image.Image | None:
        return Image.new("L", (pp.SIDE, pp.SIDE), 0)

    rig = (
        await pb.paint(
            _Render(cut=False),
            _vision(),
            "a man",
            say=_quiet,
            cutout=empty,
            gestures=("wave",),
        )
    ).rig
    assert "pose-wave" in _ids(rig)


async def test_a_pose_that_can_t_be_cut_out_over_a_cut_out_body_is_left_out() -> None:
    said: list[str] = []

    async def say(text: str) -> None:
        said.append(text)

    async def only_at_rest(img: Image.Image) -> Image.Image | None:
        # The cutout holds for the figure at rest, and comes back empty for any pose.
        rest = img.size == (W, H) or img.getpixel((580, 200)) == GROUND
        return await _cutout(img) if rest else Image.new("L", (pp.SIDE, pp.SIDE), 0)

    rig = (
        await pb.paint(
            _Render(), _vision(), "a man", say=say, cutout=only_at_rest, gestures=("wave",)
        )
    ).rig
    assert "pose-wave" not in _ids(rig) and "pose-wave-mid" in _ids(rig)
    assert "The wave pose couldn't be cut out, so it is left out.\n" in said


async def test_a_blink_that_changed_more_than_the_eyes_is_painted_again_on_the_face() -> None:
    class _NoBlink(_Vision):
        def __init__(self) -> None:
            super().__init__()
            self.first = True

        async def complete(self, task: str, **kw: Any) -> Any:
            from types import SimpleNamespace

            self.calls.append({"task": task, **kw})
            if kw["user_text"] == pp.SAME_ASK and self.first:
                self.first = False
                return SimpleNamespace(text='{"same": false, "changed": "the brows moved"}')
            return SimpleNamespace(text="")

    render = _Render()
    await pb.paint(render, cast(Any, _NoBlink()), "a man", say=_quiet, cutout=_cutout, gestures=())
    assert [c[1]["prompt"] for c in render.calls].count(pp.BLINK) == 2


async def test_a_waist_up_puppet_never_nods_and_its_face_patches_are_cut_out() -> None:
    got = await _paint(gestures=())
    assert got.motion["bob"] == 0
    assert '<g mask="url(#cutface)"><image id="eye-l"' in got.rig


async def test_a_waist_up_painting_counts_its_pictures_through_repaints_and_dropped_poses() -> None:
    bar: list[tuple[int, int]] = []
    # The wave moves the face twice, so it and its in-between are never kept; the point once.
    inner = _Render(bad={"wave": 2, "point": 1})
    on = pp.OnHd(inner, lambda done, total, *_: bar.append((done, total)))
    await _paint(on)
    # Figure, blink, every mouth, and each gesture with its in-between, before any is painted.
    assert bar[0] == (0, 2 + len(pp.CLAY.order) + 2 * len(GESTURES))
    assert bar[-1] == (len(inner.calls), len(inner.calls))


def test_a_face_a_pixel_off_is_held_but_a_moved_or_redrawn_one_is_not() -> None:
    """The 9B's picture, resized back, sits a pixel off and its fine lines a pixel over; a
    drawn face's thin lines moved, or the whole face moved, still count."""

    def drawn(brow: int = 0, mouth: int = 0, shift: int = 0) -> Image.Image:
        img = Image.new("RGB", (240, 300), (230, 190, 160))
        d = ImageDraw.Draw(img)
        for cx in (80 + shift, 160 + shift):
            d.line((cx - 25, 100 + brow, cx + 25, 100 + brow), fill=(20, 20, 20), width=3)
            d.ellipse((cx - 12, 120, cx + 12, 144), outline=(20, 20, 20), width=3)
        d.line((80 + shift, 220 + mouth, 160 + shift, 220 + mouth), fill=(20, 20, 20), width=3)
        return img

    face = pb.Box(20, 20, 220, 280)
    body = drawn()
    assert not pb.face_moved(body, drawn(shift=1), face)
    assert not pb.face_moved(body, drawn(shift=2), face)
    assert pb.face_moved(body, drawn(brow=-15, mouth=15), face)
    assert pb.face_moved(body, drawn(shift=10), face)
    # A clay face's fine texture, which a slide of two pixels shows all over when compared pixel
    # for pixel.
    grain = Image.effect_noise((24, 30), 120).resize((240, 300))
    clay = Image.merge("RGB", (grain, grain, grain))
    slid = clay.transform(clay.size, Image.Transform.AFFINE, (1, 0, -2, 0, 1, -1))
    assert not pb.face_moved(clay, slid, face)
    # Moved by 3, the textured face no longer lines up; and a face whose lines were painted over
    # counts as changed, though every pixel of it matches the skin beside a line.
    moved = clay.transform(clay.size, Image.Transform.AFFINE, (1, 0, -3, 0, 1, -3))
    assert pb.face_moved(clay, moved, face)
    bare = Image.new("RGB", body.size, (230, 190, 160))
    assert pb.face_moved(body, bare, face)


async def test_arms_are_painted_on_who_the_face_reads_as() -> None:
    """Told only "this character", the 9B painted a comic woman as a man (box, 2027-01-01):
    who the face is, read off the puppet's own face, leads the ask."""
    from tests.unit.test_puppet_picture import _Vision

    class Reads(_Vision):
        async def complete(self, task: str, **kw: Any) -> Any:
            if kw.get("user_text") == pp.WHO_ASK:
                self.calls.append({"task": task, **kw})
                return SimpleNamespace(text='{"who": "a young woman with long blond hair"}')
            return await super().complete(task, **kw)

    face = _figure().crop((234, 40, 534, 340)).resize((pp.SIDE, pp.SIDE))
    eyes = (pp.Box(150, 150, 240, 215), pp.Box(272, 150, 362, 215))
    head = pp.mark_look(
        pp.build_rig(face, face, eyes, pp.Box(200, 300, 312, 380), {"ah": face}), pp.COMIC
    )
    render = _Render()
    await pb.add_arms(render, cast(Any, Reads()), head, say=_quiet, cutout=_cutout, gestures=())
    prompt = render.calls[0][1]["prompt"]
    assert prompt.startswith("The character is a young woman with long blond hair. ")
    assert prompt.endswith(pb.ARMS_CLOTHES + pp.DRESSED)
