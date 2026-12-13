"""Model calls say what they are, and how fast they ran: the reimagined Box vitals page.

The page listed a twelve-minute "assistant turn" under a GPU at 96% beside "No agent turns":
a dozen features share the `agent.turn` task, so the label could not say which one ran, and
nothing on a row said which chat, campaign or Coder session it was for, or how fast it read
and wrote (owner, 2026-12-13). Each row now carries:

- `activity`, `kind`, `subject`, `ref`, `purpose`: the feature it served, what kind of work,
  the thing it belongs to, a link the page opens, and why it ran (jbrain.model_calls.about);
- `input_tokens`, `cached_tokens`, `output_tokens`, `first_token_at`, `prompt_ms`,
  `decode_ms`: what the server reported, from which the page derives prefill and decode
  speed; `live_tokens` is a running call's output so far, cleared when it settles.

Retention goes from a day to thirty (the page's widest range is seven days). The existing
start-time index serves the wider reads; no new index.

Revision ID: 0296
Revises: 0295
Create Date: 2026-12-13
"""

from alembic import op

revision = "0296"
down_revision = "0295"
branch_labels = None
depends_on = None

_TEXT = ("activity", "kind", "subject", "ref", "purpose")
_NUMBERS = (
    ("input_tokens", "integer"),
    ("cached_tokens", "integer"),
    ("output_tokens", "integer"),
    ("live_tokens", "integer"),
    ("first_token_at", "timestamptz"),
    ("prompt_ms", "double precision"),
    ("decode_ms", "double precision"),
)


def upgrade() -> None:
    for name in _TEXT:
        op.execute(f"ALTER TABLE app.model_calls ADD COLUMN {name} text NOT NULL DEFAULT ''")
    for name, kind in _NUMBERS:
        op.execute(f"ALTER TABLE app.model_calls ADD COLUMN {name} {kind}")


def downgrade() -> None:
    for name, _kind in reversed(_NUMBERS):
        op.execute(f"ALTER TABLE app.model_calls DROP COLUMN {name}")
    for name in reversed(_TEXT):
        op.execute(f"ALTER TABLE app.model_calls DROP COLUMN {name}")
