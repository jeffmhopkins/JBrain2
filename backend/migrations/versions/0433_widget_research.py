"""A widget's research helper (WIDGET_HELPERS_PLAN.md §3, W2b).

`research` is the approved block (what the helper looks for and the shape of what it hands
back), `proposed_research` the one an open ask would set, both approved with the widget's
sources under the same digest. `research_snapshot` is the newest typed result and its facts
(when, the cited hosts, the run, the last error); it is small by construction (at most 10 rows
of 12 short fields), so it lives on the row, under the widget's own firewall, rather than in a
blob. `research_session_id` is the widget's helper chat, where each run's steps and reasoning
are kept for the owner to watch live and read after; a deleted chat leaves it null.

Columns of `chat_widgets`, whose `has_domain_scope` policy already covers every column of its
rows, so no policy changes.

Revision ID: 0433
Revises: 0432
Create Date: 2026-12-30
"""

from alembic import op

revision = "0433"
down_revision = "0432"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN research jsonb,
            ADD COLUMN proposed_research jsonb,
            ADD COLUMN research_snapshot jsonb,
            ADD COLUMN research_session_id uuid
                REFERENCES app.agent_sessions (id) ON DELETE SET NULL,
            ADD CONSTRAINT chat_widgets_research_shape CHECK (
                research IS NULL
                OR (jsonb_typeof(research) = 'object' AND octet_length(research::text) <= 8192)
            ),
            ADD CONSTRAINT chat_widgets_proposed_research_shape CHECK (
                proposed_research IS NULL
                OR (
                    jsonb_typeof(proposed_research) = 'object'
                    AND octet_length(proposed_research::text) <= 8192
                )
            ),
            ADD CONSTRAINT chat_widgets_research_snapshot_shape CHECK (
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
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_research_snapshot_shape,
            DROP CONSTRAINT chat_widgets_proposed_research_shape,
            DROP CONSTRAINT chat_widgets_research_shape,
            DROP COLUMN research_session_id,
            DROP COLUMN research_snapshot,
            DROP COLUMN proposed_research,
            DROP COLUMN research
        """
    )
