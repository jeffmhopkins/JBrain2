"""Whether a cast the record lists is still on its TV, by the sidecar's reading: what lets
the floating cast button drop a row the moment the remote turns the TV off."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

from jbrain.cast.service import END_AFTER, _on_screen

SENT = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)
ROW = SimpleNamespace(cast_id="c1", created_at=SENT)
FOUND_BEFORE = SENT.timestamp() - 3600


def _tv(on_screen: object, state: str = "idle", found: float = FOUND_BEFORE) -> dict:
    return {"id": "t", "state": state, "on_screen": on_screen, "found_at": found}


def _restarted(state: str, app: str | None = None, player: str | None = "PLAYING") -> dict:
    tv = _tv(None, state, SENT.timestamp() + 5)
    return {**tv, "reading": {"app_id": app, "player_state": player}}


@pytest.mark.parametrize(
    ("tv", "want"),
    [
        (_tv("c1", "busy"), ("yes", "")),
        (_tv("unknown"), ("unknown", "")),
        (None, ("unknown", "")),
        # A sidecar a release behind says nothing either way.
        ({"id": "t", "state": "idle"}, ("unknown", "")),
        # Found after the cast went up: the sidecar restarted and lost track of it, so only
        # the TV says. YouTube or the receiver may still show it; anything else ended it
        # (2026-12-25: Disney+ from the Big TV's remote, the fireplace "can't reach" for hours).
        (_restarted("busy", "233637DE"), ("lost", "")),
        (_restarted("busy", "CC1AD845"), ("lost", "")),
        # YouTube open on its home screen: our video ended, or somebody is browsing.
        (_restarted("busy", "233637DE", None), ("no", "something else took over")),
        (_restarted("busy", "C3DE6BC2"), ("no", "something else took over")),
        (_restarted("standby"), ("no", "turned off or closed")),
        (_restarted("idle"), ("no", "closed on the TV")),
        (_tv(None, "standby"), ("no", "turned off or closed")),
        (_tv(None, "busy"), ("no", "something else took over")),
        (_tv(None, "idle"), ("no", "closed on the TV")),
        (_tv("c2", "busy"), ("no", "replaced by another cast")),
    ],
)
def test_each_reading_says_whether_the_cast_is_still_up(tv: object, want: object) -> None:
    assert _on_screen(tv, ROW) == want  # type: ignore[arg-type]


def _svc() -> Any:
    from jbrain.cast.service import CastService

    return CastService(None, None, None)  # type: ignore[arg-type]


def test_a_cast_ends_only_once_it_has_read_gone_for_a_while() -> None:
    svc, key = _svc(), ("n", "t")
    assert svc._settle(key, "no", "closed on the TV", SENT) == "yes"
    assert svc._settle(key, "no", "closed on the TV", SENT + END_AFTER / 2) == "yes"
    assert svc._settle(key, "no", "closed on the TV", SENT + END_AFTER) == "no"
    # Ended when it was first read gone, and for good.
    assert svc._gone[key] == (SENT, "closed on the TV")
    assert svc._settle(key, "yes", "", SENT + 2 * END_AFTER) == "yes"
    assert svc._gone[key][0] == SENT


def test_a_reading_of_up_or_unknown_between_starts_the_wait_over() -> None:
    for between in ("yes", "unknown"):
        svc, key = _svc(), ("n", "t")
        svc._settle(key, "no", "x", SENT)
        svc._settle(key, between, "", SENT + END_AFTER / 2)
        assert svc._settle(key, "no", "x", SENT + END_AFTER) == "yes"


def test_one_reading_from_long_ago_does_not_end_a_cast_on_the_next() -> None:
    """The phone went to the background after one passing reading of gone."""
    svc, key = _svc(), ("n", "t")
    svc._settle(key, "no", "x", SENT)
    later = SENT + 30 * END_AFTER
    assert svc._settle(key, "no", "x", later) == "yes"
    assert key not in svc._gone
