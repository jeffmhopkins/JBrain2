"""Whether a cast the record lists is still on its TV, by the sidecar's reading: what lets
the floating cast button drop a row the moment the remote turns the TV off."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from jbrain.cast.service import _on_screen

SENT = datetime(2026, 12, 23, 1, 0, tzinfo=UTC)
ROW = SimpleNamespace(cast_id="c1", created_at=SENT)
FOUND_BEFORE = SENT.timestamp() - 3600


def _tv(on_screen: object, state: str = "idle", found: float = FOUND_BEFORE) -> dict:
    return {"id": "t", "state": state, "on_screen": on_screen, "found_at": found}


@pytest.mark.parametrize(
    ("tv", "want"),
    [
        (_tv("c1", "busy"), ("yes", "")),
        (_tv("unknown"), ("unknown", "")),
        (None, ("unknown", "")),
        # A sidecar a release behind says nothing either way.
        ({"id": "t", "state": "idle"}, ("unknown", "")),
        # Found after the cast went up: the sidecar restarted and lost track of it.
        (_tv(None, "busy", SENT.timestamp() + 5), ("unknown", "")),
        (_tv(None, "standby"), ("no", "turned off or closed")),
        (_tv(None, "busy"), ("no", "something else took over")),
        (_tv(None, "idle"), ("no", "closed on the TV")),
        (_tv("c2", "busy"), ("no", "replaced by another cast")),
    ],
)
def test_each_reading_says_whether_the_cast_is_still_up(tv: object, want: object) -> None:
    assert _on_screen(tv, ROW) == want  # type: ignore[arg-type]
