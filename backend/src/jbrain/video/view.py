"""The `generated_video` status dict and view (v1 contract): what the card, the status route
and Jerv's tools all read. No URLs (invariant #9): the card builds its fetches from
`video_id`."""

from __future__ import annotations

from typing import Any

from jbrain.agent.contracts import ViewPayload
from jbrain.models.video import GeneratedVideo


def video_status(row: GeneratedVideo) -> dict[str, Any]:
    return {
        "video_id": str(row.id),
        "title": row.title,
        "status": row.status,
        "progress": max(0.0, min(1.0, float(row.progress or 0.0))),
        "frames_done": row.frames_done or 0,
        "frames_total": row.frames_total or 0,
        "duration_s": row.duration_s,
        "width": row.width,
        "height": row.height,
        "fps": row.fps,
        "size_bytes": row.size_bytes,
        # Set only when the stream is a lighter re-encode: the download is then this original.
        "source_size_bytes": row.source_size_bytes,
        "quality": row.quality,
        "recipe": row.recipe,
        "error": row.error,
        # Loudness, true peak and any notes from the finished render; None before it ends.
        "audio": row.audio_check,
    }


def video_view(row: GeneratedVideo) -> ViewPayload:
    return ViewPayload(view="generated_video", surface="inline", data=video_status(row))
