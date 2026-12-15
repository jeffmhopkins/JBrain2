"""A rendered video's full-quality original, kept beside its streaming file.

The `videorender` sidecar re-encodes a render too heavy for a phone to stream (its delivery
pass); the owner asked to keep the render as it came out too, for Download. `source_sha256` is
that original's blob and `source_size_bytes` its size, both NULL when the render was light
enough to stream as is, so the one file is both the stream and the download.

Two more render-outcome columns, so they join the column-level UPDATE grant 0309 gave the
outcome. The table's owner-only policy is row-level and covers them unchanged.

Revision ID: 0313
Revises: 0312
Create Date: 2026-12-15
"""

from alembic import op

revision = "0313"
down_revision = "0312"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.generated_videos"
        " ADD COLUMN source_sha256 text,"
        " ADD COLUMN source_size_bytes bigint,"
        " ADD CONSTRAINT generated_videos_source_whole"
        " CHECK ((source_sha256 IS NULL) = (source_size_bytes IS NULL))"
    )
    op.execute(
        "GRANT UPDATE (source_sha256, source_size_bytes) ON app.generated_videos TO jbrain_app"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE UPDATE (source_sha256, source_size_bytes) ON app.generated_videos FROM jbrain_app"
    )
    op.execute(
        "ALTER TABLE app.generated_videos DROP COLUMN source_size_bytes, DROP COLUMN source_sha256"
    )
