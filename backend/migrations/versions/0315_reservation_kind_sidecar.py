"""model_reservations' `kind` also admits `sidecar`: a short CPU job's peak, charged for its life.

The on-box AI detectors (deploy/aidetect) load a model on the CPU for each check, about 3 GB
at the peak. The sidecar reads free memory before it loads, but an LLM admitted a moment
later would see the same free gigabytes, so the api charges a row in this ledger for the
check's life and discharges it in a `finally`. Its own kind, not `model`: a check is never in
llama-swap's `/running`, and the drain and discharge-by-name lookups are model-only. It stays
PLANNED, so the PLANNED TTL sweep is its crash backstop and the startup reconcile, which only
judges settled rows, leaves it alone.

Revision ID: 0315
Revises: 0314
Create Date: 2026-12-16
"""

from alembic import op

revision = "0315"
down_revision = "0314"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.model_reservations DROP CONSTRAINT model_reservations_kind_check, "
        "ADD CONSTRAINT model_reservations_kind_check "
        "CHECK (kind IN ('model', 'coder', 'sidecar'))"
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.model_reservations WHERE kind = 'sidecar'")
    op.execute(
        "ALTER TABLE app.model_reservations DROP CONSTRAINT model_reservations_kind_check, "
        "ADD CONSTRAINT model_reservations_kind_check CHECK (kind IN ('model', 'coder'))"
    )
