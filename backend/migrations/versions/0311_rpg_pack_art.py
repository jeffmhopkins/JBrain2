"""A setting pack's own art, painted once on the box (docs/plans/RPG_PACK_ART_PLAN.md A2).

`rpg_pack_art` holds one row per picture a pack's `art` block asks for: a mood picture of
the adventure's feel, or one of its places, painted from the book's words. `prompt` is the
whole prompt painted (the house style, the pack's look and the piece's words), so a pack
reloaded with a changed look or changed words repaints only what changed. The WebP lives in
the `rpg-art` blob namespace once `ready`.

A place is the GM's only: it reaches the table only as a scene picture painted from it, and no
route serves these images. Owner-only with FORCE row-level security, like the games (0281).

Revision ID: 0311
Revises: 0310
Create Date: 2026-12-15
"""

from alembic import op

revision = "0311"
down_revision = "0310"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.rpg_pack_art (
            pack text NOT NULL CHECK (length(pack) <= 40),
            kind text NOT NULL CHECK (kind IN ('mood', 'place')),
            piece text NOT NULL CHECK (length(piece) <= 40),
            prompt text NOT NULL CHECK (length(prompt) <= 4000),
            status text NOT NULL DEFAULT 'waiting'
                CHECK (status IN ('waiting', 'ready', 'failed')),
            image_key text,
            reason text CHECK (length(reason) <= 500),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (pack, kind, piece)
        )
        """
    )
    op.execute("ALTER TABLE app.rpg_pack_art ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.rpg_pack_art FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY rpg_pack_art_owner ON app.rpg_pack_art"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.rpg_pack_art TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.rpg_pack_art")
