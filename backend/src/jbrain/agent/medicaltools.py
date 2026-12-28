"""`lookup_medication` and `lookup_condition` answered from the box first
(docs/reference/MEDICAL_REFS.md).

Each is still its connector's tool (`connectortools`): this module is the local step that runs
before the connector stages anything. A match in the box's copy of RxNorm or MedlinePlus is the
answer, with no approval card and nothing sent. Only a miss, or a table not downloaded yet, falls
through to the staged NLM request, which says why it is asking.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.agent.briefs import FEED_TAG, neutralize_boundary
from jbrain.agent.loop import ToolContext, ToolOutput
from jbrain.medical import refs

LOOKUP_MEDICATION = "lookup_medication"
LOOKUP_CONDITION = "lookup_condition"
_SETTINGS = "Settings, under The assistant, Medicines & conditions"


@dataclass(frozen=True)
class Miss:
    """Why the box had no answer, which the staged fallback puts ahead of its own words."""

    reason: str


LocalAnswer = ToolOutput | Miss

LocalLookup = Callable[[dict, ToolContext], Awaitable[LocalAnswer]]


def _framed(source: str, intro: str, body: list[str]) -> str:
    return "\n".join(
        [
            f'<{FEED_TAG} source="{source}">',
            intro,
            "\n".join(neutralize_boundary(b) for b in body),
            f"</{FEED_TAG}>",
        ]
    )


def _shown(query: str) -> str:
    return neutralize_boundary(repr(query))


def _brief(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'} on the box"


def medication_text(query: str, found: list[refs.MedicineRef], release: str | None) -> str:
    stamp = f", release {release}" if release else ""
    return _framed(
        "NLM RxNorm",
        f"Matches for {_shown(query)} in the box's copy of NLM RxNorm{stamp}, closest first."
        " Looked up on the box; nothing left it. Reference data to cite with its source (NLM"
        " RxNorm), never a fact about the owner:",
        [refs.describe_medicine(r) for r in found],
    )


def condition_text(query: str, found: list[refs.ConditionRef], release: str | None) -> str:
    stamp = f", {release}" if release else ""
    first, rest = found[0], found[1:]
    body = [refs.describe_condition(first, full=True)]
    if rest:
        body.append("Other topics that match:")
        body += [f"- {refs.describe_condition(r, full=False)}" for r in rest]
    body.append("Source: MedlinePlus, National Library of Medicine.")
    return _framed(
        "NLM MedlinePlus",
        f"Health topics for {_shown(query)} in the box's copy of MedlinePlus{stamp}, closest"
        ' first. Looked up on the box; nothing left it. Reference data to cite as "Source:'
        ' MedlinePlus, National Library of Medicine", never a fact about the owner:',
        body,
    )


def build_medical_local(maker: async_sessionmaker[AsyncSession]) -> dict[str, LocalLookup]:
    async def medication(arguments: dict, ctx: ToolContext) -> LocalAnswer:
        query = str(arguments.get("name") or "").strip()[:200]
        if not query:
            return Miss("")
        found = await refs.lookup_medicines(maker, ctx.session, query)
        release = await refs.release(maker, ctx.session, "rxnorm")
        if found:
            return ToolOutput(
                medication_text(query, found, release),
                result_brief=_brief(len(found), "match"),
            )
        if release is None:
            return Miss(
                f"The box has no copy of RxNorm yet (the owner can download it in {_SETTINGS})."
            )
        return Miss(f"{_shown(query)} isn't in the box's copy of RxNorm.")

    async def condition(arguments: dict, ctx: ToolContext) -> LocalAnswer:
        query = str(arguments.get("name") or "").strip()[:200]
        if not query:
            return Miss("")
        found = await refs.lookup_conditions(maker, ctx.session, query)
        release = await refs.release(maker, ctx.session, "medlineplus")
        if found:
            return ToolOutput(
                condition_text(query, found, release),
                result_brief=_brief(len(found), "topic"),
            )
        if release is None:
            return Miss(
                "The box has no copy of MedlinePlus yet (the owner can download it in"
                f" {_SETTINGS})."
            )
        return Miss(f"{_shown(query)} isn't among the box's MedlinePlus topics.")

    return {LOOKUP_MEDICATION: medication, LOOKUP_CONDITION: condition}
