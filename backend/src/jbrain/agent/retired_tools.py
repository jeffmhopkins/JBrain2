"""Tools folded into others (TOOL_CATALOG_PLAN.md §11 T1), and what replaces each.

A saved task's prompt or an old chat can still name a retired tool, and the model may call it.
The call is refused as before; the refusal names the replacement so the next round can make the
right call instead of guessing or giving up."""

from __future__ import annotations

from collections.abc import Collection

# old name -> (the tool that replaces it, how to call it)
RETIRED: dict[str, tuple[str, str]] = {
    "weather_history": ("weather", "`weather` with `when: past`"),
    "hurricane": ("weather", "`weather` with `when: storm`"),
    "news_search": ("news", "`news` with a `query`"),
    "news_feed": ("news", "`news` with a `category`"),
    "show_research_report": ("research_report", "`research_report` with `action: show`"),
    "show_external_video": ("external_video", "`external_video` with `action: show`"),
    "check_channel": ("external_video", "`external_video` with `action: channel`"),
    "sdr_listen": ("radio", "`radio` with `action: listen`"),
    "sdr_stop": ("radio", "`radio` with `action: stop`"),
    "sdr_aprs_logging": ("radio", "`radio` with `action: aprs_on` or `aprs_off`"),
    "read_plan": ("plan", "`plan` with no `tasks`"),
    "task_note": ("update_task", "`update_task` with a `note`"),
}


def refusal(name: str, allowed: Collection[str]) -> str:
    """The refusal text for a call to a tool not offered. Names the replacement only when the
    caller holds it, so a persona never learns of a tool it cannot use."""
    base = f"tool not available: {name}"
    hit = RETIRED.get(name)
    if hit is None or hit[0] not in allowed:
        return base
    return f"{base}. It was folded into {hit[1]}; call that instead."
