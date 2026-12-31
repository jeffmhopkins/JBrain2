#!/usr/bin/env python3
"""The GrowBot sidecar: the creature's web app, its /api shim and the robot relay, on the box.

One asyncio process behind Caddy's LAN site `https://<lan host>:8444` (docs/plans/GROWBOT_PLAN.md
§2), and its away-from-home name `growbot.<host>` through the tunnel (growbot/README.md). It serves `GROWBOT_SITE` as the web root, answers the upstream app's `/api/*` calls from the
box (the api's model lane, tts-stt's Kokoro and Parakeet, and fixed answers for the cloud-only
routes), and relays WebSocket frames between the phone and the robot at `/d/<code>`.

Security, in order of the request:
- `/open?ticket=…` is the only door without a session: the api redeems the one-time ticket the
  PWA minted, and the answer is a `gb_session` cookie signed with a key derived from
  `growbot.token`, so a restart keeps phones signed in and a re-minted token signs them all out
  (nothing is stored). It lasts 30 days and is renewed as the creature loads, so the installed
  app on the robot's phone stays open; `/start` (the manifest's start page) sends a phone whose
  session has lapsed to `/setup.html`, which scans a fresh ticket off JBrain's GrowBot screen.
- The installed app's manifest, its icons and its service worker, the setup page and the box's
  root certificate (`/box-root.crt`, public by nature) are the only things served without a
  session: Chrome fetches the manifest and icons with no cookie, and the setup page is how a
  phone signed in to nothing gets the certificate and its first ticket.
- Every other route needs that cookie, except the robot's side of the relay, which has no
  browser: it proves itself with the device key in its `hello`, checked against the api.
- `/internal/robots` (which robots are on the relay) and `/internal/robots/drop` (close a
  revoked robot's socket) are the api's, behind `growbot.token` as a bearer. Caddy's site 404s
  `/internal*`, so only a container that can reach this one and holds the token gets there.
- UDP `GROWBOT_NTP_PORT` (8123) answers SNTP for the robots, which have no internet and must
  set their clock before they can check the box's certificate dates. Stateless, one 48-byte
  reply to one well-formed 48-byte client request and nothing else, so it amplifies nothing.
- Every response carries a CSP that confines the page to this origin, so vendored code cannot
  reach another host even if a patch missed a URL. Outbound, this process talks to the api and
  tts-stt by compose name only, with proxies and redirects disabled.

Stdlib only: HTTP/1.1 and the RFC 6455 server side are implemented here, so the image is a bare
python:3.12-slim with no pip step.
"""

from __future__ import annotations

import asyncio
import base64
import collections
import contextlib
import functools
import hashlib
import hmac
import html
import http.client
import ipaddress
import json
import math
import mimetypes
import os
import re
import secrets
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

HERE = Path(__file__).resolve().parent

SESSION_COOKIE = "gb_session"
SESSION_TTL_S = 30 * 86400
# Renewed at most once a day, so a page that reloads often is not a cookie per load.
SESSION_RENEW_S = 86400
PUBLIC_PATHS = frozenset(
    (
        "/manifest.webmanifest",
        "/sw.js",
        "/icons/growbot-192.png",
        "/icons/growbot-512.png",
        # The setup page a phone signed in to nothing opens from the first QR: it fetches the
        # box's certificate and scans the second QR (a ticket) shown on JBrain's GrowBot screen.
        "/setup.html",
        "/setup.js",
        # The page's first script on every page, setup.html too; it holds no secret and is what
        # registers the service worker, so a phone can install the app from the setup page.
        "/growbot-box.js",
    )
)
ROOT_CERT_PATH = "/box-root.crt"
ROOT_CERT_CACHE_S = 300.0
# A failed read is remembered too, briefly: the route needs no session, so without it every
# LAN request on a box with no certificate would take an api call from the pool /open uses.
ROOT_CERT_RETRY_S = 15.0
SESSIONLESS = PUBLIC_PATHS | {"/open", "/start", ROOT_CERT_PATH}

MAX_HEAD = 16 * 1024
MAX_HEADERS = 100
# Camera frames ride the chat body as base64 data URLs and speech clips as multipart; both stay
# well under this, and nothing larger has a reason to reach the box's model or STT.
MAX_BODY = 16 * 1024 * 1024
MAX_WS_MESSAGE = 256 * 1024
IDLE_TIMEOUT_S = 75.0
BODY_TIMEOUT_S = 60.0
UPSTREAM_TIMEOUT_S = 120.0
# A clip is seconds long; a speech model that takes this long is stuck, not working.
STT_TIMEOUT_S = 60.0
FIRST_FRAME_TIMEOUT_S = 10.0
WS_PING_EVERY_S = 20.0
# Upstream's relay drops a chip 45 s after its last heartbeat (relay_chip.py, "0923 RELAY
# GHOST"): a robot that lost power never closes its socket, so silence is the only signal.
WS_DEAD_AFTER_S = 45.0
ALIVE_EVERY_S = 30.0
MAX_SOCKETS = 256
MAX_CONNECTIONS = 512
# Cookieless sockets are robots until their hello says otherwise; a few is every robot a house
# has, and the budget is what keeps an anonymous LAN client from holding the rest.
MAX_UNAUTH_SOCKETS = 16
# Outbound calls run on pools of their own, apart from the default pool that reads static
# files, so a slow model never stops the page from loading. The long ones (a brain call holds
# a worker up to 120 s, speech up to 60 s) have one pool; the model list another; and the two
# doors, ticket redeem and robot verify, a small one nothing else can fill.
STREAM_WORKERS = 8
API_WORKERS = 2
GATE_WORKERS = 2
# Redeems in flight: one per client, and this many in all. The backoff counts a failure only
# once its api call answers, so without these a client (from the internet, since the away
# name) could queue hundreds of junk tickets on the gate at once, ahead of the robots' hellos
# and the owner's own ticket, holding a connection each.
OPENING_PER_CLIENT = 1
OPENING_MAX = 16
# Failed /open tickets and robot hellos per client before it waits out the window.
BACKOFF_LIMIT = 8
BACKOFF_WINDOW_S = 300.0
MAX_PEERS_PER_CHANNEL = 8
# What the PWA's Body tab may ask the creature on the robot to do, and for how long a walk or
# spin runs. The creature runs its own policies with its phone's IMU (growbot-box.js).
# The escape spins and the tall stand are the live app's tricks the creature already runs for its
# brain; get_up is upstream's tested get-up from lying on its back; sim_match plays the fixed leg
# series the training sim replays to match its body to the robot's; `gesture` plays one of its body's named gestures (a soul's own saved ones too) by `name`;
# `look` runs a library policy (the Body tab's trick ones) facing ahead, in place when it takes
# a speed.
MOVES = frozenset(
    {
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
    }
)
MOVE_SECS = (1.0, 15.0)
WALKS = frozenset({"forward", "back", "spin_left", "spin_right", "look"})
# A gesture name upstream's creature can play (next.html _gestName): anything else it never can.
GESTURE_RE = re.compile(r"[a-z0-9_-]+(?: [a-z0-9_-]+)*")
GESTURE_MAX = 16
# The gesture names a creature reports for the Body tab's trick buttons; a soul holds a handful.
GESTURES_MAX = 32
# A creature answers at once (it acks what it started, not what it finished); one that has not
# by then is busy or gone, and the api's own call to here is 5 s.
MOVE_ACK_S = 3.0
MODELS_CACHE_S = 30.0
# Silence ahead of a spoken line, ms. tts-stt's own default (400) covers a wall display's cold
# speaker, and was the last thing between a person and every reply. A line that follows another
# (`cont`) keeps a pause between sentences.
VOICE_LEAD_MS = 80
VOICE_PAUSE_MS = 320
# A Qwen3 voice's model loads on its first line, about 3 s when it was out of memory and as long
# again on a swap (llama-swap runs one Qwen3 model at a time, and unloads one idle for 10 min).
# So a turn's start (its brain asked) warms the persona's voice with a word nobody hears, while
# the model writes its first sentence. Within
# this of a line the model is loaded anyway, and a warm render would only take the GPU from the
# reply being written.
VOICE_WARM_IDLE_S = 240.0
VOICE_WARM_TEXT = "Hm."
# A warm render nobody waits on, and the default voice after the owner's own failed: neither
# holds a stream worker as long as a line the page is waiting for may take.
VOICE_SHORT_TIMEOUT_S = 15.0
# A streamed line's wait for its next frame: tts-stt's own Qwen3 budget.
VOICE_STREAM_TIMEOUT_S = 20.0
# How far a streamed line's render may run ahead of the phone reading it, in 64 KB reads:
# about 10 s of 24 kHz audio.
RELAY_CHUNKS_AHEAD = 8
# The owner's own voice says whatever the phone holding the persona sends (the trust is the
# phone's signed session, which only the owner's ticket mints). A reply or a book read aloud is
# paced by playback, well under this many lines a minute; past it a line is the default voice,
# so a copied session can't turn the owner's voice into a bulk generator.
CLONE_LINES_PER_MIN = 60
# The owner's pronunciation list: an edit in Settings reaches the creature's next line within
# this; a failed read keeps the last good list and asks again after the retry.
LEXICON_CACHE_S = 30.0
LEXICON_RETRY_S = 5.0
LEXICON_TIMEOUT_S = 2.0
# A creature polls its robot's calibration every few seconds; one api read serves them all.
CAL_CACHE_S = 2.0
CAL_PATH = "/api/box/cal"
# A trained walk from JBrain's policy library, which the Body tab drives by its id.
POLICY_PATH = "/api/box/policy"
# The body test's log (growbot-bodytest.js): a chunk of samples and events every couple of
# seconds, from the phone wearing the robot it names. A chunk is about 40 samples and at most one
# small camera still, so this bounds a page gone wrong, not a real one.
BODYTEST_PATH = "/api/box/bodytest"
MAX_BODYTEST_BODY = 512 * 1024
BODYTEST_RUN_RE = re.compile(r"bt-[a-z0-9]{1,16}-[a-z0-9]{1,16}")
# The library's skill set, which the creature's wake screen starts a body test with (one phone:
# the PWA can't send it while that phone sits on the body).
SKILLS_PATH = "/api/box/skills"
# The id the Body tab's Drive gives the walk it starts, so only that walk takes its steering.
DRIVE_RE = re.compile(r"[0-9a-f]{8,32}")
POLICY_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The skills a skill set names (growbot-drive.js): stand and look, walk camera first, back away.
SKILL_MODES = frozenset({"look", "forward", "back"})
# What a skill set's look may do instead (growbot-follow.js): follow the face it sees, a
# legs-off dry run of that, set the camera's 1 m distance or which way its frames run, or run
# the guided body test (growbot-bodytest.js) on those skills.
FOLLOW = frozenset({"walk", "dry", "calibrate", "flip", "test"})
# A library policy never changes under its id, so one read serves a run of walks; a deleted
# one stops loading within this.
POLICY_CACHE_S = 60.0
# Whether a persona's phone wears a robot, for its calibration polls; a hand-over shows within.
WEARS_CACHE_S = 15.0
# The PWA's direct leg moves (api/growbot_body.py), checked again here since they go straight
# to the chip: a few keyframes, inside the servo's travel, none long enough to stall it.
ACT_MAX_STEPS = 12
ACT_MS = (50, 2000)
# Far above any rid a phone's relay-transport counts to, so the chip's ack to a PWA move is
# never mistaken for the reply to a phone's own.
ACT_RID_BASE = 1_500_000_000
# How often a phone on the relay is asked again whether its persona still wears the body.
RIDER_RECHECK_S = 10.0
SOUL_WORKERS = 2
# The call log's rows (a transcript, a spoken line) go to the api on one worker of their own,
# after the call they describe; past this many waiting, a row is dropped, never the call.
LOG_PENDING_MAX = 32
# A soul the phone pushes: the api's 1 MB soul cap, plus room for the JSON around it.
MAX_SOUL_BODY = 1_100_000
SOUL_PATH = "/api/box/persona"
# A persona's visual memories (wave G4d): one record with up to three views, each at most
# upstream's VM_MAX_B64 of base64, and its fields.
MEMORY_PATH = "/api/box/memories"
# A persona's settings (the creature's own localStorage keys): the api caps them at 64K
# characters, which is up to four bytes each in the page's UTF-8 JSON.
PREFS_PATH = "/api/box/prefs"
# The owner's notes, for a persona the owner turned brain access on for on this phone: the api
# is the gate (growbot_brain.py), the sidecar only names the persona and phone it signed.
BRAIN_PATH = "/api/box/brain"
# Notes, then what the creature looks up while it talks (the web, and where its person is): one
# gate, the owner's brain access for this persona on this phone.
BRAIN_ROUTES = tuple(BRAIN_PATH + "/" + op for op in ("search", "note", "web", "where"))
MAX_BRAIN_BODY = 16 * 1024
BRAIN_TIMEOUT_S = 20.0
MAX_PREFS_BODY = 320 * 1024
# A dream the page could not stay open for (owner, 2026-11-14: "a task ... that tries to run 1hr
# after creature session close"). A page going away hands the box the dream call it would make;
# the box makes it this long after, unless a visit opens first, and keeps the answer for the
# next open to land at once. Kept in memory only: a restart loses it, and that open then dreams
# as it always did.
DREAM_PATH = "/api/box/dream"
DREAM_LATER_S = 3600.0
# The dream's whole request (its system text, the visit, the diary): far under this.
MAX_DREAM_BODY = 256 * 1024
# A dream picture (docs/archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md U2): upstream's stage asks
# growbot.dev; on the box the api paints it with the box's own image model. The stage's request
# is its storybook script (a few short lines), far under this.
DREAM_ART_PATH = "/api/dream-art"
MAX_DREAM_ART_BODY = 16 * 1024
# The newest dream's picture, kept with the persona: a small PNG data URL and the JSON around it.
DREAM_PIC_PATH = "/api/box/dreampic"
MAX_DREAM_PIC_BODY = 72 * 1024
DREAM_PIC_MAX = 65536
DREAM_PIC_URL_RE = re.compile(r"data:image/png;base64,[A-Za-z0-9+/]+={0,2}")
# The whole paint, from the request's arrival: under the stage's own 30 s fuse, so the answer it
# gets is the box's word (busy, slow), never its own abort. The api holds it to the same.
DREAM_ART_BUDGET_S = 28.0
# A paint needs at least this long (the api's own PAINT_MIN_S).
DREAM_ART_PAINT_MIN_S = 4.0
DREAM_ART_BEATS = 4
DREAM_ART_BEAT = 120
DREAM_ART_LINES = 4
DREAM_ART_LINE = 400
DREAM_ART_SCENE = 120
# A dream the box dreamt after a visit is painted by the box too (plan U3), with nobody waiting
# on a stage: cold (an hour past keep-warm), so with the api's longer deadline for it.
DREAM_ART_LATER_BUDGET_S = 90.0
# An open while that paint runs waits this long for it, then takes the words alone.
DREAM_PIC_WAIT_S = 15.0
# The stage's own sizes (dream-stage.js pickArtAspect, BEAT_SCREEN, V_OVERSCAN), for the shape
# of a painting the page never asked for: the box picks it as the stage would.
DREAM_ART_ASPECTS = (
    ("21:9", 21 / 9),
    ("16:9", 16 / 9),
    ("3:2", 3 / 2),
    ("4:3", 4 / 3),
    ("1:1", 1.0),
    ("3:4", 3 / 4),
    ("2:3", 2 / 3),
    ("9:16", 9 / 16),
)
# Whether the box paints, asked of the api this often at most (every page boot asks /api/config).
DREAM_ART_STATE_S = 60.0
# The page's own fuse on a dream is 90 s; an open waits for one already under way this long.
DREAM_WAIT_S = 120.0
# One waiting dream per persona; a box holds a handful of personas.
DREAMS_MAX = 64
# A phone's own brain reset, kept here so its undo names only the checkpoint that reset made:
# per phone, {persona, checkpoint, until}; the box's own clock bounds it too (PHONE_UNDO_S).
RESETS_MAX = 64
RESET_SLACK_S = 5
MAX_MEMORY_BODY = 2_500_000
MEMORY_ID_RE = re.compile(r"r[0-9a-f]{1,32}")
# The creature's diary (upstream's brain log): a snapshot is at most 70 KB on the page
# (`_LOG_TRIM`) and 400 held rows, and its id is "nx-" and up to 20 more (next.html LOG_SID).
MAX_DIARY_BODY = 256 * 1024
DIARY_ROWS_MAX = 500
DIARY_SID_RE = re.compile(r"[A-Za-z0-9_-]{6,64}")
# Upstream flushes every 8 s, and a chunk, a dream copy or the hide beacon can follow one at
# once. A phone gets this many snapshots in each window and the rest are answered and dropped,
# so a page that loops the POST cannot fill the box's disk while the beacon still lands.
DIARY_BURST = 3
DIARY_WINDOW_S = 8.0
# What a snapshot says about the page that wrote it. Its soul peek and join key stay behind:
# the soul lives on the box already, and the export needs only the rows and this header.
DIARY_HEAD = ("kind", "mode", "redacted", "ua", "reason", "agent", "boot")

# Upstream's pairing codes are `gb-` + 6 hex; the api holds robots to this same shape.
CODE_RE = re.compile(r"gb-[A-Za-z0-9]{1,32}")
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# The api's growbot_phones id: what secrets.token_urlsafe(24) makes, within the table's CHECK.
PHONE_RE = re.compile(r"[A-Za-z0-9_-]{16,43}")
PWA_HOST_RE = re.compile(r"[a-z0-9-]+(\.[a-z0-9-]+)*")
KOKORO_VOICE_RE = re.compile(r"kokoro-[a-z0-9_]{1,40}")
# A Qwen3-TTS speaker ("qwen3-ryan", or "qwen3-npu-ryan" saved while the NPU was offered, now
# spoken on the GPU), which tts-stt's `/tts`
# speaks, and one of the owner's cloned or designed voices, which only the api can (it holds
# the recording): migration 0442's shapes.
QWEN_VOICE_RE = re.compile(r"qwen3-(npu-)?[a-z_]{1,40}")
CLONE_VOICE_RE = re.compile(r"qwen3-(npu-)?clone-" + UUID_RE.pattern)
LANG_RE = re.compile(r"[a-z]{2,3}")
# A camera frame is inline; any other image URL would have the model's engine fetch it.
IMAGE_URL_RE = re.compile(r"data:image/[a-z0-9.+-]{1,20};base64,[A-Za-z0-9+/=\s]*")
TOKEN_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
LENGTH_RE = re.compile(r"[0-9]{1,10}")
CHUNK_RE = re.compile(rb"[0-9A-Fa-f]{1,8}")

# A vision-capable lineup makes visual memory work (plan §2 "Models"); the first installed one
# of these wins, then any vision model, then anything installed.
PREFERRED_MODELS = (
    "qwen3.8-flash-next",
    "qwen4-35b-a3b",
    "qwen4-35b-a3b-q8e",
)

# Only what an OpenAI-style local server reads. Upstream's OpenRouter extras (provider pins,
# reasoning, usage accounting) mean nothing on the box, and some engines reject unknown fields.
LLM_FIELDS = (
    "messages",
    "max_tokens",
    "temperature",
    "top_p",
    "stop",
    "response_format",
    "seed",
    "presence_penalty",
    "frequency_penalty",
)

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json",
    ".wasm": "application/wasm",
    ".onnx": "application/octet-stream",
    ".tflite": "application/octet-stream",
    ".task": "application/octet-stream",
    ".bin": "application/octet-stream",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
    ".md": "text/plain; charset=utf-8",
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".webmanifest": "application/manifest+json",
}

UNAUTHORISED_PAGE = (
    b"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
    b"<title>GrowBot</title><p>Open GrowBot from JBrain.</p>"
)

STATUS_TEXT = {
    101: "Switching Protocols",
    200: "OK",
    204: "No Content",
    302: "Found",
    304: "Not Modified",
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    410: "Gone",
    411: "Length Required",
    413: "Content Too Large",
    426: "Upgrade Required",
    429: "Too Many Requests",
    431: "Request Header Fields Too Large",
    500: "Internal Server Error",
    501: "Not Implemented",
    502: "Bad Gateway",
    503: "Service Unavailable",
}

_warned: set[str] = set()


def _warn_once(key: str, message: str) -> None:
    if key not in _warned:
        _warned.add(key)
        print(f"growbot: {message}", flush=True)


def _bucket(value: str) -> str | None:
    """`value` as a backoff key: the address, or for IPv6 its /64, which one client owns
    whole, so walking through it buys no fresh tries."""
    try:
        ip = ipaddress.ip_address(value.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network(f"{ip}/64", strict=False))
    return str(ip)


def _ip(value: str) -> str | None:
    """`value` as a canonical IP address, or None when it is not one."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


# ── configuration ─────────────────────────────────────────────────────────────


@dataclass
class Config:
    site: Path
    api_url: str
    tts_url: str
    token_file: Path
    session_file: Path | None = None
    default_model: str = "qwen4-35b-a3b-q8e"
    # The one peer whose X-Real-IP is believed (Caddy sets it from the client it saw).
    trusted_proxy: str = "proxy"
    # The tunnel connector: when Caddy saw it, Cloudflare's Cf-Connecting-IP names the client.
    trusted_tunnel: str = "cloudflared"
    # The PWA's public name (JBRAIN_DOMAIN), the one page that may frame the away site. Not
    # read off the away site's own name: the jcode preview base it hangs under may be the apex
    # of a PWA on a subdomain, and the apex is not the app.
    pwa_host: str = ""

    @classmethod
    def from_env(cls) -> Config:
        env = os.environ.get
        return cls(
            site=Path(env("GROWBOT_SITE", str(HERE.parent / "site"))),
            api_url=env("GROWBOT_API_URL", "http://api:8000").rstrip("/"),
            tts_url=env("GROWBOT_TTS_URL", "http://tts-stt:8801").rstrip("/"),
            token_file=Path(
                env("GROWBOT_TOKEN_FILE", "/run/jbrain-growbot/growbot.token")
            ),
            session_file=Path(
                env("GROWBOT_SESSION_FILE", "/run/jbrain-growbot/growbot-session.token")
            ),
            default_model=env("GROWBOT_DEFAULT_MODEL", "qwen4-35b-a3b-q8e"),
            trusted_proxy=env("GROWBOT_TRUSTED_PROXY", "proxy"),
            trusted_tunnel=env("GROWBOT_TRUSTED_TUNNEL", "cloudflared"),
            pwa_host=env("GROWBOT_PWA_HOST", ""),
        )


_SCRIPT = re.compile(r"<script(\s[^>]*)?>(.*?)</script>", re.S | re.I)
_HTML_HANDLER = re.compile(r"\son[a-z]+=\"([^\"]*)\"", re.I)
# Handlers written into innerHTML from a JS string: the attribute's value is the string's
# text after JS unescaping, which is what the browser hashes.
_JS_HANDLER = re.compile(r"\son[a-z]+=\"((?:[^\"\\]|\\.)*)\"", re.I)


def _sha(data: bytes) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(data).digest()).decode()


def _js_unescape(s: str) -> str:
    return re.sub(r"\\(.)", r"\1", s)


def csp_hashes(markup: str) -> tuple[set[str], bool]:
    """The CSP hashes one HTML page needs, and whether it carries inline handlers."""
    hashes: set[str] = set()
    handlers = False
    outside = _SCRIPT.sub(" ", markup)
    for value in _HTML_HANDLER.findall(outside):
        hashes.add(_sha(html.unescape(value).encode()))
        handlers = True
    for match in _SCRIPT.finditer(markup):
        attrs, body = match.group(1) or "", match.group(2)
        tag = "<script" + attrs + ">"
        for value in _HTML_HANDLER.findall(tag):
            hashes.add(_sha(html.unescape(value).encode()))
            handlers = True
        if re.search(r"\ssrc\s*=", attrs, re.I) is None:
            hashes.add(_sha(body.encode()))
            for value in _JS_HANDLER.findall(body):
                hashes.add(_sha(_js_unescape(value).encode()))
                handlers = True
    return hashes, handlers


def build_csp(site: Path) -> str:
    """The page's CSP (plan §2 "No egress"), with the hashes of the inline scripts and handlers
    the patched pages still carry, so script-src never needs 'unsafe-inline'. Read from the pages
    themselves at start, not from a built list: each page edit changed a line of that list, so two
    open changes to the pages always conflicted, and a clean merge left the wrong hash. A page
    that can't be read runs no inline script."""
    found: set[str] = set()
    unsafe_hashes = False
    for page in sorted(site.rglob("*.html")):
        try:
            markup = page.read_text(encoding="utf-8")
        except (OSError, ValueError):
            continue
        page_hashes, page_handlers = csp_hashes(markup)
        found |= page_hashes
        unsafe_hashes = unsafe_hashes or page_handlers
    hashes = sorted(found)
    script_src = ["'self'", "'wasm-unsafe-eval'", *(f"'{h}'" for h in hashes)]
    if unsafe_hashes and hashes:
        script_src.append("'unsafe-hashes'")
    return "; ".join(
        (
            "default-src 'self'",
            "script-src " + " ".join(script_src),
            "style-src 'self' 'unsafe-inline'",
            "img-src 'self' data: blob:",
            "media-src 'self' blob:",
            "worker-src 'self' blob:",
            "connect-src 'self' blob:",
            "font-src 'self' data:",
            "frame-ancestors 'self'",
            "base-uri 'self'",
            "form-action 'self'",
            "object-src 'none'",
        )
    )


# Caddy's LAN site for the creature (deploy/proxy-lan-conf.sh); the PWA is the same name on 443.
LAN_PORT = "8444"


def pwa_origin(host: str, away: bool, public: str = "") -> str:
    """The PWA's origin for a request to this site, or "": the one page allowed to frame the
    creature (the GrowBot screen opens it in place). At home it is the creature's own name less
    `:8444`; away it is the PWA's configured public name, and only on the `growbot.` site
    (proxy-preview-conf.sh). Never a wildcard: a jcode preview is another name on the same
    base and must not overlay the creature."""
    host = host.strip().lower()
    if away:
        base = public.strip().lower() if host.startswith("growbot.") else ""
    else:
        name, _, port = host.rpartition(":")
        base = name if port == LAN_PORT else ""
    return f"https://{base}" if PWA_HOST_RE.fullmatch(base) else ""


PERMISSIONS_POLICY = (
    "camera=(self), microphone=(self), accelerometer=(self), gyroscope=(self), "
    "magnetometer=(self), screen-wake-lock=(self), geolocation=(), payment=(), usb=()"
)


# ── the session cookie ────────────────────────────────────────────────────────


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


@dataclass(frozen=True)
class Claims:
    """What a valid `gb_session` says. `robot` is the robot code the api says the ticket was
    minted for, or empty. `persona` and `phone` are set by a G4 ticket (plan §2c): the persona
    this phone opened, whose soul lives on the box, and the phone's own id, which the api uses
    to tell which phone holds a persona and which one drives a body. Both empty for G2's (a
    phone that once held a persona keeps its id under a G2 ticket, with no persona)."""

    robot: str
    persona: str = ""
    phone: str = ""


class Sessions:
    """`gb_session` = `<expiry>.<nonce>.<robot>.<persona>.<phone>.<hmac>`: nothing to store or
    leak. The four-part `<expiry>.<nonce>.<robot>.<hmac>` of a G2 ticket is still read.

    For a G2 session `<robot>` is the only robot this phone's relay sockets may join: pairing
    is JBrain's (owner, 2026-11-10), so a code typed into the creature's own pairing box opens
    nothing. A persona session joins the robot its persona wears now (the relay asks the api).

    The key is derived from `growbot.token` when there is one, so sessions outlive a restart
    and die with a re-minted token; without it, a key made at start (a restart signs out)."""

    def __init__(
        self,
        key: bytes | None = None,
        key_file: Path | None = None,
        epoch_file: Path | None = None,
    ) -> None:
        self._fixed = key
        self._key_file = key_file
        # `growbot-session.token`: the api re-mints it when the owner signs every phone out
        # (PWA or debug API), which changes the key and so ends every session at once.
        self._epoch_file = epoch_file
        self._random = secrets.token_bytes(32)
        self._derived: tuple[str, bytes] = ("", b"")

    @staticmethod
    def _read(path: Path | None) -> str | None:
        if path is None:
            return ""
        try:
            return path.read_text().strip()
        except FileNotFoundError:
            return ""
        except OSError:
            return None

    def _key(self) -> bytes:
        if self._fixed:
            return self._fixed
        if self._key_file is not None:
            token, epoch = self._read(self._key_file), self._read(self._epoch_file)
            if token is None or epoch is None:
                # A read that failed (not a missing file) keeps the last key, so a passing
                # I/O error does not sign every phone out.
                return self._derived[1] or self._random
            if token:
                seed = f"{token}\n{epoch}"
                if self._derived[0] != seed:
                    # Domain-separated, so the cookie key is never the api's bearer itself.
                    key = hmac.new(
                        token.encode(), b"gb_session v1\n" + epoch.encode(), hashlib.sha256
                    ).digest()
                    self._derived = (seed, key)
                return self._derived[1]
        return self._random

    def _sign(self, body: str) -> str:
        return _b64url(hmac.new(self._key(), body.encode(), hashlib.sha256).digest())

    def mint(
        self, now: float | None = None, robot: str = "", persona: str = "", phone: str = ""
    ) -> str:
        expiry = int(time.time() if now is None else now) + SESSION_TTL_S
        if robot and not CODE_RE.fullmatch(robot):
            raise ValueError("robot code")
        if (persona and not (phone and UUID_RE.fullmatch(persona))) or (
            phone and not PHONE_RE.fullmatch(phone)
        ):
            raise ValueError("persona or phone")
        body = f"{expiry}.{secrets.token_urlsafe(12)}.{robot}"
        if phone:
            body += f".{persona}.{phone}"
        return f"{body}.{self._sign(body)}"

    def claims(self, value: str, now: float | None = None) -> Claims | None:
        """What a valid session says, or None if it is not one."""
        parts = value.split(".")
        if len(parts) not in (4, 6) or not parts[0].isdigit() or len(parts[0]) > 12:
            return None
        if not hmac.compare_digest(self._sign(".".join(parts[:-1])), parts[-1]):
            return None
        if int(parts[0]) <= (time.time() if now is None else now):
            return None
        if len(parts) == 6:
            return Claims(parts[2], parts[3], parts[4])
        return Claims(parts[2])

    def valid(self, value: str, now: float | None = None) -> bool:
        return self.claims(value, now) is not None

    def robot(self, value: str, now: float | None = None) -> str | None:
        """The robot a valid session was opened for ("" for none), or None if not valid."""
        got = self.claims(value, now)
        return got.robot if got else None

    def due(self, value: str, now: float | None = None) -> bool:
        """A valid session more than a day old, which the next page load renews."""
        t = time.time() if now is None else now
        renew_before = t + SESSION_TTL_S - SESSION_RENEW_S
        return self.valid(value, t) and int(value.split(".")[0]) < renew_before


def _redeemed(up: Upstream) -> Claims | None:
    """What a redeemed ticket opens: its robot ('' for none) and, for a persona's ticket, the
    persona and the phone that now holds it. None if the api's answer is not that shape."""
    try:
        got = json.loads(up.body)
        code, persona, phone = got.get("code"), got.get("persona", ""), got.get("phone", "")
    except (ValueError, AttributeError):
        return None
    if not (code == "" or (isinstance(code, str) and CODE_RE.fullmatch(code))):
        return None
    if persona == "" and phone == "":
        return Claims(code)
    if (
        isinstance(persona, str)
        and isinstance(phone, str)
        and UUID_RE.fullmatch(persona)
        and PHONE_RE.fullmatch(phone)
    ):
        return Claims(code, persona, phone)
    return None


def phone_label(user_agent: str) -> str:
    """What the Phones tab calls a phone it has never seen, from its User-Agent: the kind of
    phone, never the string itself (the owner renames it there)."""
    for needle, label in (
        ("iPhone", "iPhone"),
        ("iPad", "iPad"),
        ("Android", "Android phone"),
    ):
        if needle in user_agent:
            return label
    return "Phone"


def _landing(where: str) -> bytes:
    """A page that moves on to `where` by itself; the link is for a browser that ignores the
    refresh. `where` is built here from a checked code, and escaped all the same."""
    where = html.escape(where, quote=True)
    return (
        "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
        f"<meta http-equiv=refresh content='0;url={where}'>"
        f"<title>GrowBot</title><p><a href='{where}'>Open GrowBot</a></p>"
    ).encode()


def _creature(code: str) -> str:
    """Without a robot the creature opens unpaired; with one, on it."""
    if code:
        return f"/v3/next.html?id={urllib.parse.quote(code)}&mode=legs"
    return "/v3/next.html?mode=legs"


def cookie_value(headers: list[tuple[str, str]], name: str) -> str:
    for key, value in headers:
        if key != "cookie":
            continue
        for item in value.split(";"):
            k, sep, v = item.strip().partition("=")
            if sep and k == name:
                return v.strip()
    return ""


def apply_pronunciation(text: str, lexicon: dict[str, str]) -> str:
    """The owner's respellings, by the box's rule (backend api/brain.py, which this must match):
    whole word, any case, the longest entry first so "Merritt Island" wins over "Merritt"."""
    if not lexicon:
        return text
    words = sorted(lexicon, key=len, reverse=True)
    alternation = "|".join(re.escape(w) for w in words)
    pattern = re.compile(rf"(?<!\w)(?:{alternation})(?!\w)", re.IGNORECASE)
    lower = {w.lower(): s for w, s in lexicon.items()}
    return pattern.sub(lambda m: lower.get(m.group(0).lower(), m.group(0)), text)


# ── outbound calls (api and tts-stt only) ─────────────────────────────────────


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# No proxy from the environment and no redirects: a call meant for `api` can only reach `api`.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


@dataclass
class Upstream:
    status: int
    body: bytes
    ctype: str
    # For a 503 the call made itself: "timeout", "broken" (a cut or garbled answer) or "down"
    # (refused, reset, unresolvable), so the creature can say which, not one line for all.
    why: str = ""
    # tts-stt's X-TTS-Timing line: which engine spoke, and the voice it fell back from.
    timing: str = ""


def http_call(
    url: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    method: str | None = None,
    timeout: float = 10.0,
) -> Upstream:
    """One blocking call; any transport failure is a 503 the caller can answer with."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return Upstream(
                resp.status,
                resp.read(),
                resp.headers.get("Content-Type", ""),
                timing=resp.headers.get("X-TTS-Timing", ""),
            )
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except OSError:
            body = b""
        return Upstream(
            exc.code, body, exc.headers.get("Content-Type", "") if exc.headers else ""
        )
    except (OSError, ValueError, http.client.HTTPException) as exc:
        # HTTPException: a truncated or garbled answer (IncompleteRead, BadStatusLine).
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, TimeoutError) or "timed out" in str(reason):
            return Upstream(503, b"", "", "timeout")
        if isinstance(exc, (ValueError, http.client.HTTPException)):
            return Upstream(503, b"", "", "broken")
        return Upstream(503, b"", "", "down")


# ── HTTP plumbing ─────────────────────────────────────────────────────────────


class HttpError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


@dataclass
class Request:
    method: str
    target: str
    path: str
    query: dict[str, list[str]]
    version: str
    headers: list[tuple[str, str]]
    body: bytes = b""
    peer: str = ""

    def header(self, name: str) -> str:
        for key, value in self.headers:
            if key == name:
                return value
        return ""

    def arg(self, name: str) -> str:
        return (self.query.get(name) or [""])[0]

    def tokens(self, name: str) -> set[str]:
        out: set[str] = set()
        for key, value in self.headers:
            if key == name:
                out |= {t.strip().lower() for t in value.split(",") if t.strip()}
        return out


@dataclass
class Response:
    status: int
    body: bytes = b""
    ctype: str = "text/plain; charset=utf-8"
    headers: list[tuple[str, str]] = field(default_factory=list)
    stream: AsyncGenerator[bytes, None] | None = None
    length: int | None = None


def json_response(
    status: int, obj: object, headers: list[tuple[str, str]] | None = None
) -> Response:
    return Response(status, json.dumps(obj).encode(), "application/json", headers or [])


async def read_head(reader: asyncio.StreamReader) -> Request:
    try:
        raw = await reader.readuntil(b"\r\n\r\n")
    except asyncio.LimitOverrunError:
        raise HttpError(431) from None
    if len(raw) > MAX_HEAD:
        raise HttpError(431)
    try:
        text = raw[:-4].decode("latin-1")
    except UnicodeDecodeError:
        raise HttpError(400) from None
    lines = text.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) != 3 or not TOKEN_RE.fullmatch(parts[0]):
        raise HttpError(400)
    method, target, version = parts
    if version not in ("HTTP/1.1", "HTTP/1.0") or not target.startswith("/"):
        raise HttpError(400)
    if len(lines) - 1 > MAX_HEADERS:
        raise HttpError(431)
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        # No obs-fold and no whitespace before the colon: both are smuggling vectors.
        if not sep or not TOKEN_RE.fullmatch(name):
            raise HttpError(400)
        headers.append((name.lower(), value.strip(" \t")))
    path, _, query = target.partition("?")
    return Request(
        method=method,
        target=target,
        path=path,
        query=urllib.parse.parse_qs(query, keep_blank_values=True),
        version=version,
        headers=headers,
    )


def _clip(v: Any, n: int) -> str:
    return v[:n] if isinstance(v, str) else ""


def _art_ask(msg: dict[str, Any]) -> dict[str, Any]:
    """The words of the stage's picture request, and nothing else of it: the beats (or the one
    picture), the narration lines, the scene's words and the aspect ratio. Clipped to what the
    api takes, so an over-long ask is painted short rather than refused."""
    script = msg.get("script")
    script = script if isinstance(script, dict) else {}
    panels = script.get("panels")
    panels = panels if isinstance(panels, list) else []
    lines = [_clip(p.get("narration"), DREAM_ART_LINE) for p in panels if isinstance(p, dict)]
    scene = script.get("scene")
    if isinstance(scene, list):
        scene = " ".join(w for w in scene if isinstance(w, str))
    beats = msg.get("beats")
    beats = beats if isinstance(beats, list) else []
    out: dict[str, Any] = {
        "beats": [_clip(b, DREAM_ART_BEAT) for b in beats if isinstance(b, str)][:DREAM_ART_BEATS],
        "picture": _clip(msg.get("picture"), DREAM_ART_BEAT),
        "narration": [x for x in lines if x][:DREAM_ART_LINES],
        "scene": _clip(scene, DREAM_ART_SCENE),
    }
    ratio = msg.get("aspectRatio")
    if isinstance(ratio, str) and re.fullmatch(r"\d{1,2}:\d{1,2}", ratio):
        out["aspect"] = ratio
    return out


def pick_art_aspect(n: int, pw: int, ph: int) -> str:
    """dream-stage.js pickArtAspect: the listed aspect nearest n sentences of about a screen."""
    target = max(1, n) * pw * 1.15 / (ph + 2 * 3)
    return min(DREAM_ART_ASPECTS, key=lambda a: abs(math.log(a[1] / target)))[0]


def _dream_json(raw: str) -> dict[str, Any] | None:
    """The dream's answer as the page reads it: its JSON object, fenced or not."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        got = json.loads(raw[start : end + 1])
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def later_ask(raw: str, pw: int, ph: int) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """What to paint for a dream the box dreamt, and its shape, or None for a dream that named
    no pictures (the painter was off at hand-over, or a saved custom template). The stage's
    rule, from the pictures alone (the box can't split sentences as the page does): 3 or 4 make
    a grid, a cell each; fewer, the first is one picture."""
    o = _dream_json(raw)
    pics = o.get("pictures") if o else None
    if not isinstance(pics, list):
        return None
    beats = [p.strip()[:DREAM_ART_BEAT] for p in pics if isinstance(p, str) and p.strip()]
    if not beats or o is None:
        return None
    say, scene = o.get("dream_say"), o.get("scene")
    if isinstance(scene, list):
        scene = " ".join(w for w in scene if isinstance(w, str))
    ask: dict[str, Any] = {
        "narration": [say.strip()[:DREAM_ART_LINE]] if isinstance(say, str) and say.strip() else [],
        "scene": _clip(scene, DREAM_ART_SCENE).replace(",", " "),
    }
    n = min(len(beats), 6)
    if n >= 3:
        ask["beats"] = beats[:DREAM_ART_BEATS]
        shape = {"grid": True, "n": len(ask["beats"]), "aspect": "9:16"}
    else:
        ask["picture"] = beats[0]
        shape = {"grid": False, "n": n, "aspect": pick_art_aspect(n, pw, ph)}
    ask["aspect"] = shape["aspect"]
    return ask, shape


def _art_refusal(up: Upstream) -> tuple[int, dict[str, str]]:
    """The api's refusal, as the stage's `{error}`: 503 only for "not now" (busy, no_room,
    off, cold), which the stage's breaker lets pass; a slow paint is 504, anything else
    broken."""
    if up.why == "timeout" or up.status == 504:
        return 504, {"error": "slow"}
    try:
        detail = json.loads(up.body).get("detail")
    except (ValueError, AttributeError):
        detail = None
    if up.status == 503 and not up.why and detail in ("busy", "no_room", "off", "cold"):
        return 503, {"error": detail}
    if up.status in (404, 409):
        return up.status, {"error": "gone" if up.status == 404 else "moved"}
    return 500, {"error": "broken"}


def body_limit(req: Request) -> int:
    # A pushed soul is capped near the api's own cap, so an oversized one is refused before
    # its upload instead of after 16 MiB of it.
    if req.path == SOUL_PATH:
        return MAX_SOUL_BODY
    if req.path in (MEMORY_PATH, MEMORY_PATH + "/forget"):
        return MAX_MEMORY_BODY
    if req.path == PREFS_PATH:
        return MAX_PREFS_BODY
    if req.path == DREAM_PATH:
        return MAX_DREAM_BODY
    if req.path == DREAM_ART_PATH:
        return MAX_DREAM_ART_BODY
    if req.path == DREAM_PIC_PATH:
        return MAX_DREAM_PIC_BODY
    if req.path == BODYTEST_PATH:
        return MAX_BODYTEST_BODY
    return MAX_BODY


def body_framing(req: Request) -> int | None:
    """The body's declared size: 0 for none, None for chunked. Raises before a byte of body
    is read, so a refused request never costs its upload."""
    lengths = {v for k, v in req.headers if k == "content-length"}
    chunked = [v for k, v in req.headers if k == "transfer-encoding"]
    if (chunked and lengths) or len(lengths) > 1:
        raise HttpError(400)
    if chunked:
        if len(chunked) != 1 or chunked[0].lower() != "chunked":
            raise HttpError(501)
        return None
    if not lengths:
        return 0
    value = next(iter(lengths))
    if not LENGTH_RE.fullmatch(value):
        raise HttpError(400)
    if int(value) > body_limit(req):
        raise HttpError(413)
    return int(value)


async def read_body(
    req: Request, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    size = body_framing(req)
    if size == 0:
        return
    if req.header("expect").lower() == "100-continue":
        writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
        await writer.drain()
    if size is not None:
        req.body = await reader.readexactly(size)
        return
    body = bytearray()
    while True:
        line = await reader.readuntil(b"\r\n")
        size_text = line[:-2].split(b";", 1)[0].strip()
        if not CHUNK_RE.fullmatch(size_text):
            raise HttpError(400)
        size = int(size_text, 16)
        if len(body) + size > body_limit(req):
            raise HttpError(413)
        if size == 0:
            break
        body += await reader.readexactly(size)
        if await reader.readexactly(2) != b"\r\n":
            raise HttpError(400)
    while (await reader.readuntil(b"\r\n")) != b"\r\n":
        pass
    req.body = bytes(body)


# ── WebSocket (RFC 6455, server side) ─────────────────────────────────────────


class WsClosed(Exception):
    pass


def ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()


def _unmask(data: bytes, mask: bytes) -> bytes:
    if not data:
        return data
    n = len(data)
    pad = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(pad, "big")).to_bytes(n, "big")


def ws_frame(
    opcode: int, payload: bytes, *, fin: bool = True, mask: bytes | None = None
) -> bytes:
    """Encode one frame. The server never masks; `mask` is for tests playing the client."""
    head = bytearray([(0x80 if fin else 0) | opcode])
    flag = 0x80 if mask else 0
    n = len(payload)
    if n < 126:
        head.append(flag | n)
    elif n < 65536:
        head.append(flag | 126)
        head += n.to_bytes(2, "big")
    else:
        head.append(flag | 127)
        head += n.to_bytes(8, "big")
    if mask:
        return bytes(head) + mask + _unmask(payload, mask)
    return bytes(head) + payload


class WebSocket:
    """One accepted socket. `recv` yields whole data messages and answers control frames;
    sends are synchronous writes (asyncio's single thread keeps each frame whole), so a fan-out
    never waits on one slow phone — a peer that stops reading is cut off instead."""

    WRITE_LIMIT = 1024 * 1024

    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.closed = False
        self._close_sent = False
        self.last_rx = time.monotonic()
        self.last_data = self.last_rx

    def _write(self, data: bytes) -> None:
        if self.closed:
            return
        transport = self.writer.transport
        if (
            transport.is_closing()
            or transport.get_write_buffer_size() > self.WRITE_LIMIT
        ):
            self.abort()
            return
        self.writer.write(data)

    def send_text(self, text: str) -> None:
        self._write(ws_frame(0x1, text.encode()))

    def send_json(self, obj: object) -> None:
        self.send_text(json.dumps(obj, separators=(",", ":")))

    def ping(self) -> None:
        self._write(ws_frame(0x9, b""))

    def close(self, code: int = 1000, reason: str = "") -> None:
        if not self._close_sent and not self.closed:
            self._close_sent = True
            self._write(ws_frame(0x8, code.to_bytes(2, "big") + reason.encode()[:120]))
        self.closed = True
        with contextlib.suppress(OSError, RuntimeError):
            self.writer.close()

    def abort(self) -> None:
        self.closed = True
        with contextlib.suppress(OSError, RuntimeError):
            self.writer.transport.abort()

    def _fail(self, code: int) -> WsClosed:
        self.close(code)
        return WsClosed(code)

    async def _frame(self) -> tuple[bool, int, bytes]:
        b0, b1 = await self.reader.readexactly(2)
        fin, rsv, opcode = bool(b0 & 0x80), b0 & 0x70, b0 & 0x0F
        if rsv:
            raise self._fail(1002)
        if not b1 & 0x80:
            raise self._fail(1002)  # RFC 6455 §5.1: a client frame must be masked
        n = b1 & 0x7F
        if n == 126:
            n = int.from_bytes(await self.reader.readexactly(2), "big")
        elif n == 127:
            n = int.from_bytes(await self.reader.readexactly(8), "big")
            if n >> 63:
                raise self._fail(1002)
        if opcode >= 0x8 and (not fin or n > 125):
            raise self._fail(1002)
        if n > MAX_WS_MESSAGE:
            raise self._fail(1009)
        mask = await self.reader.readexactly(4)
        payload = _unmask(await self.reader.readexactly(n), mask)
        self.last_rx = time.monotonic()
        return fin, opcode, payload

    async def recv(self) -> tuple[int, bytes]:
        """The next text (1) or binary (2) message. Raises WsClosed when the socket ends."""
        message: bytearray | None = None
        kind = 0
        try:
            while True:
                fin, opcode, payload = await self._frame()
                if opcode == 0x8:
                    code = 1000
                    if len(payload) == 1:
                        raise self._fail(1002)
                    if len(payload) >= 2:
                        code = int.from_bytes(payload[:2], "big")
                        if (
                            code < 1000
                            or code in (1004, 1005, 1006)
                            or 1014 < code < 3000
                            or code > 4999
                        ):
                            raise self._fail(1002)
                        try:
                            payload[2:].decode("utf-8")
                        except UnicodeDecodeError:
                            raise self._fail(1007) from None
                    self.close(code)
                    raise WsClosed(code)
                if opcode == 0x9:
                    self._write(ws_frame(0xA, payload))
                    continue
                if opcode == 0xA:
                    continue
                if opcode in (0x1, 0x2):
                    if message is not None:
                        raise self._fail(1002)
                    message, kind = bytearray(payload), opcode
                elif opcode == 0x0:
                    if message is None:
                        raise self._fail(1002)
                    message += payload
                else:
                    raise self._fail(1002)
                if len(message) > MAX_WS_MESSAGE:
                    raise self._fail(1009)
                if fin:
                    data = bytes(message)
                    if kind == 0x1:
                        try:
                            data.decode("utf-8")
                        except UnicodeDecodeError:
                            raise self._fail(1007) from None
                    self.last_data = time.monotonic()
                    return kind, data
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            self.abort()
            raise WsClosed(1006) from None


# ── the relay ─────────────────────────────────────────────────────────────────


@dataclass
class Channel:
    """One pairing code's main channel or its `-agent` side channel. `body` is the chip (or, on
    the side channel, the creature page that said `hello`); `peers` are phones (or agents)."""

    name: str
    body: WebSocket | None = None
    body_hb: bool = False
    peers: set[WebSocket] = field(default_factory=set)
    # When the chip now on it was admitted (wall clock), for the api's robot list.
    body_since: float = 0.0
    # The PWA's moves sent to the creature on a side channel, awaiting its box_ack, by rid.
    acks: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    # The named gestures the creature on this side channel says its body has (box_info).
    gestures: tuple[str, ...] = ()

    def status(self) -> dict[str, object]:
        return {"t": "status", "awake": 1 if self.body is not None else 0}

    def to_peers(self, text: str) -> None:
        for peer in list(self.peers):
            peer.send_text(text)


def _parse(data: bytes) -> dict[str, Any] | None:
    try:
        msg = json.loads(data)
    except (ValueError, RecursionError):
        # Deep nesting under the frame cap would otherwise escape the socket's task.
        return None
    return msg if isinstance(msg, dict) else None


def _gesture_name(name: Any) -> bool:
    return isinstance(name, str) and len(name) <= GESTURE_MAX and bool(GESTURE_RE.fullmatch(name))


def _skill_set(skills: Any) -> bool:
    """A skill set: one to three of look, forward and back, each a library policy id."""
    return (
        isinstance(skills, dict)
        and 0 < len(skills) <= len(SKILL_MODES)
        and all(
            k in SKILL_MODES and isinstance(v, str) and POLICY_ID_RE.fullmatch(v)
            for k, v in skills.items()
        )
    )


def _gesture_names(names: Any) -> tuple[str, ...]:
    """A creature's reported gesture names, keeping only ones it could play, deduplicated."""
    if not isinstance(names, list):
        return ()
    kept = dict.fromkeys(n for n in names[: GESTURES_MAX * 2] if _gesture_name(n))
    return tuple(kept)[:GESTURES_MAX]


def _act_frame(frame: Any) -> dict[str, Any] | None:
    """The chip frame a PWA move may be, rebuilt from checked fields only, or None."""
    if not isinstance(frame, dict):
        return None
    kind = frame.get("t")
    if kind == "stop":
        return {"t": "stop"}
    if kind == "routine":
        return {"t": "routine", "name": "wiggle"} if frame.get("name") == "wiggle" else None
    steps = frame.get("steps")
    if kind != "act" or not isinstance(steps, list) or not 0 < len(steps) <= ACT_MAX_STEPS:
        return None
    out: list[dict[str, int]] = []
    for step in steps:
        if not isinstance(step, dict):
            return None
        vals = [step.get(k) for k in ("l", "r", "ms")]
        if not all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            return None
        l, r, ms = cast(list[int], vals)  # noqa: E741 (the wire's own name)
        if not (0 <= l <= 180 and 0 <= r <= 180 and ACT_MS[0] <= ms <= ACT_MS[1]):
            return None
        out.append({"l": l, "r": r, "ms": ms})
    return {"t": "act", "steps": out, "mode": "replace"}


def _without_key(hello: dict[str, Any]) -> dict[str, Any]:
    """A chip's hello as phones may see it: the device key never leaves the relay."""
    return {k: v for k, v in hello.items() if k != "key"}


class _Slot:
    """One socket's place in the counts, taken at admission and given back exactly once."""

    def __init__(self, app: GrowBot, *, unauth: bool) -> None:
        self._app = app
        self._held = True
        self._unauth = unauth
        app.sockets += 1
        if unauth:
            app.unauth_sockets += 1

    def release_unauth(self) -> None:
        if self._unauth:
            self._unauth = False
            self._app.unauth_sockets -= 1

    def release(self) -> None:
        self.release_unauth()
        if self._held:
            self._held = False
            self._app.sockets -= 1


class Backoff:
    """Failures per client over a sliding window; at the limit the client waits it out."""

    MAX_KEYS = 4096

    def __init__(self) -> None:
        self._fails: dict[str, collections.deque[float]] = {}

    def _recent(self, key: str, now: float) -> collections.deque[float]:
        fails = self._fails.get(key)
        if fails is None:
            if len(self._fails) >= self.MAX_KEYS:
                self._fails.pop(next(iter(self._fails)))
            fails = self._fails[key] = collections.deque()
        while fails and now - fails[0] > BACKOFF_WINDOW_S:
            fails.popleft()
        return fails

    def blocked(self, key: str, now: float | None = None) -> bool:
        return (
            len(self._recent(key, time.monotonic() if now is None else now))
            >= BACKOFF_LIMIT
        )

    def fail(self, key: str, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        self._recent(key, now).append(now)


# ── the app ───────────────────────────────────────────────────────────────────


@dataclass
class _Later:
    """A persona's dream the box makes for a page that went away: `waiting` out the hour,
    `dreaming`, or `ready` with the model's answer for the next open."""

    mark: str
    body: dict[str, Any]
    phone: str = ""
    state: str = "waiting"
    raw: str = ""
    task: asyncio.Task[None] | None = None
    # The page's pixel buffer, which the box paints this dream's picture for (U3), and the
    # picture with its shape once painted.
    pw: int = 0
    ph: int = 0
    pic: str = ""
    shape: dict[str, Any] | None = None
    paint: asyncio.Task[None] | None = None


def _reply_text(up: Upstream) -> str:
    """A chat completion's text, or "" for anything else (an error in a 200, no choices)."""
    try:
        text = json.loads(up.body)["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""
    return text if isinstance(text, str) else ""


class GrowBot:
    def __init__(self, config: Config, sessions: Sessions | None = None) -> None:
        self.config = config
        self.sessions = sessions or Sessions(
            key_file=config.token_file, epoch_file=config.session_file
        )
        self.csp = build_csp(config.site)
        self.channels: dict[str, Channel] = {}
        self.sockets = 0
        self.unauth_sockets = 0
        self.connections = 0
        # Apart, so a flood of one kind (say, hello-less sockets) never locks out the other.
        self.ticket_backoff = Backoff()
        self.hello_backoff = Backoff()
        self._pool: Executor = ThreadPoolExecutor(API_WORKERS, "growbot-api")
        self._streams: Executor = ThreadPoolExecutor(STREAM_WORKERS, "growbot-stream")
        self._gate: Executor = ThreadPoolExecutor(GATE_WORKERS, "growbot-gate")
        # The phones' soul sync, and the rider checks of relay sockets, each apart from the
        # doors and the brain calls, so a slow api queues neither tickets nor a page's pull.
        self._soul_pool: Executor = ThreadPoolExecutor(SOUL_WORKERS, "growbot-soul")
        self._rider_pool: Executor = ThreadPoolExecutor(SOUL_WORKERS, "growbot-rider")
        self._log_pool: Executor = ThreadPoolExecutor(1, "growbot-log")
        self._log_slots = threading.BoundedSemaphore(LOG_PENDING_MAX)
        self._diary_at: dict[str, collections.deque[float]] = {}
        self.rider_backoff = Backoff()
        self._proxy_addrs: set[str] = set()
        self._opening: collections.Counter[str] = collections.Counter()
        self._tunnel_addrs: set[str] = set()
        self._proxy_at = -math.inf
        self._models: list[dict[str, Any]] = []
        self._root_cert = b""
        self._root_cert_at = -math.inf
        self._models_at = -math.inf
        self._lexicon: dict[str, str] = {}
        self._lexicon_at = -math.inf
        # Each persona's voice, as its phone's poll and lines name it, so a turn's start can
        # warm a Qwen3 model; and when each Qwen3 model last spoke or was warmed.
        self._persona_voice: dict[str, str] = {}
        # Read-aloud's speed, pitch and effects, for a persona that follows read-aloud: its
        # poll carries them (`voice_fx`), and its lines to tts-stt take them.
        self._persona_fx: dict[str, dict[str, Any]] = {}
        self._voice_used: dict[str, float] = {}
        self._warming: set[asyncio.Task[None]] = set()
        self._clone_lines: dict[str, collections.deque[float]] = {}
        self._cals: dict[str, tuple[float, Any]] = {}
        self._policies: dict[str, tuple[float, bytes]] = {}
        self._wears: dict[tuple[str, str, str], tuple[float, bool]] = {}
        # Apart from the soul sync, so a slow api answering these polls never holds a soul.
        self._cal_pool: Executor = ThreadPoolExecutor(SOUL_WORKERS, "growbot-cal")
        # One paint at a time (the box paints one at a time anyway); apart from the soul sync,
        # so a paint's half a minute never holds a page's pull.
        self._paint_pool: Executor = ThreadPoolExecutor(1, "growbot-paint")
        # The box's own paints (U3), apart, so a 90 s one never queues a phone's past its stage.
        self._box_paint_pool: Executor = ThreadPoolExecutor(1, "growbot-box-paint")
        self._art_on = False
        # Paints running or queued: past one of each, a phone's paint is "not now" at once.
        self._painting = 0
        self._art_at = -math.inf
        self._act_rid = ACT_RID_BASE
        self._dreams: dict[str, _Later] = {}
        self._resets: dict[str, tuple[str, str, float]] = {}
        self.did = hashlib.sha256(b"growbot-on-the-box").hexdigest()[:16]

    # -- outbound ---------------------------------------------------------------

    async def _call(
        self, fn: Callable[..., Any], *args: Any, pool: Executor | None = None
    ) -> Any:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            pool or self._pool, functools.partial(fn, *args)
        )

    async def client_ip(self, req: Request) -> str:
        """The client a request is for: Caddy's X-Real-IP when it came from Caddy, else the
        peer itself (anything else on the network could otherwise name any address). When the
        client Caddy saw is the tunnel connector, Cloudflare's Cf-Connecting-IP: otherwise
        everyone away from home shares the connector's backoff bucket, and a few bad tickets
        from anywhere would lock the owner out of the away address."""
        if time.monotonic() - self._proxy_at > 60.0:
            self._proxy_at = time.monotonic()
            self._proxy_addrs = await self._resolve(
                self.config.trusted_proxy, self._proxy_addrs
            )
            self._tunnel_addrs = await self._resolve(
                self.config.trusted_tunnel, self._tunnel_addrs
            )
        if req.peer not in self._proxy_addrs:
            return req.peer
        real = _ip(req.header("x-real-ip"))
        if real is None:
            return req.peer
        if real in self._tunnel_addrs:
            return _bucket(req.header("cf-connecting-ip")) or real
        return real

    @staticmethod
    async def _resolve(name: str, last: set[str]) -> set[str]:
        """`name`'s addresses. A failed lookup keeps the last good answer: an empty proxy set
        would fold every client into one backoff bucket, and a few bad tickets would lock the
        owner out. The tunnel connector is off on a box without the tunnel, which resolves to
        nothing and so trusts no Cf-Connecting-IP."""
        try:
            infos = await asyncio.to_thread(socket.getaddrinfo, name, None)
        except OSError:
            return last
        return {str(i[4][0]) for i in infos}

    def _auth(self) -> dict[str, str]:
        try:
            token = self.config.token_file.read_text().strip()
        except OSError:
            token = ""
        if not token:
            _warn_once(
                "token",
                f"no api token at {self.config.token_file} yet; the api will refuse",
            )
            return {}
        _warned.discard("token")
        return {"Authorization": f"Bearer {token}"}

    def _api_post(
        self, path: str, payload: dict[str, Any], timeout: float = 10.0
    ) -> Upstream:
        headers = {"Content-Type": "application/json", **self._auth()}
        up = http_call(
            self.config.api_url + path,
            json.dumps(payload).encode(),
            headers,
            "POST",
            timeout,
        )
        if up.status == 401:
            _warn_once(f"401:{path}", f"the api refused {path} (401)")
        return up

    def _ok(self, up: Upstream) -> bool:
        if up.status != 200:
            return False
        try:
            return json.loads(up.body).get("ok") is True
        except (ValueError, AttributeError):
            return False

    def root_cert(self) -> bytes:
        """The box's LAN root, from the api. Public by nature (it is what a phone installs to
        trust the box) and served only here, on the LAN-only site, to phones signed in to
        nothing. A failed read keeps the last good copy."""
        now = time.monotonic()
        if now - self._root_cert_at < ROOT_CERT_CACHE_S:
            return self._root_cert
        # Claimed before the call, so requests arriving while it is in flight are served the
        # current copy instead of each asking the api.
        self._root_cert_at = now - ROOT_CERT_CACHE_S + ROOT_CERT_RETRY_S
        up = http_call(self.config.api_url + "/internal/growbot/lan-root", headers=self._auth())
        if up.status == 200 and b"BEGIN CERTIFICATE" in up.body and len(up.body) < 64 * 1024:
            self._root_cert, self._root_cert_at = up.body, time.monotonic()
        return self._root_cert

    def lexicon(self) -> dict[str, str]:
        """The owner's respelling list, from the api. A creature's voice reaches tts-stt from
        here, not through `/api/brain/tts`, so this is the only place it can be applied. A
        failed or garbled read keeps the last good list: a blip never undoes a fixed word."""
        now = time.monotonic()
        if now - self._lexicon_at < LEXICON_CACHE_S:
            return self._lexicon
        self._lexicon_at = now - LEXICON_CACHE_S + LEXICON_RETRY_S
        up = http_call(
            self.config.api_url + "/internal/growbot/pronunciation",
            headers=self._auth(),
            timeout=LEXICON_TIMEOUT_S,
        )
        if up.status != 200:
            return self._lexicon
        try:
            raw = json.loads(up.body).get("lexicon")
        except (ValueError, AttributeError):
            return self._lexicon
        if isinstance(raw, dict):
            self._lexicon = {
                w: v
                for w, v in raw.items()
                if isinstance(w, str) and isinstance(v, str) and w.strip() and v.strip()
            }
            self._lexicon_at = time.monotonic()
        return self._lexicon

    def models(self) -> list[dict[str, Any]]:
        """The box's installed models, as the api lists them. A failed read keeps the last good
        list, so a blip in the api never empties the creature's brain picker."""
        if time.monotonic() - self._models_at < MODELS_CACHE_S:
            return self._models
        up = http_call(
            self.config.api_url + "/internal/growbot/llm/v1/models",
            headers=self._auth(),
        )
        if up.status != 200:
            return self._models
        try:
            rows = json.loads(up.body).get("data")
        except (ValueError, AttributeError):
            return self._models
        if isinstance(rows, list):
            self._models = [
                {"id": r["id"], "vision": r.get("vision") is True}
                for r in rows
                if isinstance(r, dict) and isinstance(r.get("id"), str) and r["id"]
            ]
            self._models_at = time.monotonic()
        return self._models

    def default_model(self, models: list[dict[str, Any]]) -> str:
        vision = [m["id"] for m in models if m["vision"]]
        for name in PREFERRED_MODELS:
            if name in vision:
                return name
        if vision:
            return vision[0]
        if models:
            return models[0]["id"]
        return self.config.default_model

    # -- dispatch ---------------------------------------------------------------

    def _pwa_origin(self, req: Request | None) -> str:
        if req is None:
            return ""
        away = bool(req.header("x-growbot-away"))
        return pwa_origin(req.header("host"), away, self.config.pwa_host)

    def _base_headers(self, req: Request | None = None) -> list[tuple[str, str]]:
        pwa = self._pwa_origin(req)
        csp = self.csp.replace("frame-ancestors 'self'", f"frame-ancestors 'self' {pwa}")
        return [
            ("Content-Security-Policy", csp if pwa else self.csp),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "no-referrer"),
            ("Permissions-Policy", PERMISSIONS_POLICY),
        ]

    def _authed(self, req: Request) -> bool:
        return self._claims(req) is not None

    def _claims(self, req: Request) -> Claims | None:
        value = cookie_value(req.headers, SESSION_COOKIE)
        return self.sessions.claims(value) if value else None

    def _robot(self, req: Request) -> str | None:
        got = self._claims(req)
        return got.robot if got else None

    def _internal_ok(self, req: Request) -> bool:
        """The api's bearer: `growbot.token`, compared in constant time, re-read per call so
        a re-mint needs no restart. No token on disk means no caller is believed."""
        try:
            token = self.config.token_file.read_text().strip()
        except OSError:
            return False
        scheme, _, given = req.header("authorization").partition(" ")
        return (
            bool(token)
            and scheme.lower() == "bearer"
            and hmac.compare_digest(given.strip().encode(), token.encode())
        )

    def internal(self, req: Request) -> Response:
        """The api's routes: which robots are on the relay, dropping one, and a PWA move."""
        if not self._internal_ok(req):
            return json_response(401, {"error": "unauthorized"})
        if req.path == "/internal/robots" and req.method == "GET":
            robots = [
                {
                    "code": chan.name,
                    "since": time.strftime(
                        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(chan.body_since)
                    ),
                    "creature": self._creature(chan.name) is not None,
                    "gestures": list(self._gestures(chan.name)),
                }
                for chan in sorted(self.channels.values(), key=lambda c: c.name)
                if chan.body is not None and not chan.name.endswith("-agent")
            ]
            return json_response(200, {"robots": robots})
        if req.path == "/internal/robots/drop" and req.method == "POST":
            msg = _parse(req.body)
            code = msg.get("code") if msg else None
            if not isinstance(code, str) or not CODE_RE.fullmatch(code):
                return json_response(400, {"error": "code"})
            chan = self.channels.get(code)
            dropped = chan is not None and chan.body is not None
            if chan is not None and chan.body is not None:
                # 1008 like a failed hello: the robot's key no longer opens the relay.
                chan.body.close(1008, "revoked")
            return json_response(200, {"dropped": dropped})
        if req.path == "/internal/robots/act" and req.method == "POST":
            return self._internal_act(_parse(req.body))
        return json_response(404, {"error": "no such route"})

    def _internal_act(self, msg: dict[str, Any] | None) -> Response:
        """One PWA move (the Body tab's Calibrate) straight to the chip, as upstream's tester
        sends it: `{code, frame}`, the frame an `act`, the `wiggle` routine, or a `stop`.
        `sent` is False when no chip is on the relay for that code."""
        code = msg.get("code") if msg else None
        frame = msg.get("frame") if msg else None
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "code"})
        wire = _act_frame(frame)
        if wire is None:
            return json_response(400, {"error": "frame"})
        chan = self.channels.get(code)
        if chan is None or chan.body is None:
            return json_response(200, {"sent": False})
        self._act_rid = self._act_rid + 1 if self._act_rid < 2_147_483_647 else ACT_RID_BASE
        chan.body.send_text(json.dumps({**wire, "rid": self._act_rid}))
        return json_response(200, {"sent": True})

    def _creature(self, code: str) -> WebSocket | None:
        """The creature page on `code`'s side channel: the rider's phone, which runs the
        walk and spin policies on its own IMU, so only it can take a move."""
        chan = self.channels.get(f"{code}-agent")
        return chan.body if chan is not None else None

    def _gestures(self, code: str) -> tuple[str, ...]:
        chan = self.channels.get(f"{code}-agent")
        return chan.gestures if chan is not None and chan.body is not None else ()

    async def move(self, req: Request) -> Response:
        """The PWA's Body tab: one move for the creature wearing `code`, answered with what the
        creature said it did (`ok`, its move `state`, and `why` in its own words)."""
        if not self._internal_ok(req):
            return json_response(401, {"error": "unauthorized"})
        if req.method != "POST":
            return json_response(405, {"error": "post only"})
        msg = _parse(req.body)
        code = msg.get("code") if msg else None
        what = msg.get("move") if msg else None
        secs = msg.get("secs", 0) if msg else None
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "code"})
        if not isinstance(what, str) or what not in MOVES:
            return json_response(400, {"error": "move"})
        if (
            isinstance(secs, bool)
            or not isinstance(secs, int | float)
            or not (secs == 0 or MOVE_SECS[0] <= secs <= MOVE_SECS[1])
        ):
            return json_response(400, {"error": "secs"})
        # A walk or spin may name a trained walk from the library to run instead of the
        # creature's own (the creature loads it from POLICY_PATH).
        policy = msg.get("policy", "") if msg else ""
        if not isinstance(policy, str) or (
            policy and (what not in WALKS or not POLICY_ID_RE.fullmatch(policy))
        ):
            return json_response(400, {"error": "policy"})
        # Or a skill set (growbot-drive.js): a library policy for each of look, forward, back.
        skills = msg.get("skills") if msg else None
        if skills is not None and (policy or what not in WALKS or not _skill_set(skills)):
            return json_response(400, {"error": "skills"})
        if what == "look" and not policy and not skills:
            return json_response(400, {"error": "policy"})
        drive = msg.get("drive", "") if msg else ""
        if not isinstance(drive, str) or (
            drive and (not (policy or skills) or not DRIVE_RE.fullmatch(drive))
        ):
            return json_response(400, {"error": "drive"})
        # The face follower (growbot-follow.js): a skill set's look, followed, dry run, or one
        # of its camera settings.
        follow = msg.get("follow", "") if msg else ""
        if not isinstance(follow, str) or (
            follow and (follow not in FOLLOW or not skills or what != "look" or drive)
        ):
            return json_response(400, {"error": "follow"})
        name = msg.get("name", "") if msg else ""
        if (what == "gesture") != bool(name) or (name and not _gesture_name(name)):
            return json_response(400, {"error": "name"})
        chan = self.channels.get(f"{code}-agent")
        creature = chan.body if chan is not None else None
        if chan is None or creature is None:
            return json_response(409, {"error": "no_creature"})
        rid = secrets.token_hex(8)
        waiter: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        chan.acks[rid] = waiter
        try:
            frame: dict[str, Any] = {"t": "box_move", "rid": rid, "move": what, "secs": secs}
            if policy:
                frame["policy"] = policy
            if skills:
                frame["skills"] = skills
            if drive:
                frame["drive"] = drive
            if follow:
                frame["follow"] = follow
            if name:
                frame["name"] = name
            creature.send_json(frame)
            ack = await asyncio.wait_for(waiter, MOVE_ACK_S)
        except TimeoutError:
            return json_response(504, {"error": "no_answer"})
        finally:
            chan.acks.pop(rid, None)
        state = ack.get("state")
        why = ack.get("why")
        return json_response(
            200,
            {
                "ok": ack.get("ok") is True,
                "state": state[:40] if isinstance(state, str) else "",
                "why": why[:220] if isinstance(why, str) else "",
            },
        )

    async def steer(self, req: Request) -> Response:
        """The Body tab's continuous steering of the trained walk its Drive started (`drive`,
        the id it gave that walk's move): the heading (deg, left positive, from where the walk
        started), speed and camera height. Answered with whether that walk still runs there,
        so a Drive whose walk ended on the phone (a tip, a Stop from elsewhere) stops."""
        if not self._internal_ok(req):
            return json_response(401, {"error": "unauthorized"})
        if req.method != "POST":
            return json_response(405, {"error": "post only"})
        msg = _parse(req.body) or {}
        code = msg.get("code")
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "code"})
        drive = msg.get("drive")
        if not isinstance(drive, str) or not DRIVE_RE.fullmatch(drive):
            return json_response(400, {"error": "drive"})
        frame: dict[str, Any] = {"t": "box_steer", "drive": drive}
        for key, lo, hi in (("heading", -180, 180), ("speed", -1, 1), ("pitch", -1, 1)):
            v = msg.get(key)
            if isinstance(v, bool) or not isinstance(v, int | float) or not lo <= v <= hi:
                return json_response(400, {"error": key})
            frame[key] = v
        chan = self.channels.get(f"{code}-agent")
        creature = chan.body if chan is not None else None
        if chan is None or creature is None:
            return json_response(409, {"error": "no_creature"})
        rid = secrets.token_hex(8)
        waiter: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        chan.acks[rid] = waiter
        try:
            creature.send_json({**frame, "rid": rid})
            ack = await asyncio.wait_for(waiter, MOVE_ACK_S)
        except TimeoutError:
            return json_response(504, {"error": "no_answer"})
        finally:
            chan.acks.pop(rid, None)
        return json_response(200, {"ok": ack.get("ok") is True})

    def _same_origin(self, req: Request) -> bool:
        """A request a browser sent from another origin (the PWA on :443 is same-site, so
        SameSite=Strict alone lets its cookie through) is refused for anything that acts."""
        origin = req.header("origin")
        return not origin or origin == f"https://{req.header('host')}"

    def _framed_by_pwa(self, req: Request) -> bool:
        pwa = self._pwa_origin(req)
        if not pwa or req.header("sec-fetch-site") not in ("same-site", "same-origin"):
            return False
        ref = urllib.parse.urlsplit(req.header("referer"))
        return f"{ref.scheme}://{ref.netloc}" == pwa

    def _session_cookie(self, got: Claims) -> str:
        value = self.sessions.mint(robot=got.robot, persona=got.persona, phone=got.phone)
        return (
            f"{SESSION_COOKIE}={value}; HttpOnly; Secure; "
            f"SameSite=Strict; Path=/; Max-Age={SESSION_TTL_S}"
        )

    async def root_cert_route(self, req: Request) -> Response:
        if req.method not in ("GET", "HEAD"):
            return Response(405, b"method not allowed", headers=[("Allow", "GET, HEAD")])
        pem = await self._call(self.root_cert, pool=self._gate)
        if not pem:
            return Response(404, b"no certificate on this box")
        return Response(
            200,
            pem,
            "application/x-x509-ca-cert",
            headers=[
                ("Content-Disposition", 'attachment; filename="jbrain-box-root.crt"'),
                ("Cache-Control", "no-store"),
            ],
        )

    def start_page(self, req: Request) -> Response:
        """The installed app's start page: back into the creature, on the robot it last had."""
        if req.method not in ("GET", "HEAD"):
            return Response(405, b"method not allowed", headers=[("Allow", "GET, HEAD")])
        got = self._claims(req)
        if got is None:
            # A lapsed installed app scans a fresh code from JBrain's GrowBot screen.
            return Response(
                302, b"", headers=[("Location", "/setup.html"), ("Cache-Control", "no-store")]
            )
        # A persona's page asks the box which robot it wears as it loads (growbot-box.js), and
        # moves to that one, so the robot named at open is only where it starts.
        return Response(
            302,
            b"",
            headers=[
                ("Set-Cookie", self._session_cookie(got)),
                ("Location", _creature(got.robot)),
                ("Cache-Control", "no-store"),
            ],
        )

    async def handle(self, req: Request) -> Response:
        if req.path == "/open":
            return await self.open(req)
        if req.path == "/start":
            return self.start_page(req)
        if req.path == ROOT_CERT_PATH:
            return await self.root_cert_route(req)
        if req.path == "/internal/robots/move":
            return await self.move(req)
        if req.path == "/internal/robots/steer":
            return await self.steer(req)
        if req.path.startswith("/internal/"):
            return self.internal(req)
        if req.path in PUBLIC_PATHS and req.method in ("GET", "HEAD"):
            return await self.static(req)
        if not self._authed(req):
            return Response(401, UNAUTHORISED_PAGE, "text/html; charset=utf-8")
        if req.path.startswith("/api/"):
            if req.method not in ("GET", "HEAD") and not self._same_origin(req):
                return json_response(403, {"error": "cross-origin"})
            resp = await self.api(req)
        elif req.method not in ("GET", "HEAD"):
            return Response(
                405, b"method not allowed", headers=[("Allow", "GET, HEAD")]
            )
        else:
            resp = await self.static(req)
        # The robot's phone may keep one page open for weeks; its own calls renew it.
        if self.sessions.due(cookie_value(req.headers, SESSION_COOKIE)):
            renewed = self._session_cookie(self._claims(req) or Claims(""))
            resp.headers.append(("Set-Cookie", renewed))
        return resp

    async def open(self, req: Request) -> Response:
        ticket, code = req.arg("ticket"), req.arg("id")
        if (
            req.method != "GET"
            or not (0 < len(ticket) <= 512)
            or (code and not CODE_RE.fullmatch(code))
        ):
            return Response(400, b"bad link", headers=[("Cache-Control", "no-store")])
        # The PWA's link is a top-level navigation. Any other load (an <img>, a fetch) is some
        # page spending the owner's tries for them, so it is refused uncounted. A cross-site
        # navigation still opens (the PWA may be reached by another name), but counts in its
        # own bucket, so a page the owner visits cannot lock out the PWA's own link.
        # The installed app's service worker passes a navigation on with dest `empty` but
        # mode `navigate`, which no page's fetch, <img> or frame can claim: without this the
        # second open, the first one the worker controls, was refused. A frame is the PWA's
        # link only when the PWA itself is the framer (its GrowBot screen opens the creature
        # in place): the Referer must be the PWA's origin, which another same-site page (a
        # jcode preview) cannot claim, and the fetch must be same-site, which a sandboxed page
        # on the PWA's own origin (a JShare) is not. frame-ancestors shuts every other framer.
        dest = req.header("sec-fetch-dest")
        worker = dest == "empty" and req.header("sec-fetch-mode") == "navigate"
        framed = dest == "iframe" and self._framed_by_pwa(req)
        if dest and dest != "document" and not worker and not framed:
            return Response(403, b"open from the PWA", headers=[("Cache-Control", "no-store")])
        if req.header("sec-fetch-site") == "cross-site":
            # The session cookie is SameSite=Strict, so a cross-site navigation (the PWA reached
            # by its public name) arrives without it, and the phone would lose its id. Nothing is
            # spent here: this page's own refresh comes back same-site, with the cookie, marked
            # `hop` so its tries still count in the cross-site bucket.
            again = {"ticket": ticket, "hop": "1", **({"id": code} if code else {})}
            return Response(
                200,
                _landing("/open?" + urllib.parse.urlencode(again)),
                "text/html; charset=utf-8",
                headers=[("Cache-Control", "no-store")],
            )
        client = await self.client_ip(req)
        if req.arg("hop"):
            # Only a cross-site start sends `hop`; a page that adds it to a same-site link
            # just moves its own tries into that bucket.
            client = f"cross-site:{client}"
        if self.ticket_backoff.blocked(client):
            return Response(429, b"too many tries", headers=[("Retry-After", "300")])
        if self._opening[client] >= OPENING_PER_CLIENT:
            return Response(429, b"one at a time", headers=[("Retry-After", "5")])
        if sum(self._opening.values()) >= OPENING_MAX:
            return Response(503, b"busy", headers=[("Retry-After", "5")])
        # The phone id this browser already has, so it stays the same phone across tickets (a
        # persona ticket spent here closes the persona it held). Only a valid session's.
        held = self._claims(req)
        self._opening[client] += 1
        try:
            up = await self._call(
                self._api_post,
                "/internal/growbot/ticket/redeem",
                {
                    "ticket": ticket,
                    "phone": held.phone if held else "",
                    "label": phone_label(req.header("user-agent")),
                },
                pool=self._gate,
            )
        finally:
            self._opening[client] -= 1
            if self._opening[client] <= 0:
                del self._opening[client]
        got = _redeemed(up) if self._ok(up) else None
        if got is None:
            self.ticket_backoff.fail(client)
            return Response(401, UNAUTHORISED_PAGE, "text/html; charset=utf-8")
        if held and held.phone and not got.phone:
            # A G2 ticket on a phone that held a persona: it keeps its id for the next one.
            got = Claims(got.robot, "", held.phone)
        # The ticket names the robot, not the link: `id` is the phone's to edit, so it is
        # only checked for shape above and never trusted.
        code = got.robot
        # The session carries the robot the ticket named, so the installed app's /start
        # reopens the same way and the relay lets this phone join that robot alone.
        # A page, not a 302: the PWA's link may be a cross-site navigation (when the PWA is reached by its public name), and a browser withholds
        # a SameSite=Strict cookie for the rest of a cross-site redirect chain, so a 302 landed
        # on the creature signed out. This page's own refresh starts on this site, and the
        # cookie stays Strict, so another site's link opens nothing signed in unless it carries
        # a live ticket, which only the owner mints (the cross-site bounce above accepts that).
        return Response(
            200,
            _landing(_creature(code)),
            "text/html; charset=utf-8",
            headers=[("Set-Cookie", self._session_cookie(got)), ("Cache-Control", "no-store")],
        )

    # -- static -----------------------------------------------------------------

    def resolve(self, raw_path: str) -> Path | None:
        try:
            path = urllib.parse.unquote(raw_path, errors="strict")
        except UnicodeDecodeError:
            return None
        if "\x00" in path or "\\" in path:
            return None
        parts = [p for p in path.split("/") if p]
        # Dot segments are traversal and dotfiles are never part of the app.
        if any(p.startswith(".") for p in parts):
            return None
        root = self.config.site.resolve()
        try:
            full = root.joinpath(*parts).resolve()
        except (OSError, ValueError):
            return None
        if not full.is_relative_to(root):
            return None
        if full.is_dir():
            full = full / "index.html"
        return full if full.is_file() else None

    async def static(self, req: Request) -> Response:
        full = self.resolve(req.path)
        if full is None:
            return Response(404, b"not found")
        st = full.stat()
        etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        headers = [("Cache-Control", "no-cache"), ("ETag", etag)]
        if req.header("if-none-match") == etag:
            return Response(304, headers=headers)
        ctype = CONTENT_TYPES.get(full.suffix.lower()) or (
            mimetypes.guess_type(full.name)[0] or "application/octet-stream"
        )
        return Response(
            200,
            ctype=ctype,
            headers=headers,
            stream=_file_chunks(full),
            length=st.st_size,
        )

    # -- the /api shim ------------------------------------------------------------

    async def api(self, req: Request) -> Response:
        name = req.path[len("/api/") :]
        if req.path in (SOUL_PATH, SOUL_PATH + "/state"):
            return await self.soul_route(req)
        if req.path == CAL_PATH:
            return await self.cal_route(req)
        if req.path == POLICY_PATH:
            return await self.policy_route(req)
        if req.path == BODYTEST_PATH:
            return await self.bodytest_route(req)
        if req.path == SKILLS_PATH:
            return await self.skills_route(req)
        if req.path in (MEMORY_PATH, MEMORY_PATH + "/view", MEMORY_PATH + "/forget"):
            return await self.memory_route(req)
        if req.path == PREFS_PATH:
            return await self.prefs_route(req)
        if req.path in BRAIN_ROUTES:
            return await self.brain_route(req)
        if req.path == DREAM_PATH:
            return await self.dream_route(req)
        if req.path == DREAM_ART_PATH:
            return await self.dream_art_route(req)
        if req.path == DREAM_PIC_PATH:
            return await self.dream_pic_route(req)
        if name in ("journal", "episodes") and req.method == "DELETE":
            # The app's erase flow reads a JSON answer; there is nothing here to erase.
            return json_response(200, {"ok": True})
        if name == "gallery" and req.arg("download"):
            return json_response(404, {"error": "no gallery on the box"})
        if name == "journal" and req.method == "POST":
            return self.diary(req)
        if name in ("journal", "episodes", "gallery", "ev", "hit", "feedback"):
            # Upstream's server-side telemetry and cloud stores: answered, kept nowhere.
            return Response(204)
        if name == "config":
            return await self.config_route(req)
        if name == "models":
            return await self.models_route()
        if name == "device":
            return json_response(200, self.device())
        if name in ("redeem", "transfer"):
            return json_response(410, {"ok": False, "error": "not on this box"})
        if req.method != "POST":
            return json_response(405, {"error": "method not allowed"})
        if name == "llm":
            target = req.arg("target")
            if target == "openrouter":
                return await self.llm(req, stream=False)
            if target in ("groq-audio", "deepinfra-audio"):
                return await self.stt(req)
            return json_response(400, {"error": "unknown target"})
        if name == "llm-stream":
            if req.arg("target") != "openrouter":
                return json_response(400, {"error": "unknown target"})
            return await self.llm(req, stream=True)
        if name == "fish-tts":
            return await self.tts(req)
        return json_response(404, {"error": "not found"})

    async def cal_route(self, req: Request) -> Response:
        """`GET ?id=<code>`: the robot's calibration as the PWA saved it, which growbot-box.js
        copies into `gb_walk_cal`; `{cal: null}` when never saved, or when the api cannot say,
        so the phone keeps what it has. Only the robot this phone drives: `gb_walk_cal` is one
        key per phone, so a link naming another robot must not leave that robot's trims on it
        (that also gets `{cal: null}`)."""
        if req.method != "GET":
            return json_response(405, {"error": "method not allowed"})
        code = req.arg("id")
        headers = [("Cache-Control", "no-store")]
        if not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "id"}, headers)
        claims = self._claims(req)
        if claims is None or not await self._drives(claims, code):
            return json_response(200, {"cal": None}, headers)
        return json_response(200, {"cal": await self._cal(code)}, headers)

    async def _drives(self, claims: Claims, code: str) -> bool:
        """The robot its ticket named, or the one its persona wears now (asked of the api,
        and remembered a while, since the page asks every few seconds)."""
        if claims.robot == code:
            return True
        if not claims.persona:
            return False
        key = (claims.persona, claims.phone, code)
        hit = self._wears.get(key)
        if hit is not None and time.monotonic() - hit[0] < WEARS_CACHE_S:
            return hit[1]
        may = await self._call(self.may_drive, claims, code, pool=self._cal_pool)
        if len(self._wears) > 64:
            self._wears.clear()
        self._wears[key] = (time.monotonic(), may is True)
        return may is True

    async def _cal(self, code: str) -> Any:
        now = time.monotonic()
        hit = self._cals.get(code)
        if hit is not None and now - hit[0] < CAL_CACHE_S:
            return hit[1]
        url = f"{self.config.api_url}/internal/growbot/robots/{code}/cal"
        up = await self._call(
            http_call, url, None, self._auth(), "GET", 5.0, pool=self._cal_pool
        )
        got = _parse(up.body) if up.status == 200 else None
        cal = got.get("cal") if got is not None else None
        cal = cal if isinstance(cal, dict) else None
        if len(self._cals) > 64:
            self._cals.clear()
        self._cals[code] = (time.monotonic(), cal)
        return cal

    async def bodytest_route(self, req: Request) -> Response:
        """`POST`: one chunk of a body test's log, kept by the api for review. Only from a phone
        that drives the robot it names, so one phone can't write into another robot's runs.
        Sent and answered in order (the page waits for each), unlike the diary's best effort:
        a run read back later is only as good as its missing chunks."""
        if req.method != "POST":
            return json_response(405, {"error": "method not allowed"})
        if len(req.body) > MAX_BODYTEST_BODY:
            return json_response(413, {"error": "too big"})
        msg = _parse(req.body)
        if msg is None:
            return json_response(400, {"error": "json"})
        code, run = msg.get("robot"), msg.get("run")
        if not isinstance(code, str) or not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "robot"})
        if not isinstance(run, str) or not BODYTEST_RUN_RE.fullmatch(run):
            return json_response(400, {"error": "run"})
        claims = self._claims(req)
        if claims is None or not await self._drives(claims, code):
            return json_response(403, {"error": "not this phone's robot"})
        payload = {k: msg[k] for k in ("run", "seq", "status", "summary", "rows", "skills") if k in msg}
        payload["robot"] = code
        if claims.persona:
            payload["persona"] = claims.persona
        up = await self._call(
            self._api_post, "/internal/growbot/bodytests", payload, pool=self._cal_pool
        )
        if up.status != 200:
            return json_response(502, {"ok": False, "status": up.status})
        got = _parse(up.body)
        # Refused by the api (a finished run's straggler, a run over its cap): said, not kept.
        if not (isinstance(got, dict) and got.get("ok") is True):
            return json_response(409, {"ok": False})
        return json_response(200, {"ok": True})

    async def skills_route(self, req: Request) -> Response:
        """`GET ?robot=<code>`: the library's skill set (`{"skills": {look, forward, back} |
        null}`), for a phone that drives that robot, so its wake screen can start a body test
        with no PWA in hand."""
        if req.method != "GET":
            return json_response(405, {"error": "method not allowed"})
        headers = [("Cache-Control", "no-store")]
        code = req.arg("robot")
        if not CODE_RE.fullmatch(code):
            return json_response(400, {"error": "robot"}, headers)
        claims = self._claims(req)
        if claims is None or not await self._drives(claims, code):
            return json_response(403, {"error": "not this phone's robot"}, headers)
        url = f"{self.config.api_url}/internal/growbot/skills"
        up = await self._call(
            http_call, url, None, self._auth(), "GET", 10.0, pool=self._cal_pool
        )
        got = _parse(up.body) if up.status == 200 else None
        if not isinstance(got, dict) or "skills" not in got:
            return json_response(502, {"error": "the box didn't answer"}, headers)
        skills = got["skills"]
        if skills is not None and not (
            isinstance(skills, dict)
            and skills
            and all(
                k in SKILL_MODES and POLICY_ID_RE.fullmatch(str(v))
                for k, v in skills.items()
            )
        ):
            return json_response(502, {"error": "the box didn't answer"}, headers)
        return json_response(200, {"skills": skills}, headers)

    async def policy_route(self, req: Request) -> Response:
        """`GET ?id=<uuid>`: a library policy's JSON for the creature's runner, read from the
        api. Any signed-in phone may load one: a policy is weights, not anyone's data, and
        the move that names it already came from the robot's owner."""
        if req.method != "GET":
            return json_response(405, {"error": "method not allowed"})
        pid = req.arg("id")
        headers = [("Cache-Control", "no-store")]
        if not POLICY_ID_RE.fullmatch(pid):
            return json_response(400, {"error": "id"}, headers)
        now = time.monotonic()
        hit = self._policies.get(pid)
        if hit is None or now - hit[0] >= POLICY_CACHE_S:
            url = f"{self.config.api_url}/internal/growbot/policies/{pid}"
            up = await self._call(
                http_call, url, None, self._auth(), "GET", 10.0, pool=self._cal_pool
            )
            ok = up.status == 200 and _parse(up.body) is not None
            if len(self._policies) > 16:
                self._policies.clear()
            # The api's 404 is kept too (as empty), so a page asking for ids that don't
            # exist can't hold the cal pool's threads, which the legs' polls share.
            if ok or up.status == 404:
                hit = self._policies[pid] = (now, up.body if ok else b"")
            if not ok:
                return json_response(404, {"error": "no such policy"}, headers)
        if not hit or not hit[1]:
            return json_response(404, {"error": "no such policy"}, headers)
        return Response(200, hit[1], "application/json", headers=headers)

    async def soul_route(self, req: Request) -> Response:
        """The persona's soul, which lives on the box (plan §2c): `GET` pulls it, `POST
        {base, soul}` pushes the creature's write against the version it pulled, and `GET
        …/state` is the cheap poll (version, and the robot it wears). 204 for a G2 session,
        whose creature keeps its soul on the phone. 409 `moved`, 409 `newer`, 404 `gone`, 413
        and 400 are the api's; anything else the api says is a 503 the page retries."""
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=[("Cache-Control", "no-store")])
        who = {"persona": claims.persona, "phone": claims.phone}
        state = req.path.endswith("/state")
        if req.method == "GET":
            path = "/internal/growbot/soul/state" if state else "/internal/growbot/soul/pull"
            payload: dict[str, Any] = who
        elif req.method == "POST" and not state:
            msg = _parse(req.body)
            if msg is not None and "op" in msg:
                return await self._soul_reset(claims.persona, claims.phone, msg)
            base = msg.get("base") if msg else None
            if msg is None or isinstance(base, bool) or not isinstance(base, int):
                return json_response(400, {"error": "a soul and the version it came from"})
            if msg.get("persona") != claims.persona:
                # The page names the persona its write came from; a phone given another
                # persona since never pushes the old one's soul into the new one.
                return json_response(409, {"error": "other"})
            path = "/internal/growbot/soul/push"
            payload = {**who, "base": base, "soul": msg.get("soul")}
        else:
            return json_response(405, {"error": "method not allowed"})
        up = await self._call(self._api_post, path, payload, pool=self._soul_pool)
        headers = [("Cache-Control", "no-store")]
        if up.status == 200:
            got = _parse(up.body)
            if got is None:
                return json_response(503, {"error": "the box is busy"}, headers)
            # The page keeps which persona its unsent writes belong to, so a phone that was
            # given another persona never pushes the old one's soul into the new one.
            pull = req.method == "GET" and not state
            extra: dict[str, Any] = (
                {"undo_s": self._undo_left(claims.phone, claims.persona)} if pull else {}
            )
            if req.method == "GET" and state:
                extra["da"] = 1 if await self._art(claims) else 0
                self._keep_voice(claims.persona, got.get("voice"))
            if req.method == "GET":
                # A pull carries the read-aloud effects too, so a line said before the first
                # state poll already has them.
                fx = got.get("voice_fx")
                self._persona_fx[claims.persona] = fx if isinstance(fx, dict) else {}
            return json_response(200, {**got, **extra, "persona": claims.persona}, headers)
        if up.status in (400, 404, 409, 413):
            try:
                detail = json.loads(up.body).get("detail")
            except (ValueError, AttributeError):
                detail = None
            why = detail if isinstance(detail, str) else "refused"
            return json_response(up.status, {"error": why[:200]}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    def _undo_left(self, phone: str, persona: str) -> int:
        kept = self._resets.get(phone)
        if kept is None or kept[0] != persona:
            return 0
        left = kept[2] - time.monotonic()
        if left <= 0:
            self._resets.pop(phone, None)
            return 0
        return math.ceil(left)

    async def _soul_reset(self, persona: str, phone: str, msg: dict[str, Any]) -> Response:
        """`POST {op: "reset", persona}`: upstream's "reset his brain", on the box. The api
        checkpoints the soul and visual memories, then writes the newborn; this keeps the
        checkpoint's id for this phone alone. `POST {op: "undo", persona}` restores that one
        checkpoint, once, while this phone still holds the persona and within its time. The
        page never names a checkpoint, so it can restore no other."""
        headers = [("Cache-Control", "no-store")]
        op = msg.get("op")
        if op not in ("reset", "undo"):
            return json_response(400, {"error": "reset or undo"}, headers)
        base = msg.get("base")
        if isinstance(base, bool) or not isinstance(base, int):
            return json_response(400, {"error": "the version it came from"}, headers)
        if msg.get("persona") != persona:
            return json_response(409, {"error": "other"}, headers)
        payload: dict[str, Any] = {"persona": persona, "phone": phone, "op": op, "base": base}
        if op == "undo":
            if not self._undo_left(phone, persona):
                return json_response(404, {"error": "gone"}, headers)
            # Spent before the call: an undo that fails is not tried twice on one checkpoint.
            payload["checkpoint"] = self._resets.pop(phone)[1]
        up = await self._call(
            self._api_post, "/internal/growbot/soul/reset", payload, pool=self._soul_pool
        )
        got = _parse(up.body) if up.status == 200 else None
        if got is not None:
            cid, undo_s = got.get("checkpoint"), got.get("undo_s")
            if op == "reset" and isinstance(cid, str) and cid and isinstance(undo_s, int):
                if phone not in self._resets and len(self._resets) >= RESETS_MAX:
                    self._resets.pop(next(iter(self._resets)))
                # Ended a little before the api's, which counts from its checkpoint: the page
                # never offers an undo the api would refuse after the slot is spent.
                self._resets[phone] = (persona, cid, time.monotonic() + undo_s - RESET_SLACK_S)
            out = {"version": got.get("version"), "undo_s": self._undo_left(phone, persona)}
            if isinstance(got.get("soul"), dict):
                out["soul"] = got["soul"]
            return json_response(200, out, headers)
        if up.status in (400, 404, 409):
            try:
                detail = json.loads(up.body).get("detail")
            except (ValueError, AttributeError):
                detail = None
            why = detail if isinstance(detail, str) else "refused"
            return json_response(up.status, {"error": why[:200]}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    async def prefs_route(self, req: Request) -> Response:
        """The persona's settings, the creature's own localStorage keys: `GET` pulls them
        (`prefs` null until a phone first sent its own), `POST {persona, set, drop}` sends a
        change. 204 for a G2 session, whose creature keeps them on the phone; the api's 400,
        404, 409 and 413 pass through, anything else is a 503 the page retries."""
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=[("Cache-Control", "no-store")])
        who: dict[str, Any] = {"persona": claims.persona, "phone": claims.phone}
        if req.method == "GET":
            path, payload = "/internal/growbot/prefs/pull", who
        elif req.method == "POST":
            msg = _parse(req.body)
            if msg is None:
                return json_response(400, {"error": "a settings change"})
            if msg.get("persona") != claims.persona:
                # As the soul's push: a page still on a persona this phone has since swapped
                # never writes its settings into the new one.
                return json_response(409, {"error": "other"})
            path = "/internal/growbot/prefs/push"
            payload = {**who, "set": msg.get("set"), "drop": msg.get("drop")}
        else:
            return json_response(405, {"error": "method not allowed"})
        up = await self._call(self._api_post, path, payload, pool=self._soul_pool)
        headers = [("Cache-Control", "no-store")]
        if up.status == 200:
            got = _parse(up.body)
            if got is None:
                return json_response(503, {"error": "the box is busy"}, headers)
            return json_response(200, {**got, "persona": claims.persona}, headers)
        if up.status in (400, 404, 409, 413):
            try:
                detail = json.loads(up.body).get("detail")
            except (ValueError, AttributeError):
                detail = None
            why = detail if isinstance(detail, str) else "refused"
            return json_response(up.status, {"error": why[:200]}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    async def memory_route(self, req: Request) -> Response:
        """The persona's visual memories, which live on the box (wave G4d): `GET` lists what
        the box holds (each record's fields and its views' times, never a picture), `GET
        …/view?id=&i=` is one picture as base64, `POST {persona, memory}` keeps a record the
        creature saved, and `POST …/forget {persona, ids}` drops ones it forgot. 204 for a G2
        session; the api's 400, 404, 409 and 413 pass through, anything else is a 503."""
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=[("Cache-Control", "no-store")])
        who: dict[str, Any] = {"persona": claims.persona, "phone": claims.phone}
        sub = req.path[len(MEMORY_PATH) :]
        picture = False
        if req.method == "GET" and sub == "":
            path, payload = "/internal/growbot/memories/list", who
        elif req.method == "GET" and sub == "/view":
            mid, i = req.arg("id"), req.arg("i")
            if not MEMORY_ID_RE.fullmatch(mid) or i not in ("0", "1", "2"):
                return json_response(400, {"error": "a memory id and a view"})
            path, payload, picture = (
                "/internal/growbot/memories/view",
                {**who, "id": mid, "i": int(i)},
                True,
            )
        elif req.method == "POST" and sub in ("", "/forget"):
            msg = _parse(req.body)
            if msg is None:
                return json_response(400, {"error": "a visual memory"})
            if msg.get("persona") != claims.persona:
                # As the soul's push: a page still on a persona this phone has since swapped
                # never writes its memories into the new one.
                return json_response(409, {"error": "other"})
            if sub == "":
                path, payload = "/internal/growbot/memories/keep", {
                    **who,
                    "memory": msg.get("memory"),
                }
            else:
                path, payload = "/internal/growbot/memories/forget", {
                    **who,
                    "ids": msg.get("ids"),
                }
        else:
            return json_response(405, {"error": "method not allowed"})
        up = await self._call(self._api_post, path, payload, pool=self._soul_pool)
        headers = [("Cache-Control", "no-store")]
        if up.status == 200 and picture:
            # IndexedDB keeps a view as the base64 of its JPEG, so it is sent that way.
            return json_response(
                200, {"j": base64.b64encode(up.body).decode("ascii")}, headers
            )
        if up.status == 200:
            got = _parse(up.body)
            if got is None:
                return json_response(503, {"error": "the box is busy"}, headers)
            return json_response(200, {**got, "persona": claims.persona}, headers)
        if up.status in (400, 404, 409, 413):
            try:
                detail = json.loads(up.body).get("detail")
            except (ValueError, AttributeError):
                detail = None
            why = detail if isinstance(detail, str) else "refused"
            return json_response(up.status, {"error": why[:200]}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    async def brain_route(self, req: Request) -> Response:
        """`POST …/search {persona, q}`, `…/web {persona, q}`, `…/where {persona}` and
        `POST …/note {persona, text}` for the persona this phone holds. 204 for a G2 session;
        the api's 400, 403 (`off`), 404, 409 and 429 pass through, anything else is a 503."""
        headers = [("Cache-Control", "no-store")]
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=headers)
        if req.method != "POST":
            return json_response(405, {"error": "method not allowed"}, headers)
        msg = _parse(req.body) if len(req.body) <= MAX_BRAIN_BODY else None
        if msg is None:
            return json_response(400, {"error": "a search or a note"}, headers)
        if msg.get("persona") != claims.persona:
            return json_response(409, {"error": "other"}, headers)
        who: dict[str, Any] = {"persona": claims.persona, "phone": claims.phone}
        op = req.path.rsplit("/", 1)[-1]
        if op in ("search", "web"):
            path, payload = f"/internal/growbot/brain/{op}", {
                **who,
                "q": str(msg.get("q", "")),
            }
        elif op == "where":
            path, payload = "/internal/growbot/brain/where", who
        else:
            path, payload = "/internal/growbot/brain/note", {
                **who,
                "text": str(msg.get("text", "")),
            }
        up = await self._call(
            self._api_post, path, payload, BRAIN_TIMEOUT_S, pool=self._soul_pool
        )
        if up.status == 200:
            got = _parse(up.body)
            if got is None:
                return json_response(503, {"error": "the box is busy"}, headers)
            return json_response(200, got, headers)
        if up.status in (400, 403, 404, 409, 429):
            try:
                detail = json.loads(up.body).get("detail")
            except (ValueError, AttributeError):
                detail = None
            why = detail if isinstance(detail, str) else "refused"
            return json_response(up.status, {"error": why[:200]}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    async def dream_route(self, req: Request) -> Response:
        """`POST {op: "later", persona, print, body}` from a page going away: the dream call
        it would have made, made DREAM_LATER_S from now. `POST {op: "open", persona}` from a
        visit opening: a dream still waiting is called off (the visit goes on), one under way
        is waited for, and a finished one is handed over once, `{raw, print}`. 204 for a G2
        session, whose creature keeps its soul on the phone."""
        headers = [("Cache-Control", "no-store")]
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=headers)
        if req.method != "POST":
            return json_response(405, {"error": "method not allowed"}, headers)
        msg = _parse(req.body)
        if msg is None or msg.get("op") not in ("later", "open"):
            return json_response(400, {"error": "a dream to keep or a visit opening"}, headers)
        if msg.get("persona") != claims.persona:
            return json_response(409, {"error": "other"}, headers)
        persona, phone = claims.persona, claims.phone
        # A session outlives a hand-over: only the phone that holds the persona now may plant,
        # call off or read its dream, the same hold the api keeps for the soul.
        held = await self._call(
            self._api_post,
            "/internal/growbot/soul/state",
            {"persona": persona, "phone": phone},
            pool=self._soul_pool,
        )
        if held.status != 200:
            why = "moved" if held.status == 409 else "gone" if held.status == 404 else ""
            if why:
                return json_response(held.status, {"error": why}, headers)
            return json_response(503, {"error": "the box is busy"}, headers)
        if msg["op"] == "open":
            return json_response(200, await self._dream_open(persona, phone), headers)
        body, mark = msg.get("body"), msg.get("print")
        if (
            not isinstance(body, dict)
            or not isinstance(body.get("messages"), list)
            or not isinstance(mark, str)
            or not 0 < len(mark) <= 64
        ):
            return json_response(400, {"error": "a dream call and its print"}, headers)
        self._dream_drop(persona)
        if len(self._dreams) >= DREAMS_MAX:
            return json_response(503, {"error": "the box is busy"}, headers)
        later = _Later(mark, body, phone)
        pw, ph = msg.get("pw"), msg.get("ph")
        if isinstance(pw, int) and isinstance(ph, int) and 16 <= pw <= 512 and 16 <= ph <= 2048:
            later.pw, later.ph = pw, ph
        later.task = asyncio.create_task(self._dream_later(persona, later))
        self._dreams[persona] = later
        return json_response(200, {"ok": True}, headers)

    def _dream_drop(self, persona: str) -> None:
        old = self._dreams.pop(persona, None)
        if old is not None and old.task is not None and old.state == "waiting":
            old.task.cancel()
        if old is not None and old.paint is not None:
            old.paint.cancel()

    async def _dream_open(self, persona: str, phone: str) -> dict[str, object]:
        later = self._dreams.get(persona)
        if later is None:
            return {"ok": True}
        if later.phone != phone:
            # Planted by a phone that has since handed the persona over: its soul moved on.
            self._dream_drop(persona)
            return {"ok": True}
        opened = time.monotonic()
        if later.state == "dreaming" and later.task is not None:
            # A phone opening as the box dreams waits for it, rather than dreaming twice.
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(later.task), DREAM_WAIT_S)
        if self._dreams.get(persona) is not later:
            return {"ok": True}
        if later.state != "ready":
            self._dream_drop(persona)
            return {"ok": True}
        if later.paint is not None and not later.paint.done():
            # The words are never lost to a slow paint: past this, they land unpainted.
            wait = min(DREAM_WAIT_S - (time.monotonic() - opened), DREAM_PIC_WAIT_S)
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(later.paint), max(0.0, wait))
        if self._dreams.get(persona) is not later:
            return {"ok": True}
        self._dream_drop(persona)
        out: dict[str, object] = {"ok": True, "raw": later.raw, "print": later.mark}
        if later.pic and later.shape is not None:
            out["pic"], out["shape"] = later.pic, later.shape
        return out

    async def _dream_paint(self, persona: str, later: _Later) -> None:
        """The picture for a dream the box dreamt, painted as soon as its words are in and kept
        beside them for the open that lands it. The api checks the planting phone still holds
        the persona; any refusal leaves the dream unpainted."""
        try:
            await self._dream_paint_once(persona, later)
        except Exception as exc:  # noqa: BLE001 - a failed paint lands the dream unpainted
            _warn_once("dream-paint", f"a dream's picture failed: {exc!r}"[:200])

    async def _dream_paint_once(self, persona: str, later: _Later) -> None:
        got = later_ask(later.raw, later.pw, later.ph)
        if got is None or not await self._art_on_for(persona, later.phone):
            return
        ask, shape = got
        payload = {
            "persona": persona,
            "phone": later.phone,
            "op": "paint",
            "later": True,
            "budget_s": DREAM_ART_LATER_BUDGET_S,
            **ask,
        }
        up = await self._call(
            self._api_post,
            "/internal/growbot/dream-art",
            payload,
            DREAM_ART_LATER_BUDGET_S + 5.0,
            pool=self._box_paint_pool,
        )
        msg = _parse(up.body) if up.status == 200 else None
        url = msg.get("dataUrl") if msg else None
        if isinstance(url, str) and DREAM_PIC_URL_RE.fullmatch(url):
            later.pic, later.shape = url, shape
        elif up.status != 503 or up.why or b'"cold"' in up.body:
            # The api's own "not now" is quiet; a paint that outran its call, or one that started
            # cold and outran even the 90 s a dream nobody is watching gets, is said.
            _warn_once("dream-paint", f"a dream's picture failed ({up.status} {up.why})")

    async def _art_on_for(self, persona: str, phone: str) -> bool:
        return await self._art(Claims("", persona, phone))

    async def _dream_later(self, persona: str, later: _Later) -> None:
        await asyncio.sleep(DREAM_LATER_S)
        later.state = "dreaming"
        raw = ""
        try:
            models = await self._call(self.models)
            body = self.llm_body(json.dumps(later.body).encode(), False, models)
            if body is not None:
                url = self.config.api_url + "/internal/growbot/llm/v1/chat/completions"
                head = {
                    "Content-Type": "application/json",
                    "X-Growbot-Persona": persona,
                    "X-Growbot-Dream": "1",
                    **self._auth(),
                }
                up = await self._call(
                    http_call,
                    url,
                    body,
                    head,
                    "POST",
                    UPSTREAM_TIMEOUT_S,
                    pool=self._streams,
                )
                raw = _reply_text(up) if up.status == 200 else ""
        except Exception as exc:  # noqa: BLE001 - a failed dream leaves the next open to dream
            _warn_once("dream", f"a dream for later failed: {exc!r}"[:200])
        finally:
            later.body = {}
            if raw and self._dreams.get(persona) is later:
                later.raw, later.state = raw, "ready"
                if later.pw:
                    later.paint = asyncio.create_task(self._dream_paint(persona, later))
            elif self._dreams.get(persona) is later:
                del self._dreams[persona]

    def device(self) -> dict[str, object]:
        """One owned device with nothing metered: upstream's credit and adoption UI reads these."""
        return {
            "ok": True,
            "token": "box",
            "did": self.did,
            "hasPass": True,
            "balanceUsd": 0,
            "spentUsd": 0,
            "freeLeftUsd": 0,
            "freeLifetimeUsd": 0,
            "totalPurchased": 0,
        }

    async def config_route(self, req: Request) -> Response:
        models = await self._call(self.models)
        pick = self.default_model(models)
        # `da`: the box paints dream pictures, for a creature whose persona lives on the box (a
        # G2 session keeps its own and gets none). `gu`: no growbot.dev, so nothing to update
        # from. Upstream reads both only from a config with `updatedAt`.
        claims = self._claims(req)
        da = 1 if claims is not None and claims.persona and await self._art(claims) else 0
        return json_response(
            200,
            {
                "fast": pick,
                "active": pick,
                "dream": pick,
                "fallback": pick,
                "wall": "",
                "raw": 0,
                "da": da,
                "gu": 0,
                "updatedAt": int(time.time() * 1000),
            },
            [("Cache-Control", "no-store")],
        )

    async def _art(self, claims: Claims) -> bool:
        """Whether the box paints: the api's word, kept a minute for the whole box (it is the
        box's, not the persona's; the api only asks that a phone names itself). A failed ask
        keeps the last."""
        now = time.monotonic()
        if now - self._art_at < DREAM_ART_STATE_S:
            return self._art_on
        self._art_at = now
        up = await self._call(
            self._api_post,
            "/internal/growbot/dream-art/state",
            {"persona": claims.persona, "phone": claims.phone},
            5.0,
            pool=self._cal_pool,
        )
        got = _parse(up.body) if up.status == 200 else None
        if isinstance(got, dict) and isinstance(got.get("on"), bool):
            self._art_on = got["on"]
        return self._art_on

    async def dream_art_route(self, req: Request) -> Response:
        """`POST`: the dream stage's picture request, painted by the box (plan U2). The stage
        sends its storybook script and the beats (or one picture) to paint; this sends the api
        only those words, clipped, and the persona and phone it signed. `{op: "warm"}` (from
        growbot-box.js) loads the painter while a dream is being written. The stage reads
        `{error}` on a refusal: 503 busy, no_room, off or cold is "not now", which its breaker does
        not count (apply.py DREAM_ART_PATCHES)."""
        start = time.monotonic()
        headers = [("Cache-Control", "no-store")]
        if req.method != "POST":
            return json_response(405, {"error": "method not allowed"}, headers)
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return json_response(503, {"error": "off"}, headers)
        msg = _parse(req.body)
        if msg is None:
            return json_response(400, {"error": "json"}, headers)
        who = {"persona": claims.persona, "phone": claims.phone}
        if msg.get("op") == "warm":
            up = await self._call(
                self._api_post,
                "/internal/growbot/dream-art",
                {**who, "op": "warm"},
                5.0,
                pool=self._cal_pool,
            )
            code = 202 if up.status == 202 else 503
            return json_response(code, {"warm": code == 202}, headers)
        payload = {**who, "op": "paint", **_art_ask(msg)}
        # The box paints one at a time: a queue past one only spends the stage's wait.
        if self._painting >= 2:
            return json_response(503, {"error": "busy"}, headers)
        self._painting += 1
        try:
            up = await self._call(self._paint, payload, start, pool=self._paint_pool)
        finally:
            self._painting -= 1
        if up.status == 200:
            got = _parse(up.body)
            url = got.get("dataUrl") if got else None
            if isinstance(url, str) and url.startswith("data:image/png;base64,"):
                return json_response(200, got, headers)
            return json_response(500, {"error": "broken"}, headers)
        return json_response(*_art_refusal(up), headers)

    def _paint(self, payload: dict[str, Any], start: float) -> Upstream:
        # The budget is what is left of the stage's wait once this worker takes the call, so a
        # paint queued behind another never asks the api for time the stage won't give it.
        left = DREAM_ART_BUDGET_S - (time.monotonic() - start)
        # Too little left to paint in: the wait was another paint's, which is "not now" (the
        # stage's breaker skips it), never this painter being slow.
        if left < DREAM_ART_PAINT_MIN_S:
            return Upstream(503, b'{"detail":"busy"}', "application/json")
        payload = {**payload, "budget_s": round(left, 2)}
        return self._api_post("/internal/growbot/dream-art", payload, left + 5.0)

    async def dream_pic_route(self, req: Request) -> Response:
        """The newest dream's picture, kept with the persona on the box: `GET` reads it (`{ld,
        png}`, nulls for none), `POST {persona, ld, png}` keeps a newly painted one. 204 for a
        G2 session, which keeps its own on the phone."""
        headers = [("Cache-Control", "no-store")]
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return Response(204, headers=headers)
        who = {"persona": claims.persona, "phone": claims.phone}
        if req.method == "GET":
            path, payload = "/internal/growbot/dreampic/get", who
        elif req.method == "POST":
            msg = _parse(req.body)
            ld, png = (msg.get("ld"), msg.get("png")) if msg else (None, None)
            if (
                isinstance(ld, bool)
                or not isinstance(ld, int)
                or not isinstance(png, str)
                or len(png) > DREAM_PIC_MAX
            ):
                return json_response(400, {"error": "a picture and the dream it is of"}, headers)
            if msg is None or msg.get("persona") != claims.persona:
                return json_response(409, {"error": "other"}, headers)
            path, payload = "/internal/growbot/dreampic", {**who, "ld": ld, "png": png}
        else:
            return json_response(405, {"error": "method not allowed"}, headers)
        up = await self._call(self._api_post, path, payload, pool=self._soul_pool)
        if up.status == 200:
            got = _parse(up.body)
            if got is not None:
                return json_response(200, got, headers)
        if up.status in (400, 404, 409):
            return json_response(up.status, {"error": "refused"}, headers)
        return json_response(503, {"error": "the box is busy"}, headers)

    async def models_route(self) -> Response:
        models = await self._call(self.models)
        rows = [
            {
                "id": m["id"],
                "name": m["id"],
                "vision": m["vision"],
                "callEst": 0,
                "intel": None,
                "reasoning": False,
                "mandatory": False,
                "efforts": [],
            }
            for m in models
        ]
        return json_response(200, {"simple": rows, "all": rows})

    def llm_body(
        self, raw: bytes, stream: bool, models: list[dict[str, Any]]
    ) -> bytes | None:
        try:
            body = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
            return None
        out = {k: body[k] for k in LLM_FIELDS if k in body}
        out["messages"] = [_inline_images_only(m) for m in body["messages"]]
        # Upstream falls back to cloud slugs (its default, the free-lane pin, a ?model= trial);
        # on the box anything not installed is the box's default.
        names = {m["id"] for m in models}
        model = body.get("model")
        out["model"] = (
            model
            if isinstance(model, str) and model in names
            else self.default_model(models)
        )
        out["stream"] = stream
        return json.dumps(out).encode()

    def _who(self, req: Request) -> dict[str, str]:
        """The persona and robot a call was for, from the phone's session, for the log."""
        claims = self._claims(req)
        if claims is None:
            return {}
        who = {"robot": claims.robot} if claims.robot else {}
        if claims.persona:
            who["persona"] = claims.persona
        return who

    def log_call(self, row: dict[str, Any]) -> None:
        """Send one call-log row to the api, off the call's path: the phone already has its
        answer, and a slow or failing api costs the row, never the creature."""
        self._post_later("/internal/growbot/calls", row)

    def _post_later(self, path: str, payload: dict[str, Any]) -> None:
        if not self._log_slots.acquire(blocking=False):
            return

        def send() -> None:
            try:
                self._api_post(path, payload)
            finally:
                self._log_slots.release()

        try:
            self._log_pool.submit(send)
        except RuntimeError:
            self._log_slots.release()

    def diary(self, req: Request) -> Response:
        """The creature's diary snapshot (`flushLog` in next.html), kept on the box so the
        owner can hand a window of it to upstream's developer as the brain log. Its rows go to
        the api off the page's path, like the call log's; the page reads only `ok`. A watch-id
        registration (`op`) is upstream's cloud link and is answered as before, kept nowhere."""
        msg = _parse(req.body) if len(req.body) <= MAX_DIARY_BODY else None
        rows = msg.get("log") if msg else None
        sid = msg.get("sid") if msg else None
        if (
            msg is None
            or "op" in msg
            or not isinstance(rows, list)
            or not isinstance(sid, str)
            or not DIARY_SID_RE.fullmatch(sid)
        ):
            return Response(204)
        claims = self._claims(req)
        holder = (claims.phone or claims.robot) if claims else ""
        now = time.monotonic()
        if len(self._diary_at) > 1024 and holder not in self._diary_at:
            self._diary_at.clear()
        recent = self._diary_at.setdefault(holder, collections.deque(maxlen=DIARY_BURST))
        if len(recent) == DIARY_BURST and now - recent[0] < DIARY_WINDOW_S:
            return json_response(200, {"ok": True})
        recent.append(now)
        who = self._who(req)
        row_list = [r for r in rows[-DIARY_ROWS_MAX:] if isinstance(r, dict)]
        if row_list:
            self._post_later(
                "/internal/growbot/journal",
                {
                    "sid": sid,
                    "persona": who.get("persona"),
                    "robot": who.get("robot", ""),
                    "head": {k: msg[k] for k in DIARY_HEAD if k in msg},
                    "rows": row_list,
                },
            )
        return json_response(200, {"ok": True})

    async def llm(self, req: Request, *, stream: bool) -> Response:
        if _asks_to_hear(req.body):
            # The page's sound-naming ear sends the clip as audio, which the brain cannot take:
            # stripped, it reached the creature's model as a bare "name this sound", which
            # answered "SPEECH: someone is talking" every time (field, 2026-11-13), sent the
            # noise on to speech-to-text, and took the creature's slot and its cached prompt with it.
            # The speech service's sound tagger names it instead, and the brain is never called.
            return await self.name_sound(req.body, stream)
        self.warm_voice(req)
        models = await self._call(self.models)
        body = self.llm_body(req.body, stream, models)
        if body is None:
            return json_response(400, {"error": {"message": "bad chat body"}})
        url = self.config.api_url + "/internal/growbot/llm/v1/chat/completions"
        headers = {"Content-Type": "application/json", **self._auth()}
        who = self._who(req)
        if "persona" in who:
            headers["X-Growbot-Persona"] = who["persona"]
        if "robot" in who:
            headers["X-Growbot-Robot"] = who["robot"]
        # The page reading a turn ahead while the person talks; the lane logs it apart.
        if req.header("x-gb-warm") == "1":
            headers["X-Growbot-Warm"] = "1"
        # His dream: the lane holds its answer to a JSON object (growbot_llm.DREAM_FORMAT).
        if req.header("x-gb-dream") == "1":
            headers["X-Growbot-Page-Dream"] = "1"
        # Someone has just tapped Wake: the lane counts his greeting as a reply to them.
        if req.header("x-gb-woke") == "1":
            headers["X-Growbot-Woke"] = "1"
        return await stream_upstream(
            url, body, headers, sse=stream, executor=self._streams
        )

    async def name_sound(self, raw: bytes, stream: bool) -> Response:
        clip = _heard_clip(raw)
        tags = await self._call(self.tag, clip, pool=self._streams) if clip else None
        # No clip, no tagger or nothing it is sure of: an empty name, which the ear reads as
        # silence rather than a guess.
        return _answer(sound_name(tags) if tags else "", stream)

    def voice(self, clip: bytes) -> Known:
        """Whose voice a WAV clip is: the speech service makes its print, the api names the
        family voice it matches. Unchecked when either can't answer."""
        up = http_call(
            self.config.tts_url + "/voiceprint",
            clip,
            {"Content-Type": "audio/wav"},
            "POST",
            VOICE_TIMEOUT_S,
        )
        vp = _voiceprint(up.body) if up.status == 200 else None
        if vp is None:
            # 422 too: under a second of voice was compared with no one, so it is not a
            # stranger's, only unchecked.
            return Known(checked=False)
        return self._match(vp)

    def _match(self, vp: list[float]) -> Known:
        got = http_call(
            self.config.api_url + "/internal/growbot/voices/match",
            json.dumps({"voiceprint": vp}).encode(),
            {"Content-Type": "application/json", **self._auth()},
            "POST",
            VOICE_TIMEOUT_S,
        )
        if got.status != 200:
            return Known(checked=False)
        try:
            body = json.loads(got.body)
            name, compared = body.get("name"), body.get("known")
        except (ValueError, AttributeError):
            return Known(checked=False)
        # No voice taught yet: nobody was compared, so the speaker is no stranger.
        return Known(
            checked=compared is True, name=name if isinstance(name, str) and name else None
        )

    def voices(self, clip: bytes) -> Voices | Known:
        """Who spoke when in a long clip (the speech service's `/voiceturns`), each voice
        matched like one clip's. A speech service from before it, or a clip it can't split,
        is read as one voice."""
        up = http_call(
            self.config.tts_url + "/voiceturns",
            clip,
            {"Content-Type": "audio/wav"},
            "POST",
            VOICE_TIMEOUT_S,
        )
        parsed = _voice_turns(up.body) if up.status == 200 else None
        if parsed is None:
            # A speech service from before /voiceturns, or one whose split broke on this clip:
            # the whole clip's one print still names the main speaker. Not after a timeout, a
            # missing model or too little voice, which `/voiceprint` would answer the same, a
            # second wait on a box already behind.
            broke = up.status == 503 and up.body.startswith(b"voice turns failed")
            return self.voice(clip) if up.status in (200, 404) or broke else Known(checked=False)
        prints, kinds, turns = parsed
        if len(prints) == 1:
            return self._match(prints[0])
        # The matches at once, so a slow api costs one timeout, not one per voice.
        with ThreadPoolExecutor(max_workers=len(prints)) as pool:
            known = list(pool.map(self._match, prints))
        return same_names_once(Voices(known=tuple(known), kinds=tuple(kinds), turns=tuple(turns)))

    def voice_heard(self, name: str) -> None:
        http_call(
            self.config.api_url + "/internal/growbot/voices/heard",
            json.dumps({"name": name}).encode(),
            {"Content-Type": "application/json", **self._auth()},
            "POST",
            VOICE_TIMEOUT_S,
        )

    def tag(self, clip: bytes) -> list[tuple[str, float]] | None:
        """The speech service's sound tags for a WAV clip, best first, or None."""
        up = http_call(
            self.config.tts_url + "/tag",
            clip,
            {"Content-Type": "audio/wav"},
            "POST",
            TAG_TIMEOUT_S,
        )
        return _tags(up.body) if up.status == 200 else None

    async def stt(self, req: Request) -> Response:
        parts = parse_multipart(req.body, req.header("content-type"))
        audio = next((p for p in parts if p.name == "file" and p.data), None)
        if audio is None:
            return json_response(400, {"error": "no audio"})
        # Parakeet is English only and the box's only engine. The page names a language on
        # every phone set to one; it is kept for the call log, where a non-English phone's
        # clips explain themselves.
        language = next(
            (
                v
                for p in parts
                if p.name == "language"
                and LANG_RE.fullmatch(v := p.data.decode("utf-8", "replace").strip())
            ),
            "",
        )
        body, ctype = build_multipart(
            {"model": "parakeet", "response_format": "verbose_json"}, audio
        )
        started = time.monotonic()
        # Tagged alongside the words (owner, 2026-11-13: "if I whistle or a dog is barking or a
        # piano is playing"): a sound behind the words rides the transcript as `gb_sounds`.
        # The tag takes tens of ms, so the turn waits on nothing new.
        tagging = (
            asyncio.ensure_future(self._call(self.tag, audio.data, pool=self._streams))
            if audio.data[:4] == b"RIFF"
            else None
        )
        # Who is talking (docs/plans/VOICE_ID_PLAN.md): the voiceprint and its match take tens
        # of ms beside Parakeet's hundreds, so this too costs the turn nothing new.
        # A long clip may hold more than one voice, so it is split where the voice changes.
        # Past TURNS_MAX_S only the start would be split, and later words put in the wrong
        # mouth, so a longer clip is the one print of its main speaker, as before.
        long_clip = TURNS_FROM_S <= (wav_seconds(audio.data) or 0.0) <= TURNS_MAX_S
        knowing = (
            asyncio.ensure_future(
                self._call(self.voices if long_clip else self.voice, audio.data, pool=self._streams)
            )
            if audio.data[:4] == b"RIFF"
            else None
        )
        up = await self._call(
            http_call,
            self.config.tts_url + "/v1/audio/transcriptions",
            body,
            {"Content-Type": ctype},
            "POST",
            STT_TIMEOUT_S,
            pool=self._streams,
        )
        if up.status != 200:
            # No words to ride, so a slow tagger must not hold the failure back.
            for side in (tagging, knowing):
                if side is not None:
                    side.cancel()
            tagging = knowing = None
        tags = await tagging if tagging is not None else None
        known: Known | None = None
        several: Voices | None = None
        if knowing is not None:
            # Parakeet is the turn's clock: a voice still unknown a moment after the words are
            # back rides the turn as the tagger's guess, never holding it up.
            try:
                got = await asyncio.wait_for(knowing, VOICE_GRACE_S)
            except TimeoutError:
                got = None
            if isinstance(got, Voices):
                several = got
            else:
                known = got
        took = round((time.monotonic() - started) * 1000)
        clip = wav_seconds(audio.data)
        row: dict[str, Any] = {
            "kind": "stt",
            "total_ms": took,
            "model": "parakeet",
            "detail": {"audio_bytes": len(audio.data), "language": language},
            "timings": {"upstream_ms": took}
            | ({"audio_s": round(clip, 2)} if clip is not None else {}),
            **self._who(req),
        }
        if up.status != 200:
            self.log_call({**row, "ok": False, "error": _stt_failure(up)})
            # Not 429: upstream reads that as a spent daily allowance and stops listening.
            return json_response(503, {"error": _stt_failure(up)})
        heard = normalise_transcript(up.body)
        sounds = also_heard(tags) if tags and str(heard.get("text", "")).strip() else ""
        if sounds:
            heard["gb_sounds"] = sounds
            row["detail"]["sounds"] = sounds
        said = str(heard.get("text", "")).strip()
        who = ""
        runs = word_runs(several, transcript_words(up.body)) if several is not None else []
        if said and several is not None:
            who = turns_words(several, runs)
            if not who:
                # The words all fell in one voice's stretches: say that voice alone, with the
                # guess the speech service made from that voice's own stretches.
                known = several.known[runs[0][0]]
                kind = several.kinds[runs[0][0]]
                label = next((tag for tag, w in TAG_SPEAKERS if w == kind), "")
                tags = [(label, 1.0)] if label else [t for t in tags or [] if t[0] == "Speech"]
                several = None
        if said and not who:
            who = voice_words(known, tags or [])
        if who:
            heard["gb_voice"] = who
            row["detail"]["voice"] = who
        named = (
            [several.known[voice].name for voice in dict.fromkeys(v for v, _ in runs)]
            if several is not None
            else [known.name if known is not None else None]
        )
        for name in [n for n in named if n] if said else []:
            # Last heard only for words, not for the cough the match also printed.
            asyncio.ensure_future(self._call(self.voice_heard, name, pool=self._streams))
        self.log_call({**row, "ok": True, "text": str(heard.get("text", ""))[:8000]})
        return json_response(200, heard)

    async def tts(self, req: Request) -> Response:
        try:
            body = json.loads(req.body)
        except ValueError:
            body = None
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return json_response(400, {"error": "no text"})
        text = body["text"].strip()[:2000]
        if not text:
            return json_response(400, {"error": "no text"})
        lexicon = await self._call(self.lexicon, pool=self._streams)
        spoken_text = apply_pronunciation(text, lexicon)
        follows = bool(body.get("cont"))
        params = {
            "text": spoken_text,
            "lead": str(VOICE_PAUSE_MS if follows else VOICE_LEAD_MS),
        }
        voice = body.get("voice")
        voice = voice if isinstance(voice, str) else ""
        claims = self._claims(req)
        if claims is not None and claims.persona:
            self._keep_voice(claims.persona, voice)
            if CLONE_VOICE_RE.fullmatch(voice) and not self._clone_ok(claims.persona):
                voice = ""
        fx = self._persona_fx.get(claims.persona, {}) if claims is not None else {}
        for key, lo, hi in (("speed", 0.5, 2.0), ("pitch", -12.0, 12.0)):
            value = body.get(key)
            own = fx.get(key)
            if _finite(own):
                # Read-aloud's speed scales the page's own (its mood); its pitch is the voice's.
                value = value * own if key == "speed" and _finite(value) else own
            if _finite(value):
                params[key] = f"{max(lo, min(hi, float(value))):.3f}"
        for key in ("chorus", "robot"):
            if fx.get(key) is True:
                params[key] = "1"
        # A reply's first line, asked for streamed by a page that can play it as it comes
        # (growbot-box.js `__gbStreamLine`): only a Qwen3 voice renders that way.
        if body.get("stream") == 1 and qwen_engine(voice) is not None:
            return await self._stream_line(req, claims, voice, params, text)
        started = time.monotonic()
        up, model, sent = await self._call(
            self._speak, claims, voice, params, pool=self._streams
        )
        took = round((time.monotonic() - started) * 1000)
        ok = up.status == 200 and bool(up.body)
        spoken = wav_seconds(up.body) if ok else None
        timing = dict(kv.split("=", 1) for kv in up.timing.split() if "=" in kv)
        self.log_call(
            {
                "kind": "tts",
                "ok": ok,
                "total_ms": took,
                "model": model,
                "error": "" if ok else f"tts HTTP {up.status} {up.why}".strip(),
                "text": text,
                # Only whether a respelling applied, never the respelled words: the brain
                # log's name scrub would miss a name written as it sounds.
                "detail": {
                    "voice": sent,
                    "audio_bytes": len(up.body),
                    "respelled": spoken_text != text,
                }
                # The engine that spoke, and the voice it stood in for when Qwen3 could not.
                | {k: timing[k][:60] for k in ("engine", "fallback") if k in timing},
                "timings": {"upstream_ms": took}
                | ({"audio_s": round(spoken, 2)} if spoken is not None else {}),
                **self._who(req),
            }
        )
        if not ok:
            # Never 401/402: upstream latches the voice dead for the session on those.
            return json_response(503, {"error": "tts unavailable"})
        return Response(200, up.body, "audio/wav", [("Cache-Control", "no-store")])

    async def _stream_line(
        self,
        req: Request,
        claims: Claims | None,
        voice: str,
        params: dict[str, str],
        text: str,
    ) -> Response:
        """One line relayed as tts-stt renders it. A refused render is a 503, and so is a 200
        that is not audio once the page reads its header: either way the page asks again the
        whole-clip way, which has its own fallbacks. A stream cut after its first sound is the
        line ending early, as a dropped clip would."""
        engine = qwen_engine(voice)
        clone = CLONE_VOICE_RE.fullmatch(voice) is not None
        if clone and (claims is None or not claims.persona):
            return json_response(503, {"error": "tts unavailable"})
        if clone and claims is not None:
            url = self.config.api_url + "/internal/growbot/tts/clone"
            payload = {
                "persona": claims.persona,
                "phone": claims.phone,
                "voice": voice,
                "text": params["text"],
                "lead": int(params["lead"]),
                "stream": True,
            }
            data: bytes | None = json.dumps(payload).encode()
            headers = {"Content-Type": "application/json", **self._auth()}
        else:
            sent = {**params, "voice": voice, "stream": "1"}
            url = self.config.tts_url + "/tts?" + urllib.parse.urlencode(sent)
            data, headers = None, {}
        started = time.monotonic()
        status, timing, audio = await relay_audio(
            url, data, headers, executor=self._streams, read_timeout=VOICE_STREAM_TIMEOUT_S
        )
        head = round((time.monotonic() - started) * 1000)
        # As the whole-clip path does: a render tts-stt gave to its fallback voice leaves the
        # Qwen3 model cold, so the next reply still warms it.
        fell = dict(kv.split("=", 1) for kv in timing.split() if "=" in kv).get("fallback", "")
        if audio is not None and engine is not None and not fell:
            self._voice_used[engine] = time.monotonic()
        self.log_call(
            {
                "kind": "tts",
                "ok": audio is not None,
                "total_ms": head,
                "model": "qwen3-clone" if clone else "qwen3",
                "error": "" if audio is not None else f"tts HTTP {status} (streamed)",
                "text": text,
                "detail": {"voice": voice, "streamed": True}
                | ({"fallback": fell[:60]} if fell else {}),
                # The whole line's time isn't known when the phone starts hearing it: this
                # row's time is to the render's answer, which tts-stt sends with its first frame.
                "timings": {"upstream_ms": head, "head_ms": head},
                **self._who(req),
            }
        )
        if audio is None:
            return json_response(503, {"error": "tts unavailable"})
        return Response(200, ctype="audio/wav", stream=audio)

    def _clone_ok(self, persona: str) -> bool:
        """Whether this persona has a line left this minute in the owner's own voice."""
        now = time.monotonic()
        lines = self._clone_lines.setdefault(persona, collections.deque())
        while lines and now - lines[0] > 60.0:
            lines.popleft()
        if len(lines) >= CLONE_LINES_PER_MIN:
            _warn_once("clone:rate", "a persona passed its lines a minute in a cloned voice")
            return False
        lines.append(now)
        return True

    def _speak(
        self,
        claims: Claims | None,
        voice: str,
        params: dict[str, str],
        timeout: float = 60.0,
    ) -> tuple[Upstream, str, str]:
        """One line in `voice`: the answer, the engine family it went to (the log's model) and
        the voice it was sent in. Kokoro's and Qwen3's own speakers go to tts-stt's `/tts`,
        which itself falls back to Kokoro's default voice when Qwen3 can't speak. The owner's
        own voice goes to the api, which holds its recording and speaks only the persona's own
        voice; a refusal or a failure there is the box's default voice, so the creature still
        speaks (three failed lines in a row and upstream's page gives up on the voice)."""
        engine = qwen_engine(voice)
        if CLONE_VOICE_RE.fullmatch(voice) and claims is not None and claims.persona:
            up = self._api_post(
                "/internal/growbot/tts/clone",
                {
                    "persona": claims.persona,
                    "phone": claims.phone,
                    "voice": voice,
                    "text": params["text"],
                    "lead": int(params["lead"]),
                },
                # Past the api's own 30 s render budget it has already answered 503.
                timeout=min(timeout, 35.0),
            )
            if up.status == 200 and up.body:
                self._spoke(engine, up)
                return up, "qwen3-clone", voice
            _warn_once(f"clone:{up.status}", f"a cloned voice failed ({up.status} {up.why})")
            voice, timeout = "", min(timeout, VOICE_SHORT_TIMEOUT_S)
        sent = dict(params)
        # Anything else (upstream's fish voice ids, a clone with no persona) is the default.
        if KOKORO_VOICE_RE.fullmatch(voice) or QWEN_VOICE_RE.fullmatch(voice):
            sent["voice"] = voice
        url = self.config.tts_url + "/tts?" + urllib.parse.urlencode(sent)
        model = "qwen3" if "voice" in sent and engine is not None else "kokoro"
        up = http_call(url, None, None, "GET", timeout)
        if model == "qwen3":
            self._spoke(engine, up)
        return up, model, sent.get("voice", "")

    def _spoke(self, engine: str | None, up: Upstream) -> None:
        """Mark `engine` loaded when it, not Kokoro standing in, spoke the line. Written from a
        stream worker and read on the loop: a single dict store, so the worst is a stale time."""
        if engine is None or up.status != 200 or "fallback=" in up.timing:
            return
        if "engine=qwen3" in up.timing or not up.timing:
            self._voice_used[engine] = time.monotonic()

    def _keep_voice(self, persona: str, voice: Any) -> None:
        if isinstance(voice, str):
            self._persona_voice[persona] = voice if qwen_engine(voice) is not None else ""

    def warm_voice(self, req: Request) -> None:
        """At a turn's start (its brain asked: not while speech-to-text shares tts-stt), load
        the persona's Qwen3 model if it has been quiet a while, so the reply's first line isn't
        the one that waits for it. Off the turn's path: nothing
        waits on it, and its word is never heard."""
        claims = self._claims(req)
        if claims is None or not claims.persona:
            return
        voice = self._persona_voice.get(claims.persona, "")
        engine = qwen_engine(voice)
        if engine is None:
            return
        now = time.monotonic()
        if now - self._voice_used.get(engine, -math.inf) < VOICE_WARM_IDLE_S:
            return
        self._voice_used[engine] = now
        params = {"text": VOICE_WARM_TEXT, "lead": "0"}
        task = asyncio.ensure_future(
            self._call(
                self._speak, claims, voice, params, VOICE_SHORT_TIMEOUT_S, pool=self._streams
            )
        )
        self._warming.add(task)
        task.add_done_callback(self._warming.discard)

    # -- the relay ----------------------------------------------------------------

    def _channel(self, name: str) -> Channel:
        chan = self.channels.get(name)
        if chan is None:
            chan = self.channels[name] = Channel(name)
        return chan

    def _drop_empty(self, chan: Channel) -> None:
        if (
            chan.body is None
            and not chan.peers
            and self.channels.get(chan.name) is chan
        ):
            del self.channels[chan.name]

    async def relay(
        self, req: Request, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> Response | None:
        """Upgrade `/d/<code>` or `/d/<code>-agent`. Returns a Response to refuse, None once the
        socket has run its course."""
        seg = urllib.parse.unquote(req.path[len("/d/") :])
        agent = seg.endswith("-agent")
        code = seg[: -len("-agent")] if agent else seg
        if not CODE_RE.fullmatch(code):
            return Response(404, b"not found")
        claims = self._claims(req)
        authed = claims is not None
        if agent and not authed:
            return Response(401, UNAUTHORISED_PAGE, "text/html; charset=utf-8")
        if authed and req.header("origin") != f"https://{req.header('host')}":
            return Response(403, b"cross-origin")
        # Pairing is JBrain's: a G2 phone joins only the robot its ticket named (a persona's
        # phone is asked about below, once the request is a well-formed upgrade).
        if claims is not None and not claims.persona and claims.robot != code:
            return Response(403, b"pair from JBrain")
        # The chip's MicroPython client sends no Origin and every browser does, so a cookieless
        # socket with one is a web page squatting the robots' budget or burning their tries.
        if not authed and req.header("origin"):
            return Response(403, b"cross-origin")
        # A robot dials in on the LAN, never through the tunnel: from the internet only a
        # signed-in phone may open a socket, or anyone could hold the robots' unauthenticated
        # budget or guess at their keys. Caddy's away site shuts a cookieless /d/, but any
        # cookie named gb_session gets past that, so this is the gate.
        # Caddy's away site stamps every request (and :8444 strips it), so this needs no DNS
        # and has no stale window. Believed from anyone: a forged one only refuses its sender.
        if not authed and req.header("x-growbot-away"):
            return Response(403, b"robots dial in at home")
        if req.method != "GET" or "websocket" not in req.tokens("upgrade"):
            return Response(426, b"websocket only", headers=[("Upgrade", "websocket")])
        if "upgrade" not in req.tokens("connection"):
            return Response(400, b"bad upgrade")
        if req.header("sec-websocket-version") != "13":
            return Response(
                426, b"websocket 13", headers=[("Sec-WebSocket-Version", "13")]
            )
        key = req.header("sec-websocket-key")
        try:
            if len(base64.b64decode(key, validate=True)) != 16:
                raise ValueError
        except ValueError:
            return Response(400, b"bad websocket key")
        if self.sockets >= MAX_SOCKETS or (
            not authed and self.unauth_sockets >= MAX_UNAUTH_SOCKETS
        ):
            return Response(503, b"busy")
        # The slots are taken here, at the check, so a burst of upgrades cannot all pass it
        # before any of them is counted; every way out gives them back.
        slot = _Slot(self, unauth=not authed)
        ws: WebSocket | None = None
        keepalive: asyncio.Task[None] | None = None
        watch: asyncio.Task[None] | None = None
        name = seg if agent else code
        try:
            client = await self.client_ip(req)
            if not authed and self.hello_backoff.blocked(client):
                return Response(
                    429, b"too many tries", headers=[("Retry-After", "300")]
                )
            if claims is not None:
                # The body has one rider (plan §2c): only the phone of the persona that wears it
                # may drive it, and a G2 phone only while no persona does. Refusals are counted,
                # so a session trying codes cannot keep the api busy answering.
                # Per session, not per address: a refused G2 phone retrying must not lock out
                # the rider's phone behind the same NAT.
                tries = f"{client}:{cookie_value(req.headers, SESSION_COOKIE)}"
                if self.rider_backoff.blocked(tries):
                    return Response(
                        429, b"too many tries", headers=[("Retry-After", "300")]
                    )
                may = await self._call(self.may_drive, claims, code, pool=self._rider_pool)
                if may is None:
                    return Response(503, b"busy")
                if not may:
                    self.rider_backoff.fail(tries)
                    return Response(403, b"not wearing this robot")
            head = "HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
            head += "Connection: Upgrade\r\n"
            head += f"Sec-WebSocket-Accept: {ws_accept(key)}\r\n"
            head += "".join(f"{k}: {v}\r\n" for k, v in self._base_headers()) + "\r\n"
            writer.write(head.encode())
            await writer.drain()
            ws = WebSocket(reader, writer)
            keepalive = asyncio.create_task(self._keepalive(ws))
            if claims is not None:
                # Both a phone's socket and its agent side channel drive the body, so both
                # leave it when this phone stops riding.
                watch = asyncio.create_task(self._rider_watch(ws, claims, code))
            # A channel is only made once its socket is admitted (a phone, an authed
            # side-channel socket, a verified robot), and every way out drops it again if it
            # is left empty.
            if agent:
                await self._agent_socket(ws, name)
            elif claims is not None:
                await self._phone(ws, self._channel(name))
            else:
                await self._chip(ws, code, client, slot)
        except WsClosed:
            pass
        finally:
            if keepalive is not None:
                keepalive.cancel()
            if watch is not None:
                watch.cancel()
            slot.release()
            if ws is not None and not ws.closed:
                ws.close(1000)
            chan = self.channels.get(name)
            if chan is not None:
                self._drop_empty(chan)
        return None

    async def _keepalive(self, ws: WebSocket) -> None:
        while not ws.closed:
            await asyncio.sleep(WS_PING_EVERY_S)
            if time.monotonic() - ws.last_rx > WS_DEAD_AFTER_S:
                ws.abort()
                return
            ws.ping()

    async def _first(self, ws: WebSocket) -> dict[str, Any] | None:
        try:
            kind, data = await asyncio.wait_for(ws.recv(), FIRST_FRAME_TIMEOUT_S)
        except TimeoutError:
            ws.close(1008, "say hello")
            return None
        return _parse(data) if kind == 0x1 else None

    async def _phone(self, ws: WebSocket, chan: Channel) -> None:
        if len(chan.peers) >= MAX_PEERS_PER_CHANNEL:
            ws.close(1013, "too many phones")
            return
        chan.peers.add(ws)
        ws.send_json(chan.status())
        try:
            while True:
                kind, data = await ws.recv()
                if kind == 0x1 and chan.body is not None:
                    chan.body.send_text(data.decode())
        finally:
            chan.peers.discard(ws)
            self._drop_empty(chan)

    async def _rider_watch(self, ws: WebSocket, claims: Claims, code: str) -> None:
        """A hand-over or a Who-wears pick moves the body to another phone while this one is
        still on it: the phone that no longer rides is closed. A lookup that fails keeps it
        on (an api blip must not stop a walking robot); only a definite no closes it."""
        while not ws.closed:
            await asyncio.sleep(RIDER_RECHECK_S)
            try:
                may = await self._call(self.may_drive, claims, code, pool=self._rider_pool)
            except Exception:  # noqa: BLE001 — the watch must outlive any one failed lookup
                continue
            if may is False:
                ws.close(1008, "not wearing this robot")
                return

    def rider(self, code: str) -> tuple[str, str] | None:
        """Who wears robot `code`, from the api: (persona, phone), both "" for nobody. None
        when the api cannot say."""
        up = http_call(
            self.config.api_url + "/internal/growbot/body/" + urllib.parse.quote(code),
            headers=self._auth(),
            timeout=5.0,
        )
        if up.status != 200:
            return None
        try:
            got = json.loads(up.body)
            persona, phone = got.get("persona") or "", got.get("phone") or ""
        except (ValueError, AttributeError):
            return None
        if not (isinstance(persona, str) and isinstance(phone, str)):
            return None
        return persona, phone

    def may_drive(self, claims: Claims, code: str) -> bool | None:
        """May this session's phone drive robot `code` now? None when the api cannot say."""
        rider = self.rider(code)
        if rider is None:
            return None
        persona, phone = rider
        if claims.persona:
            return persona == claims.persona and phone == claims.phone
        return claims.robot == code and not persona

    async def _chip(self, ws: WebSocket, code: str, client: str, slot: _Slot) -> None:
        try:
            hello = await self._first(ws)
            key = hello.get("key") if hello else None
            if (
                not hello
                or hello.get("t") != "hello"
                or hello.get("id") != code
                or not isinstance(key, str)
                or not 0 < len(key) <= 256
            ):
                self.hello_backoff.fail(client)
                ws.close(1008, "hello with a key")
                return
            up = await self._call(
                self._api_post,
                "/internal/growbot/robot/verify",
                {"code": code, "key": key},
                pool=self._gate,
            )
            if not self._ok(up):
                self.hello_backoff.fail(client)
                ws.close(1008, "unknown robot")
                return
        finally:
            # A verified robot leaves the anonymous budget; it is bounded by MAX_SOCKETS.
            slot.release_unauth()
        caps = hello.get("caps")
        hb = isinstance(caps, list) and "hb" in caps
        chan = self._channel(code)
        await self._attach_body(ws, chan, hb, chip=True, hello=_without_key(hello))

    async def _attach_body(
        self,
        ws: WebSocket,
        chan: Channel,
        hb: bool,
        *,
        chip: bool,
        hello: dict[str, Any] | None = None,
    ) -> None:
        old = chan.body
        chan.body, chan.body_hb = ws, hb
        # A new page reports its own gestures; a replaced one's must not linger.
        chan.gestures = ()
        chan.body_since = time.time()
        if old is not None:
            old.close(1000, "replaced")
        chan.to_peers(json.dumps(chan.status(), separators=(",", ":")))
        if hello is not None:
            chan.to_peers(json.dumps(hello, separators=(",", ":")))
        alive = asyncio.create_task(self._alive(ws, chan)) if hb and chip else None
        try:
            while True:
                kind, data = await ws.recv()
                if kind != 0x1:
                    continue
                # A creature's frames are parsed only while a move awaits its answer, or for
                # its gesture list, whose kind leads the frame.
                ours = chip or bool(chan.acks) or b'"box_info"' in data[:24]
                msg = _parse(data) if ours else None
                if not chip:
                    if msg is not None and msg.get("t") == "box_info":
                        chan.gestures = _gesture_names(msg.get("gestures"))
                        continue
                    if msg is not None and msg.get("t") == "box_ack":
                        waiter = chan.acks.pop(str(msg.get("rid")), None)
                        if waiter is not None and not waiter.done():
                            waiter.set_result(msg)
                        continue
                    msg = None
                if msg is not None and msg.get("t") == "hb":
                    ws.send_text('{"t":"hb_ack"}')
                elif msg is not None and msg.get("t") == "hello":
                    chan.to_peers(json.dumps(_without_key(msg), separators=(",", ":")))
                else:
                    chan.to_peers(data.decode())
        finally:
            if alive is not None:
                alive.cancel()
            if chan.body is ws:
                chan.body = None
                chan.body_hb = False
                chan.gestures = ()
                chan.to_peers(json.dumps(chan.status(), separators=(",", ":")))
            self._drop_empty(chan)

    async def _alive(self, ws: WebSocket, chan: Channel) -> None:
        while chan.body is ws and not ws.closed:
            await asyncio.sleep(ALIVE_EVERY_S)
            if chan.body is ws:
                quiet = int((time.monotonic() - ws.last_data) * 1000)
                chan.to_peers(
                    json.dumps({"t": "alive", "quiet_ms": quiet}, separators=(",", ":"))
                )

    async def _agent_socket(self, ws: WebSocket, name: str) -> None:
        """The side channel: the creature page says `hello` and is its body; agents attach as
        peers. Both are behind the session cookie; frames are bridged both ways."""
        first = await self._first(ws)
        if first is None:
            ws.close(1008, "say hello or attach")
            return
        chan = self._channel(name)
        if first.get("t") == "hello":
            await self._attach_body(ws, chan, False, chip=False)
            return
        if len(chan.peers) >= MAX_PEERS_PER_CHANNEL:
            ws.close(1013, "too many agents")
            return
        chan.peers.add(ws)
        ws.send_json(chan.status())
        if chan.body is not None:
            chan.body.send_json(first)
        try:
            while True:
                kind, data = await ws.recv()
                if kind == 0x1 and chan.body is not None:
                    chan.body.send_text(data.decode())
        finally:
            chan.peers.discard(ws)
            self._drop_empty(chan)

    # -- connections ------------------------------------------------------------

    async def write(
        self,
        writer: asyncio.StreamWriter,
        req: Request | None,
        resp: Response,
        keep: bool,
    ) -> bool:
        head_only = req is not None and req.method == "HEAD"
        chunked = resp.stream is not None and resp.length is None
        if chunked and (req is None or req.version == "HTTP/1.0"):
            keep = False
        headers = [*self._base_headers(req), *resp.headers]
        if not any(k.lower() == "cache-control" for k, _ in headers):
            headers.append(("Cache-Control", "no-store"))
        if resp.status not in (204, 304):
            headers.append(("Content-Type", resp.ctype))
            if chunked and keep:
                headers.append(("Transfer-Encoding", "chunked"))
            elif not chunked:
                size = resp.length if resp.length is not None else len(resp.body)
                headers.append(("Content-Length", str(size)))
        if not keep:
            headers.append(("Connection", "close"))
        reason = STATUS_TEXT.get(resp.status, "Unknown")
        lines = [f"HTTP/1.1 {resp.status} {reason}"] + [f"{k}: {v}" for k, v in headers]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1"))
        if resp.status in (204, 304) or head_only:
            if resp.stream is not None:
                await resp.stream.aclose()
            await writer.drain()
            return keep
        if resp.stream is None:
            writer.write(resp.body)
            await writer.drain()
            return keep
        try:
            async for chunk in resp.stream:
                if not chunk:
                    continue
                writer.write(
                    b"%x\r\n%s\r\n" % (len(chunk), chunk) if chunked and keep else chunk
                )
                await writer.drain()
            if chunked and keep:
                writer.write(b"0\r\n\r\n")
                await writer.drain()
        finally:
            await resp.stream.aclose()
        return keep

    async def connection(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        try:
            if self.connections > MAX_CONNECTIONS:
                await self.write(writer, None, Response(503, b"busy"), False)
                return
            peername = writer.get_extra_info("peername")
            peer = str(peername[0]) if isinstance(peername, tuple) else ""
            while True:
                try:
                    req = await asyncio.wait_for(read_head(reader), IDLE_TIMEOUT_S)
                    req.peer = peer
                    keep = req.version == "HTTP/1.1" and "close" not in req.tokens(
                        "connection"
                    )
                    if req.path.startswith("/d/"):
                        refused = await self.relay(req, reader, writer)
                        if refused is not None:
                            await self.write(writer, req, refused, False)
                        return
                    # Without a session only /open, /start and the installed app's files,
                    # none with a body, and the api's bearer-checked /internal routes are
                    # answered; nothing else costs this process an upload.
                    internal = req.path.startswith("/internal/")
                    if internal and not self._internal_ok(req):
                        refused = json_response(401, {"error": "unauthorized"})
                        await self.write(writer, req, refused, False)
                        return
                    if (
                        not internal
                        and not self._authed(req)
                        and (req.path not in SESSIONLESS or body_framing(req) != 0)
                    ):
                        page = Response(
                            401, UNAUTHORISED_PAGE, "text/html; charset=utf-8"
                        )
                        await self.write(writer, req, page, False)
                        return
                    await asyncio.wait_for(
                        read_body(req, reader, writer), BODY_TIMEOUT_S
                    )
                except HttpError as exc:
                    await self.write(
                        writer, None, Response(exc.status, b"bad request"), False
                    )
                    return
                except (
                    TimeoutError,
                    asyncio.IncompleteReadError,
                    asyncio.LimitOverrunError,
                ):
                    return
                try:
                    resp = await self.handle(req)
                except Exception as exc:  # noqa: BLE001 — one broken request, never the server
                    print(
                        f"growbot: {req.method} {req.path} failed: {exc!r}",
                        file=sys.stderr,
                    )
                    resp = Response(500, b"internal error")
                if not await self.write(writer, req, resp, keep):
                    return
        except (ConnectionError, OSError):
            return
        finally:
            self.connections -= 1
            with contextlib.suppress(OSError, RuntimeError):
                writer.close()

    async def start(self, host: str = "0.0.0.0", port: int = 8810) -> asyncio.Server:
        return await asyncio.start_server(self.connection, host, port, limit=MAX_HEAD)


async def _file_chunks(
    path: Path, size: int = 256 * 1024
) -> AsyncGenerator[bytes, None]:
    handle = await asyncio.to_thread(path.open, "rb")
    try:
        while chunk := await asyncio.to_thread(handle.read, size):
            yield chunk
    finally:
        handle.close()


async def relay_audio(
    url: str,
    body: bytes | None,
    headers: dict[str, str],
    *,
    executor: Executor,
    read_timeout: float,
) -> tuple[int, str, AsyncGenerator[bytes, None] | None]:
    """GET (or POST `body`) a render and hand back its status and, for a 200, the audio as it
    arrives: a Qwen3 voice's frames reach the phone while tts-stt is still writing the rest. The
    blocking read runs on a pool thread that stops when the phone goes away. The render's
    X-TTS-Timing line comes back too, as the head says which engine spoke."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    stop = threading.Event()
    room = threading.Semaphore(RELAY_CHUNKS_AHEAD)

    def put(item: tuple[str, Any]) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            stop.set()

    def work() -> None:
        req = urllib.request.Request(
            url, data=body, headers=headers, method="POST" if body is not None else "GET"
        )
        try:
            resp = _OPENER.open(req, timeout=read_timeout)
        except urllib.error.HTTPError as exc:
            put(("head", (exc.code, "")))
            return
        except (OSError, ValueError):
            put(("head", (503, "")))
            return
        with resp:
            put(("head", (resp.status, resp.headers.get("X-TTS-Timing", ""))))
            try:
                while not stop.is_set():
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    # A phone reading slowly holds the render back here rather than in
                    # memory; one gone stops it at once, and a response never read at all
                    # gives the thread back after the read timeout.
                    if not room.acquire(timeout=read_timeout) or stop.is_set():
                        break
                    put(("data", chunk))
            except (OSError, ValueError):
                pass
        put(("end", None))

    executor.submit(work)
    try:
        _, (status, timing) = await queue.get()
    except BaseException:
        # The phone went away before the head came: the thread stops at its first read.
        stop.set()
        raise
    if status != 200:
        return status, timing, None

    async def chunks() -> AsyncGenerator[bytes, None]:
        try:
            while True:
                kind, value = await queue.get()
                if kind == "end":
                    return
                room.release()
                yield value
        finally:
            stop.set()
            room.release(RELAY_CHUNKS_AHEAD)  # a thread waiting for room wakes and stops

    return status, timing, chunks()


async def stream_upstream(
    url: str,
    body: bytes,
    headers: dict[str, str],
    *,
    sse: bool,
    executor: Executor | None = None,
) -> Response:
    """POST to the api and answer with what it says. With `sse`, a 200 event stream is relayed
    as it arrives (the creature speaks each sentence the moment it lands); anything else is
    buffered and returned whole. The blocking read runs on a thread that stops when the phone
    goes away."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    stop = threading.Event()

    def put(item: tuple[str, Any]) -> None:
        try:
            loop.call_soon_threadsafe(queue.put_nowait, item)
        except RuntimeError:
            stop.set()

    def work() -> None:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            resp = _OPENER.open(req, timeout=UPSTREAM_TIMEOUT_S)
        except urllib.error.HTTPError as exc:
            try:
                data = exc.read()
            except OSError:
                data = b""
            put(
                (
                    "head",
                    (
                        exc.code,
                        exc.headers.get("Content-Type", "") if exc.headers else "",
                    ),
                )
            )
            put(("data", data))
            put(("end", None))
            return
        except (OSError, ValueError):
            put(("head", (503, "")))
            put(("end", None))
            return
        with resp:
            put(("head", (resp.status, resp.headers.get("Content-Type", ""))))
            try:
                while not stop.is_set():
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    put(("data", chunk))
            except (OSError, ValueError):
                pass
        put(("end", None))

    if executor is None:
        threading.Thread(target=work, daemon=True).start()
    else:
        executor.submit(work)
    _, (status, ctype) = await queue.get()
    streaming = sse and status == 200 and ctype.startswith("text/event-stream")

    async def chunks() -> AsyncGenerator[bytes, None]:
        try:
            while True:
                kind, value = await queue.get()
                if kind == "end":
                    return
                yield value
        finally:
            stop.set()

    if streaming:
        return Response(
            200,
            ctype="text/event-stream",
            headers=[("Cache-Control", "no-cache"), ("X-Accel-Buffering", "no")],
            stream=chunks(),
        )
    data = b"".join([chunk async for chunk in chunks()])
    if status in (401, 403):
        _warn_once("llm401", "the api refused the growbot token for the model lane")
        return json_response(
            502, {"error": {"message": "the box refused the brain call"}}
        )
    if status == 503 and not data:
        return json_response(
            503, {"error": {"message": "the box's brain is unreachable"}}
        )
    return Response(status, data, ctype or "application/json")


def _stt_failure(up: Upstream, limit_s: float = STT_TIMEOUT_S) -> str:
    """What the creature says when the box's speech model failed it."""
    if up.why == "timeout":
        return f"the box's speech model took over {limit_s:.0f} s"
    if up.why == "down":
        return "the box's speech service isn't running"
    if up.why == "broken":
        return "the box's speech model sent a broken answer"
    return f"the box's speech model failed (HTTP {up.status})"


AUDIO_PARTS = frozenset({"input_audio", "audio_url"})
# The page caps a clip at about 12 s of 16 kHz WAV (~384 KB, ~512 KB as base64).
MAX_HEARD_B64 = 4 * 1024 * 1024
TAG_TIMEOUT_S = 5.0
# How sure CED-tiny must be (0-1, per sound): to call a clip speech, to name a sound in a clip
# that was not words, and to mention a sound behind words. They start from a 32-clip ESC-50 run
# (2026-11-13), where right answers mostly scored over 0.3. Speech sits between two failures. The
# clips that reach the ear are the ones the speech judge refused, a soft sentence among them, and
# SPEECH: is its only way back to speech-to-text; but two SPEECH: answers on refused clips switch the
# judge off for the session (the page's blind-judge tripwire), which the old always-SPEECH ear
# did every time. So speech must be the clip's clearest sound, and at more than the naming bar.
TAG_SPEECH_AT = 0.4
TAG_NAME_AT = 0.3
TAG_ALSO_AT = 0.4
# Over this a sound is said as "what sounds like", under it as "a noise that might be".
TAG_SURE_AT = 0.7
# AudioSet parents that say where or what family, not what: "Animal" over "Dog", "Inside".
TAG_VAGUE = frozenset(
    {
        "Animal",
        "Domestic animals",
        "Livestock",
        "Wild animals",
        "Inside",
        "Outside",
        "Sound effect",
        "Silence",
        "Noise",
        "Environmental noise",
        "Hubbub",
    }
)
TAG_SPEECH = frozenset(
    {
        "Speech",
        "Male speech",
        "Female speech",
        "Child speech",
        "Conversation",
        "Narration",
        "Babbling",
        "Speech synthesizer",
    }
)
TAG_VOICE = TAG_SPEECH | {"Shout", "Bellow", "Whoop", "Yell", "Whispering"}


def _asks_to_hear(raw: bytes) -> bool:
    """A chat whose message carries a sound for the model to hear."""
    try:
        body = json.loads(raw)
    except ValueError:
        return False
    messages = body.get("messages") if isinstance(body, dict) else None
    if not isinstance(messages, list):
        return False
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list) and any(
            isinstance(p, dict) and p.get("type") in AUDIO_PARTS for p in content
        ):
            return True
    return False


def _heard_clip(raw: bytes) -> bytes | None:
    """The WAV of the first `input_audio` part, or None (an `audio_url` is never fetched)."""
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    for message in body.get("messages") or [] if isinstance(body, dict) else []:
        content = message.get("content") if isinstance(message, dict) else None
        for part in content if isinstance(content, list) else []:
            sound = part.get("input_audio") if isinstance(part, dict) else None
            data = sound.get("data") if isinstance(sound, dict) else None
            if isinstance(data, str) and len(data) <= MAX_HEARD_B64:
                try:
                    clip = base64.b64decode(data, validate=True)
                except ValueError:
                    return None
                return clip if clip[:4] == b"RIFF" else None
    return None


def _tags(raw: bytes) -> list[tuple[str, float]] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    rows = body.get("tags") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        return None
    out = [
        (row[0], float(row[1]))
        for row in rows
        if isinstance(row, list)
        and len(row) == 2
        and isinstance(row[0], str)
        and isinstance(row[1], (int, float))
        and not isinstance(row[1], bool)
    ]
    return sorted(out, key=lambda pair: -pair[1])


def _sound_words(
    tags: list[tuple[str, float]], skip: frozenset[str], floor: float
) -> str:
    """Up to two clear sounds, lowercased, a label whose words sit inside one already said folded
    into it ("Church bell" keeps out "Bell", "Alarm clock" keeps out "Clock"; "Train" does not
    keep out "Rain"), said as a likelihood: "a noise that might be bark or dog"."""
    said: list[str] = []
    top = 0.0
    for label, score in tags:
        if score < floor or len(said) == 2:
            break
        if label in skip or label in TAG_VAGUE:
            continue
        word = label.lower()
        words = _words(word)
        if any(words <= heard or heard <= words for heard in map(_words, said)):
            continue
        said.append(word)
        top = max(top, score)
    if not said:
        return ""
    # A tag is a likelihood, not a fact (owner, 2026-11-13: "a noise that might sound like
    # laughter"), so the creature is told it as one, more sure only when the tagger is.
    lead = "what sounds like" if top >= TAG_SURE_AT else "a noise that might be"
    return f"{lead} {' or '.join(said)}"


def _words(label: str) -> set[str]:
    return set(re.findall(r"[a-z]+", label))


def sound_name(tags: list[tuple[str, float]]) -> str:
    """What the ear answers for a clip: SPEECH: when the clearest sound is a person talking (the
    page then sends the clip to speech-to-text), else up to two sounds, else nothing."""
    clear = [(label, score) for label, score in tags if label not in TAG_VAGUE]
    if clear and clear[0][0] in TAG_SPEECH and clear[0][1] >= TAG_SPEECH_AT:
        return "SPEECH: someone is talking"
    return _sound_words(clear, TAG_SPEECH, TAG_NAME_AT)


VOICE_TIMEOUT_S = 3.0
# How long a turn whose words are back waits on its voice before going on with the guess.
VOICE_GRACE_S = 0.5
VOICE_DIM = 512
# CED-tiny's three speaker labels, and who each says is talking. On LibriSpeech dev-clean (26
# adult readers, 4 s clips) the likelier of man and woman was right 94% of the time when either
# scored at all; its "Child speech" was never heard against a real child here.
TAG_SPEAKERS = (("Male speech", "a man"), ("Female speech", "a woman"), ("Child speech", "a child"))


# A clip this long may hold more than one voice, so it is split where the voice changes
# (the speech service's `/voiceturns`); a shorter one is one voice.
TURNS_FROM_S = 4.0
TURNS_MAX_S = 30.0
MAX_VOICES = 4
# The most runs of words the line names, and how much of each it quotes.
TURNS_SAID = 6
TURN_QUOTE = 60


@dataclass(frozen=True)
class Turn:
    """A stretch of a clip in one voice, in seconds from its start."""

    start: float
    end: float
    voice: int


@dataclass(frozen=True)
class Known:
    """A clip's voice: `checked` once the api answered, `name` when it is a family voice."""

    checked: bool
    name: str | None = None


@dataclass(frozen=True)
class Voices:
    """More than one voice in a clip: each one matched, its guessed kind, and who spoke when."""

    known: tuple[Known, ...]
    kinds: tuple[str, ...]
    turns: tuple[Turn, ...]


def _voiceprint(raw: bytes) -> list[float] | None:
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    vp = body.get("voiceprint") if isinstance(body, dict) else None
    if not isinstance(vp, list) or len(vp) != VOICE_DIM:
        return None
    if not all(
        isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
        for x in vp
    ):
        return None
    return [float(x) for x in vp]


def speaker_guess(tags: list[tuple[str, float]]) -> str:
    """Who the tagger says is talking: the likeliest of its three speaker labels, or nothing.
    The scores are low even when right, so only which is likeliest counts."""
    scores = dict(tags)
    best = max(TAG_SPEAKERS, key=lambda pair: scores.get(pair[0], 0.0))
    return best[1] if scores.get(best[0], 0.0) > 0.0 else ""


def _finite(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def qwen_engine(voice: str) -> str | None:
    """The Qwen3-TTS model a voice speaks on (llama-swap's entry, gufo-tts/llama-swap.yaml),
    None for a voice that isn't Qwen3's. A `qwen3-npu-` id was saved while the NPU was offered;
    tts-stt speaks it on the GPU, so it warms the GPU's model like its twin."""
    if CLONE_VOICE_RE.fullmatch(voice):
        return "qwen3-tts-base"
    if QWEN_VOICE_RE.fullmatch(voice):
        return "qwen3-tts"
    return None


def voice_words(known: Known | None, tags: list[tuple[str, float]]) -> str:
    """The line the creature reads about who spoke: a family voice by name, else a voice it
    doesn't know with the tagger's guess, else only the guess when no one could check."""
    if known is not None and known.name:
        return f"{known.name}'s voice, one you know"
    guess = speaker_guess(tags)
    if known is not None and known.checked:
        stranger = "a voice you don't know yet"
        return f"{stranger}, maybe {guess}'s" if guess else stranger
    return f"maybe {guess}'s voice" if guess else ""


def _voice_turns(raw: bytes) -> tuple[list[list[float]], list[str], list[Turn]] | None:
    """The speech service's `/voiceturns` answer: each voice's print and kind, and the turns.
    None for anything malformed, which the caller reads as one voice."""
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None
    voices, rows = body.get("voices"), body.get("turns")
    if not isinstance(voices, list) or not isinstance(rows, list) or not voices:
        return None
    prints: list[list[float]] = []
    kinds: list[str] = []
    for v in voices[:MAX_VOICES]:
        vp = _voiceprint(json.dumps(v).encode()) if isinstance(v, dict) else None
        if vp is None:
            return None
        prints.append(vp)
        kind = v.get("kind")
        kinds.append(kind if kind in {w for _, w in TAG_SPEAKERS} else "")
    turns: list[Turn] = []
    for r in rows[:64]:
        if not isinstance(r, dict):
            return None
        start, end, voice = _num(r.get("start")), _num(r.get("end")), r.get("voice")
        if start is None or end is None or not isinstance(voice, int) or isinstance(voice, bool):
            return None
        if not 0 <= voice < len(prints) or end < start:
            return None
        turns.append(Turn(start=start, end=end, voice=voice))
    return (prints, kinds, turns) if turns else None


def same_names_once(v: Voices) -> Voices | Known:
    """Voices the api names as the same person are one voice: a short turn can split off from
    its speaker's print, and two prints of Quorra are not two people. One left is that one."""
    first: dict[str, int] = {}
    keep: list[int] = []
    to: list[int] = []
    for i, k in enumerate(v.known):
        if k.name and k.name in first:
            to.append(to[first[k.name]])
            continue
        if k.name:
            first[k.name] = i
        to.append(len(keep))
        keep.append(i)
    if len(keep) == 1:
        return v.known[keep[0]]
    turns: list[Turn] = []
    for t in v.turns:
        voice = to[t.voice]
        if turns and turns[-1].voice == voice:
            turns[-1] = Turn(start=turns[-1].start, end=t.end, voice=voice)
        else:
            turns.append(Turn(start=t.start, end=t.end, voice=voice))
    return Voices(
        known=tuple(v.known[i] for i in keep),
        kinds=tuple(v.kinds[i] for i in keep),
        turns=tuple(turns),
    )


def transcript_words(raw: bytes) -> list[tuple[float, float, str]]:
    """Parakeet's words with their times, from its verbose_json; empty when it has none."""
    try:
        body = json.loads(raw)
    except ValueError:
        return []
    out: list[tuple[float, float, str]] = []
    rows = body.get("segments") if isinstance(body, dict) else None
    for row in rows if isinstance(rows, list) else []:
        got = row.get("words") if isinstance(row, dict) else None
        for w in got if isinstance(got, list) else []:
            if not isinstance(w, dict) or not isinstance(w.get("word"), str):
                continue
            start, end = _num(w.get("start")), _num(w.get("end"))
            if start is not None and end is not None:
                out.append((start, end, w["word"].strip()))
    return out


def word_runs(v: Voices, words: list[tuple[float, float, str]]) -> list[tuple[int, list[str]]]:
    """The words in runs by voice: each word goes to the turn its middle falls in, or the
    nearest one. Without word times, the whole clip is the voice that spoke longest."""
    runs: list[tuple[int, list[str]]] = []
    for start, end, text in words:
        mid = (start + end) / 2
        turn = min(v.turns, key=lambda t: max(t.start - mid, mid - t.end, 0.0))
        if runs and runs[-1][0] == turn.voice:
            runs[-1][1].append(text)
        elif text:
            runs.append((turn.voice, [text]))
    if runs:
        return runs
    spoke = [0.0] * len(v.known)
    for t in v.turns:
        spoke[t.voice] += t.end - t.start
    return [(spoke.index(max(spoke)), [])]


def turns_words(v: Voices, runs: list[tuple[int, list[str]]]) -> str:
    """The line the creature reads when more than one voice spoke in a clip: each run of words
    with who said it, a family voice by name and any other as voice A, B … with the tagger's
    guess. Empty when the words fell in one voice, so the caller says that one."""
    if len({voice for voice, _ in runs}) < 2:
        return ""
    letters: dict[int, str] = {}
    seen: set[int] = set()
    parts: list[str] = []
    for voice, said in runs[:TURNS_SAID]:
        known = v.known[voice]
        if known.name:
            label = f"{known.name}'s voice" + (" again" if voice in seen else ", one you know")
        else:
            letter = letters.setdefault(voice, "ABCD"[len(letters)])
            if voice in seen:
                label = f"voice {letter} again"
            else:
                kind = v.kinds[voice]
                label = f"voice {letter}" + (", one you don't know" if known.checked else "")
                label += f", maybe {kind}'s" if kind else ""
        seen.add(voice)
        quote = " ".join(said)
        if len(quote) > TURN_QUOTE:
            quote = quote[: TURN_QUOTE - 1].rstrip() + "…"
        parts.append(f'{label}: "{quote}"')
    more = " …" if len(runs) > TURNS_SAID else ""
    return f"{len(seen)} voices took turns: " + "; then ".join(parts) + more


def also_heard(tags: list[tuple[str, float]]) -> str:
    """A sound behind a person's words, held to a higher bar than a clip on its own: the
    person's own voice (talk, a shout, a whisper) is not news."""
    return _sound_words(tags, TAG_VOICE, TAG_ALSO_AT)


def _answer(text: str, stream: bool) -> Response:
    reply = {"role": "assistant", "content": text}
    if not stream:
        choice = {"index": 0, "message": reply, "finish_reason": "stop"}
        return json_response(200, {"object": "chat.completion", "choices": [choice]})
    chunk = {
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": reply, "finish_reason": "stop"}],
    }
    body = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode()
    return Response(200, body, "text/event-stream")


def _inline_images_only(message: object) -> object:
    """Keep only text parts and inline data: images. Any other part (an image by URL, video,
    audio, whatever an engine might grow) could have the engine fetch something, the box's own
    services included."""
    if not isinstance(message, dict) or not isinstance(message.get("content"), list):
        return message
    parts = []
    for part in message["content"]:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text" and isinstance(part.get("text"), str):
            parts.append(part)
        elif part.get("type") == "image_url":
            ref = part.get("image_url")
            url = ref.get("url") if isinstance(ref, dict) else ref
            if isinstance(url, str) and IMAGE_URL_RE.fullmatch(url):
                parts.append(part)
    return {**message, "content": parts}


# ── multipart (the speech clip) ───────────────────────────────────────────────


@dataclass
class Part:
    name: str
    filename: str
    ctype: str
    data: bytes


def _param(header: str, name: str) -> str:
    match = re.search(rf'(?:^|;)\s*{name}="([^"]*)"', header) or re.search(
        rf"(?:^|;)\s*{name}=([^;\s]+)", header
    )
    return match.group(1) if match else ""


def parse_multipart(body: bytes, ctype: str) -> list[Part]:
    if not ctype.lower().startswith("multipart/form-data"):
        return []
    boundary = _param(ctype, "boundary")
    if not boundary or len(boundary) > 200:
        return []
    delim = b"--" + boundary.encode("latin-1")
    parts: list[Part] = []
    for chunk in body.split(delim)[1:]:
        if chunk.startswith(b"--"):
            break
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        head, sep, data = chunk.partition(b"\r\n\r\n")
        if not sep:
            continue
        if data.endswith(b"\r\n"):
            data = data[:-2]
        disposition, part_type = "", "application/octet-stream"
        for line in head.decode("utf-8", "replace").split("\r\n"):
            key, _, value = line.partition(":")
            if key.strip().lower() == "content-disposition":
                disposition = value.strip()
            elif key.strip().lower() == "content-type":
                part_type = value.strip()
        name = _param(disposition, "name")
        if name:
            parts.append(Part(name, _param(disposition, "filename"), part_type, data))
    return parts


def wav_seconds(data: bytes) -> float | None:
    """A WAV clip's length from its own header, or None for anything else."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    rate, at = 0, 12
    while at + 8 <= len(data):
        tag, size = data[at : at + 4], int.from_bytes(data[at + 4 : at + 8], "little")
        if tag == b"fmt " and size >= 12:
            rate = int.from_bytes(data[at + 16 : at + 20], "little")
        elif tag == b"data":
            # A streamed WAV may carry a placeholder size; the bytes present are the clip.
            size = min(size, len(data) - at - 8)
            return size / rate if rate > 0 else None
        at += 8 + size + (size & 1)
    return None


def build_multipart(fields: dict[str, str], audio: Part) -> tuple[bytes, str]:
    boundary = "growbot" + secrets.token_hex(16)
    out = bytearray()
    for key, value in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'.encode()
        out += value.encode() + b"\r\n"
    filename = re.sub(r"[^A-Za-z0-9._-]", "", audio.filename)[:64] or "speech.webm"
    ctype = (
        re.sub(r"[^A-Za-z0-9./;=+ -]", "", audio.ctype)[:100]
        or "application/octet-stream"
    )
    out += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode()
    out += audio.data + f"\r\n--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def _num(value: object) -> float | None:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return float(value)
    return None


def normalise_transcript(raw: bytes) -> dict[str, Any]:
    """Parakeet's verbose_json in the shape upstream reads (Groq's): `text`, and per segment
    `no_speech_prob` (its non-speech gate) and `avg_logprob` (its confidence log). Parakeet
    gives no `no_speech_prob`, and a missing probability reads as speech, so the gate never
    makes the creature deaf."""
    try:
        body: object = json.loads(raw)
    except ValueError:
        return {"text": raw.decode("utf-8", "replace").strip(), "segments": []}
    if isinstance(body, str):
        return {"text": body.strip(), "segments": []}
    if not isinstance(body, dict):
        return {"text": "", "segments": []}
    segments: list[dict[str, Any]] = []
    rows = body.get("segments")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        avg = _num(row.get("avg_logprob"))
        if avg is None:
            probs = [
                p
                for w in row.get("words") or []
                if isinstance(w, dict) and (p := _num(w.get("probability"))) is not None
            ]
            avg = (
                sum(math.log(max(p, 1e-6)) for p in probs) / len(probs)
                if probs
                else 0.0
            )
        nsp = _num(row.get("no_speech_prob"))
        seg: dict[str, Any] = {
            "text": row.get("text") if isinstance(row.get("text"), str) else "",
            "start": _num(row.get("start")) or 0.0,
            "end": _num(row.get("end")) or 0.0,
            "avg_logprob": avg,
            "no_speech_prob": min(1.0, max(0.0, nsp)) if nsp is not None else 0.0,
        }
        ratio = _num(row.get("compression_ratio"))
        if ratio is not None:
            seg["compression_ratio"] = ratio
        segments.append(seg)
    joined = body.get("text")
    text = (joined.strip() if isinstance(joined, str) else "") or " ".join(
        s["text"].strip() for s in segments if s["text"].strip()
    )
    out: dict[str, Any] = {"text": text, "segments": segments}
    if isinstance(body.get("language"), str):
        out["language"] = body["language"]
    duration = _num(body.get("duration"))
    if duration is not None:
        out["duration"] = duration
    return out


# ── SNTP for the robots ────────────────────────────────────────────────────────

NTP_PACKET = 48
# Seconds from the NTP epoch (1900) to the Unix one (1970).
NTP_UNIX_DELTA = 2208988800
# Stratum 2 says "synchronized, not a reference clock"; the box's own clock is the host's.
NTP_STRATUM = 2
NTP_REFID = b"JBOX"


def _ntp_stamp(t: float) -> bytes:
    secs = int(t) + NTP_UNIX_DELTA
    frac = int((t - int(t)) * (1 << 32)) & 0xFFFFFFFF
    return struct.pack("!II", secs & 0xFFFFFFFF, frac)


def sntp_reply(data: bytes, received: float, now: float) -> bytes | None:
    """The server-mode answer (RFC 4330 §5) to one client request, or None for anything
    else: wrong size, not mode 3, or a version outside 1–4. The reply is the request's own
    size, so a spoofed source gets nothing larger than it sent."""
    if len(data) != NTP_PACKET:
        return None
    version = (data[0] >> 3) & 0x7
    if data[0] & 0x7 != 3 or not 1 <= version <= 4:
        return None
    head = struct.pack(
        "!BBBbII4s",
        (version << 3) | 4,  # LI 0, the client's version, mode 4 (server)
        NTP_STRATUM,
        data[2],  # the client's poll, echoed as the raw byte
        -20,  # precision, about a microsecond
        0,  # root delay
        0x00000100,  # root dispersion, 1/256 s
        NTP_REFID,
    )
    reply = head + _ntp_stamp(now) + data[40:48] + _ntp_stamp(received) + _ntp_stamp(now)
    return reply


class Sntp(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        received = time.time()
        reply = sntp_reply(data, received, time.time())
        if reply is not None and self.transport is not None:
            self.transport.sendto(reply, addr)


async def start_sntp(host: str = "0.0.0.0", port: int = 8123) -> asyncio.DatagramTransport:
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(Sntp, local_addr=(host, port))
    return transport


async def main() -> None:
    config = Config.from_env()
    app = GrowBot(config)
    port = int(os.environ.get("GROWBOT_PORT", "8810"))
    server = await app.start("0.0.0.0", port)
    ntp_port = int(os.environ.get("GROWBOT_NTP_PORT", "8123"))
    try:
        await start_sntp("0.0.0.0", ntp_port)
    except OSError as exc:
        # The robots' clock is not worth the app: phones still open GrowBot without it.
        print(f"growbot: SNTP on udp/{ntp_port} failed to bind: {exc}", flush=True)
    print(f"growbot: serving {config.site} on :{port}, SNTP on udp/{ntp_port}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
