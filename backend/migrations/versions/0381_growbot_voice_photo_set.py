"""GrowBot voices keep several photos, each with its own face print.

docs/plans/FACE_ID_PLAN.md F1b. 0380 kept one photo on the person's row; a face is matched far
more surely against the mean of a few photos (on LFW, three photos instead of one lifted a
person's own fifth-percentile score from 0.50 to 0.60), so photos move to a table of their own,
up to five a person. Any photo 0380 kept moves across as that person's first.

The downgrade can keep only each person's newest photo, so it drops the rest.

Owner-only under RLS like 0379's tables: a photo names a person as closely as a voiceprint.

Revision ID: 0382
Revises: 0381
Create Date: 2026-12-24
"""

from alembic import op

revision = "0382"
down_revision = "0381"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.growbot_voice_photos (
            id bigserial PRIMARY KEY,
            voice_id uuid NOT NULL REFERENCES app.growbot_voices (id) ON DELETE CASCADE,
            photo bytea NOT NULL CHECK (octet_length(photo) BETWEEN 1 AND 400000),
            face_print real[] NOT NULL CHECK (
                array_ndims(face_print) = 1 AND array_length(face_print, 1) = 128
            ),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX growbot_voice_photos_voice ON app.growbot_voice_photos (voice_id)")
    op.execute("ALTER TABLE app.growbot_voice_photos ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.growbot_voice_photos FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY growbot_voice_photos_owner ON app.growbot_voice_photos"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.growbot_voice_photos TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.growbot_voice_photos_id_seq TO jbrain_app")
    op.execute(
        "INSERT INTO app.growbot_voice_photos (voice_id, photo, face_print, created_at)"
        " SELECT id, photo, face_print, photo_at FROM app.growbot_voices WHERE photo IS NOT NULL"
    )
    op.execute(
        "ALTER TABLE app.growbot_voices DROP CONSTRAINT growbot_voices_photo_whole,"
        " DROP COLUMN photo_at, DROP COLUMN face_print, DROP COLUMN photo"
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.growbot_voices
            ADD COLUMN photo bytea CHECK (octet_length(photo) BETWEEN 1 AND 400000),
            ADD COLUMN face_print real[] CHECK (
                array_ndims(face_print) = 1 AND array_length(face_print, 1) = 128
            ),
            ADD COLUMN photo_at timestamptz,
            ADD CONSTRAINT growbot_voices_photo_whole CHECK (
                (photo IS NULL) = (face_print IS NULL) AND (photo IS NULL) = (photo_at IS NULL)
            )
        """
    )
    op.execute(
        "UPDATE app.growbot_voices v SET photo = p.photo, face_print = p.face_print,"
        " photo_at = p.created_at FROM (SELECT DISTINCT ON (voice_id) voice_id, photo,"
        " face_print, created_at FROM app.growbot_voice_photos"
        " ORDER BY voice_id, id DESC) p WHERE p.voice_id = v.id"
    )
    op.execute("DROP TABLE app.growbot_voice_photos")
