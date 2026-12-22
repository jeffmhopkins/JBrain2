"""Can edit links: another chat writes a new version of a lent document (CROSS_CHAT_MESSAGES_PLAN.md
§5a, X5b).

A document keeps every version already: each `write_document` is its own step in the chat that
holds it, and its shelf shows the newest. So an edit from another chat is one more version there,
never an overwrite, and this wave offers Can edit for documents only. A canvas page, a report and
a file stay Read only.

`app.chat_relay_items` now takes `mode = 'edit'` for a document, set by jerv in the call or by
the owner's toggle while the card waits. `app.chat_item_edits` holds what the other chat wrote
until its maker chat is free, when the runner places it there as a turn of its own, in the same
write that marks it placed. Both writes are checked against a live Can edit link at that moment,
so an Unlink, or a chat moving out of the rule, stops an edit that hasn't landed.

Revision ID: 0352
Revises: 0351
Create Date: 2026-12-22
"""

import importlib.util
from pathlib import Path

from alembic import op

revision = "0352"
down_revision = "0351"
branch_labels = None
depends_on = None

# 0346's check, with Can edit for a document and the owner's mode toggle while the card waits.
_ITEM_CHECK = """
CREATE OR REPLACE FUNCTION app.chat_relay_item_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    parent app.chat_relays%ROWTYPE;
BEGIN
    IF TG_OP <> 'DELETE' AND NEW.mode = 'edit'
       AND (NEW.kind <> 'document' OR NEW.artifact_key NOT LIKE 'doc:%') THEN
        RAISE EXCEPTION 'only a document can be lent to edit'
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
        IF (NEW.relay_id, NEW.artifact_key, NEW.title, NEW.kind, NEW.direction, NEW.why,
            NEW.created_at)
           IS DISTINCT FROM (OLD.relay_id, OLD.artifact_key, OLD.title, OLD.kind,
                             OLD.direction, OLD.why, OLD.created_at) THEN
            RAISE EXCEPTION 'a link can only be ended'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.mode IS DISTINCT FROM OLD.mode THEN
            -- The owner's toggle, before his OK: what he approved never changes after.
            SELECT * INTO parent FROM app.chat_relays WHERE id = NEW.relay_id;
            IF parent.state <> 'waiting' OR NEW.direction <> 'out'
               OR NEW.unlinked_at IS NOT NULL OR OLD.unlinked_at IS NOT NULL THEN
                RAISE EXCEPTION 'a link can only be ended'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END IF;
        -- Otherwise only Unlink, which is for good.
        IF OLD.unlinked_at IS NOT NULL OR NEW.unlinked_at IS NULL THEN
            RAISE EXCEPTION 'a link can only be ended'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        RETURN NEW;
    END IF;
    SELECT * INTO parent FROM app.chat_relays WHERE id = NEW.relay_id;
    -- Going out, an item joins the message while it waits on its card, or in the write that
    -- sends it under a grant (`answered_at` is that write's own now()); coming back, only while
    -- the message is read, before its reply is in. Under a grant nothing goes to edit: Can edit
    -- always shows the owner the card.
    IF (NEW.direction = 'out' AND NOT (parent.state = 'waiting'
            OR (parent.state = 'sent' AND parent.sent_by = 'grant'
                AND parent.answered_at = now() AND NEW.mode = 'read')))
       OR (NEW.direction = 'back' AND parent.state <> 'read') THEN
        RAISE EXCEPTION 'an item can only join a message as it is sent, or its reply'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Coming back, Can edit only on a message he OK'd on its card: no chain of grants writes.
    IF NEW.direction = 'back' AND NEW.mode = 'edit' AND parent.sent_by IS DISTINCT FROM 'card' THEN
        RAISE EXCEPTION 'only a document can be lent to edit, on his card'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- One hop, as for the message: a chat lends only its own things, never one it was lent.
    -- A document or report is keyed by its title, not an id, and its words are only ever read
    -- from the chat that holds it, so one of its own under the same title is its own to lend.
    -- A version another chat wrote into it is never read on (`relay_items.content`).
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

_EDIT_CHECK = """
CREATE OR REPLACE FUNCTION app.chat_item_edit_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    item app.chat_relay_items%ROWTYPE;
    parent app.chat_relays%ROWTYPE;
    lender uuid;
    holder uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF (NEW.item_id, NEW.maker_session_id, NEW.editor_session_id, NEW.title, NEW.markdown,
            NEW.note, NEW.created_at)
           IS DISTINCT FROM (OLD.item_id, OLD.maker_session_id, OLD.editor_session_id,
                             OLD.title, OLD.markdown, OLD.note, OLD.created_at)
           OR OLD.state <> 'waiting' OR NEW.state NOT IN ('placed', 'failed')
           OR (NEW.state = 'placed') <> (NEW.placed_at IS NOT NULL)
           OR OLD.placed_at IS NOT NULL THEN
            RAISE EXCEPTION 'an edit only lands once, or fails'
                USING ERRCODE = 'insufficient_privilege';
        END IF;
        IF NEW.state = 'failed' THEN
            RETURN NEW;
        END IF;
    ELSIF NEW.state <> 'waiting' OR NEW.placed_at IS NOT NULL THEN
        RAISE EXCEPTION 'an edit starts waiting for its chat'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    SELECT * INTO item FROM app.chat_relay_items WHERE id = NEW.item_id;
    SELECT * INTO parent FROM app.chat_relays WHERE id = item.relay_id;
    lender := CASE WHEN item.direction = 'out' THEN parent.from_session_id
                  ELSE parent.to_session_id END;
    holder := CASE WHEN item.direction = 'out' THEN parent.to_session_id
                   ELSE parent.from_session_id END;
    -- The link is the permission: Can edit, live, lending this document from this chat to the
    -- one writing, both now and when it lands.
    IF item.mode <> 'edit' OR item.kind <> 'document'
       OR NEW.maker_session_id <> lender OR NEW.editor_session_id <> holder
       OR NEW.title <> substr(item.artifact_key, 5)
       OR NOT EXISTS (
            SELECT 1 FROM app.chat_relay_link_ok(holder, item.artifact_key) l
            WHERE l.maker = lender AND l.mode = 'edit') THEN
        RAISE EXCEPTION 'this chat may not edit that document'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    -- Counted under a lock on the chat, so two writes at once can't both pass the cap.
    IF TG_OP = 'INSERT' THEN
        PERFORM pg_advisory_xact_lock(hashtext('chat_item_edits:' || NEW.maker_session_id::text));
    END IF;
    IF TG_OP = 'INSERT' AND (
        SELECT count(*) FROM app.chat_item_edits
        WHERE maker_session_id = NEW.maker_session_id AND state = 'waiting') >= 5 THEN
        RAISE EXCEPTION 'that chat has edits waiting already'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.execute(_ITEM_CHECK)
    op.execute(
        """
        CREATE TABLE app.chat_item_edits (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            item_id uuid NOT NULL REFERENCES app.chat_relay_items(id) ON DELETE CASCADE,
            maker_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            editor_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            markdown text NOT NULL CHECK (length(markdown) BETWEEN 1 AND 200000),
            note text NOT NULL DEFAULT '' CHECK (length(note) <= 200),
            state text NOT NULL DEFAULT 'waiting'
                CHECK (state IN ('waiting', 'placed', 'failed')),
            created_at timestamptz NOT NULL DEFAULT now(),
            placed_at timestamptz
        )
        """
    )
    op.execute(
        "CREATE INDEX chat_item_edits_waiting_idx ON app.chat_item_edits (created_at)"
        " WHERE state = 'waiting'"
    )
    op.execute("CREATE INDEX chat_item_edits_item_idx ON app.chat_item_edits (item_id)")
    op.execute("ALTER TABLE app.chat_item_edits ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_item_edits FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY chat_item_edits_owner ON app.chat_item_edits"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    # jmolt runs as the owner (0178): it must not write into his documents.
    op.execute(
        "CREATE POLICY chat_item_edits_deny_jmolt ON app.chat_item_edits AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    # No DELETE: an edit goes only with its link or a chat (the cascades).
    op.execute("GRANT SELECT, INSERT, UPDATE ON app.chat_item_edits TO jbrain_app")
    op.execute(_EDIT_CHECK)
    op.execute(
        "CREATE TRIGGER chat_item_edit_check"
        " BEFORE INSERT OR UPDATE ON app.chat_item_edits"
        " FOR EACH ROW EXECUTE FUNCTION app.chat_item_edit_check()"
    )


def downgrade() -> None:
    op.execute("DROP TABLE app.chat_item_edits")
    op.execute("DROP FUNCTION app.chat_item_edit_check()")
    op.execute("ALTER TABLE app.chat_relay_items DISABLE TRIGGER chat_relay_item_check")
    op.execute("UPDATE app.chat_relay_items SET mode = 'read' WHERE mode = 'edit'")
    op.execute("ALTER TABLE app.chat_relay_items ENABLE TRIGGER chat_relay_item_check")
    spec = importlib.util.spec_from_file_location(
        "chat_relay_items_0346", Path(__file__).with_name("0346_chat_relay_items.py")
    )
    assert spec is not None and spec.loader is not None
    before = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(before)
    op.execute(before._CHECK)
