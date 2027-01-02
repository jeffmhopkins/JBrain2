"""The tool catalog: a fixed core of jerv's tools in full, every other tool as one line.

A jerv turn's prompt opens with its persona and every tool's description and schema. By
2026-12-27 that was 98 tools and 79k tokens, most of it the prose of tools a chat rarely
calls: 25 tools made 90% of the calls over two weeks, and 28 were never called. So outside
`CORE` a tool keeps its exact schema, and with it its native, grammar-constrained call, but
its description is one line (`summarize`). The full text is one `tool_explain` call away,
returned as a tool result after the cached prefix (`docs/plans/TOOL_CATALOG_PLAN.md` T3).

The tool list never changes within a chat. Gufo's model is recurrent and resumes only from
a checkpoint before the first difference, so a list that armed tools mid-chat would re-read
the whole prefix on every change (an eval probe whose list differed from the primed one read
60k tokens fresh each time, 20 s). Briefing is decided by the turn's own allowlist instead:
a turn that may call `tool_explain` is sent the catalog, any other gets every description in
full, so no persona loses text it has no way to fetch.

Measured on the box (76 cases × 3, Qwen4 35B-A3B): the full list 204/228 at 79.2k prompt
tokens, this catalog 201/228 at 60.9k. Re-measure through `POST /api/debug/tool-eval` with
`mode: full` beside the default before changing `CORE`.
"""

from __future__ import annotations

from collections.abc import Collection

from jbrain.llm.types import LlmTool

EXPLAIN = "tool_explain"

# The always-full set: the 25 most-called tools of jerv's last two weeks (2026-12-13 to 27,
# `GET /api/debug/tool-usage`), which made 90% of its calls, plus the compute tools, kept in
# full so the model reaches for them rather than doing arithmetic in its head (owner,
# 2026-12-27). A tool moves in or out on usage, with an eval run either side.
CORE: frozenset[str] = frozenset(
    {
        "web_fetch",
        "web_search",
        "news",
        "canvas",
        "run_python",
        "calculate",
        "plan",
        "update_task",
        "generate_image",
        "edit_image",
        "fetch_image",
        "image_search",
        "view_images",
        "check_video",
        "make_video",
        "video_assets",
        "generate_music",
        "pad_read",
        "pad_write",
        "pad_edit",
        "name_artifact",
        "save_file",
        "reminder",
        "spawn_subagent",
        "wait_subagents",
    }
)

# Tools whose description carries a rule the schema cannot: `analyze_stream`'s allowed
# `mode`/`captions` values live in prose because a JSON-Schema enum there crashed the
# gateway's grammar builder. Cutting that prose would remove a validation, not a doc.
CONSTRAINT_CARRIERS: frozenset[str] = frozenset({"analyze_stream"})

# Hand-written one-liners, kept here rather than in the sidecars so wording can be iterated
# against the tool-selection eval without a version bump per pass. Two findings shape them:
# a summary must say WHEN to use the tool, not what it is, and it should use the words the
# owner would type ("as a graph"), not the codebase's ("categorical breakdown"): one line
# scored 1/5, 2/5 and 4/5 on those two axes alone. A tool missing here falls back to its
# first sentence.
AUTHORED: dict[str, str] = {
    "web_search": (
        "Search the web: the general lookup when nothing more specific fits. For current news "
        "use news; for papers, science_search; for photos, image_search."
    ),
    "web_fetch": (
        "Open a specific URL and read what that page says. Never guess or build a URL "
        "yourself, and a search FORM you could not submit is not evidence a record is absent."
    ),
    "analyze_image": (
        "Look at a picture and answer a question about it: 'what's in this photo', "
        "'what does this screenshot show'."
    ),
    "analyze_video": (
        "Watch an attached video and say what it shows and what is said. For the words only, "
        "transcribe is far faster."
    ),
    "canvas": (
        "Draw a figure or a chart, or mark up a photo: 'show me that as a graph', 'put a red "
        "box around this', 'draw me a diagram'."
    ),
    "compare_images": (
        "Put two or more pictures side by side and answer a question: 'what changed', "
        "'which one is better'."
    ),
    "crop_regions": (
        "Cut pieces out of a picture, each returned as its own image: 'crop out every label', "
        "'pull that part out'."
    ),
    "current_location": (
        "Where the owner is right now: 'where am I'. Gives a city name unless asked for more."
    ),
    "nearby_places": (
        "Businesses and amenities near the owner: 'nearest gas station', 'coffee near me', "
        "'is there a Publix close by'."
    ),
    "navigate": (
        "Start Google Maps navigation to the nearest match, no questions: 'navigate to 6 Elm "
        "Street', 'take me to the nearest pharmacy'."
    ),
    "current_time": (
        "The time right now, or the time somewhere else: 'what time is it in Tokyo'. Today's "
        "date is already in your context."
    ),
    "edit_image": (
        "Change a picture you already have: 'make it night', 'remove the car', 'same but in blue'."
    ),
    "external_video": (
        "The owner's analyzed YouTube videos: what one said, show one, or check a channel "
        "for new uploads not analyzed yet."
    ),
    "fetch_image": (
        "Get a picture off the web so you can actually look at it. Needed before looking at "
        "anything online."
    ),
    "save_file": (
        "Keep a picture or file from the web (photo, song, clip, PDF) in the chat to use, or "
        "list the pictures on a web page."
    ),
    "make_pdf": (
        "Make a PDF the owner can keep, print or send: 'make that report a PDF', 'give me this "
        "as a PDF'. Prints a saved research report with its sources, Markdown, or a page."
    ),
    "generate_image": (
        "Make a new picture from a description: 'draw me a', 'generate an image of'. Never "
        "for plotting data."
    ),
    "grab_frame": (
        "Take a screenshot of a video at one moment: 'what's on screen at 4:20', 'grab that frame'."
    ),
    "grokipedia": (
        "Look a topic up in Grokipedia, xAI's encyclopedia: background on a subject, not "
        "current news."
    ),
    "news": (
        "Search the news, or pull today's headlines from trusted feeds by topic: 'what "
        "happened with X', 'latest on Y'. Better than web_search for anything current."
    ),
    "ocr": (
        "Read the exact text off an attached picture or scanned PDF: a screenshot of an error, "
        "a receipt, a scanned page."
    ),
    "read_pdf": ("Read an attached PDF's text by page: pages its note says are not read yet."),
    "portal_search": (
        "Search a state government website by name: 'is X registered in Florida', 'does X "
        "hold a Florida license'."
    ),
    "public_records": (
        "Look a person up in free national records: other names they have used, court cases, "
        "medical licenses, federal actions."
    ),
    "query_server_metrics": (
        "How the server is doing: 'how's the box', 'is it running hot'. CPU, memory, disk, "
        "GPU, fans, temperatures."
    ),
    "read_artifact": (
        "Re-read a page you already fetched this chat, or keep reading a long one from where "
        "you stopped."
    ),
    "remove_external_video": (
        "Ask the owner to confirm deleting one video from their library: 'delete that video'."
    ),
    "remove_research_report": (
        "Ask the owner to confirm deleting one saved report: 'delete that report'."
    ),
    "research_report": (
        "The owner's saved research reports: what one said, build on an earlier one, or show "
        "one as its card."
    ),
    "science_search": (
        "Search papers and studies: 'what does the research say', 'any studies on X'."
    ),
    "image_search": (
        "Find real photos of something on the web: 'show me a picture of a sheepshead', "
        "'get photos of the pier for the video'."
    ),
    "spawn_subagent": (
        "Send several sandboxed helpers to research parts of a question at once, then write "
        "the answer from what they find; a builder among them makes one big page, document "
        "or table from what the desk holds."
    ),
    "wait_subagents": ("Read what the helpers started this turn found, before writing the answer."),
    "check_helpers": (
        "Look in on running helpers (steps, tool calls, time alive) without waiting for them."
    ),
    "stop_helper": "Stop a helper that is off track, looping, or no longer needed.",
    "message_helper": "Send a running helper a correction or more direction mid-run.",
    "transcribe": (
        "Get the words out of an attached voice memo or video: 'what does this say', "
        "'transcribe this'."
    ),
    "weather": (
        "The weather for a place: now, the week ahead, a past date or range ('how hot was it "
        "last July'), or a nearby hurricane or tropical storm."
    ),
    "read_video": (
        "Read back a video made in this chat before changing it: its scenes, captions and "
        "timings. The first step to fix a caption, a cut or a scene in an existing video."
    ),
}


def summarize(tool: LlmTool, cap: int = 130) -> str:
    """The one line mode (b) shows: the authored summary, else the first sentence."""
    authored = AUTHORED.get(tool.name)
    if authored:
        return authored
    flat = " ".join(tool.description.split())
    cut = flat.find(". ")
    if 0 < cut < cap:
        return flat[: cut + 1]
    return flat[:cap].rstrip() + ("…" if len(flat) > cap else "")


def brief(tool: LlmTool) -> LlmTool:
    """`tool` as the catalog lists it: its schema unchanged, its description one line."""
    return LlmTool(name=tool.name, description=summarize(tool), input_schema=tool.input_schema)


def catalog(tools: list[LlmTool], keep: Collection[str] = CORE) -> list[LlmTool]:
    """The list a turn that holds `tool_explain` is sent, in the same order: `keep`, the
    constraint carriers and `tool_explain` itself in full, every other tool briefed."""
    full = frozenset(keep) | CONSTRAINT_CARRIERS | {EXPLAIN}
    return [tool if tool.name in full else brief(tool) for tool in tools]
