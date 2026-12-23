"""The Android app as the owner's location source, and the owner's sharing switch.

docs/plans/ANDROID_APP_PLAN.md wave L. The owner, 2026-12-23: "have this Android app as the
location source" and "quickly set my location settings as available or not available".

- `owner_devices.location_subject_id`: the location subject an enrolled phone's fixes are
  stored under. The box links it on the phone's first fix, to the owner's existing phone
  history when there is one, so the trail and timeline carry on. `ON DELETE SET NULL`: a
  subject deleted in the PWA takes its fixes with it and leaves the phone enrolled.
- `owner_devices.location_report` / `location_report_at`: what the phone last said about
  its own tracking (permissions, battery saver, queue), for the Phones list.
- `app.location_sharing`: one row per owner, `on`, `paused` until a time, or `off`. The
  phone stops recording on anything but `on`, and the box drops fixes captured while it
  wasn't. `last_pause_from` / `last_pause_to` keep the latest pause, so fixes a phone
  queued during it are still dropped when they arrive after a resume. Same firewall as
  `owner_last_fix`: only a full owner holding the location scope.

Revision ID: 0368
Revises: 0367
Create Date: 2026-12-23
"""

from alembic import op

revision = "0368"
down_revision = "0367"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.owner_devices
            ADD COLUMN location_subject_id uuid REFERENCES app.subjects(id) ON DELETE SET NULL,
            ADD COLUMN location_report jsonb
                CHECK (location_report IS NULL OR octet_length(location_report::text) <= 2048),
            ADD COLUMN location_report_at timestamptz
        """
    )
    # One phone to a history: two phones sending their first fix at once can't both take it.
    op.execute(
        "CREATE UNIQUE INDEX owner_devices_location_subject ON app.owner_devices"
        " (location_subject_id) WHERE location_subject_id IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE app.location_sharing (
            principal_id uuid PRIMARY KEY REFERENCES app.principals(id) ON DELETE CASCADE,
            domain_code text NOT NULL DEFAULT 'location' REFERENCES app.domains(code),
            state text NOT NULL CHECK (state IN ('on', 'paused', 'off')),
            until timestamptz,
            changed_at timestamptz NOT NULL DEFAULT now(),
            last_pause_from timestamptz,
            last_pause_to timestamptz,
            CHECK ((state = 'paused') = (until IS NOT NULL)),
            CHECK (last_pause_to IS NULL OR last_pause_from <= last_pause_to)
        )
        """
    )
    op.execute("ALTER TABLE app.location_sharing ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.location_sharing FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY location_sharing_access ON app.location_sharing
        USING (app.has_domain_scope(domain_code) AND app.is_full_owner())
        WITH CHECK (app.has_domain_scope(domain_code) AND app.is_full_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON app.location_sharing TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.location_sharing")
    op.execute("DROP INDEX app.owner_devices_location_subject")
    op.execute(
        """
        ALTER TABLE app.owner_devices
            DROP COLUMN location_report_at,
            DROP COLUMN location_report,
            DROP COLUMN location_subject_id
        """
    )
