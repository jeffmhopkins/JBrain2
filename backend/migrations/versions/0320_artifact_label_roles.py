"""`artifact_labels.role` + `source_for` — Final and Source replace the keeper star.

One keeper flag couldn't say whether a thing was the result or a part of it: in the music
video chat the finished video, its song and its eleven approved pictures were all "keepers"
(owner 2026-12-17: "artifact labeling needs two different types"). A label now carries a
role: `final` (the finished piece, the star) or `source` (an approved part a final was built
from, linked to it by `source_for`, the final's artifact key). Everything unlabelled is a
draft. Every keeper becomes a final, its nearest meaning.

`source_for` is a key, not a foreign key: a label's artifact lives in the transcript, so a
final unmarked later leaves its sources pointing at a plain artifact, never at nothing.

Revision ID: 0320
Revises: 0319
Create Date: 2026-12-17
"""

from alembic import op

revision = "0320"
down_revision = "0319"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.artifact_labels
            ADD COLUMN role text NOT NULL DEFAULT ''
                CHECK (role IN ('', 'final', 'source')),
            ADD COLUMN source_for text NOT NULL DEFAULT ''
        """
    )
    op.execute("UPDATE app.artifact_labels SET role = 'final' WHERE keeper")
    op.execute("ALTER TABLE app.artifact_labels DROP COLUMN keeper")


def downgrade() -> None:
    op.execute("ALTER TABLE app.artifact_labels ADD COLUMN keeper boolean NOT NULL DEFAULT false")
    op.execute("UPDATE app.artifact_labels SET keeper = true WHERE role = 'final'")
    # A source alone has no keeper meaning; with no role left it would be an empty row.
    op.execute("DELETE FROM app.artifact_labels WHERE role = 'source' AND name = '' AND note = ''")
    op.execute("ALTER TABLE app.artifact_labels DROP COLUMN source_for, DROP COLUMN role")
