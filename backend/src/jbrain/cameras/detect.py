"""The two box-side stages before the rules: finding where a frame changed, and saying what
is there (docs/plans/LAN_CAMERAS_PLAN.md W3b, research in
docs/mocks/camera-screens/motion-research.md).

Interfaces only. No implementation ships yet: the frame differencer needs the camera's
small RTSP stream decoded (W3d brings the stream), and the detector a small CPU model whose
weights and licence are still to pick. Until then the camera's own motion alarm (the
webhook) is the only trigger, and with no detector its motion counts as class "motion"
with no box. The tests drive both stages through fakes.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from jbrain.cameras.motion_rules import Box, Detection


class MotionFinder(Protocol):
    """Frame differencing on one camera's stream: the boxes (percent of the picture) where
    this frame differs from the ones before it, or none for a still scene."""

    def regions(self, camera_id: str, frame: bytes) -> Sequence[Box]: ...


class ObjectDetector(Protocol):
    """A small object model, run on a still and only where it moved (`regions`, or the
    whole picture for None). Classes are already mapped to the rules' own (person, vehicle,
    animal, package), boxes are percent of the picture."""

    async def detect(
        self, frame: bytes, regions: Sequence[Box] | None = None
    ) -> Sequence[Detection]: ...
