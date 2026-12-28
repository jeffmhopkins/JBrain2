"""A task's "only if" rule, and a place crossing it is still deciding (tasks/conditions.py).

The owner, 2026-12-27: a place task needs days and times, and "I left tile A" (left behind),
combined freely. `conditions` is the rule tree as JSON; NULL is no rule. `place_pending` holds a
crossing that passed everything but a Tile check, which is only clear a few minutes after the
owner leaves: the tick decides it on a later pass, then clears it.

Revision ID: 0411
Revises: 0410
Create Date: 2026-12-27
"""

from alembic import op

revision = "0411"
down_revision = "0410"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.tasks
            ADD COLUMN conditions jsonb
                CHECK (conditions IS NULL OR jsonb_typeof(conditions) = 'object'),
            ADD COLUMN place_pending jsonb
                CHECK (place_pending IS NULL OR jsonb_typeof(place_pending) = 'object')
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.tasks DROP COLUMN place_pending, DROP COLUMN conditions")
