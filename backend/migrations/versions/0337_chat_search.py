"""Past-chat search: which chats may be found, who may look, and the text to look in.

docs/plans/CHAT_SEARCH_PLAN.md S1. Jerv may search the owner's earlier chats, and only after the
owner approves a pop-up. What decides that is here, not in the tool:

- `agent_sessions.searchable` is the owner's switch. It defaults to false so a new kind of
  session stays out until someone decides it belongs, as `origin` does (0239).
- `app.chat_search_asks` holds each ask and its answer in one row, so an approval can't be
  separated from what was asked. `claimed_run_id` is the one reply an answer started; it has no
  foreign key because it is claimed before that run's row exists.
- Search runs under `chat_search_context`, a non-owner, empty-scope principal whose id is the
  ask's. The three `chat_search` policies below are its only grants: its own ask, the chats
  that ask admits, and their user and assistant turns. The ask is compared as text, never cast,
  so an empty pin fails closed.

A policy's subquery runs under RLS too, so "not a scheduled task's run" can't be written there: it
would read an empty `task_runs` and admit everything. That is why it reads `origin` and
`searchable` off the row itself. The turns policy leans on the same behavior: it asks for the
session row and gets only one the sessions policy admits.

`agent_turns.search_tsv` is filled by a trigger, not generated: `to_tsvector` raises past 1 MB,
and a turn must never fail to save because it could not be indexed. There is no GIN index, since
`@@` is not leakproof and Postgres will not use one under RLS.

The file keeps the number it merged under, as 0337_box_events_prompt_tokens did minutes before it:
CI refuses a revision file that disappears. The revision is 0338.

Revision ID: 0338
Revises: 0337
Create Date: 2026-12-21
"""

from alembic import op

revision = "0338"
down_revision = "0337"
branch_labels = None
depends_on = None

#: Named so the integration suite runs the same statement against seeded rows. The disk-exclusion
#: list names chats that once read wider than `general`; as `settings_store` reads it, a list that
#: is malformed or full means every chat is on it. 0239 already kept task runs, game chats and
#: notes out of the two origins.
BACKFILL_SEARCHABLE = """
    UPDATE app.agent_sessions s SET searchable = true
    WHERE s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
      AND s.origin IN ('pwa', 'panel')
      AND s.domain_scopes <@ ARRAY['general']::text[]
      AND cardinality(s.subject_ids) = 0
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


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN searchable boolean NOT NULL DEFAULT false"
    )
    op.execute(BACKFILL_SEARCHABLE)

    op.execute(
        """
        CREATE TABLE app.chat_search_asks (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            -- The chat that asked. A deleted chat takes its approvals with it.
            session_id uuid NOT NULL REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            words text NOT NULL,
            asked_at timestamptz NOT NULL DEFAULT now(),
            answer text CHECK (answer IN ('once', 'chat', 'no')),
            answered_at timestamptz,
            claimed_run_id uuid,
            ended_at timestamptz,
            CHECK ((answer IS NULL) = (answered_at IS NULL)),
            CHECK (claimed_run_id IS NULL OR answer IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX chat_search_asks_session_idx ON app.chat_search_asks (session_id)")
    # One pop-up waits at a time in a chat.
    op.execute(
        "CREATE UNIQUE INDEX chat_search_asks_waiting_idx ON app.chat_search_asks (session_id)"
        " WHERE answer IS NULL AND ended_at IS NULL"
    )
    op.execute("ALTER TABLE app.chat_search_asks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_search_asks FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY chat_search_asks_owner ON app.chat_search_asks
        FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    # jmolt runs as the owner (0178): it must not read what he asked for, or answer for him.
    op.execute(
        """
        CREATE POLICY chat_search_asks_deny_jmolt ON app.chat_search_asks AS RESTRICTIVE
        USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')
        WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.chat_search_asks TO jbrain_app")
    # Who may ask: only a jerv chat the owner started. The sessions policy can't check it (the
    # asking chat is one it hides), and a policy here that read sessions would recurse into that
    # one, so it is a trigger on the owner's insert.
    op.execute(
        """
        CREATE FUNCTION app.chat_search_ask_check() RETURNS trigger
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
    )
    op.execute(
        """
        CREATE TRIGGER chat_search_ask_check BEFORE INSERT OR UPDATE OF session_id
        ON app.chat_search_asks FOR EACH ROW EXECUTE FUNCTION app.chat_search_ask_check()
        """
    )
    op.execute(
        """
        CREATE POLICY chat_search_asks_pinned ON app.chat_search_asks FOR SELECT
        USING (
            app.auth_ctx() = 'chat_search'
            AND id::text = current_setting('app.principal_id', true)
        )
        """
    )
    op.execute(
        """
        CREATE POLICY agent_sessions_chat_search ON app.agent_sessions FOR SELECT
        USING (
            app.auth_ctx() = 'chat_search'
            AND searchable
            AND agent = 'jerv'
            AND depth = 0
            AND parent_session_id IS NULL
            AND origin IN ('pwa', 'panel')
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
    )
    op.execute(
        """
        CREATE POLICY agent_turns_chat_search ON app.agent_turns FOR SELECT
        USING (
            app.auth_ctx() = 'chat_search'
            AND role IN ('user', 'assistant')
            AND EXISTS (
                SELECT 1 FROM app.agent_sessions s WHERE s.id = app.agent_turns.session_id
            )
        )
        """
    )

    op.execute("ALTER TABLE app.agent_turns ADD COLUMN search_tsv tsvector")
    op.execute(
        """
        CREATE FUNCTION app.agent_turn_search_tsv() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.search_tsv := to_tsvector('pg_catalog.english', left(NEW.content, 200000));
            RETURN NEW;
        EXCEPTION WHEN OTHERS THEN
            NEW.search_tsv := NULL;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER agent_turns_search_tsv BEFORE INSERT OR UPDATE OF content
        ON app.agent_turns FOR EACH ROW EXECUTE FUNCTION app.agent_turn_search_tsv()
        """
    )
    # Through the trigger, so a turn that can't be indexed is left NULL here too.
    op.execute("UPDATE app.agent_turns SET content = content")


def downgrade() -> None:
    op.execute("DROP TRIGGER agent_turns_search_tsv ON app.agent_turns")
    op.execute("DROP FUNCTION app.agent_turn_search_tsv()")
    op.execute("DROP POLICY agent_turns_chat_search ON app.agent_turns")
    op.execute("ALTER TABLE app.agent_turns DROP COLUMN search_tsv")
    op.execute("DROP POLICY agent_sessions_chat_search ON app.agent_sessions")
    op.execute("DROP TABLE app.chat_search_asks")
    op.execute("DROP FUNCTION app.chat_search_ask_check()")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN searchable")
