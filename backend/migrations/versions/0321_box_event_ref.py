"""`box_events.ref` — whose work a row narrates.

A prefill row is one run's wait, but the chat's status line read the newest open row from
anywhere on the box. At 05:01 on 2026-12-17 the music video chat read "Reading what
gmail_search returned" while the 05:00 Email overview task read its search results (owner:
"we have bleed through"). The row now carries the run's `model_calls.About.ref`
("chat:<uuid>", "task:<uuid>"), so a chat shows only its own reading. Empty for a row whose
caller named no ref, and for every row before this one.

Revision ID: 0321
Revises: 0320
Create Date: 2026-12-17
"""

from alembic import op

revision = "0321"
down_revision = "0320"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.box_events ADD COLUMN ref text NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE app.box_events DROP COLUMN ref")
