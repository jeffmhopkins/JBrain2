"""`on_device`: a task fired when a watched home-network device goes offline or comes back.

docs/plans/LAN_DEVICES_PLAN.md L2b. A sixth trigger kind on the one task list, as `on_place`
was (0407). What fires it is the device's history in `app.lan_device_spans` (0422): a stretch
opened past the task's cursor is the device coming online, one closed past it is the device
going offline. `device_seen_at` is that cursor, so each change is read once and a restart
reads the ones it missed; like `on_place` its `next_run_at` stays NULL and the clock never
fires it.

`device_id` is SET NULL when the owner stops watching the device, so the task stays (with
its prompt) but never fires; that is also why the completeness CHECK can't ask for one.

Revision ID: 0423
Revises: 0422
Create Date: 2026-12-29
"""

from alembic import op

revision = "0423"
down_revision = "0422"
branch_labels = None
depends_on = None

_KINDS_OLD = "('on_demand', 'once', 'repeat', 'on_command', 'on_place')"
_KINDS_NEW = "('on_demand', 'once', 'repeat', 'on_command', 'on_place', 'on_device')"
_TRIGGERS_OLD = "('schedule', 'manual', 'command', 'place')"
_TRIGGERS_NEW = "('schedule', 'manual', 'command', 'place', 'device')"


def upgrade() -> None:
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_schedule_kind_check")
    op.execute(
        "ALTER TABLE app.tasks ADD CONSTRAINT tasks_schedule_kind_check"
        f" CHECK (schedule_kind IN {_KINDS_NEW})"
    )
    op.execute(
        """
        ALTER TABLE app.tasks
            ADD COLUMN device_id uuid REFERENCES app.lan_devices(id) ON DELETE SET NULL,
            ADD COLUMN device_transition text
                CHECK (device_transition IN ('online', 'offline')),
            ADD COLUMN device_seen_at timestamptz
        """
    )
    # A device task with no direction would never fire, and would look armed.
    op.execute(
        """
        ALTER TABLE app.tasks ADD CONSTRAINT tasks_device_complete
        CHECK (schedule_kind <> 'on_device' OR device_transition IS NOT NULL)
        """
    )
    # The FK's SET NULL looks the tasks up by device when one is removed.
    op.execute(
        "CREATE INDEX tasks_device_id_idx ON app.tasks (device_id) WHERE device_id IS NOT NULL"
    )
    op.execute("ALTER TABLE app.task_runs DROP CONSTRAINT task_runs_trigger_check")
    op.execute(
        "ALTER TABLE app.task_runs ADD CONSTRAINT task_runs_trigger_check"
        f" CHECK (trigger IN {_TRIGGERS_NEW})"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.task_runs WHERE trigger = 'device'")
    op.execute("ALTER TABLE app.task_runs DROP CONSTRAINT task_runs_trigger_check")
    op.execute(
        "ALTER TABLE app.task_runs ADD CONSTRAINT task_runs_trigger_check"
        f" CHECK (trigger IN {_TRIGGERS_OLD})"
    )
    op.execute("DELETE FROM app.tasks WHERE schedule_kind = 'on_device'")
    op.execute("DROP INDEX IF EXISTS app.tasks_device_id_idx")
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_device_complete")
    op.execute(
        "ALTER TABLE app.tasks DROP COLUMN device_seen_at, DROP COLUMN device_transition,"
        " DROP COLUMN device_id"
    )
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_schedule_kind_check")
    op.execute(
        "ALTER TABLE app.tasks ADD CONSTRAINT tasks_schedule_kind_check"
        f" CHECK (schedule_kind IN {_KINDS_OLD})"
    )
