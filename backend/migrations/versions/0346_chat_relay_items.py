"""Linked artifacts on messages between chats (docs/plans/CROSS_CHAT_MESSAGES_PLAN.md §5a, X5a).

An artifact never moves or copies between chats: it stays on the shelf of the chat that made it,
and the other chat gets a link, a row here. `out` rides with the message, to the chat it was
sent; `back` comes with the reply, to the chat that asked. Every by-id reader admits another
chat's item only through a live row here whose message was approved and whose two chats still
pass the rule (`app.chat_relay_link_ok`), checked at each read, so a chat moved out of general
stops resolving what it was lent.

This wave links Read only. `mode = 'edit'` is refused until a kind keeps its prior versions
(X5b), so an edit from another chat can never destroy the original.

Revision ID: 0346
Revises: 0345
Create Date: 2026-12-22
"""

from alembic import op

revision = "0346"
down_revision = "0345"
branch_labels = None
depends_on = None

_CHECK = """
CREATE OR REPLACE FUNCTION app.chat_relay_item_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    parent app.chat_relays%ROWTYPE;
BEGIN
    IF NEW.mode = 'edit' THEN
        RAISE EXCEPTION 'an item can only be linked read only for now'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF TG_OP = 'DELETE' THEN
        -- Only off a card still waiting (the owner's ✕), or with its message: a link that was
        -- live is ended, never deleted, so Unlink stays for good.
        SELECT * INTO parent FROM app.chat_relays WHERE id = OLD.relay_id;
        IF FOUND AND parent.state <> 'waiting' THEN
            RAISE EXCEPTION 'a link can only be ended'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' THEN
        -- Only Unlink, which is for good: what the owner approved never changes after.
        IF (NEW.relay_id, NEW.artifact_key, NEW.title, NEW.kind, NEW.direction, NEW.mode,
            NEW.why, NEW.created_at)
           IS DISTINCT FROM (OLD.relay_id, OLD.artifact_key, OLD.title, OLD.kind,
                             OLD.direction, OLD.mode, OLD.why, OLD.created_at)
           OR OLD.unlinked_at IS NOT NULL OR NEW.unlinked_at IS NULL THEN
            RAISE EXCEPTION 'a link can only be ended'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO parent FROM app.chat_relays WHERE id = NEW.relay_id;
    -- Going out, an item joins the message while it waits on its card, or in the write that
    -- sends it under a grant (`answered_at` is that write's own now()); coming back, only while
    -- the message is read, before its reply is in.
    IF (NEW.direction = 'out' AND NOT (parent.state = 'waiting'
            OR (parent.state = 'sent' AND parent.sent_by = 'grant'
                AND parent.answered_at = now())))
       OR (NEW.direction = 'back' AND parent.state <> 'read') THEN
        RAISE EXCEPTION 'an item can only join a message as it is sent, or its reply'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- One hop, as for the message: a chat lends only its own things, never one it was lent.
    -- A document or report is keyed by its title, not an id, and its words are only ever read
    -- from the chat that holds it, so one of its own under the same title is its own to lend.
    IF NEW.artifact_key NOT LIKE 'doc:%' AND NEW.artifact_key NOT LIKE 'report:%'
       AND EXISTS (
        SELECT 1 FROM app.chat_relay_link_ok(
            CASE WHEN NEW.direction = 'out' THEN parent.from_session_id
                 ELSE parent.to_session_id END,
            NEW.artifact_key)
    ) THEN
        RAISE EXCEPTION 'a chat can only pass on what it made or was given here'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""

_LINK_OK = """
CREATE OR REPLACE FUNCTION app.chat_relay_link_ok(chat uuid, key text)
RETURNS TABLE (maker uuid, mode text)
LANGUAGE sql STABLE AS $$
    SELECT CASE WHEN i.direction = 'out' THEN r.from_session_id ELSE r.to_session_id END,
           i.mode
    FROM app.chat_relay_items i
    JOIN app.chat_relays r ON r.id = i.relay_id
    WHERE i.artifact_key = key AND i.unlinked_at IS NULL
      AND ((i.direction = 'out' AND r.to_session_id = chat
            AND r.state IN ('sent', 'read', 'done'))
        OR (i.direction = 'back' AND r.from_session_id = chat AND r.state = 'done'
            AND r.reply_state IS DISTINCT FROM 'failed'))
      AND app.chat_relay_pair_ok(r.from_session_id, r.to_session_id)
    ORDER BY i.created_at DESC
$$
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_relay_items (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            relay_id uuid NOT NULL REFERENCES app.chat_relays(id) ON DELETE CASCADE,
            artifact_key text NOT NULL CHECK (length(artifact_key) BETWEEN 1 AND 300),
            title text NOT NULL DEFAULT '' CHECK (length(title) <= 200),
            kind text NOT NULL
                CHECK (kind IN ('image', 'audio', 'video', 'document', 'report', 'file')),
            direction text NOT NULL CHECK (direction IN ('out', 'back')),
            mode text NOT NULL DEFAULT 'read' CHECK (mode IN ('read', 'edit')),
            why text NOT NULL DEFAULT '' CHECK (length(why) <= 200),
            created_at timestamptz NOT NULL DEFAULT now(),
            unlinked_at timestamptz,
            UNIQUE (relay_id, artifact_key, direction)
        )
        """
    )
    op.execute("CREATE INDEX chat_relay_items_key_idx ON app.chat_relay_items (artifact_key)")
    op.execute("ALTER TABLE app.chat_relay_items ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_relay_items FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY chat_relay_items_owner ON app.chat_relay_items"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    # jmolt runs as the owner (0178): it must not lend his files to a chat.
    op.execute(
        "CREATE POLICY chat_relay_items_deny_jmolt ON app.chat_relay_items AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.chat_relay_items TO jbrain_app")
    op.execute(_CHECK)
    op.execute(
        "CREATE TRIGGER chat_relay_item_check"
        " BEFORE INSERT OR UPDATE OR DELETE ON app.chat_relay_items"
        " FOR EACH ROW EXECUTE FUNCTION app.chat_relay_item_check()"
    )
    op.execute(_LINK_OK)


def downgrade() -> None:
    op.execute("DROP FUNCTION app.chat_relay_link_ok(uuid, text)")
    op.execute("DROP TABLE app.chat_relay_items")
    op.execute("DROP FUNCTION app.chat_relay_item_check()")
