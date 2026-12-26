"""`chat_widgets` controls, the owner's values for them, and the last drawn HTML's hash
(WIDGETS_PLAN.md §5, §5b, W2).

`controls` is the widget's declared inputs and buttons, approved with its sources (an input may
fill a declared `{slot}` in a source URL, so the ranges are part of what leaves the box);
`proposed_controls` and `proposed_pad` wait beside `proposed_sources` while an ask is open (the
pad flag is in the digest too: a run with the pad reads the chat's own files). `control_values` is
what the owner last set on the card: only the owner's own PUT writes it, never a turn, so no
tainted turn can steer a slot. `last_html_sha` lets a run whose HTML came out byte-identical
reuse the last picture instead of opening another Chromium page.

Revision ID: 0391
Revises: 0390
Create Date: 2026-12-26
"""

from alembic import op

revision = "0391"
down_revision = "0390"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN controls jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN proposed_controls jsonb,
            ADD COLUMN proposed_pad boolean,
            ADD COLUMN control_values jsonb NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN last_html_sha text,
            ADD CONSTRAINT chat_widgets_controls_count CHECK (jsonb_array_length(controls) <= 12)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_controls_count,
            DROP COLUMN last_html_sha,
            DROP COLUMN control_values,
            DROP COLUMN proposed_pad,
            DROP COLUMN proposed_controls,
            DROP COLUMN controls
        """
    )
