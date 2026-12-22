"""Files a standing task hands every run: a how-to guide, a template, last week's video.

docs/plans/TASK_ATTACHMENTS_PLAN.md A1. Jeff (2026-12-22): "for each task that we start we
should have an attachments area". Each row is a fixed copy, made when the owner adds it, over a
content-addressed blob, so deleting the chat it came from never touches it (`blob_refs` lists
`sha256`, which keeps the blob).

- **Reads** go by `has_domain_scope(domain_code)`, not the plain `is_owner()` of `tasks`: a
  knowledge-base task may hold a health file, and a scoped context must not see it. The policy
  also requires the owner, so no other principal reads one in any scope.
- **Writes** are the owner's own routes only. A run shares the app's database role, so there is
  no grant to withhold; a RESTRICTIVE policy refuses every write from an owner-scoped context,
  which is what a run's chat reads under.
- `turn_attachments.from_task_attachment` marks the read-only copy a run's chat gets of each one
  (the same blob, no bytes copied), so the chat can show it as brought from the task. SET NULL
  when the attachment goes: the run's chat keeps what it was given.

Revision ID: 0358
Revises: 0357
Create Date: 2026-12-22
"""

from alembic import op

revision = "0358"
down_revision = "0357"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.task_attachments (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            task_id uuid NOT NULL REFERENCES app.tasks(id) ON DELETE CASCADE,
            position integer NOT NULL DEFAULT 0,
            name text NOT NULL DEFAULT '',
            note text NOT NULL DEFAULT '',
            read_at_start boolean NOT NULL DEFAULT false,
            domain_code text NOT NULL REFERENCES app.domains(code),
            sha256 text NOT NULL,
            filename text NOT NULL DEFAULT '',
            media_type text NOT NULL DEFAULT 'application/octet-stream',
            size_bytes bigint NOT NULL DEFAULT 0,
            source jsonb NOT NULL DEFAULT '{}'::jsonb,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK (char_length(name) <= 200),
            CHECK (char_length(note) <= 1000),
            CHECK (size_bytes >= 0)
        )
        """
    )
    op.execute("CREATE INDEX task_attachments_task_idx ON app.task_attachments (task_id, position)")
    op.execute("ALTER TABLE app.task_attachments ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.task_attachments FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY task_attachments_domain ON app.task_attachments
        USING (app.is_owner() AND app.has_domain_scope(domain_code))
        WITH CHECK (app.is_owner() AND app.has_domain_scope(domain_code))
        """
    )
    for verb in ("INSERT", "UPDATE", "DELETE"):
        check = "WITH CHECK" if verb == "INSERT" else "USING"
        op.execute(
            f"""
            CREATE POLICY task_attachments_no_scoped_{verb.lower()} ON app.task_attachments
            AS RESTRICTIVE FOR {verb}
            {check} (coalesce(current_setting('app.owner_scoped', true), '') <> 'true')
            """
        )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.task_attachments TO jbrain_app")
    op.execute(
        "ALTER TABLE app.turn_attachments ADD COLUMN from_task_attachment uuid"
        " REFERENCES app.task_attachments(id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.turn_attachments DROP COLUMN from_task_attachment")
    op.execute("DROP TABLE app.task_attachments")
