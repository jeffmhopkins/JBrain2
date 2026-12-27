"""A meal photo's type is read from its bytes, never the client's claim (PR #3015 review)."""

import pytest

from jbrain.api.food import sniff_meal_photo


@pytest.mark.parametrize(
    ("head", "kind"),
    [
        (b"\xff\xd8\xff\xe1" + b"\0" * 12, "image/jpeg"),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * 8, "image/png"),
        (b"RIFF\0\0\0\0WEBPVP8 ", "image/webp"),
    ],
)
def test_a_picture_the_estimate_reads_is_known_by_its_bytes(head: bytes, kind: str) -> None:
    assert sniff_meal_photo(head) == kind


@pytest.mark.parametrize(
    "head",
    [
        # The estimate's Pillow has no HEIF plugin and the vision models take none: refused.
        b"\0\0\0\x18ftypheic\0\0\0\0",
        b"\0\0\0\x18ftypmif1\0\0\0\0",
        b"\0\0\0\x1cftypavif\0\0\0\0",
        b"GIF89a" + b"\0" * 10,
        b"<svg xmlns='http://",
        b"%PDF-1.7\n" + b"\0" * 7,
        b"\0\0\0\x18ftypisom\0\0\0\0",
        b"",
    ],
)
def test_anything_else_is_not_a_meal_photo(head: bytes) -> None:
    assert sniff_meal_photo(head) is None
