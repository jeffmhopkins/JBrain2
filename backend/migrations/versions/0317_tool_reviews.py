"""`tool_reviews` and `tool_review_reports` — the nightly tool-use review's verdicts and the weekly
report built from them (docs/reference/TOOL_USE_REVIEW.md).

A review row covers one stretch of one conversation (`from_seq`..`through_seq` of its
`agent_turns`), so a chat that goes on for days has its later turns read on later nights and
nothing is read twice. `(session_id, from_seq)` is unique because a failed read is retried
over the same stretch and replaces its own row. Owner-only like the transcripts they are
read from: a row can carry a finding's quoted arguments. `session_id` cascades, so deleting
a chat deletes what the review said about it.

A report is one per week, keyed by its Monday; `session_id` is the chat it was delivered
into, kept when that chat is deleted. That chat's `agent_sessions.origin` is `tool_review`,
which the origin CHECK (0308) now admits, so the review can tell its own report apart and
never review it.

Revision ID: 0317
Revises: 0316
Create Date: 2026-12-16
"""

from alembic import op

revision = "0317"
down_revision = "0316"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        " CHECK (origin IN ('panel', 'pwa', 'debug', 'tool_review'))"
    )
    op.execute(
        """
        CREATE TABLE app.tool_reviews (
            id uuid PRIMARY KEY,
            session_id uuid NOT NULL
                REFERENCES app.agent_sessions(id) ON DELETE CASCADE,
            agent text NOT NULL,
            title text NOT NULL DEFAULT '',
            parent_session_id uuid,
            from_seq bigint NOT NULL,
            through_seq bigint NOT NULL,
            activity_at timestamptz NOT NULL,
            turns integer NOT NULL DEFAULT 0,
            calls integer NOT NULL DEFAULT 0,
            failed_calls integer NOT NULL DEFAULT 0,
            flags jsonb NOT NULL DEFAULT '[]'::jsonb,
            findings jsonb NOT NULL DEFAULT '[]'::jsonb,
            dismissed jsonb NOT NULL DEFAULT '[]'::jsonb,
            verdict text NOT NULL CHECK (verdict IN ('clean', 'minor', 'problems', 'error')),
            summary text NOT NULL DEFAULT '',
            sensitive boolean NOT NULL DEFAULT true,
            model text NOT NULL DEFAULT '',
            prompt_version text NOT NULL DEFAULT '',
            error text NOT NULL DEFAULT '',
            attempts integer NOT NULL DEFAULT 1,
            reviewed_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (session_id, from_seq)
        )
        """
    )
    op.execute("CREATE INDEX tool_reviews_activity_idx ON app.tool_reviews (activity_at)")
    op.execute("ALTER TABLE app.tool_reviews ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.tool_reviews FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tool_reviews_owner ON app.tool_reviews
        FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.tool_reviews TO jbrain_app")

    op.execute(
        """
        CREATE TABLE app.tool_review_reports (
            week_start date PRIMARY KEY,
            week_end date NOT NULL,
            body_md text NOT NULL,
            stats jsonb NOT NULL DEFAULT '{}'::jsonb,
            session_id uuid REFERENCES app.agent_sessions(id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("ALTER TABLE app.tool_review_reports ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.tool_review_reports FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tool_review_reports_owner ON app.tool_review_reports
        FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.tool_review_reports TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP TABLE app.tool_review_reports")
    op.execute("DROP TABLE app.tool_reviews")
    op.execute("UPDATE app.agent_sessions SET origin = NULL WHERE origin = 'tool_review'")
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_origin_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_origin_check"
        " CHECK (origin IN ('panel', 'pwa', 'debug'))"
    )
