"""A chat's health statistics switch (docs/plans/FOOD_TRACKER_PLAN.md, "Health statistics per
chat").

The owner, 2026-12-27: "a toggle in session settings for health statistics, default off, but if
I ask about it, presents me with an approval card with just once/all chat". `health_stats` is the
chat's switch: on, its turns may read the tracker's food, weight, sleep and heart-rate tools.
`health_once_at` is a *Just once* the owner tapped and the next turn has not claimed yet: the
reply the app starts claims it (clears it) and reads, and a pass nobody claims within ten minutes
is ignored. Columns on the chat's own row, so its existing RLS policy and grant cover both.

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
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN health_stats boolean NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN health_once_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN health_once_at")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN health_stats")
