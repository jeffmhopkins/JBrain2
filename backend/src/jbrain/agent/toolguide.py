"""`tool_explain`: the full text of a tool the catalog lists in one line.

The catalog (`agent/tool_catalog.py`) sends most of jerv's tools with a one-line description
and their exact schema. This returns what was cut, the sidecar's description and its example
calls, as a tool result: it lands after the cached prefix, so the prefix never changes. It
only reads: it never runs the tool and never grants one, since dispatch still checks the
turn's allowlist.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from jbrain.agent import tool_catalog
from jbrain.agent.loop import ToolContext, ToolOutput

if TYPE_CHECKING:
    from jbrain.agent.toolregistry import ToolRegistry


class ExplainRef:
    """Late-bound, like `SpawnRef`: the handler reads the very registry it is built into."""

    def __init__(self) -> None:
        self.registry: ToolRegistry | None = None

    async def __call__(self, arguments: dict, ctx: ToolContext) -> str:
        name = str(arguments.get("name") or "").strip()
        # A name outside this turn's tools is answered the same as an unknown one, so the
        # call cannot list what another persona holds.
        if self.registry is None or not name or name not in ctx.agent_tools:
            return f"Refused: no tool named {name!r} is offered in this chat."
        if name == tool_catalog.EXPLAIN:
            return "tool_explain reads one other tool's full instructions; name that tool."
        tool = self.registry.get(name).as_llm_tool()
        params = json.dumps(tool.input_schema, ensure_ascii=False)
        return ToolOutput(
            f"# {name}\n\n{tool.description}\n\nParameters (JSON Schema): {params}",
            result_brief=f"how to use {name}",
        )
