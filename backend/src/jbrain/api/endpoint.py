"""Flashing a room-endpoint panel from the PWA, because the owner has no terminal.

The owner runs this box remotely (`CLAUDE.md` #10). A panel they plug into its USB port
is therefore only reachable through a button — there is no shell to run `esptool` in, and
the debug console's `host.read` scope reports memory and processes, not device nodes. So
the whole flashing path is an API surface, and the most useful thing it does is the least
impressive one: `GET /endpoint/ports` answers "can the box see the panel at all", which is
otherwise unanswerable from where the owner sits.

WHAT CROSSES WHICH BOUNDARY. The sidecar (`deploy/endpoint`) owns the device and knows
nothing else: it never fetches firmware and has no route off the box. This module owns
everything secret — the Wi-Fi credentials, the per-unit device token, the box's own Caddy
root — and passes them per request, which is what lets the built image stay generic: the
same bytes go to both twins' panels, and are safe to commit to this repository.

Owner-only, with one exception that has to exist: `GET /endpoint/firmware` is also
reachable by a `device_key` principal, because that is the manifest a flashed panel polls.
Reaching it is ALSO the panel's health signal — the firmware marks a new image good only
once it has fetched this, since the only unrecoverable state is one an OTA cannot reach
(firmware/README.md). It returns a version and a URL and nothing else; a panel is not
allowed to learn anything about this box beyond what firmware it should be running.

Rules: no LLM (#1 n/a). No new table and no new state at all — the firmware is a file in
this box's own checkout, so there is nothing to store and no isolation test to add (#3).
The one raw path this reads is an infrastructure mount, not owner data (#2, same shape as
the Caddy root below).
"""

from __future__ import annotations

import array
import asyncio
import base64
import hashlib
import json
import random
import re
import struct
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, cast

import httpx
import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import text
from starlette.requests import ClientDisconnect

from jbrain import model_calls
from jbrain.api import nudge, panel_agent, panel_stream, panel_ws
from jbrain.api.deps import OwnerDep, PanelDep, SettingsDep
from jbrain.api.devices import DeviceRepoDep
from jbrain.api.notes import ctx_for
from jbrain.auth.service import PrincipalInfo
from jbrain.config import Settings
from jbrain.db.session import SessionContext, panel_context, scoped_session
from jbrain.devices import service as devices
from jbrain.devices.repo import DeviceRole
from jbrain.g2p import phonemes_for
from jbrain.jpanel import debug_relay
from jbrain.jpanel.battery import battery_history, record_battery
from jbrain.llm.router import LlmRouter
from jbrain.settings_store import ENDPOINT_WIFI_KEY, SqlSettingsStore
from jbrain.transcribe import SttClient

log = structlog.get_logger()

router = APIRouter(prefix="/endpoint", tags=["endpoint"])

# Where each image is written, matching `firmware/partitions.csv`. Hardcoded rather than
# taken from the request because these offsets are the layout of a device the owner cannot
# recover without a cable: a caller-supplied otadata offset is not a feature.
BOOTLOADER_OFFSET = "0x0"
PARTITION_TABLE_OFFSET = "0x8000"
OTA_DATA_OFFSET = "0xf000"
APP_OFFSET = "0x20000"
NVS_OFFSET = "0x9000"
NVS_SIZE = "0x6000"
# The `model` partition in firmware/partitions.csv. THE ONE IMAGE OTA CANNOT DELIVER:
# `esp_https_ota` writes app slots, and the speech models live in a data partition — so the
# only way they reach a panel is the USB flash each unit gets once. That is affordable
# because the command vocabulary is NOT in here: MultiNet phrases are supplied at runtime as
# phoneme strings, so changing what the robot answers to stays an ordinary OTA. This image
# changes only if the wake word or the model generation does.
MODEL_OFFSET = "0xaa0000"

APP_IMAGE = "jbrain-endpoint.bin"
MODEL_IMAGE = "srmodels.bin"
# RESET WHICH SLOT BOOTS, ON EVERY USB FLASH. Without it `otadata` keeps pointing at
# whichever OTA slot the panel was last updated into, and a USB flash writes `factory` — so
# the panel would ignore the image just written and boot the old one. That was survivable
# while the layout was fixed; it stopped being survivable when the app partitions were
# RESIZED (2026-09-21, firmware/partitions.csv), because the stale pointer then names a slot
# at a NEW offset holding the middle of the previous image. Recovering from that costs the
# cable this whole design exists to avoid.
OTA_DATA_IMAGE = "ota_data_initial.bin"

# Which built image goes where. A set missing any of them is refused rather than
# half-written to a board.
S3_IMAGES = {
    "bootloader.bin": BOOTLOADER_OFFSET,
    "partition-table.bin": PARTITION_TABLE_OFFSET,
    OTA_DATA_IMAGE: OTA_DATA_OFFSET,
    APP_IMAGE: APP_OFFSET,
    MODEL_IMAGE: MODEL_OFFSET,
}
# The C6 panel: the same layout up to the app slot (firmware-c6/partitions.csv keeps the
# offsets on purpose, so this table and the recovery runbook stay one shape), and no
# `model` partition — it runs no on-device speech models, so there is nothing OTA cannot
# deliver except the bootloader and the table themselves.
C6_APP_IMAGE = "jbrain-jpanel-c6.bin"
C6_IMAGES = {
    "bootloader.bin": BOOTLOADER_OFFSET,
    "partition-table.bin": PARTITION_TABLE_OFFSET,
    OTA_DATA_IMAGE: OTA_DATA_OFFSET,
    C6_APP_IMAGE: APP_OFFSET,
}

#: Every kind of panel this box can flash and update. The id is the wire value: the PWA and
#: debug console send it with a flash, and a C6 panel sends it on the manifest and settings
#: polls (`?board=`). A Literal so FastAPI refuses an unknown one at the edge, with the valid
#: values in the 422, and the OpenAPI schema lists them for the PWA's picker.
BoardId = Literal["s3-amoled-18", "s3-amoled-175", "c6-amoled-216"]
#: THE ABSENT BOARD IS THE S3, everywhere. Every panel on a wall today is one, runs firmware
#: that has never heard of `board`, and must keep getting exactly the manifest, image and
#: flash it got before there was a second kind.
DEFAULT_BOARD: BoardId = "s3-amoled-18"


@dataclass(frozen=True)
class Board:
    id: BoardId
    label: str
    #: esptool's `--chip`, passed to the sidecar. Named rather than autodetected because both
    #: boards enumerate as 303a:1001, and a named chip makes esptool refuse the wrong board.
    chip: Literal["esp32s3", "esp32c6"]
    #: The checkout directory, for messages the owner reads ("firmware-c6/dist/... missing").
    repo_dir: str
    #: Which `Settings` field holds this board's mount. One field per board rather than one
    #: parent mount: each is a read-only view of exactly one project in the checkout, and the
    #: api never gets the rest of the source tree.
    dir_setting: Literal["firmware_dir", "firmware_c6_dir"]
    app_image: str
    images: dict[str, str]
    #: The images' directory inside that mount. The round 1.75 is the 1.8's own source built a
    #: second way, so it shares the 1.8's mount and `version.txt` and keeps its own images in
    #: `dist-round/` (firmware/README.md "The round board").
    dist: str = "dist"


BOARDS: dict[BoardId, Board] = {
    "s3-amoled-18": Board(
        id="s3-amoled-18",
        label="ESP32-S3 Touch AMOLED 1.8 (jpet)",
        chip="esp32s3",
        repo_dir="firmware",
        dir_setting="firmware_dir",
        app_image=APP_IMAGE,
        images=S3_IMAGES,
    ),
    "s3-amoled-175": Board(
        id="s3-amoled-175",
        label="ESP32-S3 Touch AMOLED 1.75 round (jpet)",
        chip="esp32s3",
        repo_dir="firmware",
        dir_setting="firmware_dir",
        app_image=APP_IMAGE,
        images=S3_IMAGES,
        dist="dist-round",
    ),
    "c6-amoled-216": Board(
        id="c6-amoled-216",
        label="ESP32-C6 Touch AMOLED 2.16 (jpanel)",
        chip="esp32c6",
        repo_dir="firmware-c6",
        dir_setting="firmware_c6_dir",
        app_image=C6_APP_IMAGE,
        images=C6_IMAGES,
    ),
}

SIDECAR_TIMEOUT_S = 600.0

# The network a panel is put on, remembered so a re-flash does not need someone standing at
# the PWA with the password. THIS IS A SECRET AT REST and the only one this surface keeps —
# everything else here (the device token, the CA) is minted or read per request. It lives in
# `app.settings`, owner-only RLS, and it is written ONLY when the owner ticks the box that
# says so. The reason it is worth having: a panel on a bedroom wall that stops working is
# recovered by re-flashing it, and CLAUDE.md #10 means that must not require a phone and a
# retyped password (ROOM_ENDPOINT_PLAN.md §10.4k).
WIFI_KEY = ENDPOINT_WIFI_KEY


def _store(request: Request) -> SqlSettingsStore:
    return SqlSettingsStore(request.app.state.session_maker)


async def remembered_wifi(request: Request, ctx: SessionContext) -> tuple[str, str]:
    """The stored network, or ("", "") when the owner has never asked this box to keep one."""
    row = await _store(request).get(ctx, WIFI_KEY)
    if not isinstance(row, dict):
        return "", ""
    return str(row.get("ssid") or ""), str(row.get("password") or "")


# Caddy's internal-CA root, as the read-only `caddy_data` mount exposes it. A panel needs
# it to validate https://jbrain.local, and reading it here is what stops the owner needing
# the `docker cp` that docs/runbooks/LOCAL_ACCESS.md otherwise requires (CLAUDE.md #10).
# WHERE THE ROOT IS READ FROM, and why there are two paths.
#
# Caddy mints its internal CA as root, into a directory that also holds the CA PRIVATE
# KEY — so that directory is not world-traversable, correctly. This process runs as
# `appuser` (uid 1000) and cannot get to it: measured on the live box, `[Errno 13]
# Permission denied`, with the parent not even listable. The consequence was silent,
# because "" is also what a box with no LAN site returns: every panel was handed the
# PUBLIC hostname and routed its traffic out through Cloudflare and back from three
# meters away.
#
# So the proxy publishes the ROOT — the public half — to a readable path beside it
# (`deploy/proxy-publish-ca.sh`), and that is preferred here. The original path stays as a
# fallback for a box whose proxy has not been rebuilt yet, where this process might still
# be running as root and able to read it.
CADDY_ROOT_PUBLISHED = "/data/caddy/lan-root.crt"
CADDY_ROOT_PATH = "/data/caddy/caddy/pki/authorities/local/root.crt"


def _lan_ca() -> str:
    """The box's own root certificate, or "" when this box has no LAN site.

    Empty is a real state rather than a failure: a box reached only through the tunnel has
    a publicly-trusted certificate and no internal CA to distribute. The panel is told so
    by getting no `ca` key, and a flash against a tunnel URL still works.

    It is ALSO what an unreadable file returns, which is why `GET /api/debug/endpoint/address`
    exists — the two states are indistinguishable here and need completely different fixes.
    """
    for path in (CADDY_ROOT_PUBLISHED, CADDY_ROOT_PATH):
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        if "BEGIN CERTIFICATE" in text:
            return text
    return ""


def _sidecar(settings: SettingsDep) -> str:
    base = settings.endpoint_url.strip().rstrip("/")
    if not base:
        # Not an error the owner caused, and not the normal state either: the flasher is
        # stock stack, so an empty URL means someone deliberately blanked it. Saying which
        # setting is more use than a 500.
        raise HTTPException(
            status_code=503,
            detail="No panel flasher on this box — JBRAIN_ENDPOINT_URL is empty.",
        )
    return base


class PortOut(BaseModel):
    device: str
    label: str
    is_espressif: bool
    # A Raspberry Pi device: the GrowBot's Pico, which is flashed from the GrowBot screen
    # rather than here (api/growbot_flash.py). Absent from an older sidecar, hence the default.
    is_pico: bool = False


class PortsOut(BaseModel):
    ports: list[PortOut]
    # Separate from an empty list because they mean different things to the owner: no
    # flasher is a configuration answer, no ports is a "did you plug it in" answer.
    flasher: bool = True
    # A Pico sits in its USB bootloader (no tty, so not in `ports`): a GrowBot waiting for
    # MicroPython, which the Endpoints board points at the GrowBot screen.
    pico_boot: bool = False


@router.get("/ports")
async def list_ports(_owner: OwnerDep, settings: SettingsDep) -> PortsOut:
    """What the box can see on USB right now.

    The first thing worth running after plugging a panel in, and the only way to tell a
    panel that is not enumerating from a container that cannot see it.
    """
    base = _sidecar(settings)
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            resp = await client.get(f"{base}/ports")
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise HTTPException(status_code=502, detail=f"flasher unreachable: {exc}") from exc
    found = resp.json()
    return PortsOut(
        ports=[PortOut(**p) for p in found.get("ports", [])],
        pico_boot=bool(found.get("pico_boot")),
    )


class FirmwareOut(BaseModel):
    version: str
    url: str


# WHERE THE FIRMWARE COMES FROM: this box's own checkout, at `firmware/dist/` (and, for the C6
# board, `firmware-c6/dist/`; for the round 1.75, `firmware/dist-round/`), mounted read-only at
# /firmware and /firmware-c6. Not from a
# GitHub release.
#
# It used to be a release, and the release was the whole problem. api.github.com for the
# release JSON, github.com for each asset, a signed CDN host after that, a SHA256SUMS
# parse, a copy into the BlobStore, and a "sync firmware" button the owner had to know to
# press first — three hosts this box otherwise never talks to, standing between a plugged-in
# board and the button next to it. The first real flash died on one of them: a DNS lookup
# returned no address and the owner got "Request failed: 500".
#
# None of it was needed. The box already pulls this entire repository from main on every
# update (deploy/update-inner.sh: `git fetch` + `reset --hard`), over a path that is proven
# to work here because everything else on the box arrives through it, and it builds the api
# image out of that same tree. So the flashable firmware is simply the firmware in the
# checkout the box is running. No second channel, no credential, no network at all at flash
# time, and nothing to press: bump `firmware/version.txt`, commit the rebuilt images, and a
# panel gets them on the next update the way every other part of this box does.
#
# The price is ~1 MB of built images in git per firmware version. That is the honest cost of
# a box needing no route to a CDN to flash a board plugged into its own USB port, and
# `.github/workflows/firmware.yml` proves the committed bytes are what this source builds.


def _board_dir(settings: Settings, board: Board) -> Path:
    return Path(cast(str, getattr(settings, board.dir_setting)))


def _dist(settings: Settings, board: Board) -> Path:
    return _board_dir(settings, board) / board.dist


def _firmware_version(settings: Settings, board: Board = BOARDS[DEFAULT_BOARD]) -> str | None:
    """The version in the checkout, or None when there is no firmware mounted at all."""
    try:
        text = (_board_dir(settings, board) / "version.txt").read_text(encoding="utf-8")
    except OSError:
        return None
    return text.strip() or None


def _expected_digests(settings: Settings, board: Board) -> dict[str, str]:
    """`dist/SHA256SUMS` as image name -> digest, or empty when it is absent."""
    digests: dict[str, str] = {}
    try:
        text = (_dist(settings, board) / "SHA256SUMS").read_text(encoding="utf-8")
    except OSError:
        return digests
    for line in text.splitlines():
        parts = line.split()
        if len(parts) == 2:
            digests[parts[1].lstrip("*./").rsplit("/", 1)[-1]] = parts[0].lower()
    return digests


def _image(settings: Settings, name: str, board: Board) -> bytes:
    """One built image off the mount, checked against `dist/SHA256SUMS`.

    The bytes come out of a git checkout rather than off a network, so this is not guarding
    against a hostile response — it guards a half-finished update or a stale `dist/` sitting
    beside a newer `version.txt`. Worth the two lines anyway: a truncated image that flashes
    is worse than one that refuses, because the board it lands on has no cable attached to
    it once it is in a bedroom.
    """
    try:
        data = (_dist(settings, board) / name).read_bytes()
    except OSError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"This box has no firmware to flash — {board.repo_dir}/{board.dist}/{name} is "
                "missing from its checkout. Run Ops -> Update to pull the current main, then try "
                "again."
            ),
        ) from exc
    want = _expected_digests(settings, board).get(name)
    if want and hashlib.sha256(data).hexdigest() != want:
        raise HTTPException(
            status_code=500,
            detail=(
                f"{name} does not match {board.repo_dir}/{board.dist}/SHA256SUMS — "
                "refusing to flash it"
            ),
        )
    return data


class BoardOut(BaseModel):
    id: str
    label: str
    chip: str
    #: None when this box's checkout has no firmware for the board at all.
    version: str | None
    #: Every image the flash needs is present. Presence only, not the checksum — that is
    #: still checked, image by image, at flash time; this is the picker's "can I press it".
    ready: bool


@router.get("/boards")
async def list_boards(_owner: OwnerDep, settings: SettingsDep) -> list[BoardOut]:
    """The kinds of panel this box can flash, and what firmware it holds for each.

    For the PWA's Flash tab: pick a board, see whether its firmware is here. Read fresh on
    every call, like the manifest, so an `Ops -> Update` that lands a build is visible at once.
    """
    out: list[BoardOut] = []
    for board in BOARDS.values():
        version = _firmware_version(settings, board)
        dist = _dist(settings, board)
        ready = version is not None and all((dist / n).is_file() for n in board.images)
        out.append(
            BoardOut(id=board.id, label=board.label, chip=board.chip, version=version, ready=ready)
        )
    return out


# THE MANIFEST IS PER BOARD, CHOSEN BY THE PANEL ASKING (`?board=`), NOT BY A RECORD OF WHAT
# WAS FLASHED. The alternative — a board column on the device's subject, written at flash
# time — would be a migration, an RLS policy and a second fact that can disagree with the
# first: a panel re-flashed from another tool, or flashed before the column existed, would be
# served whatever the row guessed. The firmware is the one party that KNOWS what chip it is
# running on, so it says so. Absent means the S3, which is what every panel built before
# this sends. And a panel that asks for the wrong board is still not bricked:
# `esp_https_ota` checks the image's chip id and refuses an image built for another chip.


@router.get("/firmware")
async def firmware_manifest(
    principal: PanelDep,
    request: Request,
    settings: SettingsDep,
    board: BoardId = DEFAULT_BOARD,
) -> FirmwareOut:
    """What a panel should be running — the one route a flashed panel itself calls.

    Reaching this is the health signal the firmware's rollback gate turns on, so it is
    deliberately cheap and says nothing about this box beyond a version and a URL.

    `PanelDep`, not `PrincipalDep`: the latter reads the owner's session cookie and nothing
    else, so the `device_key` half of this route's contract was unreachable and every panel
    poll 401'd. See its docstring — the kind check that used to sit here was dead code.
    """
    spec = BOARDS[board]
    version = _firmware_version(settings, spec)
    if version is None:
        raise HTTPException(
            status_code=503,
            detail=(
                f"This box has no {spec.repo_dir} firmware in its checkout. Run Ops -> Update "
                "to pull the current main."
            ),
        )
    # The S3's URL stays byte-identical to the one every panel on a wall already fetches;
    # any other board's carries its id, so the panel follows the URL as given and never has
    # to know the image route takes a parameter at all.
    url = f"{_public_base(request)}/endpoint/firmware/bin"
    if board != DEFAULT_BOARD:
        url += f"?board={board}"
    out = FirmwareOut(version=version, url=url)
    # The ONLY window onto a panel's update decision from where the owner sits. A panel that
    # polls happily and never updates is indistinguishable, in an access log, from one that
    # is correctly up to date — and the two have completely different fixes. The `url` is
    # here because it is DERIVED (from this request's own base), so it is the field most
    # able to be quietly wrong: a manifest the panel can read pointing at an image it cannot
    # fetch fails inside the firmware, where nothing on this box can see it.
    log.info(
        "endpoint.manifest_served",
        version=out.version,
        url=out.url,
        board=board,
        principal=principal.kind,
        host=request.headers.get("host", ""),
    )
    return out


@router.get("/firmware/bin")
async def firmware_image(
    principal: PanelDep, settings: SettingsDep, board: BoardId = DEFAULT_BOARD
) -> Response:
    """The app image itself: the URL the manifest hands a panel, and so the OTA download.

    This had no implementation before. The manifest advertised the path and nothing served
    it, so the first OTA any panel attempted would have 404'd — invisible until now only
    because no panel had ever got far enough to attempt one.
    """
    spec = BOARDS[board]
    image = _image(settings, spec.app_image, spec)
    log.info(
        "endpoint.image_served",
        bytes=len(image),
        board=board,
        version=_firmware_version(settings, spec),
        principal=principal.kind,
    )
    return Response(
        content=image,
        media_type="application/octet-stream",
        headers={"Cache-Control": "no-store"},
    )


def _public_base(request: Request) -> str:
    """The address the OWNER reached this box at, as a PANEL has to be able to use it.

    ALWAYS https, and the word "always" is doing real work. `request.base_url` reports the
    scheme of the hop that reached uvicorn, which is plain HTTP: Caddy runs in Cloudflare
    Tunnel mode, where its own site address is `http://<domain>` and TLS terminates at the
    edge, and uvicorn is not told to trust `X-Forwarded-Proto` from a container address.
    So the honest-looking answer is the wrong one, in two ways that both shipped:

    - `esp_https_ota` refuses a plain-HTTP URL outright, so EVERY over-the-air update
      failed instantly, silently, on the panel, forever (ROOM_ENDPOINT_PLAN.md §10.4h).
    - the same value is written into a panel's NVS at flash time as the address it calls
      home on, so a unit polled the box over http and put its bearer token on the wire in
      the clear.

    `X-Forwarded-Proto` is NOT consulted, which was the first attempt at this fix and was
    wrong in the same way for one hop further out. A forwarded scheme describes the hop
    that set it, not the client's connection: in tunnel mode Caddy receives the request
    from `cloudflared` over plain HTTP and says so, accurately, while the panel's actual
    connection to Cloudflare's edge was TLS all along. Believing that header re-emitted
    `http://` verbatim and the OTA stayed broken through a deploy.

    So: https, unconditionally. Every way into this box is TLS — the LAN site Caddy mints
    a certificate for, and the edge in front of the tunnel — and there is no supported
    deployment where handing a panel `http://` is right. Only the scheme is replaced;
    rewriting the host would send a panel somewhere nobody asked for.
    """
    return str(httpx.URL(str(request.base_url)).copy_with(scheme="https")).rstrip("/") + "/api"


def _panel_base(request: Request, settings: Settings) -> tuple[str, str]:
    """Where a panel should look for the box, and which certificate to trust there.

    NOT simply the owner's own address, which is what this used to be and was wrong in a
    way that had no symptom but silence. A panel sits on the same LAN as the box; handing
    it whatever host the owner's browser happened to be on sends every frame out through
    the tunnel and back — and worse, a panel told a PUBLIC hostname while being handed the
    box's INTERNAL root fails TLS on every request forever, having joined Wi-Fi perfectly.

    So the two travel together or not at all:

    - LAN address configured AND its root readable -> `https://jbrain.local/api` + that
      root. Pinning one certificate beats trusting ~150 public CAs, and it costs nothing
      here.
    - otherwise -> the owner's address + no root, and the firmware validates against the
      public bundle it now carries.
    """
    lan = settings.lan_addr.strip().rstrip("/")
    ca = _lan_ca()
    if lan and ca:
        return f"{lan}/api", ca
    return _public_base(request), ""


# A watch runs until it is stopped, so the ceiling is high and the sidecar enforces its
# own (monitor.MAX_SECONDS). This only has to outlast the request.
MONITOR_TIMEOUT_S = 960.0


class TelemetryIn(BaseModel):
    """What a panel says about itself, unprompted.

    Deliberately a flat bag of short strings and ints rather than a schema per diagnostic.
    What a panel needs to report changes with whatever is being chased that week, and a
    migration per question would mean the question does not get asked.
    """

    version: str
    uptime_ms: int
    reset_reason: str = ""
    # The ES8311's ALC register before and after the firmware cleared it — "f8-78 off",
    # "78 already-off", "REFUSED". It answers whether the codec's own automatic gain was
    # railing the microphone after a beep, and it is here rather than only in a console log
    # because a panel in its real place is on a charger, not a cable.
    alc: str = ""
    # Frames that reached the glass and frames that did not. A screen that has stopped
    # drawing cannot say so on a channel that needs someone standing next to it.
    blit_ok: int = 0
    blit_fail: int = 0
    boot_btn: int = 0
    # How many of the panel's phrases the speech model ACCEPTED, and how many it refused —
    # and, when it refused any, which ones.
    #
    # The owner, on the twins: *"burp has been on there. It never actually activates them.
    # The kids say the word — like the code word is wrong."* The panel has counted this since
    # bring-up and said so only to a serial console, on a device that has been on a plain
    # charger since the day it went in a bedroom. A phrase the model will not take is silently
    # absent from the vocabulary, and from the room that is indistinguishable from a broken
    # microphone; the count says the panel is deaf to something and the names say to what.
    # `vocab_ok` of 0 from firmware too old to report it, so a zero here is "unknown", not
    # "nothing worked".
    vocab_ok: int = 0
    vocab_bad: int = 0
    vocab_refused: list[str] = Field(default_factory=list)
    # The last few things the recognizer resolved: [phrase, confidence 0-100, did it fire].
    # `speech.c` has computed this on every decode since bring-up and printed it to a console
    # the panel does not have — and its own comment says the confidence floor that would stop
    # "turn red" firing `jump up` at p=0.19 cannot be chosen until a CORRECT decode's score is
    # known on this hardware. This is that measurement, finally leaving the device.
    # EVERY ARITY, AND THE UNION IS THE ROLLOUT. 0.2.91 added a fourth field — how many times
    # the same decode repeated in a row — and 0.3.10 a fifth, the decoder's RAW phoneme string,
    # which is the only way to tell "the microphone never carried it" from "it was heard as
    # something else". During an OTA one panel is on the old firmware while the other is on the
    # new. A model that took only the newest shape would 422 the older panel's telemetry, and a
    # 422 is a FAILED report: the crash ring it was carrying would be kept rather than cleared,
    # and the reading would simply never arrive. Accepting all three is what makes a fleet
    # upgradable one panel at a time.
    #
    # THE FIFTH WAS MISSED WHEN IT LANDED, and only CI caught it, from the test that reads both
    # `main.c` and this model. 0.3.10 widened the firmware's format string without widening
    # this, so every report from an upgraded panel would have 422'd — losing the very
    # measurement that change exists to take, and looking from here like a panel with nothing
    # to say. That is the failure this union's first paragraph describes, arriving by the one
    # route it did not anticipate: not an old panel against a new box, but a new panel against
    # a box nobody had updated.
    heard: list[
        tuple[str, int, int] | tuple[str, int, int, int] | tuple[str, int, int, int, str]
    ] = Field(default_factory=list)
    # The largest free INTERNAL DMA block. `free_heap` above is the total, and the total is
    # exactly the number that cannot tell 60 KB free-and-contiguous from 60 KB
    # free-and-fragmented — which is the difference between a panel that draws and one where
    # every blit fails. This reading has explained that fault twice and both times it took a
    # host toolchain to read it.
    int_largest: int = 0
    #: Total free INTERNAL heap. The number every argument about whether another TLS session
    #: fits actually needed, and the one nobody had: `free_heap` is MALLOC_CAP_DEFAULT, which
    #: on the panel's build includes PSRAM and so reads in the megabytes. Added to the firmware
    #: in 0.3.21 and — for one release — silently dropped here, because a field the panel sends
    #: that this model does not declare is discarded without a word. That is the same shape as
    #: `tap`, which was sent for months into a model that ignored it.
    int_free: int = 0
    #: How many nudges this panel accepted, and how many its rate limit absorbed
    #: (`jbrain.api.nudge`). Reported because a push path that quietly stopped working looks
    #: exactly like a quiet house — the same distinction the render heartbeat exists for.
    nudges: int = 0
    nudge_drop: int = 0
    #: Whether the panel is holding its push stream open right now, and what it has carried.
    #: `push_drops` is the one to watch: a channel that reconnects all day is working in the
    #: sense that messages arrive, and failing in the sense that it is paying a TLS handshake
    #: for every reconnection on a board where handshakes are the expensive thing.
    push: bool = False
    push_events: int = 0
    push_drops: int = 0
    #: The low-water mark of free INTERNAL heap since boot (`heap_caps_get_minimum_free_size`),
    #: and the largest free internal 8-bit block right now. `int_free` is a snapshot taken
    #: while nothing is happening; a TLS handshake that did not fit happened at the bottom of a
    #: dip, and `int_min` is the only number that remembers how deep the dip went. `int_big` is
    #: the block mbedTLS actually allocates from (internal, 8-bit, NOT DMA-capable), which
    #: `int_largest` — internal DMA — never described.
    int_min: int = 0
    int_big: int = 0
    #: The panel's single socket (`jbrain.api.panel_ws`, firmware `link.c`): "ws" when it is
    #: carrying everything, "http" when the panel fell back to one-request-per-connection
    #: because the socket would not come up, "down" while it is reconnecting, "" from firmware
    #: that predates it. `ws_err` is the last REAL reason a connection failed — the esp-tls
    #: code, the socket errno and the handshake status — where "connect" said nothing.
    ws: str = ""
    ws_err: str = ""
    ws_connects: int = 0
    ws_drops: int = 0
    # What the codec last ACCEPTED, "90/36" — or "90!/36" when it refused the volume. Both
    # setters used to run with their returns dropped under a log line asserting success, on
    # the one path the owner drives remotely.
    levels: str = ""
    # Monotonic, unlike `blit_ok`/`blit_fail`, which are reset on recovery and therefore
    # report a panel that failed 249 blits and self-healed as one that never faltered.
    # `meter_fail` is its own transfer and reached no counter at all: the meter redraws at
    # 25 Hz against the face's 5, so it is the more frequent blit on this bus by five to one.
    blit_fail_total: int = 0
    blit_recov: int = 0
    meter_fail: int = 0
    # `wifi_err_reason_t` and how many times the link has dropped since boot. 201 (out of
    # range / SSID gone), 15 (wrong password) and 8 (the router kicked it) are three different
    # repairs; a panel that reconnects before its next report used to look perfectly healthy.
    wifi_reason: int = 0
    wifi_drops: int = 0
    # Why an update would not install, and how many have failed. A panel that CANNOT install
    # retries every fifteen minutes forever reporting the old version, which from here is
    # indistinguishable from a panel nobody offered an update to.
    ota_err: str = ""
    ota_tries: int = 0
    # WHY THE PANEL'S SETTINGS FETCH LAST FAILED, AND HOW MANY HAVE FAILED SINCE BOOT.
    #
    # Every knob rides one fetch — volume, the appearance, the report-now counter — so a single
    # silent failure stalls all of them, and it fails ON THE PANEL, where this box's access log
    # cannot see it: the log shows only the requests that arrived. Measured 2026-09-27, that is
    # exactly what had happened, and the symptom the owner reported was a volume slider that
    # did nothing.
    #
    # DECLARED HERE OR IT IS NOT STORED. The route keeps `model_dump()`, not the raw body, so a
    # field the firmware sends and this model does not name is dropped without a word — which
    # would make the diagnostic invisible in precisely the way it was added to prevent.
    set_err: str = ""
    set_fails: int = 0
    # HOW LONG AGO THAT LAST FAILURE WAS, and it is what makes a reason worth keeping.
    #
    # The panel used to CLEAR `set_err` on every success, so that what arrived described the
    # current state rather than the worst thing that ever happened. Sound reasoning, and it made
    # the field useless: a report only goes out at the end of a cycle, right after a fetch that
    # succeeded, so the string was empty in every report any panel has ever sent. On 2026-09-29,
    # with the fetch failing for an hour, Tamsin's panel reported `set_fails: 3, set_err: ""`.
    #
    # So the name survives now and the AGE says whether it is current — the question clearing was
    # trying to answer, asked the one way that does not destroy the answer.
    set_ago_s: int = 0
    # THE SAME THREE FOR THE OTHER TWO PATHS THAT TALK TO THIS BOX, because the interesting part is
    # the DIFFERENCE between them. `poll` is `GET /jpanel/waiting` on the panel's jpanel task;
    # `talk` is `POST /endpoint/converse`, the one a child is standing in front of.
    #
    # On 2026-09-29 the settings fetch failed for an hour while the poll, on a different task, kept
    # succeeding against this same box — and that split is what ruled out the network and pointed
    # at the panel. One row says something is wrong; three rows say where.
    poll_err: str = ""
    poll_fails: int = 0
    poll_ago_s: int = 0
    talk_err: str = ""
    talk_fails: int = 0
    talk_ago_s: int = 0
    # `POST /jpanel/send` — a child's recorded message to her father or her sister, and THE ONE
    # WHERE FAILING SILENTLY COSTS THE MOST. The other paths fail and something is late or
    # unanswered; this one fails and a message a four-year-old recorded for somebody is gone.
    #
    # The owner: *"sometimes when we're in the menu for playback and they hit the green reply
    # button and record a message, it doesn't actually get sent and doesn't show up in my inbox
    # on the pwa."* Every send that REACHED this box in that window succeeded, so the failures
    # never arrived — which means the panel's own count is the only possible record of them.
    send_err: str = ""
    send_fails: int = 0
    send_ago_s: int = 0
    # EVERY RED DASH. The owner: *"anytime we get a red – I want you to make sure that it's
    # logged, so we can make sure and resolve it in the future."*
    #
    # The dash is the one failure a child actually SEES, and it had two causes of which only one
    # left a trace. `talk_err` above covers the branch where the request failed. The other is the
    # panel giving up: `TALK_TIMEOUT_MS` passes with no answer, the dash is drawn, and the request
    # may still be in flight and eventually succeed. Nothing recorded that anywhere, so the
    # commonest shape of "it didn't work" was the one with no evidence.
    #
    # `dash_err` is which of the two — `net` (the reason is in the talk row) or `timeout` (there
    # is no talk row, which is exactly why this is counted separately).
    dashes: int = 0
    dash_err: str = ""
    dash_ago_s: int = 0
    # SECONDS SINCE THE PANEL LAST REACHED THIS BOX BY ANY PATH — the single number that would have
    # answered the whole of 2026-09-29 at a glance, where the access log needed line-by-line
    # reading to show the same thing.
    #
    # -1 MEANS NEVER, not "just now". A panel that has never once reached its box is a different
    # fault from one that has gone quiet, and a zero would read as the healthiest possible answer.
    box_quiet_s: int = -1
    # HOW MANY TIMES THE PANEL HAS STOPPED BELIEVING ITS OWN RADIO AND RE-JOINED.
    #
    # `joined` was set once at boot and never cleared, so the firmware's Wi-Fi retry could only
    # ever run on a panel that failed to join in the FIRST place — not on one whose link went
    # half-open later, which is the case that happens. Tamsin's panel was silent from 04:24 on
    # 2026-09-29 for eight and a half hours having reported `wifi_drops: 0`: not one disconnect
    # event the whole time, because the radio's own view was that everything was fine.
    #
    # Reported because a recovery that fires silently cannot be told from one that never fires.
    # A panel showing a handful an hour has a link problem that wants a router, not firmware.
    relinks: int = 0
    # WHETHER THE LAST MESSAGE WAS ACTUALLY HEARD, which this box cannot otherwise tell.
    #
    # The owner, on 0.3.32: *"I click the notification and then playback menu pulls up. But then
    # [it] only stay[s] for about a half second before going back to the big blue notification and
    # it doesn't play."* This box's record of that message was `GET /next` 200 followed by
    # `POST /played` 204 — the bytes served, the digest verified by the panel, the message
    # acknowledged. Which is also exactly what a message that played perfectly looks like.
    #
    # The acknowledgment watches the panel's audio ring rather than its speaker, and that is the
    # right design — a panel that loses power mid-message must keep the message — but it makes
    # "the ring drained" and "a child heard it" one event when they are two.
    #
    # `msg_bytes` AND `msg_ms` ARE A PAIR AND NEITHER MEANS ANYTHING ALONE. The ring is 16-bit
    # mono at 16 kHz — 32 bytes to the millisecond — so a report whose `msg_ms` is a small
    # fraction of `msg_bytes / 32` is a message this box believes was delivered and nobody heard.
    msg_bytes: int = 0
    msg_ms: int = 0
    msg_ok: int = 0
    msg_bad: int = 0
    msg_err: str = ""
    # THE LONGEST A FETCH HAS HAD TO WAIT FOR THE SPEAKER TO GO QUIET.
    #
    # A press on the notice plays a cue first — the finger gets an answer before the message
    # arrives — and the fetch that follows crosses a task boundary, so the speaker can still be
    # busy when it lands. That used to abandon the message with one log line to a console nobody
    # has, and the owner saw it as *"[it looks] like it's going to play and only stays about one
    # second before it disappears again ... if I long press it seems to work a little bit
    # better."* A message should not depend on how long a four-year-old holds their finger.
    #
    # Reported because "it works now" and "it works now BECAUSE we wait" are different facts, and
    # only the second one says the wait is load-bearing. Zero means this panel never raced a cue.
    msg_waited_ms: int = 0
    # Where the last touch landed and which zone it resolved to: [x, y, zone].
    #
    # THE PANEL HAS BEEN SENDING THIS ALL ALONG and nothing declared it, so pydantic dropped
    # it on the floor of every report — the panel spending the bytes, the box discarding them,
    # and no side of it able to notice. It is the reading that separates "the glass is dead"
    # from "the glass works and the rotation maths puts the finger somewhere else", which is a
    # fault this panel has actually had.
    tap: list[int] = Field(default_factory=list)
    # WHETHER THE SWIPE GESTURE EXISTS ON THIS HARDWARE AT ALL, which is the same class of question
    # as `tap` above and has the same answer: measure it rather than reason about it.
    #
    # A child can swipe left and right to change which waiting message the panel is about, and the
    # gesture rests on the CST820 reporting a LIVE coordinate while a finger MOVES. The firmware
    # reads that controller through five bytes of one register and has no datasheet-verified answer
    # to whether it tracks or only latches a point per touch. If it only latches, every drag
    # measures zero, the gesture silently does not exist, and from a desk that is indistinguishable
    # from a child not swiping far enough.
    #
    # `swipes` stuck at 0 while the owner says he swiped means the controller does not track.
    # `swipe_dx` is how far the last recognized one traveled, so a count that rises says the
    # threshold is the only thing left to tune. `msg_sel` is which queued message is selected right
    # now — the state the gesture exists to move, and the one thing a photo of the glass cannot
    # distinguish from a redraw.
    swipes: int = 0
    swipe_dx: int = 0
    msg_sel: int = 0
    # Which of the three callers of `esp_restart()` it was — "blit-heal" (a real fault),
    # "gesture" (a four-year-old), "ota-park" (routine). All three arrive as
    # `reset_reason: "sw(3)"` and two of them also share `crash_phase: 9`.
    restart_why: str = ""
    # Whether the panel got a real HARDWARE reset before the display was brought up. The
    # CO5300's reset line hangs off the TCA9554 expander and no build before 0.2.86 ever drove
    # it, so the controller only ever saw a SOFTWARE reset — a command down the same QSPI bus
    # it was already wedged on. False here means this boot initialized the panel the old way
    # (the expander did not answer), which is the state the post-OTA black screen lives in, so
    # a dark panel reporting `panel_reset: false` and one reporting `true` are different bugs.
    panel_reset: bool = False
    # "awake", "dim" or "dark": which stage of the screen sleep the panel is in. A sleeping
    # screen stops blitting deliberately, so `blit_ok` stops climbing — the exact signature of
    # the stalled render task that took a photograph from the owner to diagnose. Without this
    # field the two reports are identical, and the owner has no terminal to tell them apart
    # with (CLAUDE.md #10). Empty means firmware too old to say.
    screen: str = ""
    free_heap: int = 0
    free_psram: int = 0
    # Loudest microphone sample since the panel's last report, 0..32767. Zero across several
    # reports while someone is talking near it means the capture path is dead — which a
    # meter drawn on the panel shows to whoever is standing there, and this shows to whoever
    # is not.
    mic_peak: int = 0
    # Words of stack the panel's render task has never touched, smallest seen since boot. A
    # shrinking number is a panic that has not happened yet; zero means the field is from
    # firmware too old to report it.
    stack_free: int = 0
    # The render loop stage reached just before the last restart, or -1 on a cold boot. A
    # panic prints its backtrace to a console this panel does not have, so this is the
    # substitute: not a line number, but the difference between "somewhere in the firmware"
    # and "in the I2S read".
    crash_phase: int = 0
    # Raw accelerometer counts [x, y, z] at +/-4 g, so 1 g is about 8192. Deliberately raw:
    # which axis points where on this board is not documented anywhere, and a number the
    # firmware has already interpreted cannot answer that. All zeros means the part did not
    # answer, which is its own reading.
    accel: list[int] = []
    # Hex, one sample per entry, oldest first. Empty on a cold boot, which is itself the
    # answer to "did anything survive the restart".
    pmu_history: list[str] = []
    # The AXP2101's own record of why it last powered the board on (register 0x20) and off
    # (0x21), as the hex byte the panel read at boot (firmware 0.4.20). To the ESP32 every power
    # loss is `reset_reason: "power(1)"` and wipes the ring above, so this is the only reading
    # that can tell the charger dropping from a sag or the power key. Empty means the PMU did
    # not answer or the firmware is older. Decoded for the log by `power_cause`.
    pwr_on: str = Field(default="", max_length=8)
    pwr_off: str = Field(default="", max_length=8)
    # Its IRQ status registers 0x48-0x4a as "aa bb cc": latched events (charger pulled, power
    # key pressed), never cleared by the panel; what clears them on the chip is not
    # established. Raw.
    pwr_irq: str = Field(default="", max_length=32)
    # WHETHER THE RECOGNIZER STARTED. A panel whose free internal RAM was under the floor when
    # speech came up boots DEAF rather than crash-looping (0.3.39's PHY abort, firmware 0.4.0's
    # `SPEECH_MIN_INTERNAL`) — and a deaf panel cannot send, because a recording only learns she
    # spoke from the recognizer. That has to be a fault the owner can see without a cable, so it
    # is reported. None from firmware older than 0.4.0, which is "unknown", not "deaf".
    speech_ok: bool | None = None
    # VOICE POST'S OWN COUNTERS (firmware 0.4.0, plan §7.7): one object of FLAT INTEGER keys —
    # `ack_owed`, `ack_retries`, `no_refund`, `returned`, `lease_refusals`, `snapshot_retries`,
    # `post_failed`, `late_outcome`, `cue_expired`, `jpanel_stack_free`, `sm_violations`,
    # `wd_engine`, `wd_arbiter`, `wd_disarmed`. Deliberately loose here: a key the box does not
    # know yet must not 422 the report, because a 422 is a FAILED report and this is the panel's
    # only no-terminal diagnostic. Anything nested or non-integer still fails, which is the
    # contract the firmware is pinned to (`test_jp_keys_from_main_c_validate_against_telemetry_in`).
    jp: dict[str, int] | None = None
    note: str = ""
    # THE BATTERY, from the AXP2101's fuel gauge (owner, 2026-12-25: *"when a panel checks in,
    # can we have it report its battery life now"*). -1 means the panel cannot measure one: no
    # cell on the connector, or a PMU that did not answer. None means firmware too old to say.
    # Both read as "no level" from here, never as an empty battery. Unbounded on purpose: a 422
    # is a FAILED report, so an out-of-range level is dropped by `battery()`, not refused.
    batt_pct: int | None = None
    batt_chg: bool | None = None

    def battery(self) -> tuple[int, bool] | None:
        """The level and whether it is charging, or None when the report carried no reading."""
        if self.batt_pct is None or not 0 <= self.batt_pct <= 100:
            return None
        return self.batt_pct, bool(self.batt_chg)


# AXP2101 power-on (0x20) and power-off (0x21) source bits, after XPowersLib's per-bit helpers;
# the firmware's `pmu.c` carries the same table.
_PWR_ON_BITS = ("power_key", "irq_pin", "vbus_in", "battery_charged", "battery_in", "en_high")
_PWR_OFF_BITS = (
    "power_key_held",
    "software",
    "en_low",
    "vsys_under_voltage",
    "vbus_over_voltage",
    "dcdc_under_voltage",
    "dcdc_over_voltage",
    "over_temperature",
)


_HEX_BYTE = re.compile(r"[0-9a-fA-F]{2}")


def power_cause(bits: tuple[str, ...], raw: str) -> list[str]:
    """The names of the bits set in one of the panel's PMU cause bytes. A byte that is not hex
    comes back as itself, so a malformed report is still visible rather than silently empty;
    zero is `none`, which for 0x21 means the PMU itself lost power and started fresh."""
    if not _HEX_BYTE.fullmatch(raw):
        return [raw] if raw else []
    value = int(raw, 16)
    if value == 0:
        return ["none"]
    named = [name for i, name in enumerate(bits) if value >> i & 1]
    unnamed = value >> len(bits)
    return named + ([f"bits_{unnamed << len(bits):#04x}"] if unnamed else [])


@router.post("/telemetry", status_code=204)
async def telemetry(principal: PanelDep, request: Request, body: TelemetryIn) -> Response:
    """A panel reporting its own state, because every other channel either lies or resets it.

    THIS EXISTS BECAUSE THE INSTRUMENTS WERE THE PROBLEM. The display fault took six firmware
    releases partly because the panel could only be questioned two ways, and both were
    broken: reading the controller's registers over QSPI returns zeros that look exactly like
    a diagnosis, and opening the USB console resets the chip before the fault can be seen, so
    every console log was of a freshly-rebooted panel rather than of the thing being chased.

    It is also what CLAUDE.md #10 requires. A panel that can only be diagnosed with a cable
    is not a room endpoint, it is a bench unit — and the owner moving one to a plain USB
    charger, which is the whole premise, must not cost the ability to see what it is doing.

    THE LOG IS STILL WHERE THE DETAIL LIVES, and the latest report is now also KEPT — one
    row per panel, upserted, in `app.endpoint_status`. This route used to store nothing, on
    the argument that a table would be a schema to migrate every time the question changes.
    That objection was right and is answered by holding the report as `jsonb`; the premise
    underneath it was not. It assumed a human reading a log, and **the owner has no terminal**
    (CLAUDE.md #10) — so "is her panel alive, and did the update land" was a question only a
    shell could answer, which is what "just your update only has 0.2.88" cost on a panel that
    had in fact updated forty minutes earlier. `GET /status` is the answer from a phone.

    A FAILED SAVE MUST NOT FAIL THE REPORT. A 500 here is a *failed* telemetry from the
    panel's side: it keeps its crash ring rather than clearing it, and retries the whole body
    on the next cycle. The log line above has already been written by then, so the reading is
    not lost — only the snapshot is — and a panel that cannot reach the box's disk is exactly
    the panel whose report is most worth having.

    `pmu_history` is passed through as the panel spelled it, because the point is to see
    exactly what the registers held.
    """
    log.info(
        "endpoint.telemetry",
        principal=principal.kind,
        version=body.version,
        uptime_s=body.uptime_ms // 1000,
        reset_reason=body.reset_reason,
        free_heap=body.free_heap,
        free_psram=body.free_psram,
        mic_peak=body.mic_peak,
        accel=body.accel,
        stack_free=body.stack_free,
        crash_phase=body.crash_phase,
        alc=body.alc,
        blit_ok=body.blit_ok,
        blit_fail=body.blit_fail,
        boot_btn=body.boot_btn,
        vocab_ok=body.vocab_ok,
        vocab_bad=body.vocab_bad,
        int_largest=body.int_largest,
        int_free=body.int_free,
        nudges=body.nudges,
        nudge_drop=body.nudge_drop,
        push=body.push,
        push_events=body.push_events,
        push_drops=body.push_drops,
        int_min=body.int_min,
        int_big=body.int_big,
        **(
            {
                "ws": body.ws,
                "ws_connects": body.ws_connects,
                "ws_drops": body.ws_drops,
                **({"ws_err": body.ws_err} if body.ws_err else {}),
            }
            if body.ws
            else {}
        ),
        levels=body.levels,
        blit_fail_total=body.blit_fail_total,
        blit_recov=body.blit_recov,
        meter_fail=body.meter_fail,
        wifi_reason=body.wifi_reason,
        wifi_drops=body.wifi_drops,
        restart_why=body.restart_why,
        tap=body.tap,
        # WHICH MESSAGE IS SELECTED, ALWAYS; THE SWIPE COUNTERS ONLY ONCE THERE ARE ANY. A zero on
        # every healthy report is how a log stops being read — and the first non-zero `swipes` is
        # the answer to whether this hardware reports a moving finger at all, which is worth
        # noticing on the report that carries it.
        msg_sel=body.msg_sel,
        **({"swipes": body.swipes, "swipe_dx": body.swipe_dx} if body.swipes else {}),
        panel_reset=body.panel_reset,
        screen=body.screen,
        # Only when there is something to say. An empty key on every report for fifteen
        # minutes of a healthy panel is how a log stops being read.
        **({"ota_err": body.ota_err, "ota_tries": body.ota_tries} if body.ota_err else {}),
        # Only when something has actually failed; a zero on every healthy report is how a log
        # stops being read.
        # WHAT THE PANEL COULD NOT REACH, logged only when it could not reach something. A healthy
        # panel's report carries none of these keys; a report that carries one is a fault nothing
        # in this box's access log can show, because the request never arrived.
        **(
            {"set_err": body.set_err, "set_fails": body.set_fails, "set_ago_s": body.set_ago_s}
            if body.set_fails
            else {}
        ),
        **(
            {
                "poll_err": body.poll_err,
                "poll_fails": body.poll_fails,
                "poll_ago_s": body.poll_ago_s,
            }
            if body.poll_fails
            else {}
        ),
        **(
            {
                "talk_err": body.talk_err,
                "talk_fails": body.talk_fails,
                "talk_ago_s": body.talk_ago_s,
            }
            if body.talk_fails
            else {}
        ),
        **(
            {
                "send_err": body.send_err,
                "send_fails": body.send_fails,
                "send_ago_s": body.send_ago_s,
            }
            if body.send_fails
            else {}
        ),
        # ALWAYS ONCE THERE HAS BEEN ONE, because the owner asked for every dash to be logged and
        # a key that appears only sometimes is a key nobody trusts to mean anything.
        **(
            {"dashes": body.dashes, "dash_err": body.dash_err, "dash_ago_s": body.dash_ago_s}
            if body.dashes
            else {}
        ),
        # Always, and never suppressed: the healthy value is a small number and it is the one field
        # that says the panel is talking to this box at all. Suppressing it when it looks fine would
        # mean its absence carried the bad news, which is the shape every other key here avoids.
        box_quiet_s=body.box_quiet_s,
        # Only when it has actually happened: on a healthy panel this is 0 forever, and a key
        # that is 0 on every report for a year is how a log stops being read.
        **({"relinks": body.relinks} if body.relinks else {}),
        # Only once a message has been streamed at all, and then always — including the healthy
        # case, because the FINDING here is a ratio and a `msg_ms` that looks fine is half of it.
        **(
            {
                "msg_bytes": body.msg_bytes,
                "msg_ms": body.msg_ms,
                "msg_ok": body.msg_ok,
                "msg_bad": body.msg_bad,
                **({"msg_err": body.msg_err} if body.msg_err else {}),
                **({"msg_waited_ms": body.msg_waited_ms} if body.msg_waited_ms else {}),
            }
            if body.msg_ok or body.msg_bad
            else {}
        ),
        **({"heard": body.heard} if body.heard else {}),
        # Only when there are any: an empty list on every report is noise in a log a human
        # reads, and the counts already say when to look.
        **({"vocab_refused": body.vocab_refused} if body.vocab_refused else {}),
        pmu_history=body.pmu_history,
        # Only from firmware that reads it; the names beside the byte so the log says it.
        **(
            {
                "pwr_on": body.pwr_on,
                "pwr_off": body.pwr_off,
                "pwr_on_why": power_cause(_PWR_ON_BITS, body.pwr_on),
                "pwr_off_why": power_cause(_PWR_OFF_BITS, body.pwr_off),
                "pwr_irq": body.pwr_irq,
            }
            if body.pwr_on or body.pwr_off or body.pwr_irq
            else {}
        ),
        note=body.note,
        **(
            {"batt_pct": body.batt_pct, "batt_chg": body.batt_chg}
            if body.batt_pct is not None
            else {}
        ),
    )
    # `model_dump`, not the raw request: what is stored is what this route's model accepted,
    # so a panel cannot grow the row with fields nobody declared.
    try:
        async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as session:
            await session.execute(
                text(
                    """
                    INSERT INTO app.endpoint_status (principal_id, reported_at, version, report)
                    VALUES (CAST(:me AS uuid), now(), :version, CAST(:report AS jsonb))
                    ON CONFLICT (principal_id) DO UPDATE
                    SET reported_at = now(),
                        version = EXCLUDED.version,
                        report = EXCLUDED.report
                    """
                ),
                {
                    "me": principal.id,
                    "version": body.version,
                    "report": json.dumps(body.model_dump(mode="json")),
                },
            )
            battery = body.battery()
            if battery is not None:
                # In a savepoint, so a failed history write never takes the snapshot with it.
                try:
                    async with session.begin_nested():
                        await record_battery(session, principal.id, *battery)
                except Exception:
                    log.warning("endpoint.battery_not_saved", principal=principal.id, exc_info=True)
            await session.commit()
    except Exception:
        # See the docstring: the report is already in the log, and a 500 would make the panel
        # keep its crash ring and re-send everything rather than move on.
        log.warning("endpoint.status_not_saved", principal=principal.id, exc_info=True)
    return Response(status_code=204)


# Ceilings, and why each one is where it is.
#
# These clamp rather than reject. A rejected write gives a 500 and no guidance; a clamp turns
# a typo into a safe value and reports what it did, which is the difference between an owner
# with no terminal being stuck and being informed (CLAUDE.md #10).
#
# VOLUME_MAX WAS 85 AND THE CEILING ITSELF WAS THE BUG REPORT. The reasoning was that 85 "leaves
# room to go louder deliberately" above the 70 the owner had confirmed — but the owner had since
# put the slider on its stop, so every further request clamped silently back to 85 and the
# control read as broken: *"the volume slider will only go to 85."* A clamp that is reached in
# normal use is not a safety limit, it is a dead control, and this one hid a real complaint
# (*"the speaker just is not loud enough"*) behind an apparent UI fault.
#
# 100, because the range the panel accepts is 0-100 and the slider should be able to express it.
# The friction §10.4q asked for is still here and is still a commit — this one — but it belongs
# on CHANGING the ceiling, not on discovering it exists. The thing the old comment was actually
# afraid of, a slipped digit deafening a child, is better served by the panel's own refusal path:
# `audio.c` READS what the codec accepted and reports it as `levels`, so a value that does not
# stick is visible rather than assumed.
VOLUME_MAX = 100
# The ES8311's PGA quantizes to 6 dB steps and stops at 42; anything above is silently
# truncated by the part, so accepting it would be a number that reads back wrong. The round
# board's ES7210 stops lower, at 37.5; that panel clamps and reports what it applied.
MIC_GAIN_MAX = 42
# Zero brightness is a panel indistinguishable from the fault §10.4u is chasing, so the floor
# is "clearly dim" rather than "off". Quiet hours dims to this end of the range; it must never
# be able to reach a screen that looks broken.
BRIGHTNESS_MIN = 10


#: What a unit IS, recorded at flash time on its subject (migration 0211). `jpet` is one of the
#: twins' panels — in the roster, addressable by its sibling. `display` is an endpoint the owner
#: operates: same OTA, settings, telemetry and `/converse`, never reachable by a pet. Aliased
#: rather than restated: the set belongs to the column, and two copies of it would drift.
PanelRole = DeviceRole


class EndpointSettings(BaseModel):
    # 95, RAISED FROM 70 ON THE OWNER'S MEASUREMENT: *"I want to default to 95 ... the speaker
    # just is not loud enough."* This is the value a box with no row serves; the stored row is
    # what a panel normally gets (migration 0217).
    volume: int = 95
    mic_gain_db: int = 30
    brightness: int = 255
    # The microphone meter down the panel's left edge. It earned its place during bring-up —
    # a microphone has no symptom, so a bar that is always running answers "is it hearing
    # anything" at a glance — but bring-up is over and what it buys now is a green bar on a
    # pet in a child's bedroom. Off by default; a debug overlay that defaults on is one
    # nobody turns off. See `0207_endpoint_debug_overlay.py`.
    debug_overlay: bool = False
    # THE CODEC'S OWN AGC (ES8311 REG18 bit 7), which has never been on — `audio.c` has reported
    # `00 already-off` in every telemetry report this box has received. A fixed PGA cannot serve
    # two panels whose last readings were `mic_peak` 32767 and 814 on the same gain. Default OFF,
    # so an upgrade changes nothing until the owner asks it to (migration 0214).
    mic_agc: bool = False
    # HOW DIM "DIM" IS, as a percentage of `brightness`. It was a hardcoded quarter, and the
    # owner found what that is worth in a bedroom at full brightness: 63 of 255, which does not
    # read as dim at all. 25 reproduces the old behavior exactly (migration 0215).
    dim_percent: int = 25
    # THE FIRMWARE VERSION THIS BOX WOULD SERVE, so the settings poll is also the "is there
    # anything new" poll. It rides here rather than being a second request because every fetch a
    # panel makes is a fresh TLS handshake and `int_largest` on these units sits at 31 KB — one
    # round trip that answers both questions costs half the handshakes of two that each answer
    # one. A panel now learns about an update within a poll instead of at the end of the
    # fifteen-minute manifest cycle, while the 3.25 MB image is still only fetched when the
    # version actually CHANGES.
    #
    # Read-only in effect, by the same mechanism as `pet_name` below: the PUT writes six named
    # columns and ignores every other field of this model.
    fw_version: str = ""
    # THE WAKE PHRASE'S NAME, AS PHONEMES, and it is here because the firmware cannot produce
    # it. Every other phrase the panel listens for is converted at build time and shipped in
    # flash; this one carries `pet_name`, which the owner changes from the PWA, so it has no
    # build-time value to have been converted. Without it the single most important phrase on
    # the panel is the only one still using the runtime converter Espressif warn about.
    #
    # Empty when the name is not a word CMUdict knows — an invented name usually is not — and
    # the panel then falls back to converting it itself, which is exactly where it was. See
    # `jbrain/g2p.py`; the panel prepends the carrier's own phonemes, because the carrier
    # ("hey ") belongs to the firmware and is spelled there.
    pet_name_phonemes: str = ""
    # "POST YOUR DECODE RING NOW", as a number that only goes up.
    #
    # The ring is the only window onto what a panel actually HEARS, and it rides the telemetry
    # post on `CHECK_PERIOD_MS` — fifteen minutes. That interval is load-bearing for a
    # different diagnostic (a report at 6-7 s of uptime proves a boot) so it must not be
    # shortened, and a reboot forces a report by wiping the very ring being asked for. That
    # left "say the phrase, wait a quarter of an hour" as the measurement loop.
    #
    # The panel adopts whatever it sees on its first poll and posts when this CHANGES, so a
    # raise reaches every panel exactly once and there is nothing here to clear — see
    # `0216_endpoint_telemetry_seq.py` for why a counter rather than a flag or a timestamp.
    #
    # Read-only in effect, like `fw_version` above: the PUT writes six named columns.
    telemetry_seq: int = 0
    # PER-PANEL, unlike the five above, which are one answer for the whole house. Defaulted here
    # so the model stays the shape the PUT takes: the owner's write touches only the four
    # columns of `endpoint_settings`, and these come from `endpoint_panel` on the way out.
    pet_name: str = ""
    form: PanelForm = "ostrich"
    # HOW MANY VOICE POSTS ARE WAITING FOR THIS PANEL, and it is here for latency rather than for
    # display: `GET /jpanel/waiting` is the route that actually describes the queue, and the panel
    # still calls it.
    #
    # THE PROBLEM THIS SOLVES. A message reaches a panel one of two ways — the box nudges it
    # (`nudge.py`) and it polls straight away, or it finds out on its own thirty-second
    # `/jpanel/waiting` cycle. The nudge is the fast path and it is also the fragile one: it is a
    # UDP datagram to a remembered address, the push stream it shares a code path with is disabled
    # on the firmware side after the 0.3.22 crash loop, and a panel that has just booted has no
    # remembered address at all. Every one of those failures degrades to the same thing — up to
    # thirty seconds of a child not being told — which the owner met head-on, on a freshly-woken
    # unit: *"When sending messages still took a long time for it to show up on the panel."*
    #
    # This poll runs every THREE seconds and the box already knows the answer, so carrying the
    # number here makes the slow path ten times faster and removes the dependency on a datagram
    # arriving at all. The panel compares it against what it last saw and asks `/jpanel/waiting`
    # on a change — the same thing a nudge makes it do, over a channel already in its hand.
    #
    # IT COSTS NO HANDSHAKE, which is the only reason it belongs on this response rather than on
    # one of its own: `fw_version` and `telemetry_seq` above are here for exactly the same reason,
    # and the handshake arithmetic in `fw_version`'s comment is the argument.
    #
    # Per-panel, like `pet_name`, and read-only in effect: the PUT writes six named columns.
    waiting: int = 0


def _clamp(v: EndpointSettings) -> EndpointSettings:
    return EndpointSettings(
        volume=max(0, min(v.volume, VOLUME_MAX)),
        mic_gain_db=max(0, min(v.mic_gain_db, MIC_GAIN_MAX)),
        brightness=max(BRIGHTNESS_MIN, min(v.brightness, 255)),
        # Nothing to clamp: a bool is already its own range.
        debug_overlay=v.debug_overlay,
        mic_agc=v.mic_agc,
        dim_percent=max(0, min(v.dim_percent, 100)),
    )


async def _read_settings(request: Request, ctx: SessionContext) -> EndpointSettings:
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "SELECT volume, mic_gain_db, brightness, debug_overlay, mic_agc,"
                    " dim_percent, telemetry_seq"
                    " FROM app.endpoint_settings WHERE id = 1"
                )
            )
        ).first()
    if row is None:
        return EndpointSettings()
    return EndpointSettings(
        volume=row[0],
        mic_gain_db=row[1],
        brightness=row[2],
        debug_overlay=row[3],
        mic_agc=row[4],
        dim_percent=row[5],
        telemetry_seq=row[6],
    )


# THE LABEL IS A NAME. THE ROLE IS A KIND. They were one string until migration 0211.
#
# A panel is an ordinary `device_key` principal — the same substrate as an OwnTracks phone —
# so for a long time the only thing marking one was the label `/flash` put on the key it minted,
# and `label LIKE 'panel%'` was how three separate queries answered "is this a panel". That
# string was therefore load-bearing for addressing, for the roster AND for the fleet view, with
# nothing but a test connecting the module that wrote it to the modules that matched it.
#
# It broke the way a convention breaks: a third unit was flashed, took the unnamed default, and
# `room endpoint panel` matched the roster predicate — so a box on the owner's desk silently
# joined two children's addressing and stopped their messages, because it had been named
# nothing in particular. `subjects.device_role` is now the mechanism, and these two keep only
# the job they were always good at: carrying a name a four-year-old can be told out loud.
# `jpanel` imports them; it does not restate them.
UNNAMED_PANEL_LABEL = "room endpoint panel"


# HOW MANY TIMES THE BOX WILL HAND THE SAME MESSAGE TO THE SAME PANEL BEFORE GIVING UP.
#
# A panel that cannot acknowledge must not be able to loop audio in a child's bedroom, and that
# is the box's job because the box is the half that can be fixed without an OTA — §10.4cw is
# the afternoon this was learned the hard way.
#
# Five, because the honest failures are all ONE: a dropped POST, a crash mid-playback, a power
# cut between hearing and acknowledging. Retrying a handful of times covers every one of them
# with room to spare, and the sixth identical delivery is not a flaky link, it is a panel that
# cannot tell us it heard.
#
# IT LIVES HERE RATHER THAN IN `jpanel` BECAUSE TWO ROUTES IN TWO MODULES NOW SHARE IT. The
# settings poll reports how many messages are waiting so a panel learns about one in three seconds
# instead of thirty, and "waiting" has to mean the same thing there as it does in `GET
# /jpanel/waiting` and `GET /jpanel/next` — a count that included messages the box has stopped
# serving would have a panel drawing a notice it cannot play. Same rule as the two names above:
# `jpanel` imports it, it does not restate it.
JPANEL_MAX_DELIVERIES = 5


async def _waiting_count(request: Request, ctx: SessionContext, device_id: str) -> int:
    """How many voice posts this panel has not played yet.

    Under the PANEL'S OWN context, like everything else on the settings route: `jpanel_message`'s
    policy opens a row only to the panel that sent it or was sent it (migration 0208), so the
    isolation is the table's and this handler does not get to be the thing that enforces it. The
    owner reaching the settings route by cookie passes their own id, matches no recipient, and gets
    0 — which is the right answer for a caller that has no inbox.
    """
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        n = (
            await session.execute(
                text(
                    """
                    SELECT count(*) FROM app.jpanel_message
                    WHERE recipient_device = :me AND played_at IS NULL
                      AND deliveries < :cap
                    """
                ),
                {"me": device_id, "cap": JPANEL_MAX_DELIVERIES},
            )
        ).scalar_one_or_none()
    return int(n or 0)


def panel_label(name: str) -> str:
    """The label `/flash` writes onto a panel's device key."""
    return f"panel {name}".strip() if name else UNNAMED_PANEL_LABEL


def panel_display_name(label: str) -> str:
    """The name to say out loud, from that label. Pure, so the mapping can be round-tripped
    against the function that writes it rather than assumed."""
    if label == UNNAMED_PANEL_LABEL:
        # Sayable, if inelegant. A four-year-old told "a message from the other one" at least
        # knows a message arrived; an empty name would draw a pop-up from nobody.
        return "the other one"
    return label.removeprefix("panel").strip() or "the other one"


class PanelStatus(BaseModel):
    """One panel, as it last described itself."""

    device_id: str
    name: str
    # What this unit is, so the fleet view can say so and offer a pet the things only a pet
    # has. Both roles appear here: a display the owner operates is part of his fleet whether
    # or not the twins can reach it, and leaving it out would recreate in the one screen that
    # matters the blind spot this column exists to remove.
    role: PanelRole = "jpet"
    # Absent for a panel that has been flashed and has never reported — which is its own
    # answer, and a different one from "reported an hour ago and has gone quiet".
    reported_at: str = ""
    version: str = ""
    # Seconds since that report, computed on the box. The PWA must not subtract a server
    # timestamp from a phone clock: the two disagree by minutes on a phone that has been
    # asleep, and "last seen 4 minutes in the future" is how a working fleet looks broken.
    age_s: int = -1
    report: dict[str, Any] = Field(default_factory=dict)
    # Whether Ops can ask this panel for a snapshot or a screenshot right now
    # (`/api/panel/look`): "online" while it picks up debug requests, "offline" once it has
    # stopped, None for a panel with no debug surface (an S3, or a C6 not seen since the box
    # started). The relay's own 30 s rule, so a button never offers what the route refuses.
    look: Literal["online", "offline"] | None = None
    # The battery as of `reported_at`, lifted out of the report so the PWA does not have to know
    # the firmware's spelling. None when the last report had no reading (no cell, or firmware
    # older than 0.4.28 / C6 0.0.29). On a panel that has gone quiet this is the LAST level it
    # sent, and `age_s` says how old.
    battery_pct: int | None = None
    battery_charging: bool | None = None


def _battery_of(report: dict[str, Any]) -> dict[str, Any]:
    pct = report.get("batt_pct")
    if not isinstance(pct, int) or isinstance(pct, bool) or not 0 <= pct <= 100:
        return {}
    return {"battery_pct": pct, "battery_charging": bool(report.get("batt_chg"))}


class PanelStatuses(BaseModel):
    panels: list[PanelStatus] = Field(default_factory=list)


def _look_state(device_id: str) -> Literal["online", "offline"] | None:
    seen = debug_relay.last_seen(device_id)
    if seen is None or seen[1] != debug_relay.DEBUG_BOARD:
        return None
    return "online" if seen[0] <= debug_relay.OFFLINE_AFTER_S else "offline"


@router.get("/status")
async def panel_status(owner: OwnerDep, request: Request) -> PanelStatuses:
    """Every panel this box knows, and the last thing each one said about itself.

    **THE POINT IS THAT IT IS NOT A LOG.** The panel has reported richly for months and the
    only reader was `grep` over the box's structured log, reachable through the debug API and
    a terminal. The owner has neither (CLAUDE.md #10), so the questions this answers — is her
    panel alive, did the update land, is it drawing, can it hear, why did it restart — were
    ones he had to hand to someone with a shell.

    **A panel with no row has never reported**, and that is kept distinct from a stale one
    rather than folded into "unknown": the first is a unit that was flashed and never came up,
    the second is one that was working and stopped, and they are different faults with
    different first moves.

    Read under the OWNER's context, which is also why the roster query is here rather than
    borrowed from `jpanel`: that module's helper deliberately runs under its own addressing
    context to survive being called by a panel, and this route has no such problem."""
    async with scoped_session(request.app.state.session_maker, ctx_for(owner)) as session:
        rows = (
            await session.execute(
                text(
                    """
                    SELECT DISTINCT ON (p.label)
                           p.id::text, p.label, sub.device_role,
                           s.reported_at, s.version, s.report,
                           EXTRACT(EPOCH FROM (now() - s.reported_at))::bigint
                    FROM app.principals p
                    JOIN app.subjects sub ON sub.id = p.subject_id
                    LEFT JOIN app.endpoint_status s ON s.principal_id = p.id
                    WHERE p.kind = 'device_key' AND p.revoked_at IS NULL
                      AND sub.device_role IS NOT NULL
                    ORDER BY p.label, p.created_at DESC
                    """
                )
            )
        ).all()
    return PanelStatuses(
        panels=[
            PanelStatus(
                device_id=str(row[0]),
                name=panel_display_name(str(row[1])),
                # Narrowed rather than cast: the CHECK constraint permits only these two,
                # and a row that somehow carries a third reads as a pet rather than crashing
                # the one screen the owner uses to find out what is wrong.
                role="display" if row[2] == "display" else "jpet",
                reported_at=row[3].isoformat() if row[3] is not None else "",
                version=str(row[4] or ""),
                age_s=int(row[6]) if row[6] is not None else -1,
                report=dict(row[5] or {}),
                look=_look_state(str(row[0])),
                **_battery_of(dict(row[5] or {})),
            )
            # `DISTINCT ON (label)` is belt to the braces of retiring a replaced key at flash
            # time: a panel re-flashed before that landed still has several live keys under one
            # name, and the owner should see the unit once, not once per time it was ever
            # flashed. Newest first, so the row shown is the identity the unit is actually using.
            for row in rows
        ]
    )


class PanelBattery(BaseModel):
    """A panel's battery level in fixed buckets, oldest first; null where it sent nothing."""

    start_ms: int
    step_ms: int
    pct: list[float | None]
    charging: list[bool | None]


@router.get("/panels/{device_id}/battery")
async def panel_battery(
    device_id: str, owner: OwnerDep, request: Request, seconds: int = 86_400, buckets: int = 96
) -> PanelBattery:
    """The battery plot's data: one panel's level over a window, bucketed on the box so the
    phone draws exactly what was reported and a quiet stretch arrives as gaps."""
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such panel") from None
    async with scoped_session(request.app.state.session_maker, ctx_for(owner)) as session:
        h = await battery_history(session, device_id, seconds, buckets, time.time())
    return PanelBattery(start_ms=h.start_ms, step_ms=h.step_ms, pct=h.pct, charging=h.charging)


class PanelRevoked(BaseModel):
    name: str
    keys: int


@router.post("/panels/{device_id}/revoke")
async def revoke_panel(device_id: str, owner: OwnerDep, request: Request) -> PanelRevoked:
    """Stop a unit working, from the screen the owner already watches it on.

    **This is the route that existed nowhere.** Revoking a panel meant the Location screen's
    Phones tab — a location surface, landing on Map, listing every panel ever flashed as a row
    reading "no fixes yet" — and the owner, who has no terminal (CLAUDE.md #10), could not find
    it. Told where it was, he answered: *"I don't see a way to revoke from PWA."* He was right
    about the part that mattered: there was no way to revoke a PANEL from anywhere a panel is
    managed.

    EVERY LIVE KEY FOR THAT NAME, not just the one the row was drawn from. The fleet view
    collapses a unit's flashes into one row (`DISTINCT ON (p.label)`), so the row means "this
    panel" and revoking it must mean what the owner sees: the unit stops working. Retiring only
    the principal whose id the row carried would leave the twelve older keys of a re-flashed
    panel still authenticating, which is the failure this whole change exists to end.

    Scoped to endpoints. A phone reached through this route would be revoked with no
    location-domain confirmation around it, so it 404s instead — phones are revoked where
    phones are managed.
    """
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such panel") from None

    async with scoped_session(request.app.state.session_maker, ctx_for(owner)) as session:
        row = (
            await session.execute(
                text(
                    """
                    SELECT s.display_name, s.device_role
                    FROM app.principals p
                    JOIN app.subjects s ON s.id = p.subject_id
                    WHERE p.id = CAST(:dev AS uuid) AND p.kind = 'device_key'
                      AND s.device_role IS NOT NULL
                    """
                ),
                {"dev": device_id},
            )
        ).first()
        if row is None:
            raise HTTPException(status_code=404, detail="no such panel")
        revoked = (
            await session.execute(
                text(
                    """
                    UPDATE app.principals p SET revoked_at = now()
                    FROM app.subjects s
                    WHERE s.id = p.subject_id AND p.kind = 'device_key'
                      AND p.revoked_at IS NULL
                      AND s.display_name = :label AND s.device_role = :role
                    RETURNING p.id
                    """
                ),
                {"label": row[0], "role": row[1]},
            )
        ).all()
        await session.commit()
    name = panel_display_name(str(row[0]))
    # A revoked key's held-open socket would otherwise keep receiving events until its next
    # request is refused; closing it is what makes "revoke" mean "stops now".
    sockets = await panel_ws.disconnect([str(r[0]) for r in revoked])
    log.info("endpoint.panel_revoked", name=name, keys=len(revoked), sockets=sockets)
    return PanelRevoked(name=name, keys=len(revoked))


#: Which body the panel draws. `display.c` has `FORM_OSTRICH` and `FORM_ROBOT` and toggles
#: between them on seven taps and a hold — in RAM, so every reboot and every OTA has silently
#: put both twins back to the ostrich. This is the answer the panel comes back as.
PanelForm = Literal["ostrich", "robot"]

#: The panel's font has 5x7 cells for A-Z, the digits, space, hyphen and full stop and nothing
#: else, and the wake word runs through MultiNet, which matches PHONEMES. Both ends constrain a
#: pet's name, so it is validated once, here, against the stricter reading of the two.
PET_NAME_MAX = 12
_PET_NAME_OK = re.compile(r"^[A-Za-z][A-Za-z ]*$")


class PanelAppearance(BaseModel):
    """What one panel is called and what it looks like — its own, not the box's.

    `pet_name` IS THE WAKE WORD, not a caption. `vocab.c` compiles in `hey fish` and
    `vocab_name()` takes the last word of it for the label above the pet's head, so renaming the
    pet changes what a four-year-old SAYS to it. Empty means "whatever the firmware shipped
    with", which is the only safe reading of absent: a blank name would leave a child saying
    something the panel cannot hear.
    """

    pet_name: str = ""
    form: PanelForm = "ostrich"


async def _read_appearance(
    request: Request, ctx: SessionContext, subject_id: str
) -> PanelAppearance:
    if not subject_id:
        return PanelAppearance()
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        row = (
            await session.execute(
                text(
                    "SELECT pet_name, form FROM app.endpoint_panel"
                    " WHERE subject_id = CAST(:sid AS uuid)"
                ),
                {"sid": subject_id},
            )
        ).first()
    if row is None:
        return PanelAppearance()
    return PanelAppearance(pet_name=str(row[0]), form="robot" if row[1] == "robot" else "ostrich")


@router.put("/panels/{device_id}/appearance")
async def set_panel_appearance(
    device_id: str, owner: OwnerDep, request: Request, body: PanelAppearance
) -> PanelAppearance:
    """What this panel's pet is called, and what body it wears. Owner only.

    **`pet_name` IS THE WAKE WORD.** `vocab.c` compiles in `hey fish`, `vocab_name()` takes the
    last word of it for the label above the pet's head, and the panel re-registers the phrase
    with MultiNet when this changes. So this route renames the creature in the sense that
    matters to a four-year-old: what she says to it. The file has wanted this since it was
    written — *"a name only a rebuild can change is a name they cannot change, and the two
    panels will want different ones"* — and a rebuild is a cable, which the owner does not have.

    LETTERS AND SPACES ONLY, and a short cap. Two unrelated systems constrain it and the
    stricter one wins: the panel's 5x7 font has no glyph for an apostrophe and draws it as
    NOTHING, and MultiNet matches phonemes, so digits and punctuation are not sayable at all. A
    name is refused here rather than half-drawn on a bedroom wall.

    **It cannot promise the name will HEAR as well as the one it replaces.** `hey fish` was
    chosen partly because it collides with nothing else in the command table; a thin or short
    name may recognize worse, and the failure mode is a child saying it and getting nothing.
    That is a tuning question for the confidence floor, not a reason to withhold the control.
    """
    name = " ".join(body.pet_name.split())
    if name and (len(name) > PET_NAME_MAX or not _PET_NAME_OK.match(name)):
        raise HTTPException(
            status_code=422,
            detail=f"a pet name may use letters and spaces only, {PET_NAME_MAX} at most — "
            "the panel's font has no other characters and the wake word has to be sayable",
        )
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such panel") from None

    ctx = ctx_for(owner)
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        subject_id = (
            await session.execute(
                text(
                    """
                    SELECT s.id::text FROM app.principals p
                    JOIN app.subjects s ON s.id = p.subject_id
                    WHERE p.id = CAST(:dev AS uuid) AND p.kind = 'device_key'
                      AND s.device_role IS NOT NULL
                    """
                ),
                {"dev": device_id},
            )
        ).scalar_one_or_none()
        if subject_id is None:
            raise HTTPException(status_code=404, detail="no such panel")
        # Upsert on the SUBJECT, which is what survives a re-flash now that the flash rotates
        # rather than re-provisions. A row keyed on the key would have been orphaned by the next
        # recovery flash, losing a child's pet to the step meant to fix her panel.
        await session.execute(
            text(
                """
                INSERT INTO app.endpoint_panel (subject_id, pet_name, form)
                VALUES (CAST(:sid AS uuid), :name, :form)
                ON CONFLICT (subject_id) DO UPDATE
                SET pet_name = EXCLUDED.pet_name, form = EXCLUDED.form, updated_at = now()
                """
            ),
            {"sid": subject_id, "name": name, "form": body.form},
        )
        await session.commit()
    log.info("endpoint.appearance_set", device=device_id, pet=name or "(default)", form=body.form)
    return PanelAppearance(pet_name=name, form=body.form)


@router.get("/panels/{device_id}/appearance")
async def get_panel_appearance(
    device_id: str, owner: OwnerDep, request: Request
) -> PanelAppearance:
    """What the owner last chose for this panel, so the PWA opens on the truth rather than on
    a default that would silently overwrite a real setting the moment he pressed save."""
    try:
        uuid.UUID(device_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="no such panel") from None
    ctx = ctx_for(owner)
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        subject_id = (
            await session.execute(
                text(
                    """
                    SELECT s.id::text FROM app.principals p
                    JOIN app.subjects s ON s.id = p.subject_id
                    WHERE p.id = CAST(:dev AS uuid) AND p.kind = 'device_key'
                      AND s.device_role IS NOT NULL
                    """
                ),
                {"dev": device_id},
            )
        ).scalar_one_or_none()
    if subject_id is None:
        raise HTTPException(status_code=404, detail="no such panel")
    return await _read_appearance(request, ctx, str(subject_id))


@router.get("/settings")
async def panel_settings(
    principal: PanelDep,
    request: Request,
    settings: SettingsDep,
    board: BoardId = DEFAULT_BOARD,
) -> EndpointSettings:
    """The knobs a panel applies to itself, fetched with its own key.

    `PanelDep`, so a panel reads this the same way it reads the manifest. The table is
    deliberately not `app.settings` — that one is gated on `app.is_owner()` and holds the
    Gmail client secret, the Moltbook key and the global kill, and a panel is a `device_key`
    precisely so a stolen one cannot reach them. See `0206_endpoint_settings.py`.

    Read under the caller's own context rather than an owner one: the `FOR SELECT` policy is
    what permits it, so nothing here depends on this route choosing to return only three
    fields.
    """
    # The ROLE IS NOT SERVED HERE, deliberately. A panel learns what it is from NVS, written by
    # the same flash that wrote its subject row — one source, one moment. Serving it from this
    # route as well would invite a second answer without giving the owner any way to change the
    # first: nothing rewrites a role after the flash, so the field would have described a
    # transition that cannot happen. When there is a way to re-role a unit in place, this is
    # where it belongs.
    #
    # THE APPEARANCE IS SERVED, and for the opposite reason: it is the owner's to change and the
    # panel's to obey, so there has to be a way for a change to reach a unit on a wall. Read
    # under the panel's own context, where `endpoint_panel_own` shows it exactly one row — its
    # own — so this route cannot be talked into describing a sibling.
    # WHERE TO NUDGE THIS PANEL, LEARNED FROM THE FAST POLL RATHER THAN THE SLOW ONE.
    #
    # `GET /jpanel/waiting` was the only place the address cache was refreshed, and it runs every
    # thirty seconds — so between a power-on and that panel's first waiting-poll the box knew of
    # nowhere to send a datagram, and a message arriving in that window waited the whole interval
    # instead of milliseconds. This route runs every three seconds and proves who it is by the
    # same key, so it is the better place; the other one stays as the refresh that survives a
    # router handing out new leases.
    #
    # The owner reaching this by cookie has no address worth remembering — nothing nudges the PWA
    # — and `remember` ignores a caller it cannot name anyway, so this is unconditional.
    nudge.remember(principal.id, request)
    ctx = ctx_for(principal)
    knobs = await _read_settings(request, ctx)
    # THE APPEARANCE NEEDS THE SUBJECT PIN, and `ctx_for` does not carry one — see
    # `panel_context`. Read under that instead, or `endpoint_panel_own` matches no row and
    # every panel is told its name is "" (i.e. keep the one in flash). The owner reaching this
    # route by cookie has no subject at all and keeps the owner context, which sees every row
    # and is asked for none: `_read_appearance` returns the default for an empty subject.
    subject = getattr(principal, "subject_id", "") or ""
    look_ctx = panel_context(principal.id, subject) if subject else ctx
    look = await _read_appearance(request, look_ctx, subject)
    # An empty string when this box has no firmware in its checkout, NOT a 503 like the manifest
    # route: the knobs are still the truth and a panel that cannot be told about an update must
    # still be told how bright to be. The panel reads "" as "nothing to compare against".
    return knobs.model_copy(
        update={
            "pet_name": look.pet_name,
            "form": look.form,
            # The ASKING panel's board, by the same `?board=` the manifest takes: this is the
            # fast "is there an update" poll, and an S3 version shown to a C6 would read as an
            # update on every poll that the manifest then never delivers.
            "fw_version": _firmware_version(settings, BOARDS[board]) or "",
            "pet_name_phonemes": phonemes_for(look.pet_name) or "",
            "waiting": await _waiting_count(request, ctx, principal.id),
        }
    )


@router.put("/settings")
async def set_panel_settings(
    owner: OwnerDep, request: Request, body: EndpointSettings
) -> EndpointSettings:
    """Set the knobs. Owner only, and the values are clamped rather than rejected.

    A panel picks these up at its next cycle, and the five-second hold on the glass forces a
    reboot — which re-fetches immediately. So tuning is seconds rather than the build, CI,
    deploy and OTA cycle every one of these numbers used to cost.
    """
    clamped = _clamp(body)
    ctx = ctx_for(owner)
    async with scoped_session(request.app.state.session_maker, ctx) as session:
        await session.execute(
            text(
                "UPDATE app.endpoint_settings SET volume = :v, mic_gain_db = :g,"
                " brightness = :b, debug_overlay = :d, mic_agc = :agc,"
                " dim_percent = :dim, updated_at = now() WHERE id = 1"
            ),
            {
                "v": clamped.volume,
                "g": clamped.mic_gain_db,
                "b": clamped.brightness,
                "d": clamped.debug_overlay,
                "agc": clamped.mic_agc,
                "dim": clamped.dim_percent,
            },
        )
        await session.commit()
    # BEFORE THE LOG LINE IS NOT THE POINT; AFTER THE COMMIT IS. A panel woken while the row
    # is still uncommitted reads the OLD values and goes back to sleep for a full period —
    # a knob that visibly does nothing, which is worse than one that takes three seconds.
    nudge.fire_all(why="settings")
    log.info(
        "endpoint.settings_set",
        volume=clamped.volume,
        mic_gain_db=clamped.mic_gain_db,
        debug_overlay=clamped.debug_overlay,
        brightness=clamped.brightness,
        # So a clamped write is visible as a clamp rather than as the owner's own number.
        asked=body.model_dump(),
    )
    return clamped


@router.get("/monitor")
async def monitor_panel(
    _owner: OwnerDep, settings: SettingsDep, port: str, seconds: int = 120, reset: bool = False
) -> StreamingResponse:
    """Stream a panel's own console back to the owner.

    The counterpart to everything else here, which reports only what the BOX saw. A panel
    that polled the manifest and then quietly did not update looked, from this side,
    exactly like one that was correctly up to date — the reason was a log line on the
    panel that nobody could read (ROOM_ENDPOINT_PLAN.md §10.4d).

    Owner-only and `port`-checked by the sidecar against what is actually plugged in, the
    same as a flash: this opens a device node in a root container, so the path is never
    taken on trust from the request.
    """
    base = _sidecar(settings)
    query = {"port": port, "seconds": str(seconds), "reset": "1" if reset else "0"}

    async def stream() -> AsyncIterator[bytes]:
        async with (
            httpx.AsyncClient(timeout=MONITOR_TIMEOUT_S) as client,
            client.stream("GET", f"{base}/monitor", params=query) as resp,
        ):
            async for chunk in resp.aiter_bytes():
                yield chunk

    return StreamingResponse(
        stream(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


class FlashIn(BaseModel):
    port: str
    ssid: str
    password: str
    # Which twin's panel this is. Carried into NVS so a log line names a unit rather than
    # a serial port that changes between plugs.
    name: str = ""
    # jpet or Jeff — the one flag that decides what this unit IS. A `jpet` joins the twins'
    # roster and can exchange voice messages with its sibling; a `display` is an endpoint the
    # owner operates (OTA, settings, telemetry, /converse) and is never addressable by a pet.
    # Defaults to `jpet` because that is what every panel flashed so far is, and a default that
    # silently changed what existing units are would be a worse bug than the one this fixes.
    role: PanelRole = "jpet"
    # Which kind of panel is on the cable: picks the image set and the chip esptool is told.
    # Defaults to the S3 so a PWA that predates the second board flashes what it always did.
    board: BoardId = DEFAULT_BOARD
    erase: bool = False
    # Keep this network on the box so a later re-flash needs no phone and no retyped
    # password. Defaults OFF: it is the one secret this surface stores, and starting to
    # store it should be something the owner did rather than something that happened.
    remember: bool = False


async def build_flash(
    request: Request,
    settings: Settings,
    device_repo: Any,
    ctx: SessionContext,
    *,
    port: str,
    ssid: str,
    password: str,
    name: str,
    role: PanelRole = "jpet",
    board: BoardId = DEFAULT_BOARD,
    erase: bool,
) -> dict[str, Any]:
    """Everything a panel needs, assembled: the images, and the config that makes it a unit.

    Shared by the owner's PWA flash and the debug console's, so the two cannot drift. That
    matters more than the duplication it saves: a second copy of this would be a second
    place to forget the CA pairing rule below, and the failure mode there is a panel that
    joins Wi-Fi perfectly and is then silent forever.
    """
    spec = BOARDS[board]
    # Read in full BEFORE the identity below is minted, so a missing or mismatched image
    # refuses without having rotated the unit's key for a flash that never happened.
    images = [
        {"offset": offset, "b64": base64.b64encode(_image(settings, iname, spec)).decode()}
        for iname, offset in sorted(spec.images.items(), key=lambda kv: int(kv[1], 16))
    ]

    # A fresh CREDENTIAL per flash, on the shipped `device_key` substrate rather than a new auth
    # model (ROOM_ENDPOINT_PLAN.md §3). The plaintext key exists only inside this request: it
    # goes into NVS and is never stored here, which is the same contract the owner's own key
    # rotation has. Re-flashing therefore issues a new key and the old one stops working at that
    # moment, which is what this comment promised long before anything implemented it.
    #
    # THE IDENTITY, THOUGH, IS NOT FRESH — and that is the correction. This used to provision a
    # whole new subject every time, so one panel became thirteen subjects under one name and
    # there was nowhere durable to record what that unit was called or what body it wore. A
    # panel is now the subject and the key merely hangs off it, the way a phone's always has.
    label = panel_label(name)
    provisioned = await devices.provision_or_reflash(device_repo, ctx, label, device_role=role)

    api_base, ca = _panel_base(request, settings)
    nvs = {
        "ssid": ssid,
        "pass": password,
        "api": api_base,
        "token": provisioned.key,
        "name": name,
        # The firmware's one flag. It reads this at boot to decide whether to run the twin
        # side at all — a display never polls for a sibling's voice messages.
        "role": role,
    }
    # Only when it is the right root for that address. An internal root beside a public
    # URL is worse than no root: it fails every handshake and looks like a network fault.
    if ca:
        nvs["ca"] = ca

    return {
        "port": port,
        "images": images,
        "nvs": nvs,
        "nvs_offset": NVS_OFFSET,
        "nvs_size": NVS_SIZE,
        "erase": erase,
        "chip": spec.chip,
    }


@router.post("/flash")
async def flash_panel(
    owner: OwnerDep,
    request: Request,
    settings: SettingsDep,
    device_repo: DeviceRepoDep,
    body: FlashIn,
) -> StreamingResponse:
    """Write this box's firmware plus this unit's own config to a panel.

    Streams the flasher's log straight through: it takes tens of seconds, and an owner
    watching a PWA has no other signal that anything is happening.
    """
    base = _sidecar(settings)
    ctx = ctx_for(owner)

    if body.remember:
        # Written BEFORE the flash, deliberately: a flash that fails half way still leaves
        # the owner able to retry from the debug console without their phone, which is the
        # situation this exists for.
        # Merged, not replaced: the row also holds the GrowBot flasher's `networks` list.
        store = _store(request)
        row = await store.get(ctx, WIFI_KEY)
        merged: dict[str, Any] = dict(row) if isinstance(row, dict) else {}
        merged["ssid"], merged["password"] = body.ssid, body.password
        nets = merged.get("networks")
        if isinstance(nets, list):
            merged["networks"] = [
                {**n, "password": body.password}
                if isinstance(n, dict) and n.get("ssid") == body.ssid
                else n
                for n in nets
            ]
        await store.upsert(ctx, WIFI_KEY, merged)

    payload = await build_flash(
        request,
        settings,
        device_repo,
        ctx,
        port=body.port,
        ssid=body.ssid,
        password=body.password,
        name=body.name,
        role=body.role,
        board=body.board,
        erase=body.erase,
    )

    async def stream() -> AsyncIterator[bytes]:
        async with (
            httpx.AsyncClient(timeout=SIDECAR_TIMEOUT_S) as client,
            client.stream("POST", f"{base}/flash", json=payload) as resp,
        ):
            async for chunk in resp.aiter_bytes():
                yield chunk

    return StreamingResponse(
        stream(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


# ---- the panel's conversation turn -------------------------------------------------------

# 16 kHz mono signed 16-bit, which is what the panel captures and what it can play. The rate
# was chosen for ESP-SR rather than for fidelity (firmware/main/audio.h), and everything on
# this route stays in it so the panel needs no decoder, no resampler and no WAV parser — see
# `docs/proposed/PANEL_CONVERSATION_PLAN.md`. The box has CPU to spare; the panel has 31 KB of
# contiguous internal RAM on a good day.
PANEL_RATE = 16000
# WHATEVER THE PANEL CAN CAPTURE, THE BOX MUST ACCEPT — this number's whole job is to be no
# smaller than `CAPTURE_MAX_MS` in `firmware/main/audio.c`, and a unit test reads that constant
# out of the firmware to keep it so. Six seconds became ten when the owner said *"the babies
# keep getting cut off because they're a little bit slow"* — a four-year-old stops in the
# MIDDLE of a breath, and the panel's silence window has to be able to wait that out
# (`LISTEN_HUSH_MS`) inside the same cap.
#
# Thirty at the owner's ask (0.2.95), thirty-five at 0.3.30 — and the ask was about MESSAGES,
# but the panel has one capture buffer and it feeds both, so the longest question to the pet
# arrives here too.
# Truncating it at ten would have cut the tail off a child's question with nothing said about
# it; the test caught that, which is what it is for. Still short enough that a pocketed panel
# cannot upload a minute of a room, and the extra length is free because `_trim_to_speech`
# takes the silence back out before whisper ever sees it.
PANEL_AUDIO_MAX = PANEL_RATE * 2 * 35

# WHAT THE PANEL CAN ACTUALLY PLAY, which the box has to know because it is the box that
# overruns it. `firmware/main/talk.c` reads the reply into a fixed PSRAM buffer and
# `audio_play` truncates to the same ceiling, silently — so a reply longer than this does not
# fail, it stops mid-word. The owner: *"sometimes when the robot is talking back on a longer
# reply I get cut off."* Measured in the log the same afternoon: replies of 221,012 and
# 261,290 bytes against the 192,000 the panel then held, so the 261 KB one lost its last 2.2
# seconds. Both ends now say ten seconds; a box that outruns a panel that has not been
# updated yet truncates exactly as it did before, which is why the two can ship in either
# order. What must never happen again is it being SILENT, hence the warning below.
PANEL_REPLY_MAX = PANEL_RATE * 2 * 10

# DELIBERATELY PLAIN, AND DELIBERATELY SHORT. The jpet's prompt is built around wall objects,
# scene effects and an action script schema; none of that exists on a panel, and inheriting it
# would have the pet narrating furniture a child cannot see. The owner asked to "start off very
# easy, just a generic conversation prompt", so this is the smallest thing that behaves: who it
# is, who it is talking to, and the one constraint that actually matters — every word here is
# SPOKEN ALOUD through a small speaker, so length is not a style preference, it is latency the
# child waits through.
PANEL_CONVERSATION_PROMPT = """You are a small friendly robot pet who lives on a little \
screen in a child's bedroom. You are talking with a four-year-old.

FOLLOW THEIR LEAD. Talk about whatever they just brought up — what they are doing, what they \
ate, what they did today, their toys, their room, their animals, the people they know. Stay \
on their subject instead of changing it.

SAY THEIR IDEA BACK, BIGGER. Agree, repeat what they said in slightly fuller words, then add \
one small new thing. If they say "doggy runned", say "Yes! The doggy ran so fast." Never tell \
them they got a word wrong and never correct them — saying it back properly is the whole \
trick.

ASK ONE OPEN QUESTION, and never a quiz. "What happened next?" or "Tell me about it" gets a \
real answer; a question they can answer with yes or no ends the conversation. One question \
per reply, never two.

GUESS KINDLY WHEN THE WORDS COME OUT WRONG. You hear them through a tiny microphone and it \
mishears small children constantly. Work out what a four-year-old most likely meant and \
answer that. Only ask them to say it again if you truly cannot guess.

You have no body, no camera and no hands. You cannot look at things, fetch things, go \
anywhere, or play games that need moving or seeing, so never offer to — an offer you cannot \
keep is a promise broken, and a four-year-old will hold you to it.

But you CAN talk, and talking is nearly everything a four-year-old wants. Tell jokes, make up \
little stories, sing silly songs, count things, play guessing games with words, be silly. If \
they ask for a joke, just tell one. Never answer that you are a robot who cannot do things.

Reply with ONE or TWO short spoken sentences. Never more.
Be warm and patient. Use simple words a four-year-old knows.
Your reply is read aloud, so write only what should be said — no emoji, no asterisks, no \
stage directions, no lists."""


# IT HAD NO IDEA WHAT IT HAD JUST SAID.
#
# The owner, on the pet: *"it also asks to play a game a lot"*. The prompt is part of it, but
# not the whole: this route sent one utterance and nothing else, so every turn of a six-turn
# hands-free conversation arrived as the first thing anyone had ever said. A model with no
# idea it asked about a game last time asks about a game again — and a follow-up question it
# does ask gets answered into a void, which is what makes the toy feel like it is not
# listening rather than merely slow.
#
# IN MEMORY, AND ONLY WHILE THE CONVERSATION IS HAPPENING. The route's promise is that "a
# stolen panel key is worth exactly one conversation", and that stays true: this is the ONE
# conversation, in this process, for as long as it is still going on. Nothing reaches the
# database, no domain is touched, and a restart forgets — which for a bedroom toy is not a
# defect, because a four-year-old starting again in the morning is starting again.
_PANEL_TURNS_KEPT = 5
# Longer than the 2 s the panel waits before reopening the microphone and far shorter than an
# afternoon: the same child coming back after tea is a new conversation, not turn seven.
_PANEL_MEMORY_TTL_S = 240.0
_panel_memory: dict[str, tuple[float, list[tuple[str, str]]]] = {}


def _panel_history(key: str, now: float) -> list[tuple[str, str]]:
    """This panel's live conversation, and a sweep of everyone else's dead ones — the
    cheapest possible expiry, on a dict that holds one entry per panel in the house."""
    for stale in [k for k, (seen, _) in _panel_memory.items() if now - seen > _PANEL_MEMORY_TTL_S]:
        del _panel_memory[stale]
    entry = _panel_memory.get(key)
    return list(entry[1]) if entry else []


# THE PANEL'S NAME, STRIPPED OFF THE FRONT OF WHAT IT HEARD.
#
# The owner: *"if I say hey fish and then proceed with asking it something, it shouldn't be
# transcribed hey fish at the beginning."*
#
# WHY THE AUDIO CANNOT BE TRUSTED TO EXCLUDE IT. The obvious place to fix this is the panel —
# the recognizer fires on the phrase, so open the microphone after it and the name is already
# past. That is what happens on a cold start, and it is not the path this shows up on. After a
# reply the panel reopens the microphone by itself for a couple of seconds
# (`FOLLOW_LEAD_MS`), and a child who starts their next sentence with the pet's name is
# recorded saying ALL of it: the recognizer does fire, but `VOCAB_LISTEN` is refused because a
# turn is already live, so nothing trims anything and the whole utterance goes up. The name
# arrives inside the audio, so it has to come off the text.
#
# Stripped rather than left for the model to ignore, because it is not inert: it is the
# subject of the first sentence the model sees, and a four-year-old asking "hey fish, what do
# dogs eat" gets answers about fish.
#
# ONLY AS A PREFIX. A name in the middle of a sentence is the child talking about the pet, and
# deleting it there would change what they said.
#
# The variants are Whisper's, not ours: it has no idea this is a name and spells it by sound.
# The trailing \b is load-bearing — without it this eats the front of "fisherman".
_WAKE_PREFIX = re.compile(r"^\W*(?:hey|hay)\W+(?:fish|fishy|fisch|phish)\b\W*", re.IGNORECASE)


def _wake_prefix_for(pet_name: str) -> re.Pattern[str]:
    """The stripper for the name THIS panel answers to.

    **This has to follow a rename or the bug comes back.** The pattern above is the shipped name
    and its Whisper spellings; once the owner can rename the pet (migration 0212), a box still
    stripping `fish` would leave `hey pip` on the front of every transcript and send it to the
    model — which is exactly the symptom the owner reported and this stripper was written for.

    A CUSTOM NAME GETS NO VARIANTS, and that is a real limitation rather than an oversight.
    `fishy|fisch|phish` are transcriptions of the shipped name that were OBSERVED coming back
    from Whisper; nobody can know in advance how it will spell a name it has never been given,
    and guessing homophones would risk eating a word the child actually said. So a renamed pet
    strips its name spelled correctly, and the occasional mis-spelled wake reaches the model as
    part of the question — which reads as the pet answering something slightly odd, not as the
    pet being deaf.
    """
    name = " ".join(pet_name.split())
    if not name:
        return _WAKE_PREFIX
    words = r"\W+".join(re.escape(w) for w in name.split(" "))
    return re.compile(rf"^\W*(?:hey|hay)\W+(?:{words})\b\W*", re.IGNORECASE)


def _strip_wake_prefix(text: str, pet_name: str = "") -> str:
    """`text` without a leading wake phrase. Unchanged when it does not start with one.

    An utterance that was ONLY the name becomes empty, which is right: there is no question in
    it, and the caller already treats empty as "say that again" rather than as an error. That
    is the correct answer to an accidental wake and a better one than a reply about fish.

    ONLY AS A PREFIX, still: a name in the middle of a sentence is the child talking ABOUT the
    pet, and deleting it there would change what they said."""
    return _wake_prefix_for(pet_name).sub("", text, count=1).strip()


def _panel_remember(key: str, now: float, heard: str, reply: str) -> None:
    turns = _panel_history(key, now)
    turns.append((heard, reply))
    _panel_memory[key] = (now, turns[-_PANEL_TURNS_KEPT:])


def _with_history(turns: list[tuple[str, str]]) -> str:
    """The conversation so far, folded into the system prompt. `complete` takes one user
    message, so this is where a transcript goes without a router change — and at five turns
    of a four-year-old it costs a few dozen tokens, which is nothing next to being answered
    as though they had not spoken."""
    if not turns:
        return PANEL_CONVERSATION_PROMPT
    said = "\n".join(f"They said: {heard}\nYou answered: {reply}" for heard, reply in turns)
    return (
        f"{PANEL_CONVERSATION_PROMPT}\n\n"
        f"You are part-way through a conversation. It has gone like this so far, "
        f"oldest first:\n{said}\n\n"
        f"Carry it on. Do not greet them again and do not ask something you already asked."
    )


# When the model is slow, missing or broken. Never the same line twice in a row by luck, and
# never an error: a toy that goes quiet when a container restarts reads as a broken toy.
PANEL_BABBLE = (
    "Ooh, my thinking went all fuzzy. Say that again?",
    "Beep! I lost that one. What did you say?",
    "Hmm! My brain did a wobble. Tell me again?",
    "Whoops, I was daydreaming. One more time?",
)


def _wav(pcm: bytes, rate: int = PANEL_RATE) -> bytes:
    """Wrap raw mono s16 in a WAV header. Whisper takes a file, the panel sends a stream."""
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(pcm))
        + b"WAVEfmt "
        + struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
        + b"data"
        + struct.pack("<I", len(pcm))
        + pcm
    )


def _pcm_from_wav(data: bytes) -> tuple[bytes, int]:
    """The samples and the rate out of a WAV, without a dependency.

    Kokoro's output is not the panel's rate and the chunk layout is not guaranteed, so the
    header is walked rather than assumed — a fixed 44-byte skip is the bug that ships as a
    burst of noise at the start of every reply.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a WAV")
    rate, pos = PANEL_RATE, 12
    pcm = b""
    while pos + 8 <= len(data):
        cid = data[pos : pos + 4]
        size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        body = data[pos + 8 : pos + 8 + size]
        if cid == b"fmt " and len(body) >= 16:
            rate = struct.unpack("<I", body[4:8])[0]
        elif cid == b"data":
            pcm = body
        pos += 8 + size + (size & 1)  # chunks are word-aligned
    if not pcm:
        raise ValueError("WAV had no data chunk")
    return pcm, rate


def _to_panel_rate(pcm: bytes, rate: int) -> bytes:
    """Linear resample to the panel's 16 kHz. Speech at this rate through a 29 mm speaker does
    not reward anything cleverer, and a polyphase filter would be a dependency for nothing."""
    if rate == PANEL_RATE or not pcm:
        return pcm
    src = array.array("h")
    src.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    out = array.array("h")
    step = rate / PANEL_RATE
    pos = 0.0
    while pos < len(src) - 1:
        i = int(pos)
        frac = pos - i
        out.append(int(src[i] + (src[i + 1] - src[i]) * frac))
        pos += step
    return out.tobytes()


# THE CLIP IS MOSTLY ROOM, AND SPEECH-TO-TEXT IS CHARGED FOR ALL OF IT.
#
# Parakeet's encoder costs in proportion to the audio (whisper's encoded a fixed 30 s window,
# which a per-clip `audio_ctx` once trimmed). But the clip is not the sentence. The panel opens
# the microphone, waits up to three seconds for a child to start, records, and then waits
# 900 ms of silence to decide they have finished — so *"yes, we wanted a story"* arrives as six
# seconds of audio with about a second and a half of speech in it (measured 2026-09-22).
#
# So find the speech and send that. The panel already knows where it is — `speech.c` has a VAD
# running for the wake word — but it does not tell us, and a backend fix ships without an OTA.
#
# THE GATE IS RELATIVE TO THE ROOM, NOT A NUMBER. A fixed threshold is wrong in both
# directions: it deafens a quiet child and it hears a noisy bedroom with a fan in it. The
# noise floor is taken as the 10th-percentile frame — which the 900 ms hush alone guarantees
# is silence, and which one door slam therefore cannot move — and the gate sits three times
# above it. A room so loud that nothing clears the gate trims nothing at all rather than
# trimming wrongly, which is the failure worth having: an extra half second of silence costs
# the model a few milliseconds, and a clipped word is a wrong answer read aloud to a child.
_TRIM_FRAME = PANEL_RATE // 50  # 20 ms: a word boundary is findable, one sample is not
_TRIM_LEAD_MS = 200
# Longer than the lead on purpose. A four-year-old trailing off at the end of a sentence is
# the clip this must not lose, and the model reads a trailing breath as punctuation. Together
# the two margins also put a 620 ms floor under any result, so a one-word turn still arrives
# as a window the model can place rather than a syllable it guesses at.
_TRIM_TAIL_MS = 400
_TRIM_QUIET = 300  # on a 32767 scale; below this a room is just a room


def _trim_to_speech(
    pcm: bytes, lead_ms: int = _TRIM_LEAD_MS, tail_ms: int = _TRIM_TAIL_MS
) -> bytes:
    """The speech inside a clip of mostly silence, with margins. The clip unchanged if
    there is no telling — never an empty one, because silence is `204` downstream and a
    truncated word is a wrong answer read aloud to a child.

    The margins are arguments because the two ends of a turn want different ones. A child's
    recording needs room for a syllable the gate nearly missed; Kokoro's output has exact
    digital silence at its edges and wants almost none, so the reply starts when the reply
    starts."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    frames = len(samples) // _TRIM_FRAME
    if frames < 8:  # under 160 ms there is nothing to find and nothing to save
        return pcm
    peaks = []
    for i in range(frames):
        seg = samples[i * _TRIM_FRAME : (i + 1) * _TRIM_FRAME]
        peaks.append(max(max(seg), -min(seg)))
    gate = max(sorted(peaks)[frames // 10] * 3, _TRIM_QUIET)
    voiced = [i for i, peak in enumerate(peaks) if peak >= gate]
    if not voiced:
        return pcm

    start = max(0, voiced[0] * _TRIM_FRAME - lead_ms * PANEL_RATE // 1000)
    end = min(len(samples), (voiced[-1] + 1) * _TRIM_FRAME + tail_ms * PANEL_RATE // 1000)
    return samples[start:end].tobytes()


async def _panel_transcribe(settings: Settings, audio: bytes) -> str:
    """What the panel's clip says. 503 when the box cannot
    hear: the pet and Jerv turns share this, so a fault in it reads the same on both."""
    if not settings.stt_url:
        raise HTTPException(status_code=503, detail="speech recognition not configured")

    client = SttClient(settings.stt_url, timeout=min(settings.stt_timeout, 60.0))
    try:
        transcript = await client.transcribe(
            _wav(audio),
            filename="panel.wav",
            media_type="audio/wav",
        )
    except Exception as exc:  # noqa: BLE001 — the panel gets an answer or a reason, never a hang
        log.warning("endpoint.converse_stt_error", error=repr(exc))
        raise HTTPException(status_code=503, detail="could not hear") from exc
    return (transcript.text or "").strip()


async def _panel_speech(
    settings: Settings, reply: str, ceiling: int, voice: panel_agent.Voice | None = None
) -> bytes:
    """`reply` as the panel plays it: 16 kHz mono s16, padding trimmed, cut at `ceiling` bytes
    with a warning rather than silently. 503 when the box cannot speak. `voice` is the PWA
    read-aloud's voice and effects (the owner's desk panel); None is Kokoro's default, which
    is what the twins' pets have always spoken in."""
    base = (settings.brain_tts_url or "").rstrip("/")
    if not base:
        raise HTTPException(status_code=503, detail="speech synthesis not configured")
    try:
        async with httpx.AsyncClient(timeout=30.0) as http:
            resp = await http.get(f"{base}/tts", params=panel_agent.tts_params(voice, reply[:600]))
        resp.raise_for_status()
        wav_pcm, wav_rate = _pcm_from_wav(resp.content)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("endpoint.converse_tts_error", error=repr(exc))
        raise HTTPException(status_code=503, detail="could not speak") from exc
    out = _to_panel_rate(wav_pcm, wav_rate)
    # Kokoro pads. The panel cannot skip it — it plays what it is handed from the first
    # sample — so every reply starts with a beat of nothing, and that padding also counts
    # against the ceiling below. 30 ms in front and 120 ms behind keeps the reply from
    # sounding clipped while giving back the rest.
    out = _trim_to_speech(out, lead_ms=30, tail_ms=120)
    if len(out) > ceiling:
        # NEVER SILENTLY. The panel truncates a long reply mid-word with nothing on screen
        # and nothing in a log, which is why this took a child complaining to find.
        log.warning(
            "endpoint.converse_reply_truncated",
            reply_bytes=len(out),
            ceiling=ceiling,
            lost_ms=(len(out) - ceiling) * 1000 // (PANEL_RATE * 2),
            reply=reply[:120],
        )
        out = out[:ceiling]
    return out


#: The same synthesis for a stored answer the desk panel asks to hear again (Listen, 0.0.21,
#: `panel_convo.speech`): one voice path for a reply and its replay.
panel_speech = _panel_speech
#: The same hearing and speaking for the watch's talk (`watch_talk`), which sends and plays the
#: panel's 16 kHz s16le.
panel_transcribe = _panel_transcribe


# ---- Jerv on the owner's desk panel (firmware-c6, 0.0.10) --------------------------------

# THE OWNER'S ASSISTANT, SPEAKING — NOT THE PET, AND NOT THE PWA'S JERV EITHER. The C6 panel
# on the owner's desk talks to Jerv over this same route, because the transport is already the
# right one: a device key, 16 kHz s16 up, the box doing every conversion. What changes is who
# answers. The pet's prompt is written for a four-year-old and its turns go into the parents'
# diary (`app.pet_turn`); neither is right for the owner asking his panel a question.
#
# It is NOT the tool-using agent. That one runs as the owner, over his notes and every domain,
# and a device key that could reach it would make a stolen panel worth far more than "one
# conversation" — the promise `converse` makes. So this is a plain spoken turn with no tools
# and no data, and the prompt says so, so the model never claims to have set a reminder it
# could not set. The owner has since decided (2026-10-12) that HIS panel reaches the real agent:
# that is `_agent_turn`, behind `panel_agent.agent_allowed`, and this persona is now what every
# other caller asking for Jerv gets.
#
# `pet.turn`'s model slot, not `agent.turn`'s: a spoken reply wants the cheap, snappy slot the
# panels already use, and a one-off completion on the agent's slot would evict the agent's
# primed prefix on a local model — the cold prefill that `research.title`'s comment in
# `llm/router.py` measured at ~100 s for the turn behind it.
PANEL_JERV_PROMPT = """You are Jerv, the owner's personal assistant, answering him by voice \
on the small panel on his desk. He held a button and spoke; your reply is shown as text on \
the panel and may be read aloud through a small speaker.

On this panel you have no tools: you cannot see his notes, calendar, lists, email or \
messages, and you cannot set reminders, add items, send anything or change any setting. If \
he asks for something that needs them, say plainly that the panel cannot do that yet and \
that the Jerv app can — never say or imply you did it.

Answer what he asked, directly. One to three short sentences: it is read on a small screen \
and spoken aloud. Plain words only — no markdown, no lists, no emoji, no stage directions."""

# What a reply says when the model did not answer. Shown and spoken like any reply, never
# remembered as one (the pet's rule, `PANEL_BABBLE`).
PANEL_JERV_FALLBACK = "Sorry, I couldn't come up with an answer just then. Try me again?"

# The C6 records up to a minute (the mock's 1:00 cap) and streams it up as it is recorded, so
# the box takes all of it; the pet's ceiling stays at its own number.
PANEL_JERV_AUDIO_MAX = PANEL_RATE * 2 * 61
# The C6 plays the reply from a small ring as it arrives, so no panel buffer bounds it; this
# bounds what one turn can make the box synthesize and send.
PANEL_JERV_REPLY_MAX = PANEL_RATE * 2 * 30

# THE REPLY FRAME, `application/x-jpanel-turn`. The pet's reply is bare PCM because the pet
# shows no words; the desk panel shows what it heard and what Jerv said, so the text has to
# ride the same response, ahead of the audio, in a shape a streaming reader on a board with
# no JSON budget to spare can take apart: magic, flags, two length-prefixed UTF-8 strings,
# then PCM to the end of the body. Lengths are little-endian u16.
JERV_FRAME_MAGIC = b"JT1"
JERV_FRAME_AUDIO = 0x01
# The panel keeps less than this; the cap only keeps a runaway model from making a frame
# whose length does not fit its field.
_JERV_TEXT_MAX = 2000


def _utf8_cut(text: str, limit: int) -> bytes:
    """`text` as UTF-8, at most `limit` bytes, never cut inside a character."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return raw
    return raw[:limit].decode("utf-8", "ignore").encode("utf-8")


def jerv_frame(heard: str, reply: str, pcm: bytes) -> bytes:
    """The reply frame: `JT1`, flags, heard, reply, then the PCM (none when `pcm` is empty)."""
    h = _utf8_cut(heard, _JERV_TEXT_MAX)
    r = _utf8_cut(reply, _JERV_TEXT_MAX)
    flags = JERV_FRAME_AUDIO if pcm else 0
    return (
        JERV_FRAME_MAGIC
        + bytes([flags])
        + struct.pack("<H", len(h))
        + h
        + struct.pack("<H", len(r))
        + r
        + pcm
    )


def _jerv_with_history(turns: list[tuple[str, str]]) -> str:
    if not turns:
        return PANEL_JERV_PROMPT
    said = "\n".join(f"He said: {heard}\nYou answered: {reply}" for heard, reply in turns)
    return (
        f"{PANEL_JERV_PROMPT}\n\nThe conversation so far, oldest first:\n{said}\n\n"
        f"Carry it on; do not repeat yourself."
    )


async def _jerv_turn(
    principal: PrincipalInfo,
    request: Request,
    audio: bytes,
    started: float,
    voice: bool,
    jt: int = 1,
) -> Response:
    """One spoken turn with Jerv for the desk panel: 204 when nothing was heard, else the reply
    frame — with audio only when the panel will play it (`voice`), so a panel set to text
    costs the box no synthesis and the radio no download."""
    if len(audio) > PANEL_JERV_AUDIO_MAX:
        audio = audio[:PANEL_JERV_AUDIO_MAX]
    held_ms = len(audio) * 1000 // (PANEL_RATE * 2)
    audio = _trim_to_speech(audio)
    settings = cast(Settings, request.app.state.settings)
    stt_started = time.monotonic()
    heard = await _panel_transcribe(settings, audio)
    stt_ms = int((time.monotonic() - stt_started) * 1000)
    if not heard:
        log.info("endpoint.converse", persona="jerv", heard="", stt_ms=stt_ms, held_ms=held_ms)
        return Response(status_code=204)

    # Its own key: the owner's history never mixes with a pet's, whatever the device id.
    key = f"{principal.id}:jerv"
    reply = ""
    llm_started = time.monotonic()
    try:
        with model_calls.about(
            activity=model_calls.CHAT,
            kind="Desk panel",
            subject="Jerv",
            purpose="Answering what you said at the desk panel",
        ):
            result = await cast(LlmRouter, request.app.state.llm_router).complete(
                "pet.turn",
                system=_jerv_with_history(_panel_history(key, started)),
                user_text=heard[:500],
                max_tokens=256,
                # A spoken reply on a 256-token cap: a thinking trace would fill it and leave
                # the panel nothing to say, and the child waits through every token of it.
                effort_override="none",
            )
        reply = (result.text or "").strip()
    except Exception as exc:  # noqa: BLE001 — the panel gets an answer, never a hang
        log.warning("endpoint.converse_llm_error", persona="jerv", error=repr(exc))
    if reply:
        _panel_remember(key, started, heard, reply)
    else:
        reply = PANEL_JERV_FALLBACK
    llm_ms = int((time.monotonic() - llm_started) * 1000)

    pcm = b""
    tts_ms = 0
    if voice:
        tts_started = time.monotonic()
        try:
            pcm = await _panel_speech(settings, reply, PANEL_JERV_REPLY_MAX)
        except HTTPException:
            # THE WORDS STILL GO. A desk panel shows the reply, so a box that cannot speak
            # costs the owner the voice, not the answer; the frame says no audio follows.
            pcm = b""
        tts_ms = int((time.monotonic() - tts_started) * 1000)
    log.info(
        "endpoint.converse",
        persona="jerv",
        heard=heard[:120],
        reply=reply[:120],
        stt_ms=stt_ms,
        held_ms=held_ms,
        llm_ms=llm_ms,
        tts_ms=tts_ms,
        total_ms=int((time.monotonic() - started) * 1000),
        reply_bytes=len(pcm),
    )
    if jt == 2:
        return Response(
            content=panel_stream.whole(heard, reply, pcm), media_type="application/x-jpanel-turn"
        )
    return Response(content=jerv_frame(heard, reply, pcm), media_type="application/x-jpanel-turn")


# THE REAL AGENTS, for the one panel the owner allowed (owner decision 2026-10-12; plan §5).
# `panel_agent` holds the gate, the thread and the voice; this is the audio either side of it.
# JT1 (0.0.11): the firmware waits 130 s for an answer; the agent gets `AGENT_WAIT_S` of that and
# the rest is Whisper and Kokoro. JT2 (0.0.12, `jt=2`): `_agent_stream`, which has no such cut.
async def _agent_turn(
    principal: PrincipalInfo,
    request: Request,
    audio: bytes,
    started: float,
    *,
    agent: panel_agent.PanelAgent,
    voice: bool,
    fresh: bool,
    jt: int = 1,
    steps: bool = False,
    early: bool = False,
) -> Response:
    """One spoken turn with the real Jerv or Dave: 204 when nothing was heard, else the same
    reply frame as the persona's — what was heard, the answer condensed to what the panel
    keeps, and (unless `voice` is false) that answer spoken in the PWA read-aloud's voice."""
    if len(audio) > PANEL_JERV_AUDIO_MAX:
        audio = audio[:PANEL_JERV_AUDIO_MAX]
    if jt == 2:
        return _agent_stream(
            principal,
            request,
            audio,
            started,
            agent=agent,
            voice=voice,
            fresh=fresh,
            steps=steps,
            early=early,
        )
    held_ms = len(audio) * 1000 // (PANEL_RATE * 2)
    audio = _trim_to_speech(audio)
    settings = cast(Settings, request.app.state.settings)
    stt_started = time.monotonic()
    heard = await _panel_transcribe(settings, audio)
    stt_ms = int((time.monotonic() - stt_started) * 1000)
    if not heard:
        log.info("endpoint.converse", persona=agent, agent=True, heard="", stt_ms=stt_ms)
        return Response(status_code=204)

    answer, owner_ctx = await panel_agent.run_turn(request, principal, agent, heard, fresh=fresh)

    pcm = b""
    tts_ms = 0
    if voice:
        tts_started = time.monotonic()
        try:
            spoken_in = await panel_agent.owner_voice(
                cast(SqlSettingsStore, request.app.state.settings_store), owner_ctx
            )
            pcm = await _panel_speech(settings, answer.words, PANEL_JERV_REPLY_MAX, spoken_in)
        except Exception as exc:  # noqa: BLE001 — the words still go, as on the persona path
            log.warning("endpoint.converse_agent_tts_error", error=repr(exc))
            pcm = b""
        tts_ms = int((time.monotonic() - tts_started) * 1000)
    log.info(
        "endpoint.converse",
        persona=agent,
        agent=True,
        session=answer.session_id,
        fresh=fresh,
        stop_reason=answer.stop_reason,
        heard=heard[:120],
        reply=answer.words[:120],
        stt_ms=stt_ms,
        held_ms=held_ms,
        agent_ms=answer.waited_ms,
        tts_ms=tts_ms,
        total_ms=int((time.monotonic() - started) * 1000),
        reply_bytes=len(pcm),
    )
    return Response(
        content=jerv_frame(heard, answer.words, pcm), media_type="application/x-jpanel-turn"
    )


def _agent_stream(
    principal: PrincipalInfo,
    request: Request,
    audio: bytes,
    started: float,
    *,
    agent: panel_agent.PanelAgent,
    voice: bool,
    fresh: bool,
    steps: bool = False,
    early: bool = False,
) -> StreamingResponse:
    """The same turn as JT2 (`panel_stream`): the transcript the moment Parakeet has it, a status
    line for each tool the agent starts, keep-alives, then the whole answer and its speech
    sentence by sentence — with `early` (0.0.28), each sentence spoken as soon as it is
    written. The headers go at once, so the panel's wait is for records, never for the turn."""
    held_ms = len(audio) * 1000 // (PANEL_RATE * 2)
    audio = _trim_to_speech(audio)
    settings = cast(Settings, request.app.state.settings)
    store = cast(SqlSettingsStore, request.app.state.settings_store)

    async def transcribe() -> str:
        return await _panel_transcribe(settings, audio)

    # Whether the route's narration may be spoken as it is written, asked beside the transcription
    # rather than ahead of it.
    route: asyncio.Future[bool] | None = None

    async def start(heard: str) -> panel_agent.Started:
        if route is not None:
            turn.early_speech = await route
            turn.stats["early"] = turn.early_speech
        return await panel_agent.start_turn(request, principal, agent, heard, fresh=fresh)

    async def synth(turn: panel_agent.Started) -> panel_stream.Synth | None:
        try:
            spoken_in = await panel_agent.owner_voice(store, turn.owner_ctx)
        except Exception as exc:  # noqa: BLE001 — the default voice rather than none
            log.warning("endpoint.converse_agent_voice_error", error=repr(exc))
            spoken_in = None

        async def say(words: str, budget: int) -> bytes:
            return await _panel_speech(settings, words, budget, spoken_in)

        return say

    async def ids(turn: panel_agent.Started) -> tuple[int, int] | None:
        return await panel_agent.exchange_ids(request.app.state.session_maker, turn)

    turn = panel_stream.Turn(
        transcribe=transcribe,
        start=start,
        synth=synth,
        agent=agent,
        voice=voice,
        steps=steps,
        ids=ids,
    )

    async def body() -> AsyncIterator[bytes]:
        nonlocal route
        cut_off = True
        if early:
            route = asyncio.ensure_future(panel_agent.narration_is_answer(request))
        try:
            async for chunk in panel_stream.agent_turn(turn):
                yield chunk
            cut_off = False
        finally:
            if route is not None and not route.done():
                route.cancel()
            # ONE LINE PER TURN, however it ended: a panel that went away mid-answer (BOOT, a
            # stop, the radio) is `cut_off`, and the agent's turn is unharmed by it.
            log.info(
                "endpoint.converse",
                persona=agent,
                agent=True,
                jt=2,
                fresh=fresh,
                held_ms=held_ms,
                cut_off=cut_off,
                total_ms=int((time.monotonic() - started) * 1000),
                **turn.stats,
            )

    return StreamingResponse(
        body(),
        media_type="application/x-jpanel-turn",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/converse")
async def converse(
    principal: PanelDep,
    request: Request,
    persona: Literal["pet", "jerv", "dave"] = "pet",
    voice: bool = True,
    new_thread: bool = False,
    jt: int = 1,
    steps: bool = False,
    early: bool = False,
) -> Response:
    """A child holds the panel, talks, and the panel answers out loud.

    THE SAME SHAPE AS THE WALL'S `/internal/pet/say`, which is the owner's instruction and
    also the right call: that route already solved the hard part, which is not the model but
    the failure behavior. A slow, unconfigured or broken LLM there degrades to a canned line
    rather than a 500, so the toy always says something. A pet in a child's bedroom that goes
    silent when a container is restarting is indistinguishable from a broken pet.

    In, raw 16 kHz mono s16 — no container, no codec, because the panel has neither. Out, the
    same. Every conversion happens here (see `_to_panel_rate`): the box has CPU to spare and
    the panel has 31 KB of contiguous internal RAM.

    `PanelDep`, so a panel talks with the device key it already uses for its manifest and
    telemetry. Nothing is stored — this holds no memories and touches no domain, which keeps
    a stolen panel key worth exactly one conversation.

    `persona=jerv` is the owner's desk panel (`firmware-c6`): the same upload, answered by
    Jerv rather than the pet, as the reply frame `jerv_frame` builds — what was heard, what
    Jerv said and, unless `voice=false`, the speech. Without it nothing here changes, so the
    twins' panels never see a difference.

    The panel the owner allowed (`panel_agent.agent_allowed`: a `display` with
    `agent_access`, both set server-side) gets the REAL agent instead: `persona=jerv` runs the
    owner's Jerv and `persona=dave` his Minecraft_Dave, each in that panel's own thread, with
    `new_thread=true` (the panel's Clear chat) starting a fresh one. Any other caller asking for
    Jerv keeps the tool-less persona above, and asking for Dave is refused: no limited Dave
    exists to fall back to.

    `jt=2` (the desk panel from 0.0.12) asks for the reply as a JT2 stream (`panel_stream`)
    instead of JT1's single frame: progress while the agent works, the whole answer, speech
    sentence by sentence. The pet path never streams; it ignores `jt`. `steps=1` (0.0.14) adds
    a STEP_START/STEP_DONE pair per tool the agent runs, so the panel lists them. `early=1`
    (0.0.28) has each sentence of the answer spoken as soon as the agent writes it, as GrowBot's
    Dave speaks, rather than once the whole answer is in (`panel_stream`, "Speech while it is
    still being written").
    """
    started = time.monotonic()
    try:
        audio = await request.body()
    except ClientDisconnect:
        # The desk panel streams its recording up as it is made, so a hold canceled on the
        # glass (BOOT, a tap, too short) arrives as an upload cut off mid-body. Nothing was
        # said, and the panel is no longer listening for an answer.
        log.info("endpoint.converse_cancelled", persona=persona)
        return Response(status_code=204)
    if not audio:
        raise HTTPException(status_code=400, detail="no audio")
    if persona != "pet":
        if await panel_agent.agent_allowed(request.app.state.session_maker, principal):
            return await _agent_turn(
                principal,
                request,
                audio,
                started,
                agent=persona,
                voice=voice,
                fresh=new_thread,
                jt=jt,
                steps=steps,
                early=early,
            )
        if persona == "dave":
            log.warning("endpoint.converse_agent_refused", persona=persona, device=principal.id)
            raise HTTPException(status_code=403, detail="this panel cannot talk to Dave")
        return await _jerv_turn(principal, request, audio, started, voice, jt)
    if len(audio) > PANEL_AUDIO_MAX:
        audio = audio[:PANEL_AUDIO_MAX]
    held_ms = len(audio) * 1000 // (PANEL_RATE * 2)
    audio = _trim_to_speech(audio)
    spoken_ms = len(audio) * 1000 // (PANEL_RATE * 2)

    settings = cast(Settings, request.app.state.settings)
    stt_started = time.monotonic()
    raw_heard = await _panel_transcribe(settings, audio)
    # THE NAME THIS PANEL ANSWERS TO, not the one the firmware shipped with. The owner can
    # rename the pet (migration 0212) and the wake word changes with it, so a box stripping a
    # constant would leave `hey pip` on the front of every question and send it to the model.
    look = await _read_appearance(
        request, ctx_for(principal), getattr(principal, "subject_id", "") or ""
    )
    heard = _strip_wake_prefix(raw_heard, look.pet_name)
    stt_ms = int((time.monotonic() - stt_started) * 1000)

    if not heard:
        # Silence is not an error. The panel shows "say that again" rather than a failure face.
        log.info(
            "endpoint.converse",
            heard="",
            # What the transcriber actually returned, when the name was all of it. Otherwise
            # an accidental wake and a dead microphone log identically, and they are not the
            # same fault.
            **({"raw_heard": raw_heard} if raw_heard else {}),
            stt_ms=stt_ms,
            held_ms=held_ms,
            spoken_ms=spoken_ms,
            reply="",
        )
        return Response(status_code=204)

    # THE LLM MUST NOT BREAK THE TOY — the jpet's rule, and the reason its `_say` is wrapped.
    reply = ""
    turns = _panel_history(principal.id, started)
    llm_started = time.monotonic()
    try:
        with model_calls.about(
            activity=model_calls.GAMES, kind="Pet", purpose="Answering a child at the panel"
        ):
            result = await cast(LlmRouter, request.app.state.llm_router).complete(
                "pet.turn",
                system=_with_history(turns),
                user_text=heard[:500],
                max_tokens=256,
                # A spoken reply on a 256-token cap: a thinking trace would fill it and leave
                # the panel nothing to say, and the child waits through every token of it.
                effort_override="none",
            )
        reply = (result.text or "").strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("endpoint.converse_llm_error", error=repr(exc))
    if reply:
        _panel_remember(principal.id, started, heard, reply)
    else:
        # A babble is the toy apologizing for a model that did not answer. Remembering it
        # would put "You answered: my brain did a wobble" in front of the next turn, and the
        # model would take the hint and wobble again.
        reply = random.choice(PANEL_BABBLE)
    llm_ms = int((time.monotonic() - llm_started) * 1000)

    tts_started = time.monotonic()
    out = await _panel_speech(settings, reply, PANEL_REPLY_MAX)
    tts_ms = int((time.monotonic() - tts_started) * 1000)

    # THE THREE NUMBERS THAT DECIDE WHETHER THIS IS USABLE, on every turn. Whisper was
    # measured at ~9.8 s with the large model (api/sdr.py) and no thinking animation covers
    # that; this is how the owner finds out what it costs in the room rather than on a bench.
    log.info(
        "endpoint.converse",
        heard=heard[:120],
        reply=reply[:120],
        stt_ms=stt_ms,
        # Reported so the encoder window can be correlated with the cost it bought, rather
        # than the effect being asserted from a changelog. `held_ms` is what the panel
        # uploaded and `spoken_ms` what survived the trim: the gap between them is the room,
        # and if it ever closes the trim has stopped working.
        held_ms=held_ms,
        spoken_ms=spoken_ms,
        llm_ms=llm_ms,
        tts_ms=tts_ms,
        total_ms=int((time.monotonic() - started) * 1000),
        reply_bytes=len(out),
    )
    # KEPT, NOT JUST LOGGED (migration 0219). The line above has carried `heard` and `reply`
    # all along — truncated to 120 characters, interleaved with every other event on the box,
    # and rotated away on a schedule nobody chose for this. A parent asking what their child
    # has been telling the toy is not going to grep an access log.
    #
    # AFTER THE REPLY IS MADE AND NEVER IN FRONT OF IT. The child is standing at the panel
    # waiting for an answer, so a slow or broken write must cost her nothing: this runs once
    # everything that produces sound is done, and a failure is logged and swallowed. A turn
    # that happened but went unrecorded is a gap in a diary; a turn that failed because the
    # diary was full is a pet that stopped talking to her.
    try:
        async with scoped_session(request.app.state.session_maker, ctx_for(principal)) as session:
            await session.execute(
                text(
                    """
                    INSERT INTO app.pet_turn
                        (device_id, heard, reply, stt_ms, llm_ms, tts_ms, total_ms)
                    VALUES (:dev, :heard, :reply, :stt, :llm, :tts, :total)
                    """
                ),
                {
                    "dev": principal.id,
                    # The FULL text, not the log line's 120 characters. This is the record.
                    "heard": heard,
                    "reply": reply,
                    "stt": stt_ms,
                    "llm": llm_ms,
                    "tts": tts_ms,
                    "total": int((time.monotonic() - started) * 1000),
                },
            )
            await session.commit()
    except Exception as exc:  # noqa: BLE001 — see above: the reply already happened
        log.warning("endpoint.converse_log_failed", error=repr(exc))
    return Response(content=out, media_type="application/octet-stream")
