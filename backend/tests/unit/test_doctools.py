"""`write_document`: a Markdown document as a chat artifact (owner, 2026-12-16)."""

from typing import cast

from jbrain.agent.doctools import MAX_DOCUMENT_CHARS, MAX_TITLE_CHARS, build_document_handlers
from jbrain.agent.loop import ToolContext, ToolOutput

_WRITE = build_document_handlers()["write_document"]
# The handler reads nothing off the context.
_CTX = cast(ToolContext, None)


async def test_shows_the_document_as_its_card() -> None:
    out = await _WRITE(
        {"title": "  Lisbon   packing list ", "markdown": "\n# Packing\n\n- socks\n- hat\n"}, _CTX
    )
    assert isinstance(out, ToolOutput)
    assert out.view is not None
    assert out.view.view == "markdown_document"
    assert out.view.data == {
        "title": "Lisbon packing list",
        "markdown": "# Packing\n\n- socks\n- hat",
        "words": 6,
    }
    assert out.result_brief == "Lisbon packing list"
    # The model is told the owner already has it, so the reply doesn't paste it again.
    assert "Don't paste it again" in out


async def test_refuses_a_missing_title_or_body() -> None:
    for args in ({"title": "x"}, {"markdown": "body"}, {"title": " ", "markdown": " \n "}):
        out = await _WRITE(args, _CTX)
        assert not isinstance(out, ToolOutput)
        assert out.startswith("Nothing shown")


async def test_refuses_an_oversized_title_or_body() -> None:
    long_title = await _WRITE({"title": "t" * (MAX_TITLE_CHARS + 1), "markdown": "x"}, _CTX)
    assert "title" in long_title and not isinstance(long_title, ToolOutput)
    long_body = await _WRITE({"title": "t", "markdown": "x" * (MAX_DOCUMENT_CHARS + 1)}, _CTX)
    assert "over" in long_body and not isinstance(long_body, ToolOutput)
