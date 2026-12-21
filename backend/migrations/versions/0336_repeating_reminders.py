"""A reminder that repeats: one row per occurrence, tied by `series_id`.

The owner asked for "a repeat timer like if I want one every hour", with limits (2026-12-21).
A series is `repeat_count` occurrences `repeat_every_minutes` apart, counted from
`repeat_anchor` (the first one's time), and `repeat_index` is which one a row is. Only the
next occurrence is ever open: when one's turn is claimed the claim inserts the one after, so a
cancel of the open row ends the series, and a snoozed or moved occurrence leaves the cadence
where it was. The unique index makes that insert idempotent when a turn that could not start
is handed back and claimed again. The new columns ride the existing row and its RLS policy.

Revision ID: 0336
Revises: 0335
Create Date: 2026-12-21
"""

from alembic import op

revision = "0336"
down_revision = "0335"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            ADD COLUMN series_id uuid,
            ADD COLUMN repeat_every_minutes integer,
            ADD COLUMN repeat_count integer,
            ADD COLUMN repeat_index integer NOT NULL DEFAULT 0,
            ADD COLUMN repeat_anchor timestamptz
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX chat_reminders_series_idx ON app.chat_reminders"
        " (series_id, repeat_index) WHERE series_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX app.chat_reminders_series_idx")
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            DROP COLUMN series_id,
            DROP COLUMN repeat_every_minutes,
            DROP COLUMN repeat_count,
            DROP COLUMN repeat_index,
            DROP COLUMN repeat_anchor
        """
    )
