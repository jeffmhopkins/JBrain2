"""A counted meal adjusted in words, and the owner's words with an after photo
(docs/plans/FOOD_TRACKER_PLAN.md F9b).

`adjust_text` is the owner's correction of a counted meal ("I used ground turkey, not beef"),
`adjust_status` the pass that recounts its lines from it (`estimating`, `ready`, `failed`;
NULL when never adjusted), kept apart from `status` for the same reason `leftovers_status` is:
a logged meal counts only while `status` is `ready`, and adjusting it must never take it off
the day. `adjust_note` is the model's sentence on what it changed. `after_note` is what the
owner said they ate or left, sent with the after photo and read by the leftovers pass beside
it. No new table, so the meals' own RLS policy covers every column.

Revision ID: 0436
Revises: 0435
Create Date: 2026-12-30
"""

from alembic import op

revision = "0436"
down_revision = "0435"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN adjust_status text"
        " CHECK (adjust_status IN ('estimating', 'ready', 'failed'))"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN adjust_text text"
        " CHECK (char_length(adjust_text) <= 1000)"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN adjust_note text"
        " CHECK (char_length(adjust_note) <= 1000)"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN after_note text"
        " CHECK (char_length(after_note) <= 1000)"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.food_meals DROP COLUMN after_note")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN adjust_note")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN adjust_text")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN adjust_status")
