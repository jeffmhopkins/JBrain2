"""On-box music sings (docs/plans/MUSIC_GEN_PLAN.md): lyrics on `generated_music`.

A track now records the lyrics it was rendered with, blank for an instrumental, and the
language they are in, so Reuse and New seed render the same song again. Existing rows were all
instrumental, which the defaults say. The table's owner-only FORCE RLS policy (0301) covers the
new columns; no grant changes.

Revision ID: 0304
Revises: 0303
Create Date: 2026-12-14
"""

from alembic import op

revision = "0304"
down_revision = "0303"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.generated_music
            ADD COLUMN lyrics text NOT NULL DEFAULT '',
            ADD COLUMN language text NOT NULL DEFAULT 'en'
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.generated_music DROP COLUMN lyrics, DROP COLUMN language")
