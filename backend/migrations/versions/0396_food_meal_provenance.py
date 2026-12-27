"""Who proposed a meal (docs/plans/FOOD_TRACKER_PLAN.md F6).

Jerv's `log_food` creates the same held, unapproved meal the PWA's Photo and Type do. A typed
"yes" may approve it only when this chat proposed it on its previous answer, so the meal
records the chat (`proposed_session_id`) and the run that proposed it (`proposed_turn_id`:
the run behind that answer's `agent_turns` row). Both NULL for the PWA's own meals.

The chat is a foreign key that goes NULL with the chat, which leaves such a meal to the tap
alone. The run is not keyed: a run row ages out of the run log, and the id is only ever
compared, never joined. `proposed_by_owner` says whether the proposing turn carried the owner's
own words: a meal a task run, a relay or text alone proposed waits for his tap, never a typed
yes. `favourite_id` names the favourite a meal was made from, so one proposed and then approved
counts as a use of it the moment it is logged. No new table, so the meal's own RLS policy covers
every column.

Revision ID: 0396
Revises: 0395
Create Date: 2026-12-27
"""

from alembic import op

revision = "0396"
down_revision = "0395"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN proposed_session_id uuid"
        " REFERENCES app.agent_sessions(id) ON DELETE SET NULL"
    )
    op.execute("ALTER TABLE app.food_meals ADD COLUMN proposed_turn_id uuid")
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN proposed_by_owner boolean NOT NULL DEFAULT false"
    )
    op.execute(
        "ALTER TABLE app.food_meals ADD COLUMN favourite_id uuid"
        " REFERENCES app.food_favourites(id) ON DELETE SET NULL"
    )
    op.execute(
        "CREATE INDEX food_meals_proposed_idx ON app.food_meals (proposed_session_id)"
        " WHERE proposed_session_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX app.food_meals_proposed_idx")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN favourite_id")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN proposed_by_owner")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN proposed_turn_id")
    op.execute("ALTER TABLE app.food_meals DROP COLUMN proposed_session_id")
