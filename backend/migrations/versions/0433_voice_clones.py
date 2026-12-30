"""Read-aloud voices cloned from a recording (Qwen3-TTS Base, `gufo-tts`).

One row per voice the owner cloned: its name, the recording (a WAV of at most 30 seconds, the
longest reference Gufo takes, and 1.5 MB, what tts-stt forwards; the PWA sends 16 kHz mono PCM16,
under 1 MB), and what was said in it, which Base needs beside the audio to copy the voice closely.
Each render sends the recording and the transcript to the speech service; nothing else keeps them.

Kept in the row rather than the blob store so the owner-only policy covers the audio itself: a
recording of someone's voice is enough to speak as them. Owner-only, like 0379's GrowBot voices.

Revision ID: 0433
Revises: 0432
Create Date: 2026-12-30
"""

from alembic import op

revision = "0433"
down_revision = "0432"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.voice_clones (
            id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            name        text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 40),
            transcript  text NOT NULL CHECK (char_length(transcript) BETWEEN 1 AND 1000),
            audio       bytea NOT NULL CHECK (octet_length(audio) BETWEEN 44 AND 1500000),
            seconds     real NOT NULL CHECK (seconds > 0 AND seconds <= 30),
            created_at  timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("ALTER TABLE app.voice_clones ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.voice_clones FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY voice_clones_owner ON app.voice_clones
        USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.voice_clones TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.voice_clones")
