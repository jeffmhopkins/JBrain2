"""`turn_attachments.shelved` — a file the owner put on a chat's shelf without sending it.

A file added from the Artifacts tab is stored like any chat upload, but jerv is told only its
name, kind and size, on the next turn, and reaches the bytes by its `att:` key with a tool
(cast it, trim it). The flag is what keeps it out of everything that would load it into the
conversation: the turn's attachment conversion, the carried images and clips, and the
history's media references. Until that turn is recorded the row has no `turn_id`, which is how
the shelf lists what jerv has not been told about yet. Rides the table's existing RLS policies.

Revision ID: 0349
Revises: 0348
Create Date: 2026-12-22
"""

from alembic import op

revision = "0349"
down_revision = "0348"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.turn_attachments ADD COLUMN shelved boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE app.turn_attachments DROP COLUMN shelved")
