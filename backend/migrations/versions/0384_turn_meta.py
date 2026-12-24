"""What the owner's chat message points at: quotes, a correction, an edit.

The chat's message menu (docs/reference/DESIGN.md "The message menu") lets the owner quote earlier
messages by reference, correct an older one, or edit and rerun the latest. The owner's turn keeps
those references so a reopened chat draws them again: `{"refs": [{kind, role, seq, at, excerpt}],
"edited": true}`, NULL on every other turn. A column on the existing table, under its RLS.

Editing the latest message takes that exchange back off the chat (`AgentTranscript.
rewind_last_exchange`), so the app role gains DELETE on `agent_turns`; until now a turn left only
with its chat (ON DELETE CASCADE). The owner-only policy (0020) covers DELETE, and the share and
chat-search policies are SELECT-only, so no other principal can remove a turn.

Revision ID: 0384
Revises: 0383
Create Date: 2026-12-24
"""

from alembic import op

revision = "0384"
down_revision = "0383"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_turns ADD COLUMN meta jsonb")
    op.execute("GRANT DELETE ON app.agent_turns TO jbrain_app")


def downgrade() -> None:
    op.execute("REVOKE DELETE ON app.agent_turns FROM jbrain_app")
    op.execute("ALTER TABLE app.agent_turns DROP COLUMN meta")
