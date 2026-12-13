"""A model call keeps its output count over time, so its page can graph its decode speed.

The owner asked, on the reimagined Box vitals page, for a selected call to show a graph of its
speed across the call (2026-12-13). A row held only totals, so its page could show one average.
`token_trace` is the running output count the router and the proxies already narrate every two
seconds, kept as `[[ms_since_start, tokens], ...]` (at most a few hundred pairs) instead of
overwritten. It rides the existing owner-only row, so the FORCE RLS on `model_calls` governs it.

Revision ID: 0299
Revises: 0298
Create Date: 2026-12-13
"""

from alembic import op

revision = "0299"
down_revision = "0298"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN token_trace jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_calls DROP COLUMN token_trace")
