"""`agent_turns.continuation` — where a plan carried on by itself.

An approved plan runs one step per turn with a minute's pause between, and each step's answer
landed straight under the last with nothing to say the plan had resumed on its own: a run of
replies with no question between them read as a glitch (owner 2026-12-17: "we should say
something in the chat log that says that it restarted to continue the plan work"). The
continuation turn now records its step and the plan's step count, `{"step": n, "of": m}`, and
the chat draws a "Continuing plan · step n of m" divider above it, live and on reopen.

Nullable: every turn the owner started, and every turn stored before this, has none. Rides the
table's existing RLS policies and grants.

Revision ID: 0322
Revises: 0321
Create Date: 2026-12-17
"""

from alembic import op

revision = "0322"
down_revision = "0321"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_turns ADD COLUMN continuation jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_turns DROP COLUMN continuation")
