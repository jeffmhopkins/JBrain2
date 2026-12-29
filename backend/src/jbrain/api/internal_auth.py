"""Per-caller authentication for the `/internal/*` routes.

`/internal` is never routed off-box by Caddy, but the api joins every docker network a
sandbox or headless browser sits on, so "internal network only" admitted a jcode session,
a fetched page's JavaScript in the reader, anything (docs/archive/SECURITY_REVIEW_FIXES_PLAN.md
F7). Each legitimate caller now holds its own token, scoped to its own routes: the
LAN-facing wall opens only `/internal/pet*` and must never hold a key to MQTT, and
mosquitto opens only `/internal/mqtt-*`.

The tokens live in the `internal_secrets` volume (storage.FsInternalSecrets): the api mints
them on start-up and the callers mount the volume read-only, so the secret arrives with the
same update as this check. The worker's `/internal/llm/regen-gateway-config` keeps its own
HMAC bearer (api/llm_internal.py).

A refusal never logs what was presented: for mosquitto the token rides in User-Agent, a
header request loggers habitually record.
"""

import base64
import hmac
from typing import cast

from fastapi import HTTPException, Request

from jbrain.storage import InternalSecrets

WALL = "wall"
MQTT = "mqtt"
# Not an /internal caller: the reverse direction. The api presents `cast.token` TO the
# host-networked cast sidecar (deploy/cast), whose control port is on the LAN. Minted here
# with the others so the secret arrives with the update, never as a host step.
CAST = "cast"
# Also the reverse direction: the password the api presents to AdGuard Home (deploy/adguard),
# whose entrypoint bcrypts this same token into AdGuard's one user at each start.
ADGUARD = "adguard"
CALLERS = (WALL, MQTT, CAST, ADGUARD)
# The wall's key to the enrollment screen, minted into `enroll_secrets` instead: that
# screen hands out the code that enrolls an owner phone, and every container mounting
# `internal_secrets` could otherwise read its way to one (OWNER_TUNNEL_PLAN.md §3.5).
WALL_ENROLL = "wall-enroll"
# The GrowBot sidecar (growbot/server/serve.py), minted into its own `growbot_secrets` volume
# for the same reason: it serves vendored upstream code on a LAN-facing port, so it must not
# mount the volume holding every other caller's token (docs/plans/GROWBOT_PLAN.md §2).
GROWBOT = "growbot"
# The api's bearer TO the host-networked `jcontrol` sidecar (deploy/jcontrol), minted into
# its own `jcontrol_secrets` volume: that sidecar runs a binary fetched from GitHub, so it
# must not mount the volume holding every other caller's token (docs/runbooks/JCONTROL.md).
JCONTROL = "jcontrol"
# The api's bearer TO the host-networked `lanwatch` sidecar (deploy/lanwatch), in its own
# `lanwatch_secrets` volume: the one container whose job is to look at the home network
# holds no other caller's token (docs/plans/LAN_DEVICES_PLAN.md).
LANWATCH = "lanwatch"
# Both directions with the `camaudio` go2rtc sidecar (deploy/camaudio), in its own
# `camaudio_secrets` volume: the api's Basic password to go2rtc's API, and go2rtc's to the
# clip route its ffmpeg fetches a saying from (it can send only what an http:// URL carries).
# go2rtc's API is published to the host's loopback for the cast sidecar, which mounts this
# volume too. camaudio does not mount `internal_secrets`; cast does, so cast is trusted as
# much as the api, and camaudio is the one this split keeps from every other token.
CAMAUDIO = "camaudio"
CAMAUDIO_USER = "jbrain"


def _expected(request: Request, caller: str, store: str = "internal_secrets") -> bytes | None:
    return cast(InternalSecrets, getattr(request.app.state, store)).read(caller)


def _check(presented: str, expected: bytes | None, headers: dict[str, str] | None = None) -> None:
    # Starlette decodes header values as latin-1, so encoding back is lossless and the
    # compare runs on bytes (a non-ASCII str would make compare_digest raise). No token
    # yet (the file has not been minted) fails closed: an empty presented value must
    # never match an empty expected one.
    if not expected or not hmac.compare_digest(presented.encode("latin-1"), expected):
        raise HTTPException(status_code=401, detail="unauthorized", headers=headers)


async def require_wall(request: Request) -> None:
    """The wall display (deploy/wall/serve.py) sends `Authorization: Bearer <wall.token>`."""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    _check(presented.strip() if scheme.lower() == "bearer" else "", _expected(request, WALL))


async def require_wall_enroll(request: Request) -> None:
    """The wall's enrollment screen: `Authorization: Bearer <wall-enroll.token>`."""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    expected = _expected(request, WALL_ENROLL, "enroll_secrets")
    _check(presented.strip() if scheme.lower() == "bearer" else "", expected)


async def require_growbot(request: Request) -> None:
    """The GrowBot sidecar: `Authorization: Bearer <growbot.token>`, opening only
    `/internal/growbot/*`."""
    scheme, _, presented = request.headers.get("authorization", "").partition(" ")
    expected = _expected(request, GROWBOT, "growbot_secrets")
    _check(presented.strip() if scheme.lower() == "bearer" else "", expected)


async def require_mqtt(request: Request) -> None:
    """mosquitto-go-auth's HTTP backend can set no header but User-Agent
    (`auth_opt_http_user_agent`), so the whole User-Agent value is the token."""
    _check(request.headers.get("user-agent", ""), _expected(request, MQTT))


async def require_camaudio(request: Request) -> None:
    """go2rtc's ffmpeg fetching a clip: `Authorization: Basic jbrain:<camaudio.token>`, from
    the credentials in the clip URL the api handed it."""
    scheme, _, raw = request.headers.get("authorization", "").partition(" ")
    presented = ""
    if scheme.lower() == "basic":
        try:
            user, _, password = base64.b64decode(raw.strip(), validate=True).decode().partition(":")
        except (ValueError, UnicodeDecodeError):
            user, password = "", ""
        presented = password if user == CAMAUDIO_USER else ""
    # ffmpeg sends a URL's credentials only after a 401 that asks for Basic: without the
    # challenge it gives up on the first answer and the saying never plays.
    challenge = {"WWW-Authenticate": 'Basic realm="camaudio"'}
    _check(presented, _expected(request, CAMAUDIO, "camaudio_secrets"), challenge)
