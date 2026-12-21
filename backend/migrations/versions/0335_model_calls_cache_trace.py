"""A model call keeps the engine's own verdict on its prompt cache.

The owner saw prefill rise after Qwen4 moved to Gufo and asked for a trace of when a
conversation re-reads its prompt and why (2026-12-21). Gufo reports it on every response
(`usage.gufo`: hit or miss, the miss reason, how far the prompt matched, the deepest usable
checkpoint, what it restored); `cache_verdict.from_usage` keeps an allowlisted copy here. It
rides the existing owner-only row, so the FORCE RLS on `model_calls` governs it.

Revision ID: 0335
Revises: 0334
Create Date: 2026-12-21
"""

from alembic import op

revision = "0335"
down_revision = "0334"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN cache_trace jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_calls DROP COLUMN cache_trace")
