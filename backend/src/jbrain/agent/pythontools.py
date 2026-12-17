"""The `run_python` tool: a snippet in, what it printed and what it evaluated to out.

The multi-step half of the arithmetic backstop. `calculate` answers one expression exactly;
this answers the questions that are not one expression — a loop, a median over twenty
numbers, a date difference, a running total, a unit conversion chain, checking a figure
against a table the model is holding.

**It runs nowhere near here.** The handler does one thing: POST the snippet to the
`pysandbox` sidecar (`jbrain.pysandbox`) and shape the reply. That indirection is the
feature, not plumbing — see that module and `deploy/pysandbox/server.py` for why
`docs/reference/ASSISTANT.md`'s "no code execution in the agent" is intact with this tool
shipped, and `docs/archive/EXACT_MATH_TOOLS_PLAN.md` for the decision record.

**It is sent the model's snippet and nothing else**, plus, with `pad: true`, the chat's pad:
files the model itself wrote (agent/padtools.py). No note body, no lab value, no location
fix, no session context — the sandbox has no way to fetch anything, so the only owner data
that could ever reach it is data a handler put there, and this one puts none of its own. That is why
the tool is `web`-classed: not because it egresses (it cannot), but because `web` is the
opt-in, never-in-the-wildcard gate, and a tool that executes model-authored code must be
granted per persona rather than absorbed by a wildcard.
"""

from __future__ import annotations

import re
import uuid
from typing import TYPE_CHECKING

import structlog

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.agent.padtools import chat_of, has_pad
from jbrain.db.session import scoped_session
from jbrain.models.pad import PadError, PadRepo, line_count
from jbrain.pysandbox import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_TIMEOUT_SECONDS,
    SANDBOX_SEALS,
    PySandboxClient,
    PySandboxError,
    Ran,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

log = structlog.get_logger()

# What a tool result may occupy in the model's context. The sidecar already truncates each
# stream; this is the envelope around all of them, because three capped fields still add up.
MAX_OBSERVATION_CHARS = 12_000


def _requested_timeout(raw: object) -> float:
    """Clamp rather than refuse. A malformed optional argument is never worth failing a
    correct snippet over, and the sidecar clamps again on its own side regardless."""
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT_SECONDS
    return max(0.1, min(value, MAX_TIMEOUT_SECONDS))


# A snippet's own check that did not hold. The 2026-12-07 tool review caught a dice table that
# came back 0% on every row while the snippet's own sanity line said so, and the answer went
# out anyway: a failed check is printed as one more line and read past. An `assert` fails
# the run outright; a printed check is caught by its words, and either way the result leads
# with it so the model cannot quote the numbers without first reading that they are wrong.
_CHECK_WORDS = re.compile(r"\b(sanity|checks?|checked|verify|verified|verification|assert)\b", re.I)
# What a check that did not hold prints, read narrowly: telling the model to drop correct
# numbers costs as much as letting wrong ones through. A positive-sense slot set to False
# ("checks passed: False", "sum ok = False"), a failure word that is not negated or counted
# at zero ("sanity check FAILED", "2 failed", but not "0 failed" or "no mismatch"), and never
# a printed dict or list, whose fields only name what was checked.
_FALSE_SLOT = re.compile(
    r"\b(checks?|sanity|ok|valid|pass(es|ed)?|holds?|verified|consistent|correct)\b"
    r"(?P<gap>[^:\n]{0,40}?)(?<![=!<>])[:=](?!=)\s*false\b",
    re.I,
)
_NEGATIVE_GAP = re.compile(r"\b(fail\w*|errors?|invalid|mismatch\w*|wrong)\b", re.I)
_FAIL_WORD = re.compile(
    r"(?<!\bno )(?<!\b0 )\b(fail(s|ed|ure)?|mismatch(ed|es)?|wrong)\b"
    r"(?!\s*[:=]\s*(false|0|none)\b)",
    re.I,
)
_CHECK_FAILED = (
    "A check in this code FAILED, so the numbers it computed are wrong. Find the mistake,"
    " fix the code and run it again; do not answer with these numbers."
)
_CHECK_LINE_CHARS = 200
_VERSION_REF = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]{0,63})@([0-9]{1,6})")


def failed_check(ran: Ran) -> str | None:
    """The line saying a check of the snippet's own failed (an `assert`, or a printed check
    line that reports a failure), or None when no check failed."""
    if ran.error and ran.error.startswith("AssertionError"):
        return ran.error
    for raw in ran.stdout.splitlines():
        line = raw.strip()
        if line[:1] in "{[(" or not _CHECK_WORDS.search(line):
            continue
        slot = _FALSE_SLOT.search(line)
        if (slot and not _NEGATIVE_GAP.search(slot.group("gap"))) or _FAIL_WORD.search(line):
            return line[:_CHECK_LINE_CHARS]
    return None


def format_run(ran: Ran) -> str:
    """Render one execution for the model.

    Labeled sections rather than JSON: the model reads this as prose and copies numbers out
    of it, and an empty section is omitted so a successful one-line computation comes back as
    one line. A failure leads with the error, because that is the only part the model needs
    in order to write the next version."""
    blocks: list[str] = []
    if (check := failed_check(ran)) is not None:
        blocks.append(f"{_CHECK_FAILED}\nfailed check: {check}")
    if ran.error:
        blocks.append(f"error:  {ran.error}")
    if ran.stdout.strip():
        blocks.append(f"stdout:\n{ran.stdout.rstrip()}")
    # Reported separately from stdout: a warning printed alongside a correct answer should
    # not read as part of the answer.
    if ran.stderr.strip():
        blocks.append(f"stderr:\n{ran.stderr.rstrip()}")
    if ran.result is not None:
        blocks.append(f"result: {ran.result}")
    if not blocks:
        # Ran fine, said nothing — the commonest beginner shape, and worth naming so the
        # model adds a `print` instead of concluding the sandbox is broken.
        return "The code ran with no errors, but printed nothing and produced no final value."
    rendered = "\n".join(blocks)
    if len(rendered) > MAX_OBSERVATION_CHARS:
        rendered = (
            rendered[:MAX_OBSERVATION_CHARS]
            + f"\n… [truncated: the output was {len(rendered):,} characters, showing the first"
            f" {MAX_OBSERVATION_CHARS:,}]"
        )
    elif ran.truncated:
        # The sidecar cut a stream. Said plainly, because a model that believes it has seen
        # the whole of a long output will draw a conclusion from a fragment.
        rendered += "\n[the output was long and was cut short]"
    return rendered


# One line on a phone; the full value is in the step's result text.
MAX_BRIEF_CHARS = 32


def run_brief(ran: Ran) -> str:
    """The run's ANSWER for the Worked row, read off `Ran`'s fields rather than off the text
    `format_run` built from them.

    A trailing bare expression is the answer when there is one — the notebook convention the
    sandbox already honors. Otherwise the LAST line printed is: a snippet that computes and
    prints ends on its conclusion, and the lines above it are working. A run that said
    nothing says so, because a row with a blank right-hand side is a row you cannot check,
    and "it printed nothing" is itself the thing worth seeing."""
    answer = ran.result if ran.result is not None else _last_line(ran.stdout)
    if not answer:
        return "no output"
    answer = " ".join(answer.split())
    if len(answer) > MAX_BRIEF_CHARS:
        answer = answer[: MAX_BRIEF_CHARS - 1] + "\u2026"
    return answer


def _last_line(stdout: str) -> str:
    lines = [line.strip() for line in stdout.splitlines() if line.strip()]
    return lines[-1] if lines else ""


def run_view(ran: Ran, code: str, timeout: float) -> ViewPayload:
    """The `code_run` view: data-only slots the registered component renders.

    No markup, no color and no URL cross this boundary (DESIGN.md invariant #1/#9) — the
    component owns the syntax highlighting, applied from `language`, so a snippet can never
    smuggle a span into the transcript. The same view serves `calculate`, with the code
    section replaced by the expression: one component, two tools, because they are the
    same act.

    The containment chips are built from the sandbox's ACTUAL settings rather than a
    sentence typed here. "Where did this run?" is a fair question to ask of something that
    executed code, and an answer that cannot drift from the compose file is worth more than
    one that reads well."""
    return ViewPayload(
        view="code_run",
        surface="inline",
        data={
            "language": "python",
            "code": code,
            "stdout": ran.stdout,
            "stderr": ran.stderr,
            "result": ran.result,
            "error": ran.error,
            "ok": ran.ok,
            "duration_ms": ran.duration_ms,
            "truncated": ran.truncated,
            "timeout_seconds": timeout,
            "containment": list(SANDBOX_SEALS),
        },
    )


def _size(n: int) -> str:
    return f"{n} B" if n < 1000 else f"{n / 1000:.1f} KB"


def build_python_handlers(
    sandbox: PySandboxClient,
    maker: async_sessionmaker[AsyncSession] | None = None,
    pad: PadRepo | None = None,
) -> dict[str, ToolHandler]:
    """The `run_python` tool. Built only when a sandbox URL is configured; otherwise the
    sidecar is dropped from the registry and the tool simply does not exist on that box
    (the same graceful degrade as the image/transcribe tools). With `maker`, a call with
    `pad: true` works on the chat's pad files (agent/padtools.py)."""
    pads = pad or PadRepo()

    async def load_pad(
        ctx: ToolContext, wanted: list[str]
    ) -> tuple[uuid.UUID, dict[str, str], dict[str, str], dict[str, int]] | str:
        chat = chat_of(ctx)
        if maker is None or chat is None or not has_pad(ctx):
            return "pad: true needs a chat with a pad; this one has none, so nothing ran."
        old: dict[str, str] = {}
        async with scoped_session(maker, ctx.session) as session:
            # The version each file was sent at: a save over one that moved on during the run
            # (the owner restored or deleted it) is refused, not laid over the change.
            snap = await pads.snapshot(session, chat)
            files = {name: text for name, (text, _) in snap.items()}
            base = {name: version for name, (_, version) in snap.items()}
            for ref in wanted:
                match = _VERSION_REF.fullmatch(ref)
                text = (
                    await pads.get_version(session, chat, match.group(1), int(match.group(2)))
                    if match
                    else None
                )
                if text is None:
                    return (
                        f"versions: the pad has no {ref!r} (give name@N, as pad_read"
                        " history=true lists them), so nothing ran."
                    )
                old[ref] = text
        return chat, files, old, base

    async def save_pad(ctx: ToolContext, chat: uuid.UUID, ran: Ran, base: dict[str, int]) -> str:
        if ran.files is None and ran.error:
            return "pad: the run failed before its files came back, so nothing was saved."
        if ran.files is None:
            return (
                "pad: the sandbox on this box is older and returned no files, so nothing was"
                " saved (Ops → Update brings it up to date)."
            )
        if not ran.files:
            return "pad: no file was made or changed."
        saved: list[str] = []
        try:
            async with scoped_session(maker, ctx.session) as session:  # type: ignore[arg-type]
                for name, text in ran.files.items():
                    await pads.put(
                        session, chat, name, text, "run_python", expect=base.get(name, 0)
                    )
                    saved.append(f"{name} ({line_count(text)} lines, {_size(len(text.encode()))})")
        except PadError as exc:
            # One transaction, so a refused file saves none of them: the run can be redone.
            return f"pad: nothing was saved: {exc}"
        return "pad: saved " + ", ".join(saved) + "."

    async def run_python_tool(arguments: dict, ctx: ToolContext) -> ToolOutput | str:
        code = str(arguments.get("code", ""))
        timeout = _requested_timeout(arguments.get("timeout_seconds"))
        raw = arguments.get("versions")
        wanted = [str(v) for v in raw] if isinstance(raw, list) else []
        chat: uuid.UUID | None = None
        files: dict[str, str] | None = None
        old: dict[str, str] = {}
        base: dict[str, int] = {}
        # Asking for old versions is asking for the pad: they are read beside its files.
        if arguments.get("pad") is True or wanted:
            loaded = await load_pad(ctx, wanted)
            if isinstance(loaded, str):
                return loaded
            chat, files, old, base = loaded
        try:
            ran = await sandbox.run(code, timeout_seconds=timeout, files=files, versions=old)
        except PySandboxError as exc:
            # The sandbox being unreachable is not the model's mistake, so the message says
            # what to do about it rather than inviting a retry of the same call.
            return ToolOutput(f"run_python is unavailable: {exc}. Answer another way.")
        log.info(
            "agent.run_python",
            ok=ran.ok,
            duration_ms=ran.duration_ms,
            code_chars=len(code),
            truncated=ran.truncated,
            # The snippet itself is NOT logged: it is model-authored text that may quote
            # whatever the owner just said, and the run log already records the call's
            # arguments under the owner's own RLS scope. A second, unscoped copy in the
            # container logs is a domain-firewall hole for no debugging gain.
        )
        text = format_run(ran)
        if chat is not None:
            # Saved even when the code failed partway: what it wrote before the error is
            # work, and the report names every file, so nothing changes unseen.
            text += "\n" + await save_pad(ctx, chat, ran, base)
        return ToolOutput(
            text,
            view=run_view(ran, code, timeout),
            result_brief=run_brief(ran),
        )

    return {"run_python": run_python_tool}
