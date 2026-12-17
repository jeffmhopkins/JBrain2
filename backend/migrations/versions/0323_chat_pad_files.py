"""`chat_pad_files`: a chat's pad, named text files the agent edits in place.

The agent rewrote a whole video page from memory on every revision, minutes of output a
cut-off call threw away (owner 2026-12-17). A file it keeps here and changes by
find-and-replace, reads a range of, and hands to any tool as `pad:<name>` ends that
(agent/padtools.py). One row per (chat, name); owner-only with FORCE row level security, the
same firewall as `video_drafts` (0309), and the files go with their chat.

`chat_pad_versions` keeps the text of each save, numbered per file (the file's `version` is
the newest) with a note of what saved it, the last 20 of them, so an edit that went wrong is
undone by restoring one (owner 2026-12-17: "revisions control too").

Revision ID: 0323
Revises: 0322
Create Date: 2026-12-17
"""

from alembic import op

revision = "0323"
down_revision = "0322"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.chat_pad_files (
            agent_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'
                AND name <> 'versions'),
            content text NOT NULL,
            version int NOT NULL DEFAULT 1 CHECK (version >= 1),
            updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (agent_session_id, name)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.chat_pad_versions (
            agent_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            name text NOT NULL CHECK (name ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
            version int NOT NULL CHECK (version >= 1),
            content text NOT NULL,
            note text NOT NULL DEFAULT '',
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (agent_session_id, name, version)
        )
        """
    )
    for table in ("chat_pad_files", "chat_pad_versions"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        # jmolt runs as the owner (0178): without this its context could reach every chat's
        # pad, and keep notes past its own scratchpad's guards and quota.
        op.execute(
            f"CREATE POLICY {table}_deny_jmolt ON app.{table} AS RESTRICTIVE"
            " USING (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
            " WITH CHECK (app.auth_ctx() IS DISTINCT FROM 'jmolt')"
        )
        op.execute(f"GRANT SELECT, INSERT, DELETE ON app.{table} TO jbrain_app")
    op.execute("GRANT UPDATE (content, version, updated_at) ON app.chat_pad_files TO jbrain_app")
    op.execute("GRANT UPDATE (content, note, created_at) ON app.chat_pad_versions TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.chat_pad_versions")
    op.execute("DROP TABLE IF EXISTS app.chat_pad_files")
