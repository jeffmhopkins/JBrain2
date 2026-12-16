"""jerv's `write_document`: a Markdown document as a chat artifact (owner, 2026-12-16: "the
ability for jerv to make an artifact that is a markdown file").

A document is what the owner keeps, shares or downloads rather than reads once in a reply: a
packing list, a letter, a how-to, meeting notes. The tool stores nothing of its own. The
`markdown_document` view rides the turn's transcript like every other card, so the Artifacts
panel folds it out of the chat it was written in, and writing the same title again shows the
newer version in its place there.

The body renders through the same Markdown component an assistant reply does (no images, links
through `safeHref`), so a document opens no channel a reply doesn't already have.
"""

from __future__ import annotations

from jbrain.agent.contracts import ViewPayload
from jbrain.agent.loop import ToolContext, ToolHandler, ToolOutput

MAX_DOCUMENT_CHARS = 200_000
MAX_TITLE_CHARS = 120


def build_document_handlers() -> dict[str, ToolHandler]:
    async def write_document(arguments: dict, ctx: ToolContext) -> str | ToolOutput:
        title = " ".join(str(arguments.get("title") or "").split())
        markdown = str(arguments.get("markdown") or "").strip()
        if not title or not markdown:
            return "Nothing shown: write_document needs a `title` and the document `markdown`."
        if len(title) > MAX_TITLE_CHARS:
            return f"Nothing shown: keep the `title` under {MAX_TITLE_CHARS} characters."
        if len(markdown) > MAX_DOCUMENT_CHARS:
            return (
                f"Nothing shown: the document is over {MAX_DOCUMENT_CHARS} characters; split or"
                " tighten it."
            )
        words = len(markdown.split())
        view = ViewPayload(
            view="markdown_document",
            surface="inline",
            data={"title": title, "markdown": markdown, "words": words},
        )
        return ToolOutput(
            f"Shown to the owner as the document “{title}” ({words} words); it is in this"
            " chat's Artifacts, where they can share or download it. Don't paste it again: say"
            " in a sentence what it is. To revise it, call write_document again with the same"
            " title and the whole new text.",
            view=view,
            result_brief=title,
        )

    return {"write_document": write_document}
