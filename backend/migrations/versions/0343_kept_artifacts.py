"""The Keep tag, and where a kept artifact lives once its chat is deleted.

docs/archive/CHAT_PANEL_TABS_PLAN.md W3. Jeff (2026-12-22): deleting a chat deletes its
artifacts, ★ Finals included, and a separate tag, **Keep** (shown as *Kept*), saves one past
its chat. Only the owner sets it.

- `artifact_labels.kept`: the tag, on the label row the panel already writes (Final, Source,
  name and note live there), so it follows the artifact's key like the rest.
- `app.kept_artifacts`: what is left of a kept artifact once its chat goes: the card the chat
  showed it with (`view`, the same payload the panel renders), its label, the chat's title,
  and for an upload or a saved file the blob it points at, since `turn_attachments` cascades
  with the chat. The row stands alone: no foreign key to the chat it came from, and nothing
  about where the Kept shelf is drawn, so the shelf can move without touching this.

`domain_code` is the kept thing's own: a file's from its upload row, a card's from its label row
(both stamped from the chat's scopes when written), so a chat re-scoped since never moves a kept
medical file out of medical. The standard `has_domain_scope` policy covers it. One copy per
(chat, key): a delete retried after a failure saves nothing twice.

Revision ID: 0343
Revises: 0342
Create Date: 2026-12-22
"""

from alembic import op

revision = "0343"
down_revision = "0342"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.artifact_labels ADD COLUMN kept boolean NOT NULL DEFAULT false")
    op.execute(
        """
        CREATE TABLE app.kept_artifacts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            domain_code text NOT NULL REFERENCES app.domains(code),
            artifact_key text NOT NULL,
            kind text NOT NULL,
            title text NOT NULL DEFAULT '',
            name text NOT NULL DEFAULT '',
            note text NOT NULL DEFAULT '',
            role text NOT NULL DEFAULT '',
            chat_id uuid NOT NULL,
            chat_title text NOT NULL DEFAULT '',
            view jsonb,
            sha256 text,
            filename text NOT NULL DEFAULT '',
            media_type text NOT NULL DEFAULT '',
            size_bytes bigint NOT NULL DEFAULT 0,
            kept_at timestamptz NOT NULL DEFAULT now(),
            CHECK (view IS NOT NULL OR sha256 IS NOT NULL)
        )
        """
    )
    op.execute("CREATE INDEX kept_artifacts_kept_idx ON app.kept_artifacts (kept_at DESC)")
    op.execute(
        "CREATE UNIQUE INDEX kept_artifacts_chat_key_idx"
        " ON app.kept_artifacts (chat_id, artifact_key)"
    )
    op.execute("ALTER TABLE app.kept_artifacts ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.kept_artifacts FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY kept_artifacts_domain ON app.kept_artifacts
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON app.kept_artifacts TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.kept_artifacts")
    op.execute("ALTER TABLE app.artifact_labels DROP COLUMN kept")
