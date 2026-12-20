"""Admit the `cast` Proposal kind: a picture Jerv wants to cast to one of the house's TVs.

docs/plans/JPANEL_CAST_PLAN.md "Jerv's tool". Each cast waits on an approval card in the chat
unless the owner answered one for that TV with "This chat" (agent/casttools.py). A staged
Proposal needs its kind in this CHECK.

No new table, so no new RLS surface: `app.proposals` keeps its owner policy.
"""

from __future__ import annotations

from alembic import op

revision = "0330"
down_revision = "0329"
branch_labels = None
depends_on = None

# 0284's _KIND_NEW, verbatim: the constraint as it stands on the live box.
_KIND_OLD = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft', 'jcontrol')"
)
_KIND_NEW = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft', 'jcontrol',"
    " 'cast')"
)


def _set_kind(values: str) -> None:
    op.execute("ALTER TABLE app.proposals DROP CONSTRAINT proposals_kind_check")
    op.execute(
        f"ALTER TABLE app.proposals ADD CONSTRAINT proposals_kind_check CHECK (kind IN {values})"
    )


def upgrade() -> None:
    _set_kind(_KIND_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM app.proposals WHERE kind = 'cast'")
    _set_kind(_KIND_OLD)
