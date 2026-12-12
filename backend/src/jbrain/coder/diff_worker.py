"""The diff of one sandbox-written edit, computed in a child process (CODER_SESSIONS_PLAN C3).

`difflib` has crafted inputs that run for minutes, and a thread cannot be killed: a diff run
in the api's executor past its budget would hold a worker for as long as it liked. So the
translator runs this module as its own short-lived process (`python -I -m
jbrain.coder.diff_worker`), the request on stdin and the answer on stdout as JSON, and kills
it at its budget. Standard library only, so the child starts in tens of milliseconds.
"""

from __future__ import annotations

import difflib
import json
import sys
from typing import Any, BinaryIO, Final

DIFF_CAP: Final = 256 * 1024


def unified(path: str, old: str, new: str) -> dict[str, Any]:
    """The changed hunks of one edit, capped at `DIFF_CAP` characters."""
    lines = list(
        difflib.unified_diff(
            old.splitlines(keepends=True),
            new.splitlines(keepends=True),
            fromfile=path,
            tofile=path,
            n=3,
        )
    )
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    text = "".join(lines)
    return {
        "path": path,
        "diff": text[:DIFF_CAP],
        "added": added,
        "removed": removed,
        "truncated": len(text) > DIFF_CAP,
    }


def main(stdin: BinaryIO, stdout: BinaryIO) -> None:
    request = json.loads(stdin.read())
    answer = unified(request["path"], request["old"], request["new"])
    stdout.write(json.dumps(answer).encode())


if __name__ == "__main__":  # pragma: no cover - the child's entry, run by acp_translate
    main(sys.stdin.buffer, sys.stdout.buffer)
