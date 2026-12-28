"""A graded card: the grading company and grade a copy is slabbed at
(docs/plans/CARD_VALUES_PLAN.md W3d).

`grade_company` and `grade` are set together or not at all: read off a slab's label, or set by
the owner. A graded copy is priced at what that grade sells for (kept inside the card's
`match`, since it belongs to the printing), not at its raw price.

No new table: the columns sit under `card_stack_cards`' own policies. The owner's
PokemonPriceTracker key (`card_prices_api_key`) joins 0242's credential rows, so the debug SQL
console can never read it; the list is frozen here for the reason 0242 gives, and
`tests/integration/test_debug_sql_secrets_pg.py` walks `settings_store.SECRET_SETTING_KEYS`
against it.

Revision ID: 0415
Revises: 0414
Create Date: 2026-12-28
"""

from alembic import op

revision = "0415"
down_revision = "0414"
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
    "tile_trackers",
    "tile_password",
    "tile_email",
)
AFTER = (*BEFORE, "card_prices_api_key")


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
    op.execute(
        "ALTER TABLE app.card_stack_cards"
        " ADD COLUMN grade_company text,"
        " ADD COLUMN grade text,"
        # Spelled so a NULL can't slip through: `x IN (...)` is NULL, not false, for a NULL x.
        " ADD CONSTRAINT card_stack_cards_grade_check CHECK ("
        "   (grade_company IS NULL) = (grade IS NULL)"
        "   AND (grade_company IS NULL OR (grade_company IN ('PSA', 'CGC', 'BGS', 'SGC')"
        "       AND grade IN ('10', '9.5', '9', '8.5', '8', '7', '6', '5', '4', '3', '2', '1'))))"
    )
    _policy(AFTER)


def downgrade() -> None:
    _policy(BEFORE)
    op.execute(
        "ALTER TABLE app.card_stack_cards"
        " DROP CONSTRAINT card_stack_cards_grade_check,"
        " DROP COLUMN grade,"
        " DROP COLUMN grade_company"
    )
