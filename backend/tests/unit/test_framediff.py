"""Frame differencing on synthetic frames (jbrain.cameras.framediff): a still scene says
nothing, a moving block is boxed where it is, noise and tiny changes do not count, the mask
hides what it covers, a whole-picture change resets the background, and the sensitivity
moves the threshold."""

from __future__ import annotations

import numpy as np
import pytest

from jbrain.cameras.framediff import (
    WARMUP,
    WORK_H,
    WORK_W,
    FrameDiff,
    changed_between,
    mask_of,
    min_cells,
    threshold,
    to_gray,
)

BG = 100.0


def _scene(block: tuple[int, int, int, int] | None = None, level: float = 200.0) -> np.ndarray:
    """A grey work-size frame with a bright block at (x, y, w, h) in work pixels."""
    frame = np.full((WORK_H, WORK_W), BG, np.float32)
    if block is not None:
        x, y, w, h = block
        frame[y : y + h, x : x + w] = level
    return frame


def _learnt(diff: FrameDiff) -> FrameDiff:
    for _ in range(WARMUP + 1):
        assert diff.regions(_scene()) == []
    return diff


def test_a_still_scene_has_no_motion() -> None:
    diff = _learnt(FrameDiff())
    for _ in range(5):
        assert diff.regions(_scene()) == []


def test_a_moving_block_is_boxed_where_it_is() -> None:
    diff = _learnt(FrameDiff())
    boxes = diff.regions(_scene((160, 90, 40, 60)))
    assert len(boxes) == 1
    box = boxes[0]
    assert box.x == pytest.approx(50, abs=3.2) and box.y == pytest.approx(50, abs=5.6)
    assert box.w == pytest.approx(12.5, abs=3.2) and box.h == pytest.approx(33.3, abs=5.6)
    # It walks on: the box follows it.
    later = diff.regions(_scene((40, 90, 40, 60)))
    assert any(b.x < 25 for b in later)


def test_two_things_apart_are_two_boxes_biggest_first() -> None:
    diff = _learnt(FrameDiff())
    frame = _scene((20, 20, 30, 30))
    frame[100:170, 220:300] = 220.0
    boxes = diff.regions(frame)
    assert len(boxes) == 2 and boxes[0].x > 60 and boxes[1].x < 20


def test_noise_and_specks_are_not_motion() -> None:
    rng = np.random.default_rng(7)
    diff = _learnt(FrameDiff())
    for _ in range(5):
        noisy = _scene() + rng.normal(0, 6, (WORK_H, WORK_W)).astype(np.float32)
        assert diff.regions(noisy) == []
    # A 4 x 4 speck is under one cell's busy share.
    assert diff.regions(_scene((100, 100, 4, 4))) == []


def test_a_change_under_the_threshold_is_not_motion() -> None:
    diff = _learnt(FrameDiff(sensitivity=0))
    assert diff.regions(_scene((100, 60, 60, 60), level=BG + 40)) == []
    keen = _learnt(FrameDiff(sensitivity=100))
    assert keen.regions(_scene((100, 60, 60, 60), level=BG + 40)) != []


def test_the_mask_hides_motion_under_it() -> None:
    sky = mask_of([[(0, 0), (100, 0), (100, 40), (0, 40)]])
    assert sky is not None and sky[:10].all() and not sky[-10:].any()
    diff = _learnt(FrameDiff(mask=sky))
    assert diff.regions(_scene((100, 10, 60, 40))) == []
    assert diff.regions(_scene((100, 120, 60, 40))) != []
    assert mask_of([]) is None


def test_a_whole_picture_change_resets_rather_than_alerts() -> None:
    diff = _learnt(FrameDiff())
    lights_on = np.full((WORK_H, WORK_W), 200.0, np.float32)
    assert diff.regions(lights_on) == []
    # The new picture is the background now.
    assert diff.regions(lights_on) == []


def test_a_whole_picture_change_counts_only_the_unmasked_part() -> None:
    # Two thirds masked: the lights going on change every pixel left, which is a third of
    # the frame, so it is still a new picture there and not a region the size of it.
    third = WORK_W // 3
    mask = np.zeros((WORK_H, WORK_W), bool)
    mask[:, third:] = True
    diff = _learnt(FrameDiff(mask=mask))
    assert diff.regions(np.full((WORK_H, WORK_W), BG + 80, np.float32)) == []
    # The background took the new picture, so the next still frame of it is quiet too.
    assert diff.regions(np.full((WORK_H, WORK_W), BG + 80, np.float32)) == []


def test_nothing_is_reported_while_learning() -> None:
    diff = FrameDiff()
    assert diff.regions(_scene()) == []
    for _ in range(WARMUP - 1):
        assert diff.regions(_scene((100, 60, 60, 60))) == []
    diff.reset()
    assert diff.regions(_scene((100, 60, 60, 60))) == []


def test_sensitivity_moves_the_threshold_and_the_smallest_region() -> None:
    assert threshold(0) == 45 and threshold(100) == 15 and threshold(50) == 30
    assert threshold(-5) == 45 and threshold(500) == 15
    assert min_cells(0) == 4 and min_cells(100) == 1 and min_cells(50) == 2


def test_frames_are_shrunk_to_the_work_size() -> None:
    rgb = np.zeros((360, 640, 3), np.uint8)
    rgb[:, 320:] = 255
    gray = to_gray(rgb)
    assert gray.shape == (WORK_H, WORK_W)
    assert gray[:, :150].max() == 0 and gray[:, 170:].min() > 250
    odd = to_gray(np.full((480, 640, 3), 128, np.uint8))
    assert odd.shape == (WORK_H, WORK_W) and abs(float(odd.mean()) - 128) < 1


def test_two_stills_compared_once_place_what_was_left() -> None:
    before, after = _scene(), _scene((150, 120, 30, 30), level=40.0)
    share, boxes = changed_between(before, after, 50)
    assert boxes and 0 < share < 0.05
    assert 45 <= boxes[0].x <= 48 and 64 <= boxes[0].y <= 68
    # Only the area counts; and a picture brighter all over matches itself.
    sky = mask_of([[(0, 0), (100, 0), (100, 30), (0, 30)]])
    assert changed_between(before, after, 50, sky) == (0.0, [])
    assert changed_between(before, before + 40.0, 50) == (0.0, [])
    assert changed_between(before, after, 50, np.zeros_like(sky)) == (0.0, [])


def test_settled_says_when_a_quiet_frame_is_a_real_one() -> None:
    diff = FrameDiff()
    for _ in range(WARMUP):
        diff.regions(_scene())
        assert not diff.settled
    diff.regions(_scene())
    assert diff.settled
    diff.regions(np.full((WORK_H, WORK_W), 250.0, np.float32))  # The lights went on.
    assert not diff.settled
    diff.reset()
    assert not diff.settled
