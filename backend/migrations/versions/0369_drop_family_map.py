"""Drop what the retired family map left in the database.

The owner, 2026-12-22: "The whole family map and family apps are being deprecated." Its code
and pages are gone (docs/plans/ANDROID_APP_PLAN.md), so nothing reads or writes any of this:

- `view_scope` and `family_group` (0067), `place_share` (0073), `fcm_token` (0075), and
  `view_audit` (0069), the who-saw-whom log, whose rows go with it;
- `app.viewer_may_see` and `app.visible_subjects`, the SECURITY DEFINER helpers over them;
- the two policies on tables that stay which reach into them: a family member's read of
  `location_fixes`, and a phone's read of geofence crossings in `events`.

A device keeps its own-subject arm on `location_fixes` and reads no events at all. No location
row is touched and no subject is deleted: `location_fixes` cascades from `subjects`, so either
would erase location history. Nothing here is CASCADE, so an unknown dependent stops the drop.

The downgrade restores the empty structure as 0247 left it. The rows cannot come back.

Revision ID: 0369
Revises: 0368
Create Date: 2026-12-23
"""

from alembic import op

revision = "0369"
down_revision = "0368"
branch_labels = None
depends_on = None

_TABLES = ("view_audit", "fcm_token", "place_share", "view_scope", "family_group")


def upgrade() -> None:
    op.execute("DROP POLICY events_device_geofence_read ON app.events")
    op.execute("DROP POLICY location_fixes_view_scope ON app.location_fixes")
    # view_audit's write policy calls viewer_may_see, and view_scope references family_group.
    for table in _TABLES:
        op.execute(f"DROP TABLE app.{table}")
    op.execute("DROP FUNCTION app.visible_subjects(text)")
    op.execute("DROP FUNCTION app.viewer_may_see(text, text)")


_DEV = "app.has_kind_scope('device_key', domain_code)"
_HAS = f"(app.has_domain_scope(domain_code) OR {_DEV})"
_OWNER = "app.has_domain_scope(domain_code) AND app.is_full_owner()"
_IS_DEVICE = "current_setting('app.principal_kind', true) = 'device_key'"
_ME = "current_setting('app.subject_id', true)"
_MY_TOKEN = f"{_IS_DEVICE} AND principal_id::text = current_setting('app.principal_id', true)"
_CALLER = (
    "((app.is_owner() AND app.has_domain_scope('location'))"
    " OR viewer_subject = coalesce(current_setting('app.subject_id', true), ''))"
)

_STRUCTURE = (
    """
    CREATE TABLE app.family_group (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        name text NOT NULL,
        domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
        created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE app.view_scope (
        group_id uuid NOT NULL REFERENCES app.family_group(id) ON DELETE CASCADE,
        member_subject_id uuid NOT NULL REFERENCES app.subjects(id) ON DELETE CASCADE,
        domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
        added_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (group_id, member_subject_id)
    )
    """,
    "CREATE INDEX view_scope_member_idx ON app.view_scope (member_subject_id)",
    """
    CREATE TABLE app.place_share (
        place_entity_id uuid PRIMARY KEY REFERENCES app.entities(id) ON DELETE CASCADE,
        domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
        shared_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE app.fcm_token (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        principal_id uuid NOT NULL REFERENCES app.principals(id) ON DELETE CASCADE,
        subject_id uuid NOT NULL REFERENCES app.subjects(id) ON DELETE CASCADE,
        domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
        token text NOT NULL UNIQUE,
        updated_at timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE app.view_audit (
        id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        viewer_subject_id uuid,
        viewer_principal_id uuid,
        target_subject_id uuid NOT NULL REFERENCES app.subjects(id) ON DELETE CASCADE,
        path text NOT NULL CHECK (path IN ('history', 'live', 'poke', 'roster')),
        domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
        at timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX view_audit_target_idx ON app.view_audit (target_subject_id, at DESC)",
    "CREATE INDEX view_audit_viewer_idx ON app.view_audit (viewer_subject_id, at DESC)",
    f"""
    CREATE FUNCTION app.viewer_may_see(viewer_subject text, target_subject text)
    RETURNS boolean
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog
    AS $$
      SELECT viewer_subject IS NOT NULL AND viewer_subject <> ''
         AND {_CALLER}
         AND EXISTS (
           SELECT 1
           FROM app.view_scope v
           JOIN app.view_scope t ON t.group_id = v.group_id
           WHERE v.member_subject_id::text = viewer_subject
             AND t.member_subject_id::text = target_subject
         )
    $$
    """,
    f"""
    CREATE FUNCTION app.visible_subjects(viewer_subject text)
    RETURNS TABLE(subject_id uuid, display_name text)
    LANGUAGE sql STABLE SECURITY DEFINER
    SET search_path = pg_catalog
    AS $$
      SELECT s.id, s.display_name
      FROM app.subjects s
      WHERE viewer_subject IS NOT NULL AND viewer_subject <> ''
        AND {_CALLER}
        AND s.kind = 'device'
        AND (s.id::text = viewer_subject
             OR app.viewer_may_see(viewer_subject, s.id::text))
    $$
    """,
)

_POLICIES = (
    f"CREATE POLICY family_group_owner ON app.family_group USING ({_OWNER}) WITH CHECK ({_OWNER})",
    f"CREATE POLICY view_scope_owner ON app.view_scope USING ({_OWNER}) WITH CHECK ({_OWNER})",
    f"CREATE POLICY place_share_read ON app.place_share FOR SELECT USING ({_HAS})",
    f"CREATE POLICY place_share_write ON app.place_share USING ({_OWNER}) WITH CHECK ({_OWNER})",
    f"""
    CREATE POLICY fcm_token_rw ON app.fcm_token
    USING ({_HAS} AND (app.is_full_owner() OR ({_MY_TOKEN})))
    WITH CHECK (
        {_HAS} AND (app.is_full_owner() OR ({_MY_TOKEN} AND subject_id::text = {_ME}))
    )
    """,
    f"""
    CREATE POLICY view_audit_read ON app.view_audit FOR SELECT
    USING (
        {_HAS}
        AND (
            app.is_full_owner()
            OR target_subject_id::text = {_ME}
            OR viewer_subject_id::text = {_ME}
        )
    )
    """,
    f"""
    CREATE POLICY view_audit_write ON app.view_audit FOR INSERT
    WITH CHECK (
        {_HAS}
        AND (
            app.is_full_owner()
            OR (
                {_IS_DEVICE}
                AND viewer_subject_id::text = {_ME}
                AND (
                    target_subject_id = viewer_subject_id
                    OR app.viewer_may_see(viewer_subject_id::text, target_subject_id::text)
                )
            )
        )
    )
    """,
    f"""
    CREATE POLICY location_fixes_view_scope ON app.location_fixes FOR SELECT
    USING ({_HAS} AND app.viewer_may_see({_ME}, subject_id::text))
    """,
    f"""
    CREATE POLICY events_device_geofence_read ON app.events FOR SELECT
    USING (
        {_DEV}
        AND type = 'location.geofence_transition'
        AND (
            payload->>'subject_id' = {_ME}
            OR app.viewer_may_see({_ME}, payload->>'subject_id')
        )
        AND EXISTS (
            SELECT 1 FROM app.place_share ps
            WHERE ps.place_entity_id::text = payload->>'place_entity_id'
        )
    )
    """,
)


def downgrade() -> None:
    for sql in _STRUCTURE:
        op.execute(sql)
    for table in _TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        # The audit log was append-only.
        grant = "SELECT, INSERT" if table == "view_audit" else "SELECT, INSERT, UPDATE, DELETE"
        op.execute(f"GRANT {grant} ON app.{table} TO jbrain_app")
    for sql in _POLICIES:
        op.execute(sql)
