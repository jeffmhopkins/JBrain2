"""Dictation's live words: a phrase heard by Parakeet Unified while it is still being said.

The phone streams each phrase to `POST /api/dictate` as it is spoken and gets the words when it
ends. With the live engine chosen (docs/plans/LIVE_DICTATION_PLAN.md) the api also passes the
audio on to tts-stt's `/stt/live` as it arrives, and every change in the words so far goes out on
the listening's own event stream (`GET /api/dictate/live`), which the phone opened beside the
uploads. The phrase's final words still come back on its upload, as they always have, so a
listening whose event stream is lost only loses the live words, never the phrase.

One process holds every listening (the api is one uvicorn worker), so the streams are plain
in-memory queues keyed by the phone's own listening id.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field

import httpx
import structlog

from jbrain import phone_trail

log = structlog.get_logger()

ENGINE_KEY = "dictation_engine"
BATCH = "parakeet"
LIVE = "parakeet-unified"
ENGINES = (BATCH, LIVE)
DEFAULT_ENGINE = LIVE

# Each call to tts-stt is a fraction of a second of audio; one that takes this long means the
# model is wedged or the box is starved, and the phrase falls back to the batch engine.
CALL_TIMEOUT_S = 8.0
# The most a phrase's end waits on the live engine before the batch engine hears it. The phone
# gives up on a phrase at 25 s and sends it again, so the live wait and the batch decode (up to
# `dictate.TIMEOUT_S`) must both fit under that.
FINISH_S = 4.0
DELETE_TIMEOUT_S = 1.0
# Audio is passed on at least this much at a time: the model's chunk is 0.16 s, and fewer, larger
# calls cost less than many tiny ones. While a call is out, everything that arrives waits for the
# next, so a model slower than speech falls behind without queueing calls.
BYTES_PER_S = 16000 * 2
MIN_SEND_BYTES = BYTES_PER_S * 160 // 1000
# Audio not yet heard (unsent, or sent and not answered) when the phrase ends, past which the
# batch engine hears it instead.
MAX_BEHIND_S = 1.5
# A listening's events wait this many deep for a phone that reads slowly; past it the oldest
# live words are dropped, never the phrase's end.
QUEUE_DEPTH = 64
# Listenings no phone is reading and no phrase is feeding are let go after this long.
CHANNEL_IDLE_S = 120.0
MAX_CHANNELS = 8
KEEPALIVE_S = 15.0


@dataclass
class Channel:
    queue: asyncio.Queue[dict[str, object]] = field(
        default_factory=lambda: asyncio.Queue(QUEUE_DEPTH)
    )
    used: float = field(default_factory=time.monotonic)
    readers: int = 0

    def put(self, event: dict[str, object]) -> None:
        self.used = time.monotonic()
        if self.queue.full():
            # The oldest live words go; a phrase's end is kept, or the phone would go on showing
            # words for a phrase that has landed.
            waiting = _drain(self.queue)
            first_words = next((i for i, e in enumerate(waiting) if "done" not in e), 0)
            del waiting[first_words]
            for e in waiting:
                self.queue.put_nowait(e)
        self.queue.put_nowait(event)


def _drain(queue: asyncio.Queue[dict[str, object]]) -> list[dict[str, object]]:
    out = []
    while not queue.empty():
        out.append(queue.get_nowait())
    return out


class Channels:
    """The open listenings, by the phone's id for each."""

    def __init__(self) -> None:
        self._by_id: dict[str, Channel] = {}

    def get(self, listen: str) -> Channel:
        self._sweep()
        channel = self._by_id.get(listen)
        if channel is None:
            if len(self._by_id) >= MAX_CHANNELS:
                idle = [k for k, c in self._by_id.items() if c.readers == 0]
                if not idle:
                    # Every listening is being read: this one's words go nowhere rather than
                    # take a stream away from a phone that is still showing it.
                    return Channel()
                del self._by_id[min(idle, key=lambda k: self._by_id[k].used)]
            channel = self._by_id[listen] = Channel()
        channel.used = time.monotonic()
        return channel

    def drop(self, listen: str, channel: Channel) -> None:
        if self._by_id.get(listen) is channel and channel.readers == 0:
            del self._by_id[listen]

    def _sweep(self) -> None:
        now = time.monotonic()
        for key in [
            k for k, c in self._by_id.items() if c.readers == 0 and now - c.used > CHANNEL_IDLE_S
        ]:
            del self._by_id[key]


channels = Channels()


async def events(listen: str, live: bool) -> AsyncGenerator[str]:
    """The listening's event stream: first whether this box hears live at all (a phone told
    `{"live": false}` closes the stream and simply waits for each phrase's words), then
    `{"n", "text"}` as a phrase's words change and `{"n", "done": true}` once it has its final
    words, with a keepalive comment through the pauses."""
    yield _sse({"live": live})
    if not live:
        return
    channel = channels.get(listen)
    channel.readers += 1
    try:
        while True:
            try:
                event = await asyncio.wait_for(channel.queue.get(), KEEPALIVE_S)
            except TimeoutError:
                yield ": keepalive\n\n"
                continue
            yield _sse(event)
    finally:
        channel.readers -= 1
        channel.used = time.monotonic()
        channels.drop(listen, channel)


def _sse(event: dict[str, object]) -> str:
    import json

    return f"data: {json.dumps(event)}\n\n"


class LivePhrase:
    """One phrase on its way to `/stt/live`: [push] hands over audio as it arrives, a background
    pump sends it on and publishes each change in the words, and [finish] answers the whole
    phrase's words, or None if any step failed (the caller then asks the batch engine)."""

    def __init__(
        self,
        tts_url: str,
        channel: Channel,
        n: int,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = f"{tts_url.rstrip('/')}/stt/live"
        self._channel = channel
        self._n = n
        self._client = httpx.AsyncClient(timeout=CALL_TIMEOUT_S, transport=transport)
        self._pending = bytearray()
        self._wake = asyncio.Event()
        self._ending = False
        self._failed = False
        self._id: str | None = None
        self._text = ""
        self._inflight = 0
        # What the phrase's log line reports: whether, and how soon, the phone had words to show.
        self._started = time.monotonic()
        self._heard_bytes = 0
        self._partials = 0
        self._first_partial_s: float | None = None
        self._calls = 0
        self._slowest_s = 0.0
        self._pump = asyncio.create_task(self._run())

    def push(self, pcm: bytes) -> None:
        if self._failed:
            return
        self._pending += pcm
        self._heard_bytes += len(pcm)
        if len(self._pending) >= MIN_SEND_BYTES:
            self._wake.set()

    async def finish(self) -> str | None:
        behind = (len(self._pending) + self._inflight) / BYTES_PER_S
        if behind > MAX_BEHIND_S:
            # A model this far behind the speaker would make the phrase's words wait for all of
            # it; the batch engine hears the whole phrase in a fraction of that.
            log.info("dictate.live_behind", seconds=round(behind, 1))
            phone_trail.box_note("dictate.live_behind", seconds=round(behind, 1))
            self._report(None)
            await self.abandon()
            return None
        self._ending = True
        self._wake.set()
        try:
            words = await asyncio.wait_for(asyncio.shield(self._pump), FINISH_S)
            self._report(words)
            return words
        except TimeoutError:
            log.info("dictate.live_slow_end", waited_s=FINISH_S)
            phone_trail.box_note("dictate.live_slow_end", waited_s=FINISH_S)
            self._report(None)
            await self.abandon()
            return None
        except asyncio.CancelledError:
            await asyncio.shield(self.abandon())
            raise
        finally:
            await self._client.aclose()

    async def abandon(self) -> None:
        self._ending = True
        self._failed = True
        # Not waited out: a call in flight is what made it worth abandoning. Waited on with
        # `wait`, which neither raises the pump's own cancel nor swallows one of the caller's.
        self._pump.cancel()
        await asyncio.wait({self._pump})
        if self._id is not None:
            with contextlib.suppress(Exception):
                # Short: the phrase's words wait behind it, and tts-stt reaps the session anyway.
                await self._client.delete(f"{self._base}/{self._id}", timeout=DELETE_TIMEOUT_S)
            self._id = None
        await self._client.aclose()

    async def _run(self) -> str | None:
        try:
            resp = await self._client.post(self._base)
            resp.raise_for_status()
            self._id = str(resp.json()["id"])
            while True:
                if not self._ending and len(self._pending) < MIN_SEND_BYTES:
                    self._wake.clear()
                    await self._wake.wait()
                if self._failed:
                    return None
                chunk = bytes(self._pending)
                self._pending.clear()
                if self._ending:
                    final = await self._send(f"{self._base}/{self._id}/end", chunk)
                    self._id = None
                    return final
                self._inflight = len(chunk)
                self._publish(await self._send(f"{self._base}/{self._id}", chunk))
                self._inflight = 0
        except Exception as exc:  # noqa: BLE001 — any fault reads the same: batch takes the phrase
            log.warning("dictate.live_failed", error=repr(exc))
            phone_trail.box_note("dictate.live_failed", error=type(exc).__name__)
            self._failed = True
            return None

    async def _send(self, url: str, pcm: bytes) -> str:
        began = time.monotonic()
        resp = await self._client.post(
            url, content=pcm, headers={"Content-Type": "application/octet-stream"}
        )
        resp.raise_for_status()
        self._calls += 1
        self._slowest_s = max(self._slowest_s, time.monotonic() - began)
        return str(resp.json()["text"])

    def _publish(self, text: str) -> None:
        if text and text != self._text:
            self._text = text
            self._partials += 1
            if self._first_partial_s is None:
                self._first_partial_s = time.monotonic() - self._started
            self._channel.put({"n": self._n, "text": text})

    def _report(self, words: str | None) -> None:
        # One line a phrase, so a listening that showed no live words can be told apart: none
        # made (model slow or silent), or made with no phone reading the stream (readers 0).
        timings = {
            "n": self._n,
            "ok": words is not None,
            "audio_s": round(self._heard_bytes / BYTES_PER_S, 2),
            "partials": self._partials,
            "first_partial_s": None
            if self._first_partial_s is None
            else round(self._first_partial_s, 2),
            "calls": self._calls,
            "slowest_call_s": round(self._slowest_s, 2),
            "readers": self._channel.readers,
            "took_s": round(time.monotonic() - self._started, 2),
        }
        log.info("dictate.live_phrase", **timings)
        # Beside the phone's own lines, and kept through a box update (jbrain.phone_trail).
        phone_trail.box_note("dictate.live_phrase", **timings)


def done(channel: Channel, n: int) -> None:
    """The phrase has its final words: the phone stops showing it as live."""
    channel.put({"n": n, "done": True})


_warming: set[asyncio.Task[None]] = set()


def warm_soon(tts_url: str) -> None:
    """[warm] in the background, held so the task is not collected mid-way."""
    task = asyncio.create_task(warm(tts_url))
    _warming.add(task)
    task.add_done_callback(_warming.discard)


async def warm(tts_url: str, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Loads the live model ahead of the first phrase (a cold load is seconds): a listening has
    just begun, and its first words should not wait for it."""
    base = f"{tts_url.rstrip('/')}/stt/live"
    async with httpx.AsyncClient(timeout=CALL_TIMEOUT_S, transport=transport) as client:
        try:
            resp = await client.post(base)
            resp.raise_for_status()
            await client.delete(f"{base}/{resp.json()['id']}")
        except Exception as exc:  # noqa: BLE001 — the first phrase loads it instead
            log.info("dictate.live_warm_failed", error=repr(exc))
