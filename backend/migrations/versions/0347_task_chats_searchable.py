"""A chat a scheduled task started may search past chats, be found, and be messaged.

Until now every rule about one chat reaching another (0338, 0340, 0342) took only the chats the
owner opened himself, and a task's run left `agent_sessions.origin` empty, as a game chat and a
note conversation do. So in the chat of his morning briefing jerv had no search at all, and no
other chat could find that briefing (owner, 2026-12-22: "I thought I was going to be able to
search chats and ask that chat a question by now"). He replies in those chats like any other.

The runner now stamps `task` on the chat it makes, and the three rules take it. What opens a
search or a message is unchanged: his own words in a `/chat` turn, then his OK. The run itself
has neither. The panel's Recent list names its origins, so task chats stay out of it.

**The backfill** marks the chats of the runs `task_runs` still names, and opens the ones 0338
would have opened. A run whose task was deleted has no row left to tell it by, and stays out.

Revision ID: 0347
Revises: 0346
Create Date: 2026-12-22
"""

from alembic import op

revision = "0347"
down_revision = "0346"
branch_labels = None
depends_on = None

_BEFORE = "('pwa', 'panel')"
_WITH_TASK = "('pwa', 'panel', 'task')"

#: Named so the integration suite runs the same statements against seeded rows.
BACKFILL_ORIGIN = """
    UPDATE app.agent_sessions s SET origin = 'task'
    WHERE s.origin IS NULL AND s.parent_session_id IS NULL
      AND EXISTS (SELECT 1 FROM app.task_runs r WHERE r.session_id = s.id)
"""
#: The disk-exclusion list is read as 0338 read it: it names chats that once read wider than
#: `general`, and one that is malformed or full means every chat is on it. Nothing has written it
#: since #2567 (2026-12-22), and a task chat had no switch to lose, so a chat used since then that
#: carries a replay floor, which a re-scope raises, is taken as once wider. Compaction raises it
#: too; the owner can open such a chat himself.
BACKFILL_SEARCHABLE = """
    UPDATE app.agent_sessions s SET searchable = true
    WHERE s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
      AND s.origin = 'task'
      AND s.domain_scopes <@ ARRAY['general']::text[]
      AND cardinality(s.subject_ids) = 0
      AND (s.replay_floor_seq = 0 OR s.last_active_at < '2026-12-22 00:00+00')
      AND NOT EXISTS (
          SELECT 1 FROM app.settings x
          WHERE x.key = 'llm_kv_conversation_excluded_sessions'
            AND CASE WHEN jsonb_typeof(x.value) <> 'array' THEN true
                     ELSE jsonb_array_length(x.value) >= 20000
                          OR jsonb_path_exists(x.value, '$[*] ? (@.type() != "string")')
                          OR x.value ? s.id::text
                END
      )
"""


def _found_policy(origins: str) -> str:
    return f"""
    CREATE POLICY agent_sessions_chat_search ON app.agent_sessions FOR SELECT
    USING (
        app.auth_ctx() = 'chat_search'
        AND searchable
        AND agent = 'jerv'
        AND depth = 0
        AND parent_session_id IS NULL
        AND origin IN {origins}
        AND domain_scopes <@ ARRAY['general']::text[]
        AND cardinality(subject_ids) = 0
        AND EXISTS (
            SELECT 1 FROM app.chat_search_asks a
            WHERE a.id::text = current_setting('app.principal_id', true)
              AND a.ended_at IS NULL
              AND a.session_id <> app.agent_sessions.id
              AND (
                  a.answer = 'chat'
                  OR (a.answer = 'once' AND a.claimed_run_id IS NOT NULL
                      AND a.answered_at > now() - interval '1 hour')
              )
        )
    )
    """


def _ask_check(origins: str) -> str:
    return f"""
    CREATE OR REPLACE FUNCTION app.chat_search_ask_check() RETURNS trigger
    LANGUAGE plpgsql AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM app.agent_sessions s
            WHERE s.id = NEW.session_id AND s.agent = 'jerv' AND s.depth = 0
              AND s.parent_session_id IS NULL AND s.origin IN {origins}
              AND NOT s.past_chats_never
        ) THEN
            RAISE EXCEPTION 'this chat may not search past chats'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END
    $$
    """


def _pair_ok(origins: str) -> str:
    return f"""
    CREATE OR REPLACE FUNCTION app.chat_relay_pair_ok(from_id uuid, to_id uuid) RETURNS boolean
    LANGUAGE sql STABLE AS $$
        SELECT from_id <> to_id
          AND (SELECT count(*) FROM app.agent_sessions s
               WHERE s.id IN (from_id, to_id)
                 AND s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
                 AND s.origin IN {origins}
                 AND s.domain_scopes <@ ARRAY['general']::text[]
                 AND cardinality(s.subject_ids) = 0) = 2
          AND (SELECT count(*) FROM app.agent_sessions s
               WHERE s.id IN (from_id, to_id) AND s.searchable) = 2
          AND NOT EXISTS (SELECT 1 FROM app.chat_share_links l
                          WHERE l.session_id IN (from_id, to_id) AND l.revoked_at IS NULL)
    $$
    """


def _rules(origins: str) -> None:
    op.execute("DROP POLICY agent_sessions_chat_search ON app.agent_sessions")
    op.execute(_found_policy(origins))
    op.execute(_ask_check(origins))
    op.execute(_pair_ok(origins))


def _allowed_origins(origins: str) -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        f" CHECK (origin IN ({origins}))"
    )


def upgrade() -> None:
    _allowed_origins("'panel', 'pwa', 'debug', 'tool_review', 'task'")
    _rules(_WITH_TASK)
    op.execute(BACKFILL_ORIGIN)
    op.execute(BACKFILL_SEARCHABLE)


def downgrade() -> None:
    _rules(_BEFORE)
    op.execute(
        "UPDATE app.agent_sessions SET origin = NULL, searchable = false WHERE origin = 'task'"
    )
    _allowed_origins("'panel', 'pwa', 'debug', 'tool_review'")
