"""A day's heart-rate slices, for the night sheet's line (docs/plans/FOOD_TRACKER_PLAN.md F7).

The phone sends each recent day's five-minute averages with its daily figures, as
`[epoch second, bpm]` pairs. They ride on that day's `heart_daily` row rather than a table of
their own: one day is one row already, the sync replaces a day whole, and the row's RLS policy
(0395) covers the new column. NULL is "never sent", which a sync that reads no slices (a
backfill chunk) leaves as it is.

Revision ID: 0397
Revises: 0396
Create Date: 2026-12-27
"""

from alembic import op

revision = "0397"
down_revision = "0396"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.heart_daily ADD COLUMN samples jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.heart_daily DROP COLUMN samples")
