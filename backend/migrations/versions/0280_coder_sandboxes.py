"""Coder sessions: one row per sandbox, and the persona admitted by the agent and run CHECKs.

docs/plans/CODER_SESSIONS_PLAN.md §5 C2. `coder_sandboxes` is the api's durable record of a
Coder sandbox: its sid (the supervisor's container key, unrelated to the chat's UUID), the
chat it belongs to, its lifecycle state, the repo it cloned, its model, the sha256 of its
model token (never the token), and the relay-secret generation (the secret itself is derived,
never stored; a stop bumps the generation, which revokes it). `gateway_ip` is the gateway's
`coder_core` address the supervisor returned, so a restarted api can still reach a live
sandbox's relay; it is cleared on stop.

Owner-only RLS (`app.is_owner()`) like every owner table. Two lookups run before any owner is
known, so they go through SECURITY DEFINER functions as `0068_pairing_codes.py` does:

- `coder_session_by_token_hash(bytea)`: the model route's token check (the gateway presents
  the token; nothing else identifies the caller);
- `coder_sweep_rows()`: the api's bookkeeping sweep, which must see every row.

`agent_sessions.agent` and `tasks.agent` admit `coder` (last widened by 0226), and the run
log's `kind` admits `coder` for C3's runner (last widened by 0105).

Revision ID: 0280
Revises: 0279
Create Date: 2026-12-07
"""

from alembic import op

revision = "0280"
down_revision = "0279"
branch_labels = None
depends_on = None

_AGENTS = (
    "'curator', 'teacher', 'jerv', 'archivist', 'research', 'review', 'summarize',"
    " 'research_library', 'review_library', 'research_deep', 'research_reports',"
    " 'review_reports', 'research_scout', 'research_fetch', 'jmolt', 'jmolt_observer',"
    " 'note_ingest', 'minecraft_dave'"
)
_RUN_KINDS = "'agent', 'integration', 'pipeline', 'subagent'"


def _set_checks(agents: str, run_kinds: str) -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP CONSTRAINT agent_sessions_agent_check")
    op.execute(
        "ALTER TABLE app.agent_sessions ADD CONSTRAINT agent_sessions_agent_check"
        f" CHECK (agent IN ({agents}))"
    )
    op.execute("ALTER TABLE app.tasks DROP CONSTRAINT tasks_agent_check")
    op.execute(
        f"ALTER TABLE app.tasks ADD CONSTRAINT tasks_agent_check CHECK (agent IN ({agents}))"
    )
    op.execute("ALTER TABLE app.runs DROP CONSTRAINT runs_kind_check")
    op.execute(f"ALTER TABLE app.runs ADD CONSTRAINT runs_kind_check CHECK (kind IN ({run_kinds}))")


def upgrade() -> None:
    _set_checks(_AGENTS + ", 'coder'", _RUN_KINDS + ", 'coder'")
    op.execute(
        """
        CREATE TABLE app.coder_sandboxes (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            sid text NOT NULL UNIQUE CHECK (sid ~ '^[a-z0-9]{11}$'),
            owner_id uuid NOT NULL REFERENCES app.principals (id),
            session_id uuid REFERENCES app.agent_sessions (id) ON DELETE SET NULL,
            state text NOT NULL DEFAULT 'creating'
                CHECK (state IN ('creating', 'running', 'stopped', 'lost', 'deleting',
                                 'deleted')),
            repo_url text NOT NULL CHECK (char_length(repo_url) <= 2000),
            branch text NOT NULL CHECK (char_length(branch) BETWEEN 1 AND 200),
            model text NOT NULL,
            model_token_hash bytea CHECK (octet_length(model_token_hash) = 32),
            relay_generation integer NOT NULL DEFAULT 0 CHECK (relay_generation >= 0),
            gateway_ip text,
            acp_session_id text,
            turn_start_seq bigint,
            turn_open_until timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            last_owner_activity_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            stopped_reason text
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX coder_sandboxes_token_idx ON app.coder_sandboxes (model_token_hash)"
        " WHERE model_token_hash IS NOT NULL"
    )
    op.execute("ALTER TABLE app.coder_sandboxes ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE app.coder_sandboxes FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY coder_sandboxes_owner ON app.coder_sandboxes"
        " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
    )
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON app.coder_sandboxes TO jbrain_app")
    # Only a running session's token resolves: a stopped one has its hash cleared, and the
    # state test is here too so a row caught mid-stop can never authenticate.
    op.execute(
        """
        CREATE FUNCTION app.coder_session_by_token_hash(p_hash bytea)
        RETURNS TABLE(sid text, owner_id uuid, model text, state text,
                      turn_open_until timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT c.sid, c.owner_id, c.model, c.state, c.turn_open_until
            FROM app.coder_sandboxes c
           WHERE c.model_token_hash = p_hash AND c.state = 'running'
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION app.coder_sweep_rows()
        RETURNS TABLE(sid text, owner_id uuid, state text, model text,
                      created_at timestamptz, started_at timestamptz,
                      last_owner_activity_at timestamptz)
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = pg_catalog
        AS $$
          SELECT c.sid, c.owner_id, c.state, c.model, c.created_at, c.started_at,
                 c.last_owner_activity_at
            FROM app.coder_sandboxes c
           WHERE c.state <> 'deleted'
        $$
        """
    )
    for fn in ("coder_session_by_token_hash(bytea)", "coder_sweep_rows()"):
        op.execute(f"REVOKE ALL ON FUNCTION app.{fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION app.{fn} TO jbrain_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS app.coder_sweep_rows()")
    op.execute("DROP FUNCTION IF EXISTS app.coder_session_by_token_hash(bytea)")
    op.execute("DROP TABLE IF EXISTS app.coder_sandboxes")
    # Rows the narrower CHECKs would refuse go first, or the re-add fails.
    op.execute("DELETE FROM app.runs WHERE kind = 'coder'")
    op.execute("DELETE FROM app.tasks WHERE agent = 'coder'")
    op.execute("DELETE FROM app.agent_sessions WHERE agent = 'coder'")
    _set_checks(_AGENTS, _RUN_KINDS)
