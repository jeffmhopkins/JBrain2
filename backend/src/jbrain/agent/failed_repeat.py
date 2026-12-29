"""Refuse a call the turn has already seen fail, twice, with the very same arguments.

The tool-use review counted 23 failed calls retried unchanged in one week (2026-12-21), none
of them dismissed: a model that misread an error sends the same payload again, sometimes three
or four times, and each pass costs a model round for an answer it already has. One identical
retry still runs, since a failure can be transient (a 429, a timeout, a database hiccup); the
attempt after that is answered from here with what went wrong, so the model reads the error
instead of buying it again.

The memo is per turn, like `ToolContext.failed_fetches`, and any call that succeeds clears
it: many failures are meant to be retried unchanged once another tool has run (collect the
helpers with `wait_subagents`, then call this again; a search that puts a URL in provenance
before `save_file`), so only back-to-back failures with nothing working in between count.

The refusal fails the way the call it stands for failed: as an error when the earlier
failures were errors, else as a failed step that does not count toward the consecutive-error
cap, which some tools stay out of on purpose (spawn's refusals, a 429).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Final

# How many identical failures run before the next identical call is refused.
REPEATS_ALLOWED: Final = 2
_BRIEF_CHARS: Final = 300


def call_key(name: str, arguments: Any) -> str:
    return name + "\x00" + json.dumps(arguments, sort_keys=True, default=str)


@dataclass
class FailedCalls:
    # call key -> (how many times it failed this turn, what the last failure said, whether
    # any of those failures was an error rather than a failed step)
    _fails: dict[str, tuple[int, str, bool]] = field(default_factory=dict)

    def refusal(self, name: str, arguments: Any) -> Refusal | None:
        """What answers this call instead of running it, or None to run it."""
        seen = self._fails.get(call_key(name, arguments))
        if seen is None or seen[0] < REPEATS_ALLOWED:
            return None
        count, brief, error = seen
        return Refusal(
            text=(
                f"Not run: this exact {name} call, with the same arguments, already failed"
                f" {count} times this turn. The last failure said: {brief} Sending it again"
                " would fail the same way. Change what that error points at, use another tool,"
                " or tell the owner what is in the way."
            ),
            error=error,
        )

    def record(self, name: str, arguments: Any, *, ok: bool, said: str, error: bool) -> None:
        if ok:
            self._fails.clear()
            return
        key = call_key(name, arguments)
        count, _, was_error = self._fails.get(key, (0, "", False))
        brief = " ".join(said.split())[:_BRIEF_CHARS]
        self._fails[key] = (count + 1, brief, was_error or error)


@dataclass(frozen=True)
class Refusal:
    text: str
    error: bool
