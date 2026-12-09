"""Traveller T0: a ruleset on the RPG's characters, campaigns and games, and the book corpus.

`docs/plans/TRAVELLER_PLAN.md` §2 and T0. Traveller is a second ruleset beside the dice-pool
game (`fitd`), on the same roster and table, so each character, campaign and game says which
rules it runs on. Every row that exists today is `fitd`.

The book corpus is the owner's own copies of the books he bought, split into page-tagged
sections with a full-text index. A book's visibility is `rules` (players may read it) or `gm`
(the referee's alone); the code that reads it enforces that, and these tables are owner-only
with FORCE row-level security like the rest of the RPG's (0281), so no guest's session can
read a line of either kind.

Revision ID: 0286
Revises: 0285
Create Date: 2026-12-09
"""

from alembic import op

revision = "0286"
down_revision = "0285"
branch_labels = None
depends_on = None

_RULESET_TABLES = ("rpg_characters", "rpg_campaigns", "rpg_games")
_TABLES = ("rpg_books", "rpg_book_sections")


def upgrade() -> None:
    for table in _RULESET_TABLES:
        op.execute(
            f"ALTER TABLE app.{table} ADD COLUMN ruleset text NOT NULL DEFAULT 'fitd'"
            " CHECK (ruleset IN ('fitd', 'traveller'))"
        )
    op.execute(
        """
        CREATE TABLE app.rpg_books (
            id text PRIMARY KEY CHECK (id ~ '^[a-z][a-z0-9_]{1,39}$'),
            title text NOT NULL CHECK (length(btrim(title)) > 0),
            visibility text NOT NULL CHECK (visibility IN ('rules', 'gm')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE app.rpg_book_sections (
            book text NOT NULL REFERENCES app.rpg_books(id) ON DELETE CASCADE,
            ord integer NOT NULL CHECK (ord >= 0),
            section text NOT NULL CHECK (length(btrim(section)) > 0),
            pages text NOT NULL,
            body text NOT NULL,
            -- The section's name weighs above its text, so a search for a rule finds the
            -- section about it before one that only mentions it.
            tsv tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', section), 'A')
                || setweight(to_tsvector('english', body), 'B')
            ) STORED,
            PRIMARY KEY (book, ord)
        )
        """
    )
    # The referee reads a section by name, so one name finds one section.
    op.execute(
        "CREATE UNIQUE INDEX rpg_book_sections_name ON app.rpg_book_sections (book, lower(section))"
    )
    op.execute("CREATE INDEX rpg_book_sections_tsv ON app.rpg_book_sections USING gin (tsv)")
    for table in _TABLES:
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE app.{table}")
    for table in _RULESET_TABLES:
        op.execute(f"ALTER TABLE app.{table} DROP COLUMN ruleset")
