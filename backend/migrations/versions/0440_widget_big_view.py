"""A widget's big view (WIDGET_HELPERS_PLAN.md §4.3, W4c).

`big_view_id` is the chat image of the newest canvas figure shown for the widget (a bigger map,
a week's chart), so the widget's card can offer *Open the big view*. The canvas tool sets it
when a shown figure names its widget; nothing else does.

A column of `chat_widgets`, whose `has_domain_scope` policy already covers every column of its
rows, so no policy changes.

Revision ID: 0440
Revises: 0439
Create Date: 2026-12-31
"""

from alembic import op

revision = "0440"
down_revision = "0439"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.chat_widgets ADD COLUMN big_view_id uuid")


def downgrade() -> None:
    op.execute("ALTER TABLE app.chat_widgets DROP COLUMN big_view_id")
