"""`cached_tokens` on app.llm_usage: how many of a call's input tokens came from the prompt cache.

The adapter already reads each call's cached count (`prompt_tokens_details.cached_tokens`,
`LlmUsage.cached_tokens`) for the warm keeper and the vitals page, but the usage ledger kept
only input and output, so the AI usage card could not say how much of a lifetime of prefill
the cache saved (owner 2026-12-23). Rows written before this revision read 0: the count was
never stored, and 0 says "none recorded", never a guess.

Revision ID: 0377
Revises: 0376
Create Date: 2026-12-23
"""

from alembic import op

revision = "0377"
down_revision = "0376"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.llm_usage ADD COLUMN cached_tokens integer NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE app.llm_usage DROP COLUMN cached_tokens")
