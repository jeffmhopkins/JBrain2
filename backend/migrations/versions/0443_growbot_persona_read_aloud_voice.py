"""A GrowBot persona may speak in whatever voice read-aloud is set to.

The owner (2026-12-31): "keep grow bot on read a loud voice selection". 'read-aloud' is that
choice: the api reads it as `brain_answer_voice` and its speed, pitch and effects each time the
phone asks, so a change in Settings → Voice is the creature's next line. Kept beside 0442's
voice ids, so a persona can still have a voice of its own.

The column rides `growbot_personas`' owner-only RLS; no new table, so no new isolation test.

Revision ID: 0443
Revises: 0442
Create Date: 2026-12-31
"""

from alembic import op

revision = "0443"
down_revision = "0442"
branch_labels = None
depends_on = None

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_IDS = f"kokoro-[a-z0-9_]{{1,40}}|qwen3-(npu-)?[a-z_]{{1,40}}|qwen3-(npu-)?clone-{_UUID}"


def _check(extra: str) -> None:
    op.execute("ALTER TABLE app.growbot_personas DROP CONSTRAINT growbot_personas_voice_check")
    op.execute(
        "ALTER TABLE app.growbot_personas ADD CONSTRAINT growbot_personas_voice_check CHECK ("
        f"voice = ''{extra} OR voice ~ '^({_IDS})$')"
    )


def upgrade() -> None:
    _check(" OR voice = 'read-aloud'")


def downgrade() -> None:
    # A persona following read-aloud goes back to the box's default voice.
    op.execute("UPDATE app.growbot_personas SET voice = '' WHERE voice = 'read-aloud'")
    _check("")
