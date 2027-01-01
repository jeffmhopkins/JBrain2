"""The single reader and writer of `app.puppets` (migration 0427; PUPPETS_PLAN.md §4).

Every call runs under the caller's context, so RLS (`has_domain_scope('general')`) decides
whether a puppet is visible; an owner chat with no read scopes (a Research chat, a spoken turn)
reads as the owner narrowed to `general`, `foodtools._food_session`'s rule. A rig is sanitized
again, and its other fields checked again, every time a row is read, so a tightened fence
covers puppets saved before it changed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.video import puppets

PROMPT_MAX = 1000
MAX_PUPPETS = 200
# A draft the owner neither kept nor deleted goes after this long, counted from its last
# change, so a puppet the owner un-keeps gets a fresh day rather than vanishing.
DRAFT_HOURS = 24
# Serializes the count-then-insert, so two drawings landing together can't pass the cap.
_LOCK_KEY = 0x70757070
_COLS = (
    "id::text, name, prompt, rig, mouth, voice, speed, motion, seed, kept, created_at,"
    " parent_id::text AS parent"
)


class PuppetLimit(ValueError):
    """The box holds as many puppets as it keeps; the message is a sentence for the owner."""

    @staticmethod
    def sentence() -> str:
        return f"The box keeps {MAX_PUPPETS} puppets; delete one first."


@dataclass(frozen=True)
class StoredPuppet:
    puppet: puppets.Puppet
    prompt: str
    kept: bool
    created_at: datetime
    # The puppet this draft is a change to, not saved yet (migration 0445); None for a puppet.
    parent: str | None = None


def _row(r: Any) -> StoredPuppet | None:
    try:
        rig = puppets.mend_rig(puppets.sanitize_rig(r.rig))
    except puppets.RigError:
        # A rig the fence now refuses is not drawn anywhere; the row stays for the owner to
        # delete, but is never listed or embedded.
        return None
    fields = puppets.checked_fields(
        {"name": r.name, "mouth": r.mouth, "motion": r.motion, "voice": r.voice, "speed": r.speed}
    )
    puppet = puppets.Puppet(key=r.id, rig=rig, seed=int(r.seed), **fields)
    return StoredPuppet(
        puppet=puppet, prompt=r.prompt, kept=bool(r.kept), created_at=r.created_at, parent=r.parent
    )


def _reader(ctx: SessionContext) -> SessionContext:
    """A Research chat's Jerv answered "No puppets of your own are saved" beside the owner's
    kept one (owner, 2027-01-01): its session reads no domains. Puppets are the owner's own
    drawings in `general`, so such a session sees them, and never anything wider; a device
    key, a token or a chat narrowed to another domain stays as it was."""
    if ctx.principal_kind == "owner" and ctx.owner_scoped and not ctx.domain_scopes:
        return replace(ctx, domain_scopes=("general",))
    return ctx


class PuppetRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]) -> None:
        self._maker = maker

    async def list(self, ctx: SessionContext, *, drafts: bool = False) -> list[StoredPuppet]:
        """Kept puppets newest first; with `drafts`, the unkept ones from the last day and every
        puppet's change too, which the sweep never takes."""
        fresh = f"updated_at > now() - interval '{DRAFT_HOURS} hours'"
        where = "kept" if not drafts else f"kept OR parent_id IS NOT NULL OR {fresh}"
        async with scoped_session(self._maker, _reader(ctx)) as s:
            rows = await s.execute(
                text(f"SELECT {_COLS} FROM app.puppets WHERE {where} ORDER BY created_at DESC")
            )
            return [p for p in map(_row, rows) if p is not None]

    async def get(self, ctx: SessionContext, puppet_id: str) -> StoredPuppet | None:
        async with scoped_session(self._maker, _reader(ctx)) as s:
            row = (
                await s.execute(
                    text(f"SELECT {_COLS} FROM app.puppets WHERE id = cast(:id AS uuid)"),
                    {"id": puppet_id},
                )
            ).first()
        return _row(row) if row is not None else None

    async def add_draft(
        self,
        ctx: SessionContext,
        drawn: puppets.Puppet,
        prompt: str,
        *,
        change_of: str | None = None,
    ) -> StoredPuppet:
        """Save a fresh drawing as a draft, sweeping old drafts first so they never pile up.
        `change_of` is the puppet it was changed from: the draft is that puppet modified, and a
        change made to a change is still a change to the same puppet, which has one change at
        a time, this one. A base that is a draft not kept, or one deleted meanwhile, leaves the
        draft a new puppet rather than failing a drawing that took minutes."""
        rig = puppets.sanitize_rig(drawn.rig)
        fields = puppets.checked_fields(
            {
                "name": drawn.name,
                "mouth": drawn.mouth,
                "motion": drawn.motion,
                "voice": drawn.voice,
                "speed": drawn.speed,
            }
        )
        words = puppets.plain(prompt)[:PROMPT_MAX] or fields["name"]
        async with scoped_session(self._maker, _reader(ctx)) as s:
            await s.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _LOCK_KEY})
            await self._sweep(s)
            count = (await s.execute(text("SELECT count(*) FROM app.puppets"))).scalar_one()
            if count >= MAX_PUPPETS:
                raise PuppetLimit(PuppetLimit.sentence())
            row = (
                await s.execute(
                    text(
                        "INSERT INTO app.puppets (name, prompt, rig, mouth, voice, speed, motion,"
                        " seed, parent_id) VALUES (:name, :prompt, :rig, cast(:mouth AS jsonb),"
                        " :voice, :speed, cast(:motion AS jsonb), :seed,"
                        " (SELECT coalesce(b.parent_id, b.id) FROM app.puppets b"
                        "  WHERE b.id = cast(:base AS uuid)"
                        "  AND (b.kept OR b.parent_id IS NOT NULL)))"
                        f" RETURNING {_COLS}"
                    ),
                    {
                        "name": fields["name"],
                        "prompt": words,
                        "rig": rig,
                        "mouth": json.dumps(fields["mouth"]),
                        "voice": fields["voice"],
                        "speed": fields["speed"],
                        "motion": json.dumps(fields["motion"]),
                        "seed": int(drawn.seed) % 2_000_000_000,
                        "base": change_of if change_of and puppets.is_saved_id(change_of) else None,
                    },
                )
            ).one()
            if row.parent is not None:
                # A change is the puppet modified, under its name: a redraw's model may name it
                # anew, and the screen names the puppet, not its change.
                row = (
                    await s.execute(
                        text(
                            "UPDATE app.puppets c SET name = p.name FROM app.puppets p"
                            " WHERE c.id = cast(:id AS uuid) AND p.id = c.parent_id"
                            f" RETURNING {', '.join('c.' + c.strip() for c in _COLS.split(','))}"
                        ),
                        {"id": row.id},
                    )
                ).one()
                await s.execute(
                    text(
                        "DELETE FROM app.puppets WHERE parent_id = cast(:parent AS uuid)"
                        " AND id <> cast(:id AS uuid) AND NOT kept"
                    ),
                    {"parent": row.parent, "id": row.id},
                )
        stored = _row(row)
        assert stored is not None  # sanitized above, by the same fence
        return stored

    async def count(self, ctx: SessionContext) -> int:
        async with scoped_session(self._maker, _reader(ctx)) as s:
            return int((await s.execute(text("SELECT count(*) FROM app.puppets"))).scalar_one())

    async def update(
        self,
        ctx: SessionContext,
        puppet_id: str,
        *,
        name: str | None = None,
        kept: bool | None = None,
        voice: str | None = None,
        detach: bool = False,
    ) -> StoredPuppet | None:
        """The puppet changed, or None when it isn't one the caller can see. `detach` makes a
        change a puppet of its own: Save as new."""
        sets: list[str] = ["updated_at = now()"]
        params: dict[str, object] = {"id": puppet_id}
        if name is not None:
            sets.append("name = :name")
            params["name"] = puppets.checked_fields({"name": name})["name"]
        if kept is not None:
            sets.append("kept = :kept")
            params["kept"] = kept
        if voice is not None:
            sets.append("voice = :voice")
            params["voice"] = puppets.checked_fields({"voice": voice})["voice"]
        if detach:
            sets.append("parent_id = NULL")
        async with scoped_session(self._maker, _reader(ctx)) as s:
            row = (
                await s.execute(
                    text(
                        f"UPDATE app.puppets SET {', '.join(sets)}"
                        f" WHERE id = cast(:id AS uuid) RETURNING {_COLS}"
                    ),
                    params,
                )
            ).first()
        return _row(row) if row is not None else None

    async def save_over(self, ctx: SessionContext, change_id: str) -> StoredPuppet | None:
        """Save a change over the puppet it changes: the puppet keeps its row, id and name, and
        takes the change's look, mouths, motion, words and voice; the change is gone. None when
        `change_id` is no change of a puppet the caller can see."""
        async with scoped_session(self._maker, _reader(ctx)) as s:
            row = (
                await s.execute(
                    text(
                        "UPDATE app.puppets p SET rig = c.rig, mouth = c.mouth, motion = c.motion,"
                        " seed = c.seed, prompt = c.prompt, voice = c.voice, speed = c.speed,"
                        " source = c.source, kept = true, updated_at = now()"
                        " FROM app.puppets c WHERE c.id = cast(:id AS uuid) AND p.id = c.parent_id"
                        f" RETURNING {', '.join('p.' + c.strip() for c in _COLS.split(','))}"
                    ),
                    {"id": change_id},
                )
            ).first()
            if row is None:
                return None
            await s.execute(
                text("DELETE FROM app.puppets WHERE id = cast(:id AS uuid)"), {"id": change_id}
            )
        return _row(row)

    async def delete(self, ctx: SessionContext, puppet_id: str) -> bool:
        async with scoped_session(self._maker, _reader(ctx)) as s:
            gone = await s.execute(
                text("DELETE FROM app.puppets WHERE id = cast(:id AS uuid) RETURNING id"),
                {"id": puppet_id},
            )
            return gone.first() is not None

    async def sweep(self, ctx: SessionContext) -> None:
        async with scoped_session(self._maker, _reader(ctx)) as s:
            await self._sweep(s)

    @staticmethod
    async def _sweep(s: AsyncSession) -> None:
        # A puppet's change waits for Save or Discard however long: the puppet is modified,
        # and a change gone on its own would lose the owner's work.
        await s.execute(
            text(
                "DELETE FROM app.puppets WHERE NOT kept AND parent_id IS NULL"
                f" AND updated_at < now() - interval '{DRAFT_HOURS} hours'"
            )
        )
