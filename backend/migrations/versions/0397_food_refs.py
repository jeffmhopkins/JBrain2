"""Food references: the box's own copy of USDA FoodData Central and Open Food Facts
(docs/plans/FOOD_TRACKER_PLAN.md F7a).

`food_refs` is public reference data, not anybody's record, so it has no domain: a domain
column would have nothing true to say, and fencing it by one would hide the table from the
narrowed estimate job that reads it. It is owner-only like the box's other domainless tables.
Reading is `is_owner()`, which a narrowed session still satisfies (the estimate job and Jerv's
chats run narrowed); writing is `is_full_owner()`, which only the import job, a system job,
holds, so no chat can rewrite what a food is said to contain.

`food_ref_sources` is the import's own state, one row per source, shown on the PWA's Food
references sheet. Same policy.

Revision ID: 0397
Revises: 0396
Create Date: 2026-12-27
"""

from alembic import op

revision = "0397"
down_revision = "0396"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.food_refs (
            id bigserial PRIMARY KEY,
            source text NOT NULL CHECK (source IN ('usda', 'off')),
            source_id text NOT NULL,
            kind text NOT NULL CHECK (kind IN ('generic', 'branded')),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 300),
            brand text NOT NULL DEFAULT '',
            barcode text,
            kcal real NOT NULL CHECK (kcal BETWEEN 0 AND 900),
            protein_g real NOT NULL DEFAULT 0,
            carbs_g real NOT NULL DEFAULT 0,
            fat_g real NOT NULL DEFAULT 0,
            portions text NOT NULL DEFAULT '',
            search tsvector GENERATED ALWAYS AS (
                to_tsvector('english', name || ' ' || brand)
            ) STORED,
            -- What the row is before its first comma: USDA names a food "Milk, whole" or
            -- "Coffee, brewed", so a query word here is the food itself, not a qualifier
            -- ("Spices, pepper, black" is not black coffee).
            head tsvector GENERATED ALWAYS AS (
                to_tsvector('english', split_part(name, ',', 1))
            ) STORED,
            UNIQUE (source, source_id)
        )
        """
    )
    # One index per kind, so the few thousand plain foods are searched apart from millions of
    # products: a lookup names its kind as a literal for the planner to pick the right one.
    op.execute(
        "CREATE INDEX food_refs_generic_idx ON app.food_refs USING gin (search)"
        " WHERE kind = 'generic'"
    )
    op.execute(
        "CREATE INDEX food_refs_branded_idx ON app.food_refs USING gin (search)"
        " WHERE kind = 'branded'"
    )
    op.execute(
        "CREATE INDEX food_refs_barcode_idx ON app.food_refs (barcode) WHERE barcode IS NOT NULL"
    )
    op.execute(
        """
        CREATE TABLE app.food_ref_sources (
            source text PRIMARY KEY CHECK (source IN ('usda', 'off')),
            state text NOT NULL DEFAULT 'idle'
                CHECK (state IN ('idle', 'downloading', 'importing', 'ready', 'failed')),
            bytes_done bigint NOT NULL DEFAULT 0,
            bytes_total bigint NOT NULL DEFAULT 0,
            rows bigint NOT NULL DEFAULT 0,
            release text NOT NULL DEFAULT '',
            error text NOT NULL DEFAULT '',
            started_at timestamptz,
            finished_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    for table in ("food_refs", "food_ref_sources"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_read ON app.{table} FOR SELECT USING (app.is_owner())")
        op.execute(
            f"CREATE POLICY {table}_write ON app.{table} FOR ALL"
            " USING (app.is_full_owner()) WITH CHECK (app.is_full_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.food_refs_id_seq TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.food_ref_sources")
    op.execute("DROP TABLE app.food_refs")
