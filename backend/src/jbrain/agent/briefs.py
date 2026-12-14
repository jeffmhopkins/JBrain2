"""The data/instruction boundary for untrusted text handed to a model.

Tool output that carries outside content (a fetched page, a plan's recorded sources, an
in-game message) is wrapped in `<untrusted_external_data>`, the tag the prompts declare
inert. That only holds if the wrapped text cannot close the envelope itself, so callers
pass it through `neutralize_boundary` first.

(This module once also held the template-bound briefs and feed blocks of
`spawn_subagent`'s feeding waves; both went with the waves in JERV_PLANS_AND_TASKS_PLAN
P4. The tag string must keep matching the pinned clause in the prompts.)
"""

import re

FEED_TAG = "untrusted_external_data"

# Matches an opening OR closing tag, any spacing/casing: wrapped text could otherwise emit
# its own `</untrusted_external_data>` and land its payload as apparent top-level
# instruction (the classic delimiter escape).
_SENTINEL_RE = re.compile(r"<\s*/?\s*" + FEED_TAG + r"\b[^>]*>", re.IGNORECASE)


def neutralize_boundary(text: str) -> str:
    """Defang any data-boundary sentinel in untrusted text so it cannot close the
    envelope it will be wrapped in — the load-bearing anti-break-out step. Replaces every
    `<untrusted_external_data …>` / closing tag (any spacing or casing) with a visible,
    inert marker, so no live delimiter survives."""
    return _SENTINEL_RE.sub("[boundary-token removed]", text)
