"""A GrowBot persona may speak in a Qwen3 voice, or one of the owner's own voices.

The persona voice check (0265) allowed Kokoro ids only, so the persona's Voice picker listed
nothing else and the sidecar spoke anything else in Kokoro's default voice. It now also takes
the Qwen3 speakers ("qwen3-ryan", "qwen3-npu-ryan") and the owner's cloned or designed voices
("qwen3-clone-<uuid>", "qwen3-npu-clone-<uuid>"), the shapes 0438 gave the puppets (owner,
2026-12-31: "we should make it so this one can respond to qwen for streaming audio as well").

The column rides `growbot_personas`' owner-only RLS; no new table, so no new isolation test.

Revision ID: 0441
Revises: 0440
Create Date: 2026-12-31
"""

from alembic import op

revision = "0441"
down_revision = "0440"
branch_labels = None
depends_on = None

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def upgrade() -> None:
    op.execute("ALTER TABLE app.growbot_personas DROP CONSTRAINT growbot_personas_voice_check")
    op.execute(
        "ALTER TABLE app.growbot_personas ADD CONSTRAINT growbot_personas_voice_check CHECK ("
        "voice = '' OR voice ~ "
        f"'^(kokoro-[a-z0-9_]{{1,40}}|qwen3-(npu-)?[a-z_]{{1,40}}|qwen3-(npu-)?clone-{_UUID})$')"
    )


def downgrade() -> None:
    # A persona given a Qwen3 voice goes back to the box's default voice, which the old check
    # allows.
    op.execute(
        "UPDATE app.growbot_personas SET voice = '' WHERE voice !~ '^kokoro-[a-z0-9_]{1,40}$'"
    )
    op.execute("ALTER TABLE app.growbot_personas DROP CONSTRAINT growbot_personas_voice_check")
    op.execute(
        "ALTER TABLE app.growbot_personas ADD CONSTRAINT growbot_personas_voice_check"
        " CHECK (voice = '' OR voice ~ '^kokoro-[a-z0-9_]{1,40}$')"
    )
