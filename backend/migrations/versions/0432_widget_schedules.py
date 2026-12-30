"""A widget's standing schedule (WIDGET_HELPERS_PLAN.md §2, W2).

A watch expires within 48 hours, so nothing could run a widget "every weekday morning". A
widget may now carry one `schedule`: daily, weekdays or weekly at 1 to 4 local times
(`{"freq": "weekdays", "times": ["07:00"], "days": [], "tz": "America/New_York"}`).
`next_run_at` is when the lane next runs it, null with no schedule; `schedule_failures` counts
failed scheduled runs in a row, for the one push that says it keeps failing.

Columns of `chat_widgets`, whose RLS policy already covers every column of its rows by the
widget's stamped domain, so no policy changes; the partial index serves the lane's due scan.

Revision ID: 0432
Revises: 0431
Create Date: 2026-12-30
"""

from alembic import op

revision = "0432"
down_revision = "0431"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN schedule jsonb,
            ADD COLUMN next_run_at timestamptz,
            ADD COLUMN schedule_failures smallint NOT NULL DEFAULT 0,
            ADD CONSTRAINT chat_widgets_schedule_shape CHECK (
                schedule IS NULL
                OR (jsonb_typeof(schedule) = 'object' AND octet_length(schedule::text) <= 1024)
            ),
            ADD CONSTRAINT chat_widgets_next_run_needs_schedule
                CHECK (next_run_at IS NULL OR schedule IS NOT NULL)
        """
    )
    op.execute(
        "CREATE INDEX chat_widgets_next_run_at ON app.chat_widgets (next_run_at)"
        " WHERE next_run_at IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX app.chat_widgets_next_run_at")
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_next_run_needs_schedule,
            DROP CONSTRAINT chat_widgets_schedule_shape,
            DROP COLUMN schedule_failures,
            DROP COLUMN next_run_at,
            DROP COLUMN schedule
        """
    )
