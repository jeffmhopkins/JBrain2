"""`on_place`: a task fired when the owner arrives at or leaves a saved place.

The owner, 2026-12-27: "a push notification that says Jeff arrived home … every time it
recognized that I am the home location", and "watchers are supposed to be short-term …
maybe we need a task trigger to be in location as well". A fifth trigger kind on the one
task list, as `on_command` was (0181), rather than a parallel system.

What fires it is the `location.geofence_transition` event the fix ingest already emits
(locations/geofence.py), whose hysteresis (two confirming fixes in, clear of a 50 m buffer
out) is what keeps a phone parked on a fence edge from firing it twice. `place_seen_at` is the
task's cursor over those events, so each crossing is read once; like `on_demand` its
`next_run_at` stays NULL and the clock never fires it.

Revision ID: 0407
Revises: 0406
Create Date: 2026-12-27
"""

from alembic import op

revision = "0407"
down_revision = "0406"
branch_labels = None
depends_on = None

_KINDS_OLD = "('on_demand', 'once', 'repeat', 'on_command')"
_KINDS_NEW = "('on_demand', 'once', 'repeat', 'on_command', 'on_place')"
_TRIGGERS_OLD = "('schedule', 'manual', 'command')"
_TRIGGERS_NEW = "('schedule', 'manual', 'command', 'place')"


def upgrade() -> None:
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_schedule_kind_check")
    op.execute(
        "ALTER TABLE app.tasks ADD CONSTRAINT tasks_schedule_kind_check"
        f" CHECK (schedule_kind IN {_KINDS_NEW})"
    )
    op.execute(
        """
        ALTER TABLE app.tasks
            ADD COLUMN place_entity_id uuid,
            ADD COLUMN place_transition text
                CHECK (place_transition IN ('enter', 'exit')),
            ADD COLUMN place_seen_at timestamptz
        """
    )
    # A place task with no place or no direction would never fire, and would look armed.
    op.execute(
        """
        ALTER TABLE app.tasks ADD CONSTRAINT tasks_place_complete
        CHECK (
            schedule_kind <> 'on_place'
            OR (place_entity_id IS NOT NULL AND place_transition IS NOT NULL)
        )
        """
    )
    op.execute("ALTER TABLE app.task_runs DROP CONSTRAINT task_runs_trigger_check")
    op.execute(
        "ALTER TABLE app.task_runs ADD CONSTRAINT task_runs_trigger_check"
        f" CHECK (trigger IN {_TRIGGERS_NEW})"
    )
    # Every tick reads each place task's newest crossing past its cursor; without this it walks
    # the whole append-only event log once per armed task a minute. Keyed on time alone: under
    # RLS the payload's `->>` isn't leakproof, so it couldn't serve as an index condition, and
    # the few crossings a day past a cursor are cheap to filter.
    op.execute(
        """
        CREATE INDEX events_geofence_place_idx ON app.events (occurred_at DESC)
        WHERE type = 'location.geofence_transition'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS app.events_geofence_place_idx")
    op.execute("DELETE FROM app.task_runs WHERE trigger = 'place'")
    op.execute("ALTER TABLE app.task_runs DROP CONSTRAINT task_runs_trigger_check")
    op.execute(
        "ALTER TABLE app.task_runs ADD CONSTRAINT task_runs_trigger_check"
        f" CHECK (trigger IN {_TRIGGERS_OLD})"
    )
    op.execute("DELETE FROM app.tasks WHERE schedule_kind = 'on_place'")
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_place_complete")
    op.execute(
        "ALTER TABLE app.tasks DROP COLUMN place_seen_at, DROP COLUMN place_transition,"
        " DROP COLUMN place_entity_id"
    )
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_schedule_kind_check")
    op.execute(
        "ALTER TABLE app.tasks ADD CONSTRAINT tasks_schedule_kind_check"
        f" CHECK (schedule_kind IN {_KINDS_OLD})"
    )
