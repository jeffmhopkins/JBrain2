"""The shared chat-image helpers (agent.chat_images): the strict image sniff and the
header-only dimension read that guards against a decompression bomb. Pure — no DB."""

import io

import pytest
from PIL import Image

from jbrain.agent import chat_images
from jbrain.agent.chat_images import (
    ImageTooLarge,
    UndecodableImage,
    id_prefix,
    image_dimensions,
    sniff_image_media_type,
    stitch_side_by_side,
)


def _jpeg(w: int = 64, h: int = 48) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (10, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def test_sniff_accepts_the_web_image_formats_and_rejects_everything_else() -> None:
    assert sniff_image_media_type(b"\x89PNG\r\n\x1a\n\x00") == "image/png"
    assert sniff_image_media_type(b"\xff\xd8\xff\xe0junk") == "image/jpeg"
    assert sniff_image_media_type(b"GIF89a....") == "image/gif"
    assert sniff_image_media_type(b"RIFF\x00\x00\x00\x00WEBPVP8 ") == "image/webp"
    # A strict allowlist (reject-on-None): an HTML error page / redirect stub is NOT png.
    assert sniff_image_media_type(b"<!doctype html><title>404</title>") is None
    assert sniff_image_media_type(b"not an image at all") is None
    assert sniff_image_media_type(b"") is None


def test_image_dimensions_reads_real_size() -> None:
    assert image_dimensions(_jpeg(80, 60)) == (80, 60)


def _jpeg_with_orientation(orientation: int, w: int = 80, h: int = 60) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", (w, h), (10, 120, 200))
    exif = img.getexif()
    exif[0x0112] = orientation
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


@pytest.mark.parametrize("orientation", [5, 6, 7, 8])
def test_image_dimensions_swaps_axes_for_a_rotated_photo(orientation: int) -> None:
    # A portrait phone photo is stored landscape + an EXIF rotation.
    # `downscale_for_vision` transposes before the model sees it, so reporting the
    # raw header size here would map grounding coordinates against axes the model
    # never saw and transpose every box 90° (AGENT_CANVAS_PLAN §5.2).
    assert image_dimensions(_jpeg_with_orientation(orientation)) == (60, 80)


@pytest.mark.parametrize("orientation", [1, 2, 3, 4])
def test_image_dimensions_leaves_non_transposing_orientations_alone(orientation: int) -> None:
    # 1-4 are identity/mirror/180° — they do not exchange the axes.
    assert image_dimensions(_jpeg_with_orientation(orientation)) == (80, 60)


def test_image_dimensions_without_exif_is_unchanged() -> None:
    assert image_dimensions(_jpeg(80, 60)) == (80, 60)


def test_image_dimensions_still_bombs_on_a_rotated_oversized_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Swapping axes cannot change the area, so the cap must still fire.
    monkeypatch.setattr(chat_images, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ImageTooLarge):
        image_dimensions(_jpeg_with_orientation(6, 64, 48))


def test_image_dimensions_rejects_a_non_image() -> None:
    with pytest.raises(UndecodableImage):
        image_dimensions(b"<html>not an image</html>")


def test_image_dimensions_rejects_a_decompression_bomb(monkeypatch: pytest.MonkeyPatch) -> None:
    # The cap is enforced from the HEADER dimensions, before any full decode — so an image
    # declaring more pixels than the cap is refused without allocating it. Modeled by
    # lowering the cap under a small real image.
    monkeypatch.setattr(chat_images, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(ImageTooLarge):
        image_dimensions(_jpeg(64, 48))  # 3072 px > 100


def _png(w: int, h: int) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (30, 30, 30)).save(buf, format="PNG")
    return buf.getvalue()


def test_stitch_side_by_side_composes_widths_at_shared_height() -> None:
    # Two images at the same height stitch to (w1 + w2 + gap) × h — one PNG the owner sees.
    out = stitch_side_by_side([_png(40, 30), _png(60, 30)], gap=8)
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "PNG" and img.height == 30 and img.width == 40 + 60 + 8


def test_stitch_normalizes_mismatched_heights_and_skips_junk() -> None:
    # Different heights normalize to the shortest; an undecodable entry is skipped, not fatal.
    out = stitch_side_by_side([_png(40, 60), b"not an image", _png(40, 30)])
    with Image.open(io.BytesIO(out)) as img:
        assert img.height == 30  # normalized to the shortest real image
    with pytest.raises(UndecodableImage):
        stitch_side_by_side([b"junk", b"also junk"])  # none decode → clean error


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("833eef90", "833eef90"),
        ("833EEF90…", "833eef90"),
        (" 833eef90-8e15... ", "833eef90-8e15"),
        ("833eef90-8e15-4634-8811-843a5eef0042", "833eef90-8e15-4634-8811-843a5eef0042"),
        ("833eef9", None),
        ("latest", None),
        ("833eef90%", None),
        ("", None),
    ],
)
def test_an_id_may_be_shortened_to_its_first_group(given: str, expected: str | None) -> None:
    assert id_prefix(given) == expected


# --- a child's reach (docs/archive/BUILDER_AGENTS_PLAN.md §4.3) -------------------------------

_CHAT = "11111111-2222-4333-8444-555555555555"
_IMG = "0f0e0d0c-0b0a-4909-8807-060504030201"
_ATT = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"


def _reach_ctx(depth: int, chat: str | None, handover: set[str] | None = None):  # noqa: ANN202
    from types import SimpleNamespace

    from jbrain.agent.tree import TreeState

    tree = TreeState()
    tree.handover |= handover or set()
    link = SimpleNamespace(chat=chat) if chat is not None else None
    return SimpleNamespace(depth=depth, helper=link, tree=tree)


def test_jerv_reaches_the_whole_library_and_a_child_only_its_crews() -> None:
    import uuid

    from jbrain.agent.chat_images import CrewReach, crew_reach

    assert crew_reach(_reach_ctx(0, None)) is None  # type: ignore[arg-type]
    # A blocking fan's child has no crew link, so it reaches nothing by id.
    assert crew_reach(_reach_ctx(1, None)) == CrewReach(chat=None)  # type: ignore[arg-type]
    song = "0d0d0d0d-0000-4000-8000-00000000000d"
    video, narr = "0e0e0e0e-0000-4000-8000-00000000000e", "0f0f0f0f-0000-4000-8000-00000000000f"
    granted = {f"img:{_IMG}", f"att:{_ATT}", f"music:{song}", f"genvideo:{video}", f"narr:{narr}"}
    assert crew_reach(_reach_ctx(1, _CHAT, granted)) == CrewReach(  # type: ignore[arg-type]
        chat=uuid.UUID(_CHAT),
        images=frozenset({uuid.UUID(_IMG)}),
        attachments=frozenset({uuid.UUID(_ATT)}),
        music=frozenset({uuid.UUID(song)}),
        videos=frozenset({uuid.UUID(video)}),
        narration=frozenset({uuid.UUID(narr)}),
    )


@pytest.mark.parametrize(
    ("value", "key"),
    [
        (f"img:{_IMG}", f"img:{_IMG}"),
        (f" ATT:{_ATT.upper()} ", f"att:{_ATT}"),
        (f"img:{_IMG[:8]}", None),
        (f"MUSIC:{_IMG} ", f"music:{_IMG}"),
        # A builder takes every artifact a key names (owner 2026-12-23).
        (f"genvideo:{_IMG}", f"genvideo:{_IMG}"),
        (f"narr:{_IMG}", f"narr:{_IMG}"),
        (f"doc:{_IMG}", None),
        (_IMG, None),
        (3, None),
    ],
)
def test_a_handover_key_names_a_picture_upload_or_track_by_its_full_id(
    value: object, key: str | None
) -> None:
    from jbrain.agent.chat_images import handover_key

    assert handover_key(value) == key


class _CrewRepo:
    def __init__(self) -> None:
        self.asked: list[tuple[str, object, object]] = []

    async def get_in_crew(self, _s: object, image_id: str, *, chat: object, granted: object):  # noqa: ANN201
        self.asked.append((image_id, chat, granted))
        return None

    async def get(self, *_a: object):  # noqa: ANN202
        raise AssertionError("a child never resolves owner-wide")

    get_by_prefix = get


class _Attachments:
    def __init__(self) -> None:
        self.read_in: list[str] = []

    async def session_read_context(self, ctx: object, session_id: str) -> object:
        self.read_in.append(session_id)
        return None


@pytest.mark.asyncio
async def test_a_childs_reads_by_id_stay_in_its_crews_reach(monkeypatch) -> None:  # noqa: ANN001
    import uuid
    from contextlib import asynccontextmanager

    from jbrain.agent.chat_images import CrewReach, resolve_source

    @asynccontextmanager
    async def _no_db(*_a: object, **_k: object):  # type: ignore[no-untyped-def]
        yield None

    monkeypatch.setattr(chat_images, "scoped_session", _no_db)
    repo, attachments = _CrewRepo(), _Attachments()
    chat = uuid.UUID(_CHAT)
    reach = CrewReach(chat=chat, attachments=frozenset({uuid.UUID(_ATT)}))

    async def _resolve(image_id: str, attachment_id: str, reach: CrewReach) -> object:
        return await resolve_source(
            image_id,
            attachment_id,
            session_ctx=None,  # type: ignore[arg-type]
            agent_session_id="child-session",
            blobs=None,  # type: ignore[arg-type]
            repo=repo,  # type: ignore[arg-type]
            attachments=attachments,  # type: ignore[arg-type]
            maker=None,  # type: ignore[arg-type]
            reach=reach,
        )

    assert "yours to use" in str(await _resolve(_IMG[:8], "", reach))
    assert repo.asked == [(_IMG[:8], chat, frozenset())]
    # An upload is read in jerv's chat, and only once handed over.
    other = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    assert "yours to use" in str(await _resolve("", other, reach))
    assert attachments.read_in == []
    await _resolve("", _ATT, reach)
    assert attachments.read_in == [_CHAT]
    # A child with no crew reaches nothing, without a query.
    repo.asked.clear()
    assert "yours to use" in str(await _resolve(_IMG, "", CrewReach(chat=None)))
    assert repo.asked == []
