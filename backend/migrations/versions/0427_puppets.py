"""The owner's generated puppets (docs/plans/PUPPETS_PLAN.md §4, P2).

One row per puppet the generator drew: its name, the words it was drawn from, the rig (a
sanitized SVG, sanitized again whenever it is read), the mouth style and colors, the Kokoro
voice and speed, the motion profile and seed, and whether the owner kept it. A draft not
kept is deleted after a day. Picture mode (P4) adds its picture's blob when it lands.
Tinker Tom and Scout are not rows: they ship as files.

A puppet is a drawing, nothing more sensitive: `general`, one `has_domain_scope` policy, as
the card stacks have.

Revision ID: 0427
Revises: 0426
Create Date: 2026-12-29
"""

from alembic import op

revision = "0427"
down_revision = "0426"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.puppets (
            id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            domain_code  text NOT NULL DEFAULT 'general' REFERENCES app.domains(code),
            name         text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
            prompt       text NOT NULL CHECK (char_length(prompt) BETWEEN 1 AND 1000),
            rig          text NOT NULL CHECK (char_length(rig) BETWEEN 1 AND 200000),
            mouth        jsonb NOT NULL,
            voice        text NOT NULL CHECK (voice ~ '^kokoro-[a-z_]{1,40}$'),
            speed        real NOT NULL DEFAULT 1.0 CHECK (speed BETWEEN 0.5 AND 2.0),
            motion       jsonb NOT NULL,
            seed         integer NOT NULL,
            source       text NOT NULL DEFAULT 'generated'
                         CHECK (source IN ('generated', 'picture')),
            kept         boolean NOT NULL DEFAULT false,
            created_at   timestamptz NOT NULL DEFAULT now(),
            updated_at   timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # The sweep's lookup: drafts by when they last changed.
    op.execute("CREATE INDEX puppets_drafts_idx ON app.puppets (updated_at) WHERE NOT kept")
    op.execute("ALTER TABLE app.puppets ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.puppets FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY puppets_domain ON app.puppets
        USING (app.has_domain_scope(domain_code))
        WITH CHECK (app.has_domain_scope(domain_code))
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.puppets TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.puppets")
