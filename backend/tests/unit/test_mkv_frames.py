"""The MJPEG-in-Matroska reader that turns a native clip into Gufo's frames."""

import shutil
import subprocess
from pathlib import Path

import pytest

from jbrain.llm.errors import LlmVideoUnsupportedError
from jbrain.llm.mkv_frames import jpeg_frames

JPEG = b"\xff\xd8\xff\xe0frame"


def _element(ident: bytes, body: bytes) -> bytes:
    assert len(body) < 127
    return ident + bytes([0x80 | len(body)]) + body


def _block(frame: bytes, flags: int = 0x80) -> bytes:
    # Track 1, timecode 0, flags, then the frame.
    return _element(b"\xa3", b"\x81\x00\x00" + bytes([flags]) + frame)


def _clip(*clusters: bytes) -> bytes:
    header = _element(b"\x1a\x45\xdf\xa3", b"\x42\x82\x84webm")
    return header + _element(b"\x18\x53\x80\x67", b"".join(clusters))


def _cluster(*blocks: bytes) -> bytes:
    return _element(b"\x1f\x43\xb6\x75", b"".join(blocks))


def test_reads_each_block_as_its_frame_in_order() -> None:
    clip = _clip(_cluster(_block(JPEG + b"1"), _block(JPEG + b"2")), _cluster(_block(JPEG + b"3")))
    assert jpeg_frames(clip) == [JPEG + b"1", JPEG + b"2", JPEG + b"3"]


def test_reads_a_block_inside_a_block_group() -> None:
    group = _element(b"\xa0", _element(b"\xa1", b"\x81\x00\x00\x00" + JPEG))
    assert jpeg_frames(_clip(_cluster(group))) == [JPEG]


def test_an_unknown_size_runs_to_the_end_of_its_parent() -> None:
    # What ffmpeg writes to a pipe: the segment and each cluster without a size.
    cluster = b"\x1f\x43\xb6\x75\xff" + _block(JPEG + b"1")
    clip = b"\x18\x53\x80\x67\x01\xff\xff\xff\xff\xff\xff\xff" + cluster + cluster
    assert jpeg_frames(clip) == [JPEG + b"1", JPEG + b"1"]


def test_refuses_more_frames_than_one_video_part_holds() -> None:
    from jbrain.llm import mkv_frames

    full = [_cluster(_block(JPEG)) for _ in range(mkv_frames.MAX_FRAMES)]
    segment = b"\x18\x53\x80\x67\x01\xff\xff\xff\xff\xff\xff\xff"
    assert len(jpeg_frames(segment + b"".join(full))) == mkv_frames.MAX_FRAMES
    with pytest.raises(LlmVideoUnsupportedError, match="too many frames"):
        jpeg_frames(segment + b"".join([*full, _cluster(_block(JPEG))]))


@pytest.mark.parametrize(
    "clip",
    [
        b"",
        b"not a clip at all",
        _clip(_cluster()),
        _clip(_cluster(_block(b"\x00\x00\x00\x01h264"))),
        _clip(_cluster(_block(JPEG, flags=0x02))),
        _clip(_cluster(_block(JPEG)))[:-3],
        # A size that runs past the file.
        b"\x18\x53\x80\x67\x90" + _block(JPEG),
    ],
    ids=["empty", "junk", "no-frames", "not-jpeg", "laced", "truncated", "overrun"],
)
def test_refuses_anything_but_whole_jpeg_blocks(clip: bytes) -> None:
    with pytest.raises(LlmVideoUnsupportedError, match="not Motion-JPEG Matroska"):
        jpeg_frames(clip)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
@pytest.mark.parametrize("piped", [False, True])
def test_matches_ffmpegs_own_split_of_a_real_clip(tmp_path: Path, piped: bool) -> None:
    make = ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=5:s=160x120:r=1"]
    encode = ["-c:v", "mjpeg", "-q:v", "4", "-f", "matroska"]
    clip = tmp_path / "clip.mkv"
    if piped:
        clip.write_bytes(
            subprocess.run([*make, *encode, "-"], check=True, capture_output=True).stdout
        )
    else:
        subprocess.run([*make, *encode, str(clip)], check=True)
    split = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(clip), "-c", "copy"]
    subprocess.run([*split, "-f", "image2", str(tmp_path / "f_%02d.jpg")], check=True)
    expected = [p.read_bytes() for p in sorted(tmp_path.glob("f_*.jpg"))]
    assert len(expected) == 5
    assert jpeg_frames(clip.read_bytes()) == expected
