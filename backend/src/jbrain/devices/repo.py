"""Device provisioning over an RLS-scoped session.

A "device" is a `Subject(kind='device')` with a bound `Principal(kind='device_key')`
that authenticates OwnTracks ingest (Phase 7). Provisioning, rotation, and
revocation are owner-only: every method runs under the caller's owner
`SessionContext`, so the `subjects`/`principals` RLS policies (owner-only writes)
are the enforcement — not application politeness.
"""

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session

#: Which devices a listing wants. Named at every call site rather than defaulted, because the
#: answer is a privacy boundary as much as a filter: the Location screen's list must not show
#: panels (they write no fixes, and one row per flash buried the two the owner needed to revoke),
#: while the owner's admin API must still see every device there is.
DeviceScope = Literal["all", "phones", "endpoints"]

#: What an endpoint device IS (migration 0211). `None` is a phone. Defined here, beside the
#: column that stores it, so the API layer names a role rather than restating the set.
DeviceRole = Literal["jpet", "display"]

_SCOPE_SQL: dict[str, str] = {
    "all": "",
    "phones": " AND s.device_role IS NULL",
    "endpoints": " AND s.device_role IS NOT NULL",
}


@dataclass(frozen=True)
class DeviceInfo:
    """A provisioned device. `id` is the device's subject id (its stable identity);
    `revoked` is True once it has no active key."""

    id: str
    label: str
    created_at: datetime
    revoked: bool
    #: `None` for a phone; `'jpet'` or `'display'` for an endpoint panel (migration 0211).
    device_role: DeviceRole | None = None


@dataclass(frozen=True)
class LinkedPerson:
    """The Person entity an operational device subject is bound to (via the owner-set
    `entities.subject_id` link), identified by entity id and canonical name."""

    entity_id: str
    canonical_name: str


class DeviceRepo(Protocol):
    async def provision(
        self,
        ctx: SessionContext,
        *,
        label: str,
        key_hash: str,
        device_role: DeviceRole | None = None,
    ) -> DeviceInfo: ...

    async def list(
        self, ctx: SessionContext, *, scope: DeviceScope = "all"
    ) -> Sequence[DeviceInfo]: ...

    async def rotate(self, ctx: SessionContext, device_id: str, key_hash: str) -> bool: ...

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool: ...

    async def reflash(
        self, ctx: SessionContext, *, label: str, device_role: DeviceRole, key_hash: str
    ) -> DeviceInfo | None: ...

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool: ...

    async def delete(self, ctx: SessionContext, device_id: str) -> bool: ...


class SqlDeviceRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def provision(
        self,
        ctx: SessionContext,
        *,
        label: str,
        key_hash: str,
        device_role: DeviceRole | None = None,
    ) -> DeviceInfo:
        sid, pid = str(uuid.uuid4()), str(uuid.uuid4())
        async with scoped_session(self._maker, ctx) as session:
            created_at = (
                await session.execute(
                    text(
                        "INSERT INTO app.subjects (id, display_name, kind, device_role)"
                        " VALUES (:sid, :label, 'device', :role) RETURNING created_at"
                    ),
                    {"sid": sid, "label": label, "role": device_role},
                )
            ).scalar_one()
            await session.execute(
                text(
                    "INSERT INTO app.principals (id, kind, subject_id, key_hash, label)"
                    " VALUES (:pid, 'device_key', :sid, :kh, :label)"
                ),
                {"pid": pid, "sid": sid, "kh": key_hash, "label": label},
            )
        return DeviceInfo(
            id=sid, label=label, created_at=created_at, revoked=False, device_role=device_role
        )

    async def list(
        self, ctx: SessionContext, *, scope: DeviceScope = "all"
    ) -> Sequence[DeviceInfo]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT s.id, s.display_name, s.created_at, s.device_role,"
                        " bool_or(p.id IS NOT NULL) AS has_active_key"
                        " FROM app.subjects s"
                        " LEFT JOIN app.principals p"
                        "   ON p.subject_id = s.id AND p.kind = 'device_key'"
                        "   AND p.revoked_at IS NULL"
                        # Interpolated, not bound: the scope is a Literal the type checker
                        # closes over, so the only strings that can reach here are the three
                        # in `_SCOPE_SQL`.
                        f" WHERE s.kind = 'device'{_SCOPE_SQL[scope]}"
                        " GROUP BY s.id, s.display_name, s.created_at, s.device_role"
                        " ORDER BY s.created_at DESC"
                    )
                )
            ).all()
        return [
            DeviceInfo(
                id=str(r.id),
                label=r.display_name,
                created_at=r.created_at,
                revoked=not r.has_active_key,
                device_role=r.device_role,
            )
            for r in rows
        ]

    async def rotate(self, ctx: SessionContext, device_id: str, key_hash: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            if not await self._is_device(session, device_id):
                return False
            await self._revoke_keys(session, device_id)
            await session.execute(
                text(
                    "INSERT INTO app.principals (id, kind, subject_id, key_hash, label)"
                    " SELECT gen_random_uuid(), 'device_key', :sid, :kh, display_name"
                    " FROM app.subjects WHERE id = :sid"
                ),
                {"sid": device_id, "kh": key_hash},
            )
        return True

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool:
        async with scoped_session(self._maker, ctx) as session:
            if not await self._is_device(session, device_id):
                return False
            await self._revoke_keys(session, device_id)
        return True

    async def reflash(
        self, ctx: SessionContext, *, label: str, device_role: DeviceRole, key_hash: str
    ) -> DeviceInfo | None:
        """Re-credential the panel already known by this name and role. None if there is none.

        A PANEL IS THE SUBJECT; THE KEY IS ONLY ITS CREDENTIAL. This is what `rotate` has always
        done for a phone, and what the flash could not do for a panel because it had no way to
        recognize the unit in front of it — so every flash minted a whole new identity, and a
        panel flashed thirteen times was thirteen subjects and thirteen live keys under one name.

        Name AND role is that recognition, and it is narrow on purpose: it will not let a display
        called `Jeff` step into a pet called `Jeff`. It is also the ONLY handle there is — the
        physical board carries nothing the box can read, because the flash is what puts a
        credential on it in the first place.

        What this buys beyond tidiness is that a panel becomes a durable thing to hang settings
        off. `endpoint_panel` keys on the subject, so a unit's name and the body it wears survive
        a re-flash — which matters precisely because re-flashing is what the owner does when
        something is wrong, and losing a child's chosen pet to a recovery step would be its own
        small betrayal.

        Older keys are revoked in the same transaction rather than left behind: `/flash` has said
        since it was written that the old key "should stop working at that moment", and until
        0211 nothing made it so.
        """
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT id, display_name, created_at FROM app.subjects"
                        " WHERE kind = 'device' AND display_name = :label AND device_role = :role"
                        # Oldest wins, so repeated flashes converge on ONE subject rather than
                        # ping-ponging between the several a pre-0212 world left behind.
                        " ORDER BY created_at ASC LIMIT 1"
                    ),
                    {"label": label, "role": device_role},
                )
            ).first()
            if row is None:
                return None
            sid = str(row.id)
            # Every live key for this name, not just the one on the subject being kept: the
            # older flashes left their own subjects behind and those keys still authenticate.
            await session.execute(
                text(
                    "UPDATE app.principals p SET revoked_at = now()"
                    " FROM app.subjects s"
                    " WHERE s.id = p.subject_id AND p.kind = 'device_key'"
                    "   AND p.revoked_at IS NULL"
                    "   AND s.display_name = :label AND s.device_role = :role"
                ),
                {"label": label, "role": device_role},
            )
            await session.execute(
                text(
                    "INSERT INTO app.principals (id, kind, subject_id, key_hash, label)"
                    " VALUES (gen_random_uuid(), 'device_key', :sid, :kh, :label)"
                ),
                {"sid": sid, "kh": key_hash, "label": label},
            )
        return DeviceInfo(
            id=sid,
            label=row.display_name,
            created_at=row.created_at,
            revoked=False,
            device_role=device_role,
        )

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool:
        """Owner-only label edit. Updates the subject's display_name (its active key
        principal's label follows, so a re-pair config carries the new name). False
        when the id isn't a device."""
        async with scoped_session(self._maker, ctx) as session:
            if not await self._is_device(session, device_id):
                return False
            await session.execute(
                text("UPDATE app.subjects SET display_name = :label WHERE id = :sid"),
                {"sid": device_id, "label": label},
            )
            await session.execute(
                text(
                    "UPDATE app.principals SET label = :label"
                    " WHERE subject_id = :sid AND kind = 'device_key'"
                ),
                {"sid": device_id, "label": label},
            )
        return True

    async def delete(self, ctx: SessionContext, device_id: str) -> bool:
        """Owner-only hard delete: drops the device subject, its fixes, its keys' login
        sessions, and everything
        that cascades on it — geofence state and pairing codes. The key
        principals (no ON DELETE CASCADE) are removed first, and any graph
        entity bound to the subject is unlinked so the FK clears. False when the id
        isn't a device."""
        async with scoped_session(self._maker, ctx) as session:
            if not await self._is_device(session, device_id):
                return False
            await session.execute(
                text("UPDATE app.entities SET subject_id = NULL WHERE subject_id = :sid"),
                {"sid": device_id},
            )
            # The fixes would cascade with the subject, but each one also names the key
            # that sent it (`location_fixes.principal_id`, no cascade), so the keys can't
            # go first while they stand: the owner's Delete failed on every tracker that
            # had ever sent a fix (2026-12-24).
            await session.execute(
                text("DELETE FROM app.location_fixes WHERE subject_id = :sid"),
                {"sid": device_id},
            )
            # A key that ever signed in through the PWA keeps its session row, which pins
            # the key the same way (migration 0378 lets the owner delete device-key ones).
            await session.execute(
                text(
                    "DELETE FROM app.device_sessions WHERE principal_id IN"
                    " (SELECT id FROM app.principals WHERE subject_id = :sid)"
                ),
                {"sid": device_id},
            )
            await session.execute(
                text("DELETE FROM app.principals WHERE subject_id = :sid"),
                {"sid": device_id},
            )
            await session.execute(
                text("DELETE FROM app.subjects WHERE id = :sid AND kind = 'device'"),
                {"sid": device_id},
            )
        return True

    async def linked_person(self, ctx: SessionContext, subject_id: str) -> LinkedPerson | None:
        """The graph entity bound to a device subject via `entities.subject_id`, or
        None when the device is unlinked. The binding is owner-set and deterministic
        (never LLM-chosen); this only reads it back, RLS-scoped to the caller."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT id::text AS eid, canonical_name FROM app.entities"
                        " WHERE subject_id = cast(:sid AS uuid) AND status != 'merged' LIMIT 1"
                    ),
                    {"sid": subject_id},
                )
            ).first()
        if row is None:
            return None
        return LinkedPerson(entity_id=row.eid, canonical_name=row.canonical_name)

    async def subject_for_person(self, ctx: SessionContext, entity_id: str) -> str | None:
        """The device subject id bound to a Person entity (the reverse of
        `linked_person`), or None when the entity has no device link. RLS-scoped."""
        async with scoped_session(self._maker, ctx) as session:
            row = (
                await session.execute(
                    text(
                        "SELECT subject_id::text AS sid FROM app.entities"
                        " WHERE id = cast(:eid AS uuid) AND subject_id IS NOT NULL"
                        "   AND status != 'merged'"
                    ),
                    {"eid": entity_id},
                )
            ).first()
        return row.sid if row is not None else None

    async def device_subjects_for_entity(
        self, ctx: SessionContext, entity_id: str
    ) -> builtins.list[str]:
        """Every device subject reachable from a named entity, covering BOTH the
        entity itself being a Device bound directly (its `subject_id` is a device
        subject) AND the entity being a Person who OPERATES devices (each operated
        Device entity's `subject_id`). The binding is owner-set/deterministic — the
        L1 reconciler sets `subject_id` only on Device entities carrying an
        `operatedBy`→Person fact — so a Person's own `subject_id` is a person subject,
        never a track; resolution must hop Person→operatedBy→Device→`subject_id`.
        Returns distinct device subject ids, RLS-scoped."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "SELECT DISTINCT sid FROM ("
                        "  SELECT e.subject_id::text AS sid"
                        "  FROM app.entities e JOIN app.subjects s ON s.id = e.subject_id"
                        "  WHERE e.id = cast(:eid AS uuid) AND e.status != 'merged'"
                        "    AND e.subject_id IS NOT NULL AND s.kind = 'device'"
                        "  UNION"
                        "  SELECT d.subject_id::text AS sid"
                        "  FROM app.facts f"
                        "  JOIN app.entities d ON d.id = f.entity_id"
                        "  JOIN app.subjects s ON s.id = d.subject_id"
                        "  WHERE f.object_entity_id = cast(:eid AS uuid)"
                        "    AND f.predicate = 'operatedBy' AND f.kind = 'relationship'"
                        "    AND f.status = 'active' AND f.assertion = 'asserted'"
                        "    AND d.subject_id IS NOT NULL AND d.status != 'merged'"
                        "    AND s.kind = 'device'"
                        ") u"
                    ),
                    {"eid": entity_id},
                )
            ).all()
        return [r.sid for r in rows]

    async def owner_device_subjects(self, ctx: SessionContext) -> builtins.list[str]:
        """The owner's own device subjects, resolved DETERMINISTICALLY via the "Me"
        hard-link (`subject_id IS NOT NULL AND lower(canonical_name)='me'`, the same
        anchor `analysis/entities.py::_find_me` uses) → the devices that "Me"
        operates → their `subject_id`s. Never a fuzzy/substring match on "Me".
        Returns distinct device subject ids, RLS-scoped.

        No `LIMIT` on the "me" anchor: production has a single "Me", so the
        `operatedBy` join + DISTINCT already yield that owner's devices. Pinning to
        one arbitrary anchor row would be a no-op there but non-deterministic wherever
        more than one "me" entity coexists (e.g. the module-scoped integration DB),
        so we resolve devices operated by ANY "me" entity instead."""
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(
                    text(
                        "WITH me AS ("
                        "  SELECT id FROM app.entities"
                        "  WHERE subject_id IS NOT NULL AND lower(canonical_name) = 'me'"
                        "    AND status != 'merged'"
                        ")"
                        " SELECT DISTINCT d.subject_id::text AS sid"
                        " FROM app.facts f"
                        " JOIN me ON f.object_entity_id = me.id"
                        " JOIN app.entities d ON d.id = f.entity_id"
                        " JOIN app.subjects s ON s.id = d.subject_id"
                        " WHERE f.predicate = 'operatedBy' AND f.kind = 'relationship'"
                        "   AND f.status = 'active' AND f.assertion = 'asserted'"
                        "   AND d.subject_id IS NOT NULL AND d.status != 'merged'"
                        "   AND s.kind = 'device'"
                        # The app's phones link a subject of their own, which may operate
                        # nothing in the graph (a box that never had an OwnTracks phone).
                        " UNION SELECT o.location_subject_id::text FROM app.owner_devices o"
                        # owner_devices admits a narrowed owner; this list is a full owner's.
                        " WHERE o.location_subject_id IS NOT NULL AND app.is_full_owner()"
                    )
                )
            ).all()
        return [r.sid for r in rows]

    @staticmethod
    async def _is_device(session: AsyncSession, device_id: str) -> bool:
        return (
            await session.execute(
                text("SELECT 1 FROM app.subjects WHERE id = :sid AND kind = 'device'"),
                {"sid": device_id},
            )
        ).first() is not None

    @staticmethod
    async def _revoke_keys(session: AsyncSession, device_id: str) -> None:
        await session.execute(
            text(
                "UPDATE app.principals SET revoked_at = now()"
                " WHERE subject_id = :sid AND kind = 'device_key' AND revoked_at IS NULL"
            ),
            {"sid": device_id},
        )


async def count_unroled_reporting_devices(
    maker: async_sessionmaker[AsyncSession], ctx: SessionContext
) -> int:
    """Live device keys with no `device_role` that have nonetheless reported endpoint status.

    Panel routes admit only a role'd subject (SECURITY_REVIEW_FIXES_PLAN S3.2), and migration
    0211 back-filled every flashed label, so this should be zero. One that is not is a panel
    that will now 401 — counted at startup so it shows in the debug logs instead of as a
    silent wall. Owner context: `endpoint_status` is owner-readable only."""
    async with scoped_session(maker, ctx) as session:
        count = (
            await session.execute(
                text(
                    """
                    SELECT count(*) FROM app.principals p
                    JOIN app.endpoint_status es ON es.principal_id = p.id
                    LEFT JOIN app.subjects s ON s.id = p.subject_id
                    WHERE p.kind = 'device_key' AND p.revoked_at IS NULL
                      AND s.device_role IS NULL
                    """
                )
            )
        ).scalar()
    return int(count or 0)
