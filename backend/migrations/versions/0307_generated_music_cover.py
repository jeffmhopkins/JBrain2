"""Cover art on `generated_music` (docs/plans/MUSIC_GEN_PLAN.md, "Covers").

A track may carry one cover picture the owner asked for: `cover_sha256` is its PNG in the blob
store, NULL until one is made. A new cover replaces the last, so the column is in the
column-level UPDATE grant beside the library's own columns (0306); the render record stays
immutable. The digest is registered in `blob_refs` so no delete frees it while a track holds it.
The table's owner-only FORCE RLS policy (0301) covers the column.

Revision ID: 0307
Revises: 0306
Create Date: 2026-12-14
"""

from alembic import op

revision = "0307"
down_revision = "0306"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.generated_music ADD COLUMN cover_sha256 text")
    op.execute("GRANT UPDATE (cover_sha256) ON app.generated_music TO jbrain_app")


def downgrade() -> None:
    op.execute("REVOKE UPDATE (cover_sha256) ON app.generated_music FROM jbrain_app")
    op.execute("ALTER TABLE app.generated_music DROP COLUMN cover_sha256")
