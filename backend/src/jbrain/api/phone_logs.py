"""The Android app's trail, sent from the phone (`jbrain.phone_trail`).

The phone's own, as `/locations/app/*` is: it answers only on the owner site, to a request whose
client certificate `OwnerDeviceGuard` matched to an enrolled, confirmed phone. No session: the
trail is most wanted exactly when the phone's session mint is what fails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, cast

import structlog
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from jbrain.api.location_app import PhoneDep, capped_body, from_the_tracker
from jbrain.locations.ratelimit import TokenBucket
from jbrain.phone_trail import PhoneTrail

log = structlog.get_logger()

router = APIRouter(prefix="/app")

MAX_LINES = 200
MAX_FIELDS = 16
MAX_BODY_BYTES = 256 * 1024

# A NaN or an infinity would be stored, then break every read: the answer is JSON.
Scalar = str | int | Annotated[float, Field(allow_inf_nan=False)] | bool | None


class LineIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    # Milliseconds since the epoch, by the phone's clock.
    at: int = Field(ge=0, le=10**14)
    event: str = Field(pattern=r"^[a-z][a-z0-9_.]{0,63}$")
    seq: int | None = Field(default=None, ge=0)
    fields: dict[str, Scalar] = Field(default_factory=dict)

    @field_validator("fields")
    @classmethod
    def _few_short_keys(cls, v: dict[str, Scalar]) -> dict[str, Scalar]:
        if len(v) > MAX_FIELDS or any(len(k) > 40 for k in v):
            raise ValueError("too many fields, or a long name")
        return v


class TrailIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    lines: list[LineIn] = Field(max_length=MAX_LINES)
    app_version: int | None = Field(default=None, ge=0)
    lost: int = Field(default=0, ge=0, le=10**9)


def get_trail(request: Request) -> PhoneTrail:
    return cast(PhoneTrail, request.app.state.phone_trail)


@router.post("/logs", status_code=204)
async def phone_logs(request: Request, phone: PhoneDep) -> None:
    device, _ = phone
    limiter = cast(TokenBucket, request.app.state.phone_trail_limiter)
    if not limiter.allow(device.id):
        raise HTTPException(status_code=429, detail="rate limited")
    from_the_tracker(request)
    raw = await capped_body(request, MAX_BODY_BYTES)
    try:
        body = TrailIn.model_validate_json(raw)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=422, detail="invalid trail") from exc
    lines: list[dict[str, Any]] = [
        {
            "at": datetime.fromtimestamp(line.at / 1000, UTC),
            "event": line.event,
            "seq": line.seq,
            "fields": line.fields,
        }
        for line in body.lines
    ]
    get_trail(request).add(
        device.id, device.label, lines, app_version=body.app_version, lost=body.lost
    )
    log.info("app.logs", device=device.id, lines=len(lines), lost=body.lost)
