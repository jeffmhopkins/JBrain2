"""The worker's startup reconcile retries while Postgres or the gateway is still coming up
(after a hard power cut on 2026-12-14, one try met "the database system is starting up",
was swallowed, and the crashed model's RESIDENT row kept the LLM from reloading)."""

from jbrain.worker import RECONCILE_SLOW_INTERVAL_S, reconcile_at_start


class _Gateway:
    def __init__(self, answers: list[dict[str, str] | None]) -> None:
        self.answers = answers

    async def running_states(self) -> dict[str, str] | None:
        return self.answers.pop(0)


class _Ledger:
    def __init__(self, fail_times: int = 0, phantoms: list[str] | None = None) -> None:
        self.fail_times = fail_times
        self.phantoms = phantoms or []
        self.seen: list[set[str]] = []

    async def reconcile(self, resident: set[str]) -> tuple[list[str], list[str]]:
        if self.fail_times:
            self.fail_times -= 1
            raise OSError("the database system is starting up")
        self.seen.append(resident)
        return self.phantoms, []


async def _no_sleep(_: float) -> None:
    return None


async def test_a_database_still_starting_is_waited_for() -> None:
    ledger = _Ledger(fail_times=2, phantoms=["phantom-1"])
    gateway = _Gateway([{}, {}, {}, {}, {"qwen": "ready"}, {"qwen": "ready"}])
    await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [{"qwen"}]


async def test_an_unanswered_gateway_is_never_read_as_an_empty_box() -> None:
    """`running()` reads a failed call as "nothing loaded"; reconciling on that would drop
    every live model's charge. A None is retried instead."""
    ledger = _Ledger()
    gateway = _Gateway([None, None, {}, {}])
    await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [set()]


async def test_an_engine_kept_away_by_a_long_download_is_still_waited_for() -> None:
    """An update's 13-minute model download outlasted the five minutes this used to try for
    (2026-12-28), and the engine that came back was refused by its own row from before."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    ledger = _Ledger(phantoms=["before-the-update"])
    away: list[dict[str, str] | None] = [None] * 200
    await reconcile_at_start(_Gateway([*away, {}, {}]), ledger, sleep=sleep)
    assert ledger.seen == [set()]
    assert sum(waits) > 30 * 60 and max(waits) == RECONCILE_SLOW_INTERVAL_S


async def test_a_load_that_lands_mid_read_is_not_swept() -> None:
    """The api can move a row to RESIDENT between the gateway read and the ledger's; the
    second read's model counts, and a failed second read keeps the first."""
    ledger = _Ledger()
    gateway = _Gateway([{}, {"qwen": "starting"}])
    await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [{"qwen"}]
    ledger = _Ledger()
    gateway = _Gateway([{"std": "ready"}, None])
    await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [{"std"}]
