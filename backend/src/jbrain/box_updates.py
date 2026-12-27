"""What updates by itself and what waits for the owner's Update now: the box, the phone app and the
watch app (docs/plans/ANDROID_APP_PLAN.md design change 8; owner 2026-12-24: "I just want things
to update when I say update ... things can be automatic at the same time").

Three switches, one button. Off is off (owner 2026-12-24: "if the toggle is on it's on auto and if
it's off it's off"): nothing updates a target whose switch is off, Update now included. Update now
does the targets that are on: it starts the box's own update, and marks the apps as wanted for a
day. While [ON_MEANS_BY_ITSELF], a switch on also lets that one go by itself: the box at five in the
morning when `main` has moved (after jmolt's night, so a restart never lands in it), the phone app
when it leaves the screen, the watch on its charger. The apps learn which through `held` on the
box's offer (`api/owner_devices.py`), which an app from before this reads too."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import structlog

from jbrain.db.session import SessionContext
from jbrain.owner_tunnel import app_release
from jbrain.settings_store import (
    APP_VERSION_SEEN_KEYS,
    APPS_UPDATE_WANTED_KEY,
    AUTO_UPDATE_PHONE_KEY,
    AUTO_UPDATE_SERVER_KEY,
    AUTO_UPDATE_SERVER_LAST_KEY,
    AUTO_UPDATE_WATCH_KEY,
    SqlSettingsStore,
)
from jbrain.storage import OwnerKeyFiles

log = structlog.get_logger(__name__)

_SYSTEM = SessionContext(principal_kind="owner")

#: How long an Update now keeps the apps wanted: a watch reaches its charger by then.
WANTED_FOR = timedelta(hours=24)

#: The owner-local hour the box may update itself, after jmolt's night (03:00, at most an hour).
SERVER_HOUR = 5

#: The box's own repository, which its update pulls (`deploy/update-inner.sh`).
# One commit a page: only the count is read, and a box far behind would otherwise fetch them all.
COMPARE = "https://api.github.com/repos/jeffmhopkins/JBrain2/compare/{sha}...main?per_page=1"
#: GitHub's answer is cached this long: the card is opened often, and GitHub limits anonymous asks.
BEHIND_TTL_S = 600.0
TICK_S = 600.0

#: Whether a switch on means "updates by itself" as well as "is in Update now". Off (owner
#: 2026-12-24, "Only when I tap Update now"): the apps install only for a day after an Update now,
#: and the box never updates unasked; the nightly tick stays for a True.
ON_MEANS_BY_ITSELF = False

TARGETS = ("server", "phone", "watch")
_KEYS = {
    "server": AUTO_UPDATE_SERVER_KEY,
    "phone": AUTO_UPDATE_PHONE_KEY,
    "watch": AUTO_UPDATE_WATCH_KEY,
}


async def auto(store: SqlSettingsStore, target: str) -> bool:
    """Whether [target]'s switch is on: in Update now. All three default on, since a switch only
    picks what the owner's own tap does."""
    value = await store.get(_SYSTEM, _KEYS[target], None)
    return value if isinstance(value, bool) else True


async def set_auto(store: SqlSettingsStore, ctx: SessionContext, target: str, on: bool) -> None:
    await store.upsert(ctx, _KEYS[target], on)


def wanted_now(stamp: object, now: datetime) -> bool:
    """Whether an Update now is recent enough that the apps install whatever they find."""
    if not isinstance(stamp, str):
        return False
    try:
        at = datetime.fromisoformat(stamp)
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return timedelta(0) <= now - at < WANTED_FOR


async def held(store: SqlSettingsStore, target: str, now: datetime | None = None) -> bool:
    """What the app's offer says: held while its switch is off, whatever else was said; on, it goes
    by itself, or (with [ON_MEANS_BY_ITSELF] off) for a day after an Update now."""
    if not await auto(store, target):
        return True
    if ON_MEANS_BY_ITSELF:
        return False
    stamp = await store.get(_SYSTEM, APPS_UPDATE_WANTED_KEY, None)
    return not wanted_now(stamp, now or datetime.now(UTC))


async def want_apps(store: SqlSettingsStore, ctx: SessionContext, now: datetime) -> None:
    await store.upsert(ctx, APPS_UPDATE_WANTED_KEY, now.isoformat())


async def saw_version(store: SqlSettingsStore, target: str, version: int, now: datetime) -> None:
    """An app's update check said what it runs: kept for the card, written only when it changes."""
    if await seen_version(store, target) == version:
        return
    await store.upsert(
        _SYSTEM, APP_VERSION_SEEN_KEYS[target], {"version": version, "at": now.isoformat()}
    )


async def forget_version(store: SqlSettingsStore, target: str) -> None:
    """The app said none is installed: a kept version would read as an update waiting forever."""
    if await seen_version(store, target) is not None:
        await store.upsert(_SYSTEM, APP_VERSION_SEEN_KEYS[target], None)


async def seen_version(store: SqlSettingsStore, target: str) -> int | None:
    last = await store.get(_SYSTEM, APP_VERSION_SEEN_KEYS[target], None)
    if not isinstance(last, dict):
        return None
    version = cast(dict[str, Any], last).get("version")
    return version if isinstance(version, int) else None


@dataclass
class _Behind:
    sha: str
    count: int | None
    at: float


_behind: _Behind | None = None


def behind_from(answer: object) -> int | None:
    """GitHub's compare answer: how many commits `main` has that the box does not."""
    if not isinstance(answer, dict):
        return None
    count = cast(dict[str, Any], answer).get("ahead_by")
    return count if isinstance(count, int) and count >= 0 else None


async def behind(
    client: httpx.AsyncClient, sha: str, *, now: float, fresh: bool = False
) -> int | None:
    """Commits on `main` the box does not run yet; None when it can't tell (an unknown sha, GitHub
    out of reach or limiting). Cached for [BEHIND_TTL_S]; `fresh` asks again, for a tap that
    must not trust a count from minutes ago."""
    global _behind
    if not sha or sha == "unknown":
        return None
    if not fresh and _behind is not None and _behind.sha == sha and now - _behind.at < BEHIND_TTL_S:
        return _behind.count
    count: int | None = None
    try:
        resp = await client.get(
            COMPARE.format(sha=sha), headers={"Accept": "application/vnd.github+json"}
        )
        if resp.status_code == 200:
            count = behind_from(resp.json())
    except (httpx.HTTPError, ValueError):
        count = None
    _behind = _Behind(sha, count, now)
    return count


async def app_build_waiting(
    client: httpx.AsyncClient, files: OwnerKeyFiles, build: app_release.Build
) -> bool:
    """Whether `android-latest` has a build of this app the box hasn't signed. Only the box's update
    signs one, so a build CI published after the last update waits on the next even when `main`
    hasn't moved since. True when GitHub can't say, so a doubt updates; False when it has none."""
    try:
        resp = await client.get(f"{app_release.RELEASE}/{build.unsigned}.json")
        if resp.status_code == 404:
            return False
        if resp.status_code != 200:
            return True
        sha256 = cast(dict[str, Any], resp.json())["sha256"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return True
    # What `sync` checks: a description whose file was cut short is signed again.
    have = await asyncio.to_thread(app_release.signed_apk, files, build)
    return have is None or have[0].unsigned != sha256


def due(local: datetime, last: object, behind_by: int | None) -> bool:
    """The box's own nightly update: in its hour, not yet tried today, and `main` has moved."""
    if local.hour != SERVER_HOUR or not behind_by:
        return False
    return last != local.date().isoformat()


def local_now(tz: str | None, now: datetime) -> datetime:
    try:
        return now.astimezone(ZoneInfo(tz or "UTC"))
    except (ZoneInfoNotFoundError, ValueError):
        return now.astimezone(UTC)


async def server_tick(
    store: SqlSettingsStore,
    github: httpx.AsyncClient,
    supervisor: httpx.AsyncClient,
    *,
    sha: str,
    token: str,
    now: datetime,
) -> bool:
    """One look; True when it started an update."""
    if not ON_MEANS_BY_ITSELF or not await auto(store, "server"):
        return False
    local = local_now(await store.owner_timezone(_SYSTEM), now)
    if local.hour != SERVER_HOUR:
        return False
    behind_by = await behind(github, sha, now=now.timestamp())
    if not due(local, await store.get(_SYSTEM, AUTO_UPDATE_SERVER_LAST_KEY, None), behind_by):
        return False
    today: date = local.date()
    # Before the ask: an update restarts this process, which must not ask again on waking.
    await store.upsert(_SYSTEM, AUTO_UPDATE_SERVER_LAST_KEY, today.isoformat())
    headers = {"Authorization": f"Bearer {token}"}
    resp = await supervisor.post("/update", headers=headers)
    log.info("box_updates.server_auto", status=resp.status_code, behind=behind_by)
    if resp.status_code == 409 and not await already_updating(supervisor, resp, headers):
        # Refused for now (an engine switch, a disk cleanup): the hour's next tick tries again.
        await store.upsert(_SYSTEM, AUTO_UPDATE_SERVER_LAST_KEY, None)
    return resp.status_code == 202


def refusal(resp: httpx.Response) -> str:
    """The supervisor's reason for a 409, whatever shape its body has."""
    try:
        detail = cast(dict[str, Any], resp.json()).get("detail")
    except (ValueError, AttributeError):
        return "the box is busy"
    return detail if isinstance(detail, str) and detail else "the box is busy"


async def already_updating(
    supervisor: httpx.AsyncClient, resp: httpx.Response, headers: dict[str, str]
) -> bool:
    """Whether a 409 means the box's update is under way. The supervisor says "update already
    running" for any of its one-shots (a rebuild, an export, a model download), so the updater's
    own status settles it."""
    if refusal(resp) != "update already running":
        return False
    try:
        status = await supervisor.get("/update/status", params={"tail": 1}, headers=headers)
        return status.status_code == 200 and status.json().get("state") == "running"
    except (httpx.HTTPError, ValueError, AttributeError):
        return False


async def run_loop(
    store: SqlSettingsStore,
    supervisor: Callable[[], httpx.AsyncClient | None],
    *,
    sha: str,
    token: str,
    interval: float = TICK_S,
) -> None:
    async with httpx.AsyncClient(timeout=10.0) as github:
        while True:
            try:
                # Looked up each time: startup makes the client later, and only with a supervisor.
                client = supervisor()
                if client is not None:
                    await server_tick(
                        store, github, client, sha=sha, token=token, now=datetime.now(UTC)
                    )
            except Exception as exc:  # noqa: BLE001 — a tick must not kill the loop
                log.warning("box_updates.tick_error", error=repr(exc))
            await asyncio.sleep(interval)
