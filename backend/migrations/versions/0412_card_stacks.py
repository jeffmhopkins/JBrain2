"""Card stacks: a scanned pile of trading cards and what each card was found to be
(docs/plans/CARD_VALUES_PLAN.md W3).

`card_stacks` is one scan: the video or photos the owner gave (their digests in
`source_sha256s`), where the scan is, and the JShare item its page is published as.
`card_stack_cards` is each card found, with what was read off it, the catalog printing it was
matched to (or the candidates to ask about, and why), its flattened crop's digest, and the
owner's answer. A card is the owner's collection, nothing more sensitive: `general`, one
`has_domain_scope` policy per table as the widget library has. `card_stack_cards` copies its
stack's domain under a composite key so the policy stays a column test.

Revision ID: 0412
Revises: 0411
Create Date: 2026-12-28
"""

from alembic import op

revision = "0412"
down_revision = "0411"
branch_labels = None
depends_on = None

_DOMAIN = "domain_code text NOT NULL DEFAULT 'general' REFERENCES app.domains(code)"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE TABLE app.card_stacks (
            id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            principal_id    uuid NOT NULL,
            title           text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
            source_kind     text NOT NULL CHECK (source_kind IN ('video', 'photos')),
            source_sha256s  text[] NOT NULL CHECK (cardinality(source_sha256s) BETWEEN 1 AND 30),
            status          text NOT NULL DEFAULT 'scanning'
                CHECK (status IN ('scanning', 'ready', 'failed')),
            error           text,
            frames          integer NOT NULL DEFAULT 0,
            stills          integer NOT NULL DEFAULT 0,
            share_item_id   uuid REFERENCES app.jshare_items(id) ON DELETE SET NULL,
            {_DOMAIN},
            created_at      timestamptz NOT NULL DEFAULT now(),
            updated_at      timestamptz NOT NULL DEFAULT now(),
            scanned_at      timestamptz,
            UNIQUE (id, domain_code)
        )
        """
    )
    op.execute("CREATE INDEX card_stacks_created_idx ON app.card_stacks (created_at DESC)")
    op.execute(
        f"""
        CREATE TABLE app.card_stack_cards (
            id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            stack_id          uuid NOT NULL,
            position          integer NOT NULL DEFAULT 0,
            kind              text NOT NULL
                CHECK (kind IN ('pokemon', 'trainer', 'energy', 'other_game')),
            name              text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
            number            text,
            set_name          text,
            illustrator       text,
            hp                integer,
            attacks           text[] NOT NULL DEFAULT '{{}}',
            rarity            text,
            first_edition     boolean NOT NULL DEFAULT false,
            condition         text NOT NULL
                CHECK (condition IN ('NM', 'LP', 'MP', 'HP', 'unknown')),
            condition_notes   text NOT NULL DEFAULT '',
            confidence        double precision NOT NULL DEFAULT 0,
            number_confidence double precision NOT NULL DEFAULT 0,
            timestamp_ms      integer,
            seen              integer NOT NULL DEFAULT 1,
            crop_sha256       text,
            match             jsonb,
            candidates        jsonb NOT NULL DEFAULT '[]',
            question          text NOT NULL DEFAULT '',
            removed           boolean NOT NULL DEFAULT false,
            {_DOMAIN},
            FOREIGN KEY (stack_id, domain_code)
                REFERENCES app.card_stacks(id, domain_code) ON DELETE CASCADE ON UPDATE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX card_stack_cards_stack_idx ON app.card_stack_cards (stack_id)")
    for table in ("card_stacks", "card_stack_cards"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY {table}_domain ON app.{table}
            USING (app.has_domain_scope(domain_code))
            WITH CHECK (app.has_domain_scope(domain_code))
            """
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.card_stack_cards")
    op.execute("DROP TABLE app.card_stacks")
