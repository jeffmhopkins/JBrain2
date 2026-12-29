"""The tool registry: discover `.tool` sidecars, bind each to its handler, and
expose the in-scope tool schemas to the agent loop.

The registry is the single place that knows which tools exist. It validates at
startup (a sidecar without a handler, a handler without a sidecar, or a duplicate
name all fail fast) and answers two questions the loop asks every turn: *which
tools may this session see?* (`schemas_for`, filtered by domain scope — visibility)
and *what runs for this tool call?* (`get`). RLS at the DB layer remains the
actual firewall; visibility is convenience.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jbrain.agent import tool_catalog
from jbrain.agent.chat_message_pass import ASK_BACK, EDIT_LINKED, LINK_BACK
from jbrain.agent.contracts import PermissionClass, ToolSpec
from jbrain.agent.location_pass import LOCATION_TOOLS
from jbrain.agent.toolfile import ToolFile, load_tool
from jbrain.llm import LlmTool

# A handler runs one tool call: it receives the parsed arguments and a context the
# loop supplies (the RLS-scoped session, the principal). The registry stores it
# opaquely — the loop, not the registry, invokes it — so the precise context type
# is the loop's concern (P4.4).
ToolHandler = Callable[..., Awaitable[Any]]

# Tools that must NEVER be absorbed by the `allow=None` knowledge-agent wildcard,
# independent of their permission class — the spawn primitive is opt-in per agent
# (jerv + the research/review children) and must never fall to the curator
# (docs/archive/SUBAGENT_SPAWNING_PLAN.md, review B3). The name is the single source of
# truth; `agents.SPAWN_TOOL` matches it (asserted in tests, kept here to avoid an
# agents→toolregistry import cycle).
#
# Everything AGENT_INGEST_CONVERSATION_PLAN.md adds is here too (its constraint 9: every
# write tool the plan ships joins this set, or the wildcard hands it to the curator on
# every ordinary chat turn).
#
# `prefs_write` is a WRITE tool, and the wildcard would otherwise hand the owner's
# standing instructions to the curator. It IS in an allowlist now —
# `agents.NOTE_INGEST_ON_REPLY_TOOLS`, the D8 set built in W3 — so this line is what
# keeps "the note persona alone reaches it" true. `prefs_read` is here for the other
# reason: `owner_prefs` is the NOTE persona's standing-instruction surface, and offering
# it to curator alongside `memory_read` puts two overlapping memory surfaces in one tool
# union, the contradiction docs/research/agent-ingest/TOOL_SURFACE.md names as the one
# gpt-oss handles worst. It is in no allowlist at all (TOOL_SURFACE Cut #1: the document
# is already in the system prompt), and stays that way deliberately.
#
# `resolve_entity` / `assert_fact` are here for the first reason and a sharper one: they
# are `mutate`-classed GRAPH WRITES bound to one note conversation. Without this line the
# wildcard hands the note-ingestion persona's write verbs to the CURATOR. This is now the
# OUTER lock rather than the inner one: the chat registry used to drop both sidecars, but
# that also made them unreachable on the reply turn D8 allowlists them for, so they are
# bound there (`replytools`) and the allowlist plus this set are what keep them closed.
#
# `ask_owner` is a write too — it records the question and moves the conversation to
# `waiting_on_owner` — but it is here for the note-thread reason rather than the graph
# one: outside a note conversation there is nothing for it to write to, so the wildcard
# would hand the curator a tool whose best outcome is a refusal it wasted a step on.
# Unlike the two graph writes it IS wired into the chat registry, because the owner's
# reply into a note thread arrives as an ordinary /chat turn (D8) — the allowlist, not
# the registry, is what keeps it off every other persona.
#
# `correct_fact` and `merge_entities` are the ON-REPLY writes, and both are here for the
# sharpest version of the first reason. They are wired into the chat registry (the reply
# turn's only registry) and they are `sensitive`-classed, which is documentation and not
# a gate — `outcome_for`/`DEFAULT_OWNER_POLICY` is never consulted by the loop. Without
# this line curator's `allow=None` would absorb a verb that force-supersedes and PINS a
# fact, and one that stages a fold of two identities, on every ordinary chat turn.
NEVER_DEFAULT: frozenset[str] = frozenset(
    {
        "spawn_subagent",
        "wait_subagents",
        "check_helpers",
        "stop_helper",
        "message_helper",
        "ask_jerv",
        "report_progress",
        "tell_helper",
        "work_step",
        "desk_share",
        "desk_handoff",
        "prefs_read",
        "prefs_write",
        "resolve_entity",
        "assert_fact",
        "close_reading",
        "ask_owner",
        "correct_fact",
        "merge_entities",
        # Holding it is what briefs a list (agent/tool_catalog.py), and the catalog's core is
        # jerv's, so a wildcard persona (curator, the wiki editor) must not pick it up.
        "tool_explain",
    }
)


# Tools no loop offers unless the turn reveals them (`AgentLoop.reveal`). `jstream` fronts a
# studio with ~50 tools and hundreds of KB of schema; the owner wants none of it in jerv's
# context unless a message asks for JStream (agent/jstreamtools.py). Hidden by default means
# a background run, a sub-agent or any loop built without a reveal can never see it.
# `jcontrol` (agent/jcontroltools.py) is the owner's private screens: likewise only when asked.
# `desktop` (agent/desktoptools.py) is Jerv's own browser, signed in as the owner: likewise.
# `search_chats` and `message_chat` were here too, offered once the owner's words matched a list of
# phrasings. Too many ways of asking missed it, and a chat that began without them went on denying
# them once offered (owner, 2026-12-22). They are in every jerv turn now; the turn's pass
# (`ToolContext.chat_search`, `.chat_message`), not the offer, decides what they may do. `ask_back`
# and `link_back` only on a turn reading another chat's message.
# `edit_linked` only in a chat another chat lent a document to edit.
ON_REQUEST: frozenset[str] = frozenset(
    {"jstream", "jcontrol", "desktop", ASK_BACK, EDIT_LINKED, LINK_BACK}
)
# Tools whose result is a clip for the model to watch: offered only on a loop told its route
# takes video, or watches a span as pictures (`AgentLoop.see_tool_videos`), since anywhere else
# they could only refuse.
VIDEO_ONLY: frozenset[str] = frozenset({"watch_video"})
# Tools a model that watches video does not get (owner, 2026-12-16): it watches an attached clip
# itself, inline or through watch_video, so analyze_video's stills and separate summary would
# only stand between it and the video.
VIDEO_REPLACED: frozenset[str] = frozenset({"analyze_video"})
# The picture twins of the two above. A model that sees gets `view_images`, which puts a chat
# image back in its own view; the reads that ask a second model to describe or compare images
# are for one that cannot, and their "you cannot see" wording sent Qwen4 to them for pictures
# it could look at itself (owner, 2026-12-16).
# `bot_look` too: the Minecraft bot's picture of its view is no use to a model that can't see
# it, and its one line alone is what `bot_observe` already says.
VISION_ONLY: frozenset[str] = frozenset({"view_images", "bot_look"})
VISION_REPLACED: frozenset[str] = frozenset({"analyze_image", "compare_images"})


def vision_hidden(sees_images: bool) -> frozenset[str]:
    """The picture tools a turn hides, by the same one-rule shape as `video_hidden`."""
    return VISION_REPLACED if sees_images else VISION_ONLY


def video_hidden(watches_video: bool) -> frozenset[str]:
    """The video tools a turn hides: the stand-ins when its model watches video (a clip, or
    the clip's pictures: `LlmRouter.watches_video`), else the tools that need it. One rule, so
    a primed prefix and the turns it serves offer the same list."""
    return VIDEO_REPLACED if watches_video else VIDEO_ONLY


class ToolRegistryError(ValueError):
    """A sidecar lacks a handler, a handler lacks a sidecar, or a tool name is
    duplicated — raised at startup so a misconfigured tool set never serves."""


@dataclass(frozen=True)
class RegisteredTool:
    """A sidecar bound to the handler that runs it."""

    toolfile: ToolFile
    handler: ToolHandler

    @property
    def spec(self) -> ToolSpec:
        return self.toolfile.spec

    @property
    def name(self) -> str:
        return self.toolfile.spec.name

    @property
    def permission(self) -> PermissionClass:
        return self.toolfile.spec.permission

    def as_llm_tool(self) -> LlmTool:
        """The adapter-facing definition: the model reads the description and the
        arguments schema. Any authored call examples are appended to the description so the
        model can copy the exact argument shape — the near-term `tool_guide` (TOOL_CATALOG_PLAN)."""
        description = self.toolfile.description
        if self.toolfile.examples:
            shown = "\n".join(
                f"- {json.dumps(ex, ensure_ascii=False)}" for ex in self.toolfile.examples
            )
            description += f"\n\nExample call(s) — copy this argument shape:\n{shown}"
        return LlmTool(
            name=self.spec.name,
            description=description,
            input_schema=self.spec.params,
        )


def _visible(domains: Sequence[str], scopes: Collection[str]) -> bool:
    """A tool with no declared domains is visible to any session; otherwise the
    session must hold at least one of the tool's domains."""
    return not domains or any(d in scopes for d in domains)


class ToolRegistry:
    """An immutable set of registered tools, queried by the loop."""

    def __init__(self, tools: Sequence[RegisteredTool]):
        by_name: dict[str, RegisteredTool] = {}
        for tool in tools:
            if tool.name in by_name:
                raise ToolRegistryError(f"duplicate tool name: {tool.name!r}")
            by_name[tool.name] = tool
        self._by_name = by_name

    def __contains__(self, name: object) -> bool:
        return name in self._by_name

    def __len__(self) -> int:
        return len(self._by_name)

    def names(self) -> frozenset[str]:
        return frozenset(self._by_name)

    def get(self, name: str) -> RegisteredTool:
        try:
            return self._by_name[name]
        except KeyError:
            raise ToolRegistryError(f"unknown tool: {name!r}") from None

    def _admits(
        self,
        tool: RegisteredTool,
        scopes: Collection[str],
        allow: Collection[str] | None,
        extra: Collection[str] = (),
        hidden: Collection[str] = (),
    ) -> bool:
        """Whether a session holding `scopes` under the agent's `allow` list may use
        this tool. `allow=None` is the default knowledge agent (every in-scope tool
        EXCEPT the opt-in `web` class); a collection names the exact tools the agent
        may call (an empty collection = none). A `web` tool is admitted only when
        explicitly allowlisted, so the Full Brain `curator` never gains arbitrary
        internet access. `extra` is a per-agent grant of otherwise-excluded tools (a
        wildcard agent's `extra_tools`): a name in `extra` is admitted ahead of the
        web/NEVER_DEFAULT rejections, so e.g. curator can hold `ask_owner` without
        widening its wildcard for every other web/spawn tool.
        `hidden` is a per-turn runtime exclusion (a backend the tool needs is down —
        e.g. ComfyUI unreachable hides the image-gen tools) applied ahead of every
        other rule, so an unavailable tool is neither offered nor callable this turn."""
        if tool.name in hidden:
            return False
        if allow is not None and tool.name not in allow:
            return False
        # Jerv's location reads (agent/location_pass.py), named on its closed list past its
        # empty scopes: each handler holds them to the chat's Location switch instead.
        if allow is not None and tool.name in LOCATION_TOOLS:
            return True
        # A per-agent extra grant admits an otherwise-excluded tool AHEAD of the web /
        # NEVER_DEFAULT gates below — but still bounded by domain visibility.
        if tool.name in extra:
            return _visible(tool.spec.domains, scopes)
        # The web class is opt-in: never admitted to the default knowledge agent.
        if allow is None and tool.spec.permission == "web":
            return False
        # Never-default tools (spawn_subagent) are excluded from the `allow=None`
        # wildcard even were they not web-classed, so curator's tools=None can never
        # absorb the spawn primitive (docs/archive/SUBAGENT_SPAWNING_PLAN.md, review B3).
        if allow is None and tool.name in NEVER_DEFAULT:
            return False
        return _visible(tool.spec.domains, scopes)

    def schemas_for(
        self,
        scopes: Collection[str],
        allow: Collection[str] | None = None,
        extra: Collection[str] = (),
        hidden: Collection[str] = (),
    ) -> list[LlmTool]:
        """The adapter tool definitions a session may see — visibility only; RLS at
        the DB layer is the boundary, and `allowed_names` is the dispatch-time gate.
        Stable order so a prompt's tool list does not churn between turns. `hidden`
        names tools a runtime backend outage removes for this turn (see `_admits`).

        On-request tools sort LAST: the warm prefix every chat starts from was primed
        without them, and the template renders the tool list into the prompt's leading
        tokens, so a revealed `jcontrol` slotted in alphabetically diverged mid-list and
        made a hybrid model (which reuses only from a checkpoint before the first
        difference) re-read the whole ~30k-token prefix. After every other tool, all before it
        stays a cache hit.

        A list that holds `tool_explain` is the catalog (`agent/tool_catalog.py`): its core in
        full and every other tool as one line. Keyed to that tool and not to a persona, so a
        turn is briefed only when it can fetch what was cut, and the keeper's prime, a re-read
        and the turn itself, which all come through here, send the same bytes."""
        tools = [
            self._by_name[name].as_llm_tool()
            for name in sorted(self._by_name, key=lambda n: (n in ON_REQUEST, n))
            if self._admits(self._by_name[name], scopes, allow, extra, hidden)
        ]
        if any(t.name == tool_catalog.EXPLAIN for t in tools):
            return tool_catalog.catalog(tools)
        return tools

    def allowed_names(
        self,
        scopes: Collection[str],
        allow: Collection[str] | None = None,
        extra: Collection[str] = (),
        hidden: Collection[str] = (),
    ) -> frozenset[str]:
        """The names a session may actually call — the dispatch-time enforcement of
        the same gate `schemas_for` applies to visibility. The loop checks a tool
        call against THIS, so a model that names a tool it was never offered (a slip
        or an injection) is refused, not run — the allowlist is a boundary, not a
        hint (closes the `curator`-can't-reach-`web` invariant structurally). `hidden`
        matches `schemas_for` so a tool an outage hid is refused, not just unlisted."""
        return frozenset(
            name
            for name, tool in self._by_name.items()
            if self._admits(tool, scopes, allow, extra, hidden)
        )


def load_registry(
    tools_dir: Path,
    handlers: Mapping[str, ToolHandler],
    *,
    optional: Collection[str] = (),
    wrap: Callable[[str, ToolHandler], ToolHandler] | None = None,
) -> ToolRegistry:
    """Load every `.tool` sidecar under `tools_dir` and bind it to its handler.

    Fails (ToolRegistryError) if a sidecar has no handler or a handler has no
    sidecar — the two must match exactly, so a tool can never be advertised to the
    model without code to run it, nor a handler shipped the model cannot reach.

    `optional` names sidecars that may be absent when their feature is unconfigured:
    such a sidecar without a handler is SKIPPED (not loaded) rather than failing,
    so a feature like image generation can be gated off entirely (graceful degrade,
    docs/archive/IMAGE_GEN_PLAN.md). The strict pairing still holds for every other sidecar,
    and a handler still always needs a sidecar.

    `wrap` decorates every bound handler by name (the pad's `pad:<name>` arguments).
    """
    loaded = [load_tool(path) for path in sorted(tools_dir.glob("*.tool"))]
    handler_names = set(handlers)
    optional_set = set(optional)
    # An optional sidecar with no handler is dropped; everything else must pair.
    kept = [
        tf for tf in loaded if tf.spec.name in handler_names or tf.spec.name not in optional_set
    ]
    sidecar_names = {tf.spec.name for tf in kept}
    if missing_handlers := sidecar_names - handler_names:
        raise ToolRegistryError(f"sidecars without handlers: {sorted(missing_handlers)}")
    if missing_sidecars := handler_names - sidecar_names:
        raise ToolRegistryError(f"handlers without sidecars: {sorted(missing_sidecars)}")

    # Duplicate sidecar names (same name in two files) surface in ToolRegistry.
    def bound(name: str) -> ToolHandler:
        return wrap(name, handlers[name]) if wrap is not None else handlers[name]

    return ToolRegistry([RegisteredTool(toolfile=tf, handler=bound(tf.spec.name)) for tf in kept])
