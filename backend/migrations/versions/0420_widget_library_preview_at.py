"""When a library widget's picture was drawn.

The library page showed the picture packed at save as if it were current, so a countdown widget
read a day and eight hours to a launch that was a day and three hours off (owner, 2026-12-28).
The page now has a Refresh that runs the item on its own and keeps the new picture, and says how
old the picture is; `preview_at` is that time. Null for an item saved before this, whose picture
is as old as its save.

Revision ID: 0420
Revises: 0419
Create Date: 2026-12-28
"""

from alembic import op

revision = "0420"
down_revision = "0419"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.widget_library ADD COLUMN preview_at timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE app.widget_library DROP COLUMN preview_at")
