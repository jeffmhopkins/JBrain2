"""Coder sessions' network modes: `network_mode` and `extra_hosts` on `coder_sandboxes`.

docs/plans/CODER_SESSIONS_PLAN.md §5 C2b. A session's mode says what its sandbox may reach
through coder-egress: `off` (nothing), `code` (the owner's Code host list plus the session's
own `extra_hosts`) or `web` (any public site, as before). Default `code`.

`extra_hosts` reaches a Squid config (coder-egress's per-session dstdomain list), so the
CHECK holds it to what the api and the supervisor also enforce: at most 16 entries, each a
lowercase host name or leading-dot suffix of at least two labels with an alphabetic last
label (never an address, never a wildcard), no NULLs.

The two SECURITY DEFINER lookups (0280) return the new columns and the repo URL (whose host
a session always reaches in Code, for its fetches): the MCP route reads the mode off the
token's row, and the sweep rebuilds coder-egress's lists from every row.

Revision ID: 0292
Revises: 0291
Create Date: 2026-12-12
"""

from alembic import op

revision = "0292"
down_revision = "0291"
branch_labels = None
depends_on = None

_HOST = r"\.?([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"


def _functions(with_modes: bool) -> None:
    extra_cols = ", network_mode text, extra_hosts text[], repo_url text" if with_modes else ""
    extra_sel = ", c.network_mode, c.extra_hosts, c.repo_url" if with_modes else ""
    op.execute("DROP FUNCTION IF EXISTS app.coder_session_by_token_hash(bytea)")
    op.execute("DROP FUNCTION IF EXISTS app.coder_sweep_rows()")
    # Only a running session's token resolves (0280).
    op.execute(
        f"""
        CREATE FUNCTION app.coder_session_by_token_hash(p_hash bytea)
        RETURNS TABLE(sid text, owner_id uuid, model text, state text,
                      turn_open_until timestamptz{extra_cols})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT c.sid, c.owner_id, c.model, c.state, c.turn_open_until{extra_sel}
            FROM app.coder_sandboxes c
           WHERE c.model_token_hash = p_hash AND c.state = 'running'
        $$
        """
    )
    op.execute(
        f"""
        CREATE FUNCTION app.coder_sweep_rows()
        RETURNS TABLE(sid text, owner_id uuid, state text, model text,
                      created_at timestamptz, started_at timestamptz,
                      last_owner_activity_at timestamptz{extra_cols})
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT c.sid, c.owner_id, c.state, c.model, c.created_at, c.started_at,
                 c.last_owner_activity_at{extra_sel}
            FROM app.coder_sandboxes c
           WHERE c.state <> 'deleted'
        $$
        """
    )
    for fn in ("coder_session_by_token_hash(bytea)", "coder_sweep_rows()"):
        op.execute(f"REVOKE ALL ON FUNCTION app.{fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION app.{fn} TO jbrain_app")


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.coder_sandboxes"
        " ADD COLUMN network_mode text NOT NULL DEFAULT 'code'"
        " CONSTRAINT coder_sandboxes_network_mode_check"
        " CHECK (network_mode IN ('off', 'code', 'web')),"
        " ADD COLUMN extra_hosts text[] NOT NULL DEFAULT '{}'"
    )
    # Each element whole: joined with commas, the string must be hosts and commas only, and no
    # element may carry a comma itself (else "a,b" passes as one element). array_to_string
    # drops NULLs, so they are refused on their own.
    op.execute(
        "ALTER TABLE app.coder_sandboxes ADD CONSTRAINT coder_sandboxes_extra_hosts_check"
        " CHECK (cardinality(extra_hosts) <= 16"
        " AND array_position(extra_hosts, NULL) IS NULL"
        " AND char_length(array_to_string(extra_hosts, ',')) <= 16 * 254"
        " AND strpos(array_to_string(extra_hosts, ''), ',') = 0"
        f" AND (cardinality(extra_hosts) = 0 OR array_to_string(extra_hosts, ',')"
        f" ~ '^{_HOST}(,{_HOST})*$'))"
    )
    _functions(with_modes=True)


def downgrade() -> None:
    _functions(with_modes=False)
    op.execute("ALTER TABLE app.coder_sandboxes DROP CONSTRAINT coder_sandboxes_extra_hosts_check")
    op.execute("ALTER TABLE app.coder_sandboxes DROP COLUMN extra_hosts, DROP COLUMN network_mode")
