"""The Music library (docs/plans/MUSIC_GEN_PLAN.md): name, star, tags, and library membership on
`generated_music`.

A track's render record stays immutable; what the owner files it under does not. So the
UPDATE grant is column-level, on exactly the four library columns, and every column that
records what was rendered still refuses an UPDATE.

- `title`: the owner's name for the track; blank means the screen names it from its style.
- `starred`: the owner's favorite mark.
- `tags`: the owner's own labels, lowercased and deduplicated by the API.
- `in_library`: whether the Music library lists it. jerv's chat tracks start outside it, and
  the chat card's Add to library puts one in (owner, 2026-12-14); every existing row was
  already listed, which the default says.

The table's owner-only FORCE RLS policy (0301) covers the new columns and the UPDATE.

Revision ID: 0306
Revises: 0305
Create Date: 2026-12-14
"""

from alembic import op

revision = "0306"
down_revision = "0305"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.generated_music
            ADD COLUMN title text NOT NULL DEFAULT '',
            ADD COLUMN starred boolean NOT NULL DEFAULT false,
            ADD COLUMN tags text[] NOT NULL DEFAULT '{}',
            ADD COLUMN in_library boolean NOT NULL DEFAULT true
        """
    )
    op.execute(
        "GRANT UPDATE (title, starred, tags, in_library) ON app.generated_music TO jbrain_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE UPDATE (title, starred, tags, in_library) ON app.generated_music FROM jbrain_app"
    )
    op.execute(
        """
        ALTER TABLE app.generated_music
            DROP COLUMN title,
            DROP COLUMN starred,
            DROP COLUMN tags,
            DROP COLUMN in_library
        """
    )
