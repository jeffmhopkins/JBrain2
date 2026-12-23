"""The Watch chat's origin: `watch` admitted by the agent_sessions origin CHECK.

jerv light's talks on the owner's watch land in one rolling "Watch" chat
(docs/plans/WATCH_APP_PLAN.md W1, `api/watch_talk.py`), opened by the voice route as the
owner. Its own origin, not the desk panel's `panel`: the panel's conversation list, the chat
relays and the past-chats search each name the origins they take, and none of them was
written with a watch in mind. It adds no table: which chat is the Watch chat is one owner
setting (`watch_chat`), as the Camera alerts chat's is, so a chat the owner deletes is
simply replaced at the next talk.

Revision ID: 0375
Revises: 0374
Create Date: 2026-12-23
"""

from alembic import op

revision = "0375"
down_revision = "0374"
branch_labels = None
depends_on = None

_BEFORE = "'panel', 'pwa', 'debug', 'tool_review', 'task', 'camera_alert'"


def _origins(allowed: str) -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        f" CHECK (origin IN ({allowed}))"
    )


def upgrade() -> None:
    _origins(_BEFORE + ", 'watch'")


def downgrade() -> None:
    # The chats stay; they only lose the word for where they were begun.
    op.execute("UPDATE app.agent_sessions SET origin = NULL WHERE origin = 'watch'")
    _origins(_BEFORE)
