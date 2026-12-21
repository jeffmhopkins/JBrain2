"""The `pysandbox` sidecar: Python code in, stdout + final value + error out.

**Why this is a container and not a function.** `docs/reference/ASSISTANT.md` refuses code
execution *in the agent*, and `docs/proposed/JERV_CONTEXT_BUDGET_PLAN.md` §5 rejected an
in-process Python tool on two specific costs: CLAUDE.md #2 (an exec tool is a
by-construction hole in the storage abstraction) and #10 (its failure modes are
undebuggable without a terminal). Neither cost is paid here, because the executing code
never runs inside the api. It runs in a container that holds no owner data, has no
database credentials, no blob volume and no route off the box — the same shape
`docs/archive/JCODE_PLAN.md` settled for the coding sandbox, and the same relationship the
api has with `htmlrender` and ComfyUI. The api makes an HTTP call; the blast radius is this
image.

**What the api may send, and what it may never send.** Code, a timeout and, when the model
asks, the chat's pad files: text the model itself wrote into the pad, which reaches the
scratch directory as files and leaves with it; tracks it names (`audio/`), WAVs the api
decoded from music the box rendered; and artifacts of the chat it names (`artifacts/`): the
pictures, tracks and videos the box made and the files uploaded into that chat, read under
the chat's own scope, so a domain the chat cannot see stays out. Never owner content from
beyond what the chat already holds: a note body, a lab result, a location fix or an email the
chat never had is not something to paste into a sandbox, and the handler is written so it
cannot. The sandbox has no way to fetch anything itself.

**One process per call, and it is killed, not asked to stop.** Each request gets a fresh
scratch directory under the tmpfs, a child started in its own session with rlimits applied
before exec, and a wall-clock deadline. On a timeout the whole process GROUP is killed —
`SIGKILL`, not `SIGTERM` — because a snippet that has wedged the interpreter cannot be
relied on to run a signal handler. The scratch directory goes with it.

**Concurrency is capped.** A semaphore bounds how many children can exist at once, so a
model that fires five `run_python` calls in one turn cannot take the box's memory with it.
Past the cap the request waits, and past the queue deadline it is refused with a message
the model can act on.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ctypes
import json
import os
import re
import resource
import shutil
import signal
import stat
import sys
import tempfile
import time
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel, Field

RUNNER = str(Path(__file__).parent / "runner.py")

# Wall clock. The api sends its own, clamped to MAX_TIMEOUT_SECONDS here so a caller cannot
# talk the sandbox into holding a slot indefinitely.
DEFAULT_TIMEOUT_SECONDS = float(os.environ.get("PYSANDBOX_TIMEOUT_SECONDS", "10"))
MAX_TIMEOUT_SECONDS = float(os.environ.get("PYSANDBOX_MAX_TIMEOUT_SECONDS", "60"))

# Address space per child. Deliberately well under the container's own `mem_limit`: hitting
# this raises MemoryError inside the child, which the model sees as an error it can fix,
# whereas hitting the container limit is an OOM kill that reads as an unexplained crash.
MEMORY_LIMIT_MB = int(os.environ.get("PYSANDBOX_MEMORY_LIMIT_MB", "1024"))
# numpy's BLAS and OpenCV start a thread per core at import, and every thread counts against
# RLIMIT_NPROC: one thread each keeps a snippet inside PROCESS_LIMIT on a many-core box.
_ONE_THREAD = {
    name: "1"
    for name in (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "OPENCV_FOR_THREADS_NUM",
        # OpenCV's FFmpeg decoder threads apart from its own pool: without it a video decode
        # past the process limit opens nothing and reads as an empty video.
        "OPENCV_FFMPEG_THREADS",
    )
}
# CPU seconds — the backstop for the case the wall clock cannot cover, a child that has
# somehow escaped the parent's supervision. Sized above the wall clock so the wall clock is
# normally what fires and the error message is the specific one.
CPU_LIMIT_SECONDS = int(MAX_TIMEOUT_SECONDS) + 5
# A child may not write a file larger than this into its scratch directory — the tmpfs is
# RAM, so an unbounded write is a memory exhaustion by another name.
FILE_SIZE_LIMIT_MB = 32
# Enough for a thread or two; far short of a fork bomb.
PROCESS_LIMIT = 16

MAX_CODE_BYTES = 128_000
MAX_CONCURRENT = int(os.environ.get("PYSANDBOX_MAX_CONCURRENT", "4"))
# How long a call waits for a slot before giving up. Short on purpose: a model that is told
# "busy, try again" recovers, and one left hanging burns the whole turn's wall clock.
QUEUE_TIMEOUT_SECONDS = 5.0

app = FastAPI()


def undumpable() -> bool:
    """Make this server process undumpable, so a snippet (the same uid) cannot ptrace it or
    write its /proc/<pid>/mem: the server holds every pad run's files in memory and the sweep
    spares it. The flag is the server's alone; its children exec and get their own."""
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        return libc.prctl(4, 0, 0, 0, 0) == 0  # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        return False


_slots = asyncio.Semaphore(MAX_CONCURRENT)


# The chat's pad files a run may be handed (`files`), each landing in the scratch directory
# under its own plain name, and what comes back: a file the code wrote or changed there.
# Mirrors `jbrain.models.pad`: no folders, so a name can never point outside the scratch. A
# desk file (`desk/x` in the pad) comes flat as `desk~x`, so the desk needs no folder either.
PAD_NAME = re.compile(r"(?:desk~)?[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# Earlier versions the code asked for, as `versions/<name>@<n>`: there to read and copy from,
# never read back, since only the top level of the scratch returns to the pad.
VERSION_NAME = re.compile(r"(?:desk~)?[A-Za-z0-9][A-Za-z0-9._-]{0,63}@[0-9]{1,6}")
# A run handed a chat's pad holds the box alone. The runner's own guards are a convenience,
# not a wall (a snippet can fork past them and outlive its run), so a run with pad files
# waits for every slot, and when the sweep is on (the image sets it) every other process
# of this uid is killed before the files land and after the run ends: no other run, and
# nothing an earlier one left behind, can read the files or rewrite them before they go
# back. Off outside the container, where this uid is the developer's own.
SWEEP = os.environ.get("PYSANDBOX_SWEEP") == "1"
if SWEEP:
    undumpable()
PAD_QUEUE_TIMEOUT_SECONDS = 30.0
_pad_lock = asyncio.Lock()
# A chat's pad (24 files) and its desk (16), mirroring `jbrain.models.pad`.
MAX_PAD_FILES = 40
MAX_PAD_FILE_BYTES = 1_000_000
# Files the api put in for `run_python`, by folder: `audio/` the tracks it decoded to 16-bit
# mono WAV, `artifacts/` the chat's artifacts as stored (pictures, tracks, videos, uploads).
# Bytes the api read under the owner's own scope, never fetched by the code. One cap on the
# lot, in files and bytes.
MAX_INPUT_FILES = 16
MAX_INPUT_BYTES = 64_000_000
INPUT_NAMES = {
    "audio": re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.wav"),
    "artifacts": re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}(\.[A-Za-z0-9]{1,8})?"),
}


class RunRequest(BaseModel):
    code: str
    timeout_seconds: float = Field(default=DEFAULT_TIMEOUT_SECONDS, gt=0)
    files: dict[str, str] | None = None
    versions: dict[str, str] | None = None
    # name -> base64, by the folder they land in (INPUT_NAMES).
    audio: dict[str, str] | None = None
    artifacts: dict[str, str] | None = None


class RunResponse(BaseModel):
    """The shape every caller gets, including the failures. `ok` is whether the code ran to
    completion — not whether it did what the model wanted — and `error` is one readable line
    whenever it did not."""

    ok: bool = False
    stdout: str = ""
    stderr: str = ""
    result: str | None = None
    error: str | None = None
    truncated: bool = False
    duration_ms: int = 0
    # Only when the request carried `files`: the ones the code made or changed, by name.
    files: dict[str, str] | None = None


def _apply_limits() -> None:
    """Runs in the forked child, between fork and exec.

    `setsid` first: it is what makes the child a process group of its own, so a timeout can
    kill everything it spawned rather than just the one pid the parent knows about. The
    rlimits after it are inherited through the exec, so they bind the real interpreter and
    not this transient moment."""
    os.setsid()
    limits = [
        (resource.RLIMIT_AS, MEMORY_LIMIT_MB * 1024 * 1024),
        (resource.RLIMIT_CPU, CPU_LIMIT_SECONDS),
        (resource.RLIMIT_FSIZE, FILE_SIZE_LIMIT_MB * 1024 * 1024),
        (resource.RLIMIT_NPROC, PROCESS_LIMIT),
        (resource.RLIMIT_CORE, 0),
    ]
    for which, value in limits:
        resource.setrlimit(which, (value, value))


async def _kill_group(process: asyncio.subprocess.Process) -> None:
    """SIGKILL the child's whole process group. Not SIGTERM: a snippet that has wedged the
    interpreter — the exact case a timeout catches — cannot be relied on to run a handler,
    and a sandbox that asks nicely is one that leaks processes."""
    try:
        # The child is its group's leader (`setsid`), so its pid IS the group id, which holds
        # after the child itself is reaped and `getpgid` would no longer find it.
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass  # already gone
    try:
        await asyncio.wait_for(process.wait(), timeout=5)
    except TimeoutError:
        pass


@app.post("/run", response_model=RunResponse)
async def run(request: RunRequest) -> RunResponse:
    if not request.code.strip():
        return RunResponse(error="ValueError: no code to run")
    if len(request.code.encode("utf-8")) > MAX_CODE_BYTES:
        return RunResponse(
            error=f"ValueError: that snippet is too long (limit {MAX_CODE_BYTES // 1000}KB)"
        )
    if (refused := _refuse_files(request.files) or _refuse_versions(request.versions)) is not None:
        return RunResponse(error=refused)
    sent = _inputs_of(request)
    if (refused := _refuse_inputs(sent)) is not None:
        return RunResponse(error=refused)
    timeout = min(request.timeout_seconds, MAX_TIMEOUT_SECONDS)
    alone = request.files is not None or bool(request.versions) or bool(sent)
    held = await _take_slots(MAX_CONCURRENT if alone else 1)
    if held == 0:
        return RunResponse(error="BusyError: the sandbox is busy — try again in a moment")
    try:
        # Decoded only once the slots are held: queued runs keep their base64, not a copy.
        inputs = _decoded_inputs(sent)
        if isinstance(inputs, str):
            return RunResponse(error=inputs)
        return await _execute(request.code, timeout, request.files, request.versions, inputs)
    finally:
        for _ in range(held):
            _slots.release()


async def _take_slots(count: int) -> int:
    """`count` slots, or none. All of them for a pad run, taken under one lock so two pad
    runs never each hold half."""
    if count == 1:
        try:
            await asyncio.wait_for(_slots.acquire(), timeout=QUEUE_TIMEOUT_SECONDS)
        except TimeoutError:
            return 0
        return 1
    held = 0
    try:
        async with asyncio.timeout(PAD_QUEUE_TIMEOUT_SECONDS), _pad_lock:
            while held < count:
                await _slots.acquire()
                held += 1
    except TimeoutError:
        for _ in range(held):
            _slots.release()
        return 0
    return held


def _ancestors(pid: int, proc: str = "/proc") -> set[int]:
    seen: set[int] = set()
    while pid > 0 and pid not in seen:
        seen.add(pid)
        try:
            stat = Path(proc, str(pid), "stat").read_text()
        except OSError:
            break
        pid = int(stat.rsplit(")", 1)[1].split()[1])
    return seen


def _strays(proc: str, keep: set[int]) -> list[int]:
    uid = str(os.getuid())
    found: list[int] = []
    for entry in os.listdir(proc):
        if not entry.isdigit() or int(entry) in keep:
            continue
        try:
            status = Path(proc, entry, "status").read_text()
        except OSError:
            continue
        lines = status.splitlines()
        # A zombie runs nothing and reads nothing; it waits for pid 1 to reap it.
        if any(ln.startswith("State:") and "Z" in ln.split()[1:2] for ln in lines):
            continue
        line = next((ln for ln in lines if ln.startswith("Uid:")), "")
        if uid in line.split()[1:2]:
            found.append(int(entry))
    return found


SWEEP_PASSES = 20


def sweep(proc: str = "/proc", kill=os.kill) -> int:  # type: ignore[no-untyped-def]
    """SIGKILL every process of this uid but the server and its ancestors: what a run left
    running, a healthcheck at worst (it is retried). How many passes it took; the last finds
    none.

    One pass over a listing can be outrun by a process that keeps forking (each pid gone
    before its kill lands, its child never listed), so it repeats until a scan comes back
    empty. When the server is pid 1 or its only ancestor is (the container, CMD in exec form),
    a pass is kill(-1): the kernel signals every process it may at once, under the task-list
    lock, so a fork in flight cannot slip between listing and killing."""
    keep = _ancestors(os.getpid(), proc)
    at_once = keep <= {1, os.getpid()}
    for passes in range(SWEEP_PASSES):
        strays = _strays(proc, keep)
        if not strays:
            return passes
        targets = [-1] if at_once else strays
        for pid in targets:
            try:
                kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    return SWEEP_PASSES


def _clear_tmp() -> None:
    """Everything in the temp folder, before a pad run makes its scratch and after it ends: a
    folder a run left there is a place to stash what it read for a later run to print."""
    root = tempfile.gettempdir()
    for entry in os.listdir(root):
        path = os.path.join(root, entry)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)
        else:
            with contextlib.suppress(OSError):
                os.unlink(path)


def _refuse_files(files: dict[str, str] | None) -> str | None:
    if not files:
        return None
    if len(files) > MAX_PAD_FILES:
        return f"ValueError: at most {MAX_PAD_FILES} files"
    for name, text in files.items():
        if not PAD_NAME.fullmatch(name) or name in ("versions", *INPUT_NAMES):
            return f"ValueError: {name!r} is not a plain file name"
        if len(text.encode("utf-8")) > MAX_PAD_FILE_BYTES:
            return f"ValueError: {name} is over {MAX_PAD_FILE_BYTES // 1_000_000} MB"
    return None


def _inputs_of(request: RunRequest) -> dict[str, dict[str, str]]:
    return {
        folder: names
        for folder, names in (("audio", request.audio), ("artifacts", request.artifacts))
        if names
    }


def _refuse_inputs(inputs: dict[str, dict[str, str]]) -> str | None:
    """Why the input files are refused, checked on their names and base64 length alone."""
    names = [(folder, name) for folder, files in inputs.items() for name in files]
    if len(names) > MAX_INPUT_FILES:
        return f"ValueError: at most {MAX_INPUT_FILES} input files"
    for folder, name in names:
        if not INPUT_NAMES[folder].fullmatch(name):
            return f"ValueError: {name!r} is not a file name {folder}/ takes"
    size = sum(len(v) for files in inputs.values() for v in files.values()) * 3 // 4
    if size > MAX_INPUT_BYTES:
        return f"ValueError: the input files are over {MAX_INPUT_BYTES // 1_000_000} MB in all"
    return None


def _decoded_inputs(inputs: dict[str, dict[str, str]]) -> dict[str, dict[str, bytes]] | str:
    """The input files as bytes by folder, or the one line saying why they are refused."""
    if (refused := _refuse_inputs(inputs)) is not None:
        return refused
    out: dict[str, dict[str, bytes]] = {}
    for folder, files in inputs.items():
        for name, data in files.items():
            try:
                out.setdefault(folder, {})[name] = base64.b64decode(data, validate=True)
            except ValueError:
                return f"ValueError: {name} is not base64"
    if sum(len(b) for files in out.values() for b in files.values()) > MAX_INPUT_BYTES:
        return f"ValueError: the input files are over {MAX_INPUT_BYTES // 1_000_000} MB in all"
    return out


def _refuse_versions(versions: dict[str, str] | None) -> str | None:
    if not versions:
        return None
    if len(versions) > MAX_PAD_FILES:
        return f"ValueError: at most {MAX_PAD_FILES} versions"
    for name, text in versions.items():
        if not VERSION_NAME.fullmatch(name):
            return f"ValueError: {name!r} is not a file@version name"
        if len(text.encode("utf-8")) > MAX_PAD_FILE_BYTES:
            return f"ValueError: {name} is over {MAX_PAD_FILE_BYTES // 1_000_000} MB"
    return None


def _changed_files(scratch: str, sent: dict[str, str]) -> dict[str, str]:
    """The plain-named text files in the scratch directory that the code made or changed.
    Anything else it left there (a folder, a link, a binary, an oversized file) stays behind
    with the scratch: the pad holds text. Opened without following a link and checked on the
    open descriptor, so nothing swapped in between the check and the read is read."""
    changed: dict[str, str] = {}
    for name in sorted(os.listdir(scratch)):
        if not PAD_NAME.fullmatch(name):
            continue
        text = _read_plain(os.path.join(scratch, name))
        if text is not None and sent.get(name) != text:
            changed[name] = text
        if len(changed) >= MAX_PAD_FILES:
            break
    return changed


def _read_plain(path: str) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_PAD_FILE_BYTES:
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as handle:
        try:
            # Bytes as written: a file's \r\n must not read back as \n and look changed.
            return handle.read(MAX_PAD_FILE_BYTES + 1).decode("utf-8")
        except UnicodeDecodeError:
            return None


async def _execute(
    code: str,
    timeout: float,
    files: dict[str, str] | None = None,
    versions: dict[str, str] | None = None,
    inputs: dict[str, dict[str, bytes]] | None = None,
) -> RunResponse:
    started = time.monotonic()
    pad = files is not None or bool(versions) or bool(inputs)
    # Swept and cleared before the scratch exists: a stray still alive when it was made could
    # plant a link in it, named like a pad file, for the files to be written through.
    if pad and SWEEP:
        sweep()
        _clear_tmp()
    scratch = tempfile.mkdtemp(prefix="run-", dir=tempfile.gettempdir())
    # Outside the scratch directory the child's filesystem guard confines the code to, so a
    # snippet cannot overwrite the envelope that reports on it.
    result_path = f"{scratch}.json"
    try:
        _place(scratch, files, versions, inputs)
        process = await asyncio.create_subprocess_exec(
            # -I: isolated mode — no user site-packages, no PYTHON* environment, no cwd on
            # sys.path. The last of those matters most: without it a file the snippet wrote
            # into its own scratch directory could shadow a stdlib module on the next call.
            sys.executable,
            "-I",
            RUNNER,
            scratch,
            result_path,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
            cwd=scratch,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": scratch, **_ONE_THREAD},
            preexec_fn=_apply_limits,  # noqa: PLW1509 — the point is that it runs pre-exec
        )
        try:
            await asyncio.wait_for(process.communicate(code.encode("utf-8")), timeout=timeout)
        except TimeoutError:
            response = RunResponse(
                error=f"TimeoutError: the code ran longer than {timeout:g}s and was stopped",
                duration_ms=_elapsed(started),
            )
        else:
            response = _read_result(result_path, process.returncode, started)
        # Whatever the run started goes with it, on a clean exit too, before its files are
        # read back: nothing it left running can change them after they are read.
        await _kill_group(process)
        if pad and SWEEP:
            sweep()
        if files is not None:
            # What it wrote before a timeout or an error is work too.
            response.files = _changed_files(scratch, files)
        return response
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        Path(result_path).unlink(missing_ok=True)
        if pad and SWEEP:
            # After as well as before: a run handed a chat's uploads could copy them anywhere
            # in /tmp (layer 3 never covered `io.open`), where the next plain run, which
            # clears nothing, would find them.
            sweep()
            _clear_tmp()


def _place(
    scratch: str,
    files: dict[str, str] | None,
    versions: dict[str, str] | None,
    inputs: dict[str, dict[str, bytes]] | None = None,
) -> None:
    for name, text in (files or {}).items():
        Path(scratch, name).write_bytes(text.encode("utf-8"))
    if versions:
        # `versions` is not a name a pad file may take (jbrain.models.pad), so this folder
        # never meets one.
        Path(scratch, "versions").mkdir(exist_ok=True)
        for name, text in versions.items():
            Path(scratch, "versions", name).write_bytes(text.encode("utf-8"))
    for folder, named in (inputs or {}).items():
        # A folder, so `_changed_files` (plain names only) never reads an input back.
        Path(scratch, folder).mkdir(exist_ok=True)
        for name, data in named.items():
            Path(scratch, folder, name).write_bytes(data)


def _read_result(result_path: str, returncode: int | None, started: float) -> RunResponse:
    """Turn the child's envelope into a response — or, when there is no envelope, say why.

    A missing file means the child died before it could write one, which is the shape of
    every limit that kills rather than raises (the OOM killer, RLIMIT_CPU's SIGXCPU, a
    segfault). `returncode` is what distinguishes them, and the model is told the cause in
    its own terms rather than being handed a signal number."""
    try:
        payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return RunResponse(error=_died(returncode), duration_ms=_elapsed(started))
    return RunResponse(**payload, duration_ms=_elapsed(started))


def _died(returncode: int | None) -> str:
    if returncode == -signal.SIGKILL:
        return f"MemoryError: the code was stopped for using too much memory ({MEMORY_LIMIT_MB}MB limit)"
    if returncode == -signal.SIGXCPU:
        return "TimeoutError: the code used too much CPU time and was stopped"
    if returncode == -signal.SIGSEGV:
        return "RuntimeError: the code crashed the interpreter"
    return "RuntimeError: the code stopped unexpectedly and produced no result"


def _elapsed(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}
