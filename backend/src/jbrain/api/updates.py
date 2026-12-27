"""Ops → Updates: the box, the phone app and the watch app, each with a switch that puts it in the
one Update now or leaves it out (`jbrain.box_updates`), and the phone keyboard, which the phone
app installs and so goes with the phone's switch."""

import time
from datetime import UTC, datetime
from typing import Literal, cast

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from jbrain import box_updates
from jbrain.api.deps import PrincipalDep, SettingsDep, owner_only
from jbrain.api.engine import refuse_while_switching
from jbrain.db.session import SessionContext
from jbrain.owner_tunnel import app_release
from jbrain.settings_store import APPS_UPDATE_WANTED_KEY, SqlSettingsStore
from jbrain.storage import FsOwnerKeyFiles

router = APIRouter(prefix="/ops/updates", dependencies=[Depends(owner_only)])

Target = Literal["server", "phone", "watch"]


def _store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


def _ctx(principal: PrincipalDep) -> SessionContext:
    return SessionContext(principal_kind="owner", principal_id=principal.id)


class ServerOut(BaseModel):
    sha: str
    #: `git describe` of the running build, and when it was built.
    describe: str
    built: str
    #: Commits on `main` this box doesn't run yet; null when GitHub couldn't say.
    behind: int | None
    auto: bool


class AppOut(BaseModel):
    #: The build this box has signed and offers, or null before an update has made one.
    version: int | None
    #: The version the app last said it runs, with its update check; null before it has.
    running: int | None
    auto: bool


class UpdatesOut(BaseModel):
    server: ServerOut
    phone: AppOut
    watch: AppOut
    keyboard: AppOut
    #: An Update now in the last day: the apps switched on install what they find.
    wanted: bool


@router.get("")
async def updates(request: Request, settings: SettingsDep) -> UpdatesOut:
    store = _store(request)
    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    async with httpx.AsyncClient(timeout=5.0) as github:
        behind = await box_updates.behind(github, settings.git_sha, now=time.time())
    phone = app_release.current(files)
    watch = app_release.current(files, app_release.WATCH)
    keyboard = app_release.current(files, app_release.KEYBOARD)
    phone_auto = await box_updates.auto(store, "phone")
    stamp = await store.get(SessionContext(principal_kind="owner"), APPS_UPDATE_WANTED_KEY, None)
    return UpdatesOut(
        server=ServerOut(
            sha=settings.git_sha,
            describe=settings.git_describe,
            built=settings.build_time,
            behind=behind,
            auto=await box_updates.auto(store, "server"),
        ),
        phone=AppOut(
            version=phone.version if phone else None,
            running=await box_updates.seen_version(store, "phone"),
            auto=phone_auto,
        ),
        watch=AppOut(
            version=watch.version if watch else None,
            running=await box_updates.seen_version(store, "watch"),
            auto=await box_updates.auto(store, "watch"),
        ),
        keyboard=AppOut(
            version=keyboard.version if keyboard else None,
            running=await box_updates.seen_version(store, "keyboard"),
            auto=phone_auto,
        ),
        wanted=box_updates.wanted_now(stamp, datetime.now(UTC)),
    )


class AutoIn(BaseModel):
    target: Target
    on: bool


@router.put("/auto")
async def set_auto(request: Request, body: AutoIn, principal: PrincipalDep) -> AutoIn:
    await box_updates.set_auto(_store(request), _ctx(principal), body.target, body.on)
    return body


class NowOut(BaseModel):
    #: "started"; "running" when an update was already under way (it is joined, not refused);
    #: "current" when the box already runs the latest main, so nothing was started; "off" when
    #: its switch is off, so it was left out.
    server: Literal["started", "running", "current", "off"]


@router.post("/now", status_code=202)
async def update_now(request: Request, settings: SettingsDep, principal: PrincipalDep) -> NowOut:
    """The one Update, for what is switched on: the box's own update, and the apps wanted for a
    day. A switch off leaves its target out (owner 2026-12-24: "if it's off it's off"). A box
    already on the latest main, with no app build on the release it hasn't signed, is left alone
    (same day: "they shouldn't update if they are up to date"), asked of GitHub at the tap so a
    stale "Up to date" can't hide a change; when GitHub can't say, it updates. One already
    running is joined; any other refusal (an engine switch, a disk cleanup, another one-shot) is
    passed on with the supervisor's reason. The apps install only a build newer than theirs, so
    wanting them is never a needless install."""
    refuse_while_switching(request, "update")
    store = _store(request)
    if not await box_updates.auto(store, "server"):
        # Off is off (owner 2026-12-24); the apps that are on are still told to look.
        await box_updates.want_apps(store, _ctx(principal), datetime.now(UTC))
        return NowOut(server="off")
    files = FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)
    async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as github:
        behind = await box_updates.behind(github, settings.git_sha, now=time.time(), fresh=True)
        # The box's update is also what signs a new app build, so one waiting on the release
        # still needs it.
        builds_waiting = behind == 0 and any(
            [
                await box_updates.app_build_waiting(github, files, b)
                for b in (app_release.PHONE, app_release.WATCH, app_release.KEYBOARD)
            ]
        )
    if behind == 0 and not builds_waiting:
        await box_updates.want_apps(_store(request), _ctx(principal), datetime.now(UTC))
        return NowOut(server="current")
    supervisor = cast(httpx.AsyncClient, request.app.state.supervisor_client)
    headers = {"Authorization": f"Bearer {settings.supervisor_token}"}
    resp = await supervisor.post("/update", headers=headers)
    if resp.status_code == 409 and not await box_updates.already_updating(
        supervisor, resp, headers
    ):
        raise HTTPException(status_code=409, detail=box_updates.refusal(resp))
    if resp.status_code not in (202, 409):
        raise HTTPException(status_code=502, detail=f"supervisor: {resp.text[:300]}")
    # Only once the box's update is under way: a refused one must not push a held app's build.
    # The restart comes later in the update script, so this write is never cut off by it.
    await box_updates.want_apps(_store(request), _ctx(principal), datetime.now(UTC))
    return NowOut(server="running" if resp.status_code == 409 else "started")
