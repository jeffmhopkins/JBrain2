"""A library copy carries its widget's research (WIDGET_HELPERS_PLAN.md §3.6, W3b).

`research` is the saved widget's approved block, so the copy's code reads the same file, and
`research_snapshot` its newest result, kept current by every run of the widget it came from
(`source_widget_id`) while that widget still has the same block. The phone's redraw and a share
page read it like the chat's card reads its own: nothing a library run does starts a model.

Columns of `widget_library`, whose `has_domain_scope` policy already covers every column of its
rows, so a run's fan-out from one domain's chat reaches only that domain's copies, and the
share policy's pinned read is unchanged.

Revision ID: 0435
Revises: 0434
Create Date: 2026-12-30
"""

from alembic import op

revision = "0435"
down_revision = "0434"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.widget_library
            ADD COLUMN research jsonb,
            ADD COLUMN research_snapshot jsonb,
            ADD CONSTRAINT widget_library_research_shape CHECK (
                research IS NULL
                OR (jsonb_typeof(research) = 'object' AND octet_length(research::text) <= 8192)
            ),
            ADD CONSTRAINT widget_library_research_snapshot_shape CHECK (
                research_snapshot IS NULL
                OR (
                    jsonb_typeof(research_snapshot) = 'object'
                    AND octet_length(research_snapshot::text) <= 131072
                )
            )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.widget_library
            DROP CONSTRAINT widget_library_research_snapshot_shape,
            DROP CONSTRAINT widget_library_research_shape,
            DROP COLUMN research_snapshot,
            DROP COLUMN research
        """
    )
