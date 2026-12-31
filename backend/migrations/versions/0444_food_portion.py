"""A whole meal's portion, scaled by the owner (docs/plans/FOOD_TRACKER_PLAN.md F9d).

`food_meals.portion` is how much the owner has scaled every line of the meal by, together, so
the ratio between its foods stays the estimate's: 1 as counted, 1.5 for half as much again.
The sheet shows it and sets it back to 1; a recount of the meal starts it at 1 again. No new
table, so the meals' own RLS policy covers the column.

Revision ID: 0444
Revises: 0443
Create Date: 2026-12-31
"""

from alembic import op

revision = "0444"
down_revision = "0443"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN portion double precision NOT NULL DEFAULT 1"
        " CHECK (portion >= 0.25 AND portion <= 4)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.food_meals DROP COLUMN portion")
