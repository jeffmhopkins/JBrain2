"""Scene pictures for a game: the box paints what the crew sees while the GM plays
(owner, 2026-12-13).

`rpg_pictures` holds one row per picture a game asked for: the transcript line it shows under
(`at`), why it was painted (a new scene, a moment the GM chose, or the owner's ask), the
words the image model was given, and the WebP's blob key once it is painted. Pictures live
beside the game rather than in its transcript, so a render that takes a minute never waits on
the game's lock and the GM's context never carries them. A game's row cascades its pictures.

`rpg_games.pictures` is the game's own switch for them, on by default. It is a column rather
than a key in `state` because the runner rewrites `state` on every save: a toggle there would
wait out the turn in flight, or be lost under it.

Owner-only with FORCE row-level security, like the games it hangs off (0281).

Revision ID: 0300
Revises: 0299
Create Date: 2026-12-13
"""

from alembic import op

revision = "0300"
down_revision = "0299"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.rpg_games ADD COLUMN pictures boolean NOT NULL DEFAULT true")
    op.execute(
        """
        CREATE TABLE app.rpg_pictures (
            id bigserial PRIMARY KEY,
            game_id bigint NOT NULL REFERENCES app.rpg_games(id) ON DELETE CASCADE,
            at integer NOT NULL CHECK (at >= 0),
            source text NOT NULL CHECK (source IN ('scene', 'moment', 'asked')),
            status text NOT NULL DEFAULT 'painting'
                CHECK (status IN ('painting', 'ready', 'failed')),
            prompt text NOT NULL CHECK (length(prompt) <= 2000),
            image_key text,
            reason text CHECK (length(reason) <= 500),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX rpg_pictures_game ON app.rpg_pictures (game_id, id)")
    op.execute("ALTER TABLE app.rpg_pictures ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.rpg_pictures FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY rpg_pictures_owner ON app.rpg_pictures"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.rpg_pictures TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.rpg_pictures_id_seq TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.rpg_pictures")
    op.execute("ALTER TABLE app.rpg_games DROP COLUMN pictures")
