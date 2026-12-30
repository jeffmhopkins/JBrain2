"""Box vitals remembers which model calls ran walled, so a turn's peek hides their words.

A call made inside a firewalled scope (a chat with health or location access, a scheduled
task granted those tools, a note pass over a health note, any worker job) streams none of
its words (`model_calls.About.walled`). The turn peek and the calls stream also show what a
turn said from its transcript and live mirror, which know nothing of that scope; `walled` on
the row is what they read to hide those too. Only ever set, never cleared: rows written
before this column default to false and keep the chat-scope check they had. A chat a walled
turn spoke in stays walled (what it read is still in the chat's context), looked up by ref
through the small partial index.

Revision ID: 0431
Revises: 0430
Create Date: 2026-12-30
"""

from alembic import op

revision = "0431"
down_revision = "0430"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN walled boolean NOT NULL DEFAULT false")
    op.execute("CREATE INDEX model_calls_walled_ref_idx ON app.model_calls (ref) WHERE walled")


def downgrade() -> None:
    op.execute("DROP INDEX app.model_calls_walled_ref_idx")
    op.execute("ALTER TABLE app.model_calls DROP COLUMN walled")
