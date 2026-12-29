"""jerv's `puppets` and `generate_puppet` tools: the cartoon characters a video can put on
screen talking (docs/plans/PUPPETS_PLAN.md §4).

`puppets` lists them, Tinker Tom and Scout first, then the owner's kept ones, and the day's
drafts when asked. `generate_puppet` draws a new one from words through the same generator
as the Puppets screen and saves it as a draft, so its id goes straight into `make_video`'s
`presenter` or `puppet` recipe without the owner keeping it first. A draft goes a day after
it was drawn; `puppets keep=true` keeps one when the owner says to, which until the Puppets
screen lands (P3) is the only way to keep one. Both return data only:
neither posts a card yet. When one gains a card it comes with a `show` switch, so jerv can
still read the data without putting anything in the chat (the project's rule).

Every failure is a sentence for the model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import structlog

from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput
from jbrain.video import puppet_store, puppets
from jbrain.video.puppet_gen import WORDS_MAX, DrawError, draw
from jbrain.video.puppet_store import PuppetLimit, PuppetRepo, StoredPuppet

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from jbrain.llm import LlmRouter

log = structlog.get_logger(__name__)

OPTIONAL_PUPPET_TOOLS = frozenset({"puppets", "generate_puppet"})
_PROMPT_SHOWN = 160


def _line(puppet: puppets.Puppet, *, kind: str, prompt: str = "") -> str:
    said = f' — drawn from "{prompt[:_PROMPT_SHOWN]}"' if prompt else ""
    return (
        f"- {puppet.name} (id {puppet.key}, {kind}; voice {puppet.voice}, speed"
        f" {puppet.speed:g}, mouth {puppet.mouth.get('style', 'lips')}){said}"
    )


def _stored_line(p: StoredPuppet) -> str:
    return _line(p.puppet, kind="kept" if p.kept else "draft", prompt=p.prompt)


_USE = (
    "Put one in a video by its id: make_video's presenter {puppet: <id>} on slideshow,"
    " parallax or chart_story, recipe puppet with params {puppet: <id>}, or check_video"
    " draft_id with presenter {puppet: <id>} for a hand-written page."
)


def build_puppet_handlers(
    *,
    maker: async_sessionmaker[AsyncSession],
    router: LlmRouter | None,
    repo: PuppetRepo | None = None,
) -> dict[str, ToolHandler]:
    """Both tools, on the box's puppets table; `generate_puppet` only with an LLM router."""
    saved = repo or PuppetRepo(maker)

    async def find(ctx: ToolContext, puppet_id: str) -> StoredPuppet | puppets.Puppet | None:
        built = puppets.builtins().get(puppet_id)
        if built is not None:
            return built
        if not puppets.is_saved_id(puppet_id):
            return None
        return await saved.get(ctx.session, puppet_id)

    async def puppets_tool(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput | str:
        wanted = str(arguments.get("puppet_id") or "").strip()
        keep = arguments.get("keep") is True
        if keep and not wanted:
            return "keep goes with a puppet_id: the draft to keep."
        if keep:
            if wanted in puppets.builtins():
                return f"{puppets.builtins()[wanted].name} is built in and always kept."
            kept = (
                await saved.update(ctx.session, wanted, kept=True)
                if puppets.is_saved_id(wanted)
                else None
            )
            if kept is None:
                return f"There is no saved puppet {wanted!r} to keep; nothing was changed."
            return ToolOutput(
                f"Kept, so it is no longer swept:\n{_stored_line(kept)}",
                result_brief=kept.puppet.name,
            )
        if wanted:
            found = await find(ctx, wanted)
            if found is None:
                return (
                    f"There is no puppet {wanted!r}: give tom, scout or a full id the puppets"
                    " tool listed."
                )
            line = (
                _line(found, kind="built in")
                if isinstance(found, puppets.Puppet)
                else _stored_line(found)
            )
            return ToolOutput(f"{line}\n{_USE}", result_brief="1 puppet")
        drafts = arguments.get("drafts") is True
        mine = await saved.list(ctx.session, drafts=drafts)
        lines = [_line(p, kind="built in") for p in puppets.builtins().values()]
        lines += [_stored_line(p) for p in mine]
        note = (
            " Drafts are swept a day after they were drawn unless kept: when the owner says to"
            " keep one, call puppets with its puppet_id and keep=true."
            if drafts
            else " Pass drafts=true for the day's unkept drawings too."
        )
        return ToolOutput(
            "\n".join(lines) + f"\n{_USE}{note}", result_brief=f"{len(lines)} puppets"
        )

    async def generate_puppet_tool(arguments: dict[str, Any], ctx: ToolContext) -> ToolOutput | str:
        assert router is not None  # registered only with one, below
        words = arguments.get("words")
        if not isinstance(words, str) or not words.strip():
            return "words must say what the puppet should look like and sound like."
        if len(words) > WORDS_MAX:
            return f"words is {len(words)} characters; keep it to {WORDS_MAX} at most."
        base: puppets.Puppet | None = None
        start = str(arguments.get("start_from") or "").strip()
        if start:
            found = await find(ctx, start)
            if found is None:
                return (
                    f"There is no puppet {start!r} to start from: give tom, scout or a full id"
                    " the puppets tool listed. Nothing was drawn."
                )
            base = found if isinstance(found, puppets.Puppet) else found.puppet
        # Checked before the model spends minutes on a drawing that could not be saved.
        if await saved.count(ctx.session) >= puppet_store.MAX_PUPPETS:
            return PuppetLimit.sentence()
        try:
            drawn = await draw(router, words, base=base)
            stored = await saved.add_draft(ctx.session, drawn, words)
        except (DrawError, PuppetLimit) as exc:
            return f"{exc} Nothing was saved."
        except Exception as exc:  # noqa: BLE001 - the router's typed refusals and faults alike
            log.warning("puppets.tool_draw_failed", error=type(exc).__name__)
            return "The model could not draw it; nothing was saved. Try again, or other words."
        return ToolOutput(
            f"Drew a draft puppet:\n{_stored_line(stored)}\n{_USE} It is a draft, swept a day"
            " after it was drawn: ask the owner whether to keep it, and when they say so, call"
            " puppets with its puppet_id and keep=true.",
            result_brief=stored.puppet.name,
        )

    handlers: dict[str, ToolHandler] = {"puppets": puppets_tool}
    if router is not None:
        handlers["generate_puppet"] = generate_puppet_tool
    return handlers
