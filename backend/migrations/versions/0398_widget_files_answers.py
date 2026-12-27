"""A widget's files from its chat, and the owner's answers on its ask cards
(WIDGETS_PLAN.md, fixes after the first real use).

`chat_widgets.files` lists the chat's own attachments every run reads (each one's attachment
id and the name the code opens it by under artifacts/), at most five; `proposed_files` waits
beside `proposed_sources` while an ask is open, since a run reads them (a closed ask leaves it a
JSON null, as the other `proposed_*` columns, so its cap checks only an array). Both are covered
by the widget's own RLS policy.

`chat_widget_answers` keeps the owner's Allow or Don't on an ask card until Dave's next turn in
that chat is told (`told_at`). A table of its own, not a column of the widget: a declined new
widget is deleted, and Dave should still hear that it was turned down. It carries the chat's
stamped domain and the same `has_domain_scope` policy as `chat_widgets`, and goes with its chat.

Revision ID: 0397
Revises: 0396
Create Date: 2026-12-27
"""

from alembic import op

revision = "0398"
down_revision = "0397"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN files jsonb NOT NULL DEFAULT '[]'::jsonb,
            ADD COLUMN proposed_files jsonb,
            ADD CONSTRAINT chat_widgets_files_count CHECK (jsonb_array_length(files) <= 5),
            ADD CONSTRAINT chat_widgets_proposed_files_count CHECK (
                CASE WHEN jsonb_typeof(proposed_files) = 'array'
                    THEN jsonb_array_length(proposed_files) <= 5 ELSE true END
            )
        """
    )
    op.execute(
        """
        CREATE TABLE app.chat_widget_answers (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            domain_code text NOT NULL REFERENCES app.domains(code),
            widget_name text NOT NULL,
            answer text NOT NULL,
            change text NOT NULL,
            answered_at timestamptz NOT NULL DEFAULT now(),
            told_at timestamptz,
            CONSTRAINT chat_widget_answers_answer
                CHECK (answer IN ('allowed', 'declined', 'kept'))
        )
        """
    )
    op.execute(
        "CREATE INDEX chat_widget_answers_untold ON app.chat_widget_answers (session_id)"
        " WHERE told_at IS NULL"
    )
    op.execute("ALTER TABLE app.chat_widget_answers ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_widget_answers FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY chat_widget_answers_domain ON app.chat_widget_answers
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.chat_widget_answers TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.chat_widget_answers")
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_proposed_files_count,
            DROP CONSTRAINT chat_widgets_files_count,
            DROP COLUMN proposed_files,
            DROP COLUMN files
        """
    )
