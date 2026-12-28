"""Editing a card stack: cards added to it, stacks combined, a card deleted for good, and one
card read again from its own picture (docs/plans/CARD_VALUES_PLAN.md W3c).

- `source_kinds` says, per source, whether it is a `video` or a `photo`, since a stack added to
  or combined can hold both; `source_kind` gains `mixed`, and a stack may now hold up to 200
  sources.
- `gone` lists the cards the owner deleted (by what was read off them), so scanning the stack
  again does not bring them back.
- `auto_title` is true until the owner names the stack; till then the box names it after its
  most valuable card.
- `edited_at` and `shared_at` tell the screen when the stack changed after its page was built.
- On a card: `source_sha256` is the picture it was read from (a photo, or the still a clip was
  held on), `fixed` marks one the owner answered about (kept through a rescan), and
  `rereading` / `reread_error` / `reread_at` follow a read of that one card (one left
  rereading for two minutes by a killed worker can be started again).

No new table: both columns sets sit under the tables' own policies.

Revision ID: 0414
Revises: 0413
Create Date: 2026-12-28
"""

from alembic import op

revision = "0414"
down_revision = "0413"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.card_stacks"
        " DROP CONSTRAINT IF EXISTS card_stacks_source_kind_check,"
        " DROP CONSTRAINT IF EXISTS card_stacks_source_sha256s_check,"
        " ADD CONSTRAINT card_stacks_source_kind_check"
        "   CHECK (source_kind IN ('video', 'photos', 'mixed')),"
        " ADD CONSTRAINT card_stacks_source_sha256s_check"
        "   CHECK (cardinality(source_sha256s) BETWEEN 1 AND 200),"
        " ADD COLUMN source_kinds text[] NOT NULL DEFAULT '{}',"
        " ADD COLUMN gone jsonb NOT NULL DEFAULT '[]'::jsonb"
        "   CHECK (jsonb_typeof(gone) = 'array'),"
        " ADD COLUMN auto_title boolean NOT NULL DEFAULT true,"
        " ADD COLUMN edited_at timestamptz NOT NULL DEFAULT now(),"
        " ADD COLUMN shared_at timestamptz"
    )
    # A stack made before this held one kind: each of its sources is that kind.
    op.execute(
        "UPDATE app.card_stacks SET source_kinds = array_fill("
        " CASE WHEN source_kind = 'video' THEN 'video' ELSE 'photo' END,"
        " ARRAY[cardinality(source_sha256s)])"
    )
    # Stacks named before this were named by their owner or kept the old default: only the
    # default may be renamed after its cards.
    op.execute("UPDATE app.card_stacks SET auto_title = title IN ('Card video', 'Card photos')")
    op.execute(
        "ALTER TABLE app.card_stack_cards"
        " ADD COLUMN source_sha256 text,"
        " ADD COLUMN fixed boolean NOT NULL DEFAULT false,"
        " ADD COLUMN rereading boolean NOT NULL DEFAULT false,"
        " ADD COLUMN reread_error text,"
        " ADD COLUMN reread_at timestamptz"
    )
    # A page already up was built from the stack as it is now.
    op.execute("UPDATE app.card_stacks SET shared_at = now() WHERE share_item_id IS NOT NULL")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.card_stack_cards DROP COLUMN source_sha256, DROP COLUMN fixed,"
        " DROP COLUMN rereading, DROP COLUMN reread_error, DROP COLUMN reread_at"
    )
    # A stack added to or combined since cannot go back under the old checks: refused here
    # rather than silently narrowed.
    op.execute(
        "ALTER TABLE app.card_stacks DROP COLUMN source_kinds, DROP COLUMN gone,"
        " DROP COLUMN auto_title, DROP COLUMN edited_at, DROP COLUMN shared_at,"
        " DROP CONSTRAINT card_stacks_source_kind_check,"
        " DROP CONSTRAINT card_stacks_source_sha256s_check,"
        " ADD CONSTRAINT card_stacks_source_kind_check"
        "   CHECK (source_kind IN ('video', 'photos')),"
        " ADD CONSTRAINT card_stacks_source_sha256s_check"
        "   CHECK (cardinality(source_sha256s) BETWEEN 1 AND 30)"
    )
