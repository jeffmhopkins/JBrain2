"""The conversation at the door, run (DOOR_TALK_PLAN.md §6-§8).

One conversation per camera at a time, in memory while it runs and in `app.door_talks` as it
goes. The loop: the fixed greeting (which says the conversation is recorded); listen until
the visitor stops (the endpointer, at most 20 s); Parakeet; the door agent (`persona`); speak.
Listening only starts once the camera has finished speaking, so it does not hear itself. At
most 8 exchanges or 3 minutes; two silences in a row end it.

The owner can take over at any point: the door agent stops answering, the visitor's words
keep coming to the owner's screen, and what the owner says (typed, read in their voice, or a
recorded clip) plays through the speaker. The owner can hand it back to jerv, or end it.
Taken over, the agent's limits are off and only the owner's cap (10 minutes) and End stop it.

What is kept: the lines in order and one WAV of both sides, the owner's choice (§8). The
owner's phone hears when it starts, when the agent asks to tell them something, and when it
ends, with the summary.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import structlog

from jbrain.audio.pcm import RATE, duration_s, to_pcm16k, wav_bytes
from jbrain.cameras.audio import CameraAudio, CameraAudioError
from jbrain.cameras.config import CameraConfig
from jbrain.db.session import SessionContext
from jbrain.doortalk.persona import (
    GOODBYE,
    GREETING,
    Completer,
    DoorReply,
    Line,
    door_reply,
)
from jbrain.doortalk.store import DoorTalk, DoorTalkRepo, StartedBy
from jbrain.notify import Notification, NotifyBus, notify_owner
from jbrain.storage import BlobStore
from jbrain.transcribe import TranscribeClient

log = structlog.get_logger()

NOTIFY_KIND = "door_talk"
MAX_EXCHANGES = 8
MAX_AGENT_S = 180.0
MAX_OWNER_S = 600.0
# How long the visitor has to start speaking after the house has.
WAIT_S = 8.0
MAX_TURN_S = 20.0
STILL_THERE = "Are you still there?"
# The owner's *Leave it* holds for this long: the same visitor knocking again is not answered.
HOLD_S = 300.0

# Text to the camera's speaker, in the read-aloud voice: a WAV.
Speak = Callable[[str], Awaitable[bytes]]


def _cancelling() -> bool:
    """Whether this task itself is being cancelled (a shutdown), not only its listen."""
    task = asyncio.current_task()
    return task is not None and task.cancelling() > 0


class DoorTalkBusy(Exception):
    """This camera is already in a conversation."""


@dataclass
class Live:
    talk: DoorTalk
    camera: CameraConfig
    ctx: SessionContext
    lines: list[Line] = field(default_factory=list)
    recording: list[bytes] = field(default_factory=list)
    tells: list[str] = field(default_factory=list)
    taken_over: bool = False
    ending: bool = False
    # `born` bounds the whole conversation (the owner's cap); `started` the agent's own
    # stretch, restarted when the owner hands it back.
    born: float = 0.0
    started: float = 0.0
    exchanges: int = 0
    silences: int = 0
    # The owner's speaking cut a listen short: that turn is dropped, not ended.
    interrupted: bool = False
    task: asyncio.Task[None] | None = None
    # The listen in flight, so End doesn't wait out a visitor's turn.
    listening: asyncio.Task[bytes | None] | None = None
    # One thing through the speaker at a time: the loop's sayings and the owner's clips.
    speaker: asyncio.Lock = field(default_factory=asyncio.Lock)


def summary_of(live: Live, reason: str) -> str:
    """One line for the phone and the record. The agent's own asks to tell the owner come
    first; otherwise what happened, plainly."""
    if live.tells:
        return ("From the door: " + " ".join(live.tells))[:500]
    heard = sum(1 for x in live.lines if x.who == "visitor")
    who = "You talked" if live.taken_over else "Jerv talked"
    if heard == 0:
        return f"Jerv greeted someone at {live.camera.name}; nobody answered."
    replies = "reply" if heard == 1 else "replies"
    return f"{who} with someone at {live.camera.name} ({heard} {replies})."


class DoorTalks:
    def __init__(
        self,
        *,
        audio: CameraAudio,
        repo: DoorTalkRepo,
        router: Completer,
        speak: Speak,
        stt: TranscribeClient | None,
        blobs: BlobStore,
        notify: NotifyBus | None = None,
        clock: Callable[[], float] = time.monotonic,
        wait: Callable[[float], Awaitable[object]] = asyncio.sleep,
    ) -> None:
        self._audio = audio
        self._repo = repo
        self._router = router
        self._speak = speak
        self._stt = stt
        self._blobs = blobs
        self._notify = notify
        self._clock = clock
        self._wait = wait
        self._live: dict[str, Live] = {}
        self._starting: set[str] = set()
        self._closed = False
        # Answers waiting out the owner's chance to choose, by camera (A3b).
        self._waiting: dict[str, asyncio.Task[None]] = {}
        # When each waiting answer is due, on `clock`, for the takeover screen's countdown.
        self._due: dict[str, float] = {}
        self._held_until: dict[str, float] = {}

    def live_on(self, camera_id: str) -> Live | None:
        return self._live.get(camera_id)

    def live(self, talk_id: str) -> Live | None:
        return next((x for x in self._live.values() if x.talk.id == talk_id), None)

    async def start(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        *,
        started_by: StartedBy,
        event_id: str | None = None,
        owner_first: bool = False,
    ) -> Live:
        """Start a conversation on `camera`. `owner_first` is the owner's *Talk myself*: the
        recording notice is still said, then the owner has the speaker."""
        # The camera is claimed before the first await, so two starts at once (a double tap,
        # a tap racing motion) can't both get it.
        if self._closed:
            raise CameraAudioError("the box is shutting down")
        if camera.id in self._live or camera.id in self._starting:
            raise DoorTalkBusy(camera.name)
        self._starting.add(camera.id)
        try:
            talk = await self._repo.create(
                ctx,
                camera_id=camera.id,
                camera_name=camera.name,
                started_by=started_by,
                event_id=event_id,
            )
        finally:
            self._starting.discard(camera.id)
        # Someone chose (the owner, or the answer's own countdown, which has unwaited itself):
        # a waiting answer would otherwise greet the visitor again once this one ends. Only
        # once the start holds, so a failed one still leaves the visitor answered.
        waiting = self._waiting.pop(camera.id, None)
        self._due.pop(camera.id, None)
        if waiting is not None:
            waiting.cancel()
        live = Live(talk=talk, camera=camera, ctx=ctx, taken_over=owner_first)
        live.born = live.started = self._clock()
        self._live[camera.id] = live
        live.task = asyncio.create_task(self._run(live))
        self._note(
            live,
            "You're on the speaker at the door."
            if owner_first
            else "Jerv is talking with someone at the door.",
        )
        return live

    def take_over(self, talk_id: str) -> bool:
        live = self.live(talk_id)
        if live is None:
            return False
        live.taken_over = True
        return True

    def hand_back(self, talk_id: str) -> bool:
        live = self.live(talk_id)
        if live is None:
            return False
        if live.taken_over:
            live.taken_over = False
            live.started = self._clock()
            live.exchanges = live.silences = 0
        return True

    def end(self, talk_id: str) -> bool:
        live = self.live(talk_id)
        if live is None:
            return False
        live.ending = True
        if live.listening is not None:
            live.listening.cancel()
        return True

    async def owner_says(self, talk_id: str, *, text: str = "", wav: bytes = b"") -> float:
        """The owner's words through the speaker: typed (read in the read-aloud voice) or a
        recorded clip. Taking the speaker takes the conversation over."""
        live = self.live(talk_id)
        if live is None:
            raise CameraAudioError("that conversation has ended")
        live.taken_over = True
        clip = wav or await self._speak(text)
        said = await self._play(live, clip)
        live.lines.append(Line("owner", text or "(spoke)"))
        await self._save(live)
        return said

    async def _play(self, live: Live, wav: bytes) -> float:
        # The camera would hear its own speaker: a listen in flight is cut short and its
        # audio dropped, and the next one waits for the speaker (`_converse`).
        if live.listening is not None and not live.listening.done():
            live.interrupted = True
            live.listening.cancel()
        async with live.speaker:
            said = await self._audio.say(live.camera, wav)
        try:
            live.recording.append(to_pcm16k(wav))
        except ValueError:
            log.info("door_talk.unrecordable_clip", talk_id=live.talk.id)
        return said.seconds

    async def _say(self, live: Live, words: str) -> None:
        await self._play(live, await self._speak(words))
        live.lines.append(Line("jerv", words))

    async def _save(self, live: Live) -> None:
        try:
            await self._repo.save_lines(
                live.ctx, live.talk.id, list(live.lines), taken_over=live.taken_over
            )
        except Exception:  # noqa: BLE001 — the conversation outlives a failed write
            log.warning("door_talk.save_failed", talk_id=live.talk.id, exc_info=True)

    async def _hear(self, pcm: bytes) -> str | None:
        if self._stt is None:
            return None
        try:
            out = await self._stt.transcribe(
                wav_bytes(pcm, RATE), filename="door.wav", media_type="audio/wav"
            )
        except Exception:  # noqa: BLE001 — a lost line, not a lost conversation
            log.info("door_talk.stt_failed", exc_info=True)
            return None
        return " ".join((out.text or "").split()) or None

    def _over(self, live: Live) -> str | None:
        now = self._clock()
        if live.ending:
            return "ended"
        if now - live.born >= MAX_OWNER_S:
            return "time"
        if live.taken_over:
            return None
        if live.exchanges >= MAX_EXCHANGES:
            return "exchanges"
        return "time" if now - live.started >= MAX_AGENT_S else None

    async def _run(self, live: Live) -> None:
        reason = "error"
        try:
            reason = await self._converse(live)
        except asyncio.CancelledError:
            reason = "stopped"
            raise
        except CameraAudioError as exc:
            log.info("door_talk.camera_failed", talk_id=live.talk.id, error=str(exc))
            reason = "camera"
        except Exception:
            log.warning("door_talk.failed", talk_id=live.talk.id, exc_info=True)
        finally:
            if self._live.get(live.camera.id) is live:
                del self._live[live.camera.id]
            # Shielded: a shutdown's cancel landing mid-write must not leave the row live.
            done = asyncio.ensure_future(self._finish(live, reason))
            try:
                await asyncio.shield(done)
            except asyncio.CancelledError:
                await done
                raise

    async def _converse(self, live: Live) -> str:
        await self._say(live, GREETING)
        await self._save(live)
        while (reason := self._over(live)) is None:
            async with live.speaker:
                pass
            live.interrupted = False
            live.listening = asyncio.create_task(
                self._audio.listen_turn(live.camera, wait_s=WAIT_S, max_s=MAX_TURN_S)
            )
            try:
                pcm = await live.listening
            except asyncio.CancelledError:
                if _cancelling():
                    raise
                if live.ending:
                    return "ended"
                if not live.interrupted or _cancelling():
                    raise
                continue
            finally:
                live.listening = None
            if live.ending:
                return "ended"
            if pcm is None:
                live.silences += 1
                if live.taken_over:
                    continue
                if live.silences >= 2:
                    return "silence"
                await self._say(live, STILL_THERE)
                continue
            live.silences = 0
            live.recording.append(pcm)
            words = await self._hear(pcm)
            if live.ending:
                return "ended"
            if words is None:
                continue
            live.lines.append(Line("visitor", words))
            await self._save(live)
            if live.taken_over:
                continue
            reply = await self._reply(live)
            if live.taken_over or live.ending:
                continue
            if reply.tell_owner:
                self._tell(live, reply.tell_owner)
            await self._say(live, reply.say)
            await self._save(live)
            live.exchanges += 1
            if reply.end:
                return "goodbye"
        if reason in ("exchanges", "time") and not live.taken_over:
            await self._say(live, GOODBYE)
        return reason

    async def _reply(self, live: Live) -> DoorReply:
        try:
            return await door_reply(self._router, live.lines, ref=f"door:{live.talk.id}")
        except Exception:  # noqa: BLE001 — the visitor still gets an answer
            log.warning("door_talk.reply_failed", talk_id=live.talk.id, exc_info=True)
            return DoorReply("Sorry, could you say that again?", False, "")

    def _tell(self, live: Live, line: str) -> None:
        # The agent's words, which a visitor can steer: said as relayed, so a planted
        # "call this number" doesn't read as the box's own alert.
        live.tells.append(line)
        self._note(live, f"From the door: {line}")

    def _note(self, live: Live, body: str) -> None:
        """On the phone's camera channel; a tap opens the camera (the motion event's view
        when one started it), where the live conversation is. Each conversation keeps one
        notification, its latest word."""
        talk = live.talk
        target = f"camera:{talk.camera_id}" + (f":{talk.event_id}" if talk.event_id else "")
        notify_owner(
            self._notify,
            Notification(
                kind=NOTIFY_KIND,
                title=live.camera.name,
                body=body,
                ref=f"{talk.camera_id}:{talk.id}",
                channel="camera",
                open=target,
                collapse=f"{NOTIFY_KIND}:{talk.id}",
            ),
        )

    async def _finish(self, live: Live, reason: str) -> None:
        sha = secs = None
        pcm = b"".join(live.recording)
        if pcm:
            try:
                sha = await self._blobs.put(wav_bytes(pcm, RATE))
                secs = round(duration_s(pcm), 1)
            except Exception:  # noqa: BLE001 — the transcript stands without its audio
                log.warning("door_talk.audio_failed", talk_id=live.talk.id, exc_info=True)
        summary = summary_of(live, reason)
        try:
            await self._repo.finish(
                live.ctx,
                live.talk.id,
                lines=list(live.lines),
                reason=reason,
                summary=summary,
                taken_over=live.taken_over,
                audio_sha256=sha,
                audio_s=secs,
            )
        except Exception:  # noqa: BLE001 — a restart's end_stale closes the row
            log.warning("door_talk.finish_failed", talk_id=live.talk.id, exc_info=True)
        self._note(live, summary)
        log.info("door_talk.ended", talk_id=live.talk.id, reason=reason, lines=len(live.lines))

    def answer_later(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        *,
        event_id: str,
        started_by: StartedBy,
        wait_s: float,
    ) -> bool:
        """The door agent answers this alert after `wait_s`, unless by then a conversation
        is running on the camera (the owner chose first) or the owner said to leave it
        (`hold`). One wait per camera: a second alert while one waits changes nothing."""
        if self._closed or camera.id in self._live or camera.id in self._waiting:
            return False
        if self._clock() < self._held_until.get(camera.id, float("-inf")):
            return False
        task = asyncio.create_task(self._answer(ctx, camera, event_id, started_by, wait_s))
        self._waiting[camera.id] = task
        self._due[camera.id] = self._clock() + wait_s
        task.add_done_callback(lambda t, cid=camera.id: self._unwait(cid, t))
        return True

    def _unwait(self, camera_id: str, task: asyncio.Task[None]) -> None:
        # Only this task's own entry: one held and replaced since is another's.
        if self._waiting.get(camera_id) is task:
            del self._waiting[camera_id]
            self._due.pop(camera_id, None)

    def waiting(self, camera_id: str) -> bool:
        return camera_id in self._waiting

    def answers_in(self, camera_id: str) -> float | None:
        """Seconds until the waiting answer is given, or None with none waiting."""
        if camera_id not in self._waiting:
            return None
        return max(0.0, self._due.get(camera_id, 0.0) - self._clock())

    def hold(self, camera_id: str) -> bool:
        """The owner's *Leave it*: the waiting answer is not given."""
        self._held_until[camera_id] = self._clock() + HOLD_S
        task = self._waiting.pop(camera_id, None)
        self._due.pop(camera_id, None)
        if task is None:
            return False
        task.cancel()
        return True

    async def _answer(
        self,
        ctx: SessionContext,
        camera: CameraConfig,
        event_id: str,
        started_by: StartedBy,
        wait_s: float,
    ) -> None:
        await self._wait(wait_s)
        # Past the owner's chance: a late *Leave it* no longer cuts the start in half.
        self._unwait(camera.id, asyncio.current_task())  # type: ignore[arg-type]
        if camera.id in self._live or camera.id in self._starting or self._closed:
            return
        try:
            await self.start(ctx, camera, started_by=started_by, event_id=event_id)
        except DoorTalkBusy:
            return
        except Exception:  # noqa: BLE001 — the alert already reached the owner
            log.warning("door_talk.answer_failed", camera_id=camera.id, exc_info=True)

    async def close(self) -> None:
        """Shutdown: stop every conversation, each finishing its record."""
        self._closed = True
        for waiting in list(self._waiting.values()):
            waiting.cancel()
        tasks = [x.task for x in self._live.values() if x.task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            # Each has finished its own record; a cancelled task's error is expected here.
            with contextlib.suppress(BaseException):
                await task
        # A task cancelled before it first ran never reached its own finish.
        for live in list(self._live.values()):
            if self._live.pop(live.camera.id, None) is live:
                await self._finish(live, "stopped")
