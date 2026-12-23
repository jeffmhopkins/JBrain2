"""The two box-side stages before the rules: finding where a frame changed, and saying what
is there (docs/plans/LAN_CAMERAS_PLAN.md W3b and W3f, research in
docs/mocks/camera-screens/motion-research.md).

`framediff.FrameDiff` finds the motion in each frame of a camera's small stream
(`watcher.MotionWatcher` reads it from the camaudio relay), and `objects.ObjectDetectClient`
asks the rapidocr sidecar's YOLOX-nano what is there, only once something moved. Without a
detector (switched off for the camera, or the sidecar unreachable) motion counts as class
"motion", placed where the differencer found it, or anywhere for the camera's own alarm.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

import numpy as np

from jbrain.cameras.motion_rules import Box, Detection


class MotionFinder(Protocol):
    """Frame differencing on one camera's stream: the boxes (percent of the picture) where
    this grey frame differs from the ones before it, or none for a still scene."""

    def regions(self, gray: np.ndarray) -> Sequence[Box]: ...


class ObjectDetector(Protocol):
    """A small object model, run on a still and only where it moved (`regions`, or the
    whole picture for None). Classes are already mapped to the rules' own (person, vehicle,
    animal), boxes are percent of the picture. Raises `DetectorUnavailable` when it cannot
    answer, so the pipeline falls back to plain motion rather than losing the event."""

    async def detect(
        self, frame: bytes, regions: Sequence[Box] | None = None
    ) -> Sequence[Detection]: ...


class DetectorUnavailable(Exception):
    """The detector could not run: no sidecar, no model in its image, or no answer."""
