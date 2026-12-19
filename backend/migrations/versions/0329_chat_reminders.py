"""`chat_reminders` — a timer or reminder jerv set from a chat, and the turn it starts.

The owner asked jerv for a timer ("tell me in 20 minutes") and it had nothing that outlives
the turn. A row here is that promise: the text to show, when, the chat it came from, and the
`prompt` jerv wrote for itself, what to do when it goes off. When it comes due the web
process's loop stamps `notified_at` and raises the phone notification, then starts a jerv turn
in the chat on `prompt` once no turn is running there, stamping `fired_at` (owner, 2026-12-19:
"if a reminder fires in middle of turn, when turn end, it should refire a new turn"). Each
stamp is set in the statement that claims it, so neither happens twice. `canceled_at` is a
reminder taken back before its turn ran. `depth` counts reminders set by a reminder's own
turn, so a chain of them stops.

`domain_code` is stamped from the session's scopes exactly like an artifact label ('general'
for jerv's empty-scoped chats), so the standard `has_domain_scope` policy needs no join and a
health chat's reminder text stays out of a general read. `session_id` cascades.

Revision ID: 0329
Revises: 0328
Create Date: 2026-12-19
"""

from alembic import op

revision = "0329"
down_revision = "0328"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_reminders (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            domain_code text NOT NULL REFERENCES app.domains(code),
            message text NOT NULL,
            prompt text NOT NULL DEFAULT '',
            depth integer NOT NULL DEFAULT 0,
            fire_at timestamptz NOT NULL,
            notified_at timestamptz,
            fired_at timestamptz,
            canceled_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX chat_reminders_pending_idx ON app.chat_reminders (fire_at)"
        " WHERE fired_at IS NULL AND canceled_at IS NULL"
    )
    op.execute("CREATE INDEX chat_reminders_session_idx ON app.chat_reminders (session_id)")
    op.execute("ALTER TABLE app.chat_reminders ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.chat_reminders FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY chat_reminders_domain ON app.chat_reminders
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.chat_reminders TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.chat_reminders")
