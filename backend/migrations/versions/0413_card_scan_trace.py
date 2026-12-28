"""A card scan's working: each step it took and the model's thinking, kept on its stack
(docs/plans/CARD_VALUES_PLAN.md W3b).

`trace` is a list of steps the scan job writes as it runs, about once a second, so the screen
can show where a scan is and why each card was read as it was; it stays after the scan. A
column on `card_stacks` rather than a table: it is read and written whole, with its stack, and
the stack's own policy already covers it.

`scan_id` names the scan that owns the stack right now: a new one is drawn each time a scan
starts, and the job writes its trace and its result only while it still holds it. A scan taken
over as stuck would otherwise keep writing its steps over the new scan's, once a second.

Revision ID: 0413
Revises: 0412
Create Date: 2026-12-28
"""

from alembic import op

revision = "0413"
down_revision = "0412"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.card_stacks ADD COLUMN trace jsonb NOT NULL DEFAULT '[]'::jsonb"
        " CHECK (jsonb_typeof(trace) = 'array')"
    )
    op.execute(
        "ALTER TABLE app.card_stacks ADD COLUMN scan_id uuid NOT NULL DEFAULT gen_random_uuid()"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.card_stacks DROP COLUMN scan_id")
    op.execute("ALTER TABLE app.card_stacks DROP COLUMN trace")
