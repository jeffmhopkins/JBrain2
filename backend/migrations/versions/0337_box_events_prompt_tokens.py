"""A prefill's own token counts: the whole prompt, the part from cache, and how far it is read.

`progress` (0169) is one fraction of the work left, which is all llama-server's `/slots` could
say. Gufo reports each call's prompt in exact tokens, and a chat can show those: how much of it
the cache answered, and how much is being read now. On the row for the reason `progress` is: the
process that hears them and the api that streams them to the PWA are usually different.

NULL for a load, and for a prefill on an engine that reports no counts.

Revision ID: 0337
Revises: 0336
Create Date: 2026-12-21
"""

from alembic import op

revision = "0337"
down_revision = "0336"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.box_events
            ADD COLUMN prompt_tokens integer,
            ADD COLUMN cached_tokens integer,
            ADD COLUMN read_tokens integer
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.box_events
            DROP COLUMN prompt_tokens,
            DROP COLUMN cached_tokens,
            DROP COLUMN read_tokens
        """
    )
