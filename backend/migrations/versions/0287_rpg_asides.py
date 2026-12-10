"""The RPG's asides: a player's private question to the GM, and its answer, kept for the GM.

`rpg_gm_notes.kind` gains `aside`. An Ask was answered and forgotten, so when the player then
acted on it ("how would I roll to scan the crate?", then a turn that scans it) the GM ran the
turn without knowing what it had told them (owner, 2026-12-10). Each aside is a note on its
game, read into the GM's next turns and never shown to another seat.

The table stays owner-only with FORCE row-level security (0281); this changes one CHECK.

Revision ID: 0287
Revises: 0286
Create Date: 2026-12-10
"""

from alembic import op

revision = "0287"
down_revision = "0286"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log', 'aside'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.rpg_gm_notes WHERE kind = 'aside'")
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log'))"
    )
