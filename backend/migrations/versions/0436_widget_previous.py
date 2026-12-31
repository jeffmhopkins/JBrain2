"""A widget's Undo (WIDGET_HELPERS_PLAN.md §4.2, W4a).

`previous` is the code a code-only save replaced, with the digest of the code that replaced it
and when: the owner's *Undo* on the card puts it back in one tap, only while the code is still
the one that replaced it, so an Undo never lands on a later change. A code-only save never
changes what leaves the box (the sources stay as allowed), so the old code runs under the same
approval. Any save that changes the sources, or a second code change, writes over it.

A column of `chat_widgets`, whose `has_domain_scope` policy already covers every column of its
rows, so no policy changes.

Revision ID: 0436
Revises: 0435
Create Date: 2026-12-30
"""

from alembic import op

revision = "0436"
down_revision = "0435"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            ADD COLUMN previous jsonb,
            ADD CONSTRAINT chat_widgets_previous_shape CHECK (
                previous IS NULL
                OR (jsonb_typeof(previous) = 'object' AND octet_length(previous::text) <= 131072)
            )
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.chat_widgets
            DROP CONSTRAINT chat_widgets_previous_shape,
            DROP COLUMN previous
        """
    )
