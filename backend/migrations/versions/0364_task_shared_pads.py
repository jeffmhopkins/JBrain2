"""Shared pads S4: a scheduled task's run reaches the pads its task allows, and its own pad.

docs/archive/SHARED_PADS_PLAN.md "Tasks, helpers, public links". A task's allowances name pads
Off / Read / Edit; the runner writes those as grants on the run's own chat that lapse
`expires_at`, as a cast grant does, so a chat reopened later is back to what the owner set by
hand. A task with `allowances.task_pad` on gives its runs its own pad (`shared_pads.task_id`,
S1), Edit, for 30 minutes from the run's start, and to no other chat: the grant is the run
itself (`task_runs`), never a `shared_pad_grants` row, which S1 refuses for a task pad.

A task pad is the task's, so a run may write its text but not rename or delete it
(`shared_pad_task_check`); and a run's chat makes no pads of its own while the run is live
(`shared_pad_made_check`), whose grant would never lapse; a chat the owner carries on in later
is an ordinary chat.

`agent_sessions.shared_pads_at` remembers that a chat's switch was ever on. Turning it off
ends the database's refusal of a public link, so from then on only a share's warning says the
chat may quote a pad, and a pad's top lines reach a turn without any step to point at.

Revision ID: 0364
Revises: 0363
Create Date: 2026-12-23
"""

from alembic import op

revision = "0364"
down_revision = "0363"
branch_labels = None
depends_on = None

# A chat a shared pad may be given to (0356's `_CHAT_OK`).
_CHAT_OK = """
    s.agent = 'jerv' AND s.depth = 0 AND s.parent_session_id IS NULL
    AND s.domain_scopes <@ ARRAY['general']::text[]
    AND cardinality(s.subject_ids) = 0
    AND NOT EXISTS (SELECT 1 FROM app.chat_share_links l
                    WHERE l.session_id = s.id AND l.revoked_at IS NULL)
"""

_GRANTED = """
             EXISTS (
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
                    {lapse}
                    AND {chat_ok}
             )"""

# A run's own pad: the run's chat, within half an hour of its start, while its task has the
# pad on (allowances.WINDOW_S).
_TASK_PAD = f"""
             EXISTS (
                 SELECT 1 FROM app.shared_pads p
                   JOIN app.task_runs r ON r.task_id = p.task_id
                   JOIN app.tasks t ON t.id = p.task_id
                   JOIN app.agent_sessions s ON s.id = r.session_id
                  WHERE p.id = pad
                    AND r.session_id::text = current_setting('app.agent_session_id', true)
                    AND r.started_at > now() - interval '30 minutes'
                    AND t.agent = 'jerv'
                    AND t.allowances -> 'task_pad' = 'true'::jsonb
                    AND p.deleted_at IS NULL
                    AND s.shared_pads_on
                    AND {_CHAT_OK}
             )"""


def _ok(body: str) -> str:
    return f"""
        CREATE OR REPLACE FUNCTION app.shared_pad_ok(pad uuid, want_edit boolean) RETURNS boolean
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT current_setting('app.agent_role', true) = 'jerv'
             AND current_setting('app.principal_kind', true) = 'owner'
             AND ({body})
        $$
        """


def upgrade() -> None:
    op.execute("ALTER TABLE app.shared_pad_grants ADD COLUMN expires_at timestamptz")
    op.execute("GRANT UPDATE (expires_at) ON app.shared_pad_grants TO jbrain_app")
    granted = _GRANTED.format(
        lapse="AND (g.expires_at IS NULL OR g.expires_at > now())", chat_ok=_CHAT_OK
    )
    op.execute(_ok(f"{granted}\n             OR {_TASK_PAD}"))
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_task_check() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF NEW.task_id IS NOT NULL
               AND current_setting('app.agent_role', true) IS DISTINCT FROM 'owner'
               AND (NEW.name IS DISTINCT FROM OLD.name
                    OR NEW.deleted_at IS DISTINCT FROM OLD.deleted_at) THEN
                RAISE EXCEPTION 'a task''s own pad is renamed or deleted only by the owner'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pad_task_check BEFORE UPDATE OF name, deleted_at"
        " ON app.shared_pads FOR EACH ROW EXECUTE FUNCTION app.shared_pad_task_check()"
    )
    op.execute(
        """
        CREATE FUNCTION app.shared_pad_made_check() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF current_setting('app.agent_role', true) IS DISTINCT FROM 'owner'
               AND EXISTS (SELECT 1 FROM app.task_runs r
                            WHERE r.session_id::text = current_setting('app.agent_session_id', true)
                              AND r.started_at > now() - interval '30 minutes') THEN
                RAISE EXCEPTION 'a task''s run makes no shared pads'
                    USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.shared_pad_made_check() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER shared_pad_made_check BEFORE INSERT ON app.shared_pads"
        " FOR EACH ROW EXECUTE FUNCTION app.shared_pad_made_check()"
    )
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN shared_pads_at timestamptz")
    # A chat whose switch was on before this, or that still holds a grant, may quote a pad.
    op.execute(
        "UPDATE app.agent_sessions s SET shared_pads_at = now() WHERE s.shared_pads_on"
        " OR EXISTS (SELECT 1 FROM app.shared_pad_grants g WHERE g.agent_session_id = s.id)"
    )
    op.execute(
        """
        CREATE FUNCTION app.shared_pads_seen() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = pg_catalog
        AS $$
        BEGIN
            IF TG_OP = 'UPDATE' AND OLD.shared_pads_at IS NOT NULL THEN
                NEW.shared_pads_at := OLD.shared_pads_at;
            ELSIF NEW.shared_pads_on THEN
                NEW.shared_pads_at := now();
            ELSIF TG_OP = 'UPDATE' THEN
                NEW.shared_pads_at := NULL;
            END IF;
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER shared_pads_seen BEFORE INSERT OR UPDATE OF shared_pads_on, shared_pads_at"
        " ON app.agent_sessions FOR EACH ROW EXECUTE FUNCTION app.shared_pads_seen()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER shared_pads_seen ON app.agent_sessions")
    op.execute("DROP FUNCTION app.shared_pads_seen()")
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN shared_pads_at")
    op.execute("DROP TRIGGER shared_pad_made_check ON app.shared_pads")
    op.execute("DROP FUNCTION app.shared_pad_made_check()")
    # A run's grants have lapsed or will; without the column to say so they would never.
    op.execute("DELETE FROM app.shared_pad_grants WHERE expires_at IS NOT NULL")
    op.execute("DROP TRIGGER shared_pad_task_check ON app.shared_pads")
    op.execute("DROP FUNCTION app.shared_pad_task_check()")
    op.execute(_ok(_GRANTED.format(lapse="", chat_ok=_CHAT_OK)))
    op.execute("ALTER TABLE app.shared_pad_grants DROP COLUMN expires_at")
