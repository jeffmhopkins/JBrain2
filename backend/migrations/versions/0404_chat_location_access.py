"""A chat's location switch, for Jerv (agent/location_pass.py).

The owner, 2026-12-27: "jerv [should] have access to my location data … the same way that we
have a toggle that we turn on, or an approval for the chat, for once or for the entire chat".
The health statistics pair (0401) copied: `location_access` is the chat's switch, and
`location_once_at` a Just once the next turn has not claimed yet (ten minutes, then ignored).
Columns on the chat's own row, so its existing RLS policy and grant cover both.

Revision ID: 0404
Revises: 0403
Create Date: 2026-12-27
"""

from alembic import op

revision = "0404"
down_revision = "0403"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN location_access boolean NOT NULL DEFAULT false"
    )
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN location_once_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN location_once_at")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN location_access")
