"""GrowBot voices get a profile photo, and the face print made from it.

docs/plans/FACE_ID_PLAN.md. A person on the Voices tab may have one photo: the JPEG the PWA
sends (at most 512 px on its long side, so a few tens of KB) and the 128 numbers SFace made of
the face in it (`deploy/rapidocr/server.py` `/faces/prints`). The creature's turns are matched
against the prints, and the photo is shown beside a look when a face is a near miss.

Kept on the person's row, so 0379's owner-only RLS covers them: a photo names a person as
closely as a voiceprint does.

Revision ID: 0380
Revises: 0379
Create Date: 2026-12-24
"""

from alembic import op

revision = "0380"
down_revision = "0379"
branch_labels = None
depends_on = None


def upgrade() -> None:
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


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.growbot_voices DROP CONSTRAINT growbot_voices_photo_whole,"
        " DROP COLUMN photo_at, DROP COLUMN face_print, DROP COLUMN photo"
    )
