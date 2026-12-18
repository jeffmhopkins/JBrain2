"""YuE2's two columns on `generated_music` (docs/plans/YUE2_MUSIC_PLAN.md Y2, §6).

`finish` is Gufo's `gufo.finish` for a YuE2 track: `complete`, or `truncated` when a token
budget cut the song short (the audio still plays, and the card says it ended early). NULL for
ACE-Step, which has no such notion. `score_abc` is the ABC score YuE2 planned the song from,
kept from the first render so Y3's score view and edit-and-render-again need no backfill.

Both are written once at insert and never updated: the render record stays immutable, so
neither joins the column-level UPDATE grant (0306, 0307, 0313), and the table-level INSERT
grant (0301) already covers new columns. The table's owner-only FORCE RLS policy (0301) covers
them.

Revision ID: 0326
Revises: 0325
Create Date: 2026-12-18
"""

from alembic import op

revision = "0326"
down_revision = "0325"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_music ADD COLUMN finish text")
    op.execute("ALTER TABLE app.generated_music ADD COLUMN score_abc text")


def downgrade() -> None:
    op.execute("ALTER TABLE app.generated_music DROP COLUMN score_abc")
    op.execute("ALTER TABLE app.generated_music DROP COLUMN finish")
