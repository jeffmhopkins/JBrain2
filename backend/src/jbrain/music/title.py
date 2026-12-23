"""A generated track's song title (docs/plans/MUSIC_GEN_PLAN.md, "Titles").

The library used to show a track by the first two clauses of its style caption ("Cheerful kids
song · playful and quirky"), which reads as a genre, not a song (owner, 2026-12-14: "our
auto-generated titles need to be better"). One low-tier one-shot names it from the lyrics, or
from the caption for an instrumental. It runs through the router (rule 1) on the `music.title`
task, which follows the chat model in the small slot. A failure is never the render's failure:
the track keeps its caption-derived fallback and the owner can ask again from Playback."""

from __future__ import annotations

from pathlib import Path

import structlog

from jbrain import model_calls
from jbrain.llm import LlmRouter
from jbrain.llm.promptfile import load_prompt

log = structlog.get_logger()

TASK = "music.title"
_PROMPT = load_prompt(Path(__file__).parents[1] / "agent" / "prompts" / "music_title.prompt")
# A short title plus the model's thinking trace, at the engine's one level (Qwen's full
# thinking unless the owner set it lighter). A cap the trace fills returns no title.
_MAX_TOKENS = 4096
_STYLE_CAP = 600
# The chorus usually sits inside the first verse or two; a whole song is wasted prefill.
_LYRICS_CAP = 1500
# The library's own cap on a name (api/music_render.TITLE_MAX); a stray model can run long.
TITLE_CAP = 120


def clean_title(raw: str) -> str:
    """The model's reply as one plain title: its first non-empty line, any "Title:" label and
    surrounding quotes stripped, whitespace collapsed, control characters dropped, capped."""
    line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
    if line[:6].lower() == "title:":
        line = line[6:].strip()
    line = line.strip("\"'“”‘’*").strip().rstrip(".")
    line = " ".join("".join(ch for ch in line if ch.isprintable()).split())
    return line[:TITLE_CAP].rstrip()


async def suggest_title(router: LlmRouter, *, style: str, lyrics: str, ref: str) -> str:
    """A song title for the track, or "" when the model gave nothing usable."""
    user_text = f"Style caption:\n{' '.join(style.split())[:_STYLE_CAP]}"
    words = lyrics.strip()
    user_text += f"\n\nLyrics:\n{words[:_LYRICS_CAP]}" if words else "\n\nInstrumental: no lyrics."
    with model_calls.about(
        activity=model_calls.JOBS, kind="Song", ref=ref, purpose="Naming a song"
    ):
        result = await router.complete(
            TASK, system=_PROMPT.render(), user_text=user_text, max_tokens=_MAX_TOKENS
        )
    return clean_title(result.text or "")
