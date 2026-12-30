"""Guard for DEVELOPMENT.md rule 4: model text reaches a screen only as a real stream.

The chunked path is a module that reads a model's stream parts (`TextChunk`,
`ReasoningChunk`, or the `llm.live` side channel) and keeps them for a screen to re-read,
and a screen that re-reads or paces snapshots of model text to fake a stream. Each such
module is named here: as one that streams its parts straight to a client, or as a surface
`docs/archive/REAL_STREAMING_PLAN.md` moved. A new reader fails until it is
classified, and a moved surface fails until its pending entry is removed. Adding to a
pending list is a review question, never a way to land a new chunked surface."""

import ast
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_BACKEND = _REPO / "backend" / "src" / "jbrain"
_FRONTEND = _REPO / "frontend" / "src"

# Reads stream parts and hands each one straight to a client as it arrives, or shows no
# screen at all.
_STREAMS_TO_CLIENT = {
    "agent/loop.py": "every part becomes a ChatEvent delta on the turn's SSE",
    "agent/daily_briefing.py": "the writer's deltas ride the turn's SSE as tool_progress",
    "api/puppets.py": "the drawing's thinking on GET /api/puppets/jobs/{id}/live (SSE)",
    "api/debug.py": "the owner's stream probe records frames for a report; no screen",
    "api/debug_puppets.py": "a debug-token measurement of a drawing; no screen",
    "food/analyze.py": "publishes the estimate through the live hub",
    "cards/trace.py": "publishes each step's thinking through the hub (cards/live.py)",
}

# The chunked path, still to move (REAL_STREAMING_PLAN.md section 2).
_PENDING_BACKEND: dict[str, str] = {}

_PART_NAMES = {"TextChunk", "ReasoningChunk"}
_LIVE_NAMES = {"live", "watching"}
_LLM_MODULES = {"jbrain.llm", "jbrain.llm.types", "jbrain.llm.live"}


def _reads_parts(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in _LLM_MODULES:
            names = {alias.name for alias in node.names}
            if node.module == "jbrain.llm.live" or names & (_PART_NAMES | _LIVE_NAMES):
                return True
            # `from jbrain.llm import types` then `types.TextChunk`.
            if "types" in names and node.module == "jbrain.llm" and _names_part_attr(tree):
                return True
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "jbrain.llm.live":
                    return True
                if alias.name in {"jbrain.llm", "jbrain.llm.types"} and _names_part_attr(tree):
                    return True
    return False


def _names_part_attr(tree: ast.AST) -> bool:
    return any(isinstance(n, ast.Attribute) and n.attr in _PART_NAMES for n in ast.walk(tree))


def _readers() -> set[str]:
    found = set()
    for path in _BACKEND.rglob("*.py"):
        rel = path.relative_to(_BACKEND).as_posix()
        if rel.startswith("llm/"):
            continue
        if _reads_parts(ast.parse(path.read_text(), filename=str(path))):
            found.add(rel)
    return found


# Frontend helpers that exist only to fake a stream from snapshots: tail stitching, pacing,
# and the vitals line's glide over a two-second read.
_FAKERS = re.compile(r"\b(useStitchedTail|stitchTail|usePacedText|addedSince|useGlide)\b")
_FAKER_HOMES = {"agent/useStitchedTail.ts", "pacedText.ts"}
_FAKERS_ALLOWED = {
    "screens/OpsScreen.tsx": "paces Ops → Update's log tail, which is not model text",
}
_PENDING_FAKERS: dict[str, str] = {}

# Screens that re-read stored model text on a clock, each with the code that does it.
_PENDING_POLLERS: dict[str, tuple[str, str]] = {}

# The clocks that once re-read model text, and the marker each kept: none may come back.
_RETIRED_POLLERS = {
    "agent/useNoteSession.ts": r"\b(RUNNING_POLL_MS|SETTLED_POLL_MS)\b",
    "screens/vitalsTurnPeek.tsx": r"\bRUNNING_POLL_MS\b",
    "screens/vitalsCalls.tsx": r"\b(READ_SPREAD_MS|GLIDE_MS)\b",
}


def _fakers() -> set[str]:
    found = set()
    for path in [*_FRONTEND.rglob("*.ts"), *_FRONTEND.rglob("*.tsx")]:
        rel = path.relative_to(_FRONTEND).as_posix()
        if ".test." in rel or rel in _FAKER_HOMES:
            continue
        if _FAKERS.search(path.read_text()):
            found.add(rel)
    return found


def test_every_stream_reader_is_classified() -> None:
    unknown = _readers() - _STREAMS_TO_CLIENT.keys() - _PENDING_BACKEND.keys()
    assert not unknown, (
        f"{sorted(unknown)} read a model's stream parts. Stream them to the screen as deltas "
        "(the turn's SSE or the live hub), never a stored snapshot the screen polls "
        "(DEVELOPMENT.md rule 4), then list the module in _STREAMS_TO_CLIENT."
    )


def test_classified_backend_entries_still_read_parts() -> None:
    gone = (_PENDING_BACKEND.keys() | _STREAMS_TO_CLIENT.keys()) - _readers()
    assert not gone, f"{sorted(gone)} no longer read stream parts: remove them from this test"


def test_no_new_client_paced_snapshots() -> None:
    unknown = _fakers() - _FAKERS_ALLOWED.keys() - _PENDING_FAKERS.keys()
    assert not unknown, (
        f"{sorted(unknown)} stitch or pace snapshots of text to fake a stream. Model text "
        "streams as deltas (DEVELOPMENT.md rule 4)."
    )


def test_classified_fakers_still_fake() -> None:
    gone = (_PENDING_FAKERS.keys() | _FAKERS_ALLOWED.keys()) - _fakers()
    assert not gone, f"{sorted(gone)} no longer fake a stream: remove them from this test"


def test_pending_pollers_still_poll() -> None:
    moved = [
        rel
        for rel, (marker, _) in _PENDING_POLLERS.items()
        if not re.search(marker, (_FRONTEND / rel).read_text())
    ]
    assert not moved, f"{moved} no longer poll model text: remove them from _PENDING_POLLERS"


def test_retired_pollers_stay_retired() -> None:
    back = [
        rel
        for rel, marker in _RETIRED_POLLERS.items()
        if re.search(marker, (_FRONTEND / rel).read_text())
    ]
    assert not back, (
        f"{back} re-read or pace model text on a clock again. Follow the stream instead "
        "(DEVELOPMENT.md rule 4, REAL_STREAMING_PLAN.md S5)."
    )
