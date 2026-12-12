"""The RPG's standing facts: what is true right now in a Traveller game, on the referee's sheet.

`rpg_gm_notes.kind` gains `fact`. The referee kept a sealed door sealed and a quoted price quoted
only in a long transcript, and drifted; a fact is a short key and a one-line value, `table` or
`gm` visibility, on its game or kept for the campaign (`TRAVELLER_TABLE_MEMORY_PLAN.md` §2).

The table stays owner-only with FORCE row-level security (0281); this changes one CHECK.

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
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log', 'aside', 'fact'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.rpg_gm_notes WHERE kind = 'fact'")
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log', 'aside'))"
    )
