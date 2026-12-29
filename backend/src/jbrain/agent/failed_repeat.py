"""Refuse a call the turn has already seen fail, twice, with the very same arguments.

The tool-use review counted 23 failed calls retried unchanged in one week (2026-12-21), none
of them dismissed: a model that misread an error sends the same payload again, sometimes three
or four times, and each pass costs a model round for an answer it already has. One identical
retry still runs, since a failure can be transient (a 429, a timeout, a database hiccup); the
attempt after that is answered from here with what went wrong, so the model reads the error
instead of buying it again.

The memo is per turn, like `ToolContext.failed_fetches`. A call that succeeds and writes
(anything could have changed) clears it, and a success of the same tool clears that tool's
entries, since the state the failure depended on may be different now.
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
    # call key -> (how many times it failed this turn, what the last failure said)
    _fails: dict[str, tuple[int, str]] = field(default_factory=dict)

    def refusal(self, name: str, arguments: Any) -> str | None:
        """The text that answers this call instead of running it, or None to run it."""
        seen = self._fails.get(call_key(name, arguments))
        if seen is None or seen[0] < REPEATS_ALLOWED:
            return None
        count, brief = seen
        return (
            f"Not run: this exact {name} call, with the same arguments, already failed {count}"
            f" times this turn. The last failure said: {brief} Sending it again would fail the"
            " same way. Change what that error points at, use another tool, or tell the owner"
            " what is in the way."
        )

    def record(self, name: str, arguments: Any, *, ok: bool, said: str, writes: bool) -> None:
        if ok:
            if writes:
                self._fails.clear()
            else:
                prefix = name + "\x00"
                for key in [k for k in self._fails if k.startswith(prefix)]:
                    del self._fails[key]
            return
        key = call_key(name, arguments)
        count = self._fails.get(key, (0, ""))[0]
        brief = " ".join(said.split())[:_BRIEF_CHARS]
        self._fails[key] = (count + 1, brief)
