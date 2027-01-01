"""A puppet's rig may be as big as the fence lets it be (docs/plans/PUPPET_GESTURES_PLAN.md).

A waist-up puppet carries its arm poses and their in-betweens beside its face, and the fence
(`video.puppets.MAX_RIG_BYTES`) was raised to hold them. The table still refused a rig over
200,000 characters, so giving the owner's puppet arms painted it and then failed on save
(2027-01-01: "when I try to give Jeff arms it failed out"). The check now matches the fence.

Revision ID: 0446
Revises: 0445
Create Date: 2027-01-01
"""

from alembic import op

revision = "0446"
down_revision = "0445"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.puppets
            DROP CONSTRAINT puppets_rig_check,
            ADD CONSTRAINT puppets_rig_check CHECK (char_length(rig) BETWEEN 1 AND 640000)
        """
    )


def downgrade() -> None:
    # NOT VALID: a waist-up puppet already saved stays; only new rows are held to the old size.
    op.execute(
        """
        ALTER TABLE app.puppets
            DROP CONSTRAINT puppets_rig_check,
            ADD CONSTRAINT puppets_rig_check CHECK (char_length(rig) BETWEEN 1 AND 200000)
            NOT VALID
        """
    )
