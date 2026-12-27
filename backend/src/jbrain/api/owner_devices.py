"""The owner tunnel's phones: enrolling one by QR (§3.5), shown from Settings, the owner
confirming it by its words, the bound session a confirmed phone mints, and the owner's list
of phones with rename and revoke (docs/plans/OWNER_TUNNEL_PLAN.md §3.4)."""

import asyncio
import contextlib
import hmac
import io
import ipaddress
import uuid
from datetime import UTC, datetime
from typing import Annotated, cast

import segno
import structlog
from cryptography import x509
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from jbrain import box_updates, device_tuning, phone_models, public_base
from jbrain.api import client_ip, growbot_flash
from jbrain.api import endpoint as endpoint_api
from jbrain.api.deps import AuthRepoDep, OwnerDep, SettingsDep
from jbrain.api.internal_auth import require_wall_enroll
from jbrain.api.session_cookie import set_session_cookie
from jbrain.api.ws_reauth import kick
from jbrain.auth import service
from jbrain.auth.service import BOUND_SESSION_IDLE, PrincipalInfo
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.locations.ratelimit import TokenBucket
from jbrain.owner_tunnel import app_release, enrollment, keys
from jbrain.owner_tunnel.devices import AlreadyEnrolled, OwnerDeviceInfo, OwnerDeviceRepo
from jbrain.owner_tunnel.enrollment import EnrollmentWindow
from jbrain.owner_tunnel.guard import STATE_KEY, kick_device
from jbrain.owner_tunnel.pairing_tv import PairingTv, TvRefused
from jbrain.settings_store import OWNER_ENROLL_SUBNET_KEY, SqlSettingsStore
from jbrain.storage import BlobStore, FsOwnerKeyFiles

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/owner-devices")
# The wall's view of the enrollment window, for the QR on the box's own screen.
internal_router = APIRouter(prefix="/owner-enroll", dependencies=[Depends(require_wall_enroll)])

LABEL_MAX_BYTES = 80
# The enrollment route runs before any principal exists; reading the owner's subnet setting
# needs the owner's RLS identity, and nothing else is read under it.
_SYSTEM_OWNER = SessionContext(principal_kind="owner")


def get_owner_device_repo(request: Request) -> OwnerDeviceRepo:
    return cast(OwnerDeviceRepo, request.app.state.owner_device_repo)


OwnerDeviceRepoDep = Annotated[OwnerDeviceRepo, Depends(get_owner_device_repo)]


def get_enrollment_window(request: Request) -> EnrollmentWindow:
    return cast(EnrollmentWindow, request.app.state.owner_enrollment)


EnrollmentWindowDep = Annotated[EnrollmentWindow, Depends(get_enrollment_window)]


def _pairing_tv(request: Request) -> PairingTv:
    return cast(PairingTv, request.app.state.pairing_tv)


def _store(request: Request) -> SqlSettingsStore:
    return cast(SqlSettingsStore, request.app.state.settings_store)


def _key_files(settings: Settings) -> FsOwnerKeyFiles:
    return FsOwnerKeyFiles(settings.owner_keys_dir, settings.owner_site_dir)


def _label(raw: str) -> str:
    label = raw.strip()
    if not label:
        raise HTTPException(status_code=422, detail="label is blank")
    # The column's limit is in bytes, so a label of wide characters can pass the field's.
    if len(label.encode()) > LABEL_MAX_BYTES:
        raise HTTPException(status_code=422, detail="label is too long")
    return label


def _ctx(owner: PrincipalInfo) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


class DeviceOut(BaseModel):
    id: str
    label: str
    enrolled_at: datetime
    last_seen_at: datetime | None
    last_ingress: str | None
    revoked: bool
    confirmed: bool
    # The box's own clock, so the watch walk's hello compares it with `last_seen_at`: a
    # pending device's requests stamp that too, so only one after this is the device let in.
    confirmed_at: datetime | None
    # Waited past CONFIRM_WITHIN: it can no longer be let in, only scanned again.
    lapsed: bool
    # The key as words, to compare with the phone's own before confirming it.
    words: list[str]

    @classmethod
    def of(cls, d: OwnerDeviceInfo) -> "DeviceOut":
        return cls(
            id=d.id,
            label=d.label,
            enrolled_at=d.enrolled_at,
            last_seen_at=d.last_seen_at,
            last_ingress=d.last_ingress,
            revoked=d.revoked_at is not None,
            confirmed=d.confirmed,
            confirmed_at=d.confirmed_at,
            lapsed=d.lapsed,
            words=list(enrollment.fingerprint(d.key_hash, d.id)),
        )


class RenameIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)


def _phone(request: Request) -> OwnerDeviceInfo | None:
    """The confirmed phone this request came from, which only the owner site's guard sets."""
    device = cast(OwnerDeviceInfo | None, request.scope.get("state", {}).get(STATE_KEY))
    # The guard refuses a pending phone first; this holds if that ever moves.
    return device if device is not None and device.confirmed else None


@router.post("/session", status_code=204)
async def mint_session(
    request: Request, response: Response, repo: AuthRepoDep, settings: SettingsDep
) -> None:
    """The app's sign-in: an owner session bound to the phone this request came from.
    Only reachable through the owner site, where the guard has already matched the phone's
    verified key to an enrolled, unrevoked device."""
    device = _phone(request)
    if device is None:
        raise HTTPException(status_code=403, detail="only from an enrolled phone")
    # The page (the WebView, which always names itself) and the app's background line (its own
    # HTTP, which sends no User-Agent) each keep a session of their own: one would end the other.
    use = "" if request.headers.get("user-agent") else " · background"
    token = await service.mint_device_owner_session(
        repo, device.id, f"phone: {device.label}{use}"[:120]
    )
    if token is None:
        raise HTTPException(status_code=409, detail="no owner")
    set_session_cookie(
        response,
        settings,
        token,
        samesite="lax",
        max_age=int(BOUND_SESSION_IDLE.total_seconds()),
    )


@router.get("")
async def list_devices(owner: OwnerDep, devices: OwnerDeviceRepoDep) -> list[DeviceOut]:
    return [DeviceOut.of(d) for d in await devices.list_all(_ctx(owner))]


class AppOut(BaseModel):
    version: int
    size: int
    # The owner's hold: the apps then leave this build for a tap rather than install it themselves.
    held: bool = False


@router.get("/app")
async def app_offered(
    request: Request, _owner: OwnerDep, settings: SettingsDep, have: int | None = None
) -> AppOut | None:
    """The Android app this box has signed, or null before an update has made one. Asked by the
    page and by the app itself, which installs a newer one by itself unless it is held: its switch
    in Ops → Updates off, and no Update now in the last day (`box_updates.held`)."""
    # `have`: the version asking, which an app since 2026-12-24 sends with its update check.
    if have is not None and have > 0:
        await box_updates.saw_version(_store(request), "phone", have, datetime.now(UTC))
    release = app_release.current(_key_files(settings))
    if release is None:
        return None
    held = await box_updates.held(_store(request), "phone")
    return AppOut(version=release.version, size=release.size, held=held)


class TuningOut(BaseModel):
    values: dict[str, int | float | list[str]]


@router.get("/tuning/phone")
async def phone_tuning(_owner: OwnerDep) -> TuningOut:
    """What the phone app is tuned by (`jbrain.device_tuning`), asked on its background line."""
    return TuningOut(values=dict(device_tuning.PHONE))


@router.get("/tuning/watch")
async def watch_tuning(request: Request) -> TuningOut:
    """What the watch app is tuned by, asked over the owner site as its update check is."""
    _device_only(request)
    return TuningOut(values=dict(device_tuning.WATCH))


class HomeAddressOut(BaseModel):
    address: str | None
    # The box's public address, where the app finds the tunnel when it is away from home.
    public_url: str | None


@router.get("/home-address")
async def home_address(request: Request, _owner: OwnerDep, settings: SettingsDep) -> HomeAddressOut:
    """The box's own IPv4 address on the home network, for the app to dial. Reached by name a
    phone may come over IPv6, which docker relays under its gateway's address, and then nothing
    here can tell that it is home (`client_ip.from_home`)."""
    # Not waited for long: the app gives this whole answer a second and a half, and a stuck
    # DNS service must not cost it the public address too.
    address = None
    with contextlib.suppress(TimeoutError):
        address = await asyncio.wait_for(growbot_flash._adguard_host(request, settings), 1.0)
    return HomeAddressOut(
        address=address,
        public_url=await _public_url(request, settings) or None,
    )


@router.get("/app/jbrain.apk")
async def app_download(_owner: OwnerDep, settings: SettingsDep) -> Response:
    found = await asyncio.to_thread(app_release.signed_apk, _key_files(settings))
    if found is None:
        raise HTTPException(404, "this box has no app to hand out yet")
    return Response(
        found[1],
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": 'attachment; filename="jbrain.apk"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/app/watch")
async def watch_app_offered(
    request: Request, settings: SettingsDep, have: int | None = None
) -> AppOut | None:
    """The watch app this box has signed, or null before an update has made one: asked by the watch,
    for its own updates, and by the phone app, to install it over wireless debugging
    (docs/plans/WATCH_APP_PLAN.md W3). Only an enrolled, confirmed device may ask, never a session:
    nothing but the two apps has a use for it."""
    _device_only(request)
    # Only the watch's own check sends `have`; the phone asking for it to install sends none.
    if have is not None and have > 0:
        await box_updates.saw_version(_store(request), "watch", have, datetime.now(UTC))
    release = app_release.current(_key_files(settings), app_release.WATCH)
    if release is None:
        return None
    held = await box_updates.held(_store(request), "watch")
    return AppOut(version=release.version, size=release.size, held=held)


@router.get("/app/jbrain-watch.apk")
async def watch_app_download(request: Request, settings: SettingsDep) -> Response:
    _device_only(request)
    found = await asyncio.to_thread(app_release.signed_apk, _key_files(settings), app_release.WATCH)
    if found is None:
        raise HTTPException(404, "this box has no watch app to hand out yet")
    return Response(
        found[1],
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": 'attachment; filename="jbrain-watch.apk"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/app/keyboard")
async def keyboard_app_offered(
    request: Request, settings: SettingsDep, have: int | None = None
) -> AppOut | None:
    """The phone keyboard this box has signed (android/keyboard), or null before an update has made
    one: asked by the phone app, which installs and updates it. Only an enrolled device may ask.
    The phone app's own switch holds it too: the keyboard updates as part of the phone's app."""
    _device_only(request)
    # `have`: the keyboard installed on the phone asking, for its row in Ops → Updates; 0 for none.
    if have is not None and have > 0:
        await box_updates.saw_version(_store(request), "keyboard", have, datetime.now(UTC))
    elif have == 0:
        await box_updates.forget_version(_store(request), "keyboard")
    release = app_release.current(_key_files(settings), app_release.KEYBOARD)
    if release is None:
        return None
    held = await box_updates.held(_store(request), "phone")
    return AppOut(version=release.version, size=release.size, held=held)


@router.get("/app/jbrain-keyboard.apk")
async def keyboard_app_download(request: Request, settings: SettingsDep) -> Response:
    _device_only(request)
    found = await asyncio.to_thread(
        app_release.signed_apk, _key_files(settings), app_release.KEYBOARD
    )
    if found is None:
        raise HTTPException(404, "this box has no keyboard to hand out yet")
    return Response(
        found[1],
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": 'attachment; filename="jbrain-keyboard.apk"',
            "Cache-Control": "no-store",
        },
    )


class ModelFileOut(BaseModel):
    name: str
    size: int
    sha256: str


class PhoneModelOut(BaseModel):
    size: int
    files: list[ModelFileOut]
    # Every file is on the box and checked: the phone can take it.
    ready: bool
    fetching: bool
    # Why the last fetch ended without it, by kind only ("Mismatch", "OSError", "HTTPError").
    failed: str | None


def _phone_model(name: str) -> phone_models.Bundle:
    bundle = phone_models.BUNDLES.get(name)
    if bundle is None:
        raise HTTPException(404, "no such model")
    return bundle


def _model_blobs(request: Request) -> BlobStore:
    return cast(BlobStore, request.app.state.blob_store.namespace("phone-models"))


def _fetches(request: Request) -> phone_models.Fetches:
    state = request.app.state
    if not hasattr(state, "phone_model_fetches"):
        state.phone_model_fetches = phone_models.Fetches()
    return cast(phone_models.Fetches, state.phone_model_fetches)


async def _model_out(request: Request, bundle: phone_models.Bundle) -> PhoneModelOut:
    fetches = _fetches(request)
    return PhoneModelOut(
        size=bundle.size,
        files=[ModelFileOut(name=f.name, size=f.size, sha256=f.sha256) for f in bundle.files],
        ready=not await phone_models.missing(_model_blobs(request), bundle),
        fetching=fetches.busy(bundle),
        failed=fetches.failed.get(bundle.id),
    )


@router.get("/models/{name}")
async def phone_model(name: str, request: Request) -> PhoneModelOut:
    """A speech model the phone runs itself (`jbrain.phone_models`): whether the box holds it."""
    _device_only(request)
    return await _model_out(request, _phone_model(name))


@router.post("/models/{name}/fetch")
async def phone_model_fetch(name: str, request: Request) -> PhoneModelOut:
    """The box fetches the model once from its pinned source, so the phone never reaches past
    the box for it; asked again while it runs, it is the same fetch."""
    _device_only(request)
    bundle = _phone_model(name)
    blobs = _model_blobs(request)
    if await phone_models.missing(blobs, bundle):
        _fetches(request).start(blobs, bundle)
    return await _model_out(request, bundle)


@router.get("/models/{name}/{file}")
async def phone_model_file(name: str, file: str, request: Request) -> FileResponse:
    _device_only(request)
    wanted = _phone_model(name).file(file)
    blobs = _model_blobs(request)
    if wanted is None or not await blobs.exists(wanted.sha256):
        raise HTTPException(404, "the box doesn't hold that file yet")
    return FileResponse(
        blobs.path_for(wanted.sha256),
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


def _device_only(request: Request) -> None:
    if _phone(request) is None:
        raise HTTPException(status_code=403, detail="only from an enrolled device")


@router.patch("/{device_id}", status_code=204)
async def rename_device(
    device_id: str, body: RenameIn, owner: OwnerDep, devices: OwnerDeviceRepoDep
) -> None:
    if not await devices.rename(_ctx(owner), device_id, _label(body.label)):
        raise HTTPException(status_code=404, detail="no such device")


def _canonical(device_id: str) -> str:
    """The id as the guard keys its watchers: Postgres matched an uppercase or braced UUID in
    the path, but the kick must name the row's own spelling or it reaches no one."""
    try:
        return str(uuid.UUID(device_id))
    except ValueError:
        return device_id


@router.post("/{device_id}/revoke", status_code=204)
async def revoke_device(
    device_id: str,
    request: Request,
    owner: OwnerDep,
    devices: OwnerDeviceRepoDep,
    window: EnrollmentWindowDep,
) -> None:
    if not await devices.revoke(_ctx(owner), device_id):
        raise HTTPException(status_code=404, detail="no such device")
    window.settle(_canonical(device_id))
    # Everything the phone has open ends now rather than at the next tick: its owner-site
    # requests and streams (kick_device), and sockets holding its sessions (kick).
    kick_device(request.app, _canonical(device_id))
    kick(request.app, owner.id)


@router.post("/{device_id}/confirm", status_code=204)
async def confirm_device(
    device_id: str,
    owner: OwnerDep,
    devices: OwnerDeviceRepoDep,
    window: EnrollmentWindowDep,
) -> None:
    """The owner's word that a new phone is theirs, after its words matched: the code can be
    read off a screen, so a phone that scanned it has not yet shown the owner was there.

    The owner's session is enough, from anywhere (owner, 2026-12-22): the owner key is shown once
    and not kept, so asking for it here locked the owner out of the first phone. What keeps a
    phone away from home out is `_from_home_network`, when it enrolled."""
    if not await devices.confirm(_ctx(owner), device_id):
        raise HTTPException(status_code=404, detail="no phone waiting")
    window.settle(_canonical(device_id))


# --- enrollment (§3.5) -------------------------------------------------------------------


class ShowIn(BaseModel):
    # A TV from `GET /cast/tvs`; none shows the code in the PWA itself.
    tv_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class ShowOut(BaseModel):
    expires_at: datetime
    # Only when no TV was picked.
    qr_svg: str | None = None
    # What the QR holds, beside its picture: a watch has no camera, so the phone app hands
    # these to it over wireless debugging (WATCH_APP_PLAN.md "Installing it"). The same
    # one-time code as the picture, behind the same guards; nothing more.
    qr_text: str | None = None


@router.post("/enroll/show")
async def show_code(
    body: ShowIn,
    request: Request,
    response: Response,
    _owner: OwnerDep,
    window: EnrollmentWindowDep,
    settings: SettingsDep,
) -> ShowOut:
    """Open the window and show its code on a TV, or hand it back for the PWA to draw (owner,
    2026-12-22). Any owner session may, from any site, and may also confirm: so a code handed
    back is good only from an address that is certainly home (`_from_home_network`). Never over
    a phone just added, whose words would be lost before the owner compares them."""
    if window.in_use():
        raise HTTPException(
            status_code=409, detail="A phone was just added. Confirm it or turn it away first."
        )
    expires_at = window.arm()
    code = window.snapshot().code
    assert code is not None  # armed above, with no await since
    tv = _pairing_tv(request)
    payload, problem = await _qr(request, settings, code)
    if payload is None:
        window.withdraw(code)
        raise HTTPException(status_code=503, detail=f"No code to show: {problem}.")
    if body.tv_id is None:
        tv.take_down_soon()
        window.hand_out(code)
        response.headers["Cache-Control"] = "no-store"
        return ShowOut(expires_at=expires_at, qr_svg=_qr_svg(payload), qr_text=payload)
    try:
        await tv.show(
            body.tv_id,
            payload,
            int(enrollment.WINDOW.total_seconds()),
            live=lambda: window.snapshot().code == code,
        )
    except TvRefused as exc:
        window.withdraw(code)
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return ShowOut(expires_at=expires_at)


class ShowingOut(BaseModel):
    # None when no code is up.
    expires_at: datetime | None = None
    tv_id: str | None = None


@router.get("/enroll/show")
async def code_showing(
    request: Request, _owner: OwnerDep, window: EnrollmentWindowDep
) -> ShowingOut:
    """Whether a code is up, so the page still offers Stop after being left. Never the code.
    One just scanned counts until its phone is on the list, for the page to find it there."""
    snap = window.snapshot()
    if snap.state != "armed":
        return ShowingOut()
    return ShowingOut(expires_at=snap.expires_at, tv_id=_pairing_tv(request).tv_id)


@router.post("/enroll/stop", status_code=204)
async def stop_showing(request: Request, _owner: OwnerDep, window: EnrollmentWindowDep) -> None:
    """Take the code down and end it. A phone just added keeps its window: its words are what
    the owner is about to compare."""
    if not window.in_use():
        window.close()
    _pairing_tv(request).take_down_soon()


async def _home_subnet(request: Request) -> str:
    value = await _store(request).get(_SYSTEM_OWNER, OWNER_ENROLL_SUBNET_KEY, "")
    return value if isinstance(value, str) else ""


async def _from_home_network(request: Request, code_handed_out: bool) -> bool:
    """`client_ip.from_home`, but for docker's gateway, which hides where a connection began. It
    is refused only when the code went to a browser: then a stolen session alone, away from home,
    would hold the code and the word that lets the phone in, with this the one thing left. A code
    on a TV has to be read off it, in the house or by a camera there. Refusing the gateway
    outright could leave the owner unable to pair at all, so that waits only for the log to show
    what this box sees for a phone at home."""
    subnet = await _home_subnet(request)
    home = client_ip.from_home(request, subnet)
    address = client_ip.client_ip(request)
    log.info("owner_enroll.from", address=address, home=home)
    if client_ip.ingress(request) != "lan" or client_ip.via_tunnel(request):
        return False
    if home or code_handed_out or "cf-connecting-ip" in request.headers:
        return home
    try:
        seen = ipaddress.ip_address(address or "")
        return seen.is_private and (not subnet or seen in ipaddress.ip_network(subnet))
    except ValueError:
        return False


class EnrollIn(BaseModel):
    csr: str = Field(max_length=8192)
    label: str = Field(min_length=1, max_length=LABEL_MAX_BYTES)
    # base64url of enrollment.app_mac(code, csr): HMAC-SHA256 under the direction label
    mac: str = Field(max_length=64)


class EnrollOut(BaseModel):
    device_id: str
    cert: str
    owner_ca: str
    enroll_ca: str
    words: list[str]
    mac: str
    # base64url of the owner CA's signature over `enrollment.box_statement`
    sig: str


@router.post("/enroll")
async def enroll(
    request: Request,
    body: EnrollIn,
    window: EnrollmentWindowDep,
    devices: OwnerDeviceRepoDep,
    settings: SettingsDep,
) -> EnrollOut:
    """A phone that scanned the box's QR sends its certificate request, bound to the QR's code
    by a MAC; the box signs it and answers with a MAC of its own over everything it returns.
    The code is spent by the first request that proves it, whatever happens after."""
    # Before the settings read and the CSR's signature check, which every caller costs.
    limiter = cast(TokenBucket, request.app.state.owner_enroll_rate_limiter)
    if not limiter.allow(client_ip.client_ip(request) or "unknown"):
        raise HTTPException(status_code=429, detail="rate limited")
    if not await _from_home_network(request, window.handed_out):
        raise HTTPException(
            403, "only from the home network; if you are on it, show the code on a TV instead"
        )
    label = _label(body.label)
    csr_pem = body.csr.encode()
    try:
        csr = keys.parse_device_csr(csr_pem)
        tag = enrollment.b64url_decode(body.mac)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="malformed request") from exc
    claim = window.claim(lambda c: hmac.compare_digest(enrollment.app_mac(c, csr_pem), tag))
    if claim is None:
        raise HTTPException(status_code=403, detail="no open enrollment matches")
    # The code is spent now, whether or not the rest works.
    _pairing_tv(request).take_down_soon()
    try:
        # The QR as this box draws it, to sign: the app checks it against the one it scanned.
        qr, problem = await _qr(request, settings, claim.code)
        if qr is None:
            raise HTTPException(status_code=503, detail=f"cannot enroll: {problem}")
        issued = keys.issue_device(_key_files(settings), csr)
        device = await devices.create(label, issued.key_hash, issued.public_key_der)
    except keys.KeysNotReady as exc:
        window.abandon(claim)
        raise HTTPException(status_code=503, detail="the box's keys are not made yet") from exc
    except AlreadyEnrolled as exc:
        window.abandon(claim)
        raise HTTPException(status_code=409, detail="this phone's key is already enrolled") from exc
    except BaseException:
        window.abandon(claim)
        raise
    words = enrollment.fingerprint(issued.key_hash, device.id)
    window.record(claim, enrollment.Enrolled(device.id, words))
    # The words are not covered: the app makes them from its own key and the device id, which
    # is, never from this reply.
    covered = (
        device.id.encode(),
        issued.cert_pem,
        issued.owner_ca_pem,
        issued.enroll_ca_pem,
    )
    mac = enrollment.box_mac(claim.code, tag, *covered)
    # Anyone who drew the QR can make that MAC; only this box can sign.
    statement = enrollment.box_statement(qr, tag, *covered)
    sig = keys.sign_as_owner_ca(_key_files(settings), statement)
    return EnrollOut(
        device_id=device.id,
        cert=issued.cert_pem.decode(),
        owner_ca=issued.owner_ca_pem.decode(),
        enroll_ca=issued.enroll_ca_pem.decode(),
        words=list(words),
        mac=enrollment.b64url(mac),
        sig=enrollment.b64url(sig),
    )


def _require_home(request: Request) -> None:
    if not client_ip.from_home(request):
        seen = client_ip.client_ip(request)
        raise HTTPException(
            403, f"Change this from the home network, or in the app there. The box saw {seen}."
        )


class SubnetIO(BaseModel):
    # A CIDR such as 192.168.1.0/24; empty for any private address.
    subnet: str = Field(max_length=64)


@router.get("/enroll/subnet")
async def get_enroll_subnet(request: Request, _owner: OwnerDep) -> SubnetIO:
    return SubnetIO(subnet=await _home_subnet(request))


@router.put("/enroll/subnet")
async def set_enroll_subnet(request: Request, body: SubnetIO, owner: OwnerDep) -> SubnetIO:
    """Home only: from anywhere else, a stolen owner session could widen it to the internet. The
    subnet already set is not asked for, so a wrong one can be put right."""
    _require_home(request)
    value = body.subnet.strip()
    if value:
        try:
            value = str(ipaddress.ip_network(value, strict=False))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="not a subnet") from exc
    await _store(request).upsert(_ctx(owner), OWNER_ENROLL_SUBNET_KEY, value)
    return SubnetIO(subnet=value)


async def _public_url(request: Request, settings: Settings) -> str:
    """Where a phone reaches this box from outside: the owner's setting, or the domain it was
    installed under."""
    found = await public_base.resolve(_store(request), settings)
    return found or (f"https://{settings.public_domain}" if settings.public_domain else "")


class PublicUrlIO(BaseModel):
    # The owner's own setting; "" falls back to `env_url`.
    url: str = Field(max_length=512)
    env_url: str = ""


@router.get("/public-url")
async def get_public_url(request: Request, _owner: OwnerDep, settings: SettingsDep) -> PublicUrlIO:
    return PublicUrlIO(
        url=await public_base.stored(_store(request)), env_url=public_base.env_value(settings)
    )


@router.put("/public-url")
async def set_public_url(
    request: Request, body: PublicUrlIO, owner: OwnerDep, settings: SettingsDep
) -> PublicUrlIO:
    """Home only, like the subnet: a stolen session that could repoint it would aim handed-off
    debug tokens and share links at a host of its choosing."""
    _require_home(request)
    try:
        value = public_base.normalize(body.url)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="use an https address, like https://brain.example.com"
        ) from exc
    await _store(request).upsert(_ctx(owner), public_base.PUBLIC_BASE_URL_KEY, value)
    return PublicUrlIO(url=value, env_url=public_base.env_value(settings))


# --- the box's screen ----------------------------------------------------------------------


class ScreenOut(BaseModel):
    state: str
    expires_at: datetime | None = None
    # An SVG of the QR, only while the window is open and its code unused.
    qr_svg: str | None = None
    words: list[str] | None = None
    # Why the QR cannot be shown though the window is open, for the screen to say.
    problem: str | None = None


def _qr_svg(payload: str) -> str:
    # A standalone document with its namespace: the screen shows it as an image, so nothing in
    # it runs there, and an image needs the namespace that inline SVG may omit.
    out = io.BytesIO()
    segno.make(payload, error="m").save(
        out, kind="svg", xmldecl=False, svgns=True, scale=8, border=2, dark="#000", light="#fff"
    )
    return out.getvalue().decode()


async def _qr(
    request: Request, settings: Settings, code: bytes
) -> tuple[str, None] | tuple[None, str]:
    """What the QR holds, or why there can be none."""
    lan_url = settings.lan_addr.strip().rstrip("/")
    lan_root = endpoint_api._lan_ca()
    if not lan_url or not lan_root:
        # The phone enrolls over the LAN site and validates it by the QR's root pin, so
        # without both there is nothing safe to put in the QR.
        return None, "this box has no LAN site"
    try:
        owner_pin = keys.spki_pin(keys.owner_ca_cert(_key_files(settings)))
    except keys.KeysNotReady:
        return None, "the box's keys are not made yet"
    try:
        lan_pin = keys.spki_pin(x509.load_pem_x509_certificate(lan_root.encode()))
    except ValueError:
        return None, "the LAN site's certificate cannot be read"
    payload = enrollment.qr_payload(
        code,
        owner_ca_pin=owner_pin,
        lan_url=lan_url,
        lan_root_pin=lan_pin,
        public_url=await _public_url(request, settings),
    )
    return payload, None


@internal_router.get("")
async def screen(request: Request, window: EnrollmentWindowDep, settings: SettingsDep) -> ScreenOut:
    snap = window.snapshot()
    if snap.code is None:
        words = list(snap.enrolled.words) if snap.enrolled else None
        return ScreenOut(state=snap.state, expires_at=snap.expires_at, words=words)
    payload, problem = await _qr(request, settings, snap.code)
    return ScreenOut(
        state=snap.state,
        expires_at=snap.expires_at,
        qr_svg=_qr_svg(payload) if payload is not None else None,
        problem=problem,
    )


@internal_router.post("/close", status_code=204)
async def close_from_the_box(request: Request, window: EnrollmentWindowDep) -> None:
    """Never over a phone just added: whatever reaches the box's screen (the host-network
    containers share its loopback) could otherwise enroll with a stolen code and wipe its own
    words before the owner sees them. Those stay until the window lapses or R rejects."""
    if window.snapshot().state == "enrolled":
        raise HTTPException(status_code=409, detail="compare the words; R removes the phone")
    window.close()
    _pairing_tv(request).take_down_soon()


@internal_router.post("/reject", status_code=204)
async def reject_from_the_box(
    request: Request, window: EnrollmentWindowDep, devices: OwnerDeviceRepoDep
) -> None:
    """The words did not match: revoke the phone just enrolled, on the spot."""
    snap = window.snapshot()
    if snap.enrolled is None:
        raise HTTPException(status_code=404, detail="no phone was just enrolled")
    await devices.revoke(_SYSTEM_OWNER, snap.enrolled.device_id)
    window.close()
    # kick_device alone is enough, unlike the owner's revoke: a phone-bound session
    # authenticates only with that phone's key, which only the owner site carries, so every
    # request and socket it holds is under the device guard this wakes.
    kick_device(request.app, snap.enrolled.device_id)
