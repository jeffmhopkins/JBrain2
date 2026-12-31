"""A correction's recount waits for the owner's approval (docs/plans/FOOD_TRACKER_PLAN.md F9c).

The adjust pass no longer changes a counted meal by itself: it stores what it would do in
`food_meals.adjust_proposal` (the lines as it read them and the lines it handed back) and sets
`adjust_status` to the new `proposed`. Approving applies it; dismissing drops it and the meal
stays as it was. No new table, so the meals' own RLS policy covers the column.

Revision ID: 0439
Revises: 0438
Create Date: 2026-12-31
"""

from alembic import op

revision = "0439"
down_revision = "0438"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.food_meals ADD COLUMN adjust_proposal jsonb")
    op.execute("ALTER TABLE app.food_meals DROP CONSTRAINT food_meals_adjust_status_check")
    op.execute(
        "ALTER TABLE app.food_meals ADD CONSTRAINT food_meals_adjust_status_check"
        " CHECK (adjust_status IN ('estimating', 'proposed', 'ready', 'failed'))"
    )


def downgrade() -> None:
    # A proposal waiting at the downgrade is dropped, as Dismiss would.
    op.execute(
        "UPDATE app.food_meals SET adjust_status = NULL, adjust_text = NULL, adjust_note = NULL"
        " WHERE adjust_status = 'proposed'"
    )
    op.execute("ALTER TABLE app.food_meals DROP CONSTRAINT food_meals_adjust_status_check")
    op.execute(
        "ALTER TABLE app.food_meals ADD CONSTRAINT food_meals_adjust_status_check"
        " CHECK (adjust_status IN ('estimating', 'ready', 'failed'))"
    )
    op.execute("ALTER TABLE app.food_meals DROP COLUMN adjust_proposal")
