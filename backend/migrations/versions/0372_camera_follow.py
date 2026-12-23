"""LAN cameras: a camera following what it sees is its own actor in the activity log.

docs/plans/LAN_CAMERAS_PLAN.md W3h. `app.camera_activity.actor` gains `follow`: a pan/tilt
camera that follows a person from its watch view and comes back (`cameras.follow`) logs its
start, its moves and its return as that actor, so the owner can tell its moves from jerv's,
a task's, his own and the box's plain way back (`motion`). The follow's settings are JSON in
the camera's detection settings (`DetectionSettings.follow`), so no column is added.

The downgrade deletes the follow's rows before putting the old CHECK back.

Revision ID: 0372
Revises: 0371
Create Date: 2026-12-23
"""

from alembic import op

revision = "0372"
down_revision = "0371"
branch_labels = None
depends_on = None


def _actors(actors: tuple[str, ...]) -> None:
    listed = ", ".join(f"'{a}'" for a in actors)
    op.execute("ALTER TABLE app.camera_activity DROP CONSTRAINT camera_activity_actor_check")
    op.execute(
        "ALTER TABLE app.camera_activity ADD CONSTRAINT camera_activity_actor_check"
        f" CHECK (actor IN ({listed}))"
    )


def upgrade() -> None:
    _actors(("jerv", "task", "owner", "motion", "follow"))


def downgrade() -> None:
    op.execute("DELETE FROM app.camera_activity WHERE actor = 'follow'")
    _actors(("jerv", "task", "owner", "motion"))
