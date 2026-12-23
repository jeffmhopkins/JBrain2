"""Token accounting: the fire-and-forget recorder contract and price math."""

from datetime import date

from jbrain.llm import FakeLlmClient, LlmRouter, LlmUsage
from jbrain.usage import UsageRow, cost_usd, summarize_usage

PRICES = {"local:test-model": {"input_per_m": 1.25, "output_per_m": 2.50}}

TODAY = date(2026, 6, 10)


class RecordingRecorder:
    def __init__(self) -> None:
        self.records: list[dict[str, object]] = []

    async def record(self, *, task: str, provider: str, model: str, usage: LlmUsage) -> None:
        self.records.append({"task": task, "provider": provider, "model": model, "usage": usage})


class ExplodingRecorder:
    async def record(self, *, task: str, provider: str, model: str, usage: LlmUsage) -> None:
        raise RuntimeError("database is on fire")


def router(fake: FakeLlmClient, recorder: object) -> LlmRouter:
    return LlmRouter({"local": fake}, {"note.extract": ("local", "test-model")}, recorder=recorder)  # type: ignore[arg-type]


async def test_recorder_receives_task_provider_model_usage() -> None:
    recorder = RecordingRecorder()
    await router(FakeLlmClient(["ok"]), recorder).complete(
        "note.extract", system="s", user_text="u"
    )
    assert recorder.records == [
        {
            "task": "note.extract",
            "provider": "local",
            "model": "test-model",
            "usage": LlmUsage(1, 1),
        }
    ]


async def test_raising_recorder_never_fails_the_call() -> None:
    result = await router(FakeLlmClient(["fine"]), ExplodingRecorder()).complete(
        "note.extract", system="s", user_text="u"
    )
    assert result.text == "fine"


async def test_reask_tokens_are_recorded_too() -> None:
    recorder = RecordingRecorder()
    fake = FakeLlmClient(["not json", '{"ok": true}'])
    await router(fake, recorder).complete(
        "note.extract", system="s", user_text="u", json_schema={"type": "object"}
    )
    assert len(recorder.records) == 2  # the ledger tracks what was billed


async def test_no_recorder_is_fine() -> None:
    result = await LlmRouter(
        {"local": FakeLlmClient(["ok"])}, {"note.extract": ("local", "test-model")}
    ).complete("note.extract", system="s", user_text="u")
    assert result.text == "ok"


def test_spec_exposes_task_routing() -> None:
    r = LlmRouter({}, {"note.extract": ("local", "test-model")})
    assert r.spec("note.extract") == ("local", "test-model")


# --- price math --------------------------------------------------------------


def test_cost_usd_known_model() -> None:
    # 1M in + 1M out at test-model rates = $3.75
    assert cost_usd("local", "test-model", 1_000_000, 1_000_000, PRICES) == 3.75


def test_cost_usd_unknown_model_is_none_never_guessed() -> None:
    assert cost_usd("anthropic", "claude-sonnet-4-6", 1_000_000, 0, PRICES) is None
    assert cost_usd("local", "test-model", 1, 1, {"local:test-model": {"input_per_m": 1.0}}) is None


def row(
    day: date = TODAY,
    task: str = "note.extract",
    provider: str = "local",
    model: str = "test-model",
    inp: int = 1000,
    out: int = 500,
    cached: int = 0,
) -> UsageRow:
    return UsageRow(
        day=day,
        task=task,
        provider=provider,
        model=model,
        input_tokens=inp,
        output_tokens=out,
        cached_tokens=cached,
    )


def test_summary_buckets_today_month_by_task_days() -> None:
    rows = [
        row(inp=4_000_000, out=2_000_000),
        row(day=date(2026, 6, 3), task="entity.disambiguate", inp=1_000_000, out=0),
        row(day=date(2026, 5, 20), inp=999, out=999),  # last month, within 30d
    ]
    summary = summarize_usage(rows, [], PRICES, TODAY)

    assert summary["today"] == {
        "input_tokens": 4_000_000,
        "output_tokens": 2_000_000,
        "cached_tokens": 0,
        "cost_usd": 10.0,
    }
    assert summary["month"]["input_tokens"] == 5_000_000
    assert summary["month"]["cost_usd"] == 11.25

    assert [t["task"] for t in summary["by_task"]] == ["note.extract", "entity.disambiguate"]
    assert summary["by_task"][1]["cost_usd"] == 1.25

    assert [d["date"] for d in summary["days"]] == ["2026-05-20", "2026-06-03", "2026-06-10"]


def test_all_time_bucket_sums_full_ledger_beyond_the_window() -> None:
    # The windowed `rows` are just today; the all-time rows carry the lifetime
    # total, which spans years the window never fetches. all_time must be the sum
    # of ITS rows, wholly independent of today/month.
    rows = [row(inp=1_000, out=500)]
    all_time_rows = [
        row(day=date(2024, 1, 1), inp=10_000_000, out=4_000_000),
        row(day=date(2025, 6, 1), model="mystery-model", inp=2_000_000, out=0),
    ]
    summary = summarize_usage(rows, all_time_rows, PRICES, TODAY)
    assert summary["all_time"]["input_tokens"] == 12_000_000
    assert summary["all_time"]["output_tokens"] == 4_000_000
    # Only the priceable model contributes to cost; the unpriceable one still
    # counts tokens above. 10M in + 4M out at test-model = $12.50 + $10.00.
    assert summary["all_time"]["cost_usd"] == 22.5
    # The lifetime total does not leak into today/month.
    assert summary["today"]["input_tokens"] == 1_000
    assert summary["month"]["input_tokens"] == 1_000


def test_unknown_models_count_tokens_but_not_cost() -> None:
    rows = [
        row(inp=1_000_000, out=0),
        row(model="mystery-model", inp=2_000_000, out=0),
    ]
    today = summarize_usage(rows, [], PRICES, TODAY)["today"]
    assert today["input_tokens"] == 3_000_000  # tokens are the ground truth
    assert today["cost_usd"] == 1.25  # only the priceable model contributes


def test_cost_null_when_nothing_priceable() -> None:
    rows = [row(model="mystery-model")]
    assert summarize_usage(rows, [], PRICES, TODAY)["today"]["cost_usd"] is None


def test_empty_usage_is_zeros_with_null_cost() -> None:
    summary = summarize_usage([], [], PRICES, TODAY)
    empty = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "cost_usd": None}
    assert summary["today"] == empty
    assert summary["all_time"] == empty
    assert summary["days"] == [] and summary["by_task"] == []


def test_days_window_excludes_older_than_thirty_days() -> None:
    rows = [row(day=date(2026, 5, 1)), row(day=date(2026, 5, 12))]
    summary = summarize_usage(rows, [], PRICES, TODAY)
    assert [d["date"] for d in summary["days"]] == ["2026-05-12"]


def test_cached_tokens_are_summed_per_bucket_and_never_priced() -> None:
    # Cached is a share of input, so it sums beside it and leaves the cost where input put it.
    rows = [
        row(inp=1_000_000, out=0, cached=800_000),
        row(task="agent.turn", inp=2_000_000, out=0, cached=1_500_000),
        row(day=date(2026, 6, 1), inp=1_000, out=0, cached=1_000),
    ]
    all_time_rows = [row(day=date(2025, 1, 1), inp=5_000_000, out=0, cached=4_000_000)]
    summary = summarize_usage(rows, all_time_rows, PRICES, TODAY)
    assert summary["today"]["cached_tokens"] == 2_300_000
    assert summary["today"]["cost_usd"] == 3.75
    assert summary["month"]["cached_tokens"] == 2_301_000
    assert summary["all_time"]["cached_tokens"] == 4_000_000
    by_task = {t["task"]: t["cached_tokens"] for t in summary["by_task"]}
    assert by_task == {"agent.turn": 1_500_000, "note.extract": 801_000}
