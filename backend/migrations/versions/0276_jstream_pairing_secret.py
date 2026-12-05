"""Hide the JStream pairing row from read-only transactions too.

`jstream_pairing` holds the device token JStream issued when the owner pressed Allow: that
token has the control token's full power over the studio (going live included), so it joins
0242's credential rows. The policy is recreated with the key added; the list is frozen here
for the same reason 0242 gives, and `tests/integration/test_debug_sql_secrets_pg.py` walks
`settings_store.SECRET_SETTING_KEYS` against it.

Revision ID: 0276
Revises: 0275
Create Date: 2026-12-05
"""

from alembic import op

revision = "0276"
down_revision = "0275"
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
)
AFTER = (*BEFORE, "jstream_pairing")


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
