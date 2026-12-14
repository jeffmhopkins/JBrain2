"""The worker's startup reconcile retries while Postgres or the gateway is still coming up
(after a hard power cut on 2026-12-14, one try met "the database system is starting up",
was swallowed, and the crashed model's RESIDENT row kept the LLM from reloading)."""

from jbrain.worker import reconcile_at_start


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
    gateway = _Gateway([{}, {}, {"qwen": "ready"}])
    assert await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [{"qwen"}]


async def test_an_unanswered_gateway_is_never_read_as_an_empty_box() -> None:
    """`running()` reads a failed call as "nothing loaded"; reconciling on that would drop
    every live model's charge. A None is retried instead."""
    ledger = _Ledger()
    gateway = _Gateway([None, None, {}])
    assert await reconcile_at_start(gateway, ledger, sleep=_no_sleep)
    assert ledger.seen == [set()]


async def test_it_gives_up_without_stopping_the_worker() -> None:
    ledger = _Ledger()
    gateway = _Gateway([None, None, None])
    assert not await reconcile_at_start(gateway, ledger, attempts=3, sleep=_no_sleep)
    assert ledger.seen == []
