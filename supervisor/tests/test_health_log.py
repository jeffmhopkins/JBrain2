"""A failing healthcheck says why, in Ops → Services.

The owner has no terminal to `docker inspect` with, and a container's own log says
nothing about its probe: jcontrol sat "running · unhealthy" with an empty log and no
way to see the reason. The supervisor now passes on what the newest failed probe
printed.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from supervisor.gateway import HEALTH_LOG_CAP, _to_info


def _container(health: dict[str, Any] | None) -> Any:
    state: dict[str, Any] = {"Status": "running", "StartedAt": "2026-12-09T14:11:19Z"}
    if health is not None:
        state["Health"] = health
    config = {"Image": "jbrain2-jcontrol:local"}
    return SimpleNamespace(attrs={"State": state, "Config": config})


def _run(code: int, output: str) -> dict[str, Any]:
    return {"ExitCode": code, "Output": output}


def test_the_newest_failed_probe_is_passed_on() -> None:
    info = _to_info(
        "jcontrol",
        _container(
            {
                "Status": "unhealthy",
                "Log": [_run(0, ""), _run(1, "http://172.17.0.1:19191/healthz: no\n")],
            }
        ),
    )
    assert info.health == "unhealthy"
    assert info.health_log == "http://172.17.0.1:19191/healthz: no"


@pytest.mark.parametrize(
    "health",
    [
        None,
        {"Status": "healthy", "Log": [_run(1, "a blip"), _run(0, "")]},
        {"Status": "starting", "Log": []},
        {"Status": "unhealthy"},
    ],
)
def test_nothing_to_say_when_the_last_probe_passed_or_none_ran(health: Any) -> None:
    assert _to_info("jcontrol", _container(health)).health_log is None


def test_a_silent_failure_still_says_it_failed_and_a_flood_is_capped() -> None:
    silent = _to_info("x", _container({"Status": "unhealthy", "Log": [_run(1, "  ")]}))
    assert silent.health_log == "exit code 1, no output"
    many = {"Status": "unhealthy", "Log": [_run(1, "y" * 5000)]}
    flood = _to_info("x", _container(many))
    assert flood.health_log is not None and len(flood.health_log) == HEALTH_LOG_CAP
