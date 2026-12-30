"""A meal's after photo: what was left on the plate (docs/plans/FOOD_TRACKER_PLAN.md F9).

The owner photographs the plate before eating, and when they don't finish it, again after.
`food_meals.after_photo_attachment_id` is that second picture, an attachment on the meal's
own note like the others (so it is searched, purged and moved with it), held apart from the
before pictures the estimate counts from. `leftovers_status` is the leftovers pass over it
(`estimating`, `ready`, `failed`; NULL with no after photo), kept apart from the meal's own
`status` because a logged meal counts only while that is `ready`, and working out what was
left must never take it off the day. `leftovers_note` is the model's sentence on what it saw
left.

Each line keeps what was served: `food_items.served_*` hold the line's amounts as plated and
`left_share` the part of it left (0 to 1), while the line's own columns stay what was eaten,
so every total, trend and tool that sums them counts the meal as eaten without knowing about
leftovers. All NULL for a line no after photo touched; an owner's fix to a scaled line keeps
what was served and moves the share left to match. No new table, so the meals' and items' own
RLS policies cover every column.

Revision ID: 0430
Revises: 0429
Create Date: 2026-12-30
"""

from alembic import op

revision = "0430"
down_revision = "0429"
branch_labels = None
depends_on = None

_SERVED = ("served_grams", "served_kcal", "served_protein_g", "served_carbs_g", "served_fat_g")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN after_photo_attachment_id uuid"
        " REFERENCES app.attachments(id) ON DELETE SET NULL"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN leftovers_status text"
        " CHECK (leftovers_status IN ('estimating', 'ready', 'failed'))"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN leftovers_note text"
        " CHECK (char_length(leftovers_note) <= 1000)"
    )
    for column in _SERVED:
        op.execute(f"ALTER TABLE app.food_items ADD COLUMN {column} double precision")
    op.execute(
        "ALTER TABLE app.food_items ADD COLUMN left_share double precision"
        " CHECK (left_share >= 0 AND left_share <= 1)"
    )
    op.execute(
        "ALTER TABLE app.food_items ADD CONSTRAINT food_items_served_whole CHECK ("
        + " AND ".join(f"({c} IS NULL) = (left_share IS NULL)" for c in _SERVED)
        + ")"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.food_items DROP CONSTRAINT food_items_served_whole")
    op.execute("ALTER TABLE app.food_items DROP COLUMN left_share")
    for column in reversed(_SERVED):
        op.execute(f"ALTER TABLE app.food_items DROP COLUMN {column}")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN leftovers_note")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN leftovers_status")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN after_photo_attachment_id")
