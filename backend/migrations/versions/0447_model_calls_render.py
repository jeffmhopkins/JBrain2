"""Box vitals lists image and music renders beside the model calls, with what they were asked.

A render held the GPU with nothing in the calls list to say what it was: the graph's Images
lane came from `app.box_events`, whose row carries a model and a size but no prompt and no
caller (owner, 2027-01-01: "their prompt and where they're going, what model they're using").
A render now opens a `model_calls` row like any call, and these two columns hold what only a
render has: the whole prompt it was given (the `preview` column keeps two lines of it) and its
size and steps. The prompt is dropped with the preview once no range shows it, and never kept
for a render made inside a firewalled scope.

Revision ID: 0447
Revises: 0446
Create Date: 2027-01-01
"""

from alembic import op

revision = "0447"
down_revision = "0446"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN prompt text NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE app.model_calls ADD COLUMN detail text NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_calls DROP COLUMN detail")
    op.execute("ALTER TABLE app.model_calls DROP COLUMN prompt")
