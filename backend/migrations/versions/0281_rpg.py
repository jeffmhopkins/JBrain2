"""The sci-fi RPG's store: the character roster, campaigns, games and the GM's hidden notes.

`docs/plans/SCIFI_RPG_PLAN.md` §3a and §8. Characters live outside games (owner, 2026-12-08),
so the roster is its own table and a campaign enrols characters through a join table. A game
is one story in a campaign, kept whole (state and shared transcript) and rewritten as it runs,
never pruned. What a seat must not see (the GM's notes, the NPC roster, plot threads) lives in
rows of its own, so a later share policy can leave it out by row (§3b).

Every table is owner-only with FORCE row-level security, like 0279's drill runs.

Revision ID: 0281
Revises: 0280
Create Date: 2026-12-08
"""

from alembic import op

revision = "0281"
down_revision = "0280"
branch_labels = None
depends_on = None

_TABLES = (
    "rpg_characters",
    "rpg_campaigns",
    "rpg_campaign_characters",
    "rpg_games",
    "rpg_gm_notes",
)
_SERIAL = ("rpg_characters", "rpg_campaigns", "rpg_games", "rpg_gm_notes")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.rpg_characters (
            id bigserial PRIMARY KEY,
            name text NOT NULL CHECK (length(btrim(name)) > 0),
            sheet jsonb NOT NULL,
            story jsonb NOT NULL DEFAULT '{}'::jsonb,
            portrait_key text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.rpg_campaigns (
            id bigserial PRIMARY KEY,
            setting text NOT NULL,
            title text NOT NULL,
            stage text NOT NULL DEFAULT 'early' CHECK (stage IN ('early', 'mid', 'end')),
            state jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.rpg_campaign_characters (
            campaign_id bigint NOT NULL REFERENCES app.rpg_campaigns(id) ON DELETE CASCADE,
            character_id bigint NOT NULL REFERENCES app.rpg_characters(id) ON DELETE CASCADE,
            PRIMARY KEY (campaign_id, character_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.rpg_games (
            id bigserial PRIMARY KEY,
            campaign_id bigint NOT NULL REFERENCES app.rpg_campaigns(id) ON DELETE CASCADE,
            kind text NOT NULL CHECK (kind IN ('starter', 'mid', 'end', 'one_off')),
            title text NOT NULL,
            status text NOT NULL DEFAULT 'setup'
                CHECK (status IN ('setup', 'playing', 'waiting', 'paused', 'done')),
            sessions integer NOT NULL DEFAULT 0 CHECK (sessions >= 0),
            state jsonb NOT NULL DEFAULT '{}'::jsonb,
            transcript jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (id, campaign_id)
        )
        """
    )
    op.execute("CREATE INDEX rpg_games_campaign ON app.rpg_games (campaign_id, id)")
    op.execute(
        """
        CREATE TABLE app.rpg_gm_notes (
            id bigserial PRIMARY KEY,
            campaign_id bigint NOT NULL REFERENCES app.rpg_campaigns(id) ON DELETE CASCADE,
            game_id bigint,
            kind text NOT NULL CHECK (kind IN ('note', 'npc', 'thread')),
            visibility text NOT NULL DEFAULT 'gm' CHECK (visibility IN ('gm', 'table')),
            body jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            -- A note's game must be one of its own campaign's games.
            FOREIGN KEY (game_id, campaign_id) REFERENCES app.rpg_games (id, campaign_id)
                ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX rpg_gm_notes_campaign ON app.rpg_gm_notes (campaign_id, kind)")
    for table in _TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")
    for table in _SERIAL:
        op.execute(f"GRANT USAGE ON SEQUENCE app.{table}_id_seq TO jbrain_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE app.{table}")
