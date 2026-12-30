"""Guard for DEVELOPMENT.md rule 4: model text reaches a screen only as a real stream.

The chunked path is a module that reads a model's stream parts (`TextChunk`,
`ReasoningChunk`, or the `llm.live` side channel) and keeps them for a screen to re-read,
and a screen that stitches and paces snapshots to fake a stream. Each such module is
named here: as one that streams its parts straight to a client, or as a surface
`docs/plans/REAL_STREAMING_PLAN.md` has yet to move. A new reader fails until it is
classified, and a moved surface fails until its pending entry is removed, so the
pending lists only shrink."""

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
_BACKEND = _REPO / "backend" / "src" / "jbrain"
_FRONTEND = _REPO / "frontend" / "src"

# Reads stream parts and hands each one straight to a client as it arrives.
_STREAMS_TO_CLIENT = {
    "agent/loop.py": "every part becomes a ChatEvent delta on the turn's SSE",
    "api/debug.py": "the owner's stream probe records frames for a report; no screen",
    "food/analyze.py": "publishes the estimate through food.live's NOTIFY hub",
}

# The chunked path, still to move (REAL_STREAMING_PLAN.md section 2).
_PENDING_BACKEND = {
    "agent/daily_briefing.py": "S3: thinking tails on a 0.5 s clock",
    "api/puppets.py": "the Puppets thread: in-memory job polled every 1.5 s",
    "api/debug_puppets.py": "the Puppets thread: the same job, for the debug probe",
    "cards/trace.py": "S4: trace written to the stack row and polled",
}

# Frontend helpers that exist only to fake a stream from snapshots.
_FAKERS = re.compile(r"\b(useStitchedTail|stitchTail|usePacedText)\b")
_FAKER_HOMES = {"agent/useStitchedTail.ts", "pacedText.ts"}
_FAKERS_ALLOWED = {
    "screens/OpsScreen.tsx": "paces Ops → Update's log tail, which is not model text",
}
_PENDING_FRONTEND = {
    "agent/DeepResearchProgress.tsx": "S3: stitches the briefing writer's tails",
}

_PART_IMPORT = re.compile(
    r"from jbrain\.llm(?:\.types)? import \(?[^)]*?\b(TextChunk|ReasoningChunk)\b", re.S
)
_LIVE_IMPORT = re.compile(r"from jbrain\.llm import [^\n]*\blive\b|import jbrain\.llm\.live\b")


def _readers() -> set[str]:
    found = set()
    for path in _BACKEND.rglob("*.py"):
        rel = path.relative_to(_BACKEND).as_posix()
        if rel.startswith("llm/"):
            continue
        source = path.read_text()
        if _PART_IMPORT.search(source) or _LIVE_IMPORT.search(source):
            found.add(rel)
    return found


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


def test_pending_backend_entries_still_exist() -> None:
    gone = (_PENDING_BACKEND.keys() | _STREAMS_TO_CLIENT.keys()) - _readers()
    assert not gone, f"{sorted(gone)} no longer read stream parts: remove them from this test"


def test_no_new_client_paced_snapshots() -> None:
    unknown = _fakers() - _FAKERS_ALLOWED.keys() - _PENDING_FRONTEND.keys()
    assert not unknown, (
        f"{sorted(unknown)} stitch or pace snapshots of text to fake a stream. Model text "
        "streams as deltas (DEVELOPMENT.md rule 4)."
    )


def test_pending_frontend_entries_still_exist() -> None:
    gone = (_PENDING_FRONTEND.keys() | _FAKERS_ALLOWED.keys()) - _fakers()
    assert not gone, f"{sorted(gone)} no longer fake a stream: remove them from this test"
