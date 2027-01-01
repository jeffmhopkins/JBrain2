"""A puppet's change that isn't saved yet (docs/plans/PUPPETS_PLAN.md §4).

A change to a puppet is a draft whose `parent_id` is the puppet it changes. The owner saves it
over that puppet (same row and id, so a video that uses the puppet still finds it), saves it
as a new puppet, or throws it away (owner, 2027-01-01: "a puppet is either saved or
modified. I save to current puppet or as a new puppet"). Before this, every change was a
puppet of its own and the phone alone remembered which it came from. Deleting the puppet
takes its unsaved change with it.

Revision ID: 0445
Revises: 0444
Create Date: 2027-01-01
"""

from alembic import op

revision = "0445"
down_revision = "0444"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.puppets
            ADD COLUMN parent_id uuid REFERENCES app.puppets(id) ON DELETE CASCADE,
            ADD CONSTRAINT puppets_not_own_parent CHECK (parent_id IS DISTINCT FROM id)
        """
    )
    op.execute("CREATE INDEX puppets_parent_idx ON app.puppets (parent_id)")


def downgrade() -> None:
    op.execute("DROP INDEX app.puppets_parent_idx")
    op.execute(
        "ALTER TABLE app.puppets DROP CONSTRAINT puppets_not_own_parent, DROP COLUMN parent_id"
    )
