"""Jerv asks another chat: the messages one chat sends another, and the owner's standing OKs.

docs/plans/CROSS_CHAT_MESSAGES_PLAN.md X1. Jerv may send one of the owner's chats a message
from another, and only after the owner approves it on a card or has allowed that pair of chats
for the rest of the conversation. What decides which pairs may talk is here, not in the tool:

- `app.chat_relays` holds each message, its answer and where its delivery stands, in one row, so
  an approval can't be separated from the words it approved.
- `app.chat_relay_grants` is an Allow for rest of chat, for one pair (from this chat to that).
- `app.chat_relay_pair_ok` is the rule both tables' triggers apply: two of the owner's own jerv
  chats from the app or the panel, reading nothing past `general`, about no subject, both open to
  search, and neither with a live public link. Both sides must be searchable because a chat that
  was ever scoped past `general` is closed to search for good (`session._unsearchable_past`):
  what it read must not be written into a chat that search can surface. The rule is checked again
  on every move to `sent` or `read`, so a chat re-scoped, closed to search or given a link while a
  message waits stops it there, and a change to a chat that fails the rule ends its grants.
- A send needs its card or a live grant: a row is born `waiting`, or `sent` by `grant` with the
  pair's grant live, and only a card answer moves `waiting` to `sent`.
- One hop: a chat that is the asked side of a live message may not message anyone, checked on
  each draft and again when its card is answered.

The triggers run as the invoker: only the owner can write these rows (jmolt is refused), and the
owner reads every session. A policy that read sessions from here would recurse into the search
policy that reads the asks, which is why the rule is a trigger, as `chat_search_ask_check` is.

Revision ID: 0342
Revises: 0341
Create Date: 2026-12-22
"""

from alembic import op

revision = "0342"
down_revision = "0341"
branch_labels = None
depends_on = None


def _owner_only(table: str) -> None:
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_owner ON app.{table}"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    # jmolt runs as the owner (0178): it must not send for him, or answer a card.
    op.execute(
        f"CREATE POLICY {table}_deny_jmolt ON app.{table} AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_relays (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            -- A deleted chat takes the messages it sent and got with it.
            from_session_id uuid NOT NULL REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            to_session_id uuid NOT NULL REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            words text NOT NULL CHECK (length(words) BETWEEN 1 AND 4000),
            asked_at timestamptz NOT NULL DEFAULT now(),
            answer text CHECK (answer IN ('once', 'chat', 'no')),
            answered_at timestamptz,
            -- 'card': the owner read it on its card. 'grant': sent under Allow for rest of chat,
            -- never reviewed.
            sent_by text CHECK (sent_by IN ('card', 'grant')),
            state text NOT NULL DEFAULT 'waiting' CHECK (state IN (
                'waiting', 'replaced', 'declined', 'sent', 'taken_back', 'read', 'done', 'failed'
            )),
            -- The claim the delivering turn took it with. No foreign key: it is taken before
            -- that turn's run row exists.
            read_run_id uuid,
            CHECK (from_session_id <> to_session_id),
            CHECK ((answer IS NULL) = (answered_at IS NULL)),
            CHECK (state IN ('waiting', 'replaced') OR answer IS NOT NULL),
            CHECK (state NOT IN ('sent', 'taken_back', 'read', 'done', 'failed')
                   OR answer IN ('once', 'chat')),
            CHECK ((sent_by IS NULL) = (state IN ('waiting', 'replaced', 'declined')))
        )
        """
    )
    op.execute("CREATE INDEX chat_relays_from_idx ON app.chat_relays (from_session_id)")
    op.execute("CREATE INDEX chat_relays_to_idx ON app.chat_relays (to_session_id)")
    op.execute(
        "CREATE INDEX chat_relays_sent_idx ON app.chat_relays (asked_at) WHERE state = 'sent'"
    )
    # One card waits at a time in a chat.
    op.execute(
        "CREATE UNIQUE INDEX chat_relays_waiting_idx ON app.chat_relays (from_session_id)"
        " WHERE state = 'waiting'"
    )
    op.execute(
        """
        CREATE TABLE app.chat_relay_grants (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            from_session_id uuid NOT NULL REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            to_session_id uuid NOT NULL REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            granted_at timestamptz NOT NULL DEFAULT now(),
            ended_at timestamptz,
            CHECK (from_session_id <> to_session_id)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX chat_relay_grants_live_idx"
        " ON app.chat_relay_grants (from_session_id, to_session_id) WHERE ended_at IS NULL"
    )
    op.execute("CREATE INDEX chat_relay_grants_to_idx ON app.chat_relay_grants (to_session_id)")
    for table in ("chat_relays", "chat_relay_grants"):
        _owner_only(table)

    op.execute(
        """
        CREATE FUNCTION app.chat_relay_pair_ok(from_id uuid, to_id uuid) RETURNS boolean
        LANGUAGE sql STABLE AS $$
            SELECT from_id <> to_id
              AND (SELECT count(*) FROM app.agent_sessions s
                   WHERE s.id IN (from_id, to_id)
                     AND s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
                     AND s.origin IN ('pwa', 'panel')
                     AND s.domain_scopes <@ ARRAY['general']::text[]
                     AND cardinality(s.subject_ids) = 0) = 2
              AND (SELECT count(*) FROM app.agent_sessions s
                   WHERE s.id IN (from_id, to_id) AND s.searchable) = 2
              AND NOT EXISTS (SELECT 1 FROM app.chat_share_links l
                              WHERE l.session_id IN (from_id, to_id) AND l.revoked_at IS NULL)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.chat_relay_check() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.state IN ('waiting', 'sent', 'read')
               AND NOT app.chat_relay_pair_ok(NEW.from_session_id, NEW.to_session_id) THEN
                RAISE EXCEPTION 'these chats may not message each other'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF TG_OP = 'INSERT' THEN
                IF NEW.state = 'sent' AND NEW.sent_by = 'grant' THEN
                    -- FOR SHARE waits out a Stop being committed, then sees it.
                    PERFORM 1 FROM app.chat_relay_grants g
                    WHERE g.from_session_id = NEW.from_session_id
                      AND g.to_session_id = NEW.to_session_id AND g.ended_at IS NULL
                    FOR SHARE;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'there is no standing OK for that chat'
                            USING ERRCODE = 'insufficient_privilege';
                    END IF;
                ELSIF NEW.state <> 'waiting' THEN
                    RAISE EXCEPTION 'a message starts on its card'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
            ELSIF NEW.state = 'sent' AND OLD.state <> 'sent' THEN
                -- From its card, or handed back by a delivery that never started.
                IF NOT ((OLD.state = 'waiting' AND NEW.sent_by = 'card') OR OLD.state = 'read')
                THEN
                    RAISE EXCEPTION 'a message is sent from its card'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
            END IF;
            -- The hop rule, on each draft or grant send and on each card answer. A message to
            -- this chat that is on its way or being read covers the reverse pair as well.
            IF (TG_OP = 'INSERT' OR (NEW.state = 'sent' AND OLD.state = 'waiting'))
               AND EXISTS (
                   SELECT 1 FROM app.chat_relays r
                   WHERE r.state IN ('sent', 'read') AND r.id <> NEW.id
                     AND r.to_session_id = NEW.from_session_id
               ) THEN
                RAISE EXCEPTION 'a chat that was asked something may not ask another chat'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER chat_relay_check
        BEFORE INSERT OR UPDATE OF state, from_session_id, to_session_id ON app.chat_relays
        FOR EACH ROW EXECUTE FUNCTION app.chat_relay_check()
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.chat_relay_grant_check() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.ended_at IS NULL
               AND NOT app.chat_relay_pair_ok(NEW.from_session_id, NEW.to_session_id) THEN
                RAISE EXCEPTION 'these chats may not message each other'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER chat_relay_grant_check
        BEFORE INSERT OR UPDATE ON app.chat_relay_grants
        FOR EACH ROW EXECUTE FUNCTION app.chat_relay_grant_check()
        """
    )
    # A chat that stops passing the rule ends its grants then and there, so a grant can't wait out
    # a re-scope and come back when the chat is put back.
    op.execute(
        """
        CREATE FUNCTION app.chat_relay_session_changed() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE app.chat_relay_grants g SET ended_at = now()
            WHERE g.ended_at IS NULL
              AND (g.from_session_id = NEW.id OR g.to_session_id = NEW.id)
              AND NOT app.chat_relay_pair_ok(g.from_session_id, g.to_session_id);
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER chat_relay_session_changed
        AFTER UPDATE OF domain_scopes, subject_ids, searchable, agent, origin ON app.agent_sessions
        FOR EACH ROW EXECUTE FUNCTION app.chat_relay_session_changed()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER chat_relay_session_changed ON app.agent_sessions")
    op.execute("DROP FUNCTION app.chat_relay_session_changed()")
    op.execute("DROP TABLE app.chat_relay_grants")
    op.execute("DROP TABLE app.chat_relays")
    op.execute("DROP FUNCTION app.chat_relay_grant_check()")
    op.execute("DROP FUNCTION app.chat_relay_check()")
    op.execute("DROP FUNCTION app.chat_relay_pair_ok(uuid, uuid)")
