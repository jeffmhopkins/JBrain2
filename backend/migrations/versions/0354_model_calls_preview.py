"""A model call keeps the opening lines of what it was asked.

Box vitals listed a run of "assistant turn" cards with nothing to say what any of them was
about (owner, 2026-12-22: "just show the first one or two lines in the card as well, so I can
kind of tell at a glance what it is talking about"). `preview` holds the first two lines of
the message that started the work, set by the scope that starts it
(jbrain.model_calls.about), empty when nothing named one. It rides the owner-only row, so the
FORCE RLS on `model_calls` governs it, and the prune clears it once it is older than the
page's widest range.

Revision ID: 0354
Revises: 0353
Create Date: 2026-12-22
"""

from alembic import op

revision = "0354"
down_revision = "0353"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN preview text NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_calls DROP COLUMN preview")
