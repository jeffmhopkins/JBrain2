"""The RPG's character save points: a character's whole state at a moment, to look back on or
revert to (owner, 2026-12-12).

A save point copies what makes the character who they are at that moment: the sheet (stats,
skills, gear log, credits, wounds, training), the story, the portrait and each campaign's log.
Some are taken by the game (before and after a game, after training, healing or a shopping
trip) and some by the owner; a revert first saves the state it replaces, so it can be undone.
`pinned` keeps the owner's own from the cap that drops the oldest automatic ones.

Owner-only with FORCE row-level security, like the roster it copies (0281).

Revision ID: 0293
Revises: 0292
Create Date: 2026-12-12
"""

from alembic import op

revision = "0293"
down_revision = "0292"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.rpg_character_snapshots (
            id bigserial PRIMARY KEY,
            character_id bigint NOT NULL REFERENCES app.rpg_characters(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN (
                'manual', 'game_start', 'game_end', 'training', 'healing', 'shop', 'revert'
            )),
            label text NOT NULL CHECK (length(label) <= 200),
            pinned boolean NOT NULL DEFAULT false,
            campaign_id bigint,
            game_id bigint,
            name text NOT NULL,
            sheet jsonb NOT NULL,
            story jsonb NOT NULL DEFAULT '{}'::jsonb,
            portrait_key text,
            logs jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(logs) = 'object'),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX rpg_character_snapshots_character"
        " ON app.rpg_character_snapshots (character_id, id DESC)"
    )
    op.execute("ALTER TABLE app.rpg_character_snapshots ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.rpg_character_snapshots FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY rpg_character_snapshots_owner ON app.rpg_character_snapshots"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.rpg_character_snapshots TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.rpg_character_snapshots_id_seq TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.rpg_character_snapshots")
