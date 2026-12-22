"""Admit the `camera-talk` Proposal kind: a chat asking to hold a camera's microphone and speaker.

docs/plans/DOOR_TALK_PLAN.md §4. `camera_say` and `camera_listen` work only in a chat that holds
the camera; the first call stages this card, and the owner gives the chat the camera for a set
time (agent/cameraaudiotools.py). A staged Proposal needs its kind in this CHECK.

No new table, so no new RLS surface: `app.proposals` keeps its owner policy, and the grant
itself is an owner-only settings row.
"""

from __future__ import annotations

from alembic import op

revision = "0361"
down_revision = "0360"
branch_labels = None
depends_on = None

# 0330's _KIND_NEW, verbatim: the constraint as it stands on the live box.
_KIND_OLD = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft', 'jcontrol',"
    " 'cast')"
)
_KIND_NEW = (
    "('correction', 'knowledge', 'appointment', 'wiki-restructure',"
    " 'prompt-edit', 'skill-promotion', 'predicate-canon', 'egress',"
    " 'intake-link', 'intake-submission', 'owner-prefs',"
    " 'merge', 'remove-library-video', 'remove-research-report', 'minecraft', 'jcontrol',"
    " 'cast', 'camera-talk')"
)


def _set_kind(values: str) -> None:
    op.execute("ALTER TABLE app.proposals DROP CONSTRAINT proposals_kind_check")
    op.execute(
        f"ALTER TABLE app.proposals ADD CONSTRAINT proposals_kind_check CHECK (kind IN {values})"
    )


def upgrade() -> None:
    _set_kind(_KIND_NEW)


def downgrade() -> None:
    op.execute("DELETE FROM app.proposals WHERE kind = 'camera-talk'")
    _set_kind(_KIND_OLD)
