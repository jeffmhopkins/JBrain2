"""jerv's music renders, run beside the turn instead of inside its tool call.

A song holds the render core for minutes, and while `generate_music` waited on it the turn
could do nothing else and nothing could stop it short of the owner's Stop on the whole turn
(owner, 2026-12-21: renders should be "non-blocking and cancelable"). So a chat render starts
here and the tool returns at once with its card: the card follows the render through
`GET /api/music/renders/{id}` and becomes the player, jerv checks on it with `music_status`
and ends it with `stop_music`, and the owner can stop it from the card.

The row's id is chosen before the render starts, so the card, the shelf's `music:<id>` and the
status tool all name the track before it exists. Renders live in this process only, like the
Music launcher's jobs (`music/jobs.py`): a restart forgets one in flight, which dies with
ComfyUI's caller anyway, and a finished one is already its row. A finished entry is kept a
day for the card and the status tool; past that the row answers for it.

A render outlives the turn that started it, as a video does: the turn's Stop, or a builder
stopped, leaves it running, and it is ended by `stop_music` or the card's Stop.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from jbrain.agent.clock import Pending
from jbrain.db.session import SessionContext
from jbrain.image_gen.comfyui import OnProgress
from jbrain.models.music import GeneratedMusic
from jbrain.notify import Notification, NotifyBus, notify_owner

NOTIFY_KIND = "music_ready"
# The render core makes one track at a time; past a few waiting, another is only a longer
# wait for the owner, so the tool says so instead.
MAX_ACTIVE = 4
# A day: long enough that a card reopened later still says how its render ended, rather than
# reading as one a restart lost.
KEEP_FINISHED_S = 86400.0
STOPPED = "the render was stopped before it finished"


class MusicQueueFull(Exception):
    """Too many chat renders are already waiting on the render core."""


@dataclass
class MusicRender:
    id: uuid.UUID
    chat: uuid.UUID
    ctx: SessionContext
    title: str
    notify: bool
    state: str = "rendering"  # rendering | done | failed | stopped
    done: int = 0
    total: int = 0
    label: str = ""
    # A failure in the words the tool would have returned had it waited.
    error: str = ""
    row: GeneratedMusic | None = None
    finished_at: float | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event, repr=False)
    task: asyncio.Task[None] | None = field(default=None, repr=False)


# What a run is handed: the progress callback that feeds the card. It returns the stored row,
# or raises; `failure` turns a raise into the tool's sentence.
Run = Callable[[OnProgress], Awaitable[GeneratedMusic]]
# The stored row under a render's id, if any: a stop that lands as the track is being stored
# can find it already committed, and then the track was made, not stopped.
FindRow = Callable[[SessionContext, uuid.UUID], Awaitable[GeneratedMusic | None]]


class ChatMusicRenders:
    def __init__(
        self,
        *,
        failure: Callable[[Exception], str],
        find_row: FindRow | None = None,
        notify: NotifyBus | None = None,
        max_active: int = MAX_ACTIVE,
        keep_s: float = KEEP_FINISHED_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._failure = failure
        self._find_row = find_row
        self._notify = notify
        self._max_active = max_active
        self._keep_s = keep_s
        self._clock = clock
        self._renders: dict[uuid.UUID, MusicRender] = {}

    def start(
        self,
        ctx: SessionContext,
        run: Run,
        *,
        chat: uuid.UUID,
        row_id: uuid.UUID,
        title: str = "",
        notify: bool = True,
        label: str = "Waiting for the music model",
    ) -> MusicRender:
        self._prune()
        if sum(1 for r in self._renders.values() if r.state == "rendering") >= self._max_active:
            raise MusicQueueFull(
                f"{self._max_active} tracks are already rendering or waiting; start this one"
                " once one is done."
            )
        render = MusicRender(id=row_id, chat=chat, ctx=ctx, title=title, notify=notify, label=label)
        self._renders[row_id] = render
        render.task = asyncio.create_task(self._drive(render, run))
        return render

    def matching(self, prefix: str) -> list[MusicRender]:
        """Every render whose id starts with `prefix`, any chat's: the caller keeps those
        within its reach before it says anything about them."""
        self._prune()
        return [r for k, r in self._renders.items() if str(k).startswith(prefix)]

    def pending_for(self, chat: uuid.UUID) -> list[Pending]:
        """The chat's tracks still rendering, for its `wait` to end on when one lands."""
        return [
            Pending(ended=r.ended, outcome=lambda r=r: _outcome(r))
            for r in self._renders.values()
            if r.chat == chat and r.state == "rendering"
        ]

    def get(self, render_id: uuid.UUID) -> MusicRender | None:
        self._prune()
        return self._renders.get(render_id)

    async def stop(self, render_id: uuid.UUID) -> bool:
        """End a render still running: the render core interrupts the model when its caller is
        cancelled. False when it had already ended, which keeps what it made."""
        render = self._renders.get(render_id)
        if render is None or render.state != "rendering" or render.task is None:
            return False
        render.notify = False
        render.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await render.task
        return render.state == "stopped"

    async def wait(self, render_id: uuid.UUID, timeout_s: float) -> bool:
        render = self._renders.get(render_id)
        if render is None:
            return True
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(render.ended.wait(), timeout=max(0.0, timeout_s))
        return render.ended.is_set()

    async def close(self) -> None:
        tasks = [r.task for r in self._renders.values() if r.task is not None]
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(BaseException):
                await task

    async def _drive(self, render: MusicRender, run: Run) -> None:
        def on_progress(done: int, total: int, _preview: bytes | None) -> None:
            render.done, render.total = done, total
            render.label = ""

        try:
            render.row = await run(on_progress)
            render.state = "done"
        except asyncio.CancelledError:
            render.state, render.error = "stopped", STOPPED
            if self._find_row is not None:
                with contextlib.suppress(Exception):
                    stored = await self._find_row(render.ctx, render.id)
                    if stored is not None:
                        render.state, render.error, render.row = "done", "", stored
        except Exception as exc:  # noqa: BLE001 - a render that dies must not read as running
            # `failure` logs what it can't name and words it generically, so a bug still ends
            # the render rather than leaving the card spinning.
            render.state, render.error = "failed", self._failure(exc)
        finally:
            render.finished_at = self._clock()
            render.ended.set()
        self._announce(render)

    def _announce(self, render: MusicRender) -> None:
        if not render.notify or render.state not in ("done", "failed"):
            return
        named = f": {render.title}" if render.title else ""
        ok = render.state == "done"
        notify_owner(
            self._notify,
            Notification(
                kind=NOTIFY_KIND,
                title=f"Track ready{named}" if ok else f"Track failed{named}",
                body="Your track has finished rendering." if ok else "The render did not finish.",
                ref=str(render.chat),
            ),
        )

    def _prune(self) -> None:
        now = self._clock()
        for key, render in list(self._renders.items()):
            if render.finished_at is not None and now - render.finished_at > self._keep_s:
                del self._renders[key]


def _outcome(render: MusicRender) -> str:
    named = f'"{render.title}" ({str(render.id)[:8]})' if render.title else str(render.id)[:8]
    if render.state == "done":
        return f"the track {named} you started is finished; music_status has it."
    if render.state == "failed":
        return f"the track {named} you started failed: {render.error}"
    return f"the track {named} you started was stopped before it finished."
