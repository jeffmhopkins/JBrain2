"""Each character's campaign log: notes they keep across a campaign's games, in one place.

`rpg_campaign_characters` gains `log`, a JSON array of entries (`at`, `by`, `game`, `text`).
An AI seat adds a line when its character has something to remember and reads the log back
every turn; the owner reads and edits each one from the game screen (owner, 2026-12-12). It
lives on the enrolment row because a log belongs to one character in one campaign.

The table stays owner-only with FORCE row-level security (0281); this adds one column.

Revision ID: 0289
Revises: 0288
Create Date: 2026-12-12
"""

from alembic import op

revision = "0289"
down_revision = "0288"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.rpg_campaign_characters"
        " ADD COLUMN log jsonb NOT NULL DEFAULT '[]'::jsonb"
        " CHECK (jsonb_typeof(log) = 'array')"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.rpg_campaign_characters DROP COLUMN log")
