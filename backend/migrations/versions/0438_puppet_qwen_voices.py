"""A puppet may speak in a Qwen3 voice, or one of the owner's own voices (PUPPETS_PLAN.md).

The voice check allowed Kokoro ids only, from when a puppet's mouth followed Kokoro's own
timings. Its mouth now follows Rhubarb, which reads any voice's audio, so the check also takes
the Qwen3 speakers ("qwen3-ryan", "qwen3-npu-ryan") and the owner's cloned or designed voices
("qwen3-clone-<uuid>", "qwen3-npu-clone-<uuid>") (owner, 2026-12-31: "Puppet voices need to be
able to use the Qwen voices").

Revision ID: 0438
Revises: 0437
Create Date: 2026-12-31
"""

from alembic import op

revision = "0438"
down_revision = "0437"
branch_labels = None
depends_on = None

_UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def upgrade() -> None:
    op.execute("ALTER TABLE app.puppets DROP CONSTRAINT puppets_voice_check")
    op.execute(
        "ALTER TABLE app.puppets ADD CONSTRAINT puppets_voice_check CHECK (voice ~ "
        f"'^(kokoro-[a-z_]{{1,40}}|qwen3-(npu-)?[a-z_]{{1,40}}|qwen3-(npu-)?clone-{_UUID})$')"
    )


def downgrade() -> None:
    # A puppet given a Qwen3 voice goes back to the default Kokoro one the old check allows.
    op.execute(
        "UPDATE app.puppets SET voice = 'kokoro-am_michael' WHERE voice !~ '^kokoro-[a-z_]{1,40}$'"
    )
    op.execute("ALTER TABLE app.puppets DROP CONSTRAINT puppets_voice_check")
    op.execute(
        "ALTER TABLE app.puppets ADD CONSTRAINT puppets_voice_check"
        " CHECK (voice ~ '^kokoro-[a-z_]{1,40}$')"
    )
