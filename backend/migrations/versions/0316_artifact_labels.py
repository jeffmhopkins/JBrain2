"""`artifact_labels` — the owner's and jerv's names, notes and keeper marks on a chat's artifacts.

A chat's Artifacts panel is folded from its transcript (the images, tracks, videos, reports
and uploads it holds), so nothing on the box remembered which of forty renders was the one
the owner liked, and jerv could only find an earlier image by spotting its id in an old
tool result. A label is the small piece of state that fixes that: a name, a free-text note
and a keeper flag, set from the panel or by jerv's `name_artifact`, and searched by
`find_artifacts`.

One row per (session, artifact key). The key is the panel's own (`img:<id>`, `music:<id>`,
`att:<id>`, ...), so the label follows the artifact without a column per id kind; a key
whose artifact later leaves the transcript leaves only a dead label behind, never a broken
one. `domain_code` is stamped from the session's scopes exactly like a tool artifact or a
chat attachment ('general' for jerv's empty-scoped sessions), so the standard
`has_domain_scope` policy needs no join. `session_id` cascades.

Revision ID: 0316
Revises: 0315
Create Date: 2026-12-16
"""

from alembic import op

revision = "0316"
down_revision = "0315"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.artifact_labels (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            domain_code text NOT NULL REFERENCES app.domains(code),
            artifact_key text NOT NULL,
            name text NOT NULL DEFAULT '',
            note text NOT NULL DEFAULT '',
            keeper boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX artifact_labels_session_key_idx"
        " ON app.artifact_labels (session_id, artifact_key)"
    )
    op.execute("ALTER TABLE app.artifact_labels ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.artifact_labels FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY artifact_labels_domain ON app.artifact_labels
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.artifact_labels TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.artifact_labels")
