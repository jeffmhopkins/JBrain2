"""A card stack's narrated reel (docs/plans/CARD_VALUES_PLAN.md W4).

Make reel renders a countdown of the stack's best cards on the box's video renderer, which
keeps every video in a chat: the stack remembers that chat, so a second reel lands beside the
first, and its newest video, which the stack view plays. `shared_reel_video_id` is the reel the
share page was last built with, so the app can say when a finished reel is not on it yet. The
foreign keys are SET NULL when the chat or the video is deleted, so a stack never points at
either once gone.

Revision ID: 0417
Revises: 0416
Create Date: 2026-12-28
"""

from alembic import op

revision = "0417"
down_revision = "0416"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.card_stacks"
        " ADD COLUMN reel_session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,"
        " ADD COLUMN reel_video_id uuid REFERENCES app.generated_videos(id) ON DELETE SET NULL,"
        " ADD COLUMN shared_reel_video_id uuid"
        " REFERENCES app.generated_videos(id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE app.card_stacks DROP COLUMN shared_reel_video_id,"
        " DROP COLUMN reel_video_id, DROP COLUMN reel_session_id"
    )
