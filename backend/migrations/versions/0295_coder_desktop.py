"""Coder sessions' desktop switch: `desktop` on `coder_sandboxes`.

docs/plans/CODER_SESSIONS_PLAN.md C6b. A desktop session's sandbox runs the desktop image
(a virtual display, Chromium and the desktop's MCP tools) with a larger memory and CPU
share. Off by default; chosen at create, or when a stopped session is started again.

The token lookup (0280, 0292) returns it too: the coder route allows the desktop's tools
only for a token whose session has the desktop on.

Revision ID: 0295
Revises: 0294
Create Date: 2026-12-13
"""

from alembic import op

revision = "0295"
down_revision = "0294"
branch_labels = None
depends_on = None


def _by_token(with_desktop: bool) -> None:
    extra_col = ", desktop boolean" if with_desktop else ""
    extra_sel = ", c.desktop" if with_desktop else ""
    op.execute("DROP FUNCTION IF EXISTS app.coder_session_by_token_hash(bytea)")
    # Only a running session's token resolves (0280).
    op.execute(
        f"""
        CREATE FUNCTION app.coder_session_by_token_hash(p_hash bytea)
        RETURNS TABLE(sid text, owner_id uuid, model text, state text,
                      turn_open_until timestamptz, network_mode text, extra_hosts text[],
                      repo_url text{extra_col})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT c.sid, c.owner_id, c.model, c.state, c.turn_open_until, c.network_mode,
                 c.extra_hosts, c.repo_url{extra_sel}
            FROM app.coder_sandboxes c
           WHERE c.model_token_hash = p_hash AND c.state = 'running'
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION app.coder_session_by_token_hash(bytea) FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION app.coder_session_by_token_hash(bytea) TO jbrain_app")


def upgrade() -> None:
    op.execute("ALTER TABLE app.coder_sandboxes ADD COLUMN desktop boolean NOT NULL DEFAULT false")
    _by_token(with_desktop=True)


def downgrade() -> None:
    _by_token(with_desktop=False)
    op.execute("ALTER TABLE app.coder_sandboxes DROP COLUMN desktop")
