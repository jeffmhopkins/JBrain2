"""Public share links for library widgets: a revocable, no-login view of one widget's picture.

The owner taps Share on a widget's Library page and gets a link; anyone with it sees that
item's title, description and newest picture, redrawn when they open it, and nothing else on
the box (not its code, sources, files or the chats using it). A plain token-in-URL bearer
read: only the token's SHA-256 is stored, there is no expiry, `revoked_at` kills it, and
removing the item from the library deletes its links with it. Mirrors the map share (0230).

The capability is enforced in RLS. A visitor runs under `widget_share_context`, a non-owner,
empty-scope context carrying `auth_context = 'widget_share'` and, once the token resolves,
`principal_id = <link id>`. `widget_library_share` is the ONLY grant it earns: it joins the
pinned, unrevoked link to the item, and only a `general` item, so a link minted before some
future change of domain still reads nothing firewalled. The link id is compared as text,
never cast, so an empty pin fails closed instead of throwing.

Revision ID: 0429
Revises: 0428
Create Date: 2026-12-29
"""

from alembic import op

revision = "0429"
down_revision = "0428"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.widget_share_links (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            -- Only the SHA-256 of the 256-bit bearer secret; the secret is shown once at
            -- mint and never recoverable.
            token_hash text NOT NULL UNIQUE,
            item_id uuid NOT NULL REFERENCES app.widget_library(id) ON DELETE CASCADE,
            principal_id uuid NOT NULL REFERENCES app.principals(id),
            created_at timestamptz NOT NULL DEFAULT now(),
            revoked_at timestamptz,
            last_viewed_at timestamptz,
            view_count integer NOT NULL DEFAULT 0
        )
        """
    )
    op.execute("CREATE INDEX widget_share_links_item ON app.widget_share_links (item_id)")
    op.execute("ALTER TABLE app.widget_share_links ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.widget_share_links FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY widget_share_links_owner ON app.widget_share_links
        FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute(
        """
        CREATE POLICY widget_share_links_public_read ON app.widget_share_links
        FOR SELECT USING (app.auth_ctx() = 'widget_share')
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.widget_share_links TO jbrain_app")
    op.execute(
        """
        CREATE POLICY widget_library_share ON app.widget_library FOR SELECT
        USING (
            app.auth_ctx() = 'widget_share'
            AND app.widget_library.domain_code = 'general'
            AND EXISTS (
                SELECT 1 FROM app.widget_share_links l
                WHERE l.id::text = current_setting('app.principal_id', true)
                  AND l.revoked_at IS NULL
                  AND l.item_id = app.widget_library.id
            )
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP POLICY widget_library_share ON app.widget_library")
    op.execute("DROP TABLE app.widget_share_links")
