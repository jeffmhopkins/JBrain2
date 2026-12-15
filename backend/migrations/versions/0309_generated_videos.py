"""HTML video V1 (docs/plans/HTML_VIDEO_PLAN.md §6): `generated_videos`, `video_assets`,
`video_drafts`.

- `generated_videos`: one row per MP4 the `videorender` sidecar renders for a chat. Unlike a
  music track the row is written while the render runs, so a restart can find it: it carries
  the sidecar's job id, and the boot sweep re-attaches it or marks it failed. The page and the
  manifest it rendered are kept, so a draft can be rendered again at full quality. The UPDATE
  grant is column-level, on the render outcome and the title only; what was asked for (page,
  manifest, size, fps, quality) never changes.
- `video_assets`: a chat's asset manifest (pictures, clips, track, narration), as Jerv's
  `video_assets` tool wrote it. Immutable rows, newest per chat is current, so a video's
  `manifest_id` keeps naming the exact assets it was rendered from.
- `video_drafts`: a draft page under revision (`id` is the draft id). `rounds` counts the
  check-and-fix rounds, so the loop stays bounded across tool calls.

All three are owner-only with FORCE row level security, the same firewall as
`generated_music` (0301): a chat's pictures and voice are the owner's, never domain-scoped.
Assets and drafts go with their chat; a video outlives it, as a finished artifact.

Revision ID: 0309
Revises: 0308
Create Date: 2026-12-15
"""

from alembic import op

revision = "0309"
down_revision = "0308"
branch_labels = None
depends_on = None

_OUTCOME_COLUMNS = (
    "title, status, progress, frames_done, frames_total, error, sidecar_job_id,"
    " blob_sha256, poster_sha256, duration_s, size_bytes, finished_at"
)


def _owner_only(table: str) -> None:
    op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {table}_owner ON app.{table}"
        " USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.video_assets (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            agent_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            manifest jsonb NOT NULL,
            -- clock_timestamp, not now(): two saves in one transaction must still order,
            -- because the newest row is the chat's current manifest.
            created_at timestamptz NOT NULL DEFAULT clock_timestamp()
        )
        """
    )
    op.execute(
        "CREATE INDEX video_assets_session_idx"
        " ON app.video_assets (agent_session_id, created_at DESC)"
    )
    _owner_only("video_assets")
    op.execute("GRANT SELECT, INSERT, DELETE ON app.video_assets TO jbrain_app")

    op.execute(
        """
        CREATE TABLE app.video_drafts (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            agent_session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            html_sha256 text NOT NULL,
            manifest_id uuid,
            rounds int NOT NULL DEFAULT 0 CHECK (rounds >= 0),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX video_drafts_session_idx"
        " ON app.video_drafts (agent_session_id, updated_at DESC)"
    )
    _owner_only("video_drafts")
    op.execute("GRANT SELECT, INSERT, DELETE ON app.video_drafts TO jbrain_app")
    op.execute(
        "GRANT UPDATE (html_sha256, manifest_id, rounds, updated_at)"
        " ON app.video_drafts TO jbrain_app"
    )

    # manifest_id carries no foreign key: a manifest row going with its chat must not erase
    # which assets a surviving video was made from, and a re-render says so when it is gone.
    op.execute(
        """
        CREATE TABLE app.generated_videos (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            agent_session_id uuid
                REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            title text NOT NULL DEFAULT '',
            html_sha256 text NOT NULL,
            manifest_id uuid,
            recipe text,
            blob_sha256 text,
            poster_sha256 text,
            width int NOT NULL CHECK (width > 0),
            height int NOT NULL CHECK (height > 0),
            fps int NOT NULL CHECK (fps > 0),
            duration_s double precision,
            size_bytes bigint,
            quality text NOT NULL CHECK (quality IN ('draft', 'standard')),
            status text NOT NULL DEFAULT 'rendering'
                CHECK (status IN ('rendering', 'ready', 'failed')),
            progress double precision NOT NULL DEFAULT 0,
            frames_done int NOT NULL DEFAULT 0,
            frames_total int NOT NULL DEFAULT 0,
            error text,
            sidecar_job_id text,
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            CHECK (status <> 'ready' OR blob_sha256 IS NOT NULL)
        )
        """
    )
    op.execute(
        "CREATE INDEX generated_videos_created_idx ON app.generated_videos (created_at DESC)"
    )
    op.execute(
        "CREATE INDEX generated_videos_rendering_idx ON app.generated_videos (status)"
        " WHERE status = 'rendering'"
    )
    _owner_only("generated_videos")
    op.execute("GRANT SELECT, INSERT, DELETE ON app.generated_videos TO jbrain_app")
    op.execute(f"GRANT UPDATE ({_OUTCOME_COLUMNS}) ON app.generated_videos TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app.generated_videos")
    op.execute("DROP TABLE IF EXISTS app.video_drafts")
    op.execute("DROP TABLE IF EXISTS app.video_assets")
