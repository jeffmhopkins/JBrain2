"""The box-wide widget library (WIDGETS_PLAN.md, "Widget library").

`widget_library` keeps a self-contained copy of a widget the owner saved from a chat: its code,
its approved sources, its controls (definitions and defaults, never the owner's values), its alert
words and hold, its card's width and theme, and its files as the library's own blob digests, so a
deleted chat never takes a saved widget's files or picture with it. The pad is never copied.

A copy carries the domain stamped from the chat it was saved from, and the same
`has_domain_scope` policy as `chat_widgets`: an item saved from a health chat is seen only by a
context holding health, so a general chat can neither find nor add it. The name is unique within
a domain only, so a general save never learns a health item's name by colliding with it.

`chat_widgets.library_id` names the library item a chat's widget was added from ("used in N
chats"); removing the item leaves the chat's copy and clears the link. `chat_widget_answers`
takes `added`, the line Dave's next turn reads when the owner adds a widget from the library.

Revision ID: 0404
Revises: 0403
Create Date: 2026-12-27
"""

from alembic import op

revision = "0404"
down_revision = "0403"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.widget_library (
            id uuid PRIMARY KEY,
            domain_code text NOT NULL REFERENCES app.domains(code),
            name text NOT NULL,
            title text NOT NULL,
            description text NOT NULL DEFAULT '',
            topic text NOT NULL DEFAULT '',
            code text NOT NULL,
            sources jsonb NOT NULL DEFAULT '[]'::jsonb,
            controls jsonb NOT NULL DEFAULT '[]'::jsonb,
            width integer NOT NULL DEFAULT 720,
            theme text NOT NULL DEFAULT 'dark',
            alert_template text,
            alert_hold smallint NOT NULL DEFAULT 1,
            files jsonb NOT NULL DEFAULT '[]'::jsonb,
            preview_sha256 text,
            source_session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            source_widget_id uuid REFERENCES app.chat_widgets(id) ON DELETE SET NULL,
            source_digest text,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT widget_library_name_per_domain UNIQUE (domain_code, name),
            CONSTRAINT widget_library_name_len CHECK (char_length(name) BETWEEN 1 AND 40),
            CONSTRAINT widget_library_title_len CHECK (char_length(title) BETWEEN 1 AND 60),
            CONSTRAINT widget_library_description_len CHECK (char_length(description) <= 200),
            CONSTRAINT widget_library_topic_len CHECK (char_length(topic) <= 16),
            CONSTRAINT widget_library_theme CHECK (theme IN ('dark', 'light')),
            CONSTRAINT widget_library_code_size CHECK (octet_length(code) <= 20000),
            CONSTRAINT widget_library_sources_count CHECK (jsonb_array_length(sources) <= 6),
            CONSTRAINT widget_library_files_count CHECK (jsonb_array_length(files) <= 5),
            CONSTRAINT widget_library_hold CHECK (alert_hold BETWEEN 1 AND 3)
        )
        """
    )
    op.execute("ALTER TABLE app.widget_library ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.widget_library FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY widget_library_domain ON app.widget_library
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.widget_library TO jbrain_app")
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN library_id uuid REFERENCES app.widget_library(id) ON DELETE SET NULL
        """
    )
    op.execute(
        "CREATE INDEX chat_widgets_library ON app.chat_widgets (library_id)"
        " WHERE library_id IS NOT NULL"
    )
    op.execute(
        """
        ALTER TABLE app.chat_widget_answers
            DROP CONSTRAINT chat_widget_answers_answer,
            ADD CONSTRAINT chat_widget_answers_answer
                CHECK (answer IN ('allowed', 'declined', 'kept', 'added'))
        """
    )


def downgrade() -> None:
    op.execute("DELETE FROM app.chat_widget_answers WHERE answer = 'added'")
    op.execute(
        """
        ALTER TABLE app.chat_widget_answers
            DROP CONSTRAINT chat_widget_answers_answer,
            ADD CONSTRAINT chat_widget_answers_answer
                CHECK (answer IN ('allowed', 'declined', 'kept'))
        """
    )
    op.execute("DROP INDEX app.chat_widgets_library")
    op.execute("ALTER TABLE app.chat_widgets DROP COLUMN library_id")
    op.execute("DROP TABLE app.widget_library")
