"""`chat_widgets` — a saved fetch-and-draw job in a chat (WIDGETS_PLAN.md §3, W1).

A widget is a short list of literal GET URLs fixed when it is saved, a Python snippet that reads
their bodies in the sandbox, and the newest result. The api fetches the URLs; the sandbox never
gets a network, so nothing a run computes can reach a URL (§4).

`approved_at` is null until the owner's own clean turn saved it or the owner tapped Allow on its
card; a run refuses until then. An approved widget re-saved with new sources from a turn that may
not save outright keeps running its approved sources while the new ones wait in
`proposed_sources`/`proposed_code`. `alert_template` is stored for the watches of W3 and read by
nothing yet.

`domain_code` is stamped from the chat's scopes like a reminder's, so the standard
`has_domain_scope` policy needs no join; `session_id` cascades, so a widget goes with its chat.

Revision ID: 0389
Revises: 0388
Create Date: 2026-12-26
"""

from alembic import op

revision = "0389"
down_revision = "0388"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_widgets (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            domain_code text NOT NULL REFERENCES app.domains(code),
            name text NOT NULL,
            sources jsonb NOT NULL DEFAULT '[]'::jsonb,
            code text NOT NULL,
            pad boolean NOT NULL DEFAULT false,
            width integer NOT NULL DEFAULT 720,
            theme text NOT NULL DEFAULT 'dark',
            alert_template text,
            proposed_sources jsonb,
            proposed_code text,
            proposed_at timestamptz,
            approved_at timestamptz,
            approved_by text,
            last_run_at timestamptz,
            last_ok_at timestamptz,
            last_error text,
            last_result jsonb,
            last_image_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT chat_widgets_name_per_chat UNIQUE (session_id, name),
            CONSTRAINT chat_widgets_theme CHECK (theme IN ('dark', 'light')),
            CONSTRAINT chat_widgets_code_size CHECK (octet_length(code) <= 20000),
            CONSTRAINT chat_widgets_sources_count CHECK (jsonb_array_length(sources) <= 6),
            CONSTRAINT chat_widgets_approved_by
                CHECK (approved_by IS NULL OR approved_by IN ('owner_turn', 'owner_card'))
        )
        """
    )
    op.execute("ALTER TABLE app.chat_widgets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_widgets FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY chat_widgets_domain ON app.chat_widgets
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.chat_widgets TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.chat_widgets")
