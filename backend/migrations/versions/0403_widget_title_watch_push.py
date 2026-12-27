"""A widget's display title, and a watch's last push (WIDGETS_PLAN.md §7, the watch UI).

`chat_widgets.title` is the name the owner reads ("Where's the ISS") where the slug
("wheres-the-iss") was shown: the card, the Tasks rows, the floating watch button, the approval
card and the push. Optional, at most 60 characters; without one the app shows the slug
prettified. `chat_reminders.last_push_at` and `last_push_line` are a watch's newest push and
its words, for the "Pushed 9:12 AM: ..." line and the chats list's *pushed* pill; the line is
the push's own body, at most 300 characters.

Both are columns of tables whose RLS policies already cover every column of their rows
(`chat_widgets` by its stamped domain, `chat_reminders` by its own), so no policy changes.

Revision ID: 0403
Revises: 0402
Create Date: 2026-12-27
"""

from alembic import op

revision = "0403"
down_revision = "0402"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN title text,
            ADD CONSTRAINT chat_widgets_title_len CHECK (char_length(title) <= 60)
        """
    )
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            ADD COLUMN last_push_at timestamptz,
            ADD COLUMN last_push_line text,
            ADD CONSTRAINT chat_reminders_last_push_line_len
                CHECK (char_length(last_push_line) <= 300)
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_reminders
            DROP CONSTRAINT chat_reminders_last_push_line_len,
            DROP COLUMN last_push_line,
            DROP COLUMN last_push_at
        """
    )
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_title_len,
            DROP COLUMN title
        """
    )
