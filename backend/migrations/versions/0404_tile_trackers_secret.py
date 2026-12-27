"""Hide the owner's Tile keys and Tile sign-in from read-only transactions too.

`tile_trackers` holds each linked Tile's auth key (jbrain.tile_trackers), which both decodes
the Tile's rotating broadcast ID and commands it, and `tile_email` / `tile_password` are the
Tile (Life360) account sign-in, so all three join 0242's credential rows and the debug SQL
console can never read them. The policy is recreated with the keys added; the list is frozen
here for the reason 0242 gives, and `tests/integration/test_debug_sql_secrets_pg.py` walks
`settings_store.SECRET_SETTING_KEYS` against it.

Revision ID: 0405
Revises: 0404
Create Date: 2026-12-27
"""

from alembic import op

revision = "0405"
down_revision = "0404"
branch_labels = None
depends_on = None

BEFORE = (
    "appointments_feed_token",
    "gmail_client_secret",
    "gmail_refresh_token",
    "tavily_api_key",
    "brave_api_key",
    "moltbook_api_key",
    "endpoint_wifi",
    "gmail_oauth_state",
    "jstream_pairing",
    "cameras",
    "reddit_client_secret",
)
AFTER = (*BEFORE, "tile_trackers", "tile_password", "tile_email")


def _policy(keys: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{k}'" for k in keys)
    op.execute("DROP POLICY settings_secrets_not_read_only ON app.settings")
    op.execute(
        f"""
        CREATE POLICY settings_secrets_not_read_only ON app.settings
        AS RESTRICTIVE FOR SELECT
        USING (current_setting('transaction_read_only') <> 'on' OR key NOT IN ({listed}))
        """
    )


def upgrade() -> None:
    _policy(AFTER)


def downgrade() -> None:
    _policy(BEFORE)
