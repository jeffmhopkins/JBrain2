"""Sign out every owner browser session made before sign-in went home-only.

Until OWNER_TUNNEL_PLAN.md wave F the owner signed in on the public host, so Cloudflare's edge
carried each of those cookies, and an unbound owner session lives a year. The api now refuses
them from the internet, but one replayed at a moment the box cannot yet tell where a request
came from would still be the owner's. So every owner session bound to no phone ends here; the
phones' bound sessions and intake links are untouched. A browser at home signs in again at the
LAN address.

Downgrade restores nothing: a revoked session stays revoked.

Revision ID: 0418
Revises: 0417
Create Date: 2026-12-28
"""

from alembic import op

revision = "0418"
down_revision = "0417"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE app.device_sessions SET revoked_at = now()
        WHERE revoked_at IS NULL
          AND device_id IS NULL
          AND principal_id IN (SELECT id FROM app.principals WHERE kind = 'owner')
        """
    )


def downgrade() -> None:
    pass
