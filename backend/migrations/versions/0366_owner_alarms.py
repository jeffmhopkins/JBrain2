"""`owner_alarms`: the alarms and timers the owner's phone rings from its own clock.

docs/archive/OWNER_NOTIFICATIONS_PLAN.md N3. Owner, 2026-12-22: jbrain's own alarm system on the
phone, not the phone's Clock app, and separate from the desk panel's alarms (0236). The box
holds the list; the phone keeps a synced copy and rings from it, so an alarm goes off with the
box out of reach.

- **alarm**: `minute` past midnight in `zone`, on the `days` mask (bit 0 Monday … bit 6
  Sunday, the panel's convention), 0 = once. A one-off carries `ring_at`, the one instant it
  rings, fixed when it is set, moved or switched back on: otherwise "the next 6:30" would be
  tomorrow's for ever on a phone that never reported the ring.
- **timer**: `duration_s`, ending at `fire_at`.
- **Sync by version.** Every insert and update takes the next value of one sequence, so the
  phone asks for "everything after the version I hold". The trigger takes it under a
  table-wide lock held to commit, so versions commit in order: a phone that saw version 42
  can never later be handed a 41 it skipped. A delete is a tombstone
  (`deleted_at`) so the phone hears about it; the owner's routes never show one.
- `last_event` is what the phone last reported (rang, stopped, snoozed, missed).
- At most 50 live rows (a timer finished 15 minutes ago no longer counts), held by a trigger
  under an advisory lock taken once per statement, as 0236 does.

RLS: owner only.

Revision ID: 0366
Revises: 0365
Create Date: 2026-12-22
"""

from alembic import op

revision = "0366"
down_revision = "0365"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE app.owner_alarm_version AS bigint")
    op.execute(
        """
        CREATE TABLE app.owner_alarms (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            kind text NOT NULL CHECK (kind IN ('alarm', 'timer')),
            label text NOT NULL DEFAULT '' CHECK (char_length(label) <= 80),
            minute smallint CHECK (minute BETWEEN 0 AND 1439),
            days smallint NOT NULL DEFAULT 0 CHECK (days BETWEEN 0 AND 127),
            zone text NOT NULL DEFAULT 'America/New_York' CHECK (zone ~ '^[A-Za-z0-9_+/-]{1,64}$'),
            duration_s integer CHECK (duration_s BETWEEN 1 AND 86400),
            fire_at timestamptz,
            ring_at timestamptz,
            sound text NOT NULL DEFAULT 'beacon' CHECK (sound IN ('beacon', 'chime', 'rise')),
            snooze_min smallint NOT NULL DEFAULT 10 CHECK (snooze_min BETWEEN 1 AND 30),
            enabled boolean NOT NULL DEFAULT true,
            session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            last_event text CHECK (last_event IN ('rang', 'stopped', 'snoozed', 'missed')),
            last_event_at timestamptz,
            version bigint NOT NULL,
            deleted_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (
                (kind = 'alarm' AND minute IS NOT NULL AND duration_s IS NULL)
                OR (kind = 'timer' AND duration_s IS NOT NULL AND fire_at IS NOT NULL
                    AND minute IS NULL)
            )
        )
        """
    )
    op.execute("CREATE INDEX owner_alarms_version ON app.owner_alarms (version)")
    op.execute("CREATE INDEX owner_alarms_live ON app.owner_alarms (kind) WHERE deleted_at IS NULL")
    op.execute(
        """
        CREATE FUNCTION app.owner_alarms_guard() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, app AS $$
        BEGIN
            -- One writer at a time, to commit: the cap's count is true, and versions are
            -- handed out in the order they become visible.
            PERFORM pg_advisory_xact_lock(hashtextextended('owner_alarms', 0));
            -- A timer long finished holds no place: a phone that never reported it must not
            -- fill the cap with rows the owner can't see.
            IF TG_OP = 'INSERT'
                AND (SELECT count(*) FROM app.owner_alarms
                     WHERE deleted_at IS NULL
                       AND NOT (kind = 'timer' AND fire_at < now() - interval '15 minutes')
                    ) >= 50 THEN
                RAISE EXCEPTION 'at most 50 alarms and timers' USING ERRCODE = 'check_violation';
            END IF;
            NEW.version := nextval('app.owner_alarm_version');
            NEW.updated_at := now();
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER owner_alarms_guard BEFORE INSERT OR UPDATE ON app.owner_alarms
        FOR EACH ROW EXECUTE FUNCTION app.owner_alarms_guard()
        """
    )
    # The same lock once per statement, before any row is locked: a statement touching many
    # rows (a chat's delete nulling session_id) must not hold row 1 while it waits for the
    # lock a single-row write holding row 2 already has.
    op.execute(
        """
        CREATE FUNCTION app.owner_alarms_lock() RETURNS trigger
        LANGUAGE plpgsql SET search_path = pg_catalog, app AS $$
        BEGIN
            PERFORM pg_advisory_xact_lock(hashtextextended('owner_alarms', 0));
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER owner_alarms_lock BEFORE INSERT OR UPDATE ON app.owner_alarms
        FOR EACH STATEMENT EXECUTE FUNCTION app.owner_alarms_lock()
        """
    )
    op.execute("ALTER TABLE app.owner_alarms ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.owner_alarms FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY owner_alarms_owner ON app.owner_alarms "
        "USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON app.owner_alarms TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.owner_alarm_version TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.owner_alarms")
    op.execute("DROP FUNCTION app.owner_alarms_guard()")
    op.execute("DROP FUNCTION app.owner_alarms_lock()")
    op.execute("DROP SEQUENCE app.owner_alarm_version")
