"""The prefill fraction, against slot bodies captured verbatim from the live box.

The bodies in `_BUSY` / `_SETTLED` are real — read off llama-server on 2026-08-20 while a
12,286-token prompt was being eaten by gpt-oss-120b. `_TOOL_ROUND` is the same, read on
2026-08-29 while a prompt whose prefix was already cached had its new tail eaten. That is the
point of them: this module exists because three previous attempts at a progress figure were
written against a GUESSED shape and shipped dead, so its tests are written against the shape
the box actually sends.
"""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest

from jbrain.llm import prefill

# Captured mid-prefill. Note `n_prompt_tokens` (6290) is NOT the total: the turn's real total
# was 12,286, and this field reads `processed + batch + cache` while the slot is busy.
_BUSY: dict[str, object] = {
    "id": 0,
    "n_ctx": 131072,
    "speculative": False,
    "is_processing": True,
    "id_task": 215,
    "n_prompt_tokens": 6290,
    "n_prompt_tokens_processed": 4096,
    "n_prompt_tokens_cache": 146,
    "next_token": [
        {"has_next_token": False, "has_new_line": False, "n_remain": 40, "n_decoded": 0}
    ],
}

# The same slot once the turn finished: processed back to zero, and `n_prompt_tokens` now
# holding the true total.
_SETTLED: dict[str, object] = {
    "id": 0,
    "is_processing": False,
    "id_task": 215,
    "n_prompt_tokens": 12286,
    "n_prompt_tokens_processed": 0,
    "n_prompt_tokens_cache": 0,
    "next_token": [
        {"has_next_token": False, "has_new_line": False, "n_remain": 40, "n_decoded": 0}
    ],
}


@pytest.fixture(autouse=True)
def _fresh_ratios(monkeypatch: pytest.MonkeyPatch) -> None:
    # The measured ratios are process-wide, and any router test that calls a model named "m"
    # calibrates it; these tests read the default ratio, so each starts from none.
    monkeypatch.setattr(prefill, "_ratio", {})


# A tool round, captured on 2026-08-29: the same prompt as a previous turn plus a new tail,
# so the KV cache carried 18,054 of its 22,561 tokens and the box had only 4,507 left to eat.
# This is the ordinary shape of every round of an agent's tool loop, not an edge case.
_TOOL_ROUND: dict[str, object] = {
    "id": 0,
    "is_processing": True,
    "id_task": 631,
    "n_prompt_tokens": 22150,
    "n_prompt_tokens_processed": 2048,
    "n_prompt_tokens_cache": 18054,
    "next_token": [{"has_next_token": False, "n_remain": 8, "n_decoded": 0}],
}


def test_the_fraction_comes_off_the_processed_counter() -> None:
    # 4096 of an estimated 12286, less the 146 tokens the cache already held — the numerator
    # is the only exact number in the body, and it counts only what was actually evaluated.
    assert prefill._fraction([_BUSY], 12286) == pytest.approx(4096 / (12286 - 146))


def test_a_cached_prefix_comes_out_of_the_denominator() -> None:
    # The bug the owner reported: after a `web_fetch` the line read "Reading your prompt… 11%",
    # climbed to 22%, and vanished. The box was not 22% through anything — it had eaten 2048 of
    # the 4507 tokens it actually had to eat, and the other 18,054 were already in the cache.
    assert prefill._fraction([_TOOL_ROUND], 22561) == pytest.approx(2048 / 4507)


def test_the_engine_corrects_an_estimate_that_reads_short() -> None:
    # `n_prompt_tokens` is a floor on the true total (it is clamped at it), so it can only
    # correct our chars-per-token guess upward. Here the guess says 19k against a real 22,150
    # in the body: dividing by the guess minus the cache would claim 2048/950 — past arrival,
    # on a turn barely a batch in.
    assert prefill._fraction([_TOOL_ROUND], 19_000) == pytest.approx(2048 / (22150 - 18054))


def test_a_prompt_the_cache_covers_entirely_draws_nothing() -> None:
    # Nothing left to divide by. A repeat prompt is served from the cache and answers before
    # the first sample is even due, so this is a guard against a degenerate reading, not a
    # wait anyone is watching.
    covered = {**_TOOL_ROUND, "n_prompt_tokens_cache": 22561, "n_prompt_tokens": 22561}
    assert prefill._fraction([covered], 22561) is None


def test_a_settled_slot_reports_nothing() -> None:
    # `is_processing` false is the whole guard: without it the settled body above reads as
    # 0% and the bar would snap back to empty the instant the answer arrived.
    assert prefill._fraction([_SETTLED], 12286) is None


def test_a_generating_slot_reports_nothing() -> None:
    # Prefill is over the moment tokens start coming. The slot stays `is_processing`, so
    # `n_decoded` is what separates "still eating the prompt" from "answering".
    generating = {**_BUSY, "next_token": [{"n_decoded": 3, "n_remain": 37}]}
    assert prefill._fraction([generating], 12286) is None


def test_an_unrecognised_body_reports_nothing_rather_than_guessing() -> None:
    # A llama.cpp rebuild that renames the counter must go quiet, not invent a number. This
    # box floats on a digest off master, so the rename is a when, not an if.
    assert prefill._fraction([{"is_processing": True, "prompt_progress": 0.5}], 12286) is None


def test_a_short_estimate_is_caught_by_the_engines_own_floor() -> None:
    # A prompt that tokenizes denser than predicted used to read as arrived — 4096 over an
    # estimate of 1000, clamped to 100% while the box kept eating. The body's own
    # `n_prompt_tokens` is a floor on the total, so the bar keeps a real denominator here
    # (4096 of the 6144 the engine admits to) instead of sitting full.
    assert prefill._fraction([_BUSY], 1000) == pytest.approx(4096 / (6290 - 146))


def test_the_fraction_is_clamped_to_arrival() -> None:
    # With no floor to fall back on — a build that drops the field — a short estimate reads
    # as arrival rather than as 400%. An estimate that runs ahead is the honest failure here:
    # the bar reaches full and the answer follows.
    no_window = {k: v for k, v in _BUSY.items() if k != "n_prompt_tokens"}
    assert prefill._fraction([no_window], 1000) == 1.0


def test_no_estimate_means_no_bar() -> None:
    assert prefill._fraction([_BUSY], 0) is None


def test_calibration_moves_the_estimate_toward_the_measured_ratio() -> None:
    model = "test-calibration-model"
    before = prefill.estimate_tokens(model, 10_000)
    # A turn whose 10k characters really were 5k tokens: 2.0 chars/token, far denser than the
    # 3.7 default, so the next estimate for the same characters must come out higher.
    prefill.calibrate(model, 10_000, 5_000)
    after = prefill.estimate_tokens(model, 10_000)
    assert after > before
    # Damped, not snapped: one turn moves the ratio partway, so a single odd prompt (a wall
    # of JSON, a tool transcript) cannot take the estimate hostage.
    assert after < 5_000


def test_calibration_ignores_a_turn_that_reported_no_usage() -> None:
    # Local servers may omit usage; dividing by that zero would poison the ratio for the
    # life of the process.
    model = "test-zero-usage-model"
    before = prefill.estimate_tokens(model, 1_000)
    prefill.calibrate(model, 1_000, 0)
    assert prefill.estimate_tokens(model, 1_000) == before


async def test_a_turn_that_answers_quickly_is_never_read() -> None:
    # The cache-hit case, measured on the box: an identical repeat prompt returns instantly.
    # Reading `/slots` for it would cost a round trip to describe a wait that did not happen.
    reads: list[str] = []

    async def slots(model: str) -> list[dict[str, object]]:
        reads.append(model)
        return [_BUSY]

    async with prefill.watch(
        slots, "m", prompt_chars=40_000, on_progress=_collect([]), first_delay=5.0
    ) as answered:
        answered()
    assert reads == []


async def test_a_slow_turn_publishes_the_fraction_until_it_answers() -> None:
    published: list[float] = []

    async def slots(_model: str) -> list[dict[str, object]]:
        return [_BUSY]

    async with prefill.watch(
        slots,
        "m",
        prompt_chars=int(12286 * 3.7),  # ≈ the real token count at the default ratio
        on_progress=_collect(published),
        first_delay=0.01,
    ) as answered:
        await asyncio.sleep(0.05)
        answered()
    assert published, "a turn silent past the first delay must publish something"
    assert all(0.0 <= value <= 1.0 for value in published)
    assert published[0] == pytest.approx(4096 / 12286, rel=0.02)


async def test_a_read_that_fails_stops_watching_rather_than_failing_the_turn() -> None:
    async def boom(_model: str) -> list[dict[str, object]]:
        raise RuntimeError("gateway down")

    published: list[float] = []
    async with prefill.watch(
        boom, "m", prompt_chars=1_000, on_progress=_collect(published), first_delay=0.01
    ) as answered:
        await asyncio.sleep(0.05)
        answered()
    assert published == []


async def test_no_reader_starts_no_task() -> None:
    # A cloud route, or local hosting off. `watch` must be free there, not merely harmless.
    published: list[float] = []
    async with prefill.watch(
        None, "m", prompt_chars=1_000, on_progress=_collect(published)
    ) as answered:
        answered()
    assert published == []


def test_a_pinned_turn_reads_its_own_slot_not_the_first_busy_one() -> None:
    # On a pooled model a background job can be busy in slot 0 while this turn prefills in 3.
    other = {**_BUSY, "id": 0, "n_prompt_tokens_processed": 8000}
    mine = {**_BUSY, "id": 3}
    expected = 4096 / (12286 - 146)
    assert prefill._fraction([other, mine], 12286, slot_id=3) == pytest.approx(expected)
    assert prefill._fraction([other], 12286, slot_id=3) is None


def test_prefill_rate_times_the_first_read_from_the_request() -> None:
    # The counter is 0 when the request goes out, so one read with progress is already a
    # rate. An image turn (owner, 2026-12-15) is often done within a batch of the first read,
    # and the old two-moves rule drew nothing for it.
    rate = prefill.PrefillRate(started=0.0)
    assert rate.observe(0, 3.0) is None  # nothing eaten yet: no speed, not zero
    assert rate.observe(2048, 4.0) == pytest.approx(2048 / 4.0)
    # Between boundaries the last rate holds rather than sawing down to zero.
    assert rate.observe(2048, 5.0) == pytest.approx(2048 / 4.0)
    assert rate.observe(4096, 6.0) == pytest.approx(4096 / 6.0)


def test_prefill_rate_follows_a_slowdown_rather_than_averaging_it_away() -> None:
    rate = prefill.PrefillRate(started=0.0)
    at = 0.0
    latest = None
    for batch in range(1, 20):
        at += 1.0 if batch < 10 else 4.0  # the second half runs at a quarter of the speed
        latest = rate.observe(batch * 2048, at)
    assert latest == pytest.approx(2048 / 4.0)


def test_prefill_rate_restarts_with_a_restarted_counter() -> None:
    # A load's warm-up hands over to `warm_keeper`, and llama-server's counter starts again
    # at a moment we did not see — so the new prefill is timed between its own moves.
    rate = prefill.PrefillRate(started=0.0)
    for tokens, at in ((2048, 1.0), (4096, 2.0)):
        rate.observe(tokens, at)
    assert rate.rate == pytest.approx(2048.0)
    assert rate.observe(1024, 3.0) is None
    assert rate.observe(3072, 4.0) == pytest.approx(2048.0)


async def test_a_slow_turn_publishes_its_speed_once_the_counter_has_moved() -> None:
    reads = iter([2048, 4096, 6144, 8192, 10240, 12286])
    published: list[tuple[float, float | None]] = []

    async def slots(_model: str) -> list[dict[str, object]]:
        return [{**_BUSY, "n_prompt_tokens_processed": next(reads, 12286)}]

    async def sink(fraction: float, rate: float | None) -> None:
        published.append((fraction, rate))

    with patch.object(prefill, "_POLL_S", 0.01):
        async with prefill.watch(
            slots, "m", prompt_chars=int(12286 * 3.7), on_progress=sink, first_delay=0.01
        ) as answered:
            await asyncio.sleep(0.1)
            answered()
    # The very first publish already carries a speed: timed from the request.
    assert published[0][1] is not None
    assert all(rate is not None and rate > 0 for _, rate in published)


def test_processed_reads_the_prefilling_slot_only() -> None:
    answering = {**_BUSY, "next_token": [{"n_decoded": 3}]}
    assert prefill._processed([_BUSY], None) == 4096
    assert prefill._processed([answering], None) is None
    assert prefill._processed([{**_BUSY, "n_prompt_tokens_processed": "x"}], None) is None


def _collect(sink: list[float]):  # noqa: ANN202 - a two-line test helper
    async def publish(value: float, _rate: float | None) -> None:
        sink.append(value)

    return publish


def _writing(
    slot_id: int, processed: int, cache: int, decoded: int, window: int = 0
) -> dict[str, object]:
    return {
        "id": slot_id,
        "is_processing": True,
        "n_prompt_tokens_processed": processed,
        "n_prompt_tokens": window,
        "n_prompt_tokens_cache": cache,
        "next_token": [{"n_decoded": decoded}],
    }


def test_the_prompt_size_is_read_off_the_slot_that_began_answering() -> None:
    # A running call's page read "Prompt in —" until its usage came with the last chunk
    # (owner, 2026-12-17). Past prefill the fresh tokens plus the reused prefix are the
    # prompt; the window can run a batch past it.
    assert prefill.prompt_size([_writing(0, 18_000, 12_000, 3, window=32_048)], None) == (
        30_000,
        12_000,
    )
    # A body without the processed count falls back on the window.
    slot = _writing(0, 0, 500, 3, window=9_000)
    assert prefill.prompt_size([slot], None) == (9_000, 500)


def test_two_busy_slots_need_a_pin_to_say_which_is_this_call() -> None:
    prefilling = {"id": 2, "is_processing": True, "next_token": []}
    slots = [_writing(0, 30_000, 0, 3), _writing(1, 1_000, 8_000, 400)]
    assert prefill.prompt_size(slots, None) is None
    # Another call still reading makes an unpinned read just as unsure.
    assert prefill.prompt_size([_writing(0, 30_000, 0, 3), prefilling], None) is None
    assert prefill.prompt_size([*slots, prefilling], 1) == (9_000, 8_000)


def test_a_slot_with_no_prompt_count_or_not_answering_says_nothing() -> None:
    assert prefill.prompt_size([_writing(0, 0, 0, 3)], None) is None
    assert prefill.prompt_size([_writing(0, 100, 0, 0)], None) is None
