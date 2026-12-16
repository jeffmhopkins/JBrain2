"""Run the tool-use review as workflow actions, and announce its reports from the web process.

The review shipped (0317) on a hidden loop in the web process with its night fixed in code. It
is now two in-code actions the worker runs (toolreview/nightly.py; see
docs/reference/TOOL_USE_REVIEW.md), so its schedule, on/off switch, run-now and run history
are the owner's on Ops -> Automations:

- `nightly_tool_review` runs `review_tool_use` daily at 01:00 owner-local (the owner's display
  timezone when one is set and valid; else 06:00 UTC, the small hours in US Eastern), with a
  manual trigger for run-now. It starts enabled unless the owner had switched the review off
  through 0317's debug switch (`tool_review_enabled`, which this retires).
- `tool_review_report` runs `write_tool_review_report` on demand only (an `on_demand` schedule
  the tick never fires), so run-now on Ops rewrites last week's report.

Neither action is in the `app.actions` seed (its RLS test asserts the exact shipped set), so
like 0096 and 0162 this references them by name only; the actions ship in the same PR.

`tool_review_reports.announced_at` records that the owner was notified of a delivered report:
the worker writes the report, but only the web process holds the notification feed, so it
announces each delivered, unannounced report. Reports written before this migration were
announced by the old loop when they were delivered.

Revision ID: 0318
Revises: 0317
Create Date: 2026-12-16
"""

import json

from alembic import op

revision = "0318"
down_revision = "0317"
branch_labels = None
depends_on = None

_REVIEW_SCHEDULE = "00000000-0000-0000-0000-000000120001"
_REVIEW_TRIGGER = "00000000-0000-0000-0000-000000120002"
_REPORT_SCHEDULE = "00000000-0000-0000-0000-000000120003"
_REPORT_TRIGGER = "00000000-0000-0000-0000-000000120004"
_PIPELINES = (
    (
        "nightly_tool_review",
        "review_tool_use",
        "Review the last week's agent conversations for tool-calling mistakes on the local "
        "model, and write last week's report when it is due.",
    ),
    (
        "tool_review_report",
        "write_tool_review_report",
        "Rewrite last week's tool-use report from the stored reviews and post it as a chat.",
    ),
)


def _q(value: str) -> str:
    """A single-quoted SQL string literal (trusted module constants)."""
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    op.execute("ALTER TABLE app.tool_review_reports ADD COLUMN announced_at timestamptz")
    op.execute("UPDATE app.tool_review_reports SET announced_at = created_at")
    for name, action, description in _PIPELINES:
        steps = json.dumps([{"action": action, "action_version": 1, "params": {}}])
        op.execute(
            "INSERT INTO app.pipelines (name, version, steps, description)"
            f" VALUES ({_q(name)}, 1, cast({_q(steps)} AS jsonb), {_q(description)})"
        )
    # The owner's zone is read where the migration can see it (RLS may hide app.settings from
    # the migrating role, which then falls back to UTC); an unknown zone is never stored, since
    # the tick would fail on it every night.
    op.execute(
        f"""
        DO $$
        DECLARE
            tz text;
            at_time text;
            today timestamp;
            on_ boolean;
        BEGIN
            SELECT s.value #>> '{{}}' INTO tz FROM app.settings s
             WHERE s.key = 'owner_timezone'
               AND EXISTS (SELECT 1 FROM pg_timezone_names z WHERE z.name = s.value #>> '{{}}');
            -- 0317's debug switch, honored: an owner who turned the review off keeps it off.
            SELECT coalesce(bool_and(s.value <> 'false'::jsonb), true) INTO on_ FROM app.settings s
             WHERE s.key = 'tool_review_enabled';
            IF tz IS NULL THEN
                tz := 'UTC';
                at_time := '06:00';
            ELSE
                at_time := '01:00';
            END IF;
            today := date_trunc('day', now() AT TIME ZONE tz);
            INSERT INTO app.schedules
                (id, schedule_kind, interval_seconds, schedule_freq, schedule_time, timezone,
                 next_run_at, enabled)
            VALUES (
                '{_REVIEW_SCHEDULE}', 'repeat', NULL, 'daily', at_time, tz,
                (today + at_time::interval
                   + CASE WHEN now() AT TIME ZONE tz >= today + at_time::interval
                          THEN interval '1 day' ELSE interval '0' END) AT TIME ZONE tz,
                on_
            );
        END $$
        """
    )
    # The trigger's switch follows the schedule's: the Automations card flips both together.
    op.execute(
        "INSERT INTO app.triggers (id, on_schedule_id, pipeline, manual, enabled)"
        f" SELECT '{_REVIEW_TRIGGER}', '{_REVIEW_SCHEDULE}', 'nightly_tool_review', true, s.enabled"
        f" FROM app.schedules s WHERE s.id = '{_REVIEW_SCHEDULE}'"
    )
    op.execute("DELETE FROM app.settings WHERE key = 'tool_review_enabled'")
    # on_demand: no next_run_at, so the tick never fires it; only run-now does.
    op.execute(
        "INSERT INTO app.schedules (id, schedule_kind, interval_seconds, timezone,"
        " next_run_at, enabled)"
        f" VALUES ('{_REPORT_SCHEDULE}', 'on_demand', NULL, 'UTC', NULL, true)"
    )
    op.execute(
        "INSERT INTO app.triggers (id, on_schedule_id, pipeline, manual)"
        f" VALUES ('{_REPORT_TRIGGER}', '{_REPORT_SCHEDULE}', 'tool_review_report', true)"
    )


def downgrade() -> None:
    for trigger in (_REVIEW_TRIGGER, _REPORT_TRIGGER):
        op.execute(f"DELETE FROM app.triggers WHERE id = '{trigger}'")
    for schedule in (_REVIEW_SCHEDULE, _REPORT_SCHEDULE):
        op.execute(f"DELETE FROM app.schedules WHERE id = '{schedule}'")
    for name, _action, _description in _PIPELINES:
        op.execute(f"DELETE FROM app.pipelines WHERE name = {_q(name)} AND version = 1")
    op.execute("ALTER TABLE app.tool_review_reports DROP COLUMN announced_at")
