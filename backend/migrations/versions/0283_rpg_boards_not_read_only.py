"""An owner roll's hidden boards are invisible inside a read-only transaction.

`docs/plans/SCIFI_RPG_PLAN.md` §2 and §11: the faces under each section stay the server's
secret until tapped. The debug SQL console runs owner-level read-only transactions, so without
this it could read a pending roll's boards before the taps. The same one-way door as 0242's
credential rows: Postgres refuses to make a read-only transaction read-write once it has run a
query, so no statement can open it. The runner reads boards in ordinary transactions.

Revision ID: 0283
Revises: 0282
Create Date: 2026-12-08
"""

from alembic import op

revision = "0283"
down_revision = "0282"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE POLICY rpg_hidden_rolls_not_read_only ON app.rpg_hidden_rolls
        AS RESTRICTIVE FOR SELECT
        USING (current_setting('transaction_read_only') <> 'on')
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY rpg_hidden_rolls_not_read_only ON app.rpg_hidden_rolls")
