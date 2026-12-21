"""The desk: authors on a chat's pad, and the one folder a pad file's name may have.

jerv and the helpers running beside it pass files on a shared desk, kept in the root chat's pad
under `desk/` (docs/plans/BUILDER_AGENTS_PLAN.md §4.2). The table is owner-only and a helper
runs as the owner, so Postgres cannot tell a helper from jerv: who may change a desk file, and
which versions of it a helper reads back, is decided by who saved it, and that is what
`author` records. Rows from before carry 'jerv', since the pad was jerv's alone then. The name
checks take the `desk/` prefix, and only it; a file named `desk`, now a reserved name, is renamed
`desk.txt` so jerv can still open it.

No new table, so no new RLS surface: both keep their owner policy and jmolt's deny.

Revision ID: 0332
Revises: 0331
Create Date: 2026-12-21
"""

from alembic import op

revision = "0332"
down_revision = "0331"
branch_labels = None
depends_on = None

_PLAIN = "[A-Za-z0-9][A-Za-z0-9._-]{0,63}"


def _names(pattern: str, reserved: str) -> None:
    op.execute("ALTER TABLE app.chat_pad_files DROP CONSTRAINT chat_pad_files_name_check")
    op.execute(
        "ALTER TABLE app.chat_pad_files ADD CONSTRAINT chat_pad_files_name_check"
        f" CHECK (name ~ '^{pattern}$' AND name <> 'versions'{reserved})"
    )
    op.execute("ALTER TABLE app.chat_pad_versions DROP CONSTRAINT chat_pad_versions_name_check")
    op.execute(
        "ALTER TABLE app.chat_pad_versions ADD CONSTRAINT chat_pad_versions_name_check"
        f" CHECK (name ~ '^{pattern}$')"
    )


def upgrade() -> None:
    for table in ("chat_pad_files", "chat_pad_versions"):
        op.execute(f"ALTER TABLE app.{table} ADD COLUMN author text NOT NULL DEFAULT 'jerv'")
    op.execute(
        "UPDATE app.chat_pad_files t SET name = 'desk.txt' WHERE name = 'desk' AND NOT EXISTS"
        " (SELECT 1 FROM app.chat_pad_files o WHERE o.agent_session_id = t.agent_session_id"
        " AND o.name = 'desk.txt')"
    )
    # A file kept as `desk` (its chat already had a desk.txt) keeps its versions too.
    op.execute(
        "UPDATE app.chat_pad_versions t SET name = 'desk.txt' WHERE name = 'desk' AND NOT EXISTS"
        " (SELECT 1 FROM app.chat_pad_files f WHERE f.agent_session_id = t.agent_session_id"
        " AND f.name = 'desk') AND NOT EXISTS (SELECT 1 FROM app.chat_pad_versions v"
        " WHERE v.agent_session_id = t.agent_session_id AND v.name = 'desk.txt'"
        " AND v.version = t.version)"
    )
    _names(f"(desk/)?{_PLAIN}", " AND name <> 'desk/versions'")
    # A handover (desk_handoff) moves a file to another member, so the file's author is
    # updatable; a version's never changes once saved, except when a re-save takes its number.
    op.execute("GRANT UPDATE (author) ON app.chat_pad_files TO jbrain_app")
    op.execute("GRANT UPDATE (author) ON app.chat_pad_versions TO jbrain_app")


def downgrade() -> None:
    op.execute("DELETE FROM app.chat_pad_versions WHERE name LIKE 'desk/%'")
    op.execute("DELETE FROM app.chat_pad_files WHERE name LIKE 'desk/%'")
    _names(_PLAIN, "")
    for table in ("chat_pad_files", "chat_pad_versions"):
        op.execute(f"ALTER TABLE app.{table} DROP COLUMN author")
