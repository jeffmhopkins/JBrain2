"""Medical references: the box's own copy of RxNorm's prescribable drugs and MedlinePlus' health
topics (docs/reference/MEDICAL_REFS.md).

Built as `food_refs` is (0399), for the same reasons. Both tables are public reference data, row
for row the two NLM downloads, and no one's record: no domain, read open to every app session
(`USING (true)`, so a policy's function call never stands between a lookup and its index), and
written only by the full owner, which only the import holds. The lookups ask about health, but
what they ask is never stored; the tools that read these keep their `health` scope check.

`medical_ref_sources` is the import's own state, one row per source, shown in Settings:
owner-only to read, full owner to write.

Revision ID: 0420
Revises: 0419
Create Date: 2026-12-28
"""

from alembic import op

revision = "0420"
down_revision = "0419"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.medicine_refs (
            rxcui text PRIMARY KEY CHECK (length(rxcui) BETWEEN 1 AND 20),
            tty text NOT NULL CHECK (tty IN ('IN', 'PIN', 'MIN', 'BN', 'SCD', 'SBD')),
            name text NOT NULL CHECK (length(name) BETWEEN 1 AND 500),
            synonyms text NOT NULL DEFAULT '',
            ingredients text NOT NULL DEFAULT '',
            brands text NOT NULL DEFAULT '',
            products text NOT NULL DEFAULT '',
            search tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', name), 'A')
                || setweight(to_tsvector('english', synonyms), 'B')
            ) STORED
        )
        """
    )
    op.execute("CREATE INDEX medicine_refs_search_idx ON app.medicine_refs USING gin (search)")
    op.execute(
        """
        CREATE TABLE app.condition_refs (
            topic_id text PRIMARY KEY CHECK (length(topic_id) BETWEEN 1 AND 20),
            title text NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
            also_called text NOT NULL DEFAULT '',
            summary text NOT NULL DEFAULT '',
            groups text NOT NULL DEFAULT '',
            url text NOT NULL DEFAULT '',
            -- A topic is found by what it is called; its summary only breaks a tie, so
            -- "headache" finds Headache before every topic that mentions one.
            search tsvector GENERATED ALWAYS AS (
                setweight(to_tsvector('english', title), 'A')
                || setweight(to_tsvector('english', also_called), 'A')
                || setweight(to_tsvector('english', summary), 'D')
            ) STORED
        )
        """
    )
    op.execute("CREATE INDEX condition_refs_search_idx ON app.condition_refs USING gin (search)")
    op.execute(
        """
        CREATE TABLE app.medical_ref_sources (
            source text PRIMARY KEY CHECK (source IN ('rxnorm', 'medlineplus')),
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
    reads = {
        "medicine_refs": "true",
        "condition_refs": "true",
        "medical_ref_sources": "app.is_owner()",
    }
    for table, read in reads.items():
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_read ON app.{table} FOR SELECT USING ({read})")
        # One policy per write, not FOR ALL, which would join the read policy on SELECT.
        op.execute(
            f"CREATE POLICY {table}_insert ON app.{table} FOR INSERT"
            " WITH CHECK (app.is_full_owner())"
        )
        op.execute(
            f"CREATE POLICY {table}_update ON app.{table} FOR UPDATE"
            " USING (app.is_full_owner()) WITH CHECK (app.is_full_owner())"
        )
        op.execute(
            f"CREATE POLICY {table}_delete ON app.{table} FOR DELETE USING (app.is_full_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.medical_ref_sources")
    op.execute("DROP TABLE app.condition_refs")
    op.execute("DROP TABLE app.medicine_refs")
