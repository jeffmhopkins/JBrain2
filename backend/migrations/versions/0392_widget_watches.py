"""Widget watches: a `chat_reminders` row of `kind = 'watch'` that reruns a widget on a schedule,
and the `widget` run kind that records each run (WIDGETS_PLAN.md §6, W3).

A watch reuses the reminder row as a future task does: the session cascade, the retention hold
(an open row keeps its chat), the `has_domain_scope` policy, which covers the new columns with no
change, and the proposal stamps (`proposed_at` set, `approved_at` null: an ask the owner answers
on the receipt card). Every reminder and future-task path filters on its own kind, so a watch row
is never pinged or claimed by them. `fire_at` is the next run; the lane moves it forward in the
same statement that claims the run. `widget_id` cascades, so deleting a widget ends its watch,
and the partial unique index holds a widget to one open watch. `alert_state` is the per-key state
machine (`agent/watchalerts.py`), with the day's push and wake counts beside it.

On `chat_widgets`: `proposed_alert_template` waits beside `proposed_sources` while an ask is
open (the template is in the digest: its words reach the owner's phone), `alert_hold` is how many
runs in a row an alert must hold before it fires (a change to it waits in `proposed_alert_hold`
while the widget is watched, as it decides when the owner's phone is woken), `viewed_at` is the
card's last "seen" ping, `code_by_owner` whether the code was last set by the owner's clean turn
or his Allow (a watch ask says when it wasn't), and `pending_html` a scheduled run's picture left
undrawn because nobody was looking.

The run log's `kind` admits `widget` (last widened by 0280): a watch run has no LLM and so no
`prompt_version`, which only kind `agent` requires.

Revision ID: 0392
Revises: 0391
Create Date: 2026-12-26
"""

from alembic import op

revision = "0392"
down_revision = "0391"
branch_labels = None
depends_on = None

_RUN_KINDS = "'agent', 'integration', 'pipeline', 'subagent', 'coder'"


def _run_kinds(kinds: str) -> None:
    op.execute("ALTER TABLE app.runs DROP CONSTRAINT runs_kind_check")
    op.execute(f"ALTER TABLE app.runs ADD CONSTRAINT runs_kind_check CHECK (kind IN ({kinds}))")


def _reminder_kinds(kinds: str) -> None:
    op.execute("ALTER TABLE app.chat_reminders DROP CONSTRAINT chat_reminders_kind_check")
    op.execute(
        "ALTER TABLE app.chat_reminders ADD CONSTRAINT chat_reminders_kind_check"
        f" CHECK (kind IN ({kinds}))"
    )


def upgrade() -> None:
    _reminder_kinds("'reminder', 'task', 'watch'")
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            ADD COLUMN widget_id uuid REFERENCES app.chat_widgets(id) ON DELETE CASCADE,
            ADD COLUMN every_seconds integer CHECK (every_seconds BETWEEN 60 AND 3600),
            ADD COLUMN expires_at timestamptz,
            ADD COLUMN paused_at timestamptz,
            ADD COLUMN push_when text CHECK (char_length(push_when) <= 160),
            ADD COLUMN wake_when text CHECK (char_length(wake_when) <= 160),
            ADD COLUMN alert_state jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN alert_day date,
            ADD COLUMN pushes_today smallint NOT NULL DEFAULT 0,
            ADD COLUMN wakes_today smallint NOT NULL DEFAULT 0,
            ADD COLUMN failures_in_row smallint NOT NULL DEFAULT 0,
            ADD COLUMN last_watch_run_at timestamptz,
            ADD COLUMN dead_told_at timestamptz,
            ADD CONSTRAINT chat_reminders_watch_shape CHECK (
                kind <> 'watch'
                OR (widget_id IS NOT NULL AND every_seconds IS NOT NULL AND expires_at IS NOT NULL)
            ),
            ADD CONSTRAINT chat_reminders_widget_only_watch CHECK (
                kind = 'watch' OR widget_id IS NULL
            )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX chat_reminders_one_watch_idx ON app.chat_reminders (widget_id)"
        " WHERE kind = 'watch' AND fired_at IS NULL AND canceled_at IS NULL"
    )
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN proposed_alert_template text,
            ADD COLUMN alert_hold smallint NOT NULL DEFAULT 1 CHECK (alert_hold BETWEEN 1 AND 3),
            ADD COLUMN proposed_alert_hold smallint
                CHECK (proposed_alert_hold BETWEEN 1 AND 3),
            ADD COLUMN code_by_owner boolean NOT NULL DEFAULT true,
            ADD COLUMN viewed_at timestamptz,
            ADD COLUMN pending_html text
        """
    )
    _run_kinds(_RUN_KINDS + ", 'widget'")


def downgrade() -> None:
    op.execute("DELETE FROM app.runs WHERE kind = 'widget'")
    _run_kinds(_RUN_KINDS)
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP COLUMN pending_html,
            DROP COLUMN viewed_at,
            DROP COLUMN code_by_owner,
            DROP COLUMN proposed_alert_hold,
            DROP COLUMN alert_hold,
            DROP COLUMN proposed_alert_template
        """
    )
    # Without its kind a watch row would read as a reminder, and every reminder path would
    # ping it.
    op.execute("DELETE FROM app.chat_reminders WHERE kind = 'watch'")
    op.execute("DROP INDEX app.chat_reminders_one_watch_idx")
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            DROP CONSTRAINT chat_reminders_widget_only_watch,
            DROP CONSTRAINT chat_reminders_watch_shape,
            DROP COLUMN dead_told_at,
            DROP COLUMN last_watch_run_at,
            DROP COLUMN failures_in_row,
            DROP COLUMN wakes_today,
            DROP COLUMN pushes_today,
            DROP COLUMN alert_day,
            DROP COLUMN alert_state,
            DROP COLUMN wake_when,
            DROP COLUMN push_when,
            DROP COLUMN paused_at,
            DROP COLUMN expires_at,
            DROP COLUMN every_seconds,
            DROP COLUMN widget_id
        """
    )
    _reminder_kinds("'reminder', 'task'")
