"""A chat the owner starred, for the Chats list's Favorites tab.

The owner, 2027-01-02: "I think I want a slide option to favorite and one more category for
sessions." The row's swipe rail stars or unstars a chat, and the Chats list gathers the starred
ones under their own tab while they stay in Today or Older too. A column on the chat's own row,
so its RLS policy and grant cover it; every chat that exists starts unstarred.

Revision ID: 0448
Revises: 0447
Create Date: 2027-01-02
"""

from alembic import op

revision = "0448"
down_revision = "0447"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN favorite boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN favorite")
