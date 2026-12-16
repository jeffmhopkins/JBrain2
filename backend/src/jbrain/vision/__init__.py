"""On-box vision service clients (docs/plans/RAPIDOCR_PLAN.md).

The RapidOCR sidecar client — a deterministic CPU OCR engine that cross-validates the VLM
text extraction and backs the direct `ocr` tools (jerv + the jcode sandbox) — and the
`aidetect` client, the open "was this made by AI?" detectors.
"""

from jbrain.vision.aidetect import AiDetectClient, AiDetectError, AiDetectResult, ModelScore
from jbrain.vision.rapidocr import (
    FaceBox,
    FaceDetectUnavailable,
    OcrResult,
    OcrServiceError,
    RapidOcrClient,
    detect_faces,
)

__all__ = [
    "AiDetectClient",
    "AiDetectError",
    "AiDetectResult",
    "ModelScore",
    "FaceBox",
    "FaceDetectUnavailable",
    "OcrResult",
    "OcrServiceError",
    "RapidOcrClient",
    "detect_faces",
]
