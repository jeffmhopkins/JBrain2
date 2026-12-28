"""Cast a spoken briefing to a TV (owner, 2026-12-28: "these news reports I can just cast it to a
TV, or request the agent cast it to a TV").

The phone reads a report aloud a sentence at a time; a TV can't, since the Default Media Receiver
only plays a file. So the box reads the whole report in the owner's read-aloud voice, holds one
screen per story under its words, and casts the result as one clip (`CastService.play`). The
stories split as the phone's drive-mode player splits them (`frontend/src/agent/reportSections.ts`),
so "story 3 of 8" means the same on both, and each story's start in the clip (`chapters`) is what
Prev and Next seek to.

Reading 20 minutes aloud takes the box minutes, so a cast is a `Job` that runs in the background
and is read back by id. The last few clips are kept on disk by the report's hash, so casting the
same briefing again (another TV, after a stop) starts at once. Everything is in memory: after a
restart a job is gone, and a cast already up still plays and stops as any clip does.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import shutil
import tempfile
import uuid
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import structlog

from jbrain.cast import clip as K
from jbrain.cast import frame as F
from jbrain.cast.screens import UP
from jbrain.cast.service import TITLE_MAX, CastRefused, CastService, CastView
from jbrain.media import probe_duration_s
from jbrain.plaintext import speakable

log = structlog.get_logger()

Speak = Callable[[str], Awaitable[bytes]]
#: Draws story `k` of `stories` as the TV's 1920x1080 PNG.
Slide = Callable[[str, "list[Story]", int], bytes]

#: Under the TTS's comfortable request size: a sentence or a few, never cut mid-word.
CHUNK_CHARS = 400
#: A beat between stories, so one doesn't run into the next.
GAP_S = 1.2
#: Renders in flight at once: the phone's read-aloud prefetches about this many.
SPEAK_PARALLEL = 2
#: Clips kept for a re-cast; each is a few tens of MB.
KEEP_CLIPS = 3
JOBS_KEPT = 32
#: A still per story needs few frames; a keyframe every two seconds keeps a seek to a story's
#: start landing on it.
FPS = 5
GOP = 10
#: Refused before any reading when the words alone clearly run past what a TV plays: the
#: phone player's pace, with room for a voice that reads faster.
_WORDS_PER_S = 2.6
_TOO_LONG_MARGIN = 1.25
#: Far more than any briefing has (the daily one runs to about ten); a report of hundreds of
#: one-line "stories" would be hundreds of voice calls and an encode of as many inputs.
MAX_STORIES = 60
#: Builds at once, box-wide: each one keeps the TTS busy, which the phone's read-aloud and
#: announcements share. Another waits its turn.
BUILDS_AT_ONCE = 1

State = Literal["speaking", "making", "casting", "cast", "failed"]

_HEADING = re.compile(r"^\s{0,3}#{1,2}\s+(.*?)\s*#*\s*$")
_SOURCES = re.compile(r"^(?:sources|references|citations)\b", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")


@dataclass(frozen=True)
class Story:
    """One story of a report: its heading ("" for an untitled lead) and its words as spoken."""

    title: str
    words: str


def _clean_title(raw: str) -> str:
    return (
        re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", raw)
        .replace("*", "")
        .replace("_", "")
        .replace("`", "")
        .strip()
    )


def stories(report_md: str) -> list[Story]:
    """The report's stories: each level-1/2 heading opens one, text before the first is a lead,
    and nothing from a Sources heading on is spoken (`reportSections.ts`)."""
    parts: list[tuple[str, list[str]]] = [("", [])]
    for line in (report_md or "").splitlines():
        m = _HEADING.match(line)
        if m:
            title = _clean_title(m.group(1))
            if _SOURCES.match(title):
                break
            parts.append((title, []))
        else:
            parts[-1][1].append(line)
    out: list[Story] = []
    for title, lines in parts:
        words = speakable("\n".join(lines))
        if words:
            out.append(Story(title, words))
    return out


def chunks(words: str, limit: int = CHUNK_CHARS) -> list[str]:
    """`words` as TTS requests of at most `limit` characters, split between sentences, or
    between words for a sentence longer than that."""
    out: list[str] = []
    cur = ""
    for sentence in _SENTENCE.split(words.strip()):
        pieces = [sentence]
        if len(sentence) > limit:
            pieces, line = [], ""
            for w in sentence.split():
                if line and len(line) + 1 + len(w) > limit:
                    pieces.append(line)
                    line = w
                else:
                    line = f"{line} {w}".strip()
            pieces.append(line)
        for p in pieces:
            if cur and len(cur) + 1 + len(p) > limit:
                out.append(cur)
                cur = p
            else:
                cur = f"{cur} {p}".strip()
    if cur:
        out.append(cur)
    return out


def default_slide(title: str, all_stories: list[Story], k: int) -> bytes:
    """The rundown frame (docs/mocks/briefing-tv/c-rundown.html): this story's heading over
    its opening words, every story down the side."""
    story = all_stories[k]
    return F.rundown(
        title,
        f"Story {k + 1} of {len(all_stories)}",
        story.title or "Intro",
        story.words[:700],
        [s.title or "Intro" for s in all_stories],
        k,
    )


@dataclass(frozen=True)
class Built:
    path: Path
    seconds: float
    #: Each story's start in the clip, in seconds.
    chapters: list[float]
    titles: list[str]
    poster: bytes


@dataclass
class Job:
    id: str
    title: str
    tv_id: str
    sender: str
    started_at: datetime
    state: State = "speaking"
    #: Stories read aloud so far, of `total`.
    done: int = 0
    total: int = 0
    titles: list[str] = field(default_factory=list)
    chapters: list[float] = field(default_factory=list)
    seconds: float = 0.0
    notice_id: str | None = None
    #: How the TV took it once cast ("shown", "woke", "skipped", "failed"), or why it failed.
    outcome: str = ""
    why: str = ""


class BriefingCasts:
    """One instance on `app.state.briefing_casts`."""

    def __init__(
        self,
        casts: CastService,
        speak: Speak,
        *,
        slide: Slide = default_slide,
        root: Path | None = None,
    ) -> None:
        self._casts = casts
        self._speak = speak
        self.slide = slide
        # Its own folder, emptied now: clips and builds a restart cut short are never reused.
        self._root = root or Path(tempfile.gettempdir()) / "jbrain-briefings"
        shutil.rmtree(self._root, ignore_errors=True)
        self._root.mkdir(parents=True, exist_ok=True)
        self._turn = asyncio.Semaphore(BUILDS_AT_ONCE)
        self._jobs: OrderedDict[str, Job] = OrderedDict()
        self._built: OrderedDict[str, Built] = OrderedDict()
        #: One build per report at a time: a second cast of it waits on the first's.
        self._building: dict[str, asyncio.Task[Built]] = {}
        #: The jobs waiting on each build, so every one shows its progress.
        self._waiting: dict[str, list[Job]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        #: Clips a cast is streaming to the sidecar now: never removed under it.
        self._using: dict[Path, int] = {}

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        """Call off a cast still being made: it never goes to the TV (the clip is still kept,
        so casting it again starts at once). One already cast is stopped as any cast is."""
        job = self._jobs.get(job_id)
        if job is not None and job.state not in ("cast", "failed"):
            job.state, job.why = "failed", "cancelled"
        return job

    def for_notice(self, notice_id: str) -> Job | None:
        """The briefing a cast notice is, for its stories' starts."""
        return next((j for j in self._jobs.values() if j.notice_id == notice_id), None)

    def start(self, *, report_md: str, title: str, tv_id: str, sender: str) -> Job:
        """Begin casting `report_md` to `tv_id`; the job is read back with `get`."""
        found = stories(report_md)
        if not found:
            raise CastRefused("nothing_to_say")
        if len(found) > MAX_STORIES:
            raise CastRefused("too_many_stories", max_stories=MAX_STORIES)
        guess = sum(len(s.words.split()) for s in found) / _WORDS_PER_S + GAP_S * len(found)
        if guess > K.MAX_SECONDS * _TOO_LONG_MARGIN:
            raise CastRefused("too_long", seconds=round(guess), max_seconds=K.MAX_SECONDS)
        title = (title.strip() or "News briefing").encode()[:TITLE_MAX].decode(errors="ignore")
        job = Job(
            id=str(uuid.uuid4()),
            title=title,
            tv_id=tv_id,
            sender=sender,
            started_at=datetime.now(UTC),
            total=len(found),
            titles=[s.title or "Intro" for s in found],
        )
        self._jobs[job.id] = job
        # Only a settled job is forgotten: one still running stays where it can be followed
        # and called off.
        for old in [k for k, j in self._jobs.items() if j.state in ("cast", "failed")]:
            if len(self._jobs) <= JOBS_KEPT:
                break
            del self._jobs[old]
        task = asyncio.create_task(self._run(job, found, _key(report_md, title)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return job

    async def _run(self, job: Job, found: list[Story], key: str) -> None:
        try:
            built = self._built.get(key)
            if built is None or not built.path.exists():
                waiting = self._waiting.setdefault(key, [])
                waiting.append(job)
                building = self._building.get(key)
                if building is None:
                    building = asyncio.create_task(self._build(job.title, found, waiting))
                    self._building[key] = building

                    def done(t: asyncio.Task[Built]) -> None:
                        self._building.pop(key, None)
                        self._waiting.pop(key, None)
                        if not t.cancelled():
                            t.exception()  # retrieved, so a build nobody awaits logs nothing

                    building.add_done_callback(done)
                built = await asyncio.shield(building)
                self._keep(key, built)
            if job.why == "cancelled":
                return
            job.done, job.chapters, job.seconds = job.total, built.chapters, built.seconds
            job.state = "casting"
            self._using[built.path] = self._using.get(built.path, 0) + 1
            try:
                view = await self._play(job, built)
            finally:
                self._release(built.path)
            if job.why == "cancelled":
                # Called off while it was on its way: take it straight back down.
                await self._casts.stop(view.id, [job.tv_id])
                job.notice_id = view.id
                return
            self._settle(job, view)
        except CastRefused as exc:
            _fail(job, exc.reason)
        except K.ClipError as exc:
            log.warning("cast.briefing_clip_failed", job=job.id, error=str(exc))
            _fail(job, "clip_failed")
        except Exception as exc:  # noqa: BLE001 - a background job: its state is the report
            log.warning("cast.briefing_failed", job=job.id, error=repr(exc))
            _fail(job, getattr(exc, "reason", "") or "unavailable")

    async def _play(self, job: Job, built: Built) -> CastView:
        return await self._casts.play(
            sender=job.sender,
            title=job.title,
            poster=built.poster,
            clip=built.path,
            clip_seconds=built.seconds,
            tv_ids=[job.tv_id],
            # Never in place of anything: minutes may have passed since the TV was picked,
            # and what the box put up since (the door's camera, say) is not ours to cover.
            replace=False,
        )

    def _release(self, path: Path) -> None:
        left = self._using.get(path, 0) - 1
        if left > 0:
            self._using[path] = left
            return
        self._using.pop(path, None)
        if all(b.path != path for b in self._built.values()):
            shutil.rmtree(path.parent, ignore_errors=True)

    @staticmethod
    def _settle(job: Job, view: CastView) -> None:
        job.notice_id = view.id
        tv = next((t for t in view.tvs if t.tv_id == job.tv_id), None)
        job.outcome = tv.outcome if tv else "failed"
        if job.outcome in UP:
            job.state = "cast"
        else:
            job.state, job.why = "failed", (tv.why if tv and tv.why else job.outcome)

    def _keep(self, key: str, built: Built) -> None:
        self._built[key] = built
        self._built.move_to_end(key)
        while len(self._built) > KEEP_CLIPS:
            _, old = self._built.popitem(last=False)
            if old.path not in self._using:
                shutil.rmtree(old.path.parent, ignore_errors=True)

    async def _build(self, title: str, found: list[Story], waiting: list[Job]) -> Built:
        async with self._turn:
            _check_wanted(waiting)
            folder = Path(
                await asyncio.to_thread(tempfile.mkdtemp, prefix="jbrain-brief-", dir=self._root)
            )
            try:
                return await self._make(title, found, folder, waiting)
            except BaseException:
                await asyncio.to_thread(shutil.rmtree, folder, True)
                raise

    async def _make(
        self, title: str, found: list[Story], folder: Path, waiting: list[Job]
    ) -> Built:
        gate = asyncio.Semaphore(SPEAK_PARALLEL)

        async def say(path: Path, words: str) -> None:
            async with gate:
                wav = await self._speak(words)
            await asyncio.to_thread(path.write_bytes, wav)

        voiced: list[Path] = []
        for k, story in enumerate(found):
            _check_wanted(waiting)
            parts = [folder / f"s{k:02d}_{i:03d}.wav" for i in range(len(chunks(story.words)))]
            await asyncio.gather(
                *(say(p, w) for p, w in zip(parts, chunks(story.words), strict=True))
            )
            voiced.append(await _story_track(parts, folder / f"s{k:02d}.wav", lead=k == 0))
            for job in waiting:
                job.done = k + 1
        for job in waiting:
            if job.state == "speaking":
                job.state = "making"
        lengths: list[float] = []
        for track in voiced:
            got = await probe_duration_s(track)
            if got is None:
                raise K.ClipError("a story's sound can't be read")
            # A still runs to its next whole frame and the clip's sound is padded to match, so
            # each story's real length is its sound rounded up to a frame.
            lengths.append(math.ceil(got * FPS - 1e-6) / FPS)
        total = sum(lengths)
        if total > K.MAX_SECONDS:
            raise CastRefused("too_long", seconds=round(total), max_seconds=K.MAX_SECONDS)
        slides: list[Path] = []
        for k in range(len(found)):
            png = await asyncio.to_thread(self.slide, title, found, k)
            path = folder / f"s{k:02d}.png"
            await asyncio.to_thread(path.write_bytes, png)
            slides.append(path)
        out = folder / "briefing.mp4"
        await _encode(slides, voiced, lengths, out)
        chapters, at = [], 0.0
        for k, n in enumerate(lengths):
            # The first story's own start is after the lead-in, where its words begin.
            chapters.append(round(at + (K.LEAD_IN_S if k == 0 else 0.0), 2))
            at += n
        await asyncio.to_thread(_drop_sound, folder)
        poster = await asyncio.to_thread(slides[0].read_bytes)
        return Built(out, total, chapters, [s.title or "Intro" for s in found], poster)


def _check_wanted(waiting: list[Job]) -> None:
    """A build every job waiting on has called off stops reading aloud."""
    if waiting and all(j.why == "cancelled" for j in waiting):
        raise CastRefused("cancelled")


def _fail(job: Job, why: str) -> None:
    """A called-off job stays called off, whatever its build then ran into."""
    job.state = "failed"
    if job.why != "cancelled":
        job.why = why


def _drop_sound(folder: Path) -> None:
    """Only the clip is kept for a re-cast; the pieces it was made from go."""
    for p in folder.glob("*.wav"):
        p.unlink(missing_ok=True)


def _key(report_md: str, title: str) -> str:
    """A kept clip is reused only for the same words under the same top line."""
    return hashlib.sha256(f"{title}\0{report_md}".encode()).hexdigest()


async def _story_track(parts: list[Path], out: Path, *, lead: bool) -> Path:
    """One story's sound: its rendered pieces end to end, then a beat of silence (and, for the
    first, the lead-in that lets the TV's picture come up before the words)."""
    inputs: list[str] = []
    for p in parts:
        inputs += [*K.IN_ARGS, "-i", str(p)]
    joined = "".join(f"[{i}:a]" for i in range(len(parts)))
    tail = f"concat=n={len(parts)}:v=0:a=1,aresample=48000,apad=pad_dur={GAP_S}"
    if lead:
        tail += f",adelay={round(K.LEAD_IN_S * 1000)}:all=1"
    await K.ffmpeg(
        [*inputs, "-filter_complex", f"{joined}{tail}[a]", "-map", "[a]", "-ac", "2", str(out)],
        timeout_s=120.0,
    )
    return out


async def _encode(slides: list[Path], tracks: list[Path], lengths: list[float], out: Path) -> None:
    """Each story's screen held for exactly its sound, end to end, as the one MP4 a TV plays."""
    inputs: list[str] = []
    for slide, length in zip(slides, lengths, strict=True):
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{length:.3f}"]
        inputs += [*K.IN_ARGS, "-i", str(slide)]
    for track in tracks:
        inputs += [*K.IN_ARGS, "-i", str(track)]
    n = len(slides)
    graph = ";".join(f"[{k}:v]{K.SCALE},fps={FPS}[v{k}]" for k in range(n))
    pairs = "".join(f"[v{k}][{n + k}:a]" for k in range(n))
    graph += f";{pairs}concat=n={n}:v=1:a=1[v][a]"
    await K.ffmpeg(
        [
            *inputs,
            "-filter_complex",
            graph,
            "-map",
            "[v]",
            "-map",
            "[a]",
            "-tune",
            "stillimage",
            "-g",
            str(GOP),
            *K.OUT_ARGS,
            str(out),
        ]
    )
