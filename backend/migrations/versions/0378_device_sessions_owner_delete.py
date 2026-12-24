"""Let the owner delete a tracker's login sessions, so deleting the tracker can finish.

`app.device_sessions` was created with SELECT/INSERT/UPDATE policies and grants only. A
tracker that once signed in through the PWA with its device key keeps that session row,
and the row's `principal_id` (no ON DELETE) pins the key principal, so the owner's Delete
on that tracker failed on the FK every time (owner 2026-12-24). Narrow on purpose: the
owner may delete only sessions that belong to a device key, never an owner or other
session, so this can't be used to sign anyone else out, and the full owner only
(`is_full_owner`): a narrowed agent session keeps owner identity but never this.

Revision ID: 0378
Revises: 0377
Create Date: 2026-12-24
"""

from alembic import op

revision = "0378"
down_revision = "0377"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("GRANT DELETE ON app.device_sessions TO jbrain_app")
    op.execute(
        """
        CREATE POLICY device_sessions_delete_device_key ON app.device_sessions FOR DELETE
        USING (
            app.is_full_owner()
            AND EXISTS (
                SELECT 1 FROM app.principals p
                WHERE p.id = device_sessions.principal_id AND p.kind = 'device_key'
            )
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY device_sessions_delete_device_key ON app.device_sessions")
    op.execute("REVOKE DELETE ON app.device_sessions FROM jbrain_app")
