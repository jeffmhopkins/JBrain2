"""Jerv asks another chat, wave X2: the reply comes back, and every move a message makes is
spelled out.

docs/plans/CROSS_CHAT_MESSAGES_PLAN.md X2. When the turn that read a message ends, its answer
is the reply: kept on the row (`reply_text`) and delivered back to the asking chat the same two
ways the message went (a turn of its own when that chat is idle, at its next tool step when it
is mid-reply). `reply_state` follows it: `due` → `read` (by `reply_run_id`) → `done`, or
`failed`.

The trigger now names each move a message may make, so no write can skip the card or the hop
rule by going around `sent`:

    waiting → replaced | declined | sent (by its card)
    sent    → read | taken_back | failed
    read    → sent (a delivery that never started) | done | failed

and a reply is read only while the two chats still pass the rule.

Revision ID: 0343
Revises: 0342
Create Date: 2026-12-22
"""

from alembic import op

revision = "0343"
down_revision = "0342"
branch_labels = None
depends_on = None

_CHECK = """
CREATE OR REPLACE FUNCTION app.chat_relay_check() RETURNS trigger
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
        IF NEW.reply_state IS NOT NULL THEN
            RAISE EXCEPTION 'a message starts with no reply'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    ELSE
        IF NEW.from_session_id <> OLD.from_session_id OR NEW.to_session_id <> OLD.to_session_id
        THEN
            RAISE EXCEPTION 'a message keeps its two chats'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.state <> OLD.state AND NOT (
            (OLD.state = 'waiting' AND NEW.state IN ('replaced', 'declined'))
            OR (OLD.state = 'waiting' AND NEW.state = 'sent' AND NEW.sent_by = 'card')
            OR (OLD.state = 'sent' AND NEW.state IN ('read', 'taken_back', 'failed'))
            OR (OLD.state = 'read' AND NEW.state IN ('sent', 'done', 'failed'))
        ) THEN
            RAISE EXCEPTION 'a message is sent from its card'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.reply_state IS DISTINCT FROM OLD.reply_state AND NOT (
            (OLD.reply_state IS NULL AND NEW.reply_state IN ('due', 'failed'))
            OR (OLD.reply_state = 'due' AND NEW.reply_state IN ('read', 'failed'))
            OR (OLD.reply_state = 'read' AND NEW.reply_state IN ('due', 'done', 'failed'))
        ) THEN
            RAISE EXCEPTION 'a reply goes back once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.reply_state = 'read' AND OLD.reply_state IS DISTINCT FROM 'read'
           AND NOT app.chat_relay_pair_ok(NEW.from_session_id, NEW.to_session_id) THEN
            RAISE EXCEPTION 'these chats may not message each other'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    -- The hop rule, on each draft or grant send and on each card answer. A message to this
    -- chat that is on its way or being read covers the reverse pair as well, and so does a
    -- reply this chat is reading.
    IF (TG_OP = 'INSERT' OR (NEW.state = 'sent' AND OLD.state = 'waiting'))
       AND EXISTS (
           SELECT 1 FROM app.chat_relays r
           WHERE r.id <> NEW.id
             AND ((r.state IN ('sent', 'read') AND r.to_session_id = NEW.from_session_id)
               OR (r.reply_state = 'read' AND r.from_session_id = NEW.from_session_id))
       ) THEN
        RAISE EXCEPTION 'a chat that was asked something may not ask another chat'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""


_CHECK_0342 = """
CREATE OR REPLACE FUNCTION app.chat_relay_check() RETURNS trigger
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


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_relays
            ADD COLUMN reply_text text CHECK (length(reply_text) <= 8000),
            ADD COLUMN reply_state text CHECK (reply_state IN ('due', 'read', 'done', 'failed')),
            ADD COLUMN reply_run_id uuid,
            ADD CONSTRAINT chat_relays_reply_after_done
                CHECK (reply_state IS NULL OR state = 'done'),
            ADD CONSTRAINT chat_relays_reply_has_text
                CHECK (reply_state IS NULL OR reply_state = 'failed' OR reply_text IS NOT NULL)
        """
    )
    op.execute(
        "CREATE INDEX chat_relays_reply_due_idx ON app.chat_relays (asked_at)"
        " WHERE reply_state = 'due'"
    )
    op.execute(_CHECK)
    op.execute("DROP TRIGGER chat_relay_check ON app.chat_relays")
    op.execute(
        """
        CREATE TRIGGER chat_relay_check
        BEFORE INSERT OR UPDATE ON app.chat_relays
        FOR EACH ROW EXECUTE FUNCTION app.chat_relay_check()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER chat_relay_check ON app.chat_relays")
    op.execute(_CHECK_0342)
    op.execute("DROP INDEX app.chat_relays_reply_due_idx")
    op.execute(
        "ALTER TABLE app.chat_relays DROP CONSTRAINT chat_relays_reply_has_text,"
        " DROP CONSTRAINT chat_relays_reply_after_done,"
        " DROP COLUMN reply_run_id, DROP COLUMN reply_state, DROP COLUMN reply_text"
    )
    op.execute(
        """
        CREATE TRIGGER chat_relay_check
        BEFORE INSERT OR UPDATE OF state, from_session_id, to_session_id ON app.chat_relays
        FOR EACH ROW EXECUTE FUNCTION app.chat_relay_check()
        """
    )
