"""Hide the LAN cameras row from read-only transactions too.

`cameras` holds the owner's camera list with each camera's web-UI password
(docs/plans/LAN_CAMERAS_PLAN.md), so it joins 0242's credential rows and the debug SQL
console can never read one. The policy is recreated with the key added; the list is frozen
here for the reason 0242 gives, and `tests/integration/test_debug_sql_secrets_pg.py` walks
`settings_store.SECRET_SETTING_KEYS` against it.

Revision ID: 0353
Revises: 0352
Create Date: 2026-12-22
"""

from alembic import op

revision = "0353"
down_revision = "0352"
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
)
AFTER = (*BEFORE, "cameras")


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
