"""A model call says who set it going, and a running one what it is writing.

The owner watched two "assistant turn" cards on Box vitals and had to ask whether they were
his: they were calls the debug console made, with nothing on the card to say so (owner,
2026-12-17: "Box vitals should say source was debug token, and ideally each running now
should show a 1 line streaming stream of text from the turn that's active"). Each row now
carries:

- `via`: who set the work going when it was not the owner's own app ("debug token"), empty
  otherwise (jbrain.model_calls.mark_via);
- `live_text`: the newest ~160 characters a running call streamed, rewritten with its live
  token count every two seconds and cleared when it settles, so no answer outlives its call
  here. It rides the existing owner-only row, so the FORCE RLS on `model_calls` governs both.

Revision ID: 0324
Revises: 0323
Create Date: 2026-12-17
"""

from alembic import op

revision = "0324"
down_revision = "0323"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.model_calls ADD COLUMN via text NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE app.model_calls ADD COLUMN live_text text")


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_calls DROP COLUMN live_text")
    op.execute("ALTER TABLE app.model_calls DROP COLUMN via")
