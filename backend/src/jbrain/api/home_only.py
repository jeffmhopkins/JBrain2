"""`client_ip.from_home` with the owner's home subnet setting applied, for the routes that
must never run from the internet even with the owner's session (a backup import, the
enrollment subnet), and the owner-key login, which is home-only too (OWNER_TUNNEL_PLAN.md
wave F)."""

from __future__ import annotations

from typing import cast

from starlette.requests import HTTPConnection

from jbrain.api import client_ip
from jbrain.db.session import SessionContext
from jbrain.settings_store import OWNER_ENROLL_SUBNET_KEY, SqlSettingsStore

# The setting is read before any principal exists (login) and needs the owner's RLS identity;
# nothing else is read under it.
_SYSTEM_OWNER = SessionContext(principal_kind="owner")


async def home_subnet(conn: HTTPConnection) -> str:
    """The owner's home subnet (a CIDR), or "" for any private address."""
    store = cast(SqlSettingsStore, conn.app.state.settings_store)
    value = await store.get(_SYSTEM_OWNER, OWNER_ENROLL_SUBNET_KEY, "")
    return value if isinstance(value, str) else ""


async def from_home(conn: HTTPConnection) -> bool:
    return client_ip.from_home(conn, await home_subnet(conn))


async def owner_key_allowed(conn: HTTPConnection) -> bool:
    """Whether the owner key may be typed in over this connection. Through Caddy, only from
    home. A peer that is not Caddy is on the box's own container networks, which the internet
    cannot reach, unless it is the tunnel's connector aimed at the api (`from_internet`)."""
    if client_ip.from_internet(conn):
        return False
    if not client_ip.through_caddy(conn):
        return True
    return await from_home(conn)
