"""Each notification's channel, tap target and collapse key (notify/channels.py)."""

import pytest

from jbrain.notify import Notification
from jbrain.notify.channels import CHANNELS, open_for, routed

SID = "8f1c6f2e-6f7a-4d1b-9a5e-2c3b4d5e6f70"


@pytest.mark.parametrize(
    ("kind", "channel"),
    [
        ("reminder", "reminders"),
        ("camera_motion", "camera"),
        ("jmolt_alert", "needs_you"),
        ("tavily_health", "health"),
        ("task_run", "results"),
        ("video_ready", "results"),
        ("something_new", "results"),
    ],
)
def test_the_kind_picks_the_channel(kind: str, channel: str) -> None:
    assert routed(Notification(kind=kind, title="t", body="")).channel == channel


def test_a_named_channel_wins_and_an_unknown_one_falls_back() -> None:
    assert routed(
        Notification(kind="task_run", title="", body="", channel="needs_you")
    ).channel == ("needs_you")
    assert routed(Notification(kind="task_run", title="", body="", channel="loud")).channel == (
        "results"
    )
    assert set(CHANNELS) >= {"needs_you", "replies"}
    assert "alarms" not in CHANNELS


def test_tap_targets() -> None:
    assert open_for(Notification(kind="reminder", title="", body="", ref=SID)) == f"chat:{SID}"
    assert open_for(Notification(kind="task_run", title="", body="", ref="task:abc")) == "task:abc"
    assert open_for(Notification(kind="tavily_health", title="", body="")) == "screen:ops"
    assert open_for(Notification(kind="task_run", title="", body="", ref="??")) == ""
    named = Notification(kind="camera_motion", title="", body="", open="camera:a1b2c3d4e5f6")
    assert open_for(named) == "camera:a1b2c3d4e5f6"
    # A target the PWA hook couldn't parse (a URL, say) opens the front page instead.
    bad = Notification(kind="task_run", title="", body="", open="https://example.com/")
    assert open_for(bad) == ""


def test_a_state_notice_collapses_onto_the_last() -> None:
    assert routed(Notification(kind="tavily_health", title="", body="")).collapse == "tavily_health"
    assert routed(Notification(kind="task_run", title="", body="")).collapse == ""


@pytest.mark.parametrize(
    "target",
    [
        f"chat:{SID}\n",
        "chat:not-a-uuid",
        "https:evil.example",
        "javascript:history.back",
        "screen:settings",
        "camera:ABCDEF123456",
    ],
)
def test_only_the_known_targets_pass(target: str) -> None:
    assert open_for(Notification(kind="task_run", title="", body="", open=target)) == ""


def test_camera_targets() -> None:
    cam = "a1b2c3d4e5f6"
    for target in (f"camera:{cam}", f"camera:{cam}:{SID}", "screen:ops"):
        assert open_for(Notification(kind="camera_motion", title="", body="", open=target)) == (
            target
        )
