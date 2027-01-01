"""Waist-up painted puppets whose arms move (docs/plans/PUPPET_GESTURES_PLAN.md).

A waist-up puppet is one painted picture of the character from the head down to the belly,
cropped by the frame like a TV medium shot so the body runs off the stage's bottom edge (owner,
2027-01-01: "it doesn't cut off on the legs ... so it doesn't look like it's on a table"; asked
for "waist up", the image model finished the body off with a flat base, so it is painted to the
hips and cropped here). Every edit is made on that whole picture, so each lines up with it pixel
for pixel: the blink and the mouths, read through the square around the head that
`puppet_picture`'s face steps work in, and the arm poses. A pose is kept only where it changed
the picture, the way a mouth is; on the box the face came back unchanged under every pose, so
the mouths still fit over any of them. Each pose has an in-between, halfway from rest, that the
driver shows for two frames going in and out, as stop motion does.
"""

from __future__ import annotations

import base64
import io
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog
from PIL import Image, ImageChops, ImageFilter

from jbrain.agent.grounding import GroundingError, parse_grounding, to_pixels
from jbrain.llm import LlmError, LlmImage
from jbrain.video import puppet_picture as pp
from jbrain.video import puppets

if TYPE_CHECKING:
    from jbrain.llm import LlmRouter

log = structlog.get_logger(__name__)

Box = pp.Box

# The stage every rig shares (the drawn puppets', a face's too): 512 wide and VIEW_H tall, the
# picture at its bottom, so a waist-up body meets the stage's bottom edge.
WIDTH = 512
VIEW_H = pp.VIEW_H
# Painted head to hips on a 3:4 picture; the medium shot is cut from it.
BODY_FRAMING = (
    "One character from the top of the head down to the hips, standing, centered, facing"
    " straight at the viewer, not too big in the frame, with room on both sides and a little"
    " above the head, both arms hanging relaxed at the sides with the hands in view, eyes open,"
    " mouth closed and relaxed, plain uncluttered background." + pp.DRESSED
)
# A head-only puppet given arms: its face is set small at the top of a tall plain picture and
# painted out to the hips around it, in the look it was painted in. Nothing the face may lack
# is named: "keep any glasses, beard or mustache", written while trying the owner's own puppet,
# gave a woman's comic face a beard and glasses (owner, 2027-01-01).
ARMS = (
    "Paint the rest of this character's body around its face, in the same style as the face"
    " ({style}): the same character, shown from the top of the head down to the hips, standing,"
    " centered, facing the camera, both arms hanging relaxed at the sides with the hands in"
    " view. Keep the face and hair exactly as they are, and add nothing that is not in the"
    " face already. Paint the plain gray border as a plain uncluttered background."
)
# The clothes a head-only puppet shows at its picture's foot, carried on: without it the 9B
# dressed a comic figure's black top as a gray tee and a clay one's dark blue shirt as olive
# (box, 2027-01-01). Said of whatever shows, so it names no garment a puppet may lack.
ARMS_CLOTHES = (
    " Whatever clothes show at the bottom of the face's picture carry on down the body as the"
    " same clothes, in exactly the same colors."
)
# Who the face is, read off it (`who_is`), leads the ask, as a photo's does: told only "this
# character", the 9B painted a comic woman's body, and then her face, as a man's.
ARMS_WHO = "The character is {who}. "
ARMS_CANVAS = (768, 1024)
# Where the face goes on that picture, as shares of its width: the room asked for around a
# standing figure.
ARMS_FACE = 0.4
ARMS_FACE_TOP = 0.07
# The crop: from a little over the head's top down this far, as shares of the width. The
# figure painted head to hips is about as tall as the picture is wide, so this ends above the
# hips, where a medium shot does.
CROP_ABOVE = 0.05
CROP_TALL = 0.95
# The stage holds a picture up to VIEW_H / WIDTH as tall as it is wide.
MAX_TALL = VIEW_H / WIDTH
KEEP_ARMS = (
    " Keep everything else exactly the same: the same character, face, eyes, mouth, hair,"
    " clothes, framing, lighting and background. Only the arms move. No text, letters or"
    " writing anywhere."
)


@dataclass(frozen=True)
class Gesture:
    """One arm pose: what the edit is told, what the check holds it to, its in-between, and
    what is said while it paints."""

    prompt: str
    look: str
    mid: str
    said: str


# The sides are the picture's, not the character's: "his left arm" came back as either.
GESTURES: dict[str, Gesture] = {
    "wave": Gesture(
        "Change only the arm on the right side of the picture: raise it, bent at the elbow,"
        " with the open hand up beside the shoulder, palm facing the viewer, in a friendly"
        " wave.",
        "one hand raised beside the shoulder, palm out, waving; the other arm at rest",
        "Change only the arm on the right side of the picture: bend it at the elbow so the"
        " forearm points up and forward at chest height, the hand open, halfway through"
        " raising it to wave.",
        "Painting it waving…\n",
    ),
    "explain": Gesture(
        "Change only the arms: both forearms raised in front of the belly, the hands open with"
        " the palms up and out, as when explaining something.",
        "both forearms raised in front of the belly, hands open, palms up and out",
        "Change only the arms: both forearms lifted a little way forward from the sides,"
        " halfway to being raised in front of the belly, the hands open.",
        "Painting it explaining…\n",
    ),
    "point": Gesture(
        "Change only the arm on the right side of the picture: raise it out to the side,"
        " pointing with the index finger toward the right edge of the picture.",
        "one arm raised out to the side, pointing with the index finger; the other at rest",
        "Change only the arm on the right side of the picture: lift it halfway out from the"
        " side, the hand starting to point toward the right edge of the picture.",
        "Painting it pointing…\n",
    ),
    "shrug": Gesture(
        "Change only the arms: both elbows bent, the forearms out to the sides and the palms"
        " turned up at chest height, in a shrug.",
        "both elbows bent, forearms out to the sides, palms up, a shrug",
        "Change only the arms: both elbows bent a little, the forearms lifted halfway out to"
        " the sides, the palms starting to turn up.",
        "Painting it shrugging…\n",
    ),
    "together": Gesture(
        "Change only the arms: both hands brought together and clasped in front of the belly.",
        "both hands clasped together in front of the belly",
        "Change only the arms: both hands lifted halfway toward the middle of the belly, not"
        " yet touching.",
        "Painting its hands together…\n",
    ),
}
POSE_CHECK = (
    "The first picture is a character. The second should be the same character with only its"
    " arms moved, into this pose: {want}. Compare them closely. Answer only with JSON like"
    ' {{"shape": true, "same": true}}. "shape" is false if the arms are clearly not in that'
    ' pose. "same" is false if anything besides the arms changed: the face, hair, clothes,'
    ' colors or background, or writing added. When either is false, add "changed": "what is'
    ' wrong".'
)
MID_LOOK = "the arms partway between hanging at rest and this pose: {want}"
# How many pixels of the face, past DIFF_LEVEL, a pose may change before it is thrown away:
# the mouths are laid over the face, and a face the pose moved would show them off it.
FACE_HELD_PX = 120
# How far, in pixels, a pose's face pixel may sit from the body's and still count as the same.
# The image model paints at its own size, a little off the source's shape (880 by 1184 for a
# 768 by 1024 picture), so resized back its picture sits a pixel or so off, and the 9B redraws a
# face's fine lines a pixel differently. Compared pixel for pixel, that threw away the 9B's
# wave, explain and point three times each as "moved the face" on the box (2027-01-01) with the
# face unchanged. Each pixel is held to its nearest match within this reach instead: on the box's
# own poses of a test figure the most any kept face then counted was 15 pixels, where the same
# textured face moved by 3 counted over 600.
FACE_REACH_PX = 2
# A pose's changes grow this far and are feathered this much into the body's own pixels, its
# box has this much room around them, and fewer than this many changed pixels mean the edit
# left the arms alone.
POSE_GROW = 21
POSE_FEATHER = 8
POSE_PAD = 16
POSE_MIN_PX = 400
# How far inside a pose's box its hole in the body is, in the picture's pixels.
HOLE_IN = 2
# A pose's picture and its mask, in bytes; the rig's caps (puppets.MAX_RIG_BYTES) hold ten.
# A pose's box shows over the body with a hard edge, so it keeps most of the body's quality.
POSE_BYTES = 20_000
POSE_MASK_BYTES = 6_000
BODY_BYTES = 90_000
BODY_MATTE_BYTES = 20_000
# The square the face's steps see, as shares of where the blink found the eyes: on a painted
# close-up at SIDE the eyes' outer corners span about 212 px, their middle 182 px down.
EYE_SPAN = 212 / pp.SIDE
EYE_DOWN = 182 / pp.SIDE
FACE_ASK = (
    "Where is the character's face? Answer only with JSON like"
    ' [{"bbox_2d": [x1, y1, x2, y2], "label": "face"}].'
)
# On a close-up at SIDE a face's box is about 300 px wide with its middle 250 px down.
FACE_SPAN = 300 / pp.SIDE
FACE_DOWN = 250 / pp.SIDE
# How a waist-up puppet moves besides its mouth, blink and arms.
BODY_MOTION = {"bob": 0.0, "blink": 0.5, "brow": 0.0}
# A marker the rig carries so what reads a rig back knows a waist-up one.
FIGURE = "figure"


def _png_of(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG")
    return out.getvalue()


def medium_shot(img: Image.Image, matte: Image.Image | None) -> Box:
    """The medium shot cut from a picture painted head to hips: from a little over the top of
    the head, where the cutout says the character starts, down to above the hips."""
    w, h = img.size
    top = 0
    if matte is not None:
        rows = matte.convert("L").resize((1, h), Image.Resampling.BOX).tobytes()
        # A row where a sliver of the character shows, so a wisp of hair counts as the top.
        top = next((y for y, v in enumerate(rows) if v >= 6), 0)
    y1 = max(0, top - round(CROP_ABOVE * w))
    tall = min(round(CROP_TALL * w), round(MAX_TALL * w), h - y1)
    return Box(0, y1, w, y1 + tall)


def eyes_in(body: Image.Image, blink: Image.Image) -> Box | None:
    """Where a blink of the whole picture changed it in its upper half: the eyes, or None when
    it changed nothing like a pair of eyes."""
    w, h = body.size
    diff = pp.changed(body, blink)
    diff.paste(0, (0, h * 6 // 10, w, h))
    box = diff.getbbox()
    if box is None:
        return None
    found = Box(*box)
    if not (0.05 * w <= found.w <= 0.5 * w and found.h <= 0.15 * h):
        return None
    return found


def frame_from_eyes(eyes: Box, size: tuple[int, int]) -> Box:
    """The square around the head that puts its eyes where a painted close-up has them."""
    side = round(eyes.w / EYE_SPAN)
    return _square(eyes.cx - side / 2, eyes.cy - side * EYE_DOWN, side, size)


def frame_from_face(face: Box, size: tuple[int, int]) -> Box:
    side = round(face.w / FACE_SPAN)
    return _square(face.cx - side / 2, face.cy - side * FACE_DOWN, side, size)


def _square(x: float, y: float, side: int, size: tuple[int, int]) -> Box:
    w, h = size
    side = max(64, min(side, w, h))
    left = min(max(0, round(x)), w - side)
    top = min(max(0, round(y)), h - side)
    return Box(left, top, left + side, top + side)


async def find_face(router: LlmRouter, body: Image.Image, *, local_only: bool) -> Box | None:
    """The face's box from a vision read, in the picture's pixels; None when the read found
    none or none the size of a face on a figure."""
    w, h = body.size
    try:
        result = await router.complete(
            "agent.vision",
            system=pp.MOUTH_SYSTEM,
            user_text=FACE_ASK,
            images=[LlmImage(media_type="image/jpeg", data=pp._jpeg(body))],
            strength="vision",
            max_tokens=4096,
            local_only=local_only,
        )
        boxes, _points = parse_grounding(result.text or "")
        if not boxes:
            return None
        _provider, model = await router.effective_spec("agent.vision", "vision")
        pixels = to_pixels(boxes[:1], served_model=model, width=w, height=h)
    except (LlmError, GroundingError) as exc:
        log.info("puppet_body.face_unread", error=type(exc).__name__)
        return None
    if not pixels:
        return None
    f = pixels[0]
    box = Box(f.x1, f.y1, f.x2, f.y2)
    if not (0.08 * w <= box.w <= 0.6 * w and box.cy < 0.6 * h):
        return None
    return box


def face_box(head: pp.HeadParts) -> Box:
    """The face the mouths and blink lie on, in the face picture's pixels: from the eyes to
    the bottom of the mouth's area, as wide as the eyes."""
    left, right = head.eyes
    return Box(
        min(left.x1, head.area.x1), min(left.y1, right.y1), max(right.x2, head.area.x2),
        head.area.y2,
    )  # fmt: skip


def in_body(frame: Box, box: Box) -> Box:
    """A box in the face picture's pixels, in the whole picture's."""
    k = frame.w / pp.SIDE
    return Box(
        frame.x1 + round(box.x1 * k), frame.y1 + round(box.y1 * k),
        frame.x1 + round(box.x2 * k), frame.y1 + round(box.y2 * k),
    )  # fmt: skip


def face_moved(body: Image.Image, pose: Image.Image, face: Box) -> bool:
    """Whether the pose changed the face the mouths lie on: pixels of either face with no match
    in the other's within FACE_REACH_PX. Both ways, so a line painted over counts as much as a
    line painted anew."""
    a, b = body.convert("RGB"), pose.convert("RGB")
    changed = ImageChops.lighter(_unmatched(a, b, face), _unmatched(b, a, face))
    cut = [0] * (pp.DIFF_LEVEL + 1) + [255] * (255 - pp.DIFF_LEVEL)
    held = changed.point(cut).filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    return held.histogram()[255] > FACE_HELD_PX


def _unmatched(ours: Image.Image, theirs: Image.Image, face: Box) -> Image.Image:
    """How far each pixel of `theirs` inside `face` is from its nearest match in `ours`, within
    FACE_REACH_PX, by the channel that differs most. A slide past the picture's edge reads black
    there; the unslid match is always among them, so that never adds a change."""
    seen = theirs.crop(_t(face))
    near: Image.Image | None = None
    for dx in range(-FACE_REACH_PX, FACE_REACH_PX + 1):
        for dy in range(-FACE_REACH_PX, FACE_REACH_PX + 1):
            at = (face.x1 + dx, face.y1 + dy, face.x2 + dx, face.y2 + dy)
            r, g, b = ImageChops.difference(ours.crop(at), seen).split()
            off = ImageChops.lighter(ImageChops.lighter(r, g), b)
            near = off if near is None else ImageChops.darker(near, off)
    assert near is not None
    return near


def _t(box: Box) -> tuple[int, int, int, int]:
    return box.x1, box.y1, box.x2, box.y2


def moved(body: Image.Image, pose: Image.Image, opening: int = 5) -> Image.Image:
    """Where a pose changed the picture, by the channel that changed most: an arm's skin and a
    gray wall differ in hue far more than in brightness, and read by brightness alone, as the
    mouths are, a raised forearm came out half there."""
    diff = ImageChops.difference(body.convert("RGB"), pose.convert("RGB"))
    r, g, b = diff.split()
    cut = [0] * (pp.DIFF_LEVEL + 1) + [255] * (255 - pp.DIFF_LEVEL)
    return (
        ImageChops.lighter(ImageChops.lighter(r, g), b)
        .point(cut)
        .filter(ImageFilter.MinFilter(opening))
        .filter(ImageFilter.MaxFilter(opening))
    )


@dataclass
class PosePart:
    """One pose as the rig lays it: where, its picture, and its mask (how much of each pixel
    is the character, feathered at the box's edge)."""

    name: str
    box: Box
    picture: Image.Image
    mask: Image.Image


def pose_part(
    name: str,
    body: Image.Image,
    pose: Image.Image,
    body_matte: Image.Image,
    pose_matte: Image.Image,
) -> PosePart | None:
    """The part of the picture a pose changed: the pose's pixels where it changed the body and
    the body's own around them, and its mask from the pose's cutout there and the body's around
    them. So the box's edge is the body's own pixels on both sides and needs no feather: a
    feathered edge over a hole blurred to match it let the page show through where the two
    blurs differed, and the arm at rest through where the box met the stage's edge. None when
    it changed too little."""
    own = moved(body, pose)
    if own.histogram()[255] < POSE_MIN_PX:
        return None
    grown = own.filter(ImageFilter.MaxFilter(POSE_GROW))
    # Never None: `own` has changed pixels, and growing only adds to them.
    found = grown.getbbox() or (0, 0, 0, 0)
    w, h = body.size
    box = Box(
        max(0, found[0] - POSE_PAD), max(0, found[1] - POSE_PAD), min(w, found[2] + POSE_PAD),
        min(h, found[3] + POSE_PAD),
    )  # fmt: skip
    where = grown.filter(ImageFilter.GaussianBlur(POSE_FEATHER / 2))
    picture = pp.patch(body, pose, where)
    mask = Image.composite(pose_matte.convert("L"), body_matte.convert("L"), where)
    t = _t(box)
    return PosePart(name, box, picture.crop(t), mask.crop(t))


def _gray(img: Image.Image, budget: int) -> str:
    """A mask as a gray PNG, fewer pixels until it fits: drawn at its own size, a mask made of
    fewer pixels only softens."""
    data = b""
    for share in (4, 3, 2, 1):
        size = (max(1, img.width * share // 4), max(1, img.height * share // 4))
        out = io.BytesIO()
        img.convert("L").resize(size, Image.Resampling.LANCZOS).save(
            out, format="PNG", optimize=True
        )
        data = out.getvalue()
        if len(data) <= budget:
            break
    return base64.b64encode(data).decode()


def build_body_rig(
    body: Image.Image,
    matte: Image.Image | None,
    frame: Box,
    head: pp.HeadParts,
    poses: list[PosePart],
    patch_bytes: int = pp.PATCH_BYTES,
) -> str:
    """The rig around a waist-up picture, at the bottom of the stage. The body is masked by
    its cutout, with a hole under each pose that the driver opens with it, so the arm at rest
    never shows through the pose; the poses lie over it, hidden, each under its own mask; the
    blink and the mouths lie on top, where the face picture's steps put them. The whole figure
    is the `#head` the driver nods, gently."""
    w, h = body.size
    k = WIDTH / w
    top = VIEW_H - h * k
    fig = pp.Place(0, top, k)
    face = pp.Place(fig.dx + frame.x1 * k, fig.dy + frame.y1 * k, k * frame.w / pp.SIDE)
    full = Box(0, 0, w, h)
    body_mask = matte if matte is not None else Image.new("L", body.size, 255)
    cut = _gray(body_mask, BODY_MATTE_BYTES)
    # The face's patches are cut out too, by their own copy: a mouth's area can run past the
    # chin, and a rig's picture mask may have one user.
    defs = (
        f'<mask id="cut"><image href="data:image/png;base64,{cut}" {fig.rect(full)}/></mask>'
        f'<mask id="cutface"><image href="data:image/png;base64,{cut}" {fig.rect(full)}/></mask>'
        f'<mask id="holes"><rect x="0" y="0" width="{WIDTH}" height="{VIEW_H}" fill="#fff"/>'
    )
    for part in poses:
        # Inside the pose's box, so the two edges never meet side by side, where their
        # antialiasing let the page show through in a hairline.
        # The stage's own edges are left flush, or a sliver of the arm at rest shows there.
        b = part.box
        hole = Box(
            b.x1 + (HOLE_IN if b.x1 > 0 else 0), b.y1 + (HOLE_IN if b.y1 > 0 else 0),
            b.x2 - (HOLE_IN if b.x2 < w else 0), b.y2 - (HOLE_IN if b.y2 < h else 0),
        )  # fmt: skip
        defs += f'<rect id="hole-{part.name}" {fig.rect(hole)} fill="#000" opacity="0"/>'
    defs += "</mask>"
    laid = ""
    for part in poses:
        defs += (
            f'<mask id="pm-{part.name}"><image'
            f' href="data:image/png;base64,{_gray(part.mask, POSE_MASK_BYTES)}"'
            f" {fig.rect(part.box)}/></mask>"
        )
        laid += (
            f'<image id="pose-{part.name}"'
            f' href="data:image/jpeg;base64,{pp._jpeg(part.picture, POSE_BYTES)}"'
            f' {fig.rect(part.box)} mask="url(#pm-{part.name})" opacity="0"/>'
        )
    left, right = head.eyes
    eye_boxes = [
        Box(max(0, b.x1 - 12), max(0, b.y1 - 12), min(pp.SIDE, b.x2 + 12), min(pp.SIDE, b.y2 + 12))
        for b in (left, right)
    ]
    parts = pp._cut(head.closed, eye_boxes[0], "eye-l", at=face)
    parts += pp._cut(head.closed, eye_boxes[1], "eye-r", at=face)
    parts += "".join(
        pp._cut(img, head.area, f"mouth-{name}", patch_bytes, at=face)
        for name, img in head.shapes.items()
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {VIEW_H}">'
        f"<defs>{defs}</defs>"
        f'<g id="head"><g id="{FIGURE}" mask="url(#cut)"><image'
        f' href="data:image/jpeg;base64,{pp._jpeg(body, BODY_BYTES)}" {fig.rect(full)}'
        f' mask="url(#holes)"/></g>{laid}<g mask="url(#cutface)">{parts}</g>'
        f'<rect id="mouth" {face.rect(head.area)} fill="none"/></g></svg>'
    )
    return puppets.sanitize_rig(svg)


is_body_rig = puppets.is_body_rig


def body_pictures(look: pp.Look, gestures: tuple[str, ...]) -> int:
    """The pictures `figure` paints after the figure itself: the blink, every mouth, and each
    gesture with its in-between."""
    return 1 + pp.head_pictures(look, screen=False, blink=False) + 2 * len(gestures)


async def _cut_body(cutout: pp.Cutout | None, img: Image.Image) -> Image.Image | None:
    """The cutout of a whole picture at its own size, or None when there is none to be had or
    it kept nothing like a character."""
    if cutout is None:
        return None
    matte = await cutout(img)
    if matte is None or not pp.usable_matte(matte):
        return None
    return matte.resize(img.size, Image.Resampling.LANCZOS)


async def _pose(
    p: pp._Painter, body: Image.Image, face: Box, prompt: str, want: str
) -> Image.Image | None:
    """One pose painted and looked over, once more with the next seed when it moved the face or
    missed; None when it never came right."""
    for again in range(2):
        if again:
            pp.expect(p.render, 1)
        img = await p.edit_whole(prompt + KEEP_ARMS, again)
        if face_moved(body, img, face):
            await p.say("That pose moved the face; painting it again…\n")
            continue
        seen = await pp.mouth_verdict(
            p.router, body, img, local_only=p.local_only, ask=POSE_CHECK.format(want=want)
        )
        if seen.wrong is None:
            return img
        await p.say(f"That pose isn't right ({seen.wrong}); painting it again…\n")
    return None


async def figure(
    p: pp._Painter, png: bytes, *, cutout: pp.Cutout | None, gestures: tuple[str, ...]
) -> str:
    """The rig from a picture painted head to hips: cropped to a medium shot, cut out, its face
    found, blinked and given its mouths, and each gesture painted with its in-between."""
    say = p.say
    with Image.open(io.BytesIO(png)) as opened:
        tall = opened.convert("RGB")
    await p.shown(tall)
    await say("Taking the background off…\n")
    tall_matte = await _cut_body(cutout, tall)
    shot = medium_shot(tall, tall_matte)
    body = tall.crop(_t(shot))
    matte = tall_matte.crop(_t(shot)) if tall_matte is not None else None
    # Every edit from here is of the medium shot, so each lines up with it.
    p.use(_png_of(body))
    p.body = body
    await say("Painting it blinking…\n")
    blink = await p.edit_whole(pp.BLINK)
    eyes = eyes_in(body, blink)
    if eyes is not None:
        frame = frame_from_eyes(eyes, body.size)
    else:
        await say("Finding the face…\n")
        found = await find_face(p.router, body, local_only=p.local_only)
        if found is None:
            raise pp.PaintError("The painter couldn't find the face on that figure; try again.")
        frame = frame_from_face(found, body.size)
    p.framed(body, frame)
    closed = p.head_of(blink)
    seen = await pp.mouth_verdict(p.router, p.face, closed, local_only=p.local_only)
    if seen.wrong is not None:
        pp.expect(p.render, 1)
    # A blink that changed more than the eyelids is painted again, and checked, on the face.
    head = await pp._head(
        p, cutout=None, backdrop=False, blink=closed if seen.wrong is None else None
    )
    face = in_body(frame, face_box(head))
    poses: list[PosePart] = []
    for name in gestures:
        g = GESTURES[name]
        await say(g.said)
        full = await _pose(p, body, face, g.prompt, g.look)
        if full is None:
            pp.expect(p.render, -1)  # its in-between is never painted
            await say(f"The {name} pose never came right, so it is left out.\n")
            continue
        mid = await _pose(p, body, face, g.mid, MID_LOOK.format(want=g.look))
        for pose_name, img in ((name, full), (f"{name}-mid", mid)):
            if img is None:
                continue
            white = Image.new("L", body.size, 255)
            pose_matte = white
            if matte is not None:
                cut_pose = await _cut_body(cutout, img)
                if cut_pose is None:
                    # Laid over a cut-out body, a pose with none of its own would show its
                    # painted wall as a square around the arm.
                    await say(f"The {pose_name} pose couldn't be cut out, so it is left out.\n")
                    continue
                pose_matte = cut_pose
            base_matte = matte if matte is not None else white
            part = pose_part(pose_name, body, img, base_matte, pose_matte)
            if part is not None:
                poses.append(part)
    try:
        return build_body_rig(body, matte, frame, head, poses, patch_bytes=p.look.patch_bytes)
    except puppets.RigError as exc:
        raise pp.PaintError(f"The painting could not be made into a puppet: {exc}") from None


GESTURE_ORDER = tuple(GESTURES)


async def paint(
    render: pp._Render,
    router: LlmRouter,
    words: str,
    *,
    say: Callable[[str], Awaitable[None]],
    seed: int | None = None,
    local_only: bool = True,
    cutout: pp.Cutout | None = None,
    look: pp.Look = pp.CLAY,
    show: pp.Show | None = None,
    gestures: tuple[str, ...] = GESTURE_ORDER,
) -> puppets.Puppet:
    """A waist-up puppet of the subject in `words`, painted in the `look`, arms and all."""
    subject = " ".join(words.split())[: pp.WORDS_MAX]
    if not subject:
        raise pp.PaintError("Say what the puppet should look like.")
    pp.expect(render, 1 + body_pictures(look, gestures))
    await say("Painting the figure…\n")
    png, *_ = await render.render_generate(
        prompt=f"{subject}, {look.style}. {BODY_FRAMING}",
        aspect="portrait",
        resolution="medium",
        seed=seed,
    )
    p = pp._Painter(render, router, png, look, say, seed, local_only, show)
    rig = pp.mark_look(await figure(p, png, cutout=cutout, gestures=gestures), look)
    return puppets.Puppet(
        key="painted",
        name=pp.name_from(subject),
        rig=rig,
        mouth={"style": "painted"},
        # No nod: the whole figure would tip as one piece and lift a corner of the body off the
        # stage's bottom edge.
        motion=dict(BODY_MOTION),
        seed=seed if seed is not None else 7,
        voice=puppets.kokoro_for(subject),
    )


def arms_canvas(face: Image.Image) -> bytes:
    """A head-only puppet's face set small at the top of a tall plain picture, for the image
    model to paint the rest of the figure around."""
    w, h = ARMS_CANVAS
    canvas = Image.new("RGB", ARMS_CANVAS, pp.PHOTO_BORDER)
    side = round(w * ARMS_FACE)
    canvas.paste(
        face.convert("RGB").resize((side, side), Image.Resampling.LANCZOS),
        ((w - side) // 2, round(h * ARMS_FACE_TOP)),
    )
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


async def add_arms(
    render: pp._Render,
    router: LlmRouter,
    rig: str,
    *,
    say: Callable[[str], Awaitable[None]],
    seed: int | None = None,
    local_only: bool = True,
    cutout: pp.Cutout | None = None,
    show: pp.Show | None = None,
    gestures: tuple[str, ...] = GESTURE_ORDER,
) -> str:
    """A head-only painted puppet's rig made waist-up: its face painted out to the hips, then
    blinked, given its mouths and its gestures again on the new picture, since the face moved.
    It is painted in the look the rig carries, or the one its face reads as (`look_for`)."""
    if is_body_rig(rig):
        raise pp.PaintError("That puppet already has arms.")
    parts = pp.parts_of(rig)
    look = await pp.look_for(router, rig, parts.face, local_only=local_only)
    pp.expect(render, 1 + body_pictures(look, gestures))
    who = await pp.who_is(router, parts.face, local_only=local_only)
    await say("Painting the rest of the figure…\n")
    png, *_ = await render.render_edit(
        prompt=(ARMS_WHO.format(who=who) if who else "")
        + ARMS.format(style=look.style)
        + ARMS_CLOTHES
        + pp.DRESSED,
        source_bytes=arms_canvas(parts.face),
        resolution="medium",
        seed=seed,
    )
    p = pp._Painter(render, router, png, look, say, seed, local_only, show)
    return pp.mark_look(await figure(p, png, cutout=cutout, gestures=gestures), look)
