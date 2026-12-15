"""How fast a prefill is eating its prompt.

`progress` (0169) says how far into its prompt a prefill is; the top bar's vitals strip wants
the other reading too — the speed, in tokens/sec, drawn as its own trace beside the decode
rate while the box is reading. It lives on the row for the reason `progress` does: the turn
that measures it and the api that streams it to the PWA are usually different processes.

NULL whenever there is no reading: a weights read (not a prefill), and the first seconds of a
prefill before llama-server's counter has moved twice.

Revision ID: 0312
Revises: 0311
Create Date: 2026-12-15
"""

from alembic import op

revision = "0312"
down_revision = "0311"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.box_events ADD COLUMN prefill_tps double precision")


def downgrade() -> None:
    op.execute("ALTER TABLE app.box_events DROP COLUMN prefill_tps")
