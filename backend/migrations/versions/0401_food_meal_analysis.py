"""How a meal's estimate was worked out (docs/plans/FOOD_TRACKER_PLAN.md F8b).

`food_meals.analysis` is the estimate's running account: the vision model's reasoning as it
streams, each food-table lookup and web search it made, and what it settled on. The worker
writes it about once a second while the meal is `estimating`, so the meal sheet can show it
live, and it stays on the meal afterwards. A new estimate starts it empty. Capped at 40,000
characters: a runaway trace is cut by the writer, and the CHECK holds the line.
`food_meals.estimate_run` counts the meal's estimates: Try again on a meal still estimating
starts another, and the job of the earlier one must not write into the new one's account or
lines, so each job reads the run it starts on and its writes check it.

`food_items.ref_source` / `ref_id` / `ref_name` name the food-table row a line was based on
(`usda` or `off`, that table's id, and the row's name as shown then), NULL when the model
estimated from the photo alone. Not a foreign key: the owner can remove or reimport a table,
and the line keeps saying what it was based on. No new table, so the meals' and items' own
RLS policies cover every column.

Revision ID: 0401
Revises: 0400
Create Date: 2026-12-27
"""

from alembic import op

revision = "0401"
down_revision = "0400"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN analysis text NOT NULL DEFAULT ''"
        " CHECK (char_length(analysis) <= 40000)"
    )
    op.execute("ALTER TABLE app.food_meals ADD COLUMN estimate_run integer NOT NULL DEFAULT 0")
    op.execute(
        "ALTER TABLE app.food_items ADD COLUMN ref_source text"
        " CHECK (ref_source IN ('usda', 'off'))"
    )
    op.execute("ALTER TABLE app.food_items ADD COLUMN ref_id text")
    op.execute("ALTER TABLE app.food_items ADD COLUMN ref_name text")
    op.execute(
        "ALTER TABLE app.food_items ADD CONSTRAINT food_items_ref_whole CHECK"
        " ((ref_source IS NULL) = (ref_id IS NULL) AND (ref_id IS NULL) = (ref_name IS NULL))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.food_items DROP CONSTRAINT food_items_ref_whole")
    op.execute("ALTER TABLE app.food_items DROP COLUMN ref_name")
    op.execute("ALTER TABLE app.food_items DROP COLUMN ref_id")
    op.execute("ALTER TABLE app.food_items DROP COLUMN ref_source")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN estimate_run")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN analysis")
