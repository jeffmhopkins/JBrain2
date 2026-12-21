"""Which chat session stored each picture and track, so a child reads only its crew's.

A builder or helper is web-steered, yet an image or track id resolves across the owner's whole
library under owner-only RLS. For a child, a by-id read now reaches only what a child session of
its chat stored, or what jerv handed over (docs/plans/BUILDER_AGENTS_PLAN.md §4.3), which needs
the storing session on the row. `generated_videos` carries it already. NULL (every older row,
and any path that does not stamp it) is never crew-made. It is no foreign key: a turn's session
id is not always a stored chat (a panel or scheduled turn), and a stored picture must never fail
for that; an id whose chat is gone matches no live child, so it stops being crew-made.

Revision ID: 0334
Revises: 0333
Create Date: 2026-12-21
"""

from alembic import op

revision = "0334"
down_revision = "0333"
branch_labels = None
depends_on = None

_TABLES = ("generated_images", "generated_music")


def upgrade() -> None:
    for table in _TABLES:
        op.execute(f"ALTER TABLE app.{table} ADD COLUMN agent_session_id uuid")
        op.execute(
            f"CREATE INDEX ix_{table}_agent_session_id ON app.{table} (agent_session_id)"
            " WHERE agent_session_id IS NOT NULL"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.execute(f"DROP INDEX IF EXISTS app.ix_{table}_agent_session_id")
        op.execute(f"ALTER TABLE app.{table} DROP COLUMN agent_session_id")
