"""The lyric check on `generated_music` (docs/plans/MUSIC_GEN_PLAN.md, "Lyric check").

After a sung track renders, whisper transcribes it and the lyrics are lined up against what was
heard (music/lyric_check.py). `lyric_check` holds the result: each lyric line's status (sung,
changed or skipped), its times and confidence, the heard words, and the share of lines sung. NULL
until a check runs; a re-check replaces it, so the column joins the column-level UPDATE grant
beside the library's own (0306, 0307) and the render record stays immutable. The table's
owner-only FORCE RLS policy (0301) covers the column.

Revision ID: 0313
Revises: 0312
Create Date: 2026-12-15
"""

from alembic import op

revision = "0313"
down_revision = "0312"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_music ADD COLUMN lyric_check jsonb")
    op.execute("GRANT UPDATE (lyric_check) ON app.generated_music TO jbrain_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (lyric_check) ON app.generated_music FROM jbrain_app")
    op.execute("ALTER TABLE app.generated_music DROP COLUMN lyric_check")
