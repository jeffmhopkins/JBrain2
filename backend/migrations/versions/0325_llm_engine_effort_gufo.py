"""`llm_engine_effort` takes the Gufo engine (GUFO_ENGINE_PLAN G2).

Gufo serves one model for every local call, as the Pooled engine does, so the owner sets its
reasoning levels per task and tier the same way. 0220 left the engine CHECK to be widened by
the next engine with a sole model; this is that widening, with no change to the table's shape
or its firewall. The downgrade deletes Gufo's rows before narrowing the CHECK back, since the
narrowed constraint would refuse them.

Revision ID: 0325
Revises: 0324
Create Date: 2026-12-17
"""

from alembic import op

revision = "0325"
down_revision = "0324"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.llm_engine_effort DROP CONSTRAINT llm_engine_effort_engine_check")
    op.execute(
        "ALTER TABLE app.llm_engine_effort ADD CONSTRAINT llm_engine_effort_engine_check "
        "CHECK (engine IN ('flash-next', 'gufo'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.llm_engine_effort WHERE engine = 'gufo'")
    op.execute("ALTER TABLE app.llm_engine_effort DROP CONSTRAINT llm_engine_effort_engine_check")
    op.execute(
        "ALTER TABLE app.llm_engine_effort ADD CONSTRAINT llm_engine_effort_engine_check "
        "CHECK (engine IN ('flash-next'))"
    )
