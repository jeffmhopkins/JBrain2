"""Jerv asks another chat, wave X4: the asked chat may ask a question back.

docs/plans/CROSS_CHAT_MESSAGES_PLAN.md §6 and X4. The chat reading a message may ask the owner
one question at a time about it (`ask_back`), at most 3 per message. The question shows in the
asking chat, where the owner answers it, and his answer starts the asked chat's next turn on the
same message, which stays `read` (still live, so it still bars a hop) until a turn ends without
asking.

A question is its own row, not a message: it never reaches a third chat, and no hop rule needs
an exception for it. The trigger holds its moves:

    waiting  → answered (his words, or `passed`: go on without) | failed
    answered → delivered (a turn on its message opened) | failed

and a question is asked only by the run reading its message, while both chats pass the rule.

Revision ID: 0348
Revises: 0347
Create Date: 2026-12-22
"""

from alembic import op

revision = "0348"
down_revision = "0347"
branch_labels = None
depends_on = None

MAX_PER_MESSAGE = 3

_CHECK = f"""
CREATE OR REPLACE FUNCTION app.chat_relay_question_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    parent app.chat_relays%ROWTYPE;
BEGIN
    -- Locked first, so every check below reads the message as it stands, and two asks at once
    -- take turns.
    SELECT * INTO parent FROM app.chat_relays WHERE id = NEW.relay_id FOR UPDATE;
    IF TG_OP = 'INSERT' THEN
        IF NEW.state <> 'waiting' OR NEW.answer IS NOT NULL OR NEW.passed
           OR NEW.shown_at IS NOT NULL OR NEW.answered_at IS NOT NULL THEN
            RAISE EXCEPTION 'a question starts unanswered'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        -- Only the run reading the message asks, and only while it reads it.
        IF parent.state IS DISTINCT FROM 'read'
           OR parent.read_run_id IS DISTINCT FROM NEW.asked_run_id THEN
            RAISE EXCEPTION 'only the turn reading a message can ask about it'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        -- One open at a time, and a few in all: past that, the chat does its best and says so.
        IF EXISTS (SELECT 1 FROM app.chat_relay_questions q
                   WHERE q.relay_id = NEW.relay_id AND q.state IN ('waiting', 'answered'))
           OR (SELECT count(*) FROM app.chat_relay_questions q
               WHERE q.relay_id = NEW.relay_id) >= {MAX_PER_MESSAGE} THEN
            RAISE EXCEPTION 'that chat already asked what it may about this message'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    ELSE
        IF (NEW.relay_id, NEW.question, NEW.options, NEW.asked_run_id, NEW.created_at)
           IS DISTINCT FROM (OLD.relay_id, OLD.question, OLD.options, OLD.asked_run_id,
                             OLD.created_at)
           OR (OLD.shown_at IS NOT NULL AND NEW.shown_at IS DISTINCT FROM OLD.shown_at) THEN
            RAISE EXCEPTION 'a question is asked once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.state <> OLD.state AND NOT (
            (OLD.state = 'waiting' AND NEW.state IN ('answered', 'failed'))
            OR (OLD.state = 'answered' AND NEW.state IN ('delivered', 'failed'))
        ) THEN
            RAISE EXCEPTION 'a question is answered once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF (NEW.answer IS DISTINCT FROM OLD.answer OR NEW.passed <> OLD.passed
            OR NEW.answered_at IS DISTINCT FROM OLD.answered_at)
           AND NOT (OLD.state = 'waiting' AND NEW.state = 'answered') THEN
            RAISE EXCEPTION 'a question is answered once'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    -- Asked, answered and delivered only while the message is live and both chats pass.
    IF NEW.state IN ('waiting', 'answered', 'delivered')
       AND (TG_OP = 'INSERT' OR NEW.state <> OLD.state) THEN
        IF parent.state IS DISTINCT FROM 'read' THEN
            RAISE EXCEPTION 'that message is no longer being read'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NOT app.chat_relay_pair_ok(parent.from_session_id, parent.to_session_id) THEN
            RAISE EXCEPTION 'these chats may not message each other'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_relay_questions (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            relay_id uuid NOT NULL REFERENCES app.chat_relays(id) ON DELETE CASCADE,
            question text NOT NULL CHECK (length(question) BETWEEN 1 AND 500),
            options text[] NOT NULL DEFAULT '{}'
                CHECK (cardinality(options) <= 4 AND length(array_to_string(options, '')) <= 400),
            asked_run_id uuid NOT NULL,
            state text NOT NULL DEFAULT 'waiting'
                CHECK (state IN ('waiting', 'answered', 'delivered', 'failed')),
            answer text CHECK (length(answer) BETWEEN 1 AND 2000),
            passed boolean NOT NULL DEFAULT false,
            shown_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            answered_at timestamptz,
            CONSTRAINT chat_relay_questions_answer_with_state CHECK (
                (state NOT IN ('answered', 'delivered') OR (answer IS NOT NULL) <> passed)
                AND (state <> 'waiting' OR (answer IS NULL AND NOT passed)))
        )
        """
    )
    op.execute("CREATE INDEX chat_relay_questions_relay_idx ON app.chat_relay_questions (relay_id)")
    op.execute(
        "CREATE INDEX chat_relay_questions_open_idx ON app.chat_relay_questions (created_at)"
        " WHERE state IN ('waiting', 'answered')"
    )
    op.execute("ALTER TABLE app.chat_relay_questions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_relay_questions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY chat_relay_questions_owner ON app.chat_relay_questions"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    # jmolt runs as the owner (0178): it must not ask, or answer, for him.
    op.execute(
        "CREATE POLICY chat_relay_questions_deny_jmolt ON app.chat_relay_questions"
        " AS RESTRICTIVE USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    # No DELETE: a question goes only with its message (the foreign key's cascade), so none can
    # be deleted to let a message close or to ask a fourth.
    op.execute("GRANT SELECT, INSERT, UPDATE ON app.chat_relay_questions TO jbrain_app")
    op.execute(_CHECK)
    op.execute(
        "CREATE TRIGGER chat_relay_question_check"
        " BEFORE INSERT OR UPDATE ON app.chat_relay_questions"
        " FOR EACH ROW EXECUTE FUNCTION app.chat_relay_question_check()"
    )


def downgrade() -> None:
    op.execute("DROP TABLE app.chat_relay_questions")
    op.execute("DROP FUNCTION app.chat_relay_question_check()")
