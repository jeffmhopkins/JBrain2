"""A chat's own retention, and the owner's Never for past-chat search.

docs/archive/CHAT_PANEL_TABS_PLAN.md W2. The chat panel's Settings tab sets both.

- `retention_days`: how long after its last message the chat is kept. NULL is forever, which is
  what every chat that exists gets, so this migration archives or deletes nothing: only a policy
  the owner sets later can. The values are the Settings choices, held to them by a CHECK.
- `retention_action`: what happens when that time runs out, archive or delete.
- `kept_from`: when the clock last restarted without a message (a policy set, an unarchive). The
  time counts from the later of this and `last_active_at`, so picking 7 days for a chat idle a year
  doesn't delete it within the hour, and an unarchived chat isn't archived again at once.
- `past_chats_never`: jerv may not ask to search past chats from this chat. The ask trigger
  0338 added (file 0337_chat_search.py) reads it too, so the rule holds in the database and not
  only in `may_ask`.

New columns on a table whose owner-only policy is row-level and whose grants are table-level, so
both cover them unchanged.

Revision ID: 0340
Revises: 0339
Create Date: 2026-12-22
"""

from alembic import op

revision = "0340"
down_revision = "0339"
branch_labels = None
depends_on = None

_CHECK_WITH_NEVER = """
    CREATE OR REPLACE FUNCTION app.chat_search_ask_check() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM app.agent_sessions s
            WHERE s.id = NEW.session_id AND s.agent = 'jerv' AND s.depth = 0
              AND s.parent_session_id IS NULL AND s.origin IN ('pwa', 'panel')
              AND NOT s.past_chats_never
        ) THEN
            RAISE EXCEPTION 'this chat may not search past chats'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END
    $$
"""

_CHECK_0338 = """
    CREATE OR REPLACE FUNCTION app.chat_search_ask_check() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM app.agent_sessions s
            WHERE s.id = NEW.session_id AND s.agent = 'jerv' AND s.depth = 0
              AND s.parent_session_id IS NULL AND s.origin IN ('pwa', 'panel')
        ) THEN
            RAISE EXCEPTION 'this chat may not search past chats'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END
    $$
"""


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.agent_sessions
            ADD COLUMN retention_days integer
                CHECK (retention_days IS NULL OR retention_days IN (7, 30, 90, 365)),
            ADD COLUMN retention_action text NOT NULL DEFAULT 'archive'
                CHECK (retention_action IN ('archive', 'delete')),
            ADD COLUMN kept_from timestamptz,
            ADD COLUMN past_chats_never boolean NOT NULL DEFAULT false
        """
    )
    op.execute(_CHECK_WITH_NEVER)


def downgrade() -> None:
    op.execute(_CHECK_0338)
    op.execute(
        """
        ALTER TABLE app.agent_sessions
            DROP COLUMN past_chats_never,
            DROP COLUMN kept_from,
            DROP COLUMN retention_action,
            DROP COLUMN retention_days
        """
    )
