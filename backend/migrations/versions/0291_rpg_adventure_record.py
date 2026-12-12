"""The RPG's adventure record: where play stands in a Traveller adventure's book.

`rpg_gm_notes.kind` gains `adventure`. The referee chose a section to read every turn and nothing
kept which had been played, so it framed the same room twice; one GM-only note per chapter now
holds the sections read and done and the clues the crew has found
(`TRAVELLER_TABLE_MEMORY_PLAN.md` §3).

The table stays owner-only with FORCE row-level security (0281); this changes one CHECK.

Revision ID: 0291
Revises: 0290
Create Date: 2026-12-12
"""

from alembic import op

revision = "0291"
down_revision = "0290"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log', 'aside', 'fact', 'adventure'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.rpg_gm_notes WHERE kind = 'adventure'")
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log', 'aside', 'fact'))"
    )
