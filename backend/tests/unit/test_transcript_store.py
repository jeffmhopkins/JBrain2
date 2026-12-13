"""The carried-image cap (transcript_store.trim_carried / carry_image_cap): which earlier
images a vision-capable follow-up re-sees. The DB-backed recent_image_turns is covered against
real Postgres in tests/integration/test_turn_attachments_rls.py."""

from datetime import UTC, datetime, timedelta

from jbrain.agent.attachments import AttachmentInfo
from jbrain.agent.inline_video import INLINE_VIDEO_BUDGET_TOKENS, carry_video_budget
from jbrain.agent.transcript_store import (
    carry_image_cap,
    chunked_cut,
    trim_carried,
    turn_elapsed_ms,
)

_NOW = datetime(2026, 8, 15, 12, 0, tzinfo=UTC)


def _turn(n: int, images: int = 1) -> tuple[str, list[AttachmentInfo]]:
    infos = [
        AttachmentInfo(
            id=f"a{n}.{i}",
            filename=f"p{n}.{i}.jpg",
            media_type="image/jpeg",
            size_bytes=1,
            sha256="0" * 64,
            domain_code="general",
        )
        for i in range(images)
    ]
    return f"turn {n}", infos


def test_under_the_cap_every_image_stays() -> None:
    turns = [_turn(n) for n in range(10)]
    assert [c for c, _ in trim_carried(turns, 16)] == [c for c, _ in turns]


def test_a_growing_chat_only_appends_between_chunked_cuts() -> None:
    # The owner's 2026-12-13 chat: a photo per turn. Every render must keep the previous
    # render's carried images as a prefix (so the KV cache holds), except at a cut, and cuts
    # must be rare: 40 turns over a 16 cap in chunks of 4 is six cuts, not 24.
    renders = [[c for c, _ in trim_carried([_turn(n) for n in range(k)], 16)] for k in range(41)]
    cuts = 0
    for before, after in zip(renders, renders[1:], strict=False):
        if after[: len(before)] != before:
            cuts += 1
            assert after[0] != before[0]  # a cut only ever takes the oldest end
    assert cuts == 6
    assert all(len(r) <= 16 for r in renders)


def test_a_cut_drops_whole_turns_from_the_oldest_end() -> None:
    turns = [_turn(0, 3), _turn(1, 3), _turn(2, 3)]
    kept = trim_carried(turns, 7)  # 9 over 7: a chunk of 1 needs 2 dropped, turn 0 gives 3
    assert [c for c, _ in kept] == ["turn 1", "turn 2"]


def test_the_cap_follows_the_context_window() -> None:
    assert carry_image_cap(1_048_576) == 64  # a quarter of 1M at 4096 tokens an image
    assert carry_image_cap(131_072) == 8
    assert carry_image_cap(8_192) == 4  # never below a handful
    assert carry_image_cap(None) == 20


def test_clip_tokens_cut_in_chunks_from_the_oldest_end() -> None:
    # Full-length 60k clips against a 1M window's 256k budget, in halves as the chat path cuts
    # them: everything fits, and the cut moves on at most every other new clip.
    budget = carry_video_budget(1_048_576)
    cuts = [chunked_cut([60_000] * k, budget, chunks=2) for k in range(31)]
    assert all(60_000 * (k - c) <= budget for k, c in enumerate(cuts))
    moves = sum(1 for a, b in zip(cuts, cuts[1:], strict=False) if a != b)
    assert moves <= len(cuts) // 2
    assert cuts == sorted(cuts)


def test_the_video_budget_follows_the_context_window() -> None:
    assert carry_video_budget(1_048_576) == 262_144
    assert carry_video_budget(131_072) == INLINE_VIDEO_BUDGET_TOKENS  # never under one clip
    assert carry_video_budget(None) == INLINE_VIDEO_BUDGET_TOKENS


def test_no_images_carries_nothing() -> None:
    assert trim_carried([], 16) == []


def test_turn_elapsed_ms_is_run_start_to_recorded_at() -> None:
    assert turn_elapsed_ms(_NOW + timedelta(minutes=1, seconds=52), _NOW) == 112_000
    assert turn_elapsed_ms(_NOW + timedelta(milliseconds=1500), _NOW) == 1500


def test_turn_elapsed_ms_is_none_without_a_run_or_for_a_nonsense_span() -> None:
    assert turn_elapsed_ms(_NOW, None) is None
    assert turn_elapsed_ms(None, _NOW) is None
    # Negative (skew) and absurd (> 6h, a mismatched run row) read as no figure at all.
    assert turn_elapsed_ms(_NOW - timedelta(seconds=1), _NOW) is None
    assert turn_elapsed_ms(_NOW + timedelta(hours=6, seconds=1), _NOW) is None
    assert turn_elapsed_ms(_NOW + timedelta(hours=6), _NOW) == 6 * 3600 * 1000
