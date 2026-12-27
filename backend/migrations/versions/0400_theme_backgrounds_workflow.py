"""Seed the nightly chat-background run (theme_backgrounds.py; DESIGN.md "Theming").

`nightly_theme_backgrounds` runs `refresh_theme_backgrounds` daily at 02:30 owner-local (the
owner's display timezone when one is set and valid; else 07:30 UTC, the small hours in US
Eastern), with a manual trigger for run-now on Ops -> Automations. 02:30 sits clear of the
other overnight work: the tool-use review at 01:00, the wiki's prune and refresh at 02:13,
and the tasks from 03:00. The action only marks the night due; the api's painter makes each
nightly theme's set, so a theme with nightly off is never touched.

The action is not in the `app.actions` seed (its RLS test asserts the exact shipped set), so
like 0318 this references it by name only; the action ships in the same PR.

Revision ID: 0400
Revises: 0399
Create Date: 2026-12-27
"""

import json

from alembic import op

revision = "0400"
down_revision = "0399"
branch_labels = None
depends_on = None

_SCHEDULE = "00000000-0000-0000-0000-000000130001"
_TRIGGER = "00000000-0000-0000-0000-000000130002"
_PIPELINE = "nightly_theme_backgrounds"
_DESCRIPTION = (
    "Make a fresh set of chat background pictures for every theme that asks for one each night."
)


def _q(value: str) -> str:
    """A single-quoted SQL string literal (trusted module constants)."""
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    steps = json.dumps([{"action": "refresh_theme_backgrounds", "action_version": 1, "params": {}}])
    op.execute(
        "INSERT INTO app.pipelines (name, version, steps, description)"
        f" VALUES ({_q(_PIPELINE)}, 1, cast({_q(steps)} AS jsonb), {_q(_DESCRIPTION)})"
    )
    # The owner's zone, as 0318 reads it: an unknown zone is never stored, since the tick would
    # fail on it every night.
    op.execute(
        f"""
        DO $$
        DECLARE
            tz text;
            at_time text;
            today timestamp;
        BEGIN
            SELECT s.value #>> '{{}}' INTO tz FROM app.settings s
             WHERE s.key = 'owner_timezone'
               AND EXISTS (SELECT 1 FROM pg_timezone_names z WHERE z.name = s.value #>> '{{}}');
            IF tz IS NULL THEN
                tz := 'UTC';
                at_time := '07:30';
            ELSE
                at_time := '02:30';
            END IF;
            today := date_trunc('day', now() AT TIME ZONE tz);
            INSERT INTO app.schedules
                (id, schedule_kind, interval_seconds, schedule_freq, schedule_time, timezone,
                 next_run_at, enabled)
            VALUES (
                '{_SCHEDULE}', 'repeat', NULL, 'daily', at_time, tz,
                (today + at_time::interval
                   + CASE WHEN now() AT TIME ZONE tz >= today + at_time::interval
                          THEN interval '1 day' ELSE interval '0' END) AT TIME ZONE tz,
                true
            );
        END $$
        """
    )
    op.execute(
        "INSERT INTO app.triggers (id, on_schedule_id, pipeline, manual, enabled)"
        f" VALUES ('{_TRIGGER}', '{_SCHEDULE}', {_q(_PIPELINE)}, true, true)"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM app.triggers WHERE id = '{_TRIGGER}'")
    op.execute(f"DELETE FROM app.schedules WHERE id = '{_SCHEDULE}'")
    op.execute(f"DELETE FROM app.pipelines WHERE name = {_q(_PIPELINE)} AND version = 1")
