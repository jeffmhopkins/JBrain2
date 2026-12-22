"""The "[helpers this turn …]" line: jerv is told how helpers run, never which engine is loaded."""

import pytest

from jbrain.agent.spawn import helpers_block, streams_together
from jbrain.agent.tree import MAX_PARALLEL
from jbrain.llm import engine


class _Router:
    def __init__(self, provider: str, active: str) -> None:
        self.provider, self.active = provider, active

    async def effective_spec(self, _task: str) -> tuple[str, str]:
        return self.provider, "m"

    async def active_engine(self) -> str:
        return self.active


@pytest.mark.parametrize(
    ("provider", "active", "beside"),
    [
        ("local", engine.GUFO, True),
        # A retired engine's name never decodes together, should one reach the router.
        ("local", "standard", False),
        ("anthropic", "standard", True),
    ],
)
async def test_helpers_run_beside_jerv_only_where_streams_decode_together(
    provider: str, active: str, beside: bool
) -> None:
    assert await streams_together(_Router(provider, active)) is beside  # type: ignore[arg-type]


def test_the_line_is_framed_as_data_and_states_the_consequence() -> None:
    beside, serial = helpers_block(True), helpers_block(False)
    for line in (beside, serial):
        assert line.startswith("[helpers this turn")
        assert "DATA" in line.splitlines()[0]
        # An engine name would go stale the day the batching set changes.
        assert not any(label.lower() in line.lower() for label in engine.LABEL.values())
    assert f"up to {MAX_PARALLEL} at once" in beside
    assert "ONE AT A TIME" in serial
    assert "does not return until" in serial
