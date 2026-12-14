"""Voiced play (owner, 2026-12-14): the table read aloud, each speaker in a voice of their own.

`rpg_games.voice` is the game's own switch for it, off by default so an old game does not start
talking the next time it is opened. A column rather than a key in `state`, as `pictures` is
(0300): the runner rewrites `state` on every save.

`rpg_campaigns.npc_voices` maps a roster NPC's key to the Kokoro voice they were given the
first time they spoke, so they keep it for the rest of the campaign even if the owner later
changes Vesper's pools. Both tables already carry owner-only FORCE row-level security (0281).

Revision ID: 0301
Revises: 0300
Create Date: 2026-12-14
"""

from alembic import op

revision = "0301"
down_revision = "0300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.rpg_games ADD COLUMN voice boolean NOT NULL DEFAULT false")
    op.execute(
        "ALTER TABLE app.rpg_campaigns ADD COLUMN npc_voices jsonb NOT NULL DEFAULT '{}'::jsonb"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.rpg_campaigns DROP COLUMN npc_voices")
    op.execute("ALTER TABLE app.rpg_games DROP COLUMN voice")
