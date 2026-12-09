"""Admit the `jcontrol` Proposal kind: text Jerv wants to type on the owner's PC.

docs/plans/JCONTROL_PLAN.md. Text the owner didn't write, typed or put on a PC's clipboard
through JControl, waits on an approval card unless the owner's Settings say "Always allow"
or a card granted the chat a while (agent/jcontroltools.py). A staged Proposal needs its
kind in this CHECK.

No new table, so no new RLS surface: `app.proposals` keeps its owner policy.
"""

from __future__ import annotations

from alembic import op

revision = "0284"
down_revision = "0283"
branch_labels = None
depends_on = None

# 0227's _KIND_NEW, verbatim: the constraint as it stands on the live box.
_KIND_OLD = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft')"
)
_KIND_NEW = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft', 'jcontrol')"
)


def _set_kind(values: str) -> None:
    op.execute("ALTER TABLE app.proposals DROP CONSTRAINT proposals_kind_check")
    op.execute(
        f"ALTER TABLE app.proposals ADD CONSTRAINT proposals_kind_check CHECK (kind IN {values})"
    )


def upgrade() -> None:
    _set_kind(_KIND_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM app.proposals WHERE kind = 'jcontrol'")
    _set_kind(_KIND_OLD)
