"""GrowBot voices: the family voices the creature knows by sound.

docs/plans/VOICE_ID_PLAN.md. A voice is a name and the voiceprints it was taught from: each
sample is the 512 numbers CAM++ made of a few seconds of that person reading a line into the
PWA (`deploy/tts-stt/voiceprint.py`). No audio is kept, here or anywhere; a print cannot be
played back. Voices belong to the household, not to a persona, so every creature shares them.

- `growbot_voices` — one row per person: `name` (unique, case-insensitively), when it was made,
  and when the creature last knew it (`last_heard_at`, stamped by the sidecar's match).
- `growbot_voice_samples` — one row per voiceprint, `print` a unit-length real[512].

Owner-only under RLS like 0258's: the sidecar's match runs under the system owner context after
`growbot.token` is checked; no share, member, device or capability session can read them, and no
agent tool, RAG or wiki ingest does. A voiceprint names a person, so it is kept as close as a face.

Revision ID: 0379
Revises: 0378
Create Date: 2026-12-24
"""

from alembic import op

revision = "0379"
down_revision = "0378"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.growbot_voices (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
            created_at timestamptz NOT NULL DEFAULT now(),
            last_heard_at timestamptz
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX growbot_voices_name ON app.growbot_voices (lower(name))")
    op.execute(
        """
        CREATE TABLE app.growbot_voice_samples (
            id bigserial PRIMARY KEY,
            voice_id uuid NOT NULL REFERENCES app.growbot_voices (id) ON DELETE CASCADE,
            print real[] NOT NULL CHECK (
                array_ndims(print) = 1 AND array_length(print, 1) = 512
            ),
            seconds real NOT NULL CHECK (seconds > 0),
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("CREATE INDEX growbot_voice_samples_voice ON app.growbot_voice_samples (voice_id)")
    for table in ("growbot_voices", "growbot_voice_samples"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")
    op.execute("GRANT USAGE ON SEQUENCE app.growbot_voice_samples_id_seq TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.growbot_voice_samples")
    op.execute("DROP TABLE app.growbot_voices")
