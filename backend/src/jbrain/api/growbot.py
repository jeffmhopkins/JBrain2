"""GrowBot's access: the phone ticket and the robots' device keys (docs/plans/GROWBOT_PLAN.md
§2 "Access", wave G1). The model lane is `api/growbot_llm.py`.

Three routers over one repo (`jbrain.growbot.repo`):

- `router` — the owner (`OwnerDep`): `POST /growbot/ticket` mints a one-time, 120 s ticket and
  the link that spends it (`:8444` at home, `growbot.<host>` away); `POST`/`GET`/`DELETE
  /growbot/robots` mint or rotate a robot's device key (shown once), list the robots (with
  whether each is on the relay now, and whether its creature listens for moves), and forget
  one; `POST /growbot/robots/{code}/move` asks the creature wearing it to walk, spin, gesture
  or stop; `POST /growbot/sessions/reset` signs every phone out. Flashing, revoking and the
  status card are `api/growbot_flash.py` (G2).
- `debug_router` — a debug token (`DebugDep`, mounted only with debug access on): the same
  six, because the owner runs the box with no terminal (CLAUDE.md #10).
- `internal_router` — the GrowBot sidecar (`growbot.token`, mounted under `/internal`, which
  Caddy never routes): redeem a ticket, verify a chip's key, and read the LAN root certificate,
  the speech-to-text choice and the owner's pronunciation list.

The sidecar's checks run under the system owner context, the wall's `/internal/pet` shape:
the token has been checked, and the tables are owner-only.
"""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal, cast
from urllib.parse import quote, urlsplit

import httpx
import structlog
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, Field

from jbrain.api import client_ip, endpoint
from jbrain.api.deps import DebugDep, OwnerDep, SettingsDep
from jbrain.api.internal_auth import require_growbot
from jbrain.config import Settings
from jbrain.db.session import SessionContext
from jbrain.growbot.personas import PersonaRepo
from jbrain.growbot.policies import PolicyRepo
from jbrain.growbot.repo import CODE_RE, GrowbotRepo, RobotInfo
from jbrain.storage import InternalSecrets

log = structlog.get_logger()

router = APIRouter(prefix="/growbot", tags=["growbot"])
debug_router = APIRouter(prefix="/debug/growbot")
internal_router = APIRouter(prefix="/growbot", dependencies=[Depends(require_growbot)])

# The LAN site Caddy serves the creature on (deploy/proxy-lan-conf.sh): the box's own LAN
# name over its `tls internal` CA, on a port of its own so the app is its own origin.
GROWBOT_PORT = 8444
_SYSTEM_OWNER = SessionContext(principal_kind="owner")
_DEBUG_OWNER = SessionContext(principal_id="debug-console", principal_kind="owner")
_CODE = r"^gb-[A-Za-z0-9]{1,32}$"

Code = Annotated[str, Path(pattern=_CODE)]


def _repo(request: Request) -> GrowbotRepo:
    return cast(GrowbotRepo, request.app.state.growbot_repo)


def _personas(request: Request) -> PersonaRepo:
    return cast(PersonaRepo, request.app.state.growbot_personas)


_UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
# The phone id the sidecar keeps in a browser's gb_session (migration 0257's CHECK).
PHONE_RE = re.compile(r"^[A-Za-z0-9_-]{16,43}$")


def _owner_ctx(owner: OwnerDep) -> SessionContext:
    return SessionContext(principal_id=owner.id, principal_kind="owner")


class TicketIn(BaseModel):
    # The robot the phone should drive. Bound to the ticket: redeem answers with it and the
    # sidecar lets that phone join this robot alone (pairing is JBrain's, owner 2026-11-10).
    code: str | None = Field(default=None, pattern=_CODE)
    # The persona the phone opens as (G4). None: the phone's own soul, as before G4.
    persona: str | None = Field(default=None, pattern=_UUID)
    # "lan" for the robot's own phone: its setup page on :8444 follows only that origin's link.
    where: Literal["here", "lan"] = "here"


class TicketOut(BaseModel):
    ticket: str
    url: str
    expires_at: datetime


class RobotIn(BaseModel):
    code: str = Field(pattern=_CODE)


class RobotKeyOut(BaseModel):
    code: str
    key: str


class RobotOut(BaseModel):
    code: str
    name: str = ""
    created_at: datetime
    rotated_at: datetime | None
    revoked_at: datetime | None = None
    last_seen_at: datetime | None = None
    # On the relay right now, as the growbot sidecar reports it (False when it is down).
    connected: bool = False
    # Its rider's creature page is open and listening for the Body tab's moves.
    creature: bool = False
    # The named gestures that creature's body has (a soul's saved ones too), for trick buttons.
    gestures: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class Relay:
    """What the sidecar says of one robot on the relay: whether its creature listens for moves,
    and the gesture names it reported."""

    creature: bool = False
    gestures: tuple[str, ...] = ()


def robot_out(info: RobotInfo, connected: Mapping[str, Relay]) -> RobotOut:
    """`connected` maps each code on the relay to what its creature reported."""
    relay = connected.get(info.code, Relay())
    return RobotOut(
        code=info.code,
        name=info.name,
        created_at=info.created_at,
        rotated_at=info.rotated_at,
        revoked_at=info.revoked_at,
        last_seen_at=info.last_seen_at,
        connected=info.code in connected,
        creature=relay.creature,
        gestures=list(relay.gestures),
    )


# The growbot sidecar's /internal routes (growbot/server/serve.py), with growbot.token as the
# bearer. Tests swap in an httpx.MockTransport; None is the real network.
SIDECAR_TIMEOUT_S = 5.0
_transport: httpx.AsyncBaseTransport | None = None


async def _sidecar(
    request: Request, method: str, path: str, body: dict[str, object] | None = None
) -> httpx.Response | None:
    base = str(getattr(request.app.state.settings, "growbot_url", "") or "").rstrip("/")
    secrets = cast(InternalSecrets, request.app.state.growbot_secrets)
    token = secrets.read("growbot")
    if not base or not token:
        return None
    try:
        async with httpx.AsyncClient(
            timeout=SIDECAR_TIMEOUT_S, transport=_transport, trust_env=False
        ) as client:
            return await client.request(
                method,
                base + path,
                json=body,
                headers={"Authorization": f"Bearer {token.decode()}"},
            )
    except httpx.HTTPError:
        return None


async def relay_robots(request: Request) -> dict[str, Relay] | None:
    """The codes on the relay now, each with what its creature reported, or None when the
    growbot sidecar is down or refuses."""
    resp = await _sidecar(request, "GET", "/internal/robots")
    if resp is None or resp.status_code != 200:
        return None
    try:
        rows = resp.json().get("robots")
    except (ValueError, AttributeError):
        return None
    if not isinstance(rows, list):
        return None
    return {
        r["code"]: Relay(
            creature=r.get("creature") is True,
            gestures=_gesture_names(r.get("gestures")) if r.get("creature") is True else (),
        )
        for r in rows
        if isinstance(r, dict) and isinstance(r.get("code"), str)
    }


def _gesture_names(names: object) -> tuple[str, ...]:
    # The sidecar already filters these; checked again since they reach the PWA's buttons.
    if not isinstance(names, list):
        return ()
    kept = dict.fromkeys(
        n
        for n in names[: GESTURES_MAX * 2]
        if isinstance(n, str) and len(n) <= 16 and _GESTURE.fullmatch(n)
    )
    return tuple(kept)[:GESTURES_MAX]


async def drop_robot(request: Request, code: str) -> bool:
    """Close `code`'s relay socket. Best effort: its key is already gone, so a robot the
    sidecar could not drop now is refused at its next hello."""
    resp = await _sidecar(request, "POST", "/internal/robots/drop", {"code": code})
    ok = resp is not None and resp.status_code == 200
    if not ok:
        log.warning("growbot.drop_failed", code=code)
    return ok


def _lan_host(settings: Settings) -> str:
    host = urlsplit(settings.lan_addr.strip()).hostname or ""
    if not host:
        # No LAN site, so Caddy serves no :8444 either: a link would open nothing.
        raise HTTPException(
            status_code=409, detail="GrowBot needs the box's LAN site (JBRAIN_LAN_ADDR)"
        )
    return host


# The base names a full hostname exactly as deploy/proxy-preview-conf.sh accepts it; a base
# that script refuses renders no away site, so it must give no away link either.
_AWAY_BASE = re.compile(r"[A-Za-z0-9.-]+")


def away_host(settings: Settings) -> str:
    """The creature's away-from-home name, `growbot.<base>` (deploy/proxy-preview-conf.sh), or
    "" when the box has none. It rides the jcode previews' wildcard tunnel route, so it exists
    exactly when the script renders them: a base host, in tunnel mode."""
    base = settings.jcode_preview_base_host.strip()
    tunnel = settings.site_addr.strip().startswith("http://")
    return f"growbot.{base.lower()}" if tunnel and _AWAY_BASE.fullmatch(base) else ""


def opens_away(request: Request, settings: Settings) -> bool:
    """Whether a link minted for this request should be the away name. Only a PWA on the LAN
    site stays home: one reached by its public name may be anywhere, and the away name works
    from home too (through the tunnel), while :8444 works nowhere else."""
    return bool(away_host(settings)) and client_ip.ingress(request) != "lan"


async def _ticket(
    request: Request, settings: Settings, ctx: SessionContext, body: TicketIn | None
) -> TicketOut:
    away = (body is None or body.where == "here") and opens_away(request, settings)
    origin = (
        f"https://{away_host(settings)}"
        if away
        else f"https://{_lan_host(settings)}:{GROWBOT_PORT}"
    )
    code = body.code if body is not None and body.code else ""
    persona = body.persona.lower() if body is not None and body.persona else None
    if persona is not None and await _personas(request).get_persona(ctx, persona) is None:
        raise HTTPException(status_code=404, detail="no such persona")
    # The ticket itself names the robot and the persona: the sidecar signs what redeem answers
    # into the phone's session, so editing `id` on the link reaches no other robot.
    minted = await _repo(request).mint_ticket(ctx, code, persona)
    url = f"{origin}/open?ticket={quote(minted.ticket, safe='')}"
    if code:
        url += f"&id={quote(code, safe='')}"
    return TicketOut(ticket=minted.ticket, url=url, expires_at=minted.expires_at)


async def _put_robot(request: Request, ctx: SessionContext, body: RobotIn) -> RobotKeyOut:
    key = await _repo(request).put_robot(ctx, body.code)
    # A robot on the relay under the old key would stay connected on a key nothing holds.
    await drop_robot(request, body.code)
    return RobotKeyOut(code=body.code, key=key)


async def _list_robots(request: Request, ctx: SessionContext) -> list[RobotOut]:
    robots = await _repo(request).list_robots(ctx)
    connected = await relay_robots(request) if robots else {}
    return [robot_out(r, connected or {}) for r in robots]


# What the Body tab can ask the creature wearing a robot to do (growbot/server/serve.py MOVES).
# Walks and spins (escape spins too) run the creature's own policies on its phone's motion
# sensors; stand_tall is its tall pose; get_up is upstream's tested get-up from lying on its
# back; sim_match is the fixed leg series the training sim replays to fit its body to the robot
# (growbot-box.js gbSimMatch); the gestures are its body's named keyframes, `gesture`
# any of them by `name`; `look` runs a library policy (a trick) facing ahead, in place when it
# takes a speed; stop halts whatever runs.
Move = Literal[
    "forward",
    "back",
    "spin_left",
    "spin_right",
    "spin_escape_left",
    "spin_escape_right",
    "stand_tall",
    "get_up",
    "sim_match",
    "wiggle",
    "bow",
    "sway",
    "gesture",
    "look",
    "stop",
]


_WALKS = frozenset({"forward", "back", "spin_left", "spin_right", "look"})


# upstream's gesture-name shape (next.html _gestName): the only names its creature can play.
_GESTURE_PATTERN = r"^[a-z0-9_-]+(?: [a-z0-9_-]+)*$"
_GESTURE = re.compile(_GESTURE_PATTERN)
GESTURES_MAX = 32


_DRIVE_PATTERN = r"^[0-9a-f]{8,32}$"
_POLICY_ID = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
# What a skill set names, each a library policy (growbot-drive.js).
SkillSet = dict[Literal["look", "forward", "back"], Annotated[str, Field(pattern=_POLICY_ID)]]


class MoveIn(BaseModel):
    move: Move
    # The gesture `gesture` plays, by its name in the creature's body; only that move takes one.
    name: str | None = Field(default=None, max_length=16, pattern=_GESTURE_PATTERN)
    # How long a walk or spin runs; 0 lets the creature pick, as it does for its own brain.
    secs: int = Field(default=0, ge=0, le=15)
    # A trained walk from the policy library (growbot_policies.py) to run this walk or spin
    # with, steered by heading; None runs the creature's own.
    policy: str | None = Field(default=None, pattern=_POLICY_ID)
    # The Body tab's Drive names the trained walk it starts, so only that walk takes its
    # steering (SteerIn.drive).
    drive: str | None = Field(default=None, pattern=_DRIVE_PATTERN)
    # Or a skill set (growbot-drive.js): a library policy for each of look, forward and back,
    # which the creature switches between as the command asks.
    skills: SkillSet | None = Field(default=None, min_length=1)
    # A skill set's look may follow the face it sees instead (growbot-follow.js), run that as a
    # legs-off dry run, or set the creature camera's 1 m distance (calibrate) or which way its
    # frames run (flip). Or run the guided body test on the skill set (growbot-bodytest.js).
    follow: Literal["walk", "dry", "calibrate", "flip", "test"] | None = None


class MoveOut(BaseModel):
    # The creature started it (a stop always counts); otherwise `why` is its own words.
    ok: bool
    state: str = ""
    why: str = ""


_MOVE_REFUSED = {
    409: "Nobody is driving it: open a persona wearing it, and keep the creature on screen.",
    504: "The creature didn't answer. Is its page still on screen?",
}


async def _move(request: Request, ctx: SessionContext, code: str, body: MoveIn) -> MoveOut:
    robots = await _repo(request).list_robots(ctx)
    if not any(r.code == code and r.revoked_at is None for r in robots):
        raise HTTPException(status_code=404, detail="no such robot")
    if (body.move == "gesture") != (body.name is not None):
        raise HTTPException(status_code=422, detail="a gesture move, and only that, takes a name")
    if body.policy is not None and body.skills is not None:
        raise HTTPException(status_code=422, detail="a policy or a skill set, not both")
    trained = body.policy is not None or body.skills is not None
    if body.move == "look" and not trained:
        raise HTTPException(status_code=422, detail="a trick runs a library policy: name one")
    if body.drive is not None and not trained:
        raise HTTPException(status_code=422, detail="only a trained walk can be driven")
    if body.follow is not None and (body.skills is None or body.move != "look"):
        raise HTTPException(status_code=422, detail="following runs a skill set's look")
    if body.follow is not None and body.drive is not None:
        raise HTTPException(status_code=422, detail="the follower steers, not the Drive")
    sent: dict[str, object] = {"code": code, "move": body.move, "secs": body.secs}
    if body.drive is not None:
        sent["drive"] = body.drive
    if body.follow is not None:
        sent["follow"] = body.follow
    if body.name is not None:
        sent["name"] = body.name
    if body.policy is not None:
        if body.move not in _WALKS:
            raise HTTPException(status_code=422, detail="only a walk or a spin runs a policy")
        library = cast(PolicyRepo, request.app.state.growbot_policies)
        # Checked here so the creature is never sent to load one that isn't there.
        if not await library.exists(ctx, body.policy):
            raise HTTPException(status_code=404, detail="no such policy")
        sent["policy"] = body.policy
    if body.skills is not None:
        if body.move not in _WALKS:
            raise HTTPException(status_code=422, detail="only a walk or a spin runs a skill set")
        library = cast(PolicyRepo, request.app.state.growbot_policies)
        modes = {r.id: r.contract.modes for r in await library.list(ctx)}
        for skill, pid in body.skills.items():
            if pid not in modes:
                raise HTTPException(status_code=404, detail="no such policy")
            # The page trusts the slot: a nose-first file put in forward would back away.
            if skill not in modes[pid]:
                raise HTTPException(status_code=422, detail=f"that policy can't {skill}")
        sent["skills"] = dict(body.skills)
    resp = await _sidecar(request, "POST", "/internal/robots/move", sent)
    if resp is None:
        raise HTTPException(status_code=503, detail="GrowBot isn't running on the box.")
    if resp.status_code in _MOVE_REFUSED:
        raise HTTPException(status_code=resp.status_code, detail=_MOVE_REFUSED[resp.status_code])
    try:
        got = resp.json() if resp.status_code == 200 else None
        out = MoveOut.model_validate(got) if isinstance(got, dict) else None
    except ValueError:
        out = None
    if out is None:
        log.warning("growbot.move_failed", code=code, status=resp.status_code)
        raise HTTPException(status_code=502, detail="GrowBot couldn't pass the move on.")
    log.info(
        "growbot.move",
        code=code,
        move=body.move,
        gesture=body.name,
        policy=body.policy,
        skills=body.skills,
        follow=body.follow,
        ok=out.ok,
        state=out.state,
    )
    return out


class SteerIn(BaseModel):
    """The Body tab's continuous steering of the trained walk its Drive started (`drive`, the
    id its move gave that walk; no other walk takes it): the heading (deg, left
    positive, from where the walk started), the speed (-1 back .. 1 ahead; a heading-only
    walk ignores it) and the camera height (-1 low .. 1 tall; only a camera walk reads it)."""

    drive: str = Field(pattern=_DRIVE_PATTERN)
    heading: float = Field(ge=-180, le=180)
    speed: float = Field(default=1, ge=-1, le=1)
    pitch: float = Field(default=1, ge=-1, le=1)


async def _steer(request: Request, ctx: SessionContext, code: str, body: SteerIn) -> Response:
    robots = await _repo(request).list_robots(ctx)
    if not any(r.code == code and r.revoked_at is None for r in robots):
        raise HTTPException(status_code=404, detail="no such robot")
    sent = {"code": code, **body.model_dump()}
    resp = await _sidecar(request, "POST", "/internal/robots/steer", sent)
    if resp is None:
        raise HTTPException(status_code=503, detail="GrowBot isn't running on the box.")
    if resp.status_code in _MOVE_REFUSED:
        raise HTTPException(status_code=resp.status_code, detail=_MOVE_REFUSED[resp.status_code])
    try:
        got = resp.json() if resp.status_code == 200 else None
    except ValueError:
        got = None
    if not isinstance(got, dict):
        log.warning("growbot.steer_failed", code=code, status=resp.status_code)
        raise HTTPException(status_code=502, detail="GrowBot couldn't pass the steering on.")
    if got.get("ok") is not True:
        # The drive's walk ended on the phone (done, tipped, stopped from elsewhere).
        raise HTTPException(status_code=410, detail="The walk ended.")
    return Response(status_code=202)


async def _delete_robot(request: Request, ctx: SessionContext, code: str) -> Response:
    if not await _repo(request).delete_robot(ctx, code):
        raise HTTPException(status_code=404, detail="no such robot")
    await drop_robot(request, code)
    return Response(status_code=204)


@router.post("/ticket")
async def mint_ticket(
    request: Request, owner: OwnerDep, settings: SettingsDep, body: TicketIn | None = None
) -> TicketOut:
    """A one-time ticket that opens GrowBot on a phone, and the link that spends it."""
    return await _ticket(request, settings, _owner_ctx(owner), body)


@router.post("/robots")
async def put_robot(request: Request, owner: OwnerDep, body: RobotIn) -> RobotKeyOut:
    """Mint `code`'s device key, or rotate it (the old key stops working). Shown only here."""
    return await _put_robot(request, _owner_ctx(owner), body)


@router.get("/robots")
async def list_robots(request: Request, owner: OwnerDep) -> list[RobotOut]:
    return await _list_robots(request, _owner_ctx(owner))


@router.delete("/robots/{code}", status_code=204)
async def delete_robot(request: Request, owner: OwnerDep, code: Code) -> Response:
    return await _delete_robot(request, _owner_ctx(owner), code)


@router.post("/robots/{code}/move")
async def move_robot(request: Request, owner: OwnerDep, code: Code, body: MoveIn) -> MoveOut:
    """Ask the creature wearing `code` to walk, spin, gesture or stop, from the Body tab."""
    return await _move(request, _owner_ctx(owner), code, body)


@router.post("/robots/{code}/steer", status_code=202)
async def steer_robot(request: Request, owner: OwnerDep, code: Code, body: SteerIn) -> Response:
    """Steer the trained walk the creature wearing `code` runs, and keep it going a moment."""
    return await _steer(request, _owner_ctx(owner), code, body)


# The sidecar keys every `gb_session` from this file too (growbot/server/serve.py `Sessions`),
# so re-minting it signs every phone out at once: the owner's way to end a lost phone's session
# without a terminal (CLAUDE.md #10).
SESSION_EPOCH = "growbot-session"


def _sign_out_phones(request: Request) -> Response:
    try:
        cast(InternalSecrets, request.app.state.growbot_secrets).rotate(SESSION_EPOCH)
    except OSError as exc:
        log.error("growbot.sign_out_failed", error=repr(exc))
        raise HTTPException(status_code=503, detail="could not sign the phones out") from exc
    log.info("growbot.phones_signed_out")
    return Response(status_code=204)


@router.post("/sessions/reset", status_code=204)
async def sign_out_phones(request: Request, owner: OwnerDep) -> Response:
    """End every phone's GrowBot session; each opens again from the PWA with a new ticket."""
    return _sign_out_phones(request)


@debug_router.post("/sessions/reset", status_code=204)
async def debug_sign_out_phones(request: Request, _p: DebugDep) -> Response:
    request.state.debug_detail = "growbot sign out phones"
    return _sign_out_phones(request)


@debug_router.post("/ticket")
async def debug_mint_ticket(
    request: Request, _p: DebugDep, settings: SettingsDep, body: TicketIn | None = None
) -> TicketOut:
    request.state.debug_detail = "growbot ticket"
    return await _ticket(request, settings, _DEBUG_OWNER, body)


@debug_router.post("/robots")
async def debug_put_robot(request: Request, _p: DebugDep, body: RobotIn) -> RobotKeyOut:
    request.state.debug_detail = f"growbot robot {body.code}"
    return await _put_robot(request, _DEBUG_OWNER, body)


@debug_router.get("/robots")
async def debug_list_robots(request: Request, _p: DebugDep) -> list[RobotOut]:
    request.state.debug_detail = "growbot robots"
    return await _list_robots(request, _DEBUG_OWNER)


@debug_router.delete("/robots/{code}", status_code=204)
async def debug_delete_robot(request: Request, _p: DebugDep, code: Code) -> Response:
    request.state.debug_detail = f"growbot forget {code}"
    return await _delete_robot(request, _DEBUG_OWNER, code)


@debug_router.post("/robots/{code}/steer", status_code=202)
async def debug_steer_robot(request: Request, _p: DebugDep, code: Code, body: SteerIn) -> Response:
    request.state.debug_detail = f"growbot steer {code}"
    return await _steer(request, _DEBUG_OWNER, code, body)


@debug_router.post("/robots/{code}/move")
async def debug_move_robot(request: Request, _p: DebugDep, code: Code, body: MoveIn) -> MoveOut:
    request.state.debug_detail = f"growbot move {code} {body.move}"
    return await _move(request, _DEBUG_OWNER, code, body)


# Lenient bodies: any JSON object short of a right answer is a 401, never a 422 the sidecar
# would have to tell apart from a refusal. (Only a body that is not JSON at all is FastAPI's
# 422, and the sidecar never sends one.)
class RedeemIn(BaseModel):
    ticket: str = ""
    # The phone id from the browser's gb_session, if it has one, so a phone stays the same
    # phone across tickets; and what the Phones tab should call a phone it has never seen.
    phone: str = ""
    label: str = ""


class VerifyIn(BaseModel):
    code: str = ""
    key: str = ""


class OkOut(BaseModel):
    ok: bool


class RedeemedOut(BaseModel):
    ok: bool
    # The robot the ticket was minted for, '' for none: the only robot the phone may join.
    code: str
    # The persona it opens as and the phone that now holds it ('' for both on a G2 ticket).
    persona: str = ""
    phone: str = ""


def _refused() -> HTTPException:
    return HTTPException(status_code=401, detail="unauthorized")


# Far past any real ticket or key (43 characters each), short enough to hash for nothing.
_MAX_SECRET = 256


@internal_router.post("/ticket/redeem")
async def redeem_ticket(request: Request, body: RedeemIn) -> RedeemedOut:
    """Spend a phone's ticket: 200 with its robot (and persona) the first time within its
    120 s, 401 ever after. A persona's ticket hands the persona to this phone (and the robot,
    when it names one) before it answers."""
    if len(body.ticket) > _MAX_SECRET:
        raise _refused()
    redeemed = await _repo(request).redeem_ticket(_SYSTEM_OWNER, body.ticket)
    if redeemed is None:
        raise _refused()
    if redeemed.persona_id is None:
        return RedeemedOut(ok=True, code=redeemed.code)
    # A phone id that is not ours in shape is a new phone, never an error: the browser's old
    # cookie may be from before G4.
    phone = body.phone if PHONE_RE.fullmatch(body.phone) else secrets.token_urlsafe(24)
    label = " ".join(body.label.split())[:40]
    opened = await _personas(request).open_on_phone(
        _SYSTEM_OWNER, redeemed.persona_id, phone, label, redeemed.code
    )
    if not opened:
        # Deleted (or its robot forgotten) since the ticket was minted.
        raise _refused()
    return RedeemedOut(ok=True, code=redeemed.code, persona=redeemed.persona_id, phone=phone)


@internal_router.get("/lan-root")
async def lan_root(request: Request) -> Response:
    """The box's LAN root certificate (the public half of Caddy's internal CA), for the sidecar
    to hand a phone that is signed in to nothing: the robot's, scanning a QR from the GrowBot
    screen. The sidecar serves it on the LAN-only `:8444`, never on the internet."""
    pem = endpoint._lan_ca()
    if not pem:
        raise HTTPException(status_code=404, detail="no LAN certificate")
    return Response(content=pem.encode(), media_type="application/x-pem-file")


class PronunciationOut(BaseModel):
    lexicon: dict[str, str]


@internal_router.get("/pronunciation")
async def pronunciation(request: Request) -> PronunciationOut:
    """The owner's respelling list (Settings and the voice cards), for the sidecar to apply to
    every line a creature speaks: its voice goes straight to tts-stt, past `/api/brain/tts`, so
    without this a word the owner fixed is still wrong in the creature's mouth. An unreadable
    store is an empty list, never an error: the creature speaks either way."""
    store = getattr(request.app.state, "settings_store", None)
    if store is None:
        return PronunciationOut(lexicon={})
    try:
        return PronunciationOut(lexicon=await store.pronunciation_lexicon(_SYSTEM_OWNER))
    except Exception as exc:  # noqa: BLE001 — a respelling is a nicety, never a blocker
        log.warning("growbot.pronunciation_unavailable", error=repr(exc))
        return PronunciationOut(lexicon={})


@internal_router.post("/robot/verify")
async def verify_robot(request: Request, body: VerifyIn) -> OkOut:
    """Check the device key a chip presented on the relay for its pairing code."""
    if not CODE_RE.fullmatch(body.code) or len(body.key) > _MAX_SECRET:
        raise _refused()
    if not await _repo(request).verify_robot(_SYSTEM_OWNER, body.code, body.key):
        raise _refused()
    return OkOut(ok=True)
