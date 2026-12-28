"""A read tool's rows written to the chat's pad as CSV, for `run_python` to analyze.

The owner, 2026-12-28: "an easy way to route raw data into some kind of format where the agent
can run analysis in Python". The sandbox already reads the pad (`run_python` with `pad: true`)
and holds pandas, but a read tool answered in prose the model would have to copy out by hand: a
month of one-minute heart rate is 43,000 numbers, past any context and wrong by the hundredth.
So a read tool given `to_pad` writes its rows here instead and answers with a short summary.

The rows never leave the box: the sandbox has no network (`agent/pythontools.py`), so a pad file
reaching it is the same as the model reading it. The pad's own limits (`models/pad.py`) and the
turn's pad scope apply as for `pad_write`; a turn whose persona holds no pad gets no file.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING

from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.agent.padtools import chat_of, has_pad, scope_of
from jbrain.db.session import scoped_session
from jbrain.models.pad import (
    MAX_FILE_BYTES,
    PadError,
    PadRepo,
    check_name,
    is_desk,
    to_sandbox,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

Cell = str | int | float | None


def wants_pad(arguments: dict) -> bool:
    return isinstance(arguments.get("to_pad"), str) and bool(arguments["to_pad"].strip())


def to_csv(header: Sequence[str], rows: Iterable[Sequence[Cell]]) -> tuple[str, int]:
    """The CSV text and its row count. An unknown value is an empty cell, which pandas reads
    as NaN, never 0."""
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(header)
    n = 0
    for row in rows:
        w.writerow(["" if v is None else v for v in row])
        n += 1
    return out.getvalue(), n


async def export_csv(
    maker: async_sessionmaker[AsyncSession],
    ctx: ToolContext,
    arguments: dict,
    header: Sequence[str],
    rows: Iterable[Sequence[Cell]],
    *,
    tool: str,
    span: str,
    pad: PadRepo | None = None,
) -> ToolOutput:
    """Writes the rows to the pad file `to_pad` names and answers what it wrote and how to
    read it; or, refused (no pad, a bad name, too big), why, with nothing written."""
    # pad_write's reach, not pad_read's: a reviewer reads the desk and must not write to it.
    if not has_pad(ctx) or "pad_write" not in ctx.agent_tools:
        return ToolOutput(
            f"{tool} can't write to the pad here: this chat has no pad. Leave out to_pad."
        )
    chat = chat_of(ctx)
    if chat is None:
        return ToolOutput("The pad belongs to a chat; this turn has none. Leave out to_pad.")
    raw = str(arguments["to_pad"]).strip()
    name = raw[4:] if raw.startswith("pad:") else raw
    # The desk is read by the whole crew, which holds the web; the owner's raw series stays in
    # this chat's own pad, behind the health switch it was asked through. A helper's pad scope
    # is the desk alone, so a helper gets no file either.
    if is_desk(name):
        return ToolOutput("Nothing written: an export goes to the chat's own pad, not the desk.")
    if not name.endswith(".csv"):
        return ToolOutput(
            f"Nothing written: {name!r} must end in .csv, so no other file is replaced."
        )
    text, count = to_csv(header, rows)
    size = len(text.encode())
    if size > MAX_FILE_BYTES:
        return ToolOutput(
            f"Nothing written: {count} rows is {size // 1000} KB, over a pad file's"
            f" {MAX_FILE_BYTES // 1000} KB. Read a shorter span (from/to) and write each part to"
            " its own file."
        )
    try:
        check_name(name)
        async with scoped_session(maker, ctx.session) as session:
            version = await (pad or PadRepo()).put(
                session, chat, name, text, f"{tool} export", scope=scope_of(ctx)
            )
    except PadError as exc:
        return ToolOutput(f"Nothing written: {exc}")
    return ToolOutput(
        f"Wrote {count} rows ({span}) to {name} (version {version}, {size // 1000 or 1} KB),"
        f" columns: {', '.join(header)}. Empty cells are unknown. Analyze it with run_python,"
        f' pad: true, reading pd.read_csv("{to_sandbox(name)}"). It stays on the box: the'
        " sandbox has no network.",
        result_brief=f"{name} · {count} rows",
    )
