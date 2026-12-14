"""Seamless loops on `generated_music` (docs/plans/MUSIC_GEN_PLAN.md, M2 and M5).

jerv's `make_loop` stores a loop cut from a rendered track as a row of its own: `loop_bars` is
its length in whole bars (NULL for a plain track) and `source_id` the track it was cut from.
`source_id` carries no foreign key on purpose: a loop is its own audio and outlives the
deletion of the track it came from. The table's owner-only FORCE RLS policy (0301) covers the
new columns; no grant changes.

Revision ID: 0305
Revises: 0304
Create Date: 2026-12-14
"""

from alembic import op

revision = "0305"
down_revision = "0304"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.generated_music
            ADD COLUMN loop_bars integer,
            ADD COLUMN source_id uuid
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.generated_music DROP COLUMN loop_bars, DROP COLUMN source_id")
