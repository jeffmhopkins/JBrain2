"""The owner's cameras as stored in owner-only app.settings (`settings_store.CAMERAS_KEY`).

One secret row holds the whole list, so adding a camera needs no migration and the debug
SQL console never reads a password (`SECRET_SETTING_KEYS`). Each camera carries a stable
`id` so the Settings page can rename one, or re-save it without retyping its password.

A host is a private-LAN IP literal and nothing else (`jstream.link.lan_address`): a
hostname would be resolved at call time, so a DNS answer could point the api's camera
calls at a service inside the box or out on the internet. The parse re-checks it, so a row
written by anything other than the API still cannot aim a camera call elsewhere.
"""

from __future__ import annotations

import secrets
from dataclasses import asdict, dataclass
from typing import Any, Protocol, cast

from jbrain.db.session import SessionContext
from jbrain.lan import lan_address
from jbrain.settings_store import CAMERAS_KEY

MAX_CAMERAS = 16
MAX_NAME_CHARS = 40
MAX_USER_CHARS = 64
MAX_PASSWORD_CHARS = 128


class CameraStore(Protocol):
    """The two settings-store calls the camera list needs (the SQL store, or a test fake)."""

    async def get(self, ctx: SessionContext, key: str, default: Any = None) -> Any: ...

    async def upsert(self, ctx: SessionContext, key: str, value: Any) -> None: ...


@dataclass(frozen=True)
class CameraConfig:
    id: str
    name: str
    host: str
    user: str
    password: str


def new_id() -> str:
    return secrets.token_hex(6)


def clean_name(raw: str) -> str:
    printable = "".join(c for c in raw if c.isprintable())
    return " ".join(printable.split())[:MAX_NAME_CHARS]


def valid_host(host: str) -> bool:
    return lan_address(host.strip())


def _entry(raw: object) -> CameraConfig | None:
    if not isinstance(raw, dict):
        return None
    values = [raw.get(k) for k in ("id", "name", "host", "user", "password")]
    if not all(isinstance(v, str) for v in values):
        return None
    cam_id, name, host, user, password = cast(list[str], values)
    name = clean_name(name)
    if not (cam_id and name and user and valid_host(host)):
        return None
    return CameraConfig(id=cam_id, name=name, host=host.strip(), user=user, password=password)


def parse_cameras(raw: object) -> list[CameraConfig]:
    """The stored list, junk dropped: a bad row is skipped rather than failing every look."""
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    out: list[CameraConfig] = []
    for item in raw[:MAX_CAMERAS]:
        camera = _entry(item)
        if camera is None or camera.name.casefold() in seen:
            continue
        seen.add(camera.name.casefold())
        out.append(camera)
    return out


async def load_cameras(store: CameraStore, ctx: SessionContext) -> list[CameraConfig]:
    return parse_cameras(await store.get(ctx, CAMERAS_KEY, []))


async def save_cameras(
    store: CameraStore, ctx: SessionContext, cameras: list[CameraConfig]
) -> None:
    await store.upsert(ctx, CAMERAS_KEY, [asdict(c) for c in cameras])


def find_camera(cameras: list[CameraConfig], want: str) -> CameraConfig | None:
    """The camera the model named, by name without case; a blank name is the only camera
    when there is exactly one."""
    want = " ".join(want.split()).casefold()
    if not want:
        return cameras[0] if len(cameras) == 1 else None
    for camera in cameras:
        if camera.name.casefold() == want:
            return camera
    return None
