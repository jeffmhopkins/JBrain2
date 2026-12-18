"""The window a YuE2 part-redo re-rendered, on `generated_music` (docs/plans/YUE2_MUSIC_PLAN.md
Y6, the song page's Versions tab).

A version made by re-rendering one stretch of a song and cutting it in (`music/splice.py`)
records that stretch, in seconds, so the Versions tab can say "Chorus 2 redone" rather than
"a new take". Both NULL for every other row. Written once at insert like `finish` and
`score_abc` (0326): no column-level UPDATE grant, and the table-level INSERT grant and
owner-only FORCE RLS policy (0301) cover them.

A partial index on `source_id` keeps the Versions tab's walk down a song's lineage (each
level a join on `source_id`) off a full table scan.

Revision ID: 0327
Revises: 0326
Create Date: 2026-12-18
"""

from alembic import op

revision = "0327"
down_revision = "0326"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.generated_music
            ADD COLUMN window_start_s double precision,
            ADD COLUMN window_end_s double precision
        """
    )
    op.execute(
        "CREATE INDEX ix_generated_music_source ON app.generated_music (source_id)"
        " WHERE source_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX app.ix_generated_music_source")
    op.execute(
        "ALTER TABLE app.generated_music DROP COLUMN window_start_s, DROP COLUMN window_end_s"
    )
