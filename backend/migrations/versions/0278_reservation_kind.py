"""model_reservations gains `kind`: `model` (the default, every row so far) or `coder`.

A Coder sandbox's memory is charged in the same ledger as a model load
(CODER_SESSIONS_PLAN §3 Memory budget), under the name `coder:<sid>` that no model can have.
`source` names the writing process, not what the row is, and the startup reconcile deletes
every settled row llama-swap does not list, so without an explicit kind a running sandbox's
charge would be dropped on the next api restart. The reconcile and the TTL expiry skip
`coder` rows; the Coder bookkeeping sweep owns them instead.

Text with a CHECK rather than an enum, like `phase`; owner-only RLS is inherited from the
table, unchanged.

Revision ID: 0278
Revises: 0277
Create Date: 2026-12-07
"""

from alembic import op

revision = "0278"
down_revision = "0277"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.model_reservations ADD COLUMN kind text NOT NULL DEFAULT 'model' "
        "CONSTRAINT model_reservations_kind_check CHECK (kind IN ('model', 'coder'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.model_reservations DROP COLUMN kind")
