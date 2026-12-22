"""Shared pads: named text pads outside any one chat, for the chats the owner allows.

docs/plans/SHARED_PADS_PLAN.md S1. Jerv keeps notes here that outlast a chat; a chat reaches
none until the owner switches `agent_sessions.shared_pads_on` on and gives it a pad, Read or Edit.

- `shared_pads` holds each pad's text as it stands (general only, at most 12 live, 64 KB);
  `deleted_at` keeps a deleted one for the owner to bring back.
- `shared_pad_versions` keeps the text of each change, who made it (`owner` or a chat's id) and
  what kind it was. `marks` is the version's source blocks (S2).
- `shared_pad_grants` is one chat's mode on one pad.
- A pad with `task_id` set is one scheduled task's own pad, carried between its runs (owner
  2026-12-22: "scheduled tasks should also have a single pad"): at most one a task, never
  counted in the 12, never named among the chats' pads, never granted to a chat. S4 gives a
  task's run its pad.

Postgres can't tell a Jerv turn from its helper or another persona, since all run as the owner.
So two new transaction settings say who is asking: `app.agent_role` and `app.agent_session_id`.
The owner's own routes set the role `owner`; a Jerv turn sets `jerv` and its chat; nothing else
sets either, so every other context, owner or not, reaches no pad (`shared_pad_gate`). A Jerv
turn reaches only the pads its chat holds a grant on, while the chat is a root Jerv chat within
`general`, switched on and with no live public link (`shared_pad_ok`, which reads the grants
and the chat as the definer so a policy's subquery can't come up empty under RLS). Only the
owner's routes write grants or turn the switch on; Jerv makes a pad only through
`shared_pad_create`, which gives its own chat Edit on it and nothing more.

Revision ID: 0355
Revises: 0354
Create Date: 2026-12-22
"""

from alembic import op

revision = "0355"
down_revision = "0354"
branch_labels = None
depends_on = None

# A chat a shared pad may be given to: a root Jerv chat within `general`, with no public link.
_CHAT_OK = """
    s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
    AND s.domain_scopes <@ ARRAY['general']::text[]
    AND cardinality(s.subject_ids) = 0
    AND NOT EXISTS (SELECT 1 FROM app.chat_share_links l
                    WHERE l.session_id = s.id AND l.revoked_at IS NULL)
"""


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN shared_pads_on boolean NOT NULL DEFAULT false"
    )
    op.execute(
        r"""
        CREATE TABLE app.shared_pads (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9 ._''&()-]{0,46}[A-Za-z0-9.)]$'
                OR name ~ '^[A-Za-z0-9]$'),
            body text NOT NULL DEFAULT '' CHECK (octet_length(body) <= 64000),
            version int NOT NULL DEFAULT 1 CHECK (version >= 1),
            top_lines int NOT NULL DEFAULT 0 CHECK (top_lines BETWEEN 0 AND 40),
            domain text NOT NULL DEFAULT 'general' CHECK (domain = 'general'),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            task_id uuid UNIQUE REFERENCES app.tasks(id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX shared_pads_live_name_idx ON app.shared_pads (lower(name))"
        " WHERE deleted_at IS NULL AND task_id IS NULL"
    )
    op.execute(
        """
        CREATE TABLE app.shared_pad_versions (
            pad_id uuid NOT NULL REFERENCES app.shared_pads(id) ON DELETE CASCADE,
            version int NOT NULL CHECK (version >= 1),
            body text NOT NULL,
            writer text NOT NULL CHECK (writer = 'owner' OR writer ~ '^[0-9a-f-]{36}$'),
            kind text NOT NULL CHECK (kind IN ('create', 'edit', 'rename', 'merge', 'tidy',
                'delete', 'undelete', 'restore', 'clear_mark', 'top')),
            note text NOT NULL DEFAULT '',
            marks jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(marks) = 'array'),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (pad_id, version)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.shared_pad_grants (
            agent_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            pad_id uuid NOT NULL REFERENCES app.shared_pads(id) ON DELETE CASCADE,
            mode text NOT NULL CHECK (mode IN ('read', 'edit')),
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (agent_session_id, pad_id)
        )
        """
    )
    op.execute("CREATE INDEX shared_pad_grants_pad_idx ON app.shared_pad_grants (pad_id)")
    # A task's own pad is that task's; no chat is given it.
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_grant_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.shared_pads p
                       WHERE p.id = NEW.pad_id AND p.task_id IS NOT NULL) THEN
                RAISE EXCEPTION 'a task''s own pad is not given to a chat'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pad_grant_check BEFORE INSERT OR UPDATE"
        " ON app.shared_pad_grants FOR EACH ROW EXECUTE FUNCTION app.shared_pad_grant_check()"
    )

    op.execute(
        f"""
        CREATE FUNCTION app.shared_pad_ok(pad uuid, want_edit boolean) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT current_setting('app.agent_role', true) = 'jerv'
             AND current_setting('app.principal_kind', true) = 'owner'
             AND EXISTS (
                 SELECT 1 FROM app.shared_pad_grants g
                   JOIN app.agent_sessions s ON s.id = g.agent_session_id
                   JOIN app.shared_pads p ON p.id = g.pad_id
                  WHERE g.agent_session_id::text = current_setting('app.agent_session_id', true)
                    AND g.pad_id = pad
                    AND (NOT want_edit OR g.mode = 'edit')
                    -- An Edit grant may write the row that deletes the pad (and its version);
                    -- nothing reads a deleted pad, so nothing updates one back to life.
                    AND (want_edit OR p.deleted_at IS NULL)
                    AND p.task_id IS NULL
                    AND s.shared_pads_on
                    AND {_CHAT_OK}
             )
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.shared_pad_ok(uuid, boolean) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.shared_pad_ok(uuid, boolean) TO jbrain_app")
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_gate(pad uuid, want_edit boolean) RETURNS boolean
        LANGUAGE sql STABLE AS $$
          SELECT CASE current_setting('app.agent_role', true)
                   WHEN 'owner' THEN app.is_owner()
                   WHEN 'jerv' THEN app.shared_pad_ok(pad, want_edit)
                   ELSE false
                 END
        $$
        """
    )

    for table, key in (("shared_pads", "id"), ("shared_pad_versions", "pad_id")):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(
            f"CREATE POLICY {table}_gate ON app.{table} AS RESTRICTIVE"
            f" USING (app.shared_pad_gate({key}, false))"
            f" WITH CHECK (app.shared_pad_gate({key}, true))"
        )
        # jmolt runs as the owner (0178); it has no business in Jerv's notes.
        op.execute(
            f"CREATE POLICY {table}_deny_jmolt ON app.{table} AS RESTRICTIVE"
            " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
            " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        )
    # Only the owner's routes remove a row: Jerv deletes a pad by setting `deleted_at`, which
    # keeps it 30 days, and old versions are trimmed by the versions trigger below, not by a
    # caller, so no chat can wipe a pad or the history its Undo needs.
    for table in ("shared_pads", "shared_pad_versions"):
        op.execute(
            f"CREATE POLICY {table}_delete ON app.{table} AS RESTRICTIVE FOR DELETE"
            " USING (current_setting('app.agent_role', true) = 'owner')"
        )
    # A version's marks are the box's record of where text came from; only the owner clears one.
    op.execute(
        "CREATE POLICY shared_pad_versions_update ON app.shared_pad_versions AS RESTRICTIVE"
        " FOR UPDATE USING (current_setting('app.agent_role', true) = 'owner')"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.shared_pads TO jbrain_app")
    op.execute(
        "GRANT UPDATE (name, body, version, top_lines, updated_at, deleted_at)"
        " ON app.shared_pads TO jbrain_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.shared_pad_versions TO jbrain_app")
    op.execute("GRANT UPDATE (marks) ON app.shared_pad_versions TO jbrain_app")

    # A grant is the owner's to write. A Jerv turn reads only its own chat's.
    op.execute("ALTER TABLE app.shared_pad_grants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.shared_pad_grants FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY shared_pad_grants_owner ON app.shared_pad_grants"
        " USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute(
        """
        CREATE POLICY shared_pad_grants_read ON app.shared_pad_grants AS RESTRICTIVE
        FOR SELECT USING (
            current_setting('app.agent_role', true) = 'owner'
            OR (current_setting('app.agent_role', true) = 'jerv'
                AND agent_session_id::text = current_setting('app.agent_session_id', true))
        )
        """
    )
    for command in ("INSERT", "UPDATE", "DELETE"):
        check = "WITH CHECK" if command == "INSERT" else "USING"
        op.execute(
            f"CREATE POLICY shared_pad_grants_{command.lower()} ON app.shared_pad_grants"
            f" AS RESTRICTIVE FOR {command}"
            f" {check} (current_setting('app.agent_role', true) = 'owner')"
        )
    op.execute(
        "CREATE POLICY shared_pad_grants_deny_jmolt ON app.shared_pad_grants AS RESTRICTIVE"
        " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE (mode), DELETE ON app.shared_pad_grants TO jbrain_app")

    # Every change to a pad is one version: the counter only steps by one, and the version row
    # that records it carries that number and, from a Jerv chat, that chat as its writer. So no
    # chat can pass its change off as the owner's or another chat's, or rewind the counter.
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_step_check() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.version IS DISTINCT FROM OLD.version + 1 THEN
                RAISE EXCEPTION 'a shared pad changes one version at a time'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pad_step_check BEFORE UPDATE ON app.shared_pads"
        " FOR EACH ROW EXECUTE FUNCTION app.shared_pad_step_check()"
    )
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_version_check() RETURNS trigger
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
            -- S2 sets marks through a function of its own; no caller writes one directly.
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
    op.execute(
        "CREATE TRIGGER shared_pad_version_check BEFORE INSERT ON app.shared_pad_versions"
        " FOR EACH ROW EXECUTE FUNCTION app.shared_pad_version_check()"
    )
    # And no change lands without its version: at commit, the pad as it stands must be the text
    # of a version row of that number, so a pad can't be changed silently and left looking like
    # the last writer's.
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_recorded() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            pad record;
        BEGIN
            SELECT p.version, p.body INTO pad FROM app.shared_pads p WHERE p.id = NEW.id;
            IF FOUND AND NOT EXISTS (
                SELECT 1 FROM app.shared_pad_versions v
                 WHERE v.pad_id = NEW.id AND v.version = pad.version AND v.body = pad.body
            ) THEN
                RAISE EXCEPTION 'a shared pad changed without a version'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER shared_pad_recorded AFTER INSERT OR UPDATE ON app.shared_pads"
        " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION app.shared_pad_recorded()"
    )
    # Old versions go here, past what a caller may delete: the newest 50 of a pad, none older
    # than 90 days but the newest.
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_versions_trim() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            DELETE FROM app.shared_pad_versions v
             WHERE v.pad_id = NEW.pad_id AND v.version < NEW.version
               AND (v.version <= NEW.version - 50 OR v.created_at < now() - interval '90 days');
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pad_versions_trim AFTER INSERT ON app.shared_pad_versions"
        " FOR EACH ROW EXECUTE FUNCTION app.shared_pad_versions_trim()"
    )

    # At most 12 live pads, counted over every pad whoever asks, under one lock.
    op.execute(
        """
        CREATE FUNCTION app.shared_pads_cap() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF NEW.deleted_at IS NULL AND NEW.task_id IS NULL
               AND (TG_OP = 'INSERT' OR OLD.deleted_at IS NOT NULL) THEN
                PERFORM pg_advisory_xact_lock(hashtext('app.shared_pads'));
                IF (SELECT count(*) FROM app.shared_pads
                    WHERE deleted_at IS NULL AND task_id IS NULL AND id <> NEW.id) >= 12 THEN
                    RAISE EXCEPTION 'there are already 12 shared pads'
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pads_cap BEFORE INSERT OR UPDATE OF deleted_at"
        " ON app.shared_pads FOR EACH ROW EXECUTE FUNCTION app.shared_pads_cap()"
    )

    # Only the owner turns a chat's pads on, and only on a chat that may hold them. Turning
    # them off is always allowed.
    op.execute(
        f"""
        CREATE FUNCTION app.shared_pads_switch_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF NEW.shared_pads_on AND (TG_OP = 'INSERT' OR NOT OLD.shared_pads_on) THEN
                IF current_setting('app.agent_role', true) IS DISTINCT FROM 'owner' THEN
                    RAISE EXCEPTION 'only the owner turns shared pads on'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
                IF NOT EXISTS (SELECT 1 FROM app.agent_sessions s
                               WHERE s.id = NEW.id AND {_CHAT_OK}) THEN
                    RAISE EXCEPTION 'this chat may not use shared pads'
                        USING ERRCODE = 'insufficient_privilege';
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pads_switch_check BEFORE INSERT OR UPDATE OF shared_pads_on"
        " ON app.agent_sessions FOR EACH ROW EXECUTE FUNCTION app.shared_pads_switch_check()"
    )
    # A chat with pads on may not be given a public link: its steps quote the pads.
    op.execute(
        """
        CREATE FUNCTION app.shared_pads_link_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            on_now boolean;
        BEGIN
            -- Locked before it is read: a switch being turned on in the same moment holds the
            -- row, so this waits for it and reads what it committed, and a switch turned on
            -- after waits for this link and then sees it.
            SELECT s.shared_pads_on INTO on_now FROM app.agent_sessions s
             WHERE s.id = NEW.session_id FOR SHARE;
            IF on_now THEN
                RAISE EXCEPTION 'turn shared pads off in this chat before sharing it'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pads_link_check BEFORE INSERT OR UPDATE OF revoked_at, session_id"
        " ON app.chat_share_links FOR EACH ROW WHEN (NEW.revoked_at IS NULL)"
        " EXECUTE FUNCTION app.shared_pads_link_check()"
    )

    # Jerv makes a pad here and nowhere else: the pad, its first version and its own chat's
    # Edit grant, all or none, for a chat that may hold pads and has them on.
    op.execute(
        f"""
        CREATE FUNCTION app.shared_pad_create(pad_name text, pad_body text) RETURNS uuid
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        DECLARE
            chat uuid;
            made uuid;
        BEGIN
            IF current_setting('app.agent_role', true) IS DISTINCT FROM 'jerv'
               OR current_setting('app.principal_kind', true) IS DISTINCT FROM 'owner' THEN
                RAISE EXCEPTION 'only a Jerv chat makes a shared pad here'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            SELECT s.id INTO chat FROM app.agent_sessions s
             WHERE s.id::text = current_setting('app.agent_session_id', true)
               AND s.shared_pads_on AND {_CHAT_OK};
            IF chat IS NULL THEN
                RAISE EXCEPTION 'this chat may not make shared pads'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            INSERT INTO app.shared_pads (name, body) VALUES (pad_name, pad_body)
                RETURNING id INTO made;
            INSERT INTO app.shared_pad_versions (pad_id, version, body, writer, kind)
                VALUES (made, 1, pad_body, chat::text, 'create');
            INSERT INTO app.shared_pad_grants (agent_session_id, pad_id, mode)
                VALUES (chat, made, 'edit');
            RETURN made;
        END
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.shared_pad_create(text, text) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.shared_pad_create(text, text) TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION app.shared_pad_create(text, text)")
    op.execute("DROP TRIGGER shared_pads_link_check ON app.chat_share_links")
    op.execute("DROP FUNCTION app.shared_pads_link_check()")
    op.execute("DROP TRIGGER shared_pads_switch_check ON app.agent_sessions")
    op.execute("DROP FUNCTION app.shared_pads_switch_check()")
    op.execute("DROP TABLE app.shared_pad_grants")
    op.execute("DROP FUNCTION app.shared_pad_grant_check()")
    op.execute("DROP TRIGGER shared_pad_recorded ON app.shared_pads")
    op.execute("DROP FUNCTION app.shared_pad_recorded()")
    op.execute("DROP TABLE app.shared_pad_versions")
    op.execute("DROP FUNCTION app.shared_pad_versions_trim()")
    op.execute("DROP FUNCTION app.shared_pad_version_check()")
    op.execute("DROP TABLE app.shared_pads")
    op.execute("DROP FUNCTION app.shared_pad_step_check()")
    op.execute("DROP FUNCTION app.shared_pads_cap()")
    op.execute("DROP FUNCTION app.shared_pad_gate(uuid, boolean)")
    op.execute("DROP FUNCTION app.shared_pad_ok(uuid, boolean)")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN shared_pads_on")
