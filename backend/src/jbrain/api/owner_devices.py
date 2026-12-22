"""The owner tunnel's phones: enrolling one by QR (§3.5), shown from Settings, the owner
confirming it by its words, the bound session a confirmed phone mints, and the owner's list
of phones with rename and revoke (docs/plans/OWNER_TUNNEL_PLAN.md §3.4)."""

import asyncio
import hmac
import io
import ipaddress
import uuid
from datetime import datetime
from typing import Annotated, cast

import segno
from cryptography import x509
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from jbrain import public_base
from jbrain.api import client_ip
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
from jbrain.storage import FsOwnerKeyFiles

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
    # Waited past CONFIRM_WITHIN: it can no longer be let in, only scanned again.
    lapsed: bool
    # The key as words, to compare with the phone's own before confirming it.
    words: list[str]
    # Whether confirming it from here takes the owner key (`confirm_device`).
    needs_key: bool

    @classmethod
    def of(cls, d: OwnerDeviceInfo, *, needs_key: bool) -> "DeviceOut":
        return cls(
            id=d.id,
            label=d.label,
            enrolled_at=d.enrolled_at,
            last_seen_at=d.last_seen_at,
            last_ingress=d.last_ingress,
            revoked=d.revoked_at is not None,
            confirmed=d.confirmed,
            lapsed=d.lapsed,
            words=list(enrollment.fingerprint(d.key_hash, d.id)),
            needs_key=needs_key and not d.confirmed and d.revoked_at is None,
        )


class RenameIn(BaseModel):
    label: str = Field(min_length=1, max_length=80)


class ConfirmIn(BaseModel):
    # Bounded like the login's: it is hashed.
    owner_key: str = Field(default="", max_length=1024)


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
    token = await service.mint_device_owner_session(repo, device.id, f"phone: {device.label}")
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
async def list_devices(
    request: Request, owner: OwnerDep, devices: OwnerDeviceRepoDep
) -> list[DeviceOut]:
    needs_key = _phone(request) is None
    return [DeviceOut.of(d, needs_key=needs_key) for d in await devices.list_all(_ctx(owner))]


class AppOut(BaseModel):
    version: int
    size: int


@router.get("/app")
async def app_offered(_owner: OwnerDep, settings: SettingsDep) -> AppOut | None:
    """The Android app this box has signed, or null before an update has made one."""
    release = app_release.current(_key_files(settings))
    return AppOut(version=release.version, size=release.size) if release else None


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
    request: Request,
    owner: OwnerDep,
    devices: OwnerDeviceRepoDep,
    repo: AuthRepoDep,
    window: EnrollmentWindowDep,
    body: ConfirmIn | None = None,
) -> None:
    """The owner's word that a new phone is theirs, after its words matched: the code can be
    read off a screen, so a phone that scanned it has not yet shown the owner was there.

    A session is not enough. A stolen one, with anything on the home network to read the code
    and enroll, could confirm its own phone and outlive being signed out. So it takes a phone
    already confirmed, or the owner key typed again. 403, never the 401 that signs the PWA out."""
    if _phone(request) is None:
        owner_key = (body.owner_key if body else "").strip()
        if not owner_key:
            raise HTTPException(status_code=403, detail="type your owner key to add this phone")
        if not await service.is_owner_key(repo, owner_key):
            # Unlimited tries, as at login: the key is 256 random bits, and a limit shared by
            # every owner session would let a stolen one keep the owner's right key out.
            raise HTTPException(status_code=403, detail="that isn't your owner key")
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
    2026-12-22). Any owner session may, from any site: the code is no secret, since enrolling
    takes the home network and getting in takes `confirm_device`. Never over a phone just
    added, whose words would be lost before the owner compares them."""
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
        response.headers["Cache-Control"] = "no-store"
        return ShowOut(expires_at=expires_at, qr_svg=_qr_svg(payload))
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


async def _from_home_network(request: Request) -> bool:
    """The LAN site, not by way of the tunnel, and inside the home subnet when one is set.
    Never "a private address": the docker networks are private too, and sandboxes run
    arbitrary code on them. Defense in depth only; the QR is the proof."""
    if client_ip.ingress(request) != "lan" or client_ip.via_tunnel(request):
        return False
    subnet = await _home_subnet(request)
    if not subnet:
        return True
    address = client_ip.client_ip(request)
    try:
        return address is not None and ipaddress.ip_address(address) in ipaddress.ip_network(subnet)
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
    if not await _from_home_network(request):
        raise HTTPException(status_code=403, detail="enrollment is open only on the home network")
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


class SubnetIO(BaseModel):
    # A CIDR such as 192.168.1.0/24; empty for no address rule.
    subnet: str = Field(max_length=64)


@router.get("/enroll/subnet")
async def get_enroll_subnet(request: Request, _owner: OwnerDep) -> SubnetIO:
    return SubnetIO(subnet=await _home_subnet(request))


@router.put("/enroll/subnet")
async def set_enroll_subnet(request: Request, body: SubnetIO, owner: OwnerDep) -> SubnetIO:
    """Home only: from anywhere else, a stolen owner session could widen it to the internet. The
    subnet already set is not asked for, so a wrong one can be put right."""
    if not client_ip.from_home(request):
        seen = client_ip.client_ip(request)
        raise HTTPException(403, f"change this from the home network (this came from {seen})")
    value = body.subnet.strip()
    if value:
        try:
            value = str(ipaddress.ip_network(value, strict=False))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="not a subnet") from exc
    await _store(request).upsert(_ctx(owner), OWNER_ENROLL_SUBNET_KEY, value)
    return SubnetIO(subnet=value)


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
    """LAN only, like the subnet: a stolen session that could repoint it would aim handed-off
    debug tokens and share links at a host of its choosing."""
    if client_ip.ingress(request) != "lan" or client_ip.via_tunnel(request):
        raise HTTPException(status_code=403, detail="change this from the home network")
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
        public_url=await public_base.resolve(_store(request), settings),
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
