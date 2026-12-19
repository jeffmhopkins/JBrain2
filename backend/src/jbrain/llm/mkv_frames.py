"""The JPEG frames of a Motion-JPEG Matroska clip, in order.

Every native clip is cut as MJPEG in Matroska (`jbrain.media`), which llama.cpp's server
decodes itself. Gufo decodes no container: its `input_video` part takes the frames as
pictures. Each MJPEG block already is one whole JPEG, so reading them out is a walk of the
container's element tree, with no decode and no ffmpeg run on the request path.
"""

from jbrain.llm.errors import LlmVideoUnsupportedError

# Elements whose children are walked; every other element is skipped whole.
_SEGMENT = 0x18538067
_CLUSTER = 0x1F43B675
_BLOCK_GROUP = 0xA0
_SIMPLE_BLOCK = 0xA3
_BLOCK = 0xA1
_PARENTS = frozenset({_SEGMENT, _CLUSTER, _BLOCK_GROUP})
_JPEG_START = b"\xff\xd8"
# What one of Gufo's video parts holds (its `MAX_VIDEO_FRAMES`); no clip we cut comes near.
MAX_FRAMES = 256


def _bad(why: str) -> LlmVideoUnsupportedError:
    return LlmVideoUnsupportedError(f"local: clip is not Motion-JPEG Matroska ({why})")


def _vint_length(first: int) -> int:
    # The count of leading zero bits, plus one, is the field's width in bytes.
    length = 9 - first.bit_length()
    if length > 8:
        raise _bad("bad element header")
    return length


def _element_id(data: bytes, at: int) -> tuple[int, int]:
    """An element id (its length marker kept, as ids are written) and the offset after it."""
    if at >= len(data):
        raise _bad("truncated")
    length = _vint_length(data[at])
    if length > 4 or at + length > len(data):
        raise _bad("bad element id")
    return int.from_bytes(data[at : at + length], "big"), at + length


def _element_size(data: bytes, at: int) -> tuple[int | None, int]:
    """An element's size, None for the all-ones "unknown" a live muxer writes, and the offset
    after it."""
    if at >= len(data):
        raise _bad("truncated")
    length = _vint_length(data[at])
    if at + length > len(data):
        raise _bad("truncated")
    raw = int.from_bytes(data[at : at + length], "big")
    value = raw & ((1 << (7 * length)) - 1)
    return (None if value == (1 << (7 * length)) - 1 else value), at + length


def _walk(data: bytes, at: int, end: int, frames: list[bytes]) -> None:
    while at < end:
        ident, at = _element_id(data, at)
        size, at = _element_size(data, at)
        # An unknown size runs to its parent's end: ffmpeg writes one only when it cannot
        # seek back, and then only on the segment and its clusters.
        stop = end if size is None else at + size
        if stop > end:
            raise _bad("truncated")
        if ident in _PARENTS:
            _walk(data, at, stop, frames)
        elif ident in (_SIMPLE_BLOCK, _BLOCK):
            # Track number, a 16-bit timecode and a flags byte precede the frame.
            _, body = _element_size(data, at)
            body += 3
            if body >= stop:
                raise _bad("empty block")
            if data[body - 1] & 0x06:
                raise _bad("laced block")
            frame = data[body:stop]
            if not frame.startswith(_JPEG_START):
                raise _bad("a frame is not a JPEG")
            if len(frames) == MAX_FRAMES:
                raise _bad("too many frames")
            frames.append(frame)
        at = stop


def jpeg_frames(clip: bytes) -> list[bytes]:
    """Each frame of `clip` as the JPEG it holds. Raises `LlmVideoUnsupportedError` for
    anything but Matroska whose blocks are whole JPEGs, or a clip with no frame."""
    frames: list[bytes] = []
    try:
        _walk(clip, 0, len(clip), frames)
    except RecursionError as exc:
        raise _bad("nested too deep") from exc
    if not frames:
        raise _bad("no frames")
    return frames
