"""Card uploads waiting to become a stack (docs/plans/CARD_VALUES_PLAN.md W4).

A clip or photo is uploaded to the blob store before the stack that holds it is made, so an
upload the owner walks away from (the app closed mid-flow, a failed create) was never freed.
`card_uploads` records each upload's digest and when it landed. While the row stands it holds
the blob (registered in `blob_refs`), and a sweep deletes rows older than a day and frees each
digest unless a stack, or anything else, now holds it. `general`, like the stacks.

A card also gains `finish`: holo, reverse holo or plain (`non_holo`), read off the card or set
by the owner, so a copy is priced as the finish it is rather than always as the holofoil.

Revision ID: 0416
Revises: 0415
Create Date: 2026-12-28
"""

from alembic import op

revision = "0416"
down_revision = "0415"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.card_uploads (
            sha256       text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            media_type   text NOT NULL CHECK (char_length(media_type) BETWEEN 1 AND 100),
            domain_code  text NOT NULL DEFAULT 'general' REFERENCES app.domains(code),
            created_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX card_uploads_created_idx ON app.card_uploads (created_at)")
    op.execute("ALTER TABLE app.card_uploads ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.card_uploads FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY card_uploads_domain ON app.card_uploads
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.card_uploads TO jbrain_app")
    op.execute(
        "ALTER TABLE app.card_stack_cards ADD COLUMN finish text NOT NULL DEFAULT 'unknown'"
        " CHECK (finish IN ('holo', 'reverse_holo', 'non_holo', 'unknown'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.card_stack_cards DROP COLUMN finish")
    op.execute("DROP TABLE app.card_uploads")
