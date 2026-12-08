"""The RPG's R2 tables: an owner roll's hidden boards, the character intake, and the roll log.

`docs/plans/SCIFI_RPG_PLAN.md` §11, "B's R2 migration". One migration holds what all the
parallel R2-R4 threads need, so no two of them race for the Alembic head.

- `rpg_hidden_rolls` keeps the shuffled faces of an owner roll while the game waits for his
  taps (`engine.HiddenRoll`). It is a table of its own, never a key in the game's state, so no
  game read can carry a face: the faces must stay secret until each tap.
- `rpg_intakes` is the conversation that makes a character (§3a), pruned by its owner after a
  week left alone.
- `rpg_gm_notes.kind` gains `roll_log`, the audit of the engine-RNG rolls persona seats make.

Owner-only with FORCE row-level security, like 0281.

Revision ID: 0282
Revises: 0281
Create Date: 2026-12-08
"""

from alembic import op

revision = "0282"
down_revision = "0281"
branch_labels = None
depends_on = None

_TABLES = ("rpg_hidden_rolls", "rpg_intakes")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.rpg_hidden_rolls (
            id bigserial PRIMARY KEY,
            game_id bigint NOT NULL REFERENCES app.rpg_games(id) ON DELETE CASCADE,
            pending_id text NOT NULL CHECK (length(pending_id) BETWEEN 1 AND 64),
            boards jsonb NOT NULL,
            picked jsonb NOT NULL DEFAULT '[]'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            -- One set of boards per pending roll: a retried choose must not deal a second set.
            UNIQUE (game_id, pending_id)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.rpg_intakes (
            id bigserial PRIMARY KEY,
            messages jsonb NOT NULL DEFAULT '[]'::jsonb,
            proposal jsonb,
            setting text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX rpg_intakes_updated ON app.rpg_intakes (updated_at)")
    for table in _TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")
        op.execute(f"GRANT USAGE ON SEQUENCE app.{table}_id_seq TO jbrain_app")
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread', 'roll_log'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.rpg_gm_notes WHERE kind = 'roll_log'")
    op.execute("ALTER TABLE app.rpg_gm_notes DROP CONSTRAINT rpg_gm_notes_kind_check")
    op.execute(
        "ALTER TABLE app.rpg_gm_notes ADD CONSTRAINT rpg_gm_notes_kind_check"
        " CHECK (kind IN ('note', 'npc', 'thread'))"
    )
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE app.{table}")
