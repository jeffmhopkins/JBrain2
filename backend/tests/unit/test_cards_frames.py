"""Choosing the frames of a card scan and flattening a card, on synthetic clips: a card slid
in blurred, held sharp, slid out, three times over a textured table."""

import io

import numpy as np
from PIL import Image, ImageFilter

from jbrain.cards.frames import (
    CARD_SIZE,
    flatten,
    number_strip,
    order_corners,
    pick_stills,
    sharpness,
)
from jbrain.media import SampledFrame

W, H = 640, 480
HOLD_X, HOLD_Y = 194, 64
CARD_W, CARD_H = 252, 352
STEP_MS = 166


def _jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _table() -> Image.Image:
    rng = np.random.default_rng(1)
    return Image.fromarray(rng.integers(60, 90, (H, W, 3)).astype(np.uint8))


def _card(seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    face = rng.integers(0, 255, (CARD_H // 2, CARD_W // 2, 3)).astype(np.uint8)
    return Image.fromarray(face).resize((CARD_W, CARD_H), Image.Resampling.NEAREST)


def _scan(cards: int = 3) -> tuple[list[SampledFrame], list[list[int]]]:
    """Frames of `cards` cards slid through, and the timestamps of their held frames."""
    table = _table()
    frames: list[SampledFrame] = []
    held: list[list[int]] = []
    t = 0
    for c in range(cards):
        face = _card(c)
        held.append([])
        path = [*range(-260, HOLD_X, 40), *([HOLD_X] * 6), *range(HOLD_X, 700, 40)]
        for x in path:
            frame = table.copy()
            frame.paste(face, (x, HOLD_Y))
            if x == HOLD_X:
                held[-1].append(t)
            else:
                frame = frame.filter(ImageFilter.BoxBlur(4))
            frames.append(SampledFrame(t, _jpeg(frame)))
            t += STEP_MS
    return frames, held


def _held_quad() -> list[tuple[float, float]]:
    left, top = HOLD_X / W, HOLD_Y / H
    right, bottom = (HOLD_X + CARD_W) / W, (HOLD_Y + CARD_H) / H
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


def test_every_held_card_yields_one_still_from_its_hold() -> None:
    frames, held = _scan(3)
    stills = pick_stills(frames)
    times = [s.timestamp_ms for s in stills]
    # Each card's hold gives exactly one pick inside it; the empty table between cards may
    # add stills of its own, which the vision read then finds no card in.
    for hold in held:
        assert sum(hold[0] <= t <= hold[-1] for t in times) == 1
    assert len(stills) < len(frames) / 8


def test_different_cards_slid_into_the_same_spot_are_not_merged() -> None:
    # Same outline, same place, different art: a whole-frame hash called these one card.
    table = _table()
    frames: list[bytes] = []
    for c in range(2):
        held = table.copy()
        held.paste(_card(10 + c), (HOLD_X, HOLD_Y))
        moving = table.copy()
        moving.paste(_card(10 + c), (HOLD_X + 200, HOLD_Y))
        moving = moving.filter(ImageFilter.BoxBlur(4))
        frames += [_jpeg(held)] * 4 + [_jpeg(moving)] * 2
    stills = pick_stills([SampledFrame(i * STEP_MS, f) for i, f in enumerate(frames)])
    assert len([s for s in stills if s.timestamp_ms < 4 * STEP_MS]) == 1
    assert len([s for s in stills if 6 * STEP_MS <= s.timestamp_ms < 10 * STEP_MS]) == 1


def test_a_clip_that_never_moves_is_one_still() -> None:
    frame = _jpeg(_card(7).resize((W, H)))
    stills = pick_stills([SampledFrame(i * STEP_MS, frame) for i in range(10)])
    assert len(stills) == 1


def test_a_long_clip_keeps_only_the_sharpest_stills() -> None:
    frames, _ = _scan(3)
    assert len(pick_stills(frames, max_stills=2)) == 2


def test_unreadable_frames_are_skipped() -> None:
    assert pick_stills([SampledFrame(0, b"not a jpeg")]) == []


def test_blur_lowers_sharpness() -> None:
    sharp = np.asarray(_card(3).convert("L"))
    blurred = np.asarray(_card(3).convert("L").filter(ImageFilter.BoxBlur(4)))
    assert sharpness(sharp) > 4 * sharpness(blurred)
    assert sharpness(np.zeros((4, 4), dtype=np.uint8)) == 0.0


def test_the_models_clockwise_order_is_kept_so_a_sideways_card_stays_upright() -> None:
    # A card lying on its side, its own top-left at the image's bottom-left.
    sideways = [(0.1, 0.9), (0.1, 0.1), (0.9, 0.1), (0.9, 0.9)]
    assert order_corners(sideways) == sideways


def test_a_scrambled_outline_is_reordered_clockwise_from_the_top_left() -> None:
    quad = _held_quad()
    scrambled = [quad[2], quad[0], quad[3], quad[1]]
    assert order_corners(scrambled) == quad


def test_a_reordered_landscape_outline_is_turned_to_portrait() -> None:
    wide = [(0.9, 0.3), (0.1, 0.3), (0.1, 0.6), (0.9, 0.6)]  # counter-clockwise, landscape
    ordered = order_corners(wide)
    assert ordered is not None
    top = abs(ordered[1][0] - ordered[0][0]) + abs(ordered[1][1] - ordered[0][1])
    side = abs(ordered[3][0] - ordered[0][0]) + abs(ordered[3][1] - ordered[0][1])
    assert top < side


def test_outlines_that_are_not_four_points_or_not_a_shape_are_refused() -> None:
    assert order_corners([(0, 0), (1, 0), (1, 1)]) is None
    assert order_corners([(0, 0), (1, 0), (1,), (0, 1)]) is None
    assert order_corners([(0.5, 0.5)] * 4) is None


def test_flatten_cuts_the_card_alone_to_card_size() -> None:
    table = _table()
    face = _card(5)
    table.paste(face, (HOLD_X, HOLD_Y))
    crop = flatten(_jpeg(table), _held_quad())
    assert crop is not None
    with Image.open(io.BytesIO(crop)) as img:
        assert img.size == CARD_SIZE
        got = np.asarray(img.convert("L").resize((CARD_W, CARD_H))).astype(np.int16)
    want = np.asarray(face.convert("L")).astype(np.int16)
    # The crop is the card's face, not the table: close to it pixel for pixel.
    assert np.abs(got - want).mean() < 25


def test_flatten_refuses_a_speck_and_an_unreadable_frame() -> None:
    frame = _jpeg(_table())
    speck = [(0.5, 0.5), (0.51, 0.5), (0.51, 0.51), (0.5, 0.51)]
    assert flatten(frame, speck) is None
    assert flatten(b"nope", _held_quad()) is None


def test_number_strip_is_the_enlarged_bottom_band() -> None:
    crop = _jpeg(Image.new("RGB", CARD_SIZE, "white"))
    strip = number_strip(crop)
    assert strip is not None
    with Image.open(io.BytesIO(strip)) as img:
        assert img.width == CARD_SIZE[0] * 2
        assert img.height < CARD_SIZE[1] / 2
    assert number_strip(b"nope") is None
