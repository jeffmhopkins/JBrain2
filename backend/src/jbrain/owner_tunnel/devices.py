"""The phones enrolled for the owner tunnel (docs/plans/OWNER_TUNNEL_PLAN.md §3.4).

A phone is known by `key_hash`, the hash of its client key that Caddy verified and sends as
`X-JBrain-Device` (`keys.public_key_sha256`). Revoking one also revokes every owner session
bound to it, so nothing it held keeps working. A phone starts pending and works only once the
owner confirms it (§3.5); migration 0253 lets nothing but an owner session do that.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from jbrain.db.session import SessionContext, scoped_session
from jbrain.models import DeviceSession, OwnerDevice

_LOGIN = SessionContext(auth_context="login")
# A phone's last-seen time is stamped at most this often, not on every asset request.
_TOUCH_EVERY = timedelta(minutes=1)
#: A phone nobody confirmed in this long never gets in; scan again. A phone that
#: waited longer is one the owner has likely forgotten showing a code to.
CONFIRM_WITHIN = timedelta(minutes=15)


@dataclass(frozen=True)
class OwnerDeviceInfo:
    id: str
    label: str
    key_hash: str
    enrolled_at: datetime
    last_seen_at: datetime | None
    last_ingress: str | None
    revoked_at: datetime | None
    confirmed_at: datetime | None = None

    @property
    def confirmed(self) -> bool:
        return self.confirmed_at is not None

    @property
    def lapsed(self) -> bool:
        """Enrolled but not confirmed in time."""
        return not self.confirmed and self.enrolled_at <= datetime.now(UTC) - CONFIRM_WITHIN


class AlreadyEnrolled(Exception):
    """A phone with this key is already on record, revoked or not: a revoked phone re-enrolls
    with a new key, so a revoke can never be undone by enrolling again."""


class OwnerDeviceRepo(Protocol):
    async def touch_active(self, key_hash: str, ingress: str) -> OwnerDeviceInfo | None:
        """The phone with this key if it is not revoked, stamping when it was last seen. A
        pending phone is returned too, so the caller can say why it is refused."""
        ...

    async def create(self, label: str, key_hash: str, public_key: bytes) -> OwnerDeviceInfo: ...

    async def list_all(self, ctx: SessionContext) -> list[OwnerDeviceInfo]: ...

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool: ...

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool:
        """Revoke a phone and every session bound to it. False if there was none to revoke."""
        ...

    async def confirm(self, ctx: SessionContext, device_id: str) -> bool:
        """Let a pending phone in. False if there was no unrevoked, pending phone to confirm,
        or it waited past `CONFIRM_WITHIN`."""
        ...


def _info(row: OwnerDevice) -> OwnerDeviceInfo:
    return OwnerDeviceInfo(
        id=str(row.id),
        label=row.label,
        key_hash=row.key_hash,
        enrolled_at=row.enrolled_at,
        last_seen_at=row.last_seen_at,
        last_ingress=row.last_ingress,
        revoked_at=row.revoked_at,
        confirmed_at=row.confirmed_at,
    )


def _uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


class SqlOwnerDeviceRepo:
    def __init__(self, maker: async_sessionmaker[AsyncSession]):
        self._maker = maker

    async def touch_active(self, key_hash: str, ingress: str) -> OwnerDeviceInfo | None:
        async with scoped_session(self._maker, _LOGIN) as session:
            row = (
                await session.execute(
                    select(OwnerDevice).where(
                        OwnerDevice.key_hash == key_hash, OwnerDevice.revoked_at.is_(None)
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                return None
            # Read before the stamp: the UPDATE expires the loaded row, and touching an
            # expired attribute afterwards would be a lazy load outside the async context.
            info = _info(row)
            await session.execute(
                update(OwnerDevice)
                .where(
                    OwnerDevice.id == row.id,
                    or_(
                        OwnerDevice.last_seen_at.is_(None),
                        OwnerDevice.last_seen_at < func.now() - _TOUCH_EVERY,
                        OwnerDevice.last_ingress.is_distinct_from(ingress),
                    ),
                )
                .values(last_seen_at=text("now()"), last_ingress=ingress)
            )
            return info

    async def create(self, label: str, key_hash: str, public_key: bytes) -> OwnerDeviceInfo:
        try:
            async with scoped_session(self._maker, _LOGIN) as session:
                row = OwnerDevice(label=label, key_hash=key_hash, public_key=public_key)
                session.add(row)
                await session.flush()
                await session.refresh(row)
                return _info(row)
        except IntegrityError as exc:
            if "owner_devices_key_hash_key" in str(exc.orig):
                raise AlreadyEnrolled(key_hash) from exc
            raise

    async def list_all(self, ctx: SessionContext) -> list[OwnerDeviceInfo]:
        async with scoped_session(self._maker, ctx) as session:
            rows = (
                await session.execute(select(OwnerDevice).order_by(OwnerDevice.enrolled_at))
            ).scalars()
            return [_info(r) for r in rows]

    async def rename(self, ctx: SessionContext, device_id: str, label: str) -> bool:
        did = _uuid(device_id)
        if did is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(OwnerDevice).where(OwnerDevice.id == did).values(label=label)
            )
            return bool(getattr(result, "rowcount", 0))

    async def revoke(self, ctx: SessionContext, device_id: str) -> bool:
        did = _uuid(device_id)
        if did is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(OwnerDevice)
                .where(OwnerDevice.id == did, OwnerDevice.revoked_at.is_(None))
                .values(revoked_at=text("now()"))
            )
            if not getattr(result, "rowcount", 0):
                return False
            await session.execute(
                update(DeviceSession)
                .where(DeviceSession.device_id == did, DeviceSession.revoked_at.is_(None))
                .values(revoked_at=text("now()"))
            )
            return True

    async def confirm(self, ctx: SessionContext, device_id: str) -> bool:
        did = _uuid(device_id)
        if did is None:
            return False
        async with scoped_session(self._maker, ctx) as session:
            result = await session.execute(
                update(OwnerDevice)
                .where(
                    OwnerDevice.id == did,
                    OwnerDevice.revoked_at.is_(None),
                    OwnerDevice.confirmed_at.is_(None),
                    OwnerDevice.enrolled_at > func.now() - CONFIRM_WITHIN,
                )
                .values(confirmed_at=text("now()"))
            )
            return bool(getattr(result, "rowcount", 0))
