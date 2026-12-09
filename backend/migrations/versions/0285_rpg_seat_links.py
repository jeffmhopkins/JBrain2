"""Seat share links (docs/plans/SCIFI_RPG_PLAN.md §3b, wave R5): a guest plays one seat of one
game from a browser with no login.

Every share before this one is read-only. A seat link is the first a visitor ACTS through, so
the guest's whole authority is two policies here, keyed off `rpg_seat_context(token_hash)`
(`auth_context = 'rpg_seat'`, `principal_id` = the SHA-256 of the bearer token):

- `rpg_seat_links_guest` (SELECT): the one link whose hash is the pin, while it is live and
  unexpired, or for a day after its game ended (so the guest can read how it ended; every act
  still needs a live link). Any other dead link resolves to nothing, so its guest reads nothing.
- `rpg_seat_moves_guest` (INSERT only): a move whose link, game and seat are that live link's
  own, unconsumed, and for a `move` only while the link has turns left. The game and seat are
  checked here, not only in code, so a forged request cannot aim a move at another seat.

The guest has no grant on any other table (games, notes, hidden rolls, intakes, characters),
so the view it sees is built owner-side from the game row and filtered there; no UPDATE or
DELETE exists for it anywhere. A move is applied by the runner under the owner's context,
which re-checks the link and the pending decision first (rpg/seat_links.py).

Liveness does not depend on code remembering to close a link: a game saved `done` ends its
playable links in a trigger (suspended and expired ones are revoked, so ending a game never
gives a cut-off guest the ended grace), and deleting a game takes them with it.

Revision ID: 0285
Revises: 0284
Create Date: 2026-12-09
"""

from alembic import op

revision = "0285"
down_revision = "0284"
branch_labels = None
depends_on = None


# How long a guest can still read a link whose game ended: long enough to come back to the
# page and see the ending, short enough that a link does not stay readable for good.
ENDED_GRACE = "interval '24 hours'"


def _guest_pin(t: str) -> str:
    return (
        f"app.auth_ctx() = 'rpg_seat'"
        f" AND {t}.token_sha256 = current_setting('app.principal_id', true)"
    )


# The guest's link, pinned by its token's hash, and only while it can still be played.
def _guest_link(t: str) -> str:
    return f"{_guest_pin(t)} AND {t}.status = 'live' AND {t}.expires_at > now()"


# What the guest may read: its live link, or its link for a while after the game ended. The
# trigger below stamps `updated_at` when it ends a link, and nothing changes an ended one.
def _guest_read(t: str) -> str:
    return (
        f"{_guest_pin(t)} AND (({t}.status = 'live' AND {t}.expires_at > now())"
        f" OR ({t}.status = 'ended' AND {t}.updated_at > now() - {ENDED_GRACE}))"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.rpg_seat_links (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            game_id bigint NOT NULL REFERENCES app.rpg_games(id) ON DELETE CASCADE,
            seat text NOT NULL CHECK (seat IN ('s1', 's2', 's3', 's4')),
            -- Only the SHA-256 of the 256-bit bearer secret, shown once at mint.
            token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
            expires_at timestamptz NOT NULL,
            turn_budget integer NOT NULL CHECK (turn_budget BETWEEN 1 AND 200),
            turns_used integer NOT NULL DEFAULT 0 CHECK (turns_used >= 0),
            -- `expired` is not a status: it is `live` past `expires_at`, read at the time.
            status text NOT NULL DEFAULT 'live'
                CHECK (status IN ('live', 'suspended', 'revoked', 'ended')),
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    # One live link per seat: a second mint revokes the first in the same transaction.
    op.execute(
        "CREATE UNIQUE INDEX rpg_seat_links_one_live ON app.rpg_seat_links (game_id, seat)"
        " WHERE status = 'live'"
    )
    op.execute(
        """
        CREATE TABLE app.rpg_seat_moves (
            id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            link_id uuid NOT NULL REFERENCES app.rpg_seat_links(id) ON DELETE CASCADE,
            game_id bigint NOT NULL REFERENCES app.rpg_games(id) ON DELETE CASCADE,
            seat text NOT NULL CHECK (seat IN ('s1', 's2', 's3', 's4')),
            kind text NOT NULL CHECK (kind IN ('move', 'choose', 'pick', 'help')),
            body jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            consumed_at timestamptz,
            -- What the runner made of it: applied, refused, or stale (never consumed in time).
            outcome text CHECK (outcome IN ('applied', 'refused', 'stale'))
        )
        """
    )
    # One move in flight per link: a second one while the first is unconsumed is refused here.
    op.execute(
        "CREATE UNIQUE INDEX rpg_seat_moves_one_pending ON app.rpg_seat_moves (link_id)"
        " WHERE consumed_at IS NULL"
    )
    op.execute("CREATE INDEX rpg_seat_moves_game ON app.rpg_seat_moves (game_id, created_at)")
    for table in ("rpg_seat_links", "rpg_seat_moves"):
        op.execute(f"ALTER TABLE app.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE app.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {table}_owner ON app.{table}"
            " FOR ALL USING (app.is_owner()) WITH CHECK (app.is_owner())"
        )
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON app.{table} TO jbrain_app")
    op.execute(
        f"""
        CREATE POLICY rpg_seat_links_guest ON app.rpg_seat_links FOR SELECT
        USING ({_guest_read("app.rpg_seat_links")})
        """
    )
    op.execute(
        f"""
        CREATE POLICY rpg_seat_moves_guest ON app.rpg_seat_moves FOR INSERT
        WITH CHECK (
            consumed_at IS NULL
            AND outcome IS NULL
            AND EXISTS (
                SELECT 1 FROM app.rpg_seat_links l
                WHERE {_guest_link("l")}
                  AND l.id = app.rpg_seat_moves.link_id
                  AND l.game_id = app.rpg_seat_moves.game_id
                  AND l.seat = app.rpg_seat_moves.seat
                  AND (app.rpg_seat_moves.kind <> 'move' OR l.turns_used < l.turn_budget)
            )
        )
        """
    )
    # Runs as the caller, so only an owner's save of a game reaches it (no other context can
    # update a game), and the owner policy admits the update it makes. Only a link that could
    # still be played earns the ended grace: `ended` is readable for a day, so flipping a
    # suspended or expired link to it would hand a cut-off guest the transcript back. Those
    # are revoked instead, which no guest policy reads.
    op.execute(
        """
        CREATE FUNCTION app.rpg_seat_links_end_with_game() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            UPDATE app.rpg_seat_links
               SET status = CASE
                       WHEN status = 'live' AND expires_at > now() THEN 'ended'
                       ELSE 'revoked'
                   END,
                   updated_at = now()
             WHERE game_id = NEW.id AND status IN ('live', 'suspended');
            RETURN NEW;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER rpg_games_end_seat_links
        AFTER UPDATE OF status ON app.rpg_games
        FOR EACH ROW WHEN (NEW.status = 'done' AND OLD.status IS DISTINCT FROM 'done')
        EXECUTE FUNCTION app.rpg_seat_links_end_with_game()
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER rpg_games_end_seat_links ON app.rpg_games")
    op.execute("DROP FUNCTION app.rpg_seat_links_end_with_game()")
    op.execute("DROP TABLE app.rpg_seat_moves")
    op.execute("DROP TABLE app.rpg_seat_links")
