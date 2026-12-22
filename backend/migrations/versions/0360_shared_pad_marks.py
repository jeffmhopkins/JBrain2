"""Shared pads S2: the chat-level outside-text flag and a version's source blocks.

docs/plans/SHARED_PADS_PLAN.md "Source blocks". A web page read in one turn is replayed in the
next and folded into a compaction summary, so where text came from is the chat's to remember,
not a turn's: `agent_sessions.outside_text_at` is set the first time outside text enters a chat
and never cleared, by anyone.

S1 kept every non-owner version's `marks` empty until the box had code to set them. Now the pad
code computes them (`models/pad_marks.py`) and the database holds it to two rules a model can't
talk its way past: a change from a chat that read outside text that adds a line is marked, and a
change that leaves the text alone (a rename, a top, a delete) keeps the marks it had. Only the
owner's routes clear a mark.

Revision ID: 0360
Revises: 0357
Create Date: 2026-12-22
"""

from alembic import op

revision = "0360"
down_revision = "0357"
branch_labels = None
depends_on = None

# As migration 0356 has it: a chat a shared pad may be given to.
_CHAT_OK = """
    s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
    AND s.domain_scopes <@ ARRAY['general']::text[]
    AND cardinality(s.subject_ids) = 0
    AND NOT EXISTS (SELECT 1 FROM app.chat_share_links l
                    WHERE l.session_id = s.id AND l.revoked_at IS NULL)
"""


def _create(marked: bool) -> str:
    """`app.shared_pad_create`; S2's marks a pad a chat that read outside text makes."""
    marks = (
        """CASE WHEN outside AND pad_body ~ '\\S' THEN jsonb_build_array(jsonb_build_object(
                    'from', 1,
                    'to', length(pad_body) - length(replace(pad_body, E'\\n', ''))
                        + CASE WHEN right(pad_body, 1) = E'\\n' THEN 0 ELSE 1 END,
                    'at', current_date::text)) ELSE '[]'::jsonb END"""
        if marked
        else "'[]'::jsonb"
    )
    # The flag column goes after this on a downgrade, and plpgsql reads columns at call time.
    flag = "s.outside_text_at IS NOT NULL" if marked else "false"
    return f"""
        CREATE OR REPLACE FUNCTION app.shared_pad_create(pad_name text, pad_body text)
        RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            chat uuid;
            made uuid;
            outside boolean;
        BEGIN
            IF current_setting('app.agent_role', true) IS DISTINCT FROM 'jerv'
               OR current_setting('app.principal_kind', true) IS DISTINCT FROM 'owner' THEN
                RAISE EXCEPTION 'only a Jerv chat makes a shared pad here'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            SELECT s.id, {flag} INTO chat, outside
              FROM app.agent_sessions s
             WHERE s.id::text = current_setting('app.agent_session_id', true)
               AND s.shared_pads_on AND {_CHAT_OK};
            IF chat IS NULL THEN
                RAISE EXCEPTION 'this chat may not make shared pads'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            INSERT INTO app.shared_pads (name, body) VALUES (pad_name, pad_body)
                RETURNING id INTO made;
            INSERT INTO app.shared_pad_versions (pad_id, version, body, writer, kind, marks)
                VALUES (made, 1, pad_body, chat::text, 'create', {marks});
            INSERT INTO app.shared_pad_grants (agent_session_id, pad_id, mode)
                VALUES (chat, made, 'edit');
            RETURN made;
        END
        $$
        """


_KINDS_S1 = (
    "'create', 'edit', 'rename', 'merge', 'tidy', 'delete', 'undelete', 'restore',"
    " 'clear_mark', 'top'"
)


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN outside_text_at timestamptz")
    # Fail closed: a chat that already has turns may hold a page in its replayed history or its
    # compaction summary, and nothing recorded which, so every one of them starts marked.
    op.execute(
        "UPDATE app.agent_sessions s SET outside_text_at = now()"
        " WHERE EXISTS (SELECT 1 FROM app.agent_turns t WHERE t.session_id = s.id)"
    )
    # Undo is its own kind, so the check below can hold it to lines the pad already had.
    op.execute("ALTER TABLE app.shared_pad_versions DROP CONSTRAINT shared_pad_versions_kind_check")
    op.execute(
        "ALTER TABLE app.shared_pad_versions ADD CONSTRAINT shared_pad_versions_kind_check"
        f" CHECK (kind IN ({_KINDS_S1}, 'undo'))"
    )
    # Kept, not refused: a whole-row update elsewhere must not fail on a column it never meant
    # to touch, and the flag only ever needs to stay set.
    op.execute(
        """
        CREATE FUNCTION app.outside_text_sticky() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.outside_text_at IS NOT NULL THEN
                NEW.outside_text_at := OLD.outside_text_at;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER outside_text_sticky BEFORE UPDATE OF outside_text_at"
        " ON app.agent_sessions FOR EACH ROW EXECUTE FUNCTION app.outside_text_sticky()"
    )
    op.execute(
        r"""
        CREATE OR REPLACE FUNCTION app.shared_pad_version_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            pad record;
            prev record;
            outside boolean;
        BEGIN
            SELECT p.version, p.body INTO pad FROM app.shared_pads p WHERE p.id = NEW.pad_id;
            IF NEW.version IS DISTINCT FROM pad.version OR NEW.body IS DISTINCT FROM pad.body THEN
                RAISE EXCEPTION 'a version must record the pad''s own change'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF current_setting('app.agent_role', true) IS NOT DISTINCT FROM 'owner' THEN
                RETURN NEW;
            END IF;
            IF NEW.writer IS DISTINCT FROM current_setting('app.agent_session_id', true) THEN
                RAISE EXCEPTION 'a version names the chat that wrote it'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF NEW.kind = 'clear_mark' THEN
                RAISE EXCEPTION 'only the owner clears a mark'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            SELECT v.body, v.marks INTO prev FROM app.shared_pad_versions v
             WHERE v.pad_id = NEW.pad_id AND v.version = NEW.version - 1;
            IF NEW.kind IN ('rename', 'top', 'delete', 'undelete')
               AND NEW.marks IS DISTINCT FROM coalesce(prev.marks, '[]'::jsonb) THEN
                RAISE EXCEPTION 'marks are set by the box'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            -- Those kinds name a change that leaves the text alone; the label alone can't let
            -- new lines past the rule below.
            IF NEW.kind IN ('rename', 'top', 'delete', 'undelete')
               AND NEW.body IS DISTINCT FROM prev.body THEN
                RAISE EXCEPTION 'a % keeps the text', NEW.kind
                    USING ERRCODE = 'check_violation';
            END IF;
            SELECT s.outside_text_at IS NOT NULL INTO outside FROM app.agent_sessions s
             WHERE s.id::text = NEW.writer;
            -- A name shows unfenced in the brief of every chat the pad is shared with.
            IF coalesce(outside, true) AND NEW.kind = 'rename' THEN
                RAISE EXCEPTION 'a chat that read outside text does not rename a pad'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            -- A restore or an undo brings back lines the pad held before, so a line it adds
            -- must be in some kept version; any other change, in the one it replaces.
            IF coalesce(outside, true) AND NEW.kind IN ('create', 'edit', 'merge', 'tidy')
               AND NEW.marks = '[]'::jsonb
               AND EXISTS (
                   SELECT 1 FROM regexp_split_to_table(NEW.body, E'\n') AS line
                    WHERE line ~ '\S'
                      AND line NOT IN (
                          SELECT regexp_split_to_table(coalesce(prev.body, ''), E'\n')))
               OR coalesce(outside, true) AND NEW.kind IN ('restore', 'undo')
               AND NEW.marks = '[]'::jsonb
               AND EXISTS (
                   SELECT 1 FROM regexp_split_to_table(NEW.body, E'\n') AS line
                    WHERE line ~ '\S'
                      AND line NOT IN (
                          SELECT regexp_split_to_table(v.body, E'\n')
                            FROM app.shared_pad_versions v
                           WHERE v.pad_id = NEW.pad_id AND v.version < NEW.version))
            THEN
                RAISE EXCEPTION 'a change from a chat that read outside text is marked'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(_create(marked=True))
    # The name itself, whatever kind the version says: it shows unfenced in every sharing
    # chat's brief, so a chat that read outside text never sets one.
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_name_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF NEW.name IS DISTINCT FROM OLD.name
               AND current_setting('app.agent_role', true) IS DISTINCT FROM 'owner'
               AND coalesce((SELECT s.outside_text_at IS NOT NULL FROM app.agent_sessions s
                              WHERE s.id::text = current_setting('app.agent_session_id', true)),
                            true) THEN
                RAISE EXCEPTION 'a chat that read outside text does not rename a pad'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pad_name_check BEFORE UPDATE OF name ON app.shared_pads"
        " FOR EACH ROW EXECUTE FUNCTION app.shared_pad_name_check()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER shared_pad_name_check ON app.shared_pads")
    op.execute("DROP FUNCTION app.shared_pad_name_check()")
    op.execute(_create(marked=False))
    op.execute("UPDATE app.shared_pad_versions SET kind = 'restore' WHERE kind = 'undo'")
    op.execute("ALTER TABLE app.shared_pad_versions DROP CONSTRAINT shared_pad_versions_kind_check")
    op.execute(
        "ALTER TABLE app.shared_pad_versions ADD CONSTRAINT shared_pad_versions_kind_check"
        f" CHECK (kind IN ({_KINDS_S1}))"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.shared_pad_version_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            pad record;
        BEGIN
            SELECT p.version, p.body INTO pad FROM app.shared_pads p WHERE p.id = NEW.pad_id;
            IF NEW.version IS DISTINCT FROM pad.version OR NEW.body IS DISTINCT FROM pad.body THEN
                RAISE EXCEPTION 'a version must record the pad''s own change'
                    USING ERRCODE = 'check_violation';
            END IF;
            IF current_setting('app.agent_role', true) IS DISTINCT FROM 'owner'
               AND NEW.writer IS DISTINCT FROM current_setting('app.agent_session_id', true) THEN
                RAISE EXCEPTION 'a version names the chat that wrote it'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            IF current_setting('app.agent_role', true) IS DISTINCT FROM 'owner'
               AND NEW.marks IS DISTINCT FROM '[]'::jsonb THEN
                RAISE EXCEPTION 'marks are set by the box'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute("DROP TRIGGER outside_text_sticky ON app.agent_sessions")
    op.execute("DROP FUNCTION app.outside_text_sticky()")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN outside_text_at")
