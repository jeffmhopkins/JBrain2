"""`agent_sessions.origin` may be `debug`: a chat the debug console's turn route made.

`POST /api/debug/agent/turn` runs Jerv turns as the owner for headless measurement
(docs/plans/FIGURE_TOOL_PLAN.md F0/F4). Marking its chats is what lets the route continue only
its own chats, never one of the owner's, and lets the owner tell them apart. The column and
its row-level policies are 0239's; only the allowed values change.

Revision ID: 0308
Revises: 0307
Create Date: 2026-12-14
"""

from alembic import op

revision = "0308"
down_revision = "0307"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        " CHECK (origin IN ('panel', 'pwa', 'debug'))"
    )


def downgrade() -> None:
    # A debug chat is still an ordinary owner chat; it reads as a PWA one once the value goes.
    op.execute("UPDATE app.agent_sessions SET origin = 'pwa' WHERE origin = 'debug'")
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        " CHECK (origin IN ('panel', 'pwa'))"
    )
