"""The owner's watch talking to jerv light: the voice route and the Watch chat.

docs/plans/WATCH_APP_PLAN.md W1. The desk panel's streamed turn (`/api/endpoint/converse` with
`jt=2`, `api/panel_stream.py`) made into a talk: the watch taps once and the two go back and
forth until about twenty seconds of quiet, each thing the owner says one turn.

THE WIRE. `POST /api/watch/talk?talk=<id>` per turn, the body the turn's speech as the watch
records it, streamed up chunked: raw 16 kHz mono signed 16-bit little-endian PCM, sent as
`Content-Type: audio/L16;rate=16000;channels=1`. The watch runs its own speech detector and
sends only speech, so the box trims nothing. The answer is the desk panel's JT2 stream
(`panel_stream`: HEARD, a STEP_START/STEP_DONE pair per tool, the phase as STATUS, ALIVE
through every quiet stretch, a REMINDER chip for each reminder the reply set, the ANSWER, then
SPOKEN and PCM a sentence at a time, END), with
the talk's id in `X-Talk-Id` and whether this turn carried on an earlier one in
`X-Talk-Resumed`. `DELETE /api/watch/talk/<id>` ends a talk (the tap, "thanks", the quiet), and
`POST /api/watch/talk/report` logs the watch's own numbers for it (REPORT_KEYS).

A TALK IS KEPT ON THE BOX, under its id, so a turn on a new connection carries on the same talk:
the move from the phone's Bluetooth to Wi-Fi, or a dropped network. Each turn's history is read
from the Watch chat itself (the turns filed since the talk began), not from what this process
remembers of the stream, so an answer whose stream was cut off on the old road is still part of
the talk on the new one. The registry is process memory, like the desk panel's pet memory: a
restart forgets the talk, and the watch's next turn simply begins a new one. A talk is bound to
the watch that began it; another device's id is a new talk, never that one.

HELD BY THE OWNER-DEVICE GUARD. Like the phone app's own routes (`api/location_app.py`), this
answers only on the owner site, where `OwnerDeviceGuard` matched the request's client
certificate to an enrolled, confirmed, unrevoked device and left it in the scope; no session is
involved. The guard holds the check for as long as the stream runs, so revoking the watch in
Settings -> Devices ends its stream at once. Each turn then runs as the owner, through the PWA's
own `/chat` (the desk panel's way in, `panel_agent.chat_turn`), as jerv light: its own router
task (`agent.voice_turn`), voice role and level (`VOICE_TURN_EFFORT`), chosen in `chat` by the
persona. The owner's words are the message, so the hand-off records them as his
(`ToolContext.owner_words`). Nothing is approved from the watch.

THE BOX LISTENS WHILE A TALK IS ON. Each turn stamps `voice_awake_until`, which pauses the
worker's background model work as a talking GrowBot creature does (`growbot_awake_until`), and
the end of a talk clears it.

Rules: the LLM only through the agent loop (#1); every query on an RLS-scoped session (#3); no
new table: the Watch chat is one owner setting, as the Camera alerts chat is.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Annotated, Any, Final, cast

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import ClientDisconnect

from jbrain.agent.agents import JERV_LIGHT_AGENT
from jbrain.agent.research_presets import owner_zone
from jbrain.agent.session import WATCH_ORIGIN
from jbrain.api import panel_agent, panel_stream
from jbrain.api.notes import ctx_for
from jbrain.config import Settings
from jbrain.db.session import SessionContext, scoped_session
from jbrain.owner_tunnel.devices import OwnerDeviceInfo
from jbrain.owner_tunnel.guard import STATE_KEY
from jbrain.settings_store import SqlSettingsStore

log = structlog.get_logger()

router = APIRouter(prefix="/watch", tags=["watch"])

#: What the watch records and plays: the desk panel's 16 kHz mono s16le, so the box's speech
#: path (Parakeet in, Kokoro out, `endpoint._panel_transcribe`/`_panel_speech`) is shared.
RATE: Final = 16000
CONTENT_TYPE: Final = "audio/l16"
#: One turn's speech: the desk panel's minute (`endpoint.PANEL_JERV_AUDIO_MAX`). The watch sends
#: only speech, so a minute is a long question, and anything past it is a mic left open.
UTTERANCE_MAX: Final = RATE * 2 * 60
#: A talk with no turn for this long is over. The watch ends a talk on 20 s of quiet after jerv
#: stops speaking; the box's clock starts when it has SENT the speech, which the watch plays a
#: few seconds later, and a move to Wi-Fi costs a reconnect, so the box waits a little longer.
TALK_IDLE_S: Final = 30.0
#: The longest talk: GrowBot's longest hold on the worker (`growbot_llm._AWAKE_HOLD_MAX_S`), so
#: a watch left talking can't pause the box's background work for longer than a creature can.
TALK_MAX_S: Final = 1200.0
#: Talks at once, box-wide. Every talk lands in the one Watch chat, which takes one turn at a
#: time (`chat`'s 409 is spoken as "still on your last question"), so this bounds what the box
#: holds rather than how many turns run. Each device has at most one talk.
MAX_TALKS: Final = 2
#: The talk's own earlier exchanges replayed to jerv light: enough for a follow-up ("and
#: tomorrow?"), short enough that the warm prefix plus history stays a quick prefill.
TURNS_KEPT: Final = 6
#: How long a turn is followed before the watch is told it is still going. A spoken answer with
#: a look-up is seconds; the hand-off returns at once. The turn itself runs on into the chat.
TURN_CAP_S: Final = 90.0
STILL_WORKING: Final = (
    "This is taking a while, so I'll keep at it. The answer will be in our Watch chat."
)
#: The owner setting that names the Watch chat. A new one each day in the owner's zone, titled
#: by the day ("Watch - Dec 24, 2026") so a day's talks are found by searching the chats.
WATCH_CHAT_KEY: Final = "watch_chat"
WATCH_CHAT_TITLE: Final = "Watch"


def watch_chat_title(day: datetime) -> str:
    return f"{WATCH_CHAT_TITLE} - {day:%b} {day.day}, {day.year}"


#: Turns closer together than this share one `voice_awake_until` stamp (VOICE_AWAKE_S is 60).
_AWAKE_RESTAMP_S: Final = 20.0
_SYSTEM_OWNER: Final = SessionContext(principal_kind="owner")


# ---- the talks -----------------------------------------------------------------------------


class TalkOver(Exception):
    """The talk ran past TALK_MAX_S: the watch ends it and starts a new one if he goes on."""


class TooManyTalks(Exception):
    """MAX_TALKS other devices are talking."""


@dataclass
class Talk:
    id: str
    device_id: str
    started: float
    last: float
    #: The Watch chat's newest turn `seq` when the talk began: its history is what came after.
    floor_seq: int | None = None
    #: The Watch chat the talk began in: a talk going past midnight stays in its own day's chat.
    session_id: str | None = None
    turns: int = 0
    #: Streams of this talk running now; a talk with one in flight never idles out.
    streaming: int = 0


@dataclass
class Talks:
    """The talks going on, by id. Process memory describing live talks, as `panel_ws` keeps
    its sockets: nothing in it is worth more than the device's next turn re-creating it."""

    talks: dict[str, Talk] = field(default_factory=dict)
    awake_at: float = float("-inf")

    def sweep(self, now: float) -> None:
        for tid, t in list(self.talks.items()):
            if t.streaming == 0 and now - t.last > TALK_IDLE_S:
                del self.talks[tid]

    def resume(self, talk_id: str, device_id: str, now: float) -> Talk | None:
        """The device's own talk under `talk_id`, or None for one that is over or never was."""
        self.sweep(now)
        t = self.talks.get(talk_id) if talk_id else None
        if t is None or t.device_id != device_id:
            return None
        if now - t.started > TALK_MAX_S:
            del self.talks[t.id]
            raise TalkOver
        return t

    def open(self, device_id: str, now: float) -> Talk:
        """A new talk for `device_id`, ending any other talk of that device's."""
        self.sweep(now)
        for tid, t in list(self.talks.items()):
            if t.device_id == device_id:
                del self.talks[tid]
        if len(self.talks) >= MAX_TALKS:
            raise TooManyTalks
        t = Talk(id=secrets.token_urlsafe(16), device_id=device_id, started=now, last=now)
        self.talks[t.id] = t
        return t

    def end(self, talk_id: str, device_id: str) -> bool:
        t = self.talks.get(talk_id)
        if t is None or t.device_id != device_id:
            return False
        del self.talks[talk_id]
        return True


def talks_of(app: Any) -> Talks:
    talks = getattr(app.state, "watch_talks", None)
    if talks is None:
        talks = app.state.watch_talks = Talks()
    return cast(Talks, talks)


# ---- who may talk --------------------------------------------------------------------------


async def _the_device(request: Request) -> OwnerDeviceInfo:
    """The enrolled device the owner-site guard vouched for, or 403. A session cookie is not
    enough: the watch's own key is the credential, as for the phone app's location routes."""
    device = cast(OwnerDeviceInfo | None, request.scope.get("state", {}).get(STATE_KEY))
    if device is None or not device.confirmed:
        raise HTTPException(status_code=403, detail="only from an enrolled device")
    return device


DeviceDep = Annotated[OwnerDeviceInfo, Depends(_the_device)]


def _from_the_watch(request: Request) -> None:
    """The phone's key rides any request its app's WebView makes, a guest page's too
    (`location_app.from_the_tracker`). Raw PCM's own type forces a page's request through a
    preflight no route here answers, and any page announces itself with Origin or
    Sec-Fetch-Site, which the watch never sends."""
    kind, _, params = request.headers.get("content-type", "").partition(";")
    if kind.strip().lower() != CONTENT_TYPE:
        raise HTTPException(status_code=415, detail="audio/L16 only")
    rate = next(
        (
            v.strip()
            for k, _, v in (p.partition("=") for p in params.split(";"))
            if k.strip().lower() == "rate"
        ),
        str(RATE),
    )
    if rate != str(RATE):
        raise HTTPException(status_code=415, detail="16 kHz only")
    if "origin" in request.headers or "sec-fetch-site" in request.headers:
        raise HTTPException(status_code=403, detail="not the watch")


async def _speech(request: Request) -> bytes | None:
    """The turn's speech, refused past UTTERANCE_MAX as it arrives (a chunked upload has no
    length to check first). None when the watch gave up mid-upload: a tap while he spoke."""
    clen = request.headers.get("content-length")
    if clen is not None and clen.isdigit() and int(clen) > UTTERANCE_MAX:
        raise HTTPException(status_code=413, detail="more than a minute of speech")
    data = bytearray()
    try:
        async for chunk in request.stream():
            data += chunk
            if len(data) > UTTERANCE_MAX:
                raise HTTPException(status_code=413, detail="more than a minute of speech")
    except ClientDisconnect:
        return None
    return bytes(data[: len(data) - len(data) % 2])


# ---- the Watch chat ------------------------------------------------------------------------


def _maker(request: Request) -> async_sessionmaker[AsyncSession]:
    return cast(async_sessionmaker[AsyncSession], request.app.state.session_maker)


async def watch_chat(request: Request, owner: SessionContext) -> str:
    """The day's jerv-light chat the talks land in, titled by the day: the one the owner
    setting names while it is still there, not archived and begun today in the owner's zone,
    else a new one. The owner reads it in the app like the Desk panel chat; deleting it starts
    a fresh one at the next talk. Each talk is marked in it where it began (`mark_talk`)."""
    from jbrain.api import agent as agent_api  # the chat module imports half the app

    store = cast(SqlSettingsStore, request.app.state.settings_store)
    sessions = agent_api.get_agent_sessions(request)
    zone = owner_zone(await store.owner_timezone(owner))
    today = datetime.now(zone)
    saved = await store.get(owner, WATCH_CHAT_KEY)
    if isinstance(saved, str):
        found = None
        with contextlib.suppress(ValueError):
            found = await sessions.get(owner, saved)
        if (
            found is not None
            and found.status != "archived"
            and found.agent == JERV_LIGHT_AGENT
            and found.created_at.astimezone(zone).date() == today.date()
        ):
            # A key rotation since files it under the principal his logins use now.
            await panel_agent.rehome(_maker(request), owner, saved)
            return saved
    made = await sessions.create(
        owner,
        domain_scopes=[],
        title=watch_chat_title(today),
        agent=JERV_LIGHT_AGENT,
        origin=WATCH_ORIGIN,
    )
    await store.upsert(owner, WATCH_CHAT_KEY, made.id)
    log.info("watch.chat_started", session=made.id)
    return made.id


async def mark_talk(
    request: Request, owner: SessionContext, session_id: str, floor_seq: int, began: datetime
) -> None:
    """Marks the first thing the owner said in a talk with when the talk began, the divider the
    app draws above it (the `continuation` slot a plan step's and a reminder's turns use). Once
    per talk: nothing is marked while a turn after `floor_seq` already carries it, so it is
    safe after every turn, which also covers a first turn that filed nothing."""
    marker = json.dumps({"talk_began": began.astimezone(UTC).isoformat()})
    async with scoped_session(_maker(request), owner) as s:
        await s.execute(
            text(
                "UPDATE app.agent_turns SET continuation = CAST(:m AS jsonb)"
                " WHERE id = ("
                "  SELECT id FROM app.agent_turns"
                "  WHERE session_id = CAST(:sid AS uuid) AND seq > :floor AND role = 'user'"
                "  ORDER BY seq LIMIT 1)"
                " AND continuation IS NULL"
                " AND NOT EXISTS ("
                "  SELECT 1 FROM app.agent_turns"
                "  WHERE session_id = CAST(:sid AS uuid) AND seq > :floor"
                "  AND continuation ->> 'talk_began' IS NOT NULL)"
            ),
            {"m": marker, "sid": session_id, "floor": floor_seq},
        )


async def _newest_seq(request: Request, owner: SessionContext, session_id: str) -> int:
    async with scoped_session(_maker(request), owner) as s:
        got = (
            await s.execute(
                text(
                    "SELECT coalesce(max(seq), 0) FROM app.agent_turns"
                    " WHERE session_id = CAST(:sid AS uuid)"
                ),
                {"sid": session_id},
            )
        ).scalar_one()
    return int(got)


async def talk_history(
    request: Request, owner: SessionContext, session_id: str, floor_seq: int
) -> list[tuple[str, str]]:
    """The talk so far: the Watch chat's user and assistant turns filed after `floor_seq`, the
    newest TURNS_KEPT exchanges of them, oldest first."""
    async with scoped_session(_maker(request), owner) as s:
        rows = (
            await s.execute(
                text(
                    "SELECT role, content FROM app.agent_turns"
                    " WHERE session_id = CAST(:sid AS uuid) AND seq > :floor"
                    " AND role IN ('user', 'assistant')"
                    " ORDER BY seq DESC LIMIT :n"
                ),
                {"sid": session_id, "floor": floor_seq, "n": TURNS_KEPT * 2},
            )
        ).all()
    return [(str(r.role), str(r.content)) for r in reversed(rows)]


# ---- the background hold -------------------------------------------------------------------


def _stamp_awake(request: Request, talks: Talks, *, awake: bool) -> None:
    """Pause (or, at the end of the last talk, release) the worker's background model work. A
    stamp is a nicety: the turn never waits on it and a failed one is only logged."""
    store = getattr(request.app.state, "settings_store", None)
    now = time.monotonic()
    if store is None or (awake and now - talks.awake_at < _AWAKE_RESTAMP_S):
        return
    talks.awake_at = now if awake else float("-inf")

    async def stamp() -> None:
        try:
            await store.mark_voice_awake(_SYSTEM_OWNER, awake=awake)
        except Exception:  # noqa: BLE001
            log.warning("watch.awake_stamp_failed", exc_info=True)
            talks.awake_at = float("-inf")

    task = asyncio.ensure_future(stamp())
    _STAMPS.add(task)
    task.add_done_callback(_STAMPS.discard)


_STAMPS: set[asyncio.Future[None]] = set()


# ---- the route -----------------------------------------------------------------------------


@router.post("/talk")
async def talk_turn(
    request: Request,
    device: DeviceDep,
    talk: str = "",
    voice: bool = True,
    steps: bool = True,
) -> Response:
    """One turn of a talk: the speech up, the JT2 answer back (module docstring). `talk` names
    the talk to carry on; empty, or one that is over, begins a new one, whose id comes back in
    `X-Talk-Id`. 410 for a talk past TALK_MAX_S, 429 while MAX_TALKS other talks go on, 204
    when the watch gave up mid-upload, 400 for no speech."""
    from jbrain.api import agent as agent_api
    from jbrain.api import endpoint

    t0 = time.monotonic()
    _from_the_watch(request)
    talks = talks_of(request.app)
    try:
        ongoing = talks.resume(talk, device.id, t0)
    except TalkOver:
        log.info("watch.talk_over", device=device.id, talk=talk)
        raise HTTPException(status_code=410, detail="that talk is over") from None
    audio = await _speech(request)
    if audio is None:
        log.info("watch.talk_cancelled", device=device.id)
        return Response(status_code=204)
    if not audio:
        raise HTTPException(status_code=400, detail="no speech")
    if ongoing is None:
        try:
            ongoing = talks.open(device.id, time.monotonic())
        except TooManyTalks:
            raise HTTPException(status_code=429, detail="another talk is going on") from None
    current = ongoing
    current.last = time.monotonic()
    _stamp_awake(request, talks, awake=True)

    settings = cast(Settings, request.app.state.settings)
    store = cast(SqlSettingsStore, request.app.state.settings_store)

    async def transcribe() -> str:
        return await endpoint.panel_transcribe(settings, audio)

    async def start(heard: str) -> panel_agent.Started:
        owner = await panel_agent.owner_principal(_maker(request), "owner (watch)")
        owner_ctx = ctx_for(owner)
        if current.session_id is None:
            current.session_id = await watch_chat(request, owner_ctx)
        session_id = current.session_id
        marking.update(owner=owner_ctx, session=session_id)
        if current.floor_seq is None:
            current.floor_seq = await _newest_seq(request, owner_ctx, session_id)
        history = await talk_history(request, owner_ctx, session_id, current.floor_seq)
        return await panel_agent.chat_turn(
            request,
            owner,
            agent_api.ChatRequest(
                session_id=session_id,
                message=heard,
                spoken=True,
                history=[
                    agent_api.ChatMessageIn(
                        role="user" if role == "user" else "assistant", content=said
                    )
                    for role, said in history
                ],
            ),
        )

    async def synth(turn: panel_agent.Started) -> panel_stream.Synth | None:
        try:
            spoken_in = await panel_agent.owner_voice(store, turn.owner_ctx)
        except Exception as exc:  # noqa: BLE001 — the default voice rather than none
            log.warning("watch.voice_error", error=repr(exc))
            spoken_in = None

        async def say(words: str, budget: int) -> bytes:
            return await endpoint.panel_speech(settings, words, budget, spoken_in)

        return say

    def chips(turn: panel_agent.Started) -> list[bytes]:
        return [
            panel_stream.reminder_record(int(r.fire_at.timestamp()), r.chip)
            for r in getattr(turn.live, "reminders_set", None) or []
        ]

    turn = panel_stream.Turn(
        transcribe=transcribe,
        extras=chips,
        start=start,
        synth=synth,
        agent="jerv_light",
        voice=voice,
        steps=steps,
        cap_s=TURN_CAP_S,
        still_working=STILL_WORKING,
    )
    resumed = current.turns > 0
    current.turns += 1
    # Who and where the turn ran, for marking the talk once it is filed.
    marking: dict[str, Any] = {}
    began = datetime.fromtimestamp(time.time() - (time.monotonic() - current.started), UTC)

    async def body() -> AsyncIterator[bytes]:
        # Counted here, not before the response: a watch gone before the body starts never
        # runs it, and a count it never gave back would keep the talk from idling out.
        current.streaming += 1
        cut_off = True
        try:
            async for chunk in panel_stream.agent_turn(turn):
                yield chunk
            cut_off = False
        finally:
            current.streaming -= 1
            current.last = time.monotonic()
            if marking and current.floor_seq is not None:
                with contextlib.suppress(Exception):
                    await mark_talk(
                        request, marking["owner"], marking["session"], current.floor_seq, began
                    )
            # One line per turn however it ended; a watch that went away mid-answer (a tap, the
            # road changing) is `cut_off`, and the agent's turn is unharmed by it.
            log.info(
                "watch.talk_turn",
                device=device.id,
                talk=current.id,
                turn=current.turns,
                resumed=resumed,
                held_ms=len(audio) * 1000 // (RATE * 2),
                cut_off=cut_off,
                total_ms=int((time.monotonic() - t0) * 1000),
                **turn.stats,
            )

    return StreamingResponse(
        body(),
        media_type="application/x-jpanel-turn",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Talk-Id": current.id,
            "X-Talk-Resumed": "1" if resumed else "0",
        },
    )


#: What the watch says of a talk once it ends, all whole numbers: how loud the owner was against
#: the room and what its speech detector dropped, and whether the answers' voice was played and at
#: what volume. The box has no ear on the watch, so this is how a talk that "doesn't hear me" or
#: "never speaks" is told apart from a slow box; a key outside this set is ignored.
REPORT_KEYS: Final = frozenset(
    {
        "ms",  # how long the talk lasted
        "began",  # times speech began
        "sent",  # utterances sent to the box
        "short",  # dropped as a cough or a knock
        "floor",  # the room's level (RMS) when it ended
        "threshold",  # the level speech had to pass to begin
        "peak",  # the loudest frame heard (RMS)
        "voiced",  # the mean level of the frames counted as speech
        "received_ms",  # the answers' voice that came from the box
        "played_ms",  # how much of it the speaker played
        "volume",  # the media volume, of
        "volume_max",
        "out",  # the speaker's AudioDeviceInfo type, 0 when none was routed
        "errors",  # speaker writes that failed
    }
)
REPORT_MAX: Final = 10_000_000


@router.post("/talk/report", status_code=204)
async def talk_report(request: Request, device: DeviceDep) -> Response:
    """The watch's own account of a talk (REPORT_KEYS), logged as `watch.talk_report`. A talk
    whose every utterance was dropped never reaches the box otherwise, so this is sent even
    when no turn was taken. Only numbers are kept, so nothing heard can ride it."""
    if "origin" in request.headers or "sec-fetch-site" in request.headers:
        raise HTTPException(status_code=403, detail="not the watch")
    report = {
        k: min(int(v), REPORT_MAX)
        for k, v in request.query_params.items()
        if k in REPORT_KEYS and v.isascii() and v.isdigit() and len(v) <= 8
    }
    why = request.query_params.get("why", "")
    log.info(
        "watch.talk_report",
        device=device.id,
        why=why if why.isalpha() and len(why) <= 16 else "",
        **report,
    )
    return Response(status_code=204)


@router.delete("/talk/{talk_id}", status_code=204)
async def end_talk(talk_id: str, request: Request, device: DeviceDep) -> Response:
    """The talk is over (a tap, "thanks", the quiet): its place is freed, and once no talk is
    left the box's background work resumes at once rather than when the stamp lapses."""
    talks = talks_of(request.app)
    ended = talks.end(talk_id, device.id)
    talks.sweep(time.monotonic())
    if ended and not talks.talks:
        _stamp_awake(request, talks, awake=False)
    log.info("watch.talk_ended", device=device.id, talk=talk_id, found=ended)
    return Response(status_code=204)
