"""GrowBot dream pictures: the newest one a persona's creature painted, kept with the persona.

docs/plans/GROWBOT_UPSTREAM_CATCHUP_PLAN.md U2 "The kept picture". Upstream keeps the last dream's
painting in the phone's localStorage (`gb_dreampic`); here the phone is only a display (owner,
2026-11-12), so the box keeps it. Inline, as the PNG data URL the page already makes (under 60,000
characters): no blob lifecycle, so a new one overwrites it, deleting the persona deletes it, a
brain reset clears it and a duplicate never copies it. `dream_pic_ld` is the dream it belongs to
(upstream's `scratch.lastDream.t`), so the "My thoughts" card shows it only beside that dream.

The columns ride `growbot_personas`' owner-only RLS; no new table, so no new isolation test.

Revision 0345 in a file named 0344: #2558 landed its own 0344 alongside this one, and a landed
migration file is never renamed or deleted (ci.yml "No migration revision is deleted").

Revision ID: 0345
Revises: 0344
Create Date: 2026-12-22
"""

from alembic import op

revision = "0345"
down_revision = "0344"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.growbot_personas ADD COLUMN dream_pic text")
    op.execute("ALTER TABLE app.growbot_personas ADD COLUMN dream_pic_ld bigint")
    op.execute(
        "ALTER TABLE app.growbot_personas ADD CONSTRAINT growbot_personas_dream_pic_check"
        " CHECK (dream_pic IS NULL OR (length(dream_pic) <= 65536"
        " AND dream_pic ~ '^data:image/png;base64,[A-Za-z0-9+/]+={0,2}$'"
        " AND dream_pic_ld IS NOT NULL))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.growbot_personas DROP COLUMN dream_pic_ld")
    op.execute("ALTER TABLE app.growbot_personas DROP COLUMN dream_pic")
