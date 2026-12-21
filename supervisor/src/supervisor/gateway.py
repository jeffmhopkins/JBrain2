"""Docker access boundary: nothing outside this module (and its Coder sibling,
coder_docker.py) touches the docker SDK.

The gateway exposes a deliberately fixed command surface (list, restart,
logs, log stream) so the HTTP layer cannot grow into a shell passthrough,
and so tests can substitute a fake without a docker daemon.
"""

from __future__ import annotations

import contextlib
import re
import shlex
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol, cast

from docker.errors import ImageNotFound
from docker.types import LogConfig, Mount

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    import docker
    from docker.models.containers import Container

COMPOSE_PROJECT_LABEL = "com.docker.compose.project"
COMPOSE_SERVICE_LABEL = "com.docker.compose.service"
# "True" on a `docker compose run` container. It carries the SAME service label as the
# long-running container, so a lookup by service alone can land on a transient one-off
# (an update's `run --rm api`, the perplexity job's `run flash-next`) instead of the
# service the caller meant to start, stop or read.
COMPOSE_ONEOFF_LABEL = "com.docker.compose.oneoff"

# Updater one-shots are deliberately OUTSIDE the compose project label so
# stack-wide restarts never touch a running update.
UPDATER_LABEL = "jbrain.updater"
# Export/import one-shots share the updater's detached-container pattern but
# carry their kind as the label value so each has its own status lookup.
ONESHOT_LABEL = "jbrain.oneshot"
# What a one-shot of a shared kind was started for, so a status reader can tell its
# own run from another (an opt-in model's row from the whole-set image download).
TARGET_LABEL = "jbrain.oneshot.target"
# The most of a failed healthcheck's output kept: enough for a traceback's last lines.
HEALTH_LOG_CAP = 600
UPDATER_IMAGE = "docker:cli"
# The container has docker+compose; git arrives via apk (the update needs
# network for `git pull` anyway, so this adds no new failure class).
UPDATE_COMMAND = (
    "apk add --no-cache git >/dev/null 2>&1 && exec sh src/deploy/update-inner.sh"
)
EXPORT_COMMAND = "exec sh src/deploy/export-inner.sh"
# Reset lives here, not in the api: dropping and re-migrating the schema needs
# the superuser role, which RLS does not bind, so the api's least-privilege role
# cannot do it — only a supervisor one-shot running superuser psql + alembic can.
RESET_COMMAND = "exec sh src/deploy/reset-inner.sh"
# Provision runs ONLY the local-model weight sync (download + re-stamp llama-swap +
# restart the gateway) — the tail of an update, WITHOUT git pull or rebuild. It is
# how the PWA's "Download" action installs a model on demand, decoupled from a full
# system update. No `apk add git`: a download-only sync needs no git.
PROVISION_COMMAND = "exec sh src/deploy/local-models-sync.sh"
# The image sibling: sync the ComfyUI weights with the image catalog (prune what it
# retired, download what it names), then bring the profile-gated service up. The PWA's
# "Download image model": without it the weights arrived only with an update, and the
# first update after a catalog change ran the OLD updater script, so not at all
# (CLAUDE.md #10). No build: the ComfyUI image (Dockerfile.comfyui, its ROCm runtime
# patched) is rebuilt by the update; `up` builds it only when the box has none.
# The music service follows the weights (gufo-music-service.sh): a sync that installed
# or removed a gufo-backed model starts or removes it.
GUFO_MUSIC_SERVICE = "sh src/deploy/gufo-music-service.sh"

IMAGE_PROVISION_COMMAND = (
    "sh src/deploy/image-models-sync.sh"
    f"; {GUFO_MUSIC_SERVICE}"
    "; exec docker compose --profile comfyui up -d --force-recreate comfyui"
)


# One opt-in model installed or removed by id (YUE2_MUSIC_PLAN Y0), the per-model
# Download and Remove in Settings. No ComfyUI recreate: an opt-in model is not
# ComfyUI's. The ids are shape-checked at the HTTP layer and shell-quoted here, and the
# sync ignores an id its catalog does not know and refuses to remove a recommended one.
def image_models_target(ids: list[str] | None, *, remove: bool) -> str:
    """The image-provision run's target label: empty for the whole set."""
    if not ids:
        return ""
    return ("remove " if remove else "download ") + " ".join(ids)


def image_models_command(ids: list[str], *, remove: bool) -> str:
    quoted = " ".join(shlex.quote(i) for i in ids)
    flag = "--remove " if remove else ""
    # The service step runs after a failed sync too (a half-done remove may have left no
    # model), and either failing fails the run, so Settings shows the stop.
    return (
        f"rc=0; sh src/deploy/image-models-sync.sh {flag}{quoted} || rc=$?"
        f"; {GUFO_MUSIC_SERVICE} || rc=1; exit $rc"
    )


# Rebuild ONE service: `docker compose build <svc>` then `up -d <svc>` — a targeted
# subset of an update (no git pull, no backup, one service), so a code/Dockerfile change
# already on the box (e.g. a new baked tts-stt voice) lands without a full update.
# The service is shell-quoted here AND validated against the live container set at the
# HTTP layer, so it can't inject; no `apk add git` — a rebuild needs no git.
def _rebuild_command(service: str) -> str:
    return f"exec sh src/deploy/rebuild-inner.sh {shlex.quote(service)}"


# Pull main and rebuild ONE service: the fast path between `rebuild` (applies code
# already on the box, never pulls) and `update` (pulls and rebuilds the world, unloading
# every model on the way). It exists because the sdr sidecar is pure Python behind an
# apt-only image, so a one-line change to a measurement otherwise costs a whole system
# update to try — and the owner has no terminal to shortcut it with (CLAUDE.md #10).
#
# It takes NO REF, exactly as the update does not: the inner script resets to the
# tracked upstream, so a token can ask for what a merged PR already put on `main` and
# nothing else. Same shell-quoting and live-service validation at the HTTP layer.
#
# `apk add git` because this one PULLS — the docker:cli image has no git, which is why
# UPDATE_COMMAND does the same and why `rebuild`, which never pulls, does not.
def _refresh_command(service: str) -> str:
    return (
        "apk add --no-cache git >/dev/null 2>&1 && "
        f"exec sh src/deploy/refresh-inner.sh {shlex.quote(service)}"
    )


# The on-box LLM engines (backend `jbrain.llm.engine.SERVICE`). Never two up: on a
# 128 GB box any two footprints together are a freeze (FLASH_NEXT_ENGINE_PLAN §4d,
# GUFO_ENGINE_PLAN).
ENGINE_SERVICES = ("local-llm", "flash-next", "gufo")
FLASH_NEXT_SERVICE = "flash-next"
# Docker states in which an engine container holds (or is about to re-take) its memory.
# ONE definition, mirrored in backend `jbrain.llm.engine.UP_STATES`,
# deploy/local-engine.sh `_le_running` and the perplexity script below, so no path calls
# an engine "down" that another calls "up". `restarting` counts: a crash-looping engine
# re-allocates on every loop, so it is STOPPED before the other starts, never skipped.
ENGINE_UP_STATES = frozenset({"running", "paused", "restarting", "removing"})


def engine_up(state: str) -> bool:
    return state in ENGINE_UP_STATES


# The WikiText-2 raw test split, baked into the flash-next image at this fixed path
# by deploy/Dockerfile.flash-next, and llama.cpp's perplexity tool by ABSOLUTE path —
# the image's own pinned build, so a base-image binary on PATH never stands in for it.
PERPLEXITY_TEXT = "/opt/jbrain/eval/wiki.test.raw"
PERPLEXITY_BINARY = "/opt/llama.cpp/bin/llama-perplexity"
# Fixed name for the job's model container, so a run killed mid-way (the one-shot
# reaped, the daemon restarted) leaves something the next run can find and remove by
# name rather than a second ~60 GiB process nobody is tracking.
PERPLEXITY_CONTAINER = "jbrain-flash-next-perplexity"
# The flags are FIXED here, never taken from a request: `-ngl 999` is the full offload
# the serving config uses (the shape llama.cpp #29028 crashed on); the engram table
# stays on the CPU because the 26.8 GiB tensor exceeds Vulkan's 4 GiB binding limit;
# `-c 512` is the context the published WikiText-2 references are measured at.
PERPLEXITY_ARGS = ("-ngl", "999", "-ot", "per_layer_token_embd=CPU", "-c", "512")


# Label on a held-box one-shot (perplexity, gufo-probe) naming the engine service it
# stopped and must put
# back ("" for none). Read back by the reaper, because a one-shot killed past its max
# runtime never runs its own EXIT trap.
PERPLEXITY_RESTORE_LABEL = "jbrain.perplexity.restore"
# Without a count the run would walk the whole test split (~560 chunks) — hours on this
# box with the model loaded beside nothing else. Bounded by default, like the request.
PERPLEXITY_DEFAULT_CHUNKS = 100


def _engine_hold_command(project: str, restore: str, tag: str, body: str) -> str:
    """The shell around a job that needs the box to itself: stop every engine, fail
    closed if one is still up, run `body`, and put `restore` back on EXIT.

    It STOPS whichever engine is up first and fails closed if any stop fails or an
    engine is still running afterwards: an idle-looking gateway is not enough (the warm
    keeper or a queued ingest can load a model into it mid-run), and that plus the model
    the job loads is the freeze. The EXIT trap puts `restore` back; a one-shot killed by
    the reaper never runs it, which is why the reaper reads the same value off the
    container's label. `restore` is one of ENGINE_SERVICES or "", chosen by the gateway,
    never by a request; `tag` and `body` are constants of this module.

    The GTT and VRAM in use are printed before and after the stop, so a job can report
    what the engine it displaced held (GUFO_ENGINE_PLAN G0's baseline)."""
    q = shlex.quote
    if restore not in ("", *ENGINE_SERVICES):
        raise ValueError(f"not an engine service: {restore!r}")
    scope = (
        f"--filter {q(f'label={COMPOSE_PROJECT_LABEL}={project}')} "
        f"--filter {q(f'label={COMPOSE_ONEOFF_LABEL}=False')}"
    )
    engines = " ".join(q(s) for s in ENGINE_SERVICES)
    label = q(f"label={COMPOSE_SERVICE_LABEL}=")
    # Every state engine_up() counts, OR'd by docker: a bare `docker ps` lists only
    # what it calls running, and a paused or crash-looping engine still holds memory.
    up = " ".join(f"--filter status={st}" for st in sorted(ENGINE_UP_STATES))
    return f"""set -u
ids() {{ docker ps $1 {scope} --filter {label}"$2"; }}
up_ids() {{ ids "-aq {up}" "$1"; }}
gpu_mem() {{
  for f in /sys/class/drm/card*/device/mem_info_gtt_used \
           /sys/class/drm/card*/device/mem_info_vram_used; do
    [ -r "$f" ] && printf '[{tag}] %s %s=%s\\n' "$1" "${{f##*/}}" "$(cat "$f")"
  done
  return 0
}}
restore_svc={q(restore)}
restore() {{
  if [ -n "$restore_svc" ]; then
    echo "[{tag}] restarting $restore_svc"
    docker start $(ids -aq "$restore_svc") >/dev/null \\
      || echo "[{tag}] could not restart $restore_svc"
  fi
}}
trap restore EXIT
gpu_mem before_stop
for svc in {engines}; do
  running=$(up_ids "$svc")
  if [ -n "$running" ]; then
    echo "[{tag}] stopping $svc for the run"
    docker stop -t 30 $running >/dev/null \\
      || {{ echo "[{tag}] could not stop $svc; not running"; exit 1; }}
  fi
done
for svc in {engines}; do
  if [ -n "$(up_ids "$svc")" ]; then
    echo "[{tag}] $svc is still running; not running beside it"
    exit 1
  fi
done
gpu_mem after_stop
{body}"""


def _perplexity_command(
    project: str, model_path: str, chunks: int | None, restore: str
) -> str:
    """The perplexity one-shot's whole script — a FIXED job, never free-form exec.

    The only caller-derived tokens are the model path (validated at the HTTP layer
    against a strict pattern under /models) and an integer chunk count. Every
    interpolated value is shell-quoted and appears only as a BARE word, never inside
    double quotes — a quoted value inside "…" is not quoted at all, and that is how an
    earlier version let `'$(…)'` in a path run. The engine hold is
    `_engine_hold_command`."""
    q = shlex.quote
    count = chunks if chunks else PERPLEXITY_DEFAULT_CHUNKS
    args = [*PERPLEXITY_ARGS, "--chunks", str(int(count))]
    run = " ".join(
        [
            "docker compose --profile",
            q(FLASH_NEXT_SERVICE),
            "run --rm --no-deps -T --name",
            q(PERPLEXITY_CONTAINER),
            "--entrypoint",
            q(PERPLEXITY_BINARY),
            q(FLASH_NEXT_SERVICE),
            "-m",
            q(model_path),
            "-f",
            q(PERPLEXITY_TEXT),
            *(q(a) for a in args),
        ]
    )
    body = f"""docker rm -f {q(PERPLEXITY_CONTAINER)} >/dev/null 2>&1 || true
printf '[perplexity] %s on %s, %s chunks\\n' \\
  {q(model_path)} {q(PERPLEXITY_TEXT)} {int(count)}
rc=0
{run} || rc=$?
echo "[perplexity] exit $rc"
exit $rc
"""
    return _engine_hold_command(project, restore, "perplexity", body)


# GUFO_ENGINE_PLAN G0: stock Gufo measured on the box, from the debug console. The
# image is pinned by digest in docker-compose.yml (`gufo-probe`), never a tag; the job
# itself is deploy/gufo-probe-inner.sh, a fixed script whose inputs are whether to keep
# the ~12 GB of scratch weights for a rerun and which stage to run: g0 measures stock
# Gufo, g1 builds our patched image from the box's checkout and runs G1's exit checks.
GUFO_PROBE_SCRIPT = "src/deploy/gufo-probe-inner.sh"
# Its model containers, by fixed name, so a killed run leaves something the next run and
# the reaper can find and remove.
GUFO_PROBE_CONTAINERS = (
    "jbrain-gufo-probe-serve",
    "jbrain-gufo-probe-run",
    "jbrain-gufo-probe-download",
    "jbrain-gufo-probe-client",
    "jbrain-gufo-probe-llama",
    "jbrain-gufo-probe-gputests",
)
GUFO_PROBE_STAGES = ("g0", "g1", "p4")


def _gufo_probe_command(
    project: str, keep_scratch: bool, restore: str, stage: str = "g0"
) -> str:
    if stage not in GUFO_PROBE_STAGES:
        raise ValueError(f"unknown gufo probe stage: {stage!r}")
    keep = "1" if keep_scratch else "0"
    body = f"""rc=0
sh {shlex.quote(GUFO_PROBE_SCRIPT)} {keep} {stage} || rc=$?
echo "[gufo-probe] exit $rc"
exit $rc
"""
    return _engine_hold_command(project, restore, "gufo-probe", body)


# One-shot kinds that hold the box: they stop the engine and must put it back, and their
# model containers are orphans once no one-shot runs.
ENGINE_HOLD_KINDS = ("perplexity", "gufo-probe")
HOLD_MODEL_CONTAINERS = (PERPLEXITY_CONTAINER, *GUFO_PROBE_CONTAINERS)


# The disk probe's helper runs the supervisor's OWN image: it is on the box by
# construction (this process runs from it), so the probe never pulls, and its Debian
# base carries coreutils `du`/`stat`.
DISK_HELPER_IMAGE = "jbrain2-supervisor:local"
# Kept apart from ONESHOT_LABEL so a probe never trips the one-shot mutual exclusion.
DISK_HELPER_LABEL = "jbrain.diskprobe"
DISK_HELPER_PREFIX = "jbrain-diskprobe-"
# A helper older than this is a crash's leftover, not a run in flight: the longest a
# helper lives is its du cap (140 s) plus create/log/remove. The age gate is what lets
# the report run its project and host du helpers side by side — a blanket sweep from
# one helper's start would kill the others mid-run.
DISK_HELPER_STALE_S = 600.0


# The Coder build-speed probe (CODER_SESSIONS_PLAN C0). Every value that reaches the
# daemon is a constant here except the probe id, which the supervisor mints itself and
# re-checks against CODER_PROBE_ID_RE, and the runtime, one of CODER_PROBE_RUNTIMES.
# The image is built by the update's deploy/coder-runtime.sh under this stable tag.
CODER_IMAGE = "jbrain2-coder:local"
CODER_PROBE_ENTRYPOINT = "/usr/local/bin/coder-probe"
# `jbrain.coder` carries the probe (later the session) id; the kind label is what the
# startup sweep removes by, so a session container is never mistaken for a probe.
CODER_LABEL = "jbrain.coder"
CODER_KIND_LABEL = "jbrain.coder.kind"
CODER_PROBE_KIND = "probe"
CODER_SLICE = "jbrain-coder.slice"
# gVisor first, then the same build under runc as the baseline it is judged against.
CODER_PROBE_RUNTIMES = ("runsc", "runc")
CODER_PROBE_PIDS = 256
CODER_PROBE_MEM = "4g"
CODER_PROBE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
# The probe's output is untrusted (it ran a build of third-party packages), so no more
# than this is ever read back from either stream.
CODER_PROBE_LOG_CAP = 64 * 1024
CODER_PROBE_STDERR_TAIL = 1024


# Docker reports this zero-value timestamp for containers that never started.
_NEVER_STARTED = "0001-01-01T00:00:00Z"

# A one-shot (update/provision/export/…) is a detached container expected to exit on
# its own. If one HANGS — e.g. a provision stuck on a silently stalled hf download —
# the mutual-exclusion guard would otherwise block every future update and provision
# FOREVER, since the wedged container never leaves the Running state. Past this age a
# still-running one-shot is treated as dead and reaped so a fresh one can start. Set
# well above any legitimate run (a slow multi-model download can be hours), so it only
# ever fires on a genuine wedge, never on real work in progress.
_ONESHOT_MAX_RUNTIME_S = 6 * 60 * 60


@dataclass(frozen=True, slots=True)
class HelperRun:
    """What a disk helper container printed. `exit_code` is None when it never
    finished inside its timeout (it was killed), so the caller can say so."""

    exit_code: int | None
    stdout: str
    stderr: str


@dataclass(frozen=True, slots=True)
class ProbeRun:
    """What one probe container left behind. `exit_code` is None when it did not
    finish inside its timeout (it was killed). `stdout` is at most CODER_PROBE_LOG_CAP
    bytes; `stdout_truncated` says the stream held more."""

    exit_code: int | None
    stdout: bytes
    stdout_truncated: bool
    stderr_tail: str


class UnknownServiceError(LookupError):
    """No container in the compose project carries this service label."""

    def __init__(self, service: str) -> None:
        super().__init__(service)
        self.service = service


class UpdateInProgressError(RuntimeError):
    """A one-shot (update, export, import, or reset) is already running.

    One-shots are mutually exclusive: an import mid-update, an export
    mid-import, or a reset mid-anything would race over the same database
    and files.
    """


@dataclass(frozen=True, slots=True)
class ContainerMemory:
    """Instantaneous memory usage of one compose container."""

    service: str
    mem_bytes: int


@dataclass(frozen=True, slots=True)
class ProcessMemory:
    """RSS of one process running inside a compose container.

    From `docker top`: the daemon runs ps on the HOST against the container's
    PIDs, so the RSS is the real host figure and it works even for an image with
    no ps binary. The breakdown a per-container total can't show — e.g. the
    local-llm container runs llama-swap plus a separate llama-server per loaded
    model, so 'what is the 120B vs the vision model' only resolves here."""

    service: str
    pid: int
    rss_bytes: int
    command: str


@dataclass(frozen=True, slots=True)
class UpdateStatus:
    """State of the most recent updater run ('none' when never run)."""

    state: str  # 'none' | 'running' | 'exited'
    exit_code: int | None
    log_tail: str
    target: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


@dataclass(frozen=True, slots=True)
class UpdateRun:
    """One past (or the running) update, read off its kept updater container."""

    name: str
    state: str  # 'running' | 'exited'
    exit_code: int | None
    started_at: str | None
    finished_at: str | None


@dataclass(frozen=True, slots=True)
class ContainerInfo:
    """Status snapshot of one compose-managed container."""

    service: str
    state: str
    health: str | None
    started_at: str | None
    image: str
    # What the last healthcheck printed when it failed: the owner has no terminal to run
    # `docker inspect` with, and a container's own log says nothing about its probe.
    health_log: str | None = None


def _update_run(container: Container) -> UpdateRun:
    state = (container.attrs or {}).get("State", {})
    running = bool(state.get("Running"))
    return UpdateRun(
        name=container.name or "",
        state="running" if running else "exited",
        exit_code=None if running else state.get("ExitCode"),
        started_at=_docker_time(state.get("StartedAt")),
        finished_at=None if running else _docker_time(state.get("FinishedAt")),
    )


def _docker_time(value: str | None) -> str | None:
    # Docker's zero time means "not yet"; a caller must never read it as 1 AD.
    return None if not value or value.startswith("0001-") else value


class DockerGateway(Protocol):
    """The full set of Docker operations the supervisor is allowed to perform."""

    def list_containers(self) -> list[ContainerInfo]: ...

    def restart(self, service: str) -> None: ...

    def start(self, service: str) -> None: ...

    def stop(self, service: str) -> None: ...

    def logs(self, service: str, tail: int) -> str: ...

    def stream_logs(self, service: str) -> Iterator[str]: ...

    def container_memory(self) -> list[ContainerMemory]: ...

    def container_processes(self) -> list[ProcessMemory]: ...

    def start_update(self) -> str: ...

    def update_status(self, tail: int) -> UpdateStatus: ...

    def update_runs(self, limit: int) -> list[UpdateRun]: ...

    def update_run_log(
        self, name: str, tail: int | None, *, timestamps: bool
    ) -> tuple[UpdateRun, str] | None: ...

    def start_export(self) -> str: ...

    def start_import(self, archive: str) -> str: ...

    def start_reset(self) -> str: ...

    def start_provision(self) -> str: ...

    def start_image_provision(
        self, ids: list[str] | None = None, *, remove: bool = False
    ) -> str: ...

    def start_rebuild(self, service: str) -> str: ...

    def start_refresh(self, service: str) -> str: ...

    def start_perplexity(self, model_path: str, chunks: int | None) -> str: ...

    def start_gufo_probe(self, keep_scratch: bool, stage: str = "g0") -> str: ...

    def running_oneshot(self) -> str | None: ...

    def list_oneoffs(self) -> list[ContainerInfo]: ...

    def oneshot_status(self, kind: str, tail: int) -> UpdateStatus: ...


class ComposeDockerGateway:
    """DockerGateway backed by the docker SDK, scoped to one compose project.

    Scoping is enforced by label filters on every lookup, so containers
    outside the project are invisible and uncontrollable by construction.
    """

    def __init__(
        self, client: docker.DockerClient, project: str, project_dir: str
    ) -> None:
        self._client = client
        self._project = project
        # Host path of the deploy dir; the updater mounts it at the SAME
        # path so compose's relative binds resolve to real host paths.
        self._project_dir = project_dir

    def list_containers(self) -> list[ContainerInfo]:
        containers = self._client.containers.list(
            all=True,
            filters={"label": f"{COMPOSE_PROJECT_LABEL}={self._project}"},
        )
        infos: list[ContainerInfo] = []
        for container in containers:
            labels = container.labels or {}
            service = labels.get(COMPOSE_SERVICE_LABEL)
            if not service or labels.get(COMPOSE_ONEOFF_LABEL) == "True":
                continue
            infos.append(_to_info(service, container))
        return infos

    def restart(self, service: str) -> None:
        self._find(service).restart()

    def start(self, service: str) -> None:
        # Acts on the EXISTING (created, stopped) container — the profile-gated
        # comfyui service is created by comfyui-setup.sh's `compose up`, so toggling
        # it on/off is a plain container start/stop. Unknown (never-created) 404s.
        self._find(service).start()

    def stop(self, service: str) -> None:
        self._find(service).stop()

    def logs(self, service: str, tail: int) -> str:
        raw: bytes = self._find(service).logs(tail=tail)
        return raw.decode("utf-8", errors="replace")

    def stream_logs(self, service: str) -> Iterator[str]:
        # tail=0: the stream carries only lines emitted after the client attaches.
        chunks = self._find(service).logs(stream=True, follow=True, tail=0)
        return _decode_lines(chunks)

    def container_memory(self) -> list[ContainerMemory]:
        usages: list[ContainerMemory] = []
        for container in self._client.containers.list(
            filters={"label": f"{COMPOSE_PROJECT_LABEL}={self._project}"}
        ):
            service = (container.labels or {}).get(COMPOSE_SERVICE_LABEL)
            if not service:
                continue
            try:
                # one_shot skips the 1s CPU sampling window; memory is instant.
                # docker-py types stats() as Iterator; stream=False returns a dict.
                stats = cast("dict", container.stats(stream=False, one_shot=True))
            except Exception:
                continue
            mem = stats.get("memory_stats", {})
            usage = mem.get("usage", 0) - mem.get("stats", {}).get("inactive_file", 0)
            usages.append(ContainerMemory(service=service, mem_bytes=max(usage, 0)))
        return usages

    def container_processes(self) -> list[ProcessMemory]:
        procs: list[ProcessMemory] = []
        for container in self._client.containers.list(
            filters={"label": f"{COMPOSE_PROJECT_LABEL}={self._project}"}
        ):
            service = (container.labels or {}).get(COMPOSE_SERVICE_LABEL)
            if not service:
                continue
            try:
                # `args` carries the full command line, so two llama-server PIDs
                # are told apart by their --model path. The daemon runs ps on the
                # host; RSS is in KiB. A just-exited container (or a daemon that
                # rejects the ps_args) must not sink the whole readout.
                top = cast("dict", container.top(ps_args="-eo pid,rss,args"))
            except Exception:
                continue
            titles = top.get("Titles") or []
            try:
                pid_i, rss_i, cmd_i = (
                    titles.index("PID"),
                    titles.index("RSS"),
                    titles.index("COMMAND"),
                )
            except ValueError:
                continue
            for row in top.get("Processes") or []:
                if max(pid_i, rss_i, cmd_i) >= len(row):
                    continue
                try:
                    pid, rss_kib = int(row[pid_i]), int(row[rss_i])
                except ValueError:
                    continue
                procs.append(
                    ProcessMemory(
                        service=service,
                        pid=pid,
                        rss_bytes=rss_kib * 1024,
                        command=row[cmd_i],
                    )
                )
        return procs

    def start_update(self) -> str:
        return self._run_oneshot("jbrain-updater", {UPDATER_LABEL: "1"}, UPDATE_COMMAND)

    def update_status(self, tail: int) -> UpdateStatus:
        return self._status_of(self._latest(f"{UPDATER_LABEL}=1"), tail)

    def update_runs(self, limit: int) -> list[UpdateRun]:
        runs = self._client.containers.list(
            all=True, filters={"label": f"{UPDATER_LABEL}=1"}
        )
        runs.sort(key=lambda c: (c.attrs or {}).get("Created", ""), reverse=True)
        return [_update_run(c) for c in runs[:limit]]

    def update_run_log(
        self, name: str, tail: int | None, *, timestamps: bool
    ) -> tuple[UpdateRun, str] | None:
        # Looked up among updater-labelled containers only, never by name alone, so a
        # caller cannot read some other container's log through this route.
        for c in self._client.containers.list(
            all=True, filters={"label": f"{UPDATER_LABEL}=1"}
        ):
            if c.name == name:
                raw: bytes = c.logs(
                    tail="all" if tail is None else tail, timestamps=timestamps
                )
                return _update_run(c), raw.decode("utf-8", errors="replace")
        return None

    def start_export(self) -> str:
        return self._run_oneshot(
            "jbrain-export", {ONESHOT_LABEL: "export"}, EXPORT_COMMAND
        )

    def start_import(self, archive: str) -> str:
        # The archive name is validated at the HTTP layer; quoting here keeps
        # this boundary safe even if a new caller forgets.
        command = f"exec sh src/deploy/import-inner.sh {shlex.quote(archive)}"
        return self._run_oneshot("jbrain-import", {ONESHOT_LABEL: "import"}, command)

    def start_reset(self) -> str:
        return self._run_oneshot(
            "jbrain-reset", {ONESHOT_LABEL: "reset"}, RESET_COMMAND
        )

    def start_provision(self) -> str:
        return self._run_oneshot(
            "jbrain-provision", {ONESHOT_LABEL: "provision"}, PROVISION_COMMAND
        )

    def start_image_provision(
        self, ids: list[str] | None = None, *, remove: bool = False
    ) -> str:
        # One one-shot kind for the whole set and for one model, so the Settings status
        # poll and the one-shot guard cover both.
        command = (
            image_models_command(ids, remove=remove) if ids else IMAGE_PROVISION_COMMAND
        )
        labels = {
            ONESHOT_LABEL: "image-provision",
            TARGET_LABEL: image_models_target(ids, remove=remove),
        }
        return self._run_oneshot("jbrain-image-provision", labels, command)

    def start_rebuild(self, service: str) -> str:
        return self._run_oneshot(
            "jbrain-rebuild", {ONESHOT_LABEL: "rebuild"}, _rebuild_command(service)
        )

    def start_refresh(self, service: str) -> str:
        return self._run_oneshot(
            "jbrain-refresh", {ONESHOT_LABEL: "refresh"}, _refresh_command(service)
        )

    def _engine_to_restore(self) -> str:
        # Decided HERE, from the daemon's own view, and carried on a label so the reaper
        # can still put the engine back after killing a hung run. Two engines up is
        # already the §4d violation, so neither is put back.
        up = [
            c.service
            for c in self.list_containers()
            if c.service in ENGINE_SERVICES and engine_up(c.state)
        ]
        return up[0] if len(up) == 1 else ""

    def start_gufo_probe(self, keep_scratch: bool, stage: str = "g0") -> str:
        restore = self._engine_to_restore()
        return self._run_oneshot(
            "jbrain-gufo-probe",
            {ONESHOT_LABEL: "gufo-probe", PERPLEXITY_RESTORE_LABEL: restore},
            _gufo_probe_command(self._project, keep_scratch, restore, stage),
        )

    def start_perplexity(self, model_path: str, chunks: int | None) -> str:
        restore = self._engine_to_restore()
        return self._run_oneshot(
            "jbrain-perplexity",
            {ONESHOT_LABEL: "perplexity", PERPLEXITY_RESTORE_LABEL: restore},
            _perplexity_command(self._project, model_path, chunks, restore),
        )

    def running_oneshot(self) -> str | None:
        """The kind of the one-shot in flight ("update", "perplexity", ...), or None.
        Same rule - and the same reaping of a hung one - as the start guard."""
        return self._oneshot_running_kind()

    def list_oneoffs(self) -> list[ContainerInfo]:
        """`compose run` containers in the project, shown apart from the services so a
        transient one (an update's `run api`, the perplexity run) is visible without
        ever being mistaken for the service it was run from."""
        containers = self._client.containers.list(
            all=True,
            filters={"label": f"{COMPOSE_PROJECT_LABEL}={self._project}"},
        )
        out: list[ContainerInfo] = []
        for c in containers:
            labels = c.labels or {}
            service = labels.get(COMPOSE_SERVICE_LABEL)
            if service and labels.get(COMPOSE_ONEOFF_LABEL) == "True":
                out.append(_to_info(service, c))
        return out

    def oneshot_status(self, kind: str, tail: int) -> UpdateStatus:
        return self._status_of(self._latest(f"{ONESHOT_LABEL}={kind}"), tail)

    def docker_df(self) -> dict[str, Any]:
        return cast("dict[str, Any]", self._client.df())

    def docker_root_dir(self) -> str | None:
        root = cast("dict[str, Any]", self._client.info()).get("DockerRootDir")
        return root if isinstance(root, str) and root else None

    def run_readonly_helper(
        self, argv: Sequence[str], mounts: Mapping[str, str], timeout_s: float
    ) -> HelperRun:
        """Run a fixed argv in a throwaway container that can only LOOK: every bind
        is read-only and non-recursive, there is no network, the rootfs is read-only
        and the only capability kept is DAC_READ_SEARCH. An argv list, never a shell,
        so no path is ever interpolated into a command line.

        DAC_READ_SEARCH lets the helper read ANY file it can reach, whoever owns it —
        broader than sizing needs, since `du` only stats. It is bounded by what is
        mounted (read-only) and by the fixed argv, and it is no new escalation: this
        process already holds the docker socket, which is root on the host.

        Created, then started inside the try, so a container whose start fails is
        still removed; removed explicitly rather than with auto_remove because an
        auto-removed container can vanish before its logs are read, and a non-zero
        `du` exit (one unreadable file) still carries a valid answer on stdout."""
        self._sweep_disk_helpers()
        container = self._client.containers.create(
            DISK_HELPER_IMAGE,
            command=list(argv),
            name=f"{DISK_HELPER_PREFIX}{time.time_ns()}",
            labels={DISK_HELPER_LABEL: "1"},
            network_mode="none",
            read_only=True,
            cap_drop=["ALL"],
            cap_add=["DAC_READ_SEARCH"],
            security_opt=["no-new-privileges"],
            mem_limit="256m",
            pids_limit=64,
            # The probe reads its answer back from the logs, so pin a driver that
            # can be read whatever the daemon's default is.
            log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "10m"}),
            mounts=[_readonly_bind(host, inside) for host, inside in mounts.items()],
        )
        try:
            container.start()
            try:
                result = cast("dict[str, Any]", container.wait(timeout=timeout_s))
                exit_code: int | None = int(result.get("StatusCode", -1))
            except Exception:
                exit_code = None
                with contextlib.suppress(Exception):
                    container.kill()
            out: bytes = container.logs(stdout=True, stderr=False)
            err: bytes = container.logs(stdout=False, stderr=True)
            return HelperRun(
                exit_code=exit_code,
                stdout=out.decode("utf-8", errors="replace"),
                stderr=err.decode("utf-8", errors="replace"),
            )
        finally:
            with contextlib.suppress(Exception):
                container.remove(force=True)

    def _sweep_disk_helpers(self) -> None:
        """Force-remove any helper a crash left behind (the supervisor died between
        create and remove), judged by the creation time in its name; a helper whose
        name does not parse is left alone. Best-effort: a sweep failure never blocks
        the probe."""
        cutoff = time.time_ns() - int(DISK_HELPER_STALE_S * 1e9)
        with contextlib.suppress(Exception):
            for stale in self._client.containers.list(
                all=True, filters={"label": DISK_HELPER_LABEL}
            ):
                born = (stale.name or "").removeprefix(DISK_HELPER_PREFIX)
                if not born.isdigit() or int(born) > cutoff:
                    continue
                with contextlib.suppress(Exception):
                    stale.remove(force=True)

    def prune_build_cache(self) -> int:
        """`docker builder prune --all`: every build cache record no build holds.
        Returns the bytes the daemon says it reclaimed."""
        result = cast("dict[str, Any]", self._client.api.prune_builds(all=True))
        reclaimed = result.get("SpaceReclaimed")
        return reclaimed if isinstance(reclaimed, int) else 0

    def remove_image(self, ref: str) -> None:
        """`docker rmi` of one id or tag, never forced: the daemon refuses an image a
        container (running or not) still uses, which is a guard this keeps."""
        self._client.images.remove(image=ref, force=False, noprune=False)

    def remove_volume(self, name: str) -> None:
        """`docker volume rm`, never forced: the daemon refuses a volume in use."""
        self._client.volumes.get(name).remove(force=False)

    def docker_info(self) -> dict[str, Any]:
        return cast("dict[str, Any]", self._client.info())

    def image_present(self, ref: str) -> bool:
        try:
            self._client.images.get(ref)
        except ImageNotFound:
            return False
        return True

    def run_coder_probe(
        self, probe_id: str, runtime: str, timeout_s: float
    ) -> ProbeRun:
        """Run the coder image's fixed probe once under `runtime`, with no network,
        inside the coder slice, and read back a capped slice of what it printed.

        Re-checks both caller-derived values here, so this boundary stays fixed even
        if a new caller forgets. Created then started inside the try, and removed
        explicitly rather than with auto_remove, so the logs are still there to read
        and a container whose start or wait fails is still removed."""
        if not CODER_PROBE_ID_RE.fullmatch(probe_id):
            raise ValueError("bad probe id")
        if runtime not in CODER_PROBE_RUNTIMES:
            raise ValueError(f"not a probe runtime: {runtime!r}")
        container = self._client.containers.create(
            CODER_IMAGE,
            entrypoint=[CODER_PROBE_ENTRYPOINT],
            name=f"jbrain-coder-probe-{probe_id}-{runtime}",
            labels={CODER_LABEL: probe_id, CODER_KIND_LABEL: CODER_PROBE_KIND},
            runtime=runtime,
            network_mode="none",
            cgroup_parent=CODER_SLICE,
            pids_limit=CODER_PROBE_PIDS,
            mem_limit=CODER_PROBE_MEM,
            # Equal to mem_limit: no swap, so a runaway build is OOM-killed inside its
            # own limit rather than paging the box.
            memswap_limit=CODER_PROBE_MEM,
            environment={"CODER_PROBE_PIDS": str(CODER_PROBE_PIDS)},
            cap_drop=["ALL"],
            # gVisor's dmesg is its own virtual log and needs CAP_SYSLOG to read; under
            # runc the same cap would read the host kernel's log, so only runsc gets it.
            cap_add=["SYSLOG"] if runtime == "runsc" else [],
            security_opt=["no-new-privileges"],
            log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "10m"}),
        )
        try:
            container.start()
            try:
                result = cast("dict[str, Any]", container.wait(timeout=timeout_s))
                exit_code: int | None = int(result.get("StatusCode", -1))
            except Exception:
                exit_code = None
                with contextlib.suppress(Exception):
                    container.kill()
            # tail bounds the lines the daemon sends, the cap the bytes: one huge
            # line would otherwise pass any line count. follow off explicitly, since
            # docker-py follows a stream by default.
            stdout, truncated = _read_capped(
                container.logs(
                    stdout=True, stderr=False, stream=True, follow=False, tail=4
                )
            )
            stderr, _ = _read_capped(
                container.logs(
                    stdout=False, stderr=True, stream=True, follow=False, tail=40
                )
            )
            return ProbeRun(
                exit_code=exit_code,
                stdout=stdout,
                stdout_truncated=truncated,
                stderr_tail=stderr[-CODER_PROBE_STDERR_TAIL:].decode(
                    "utf-8", errors="replace"
                ),
            )
        finally:
            with contextlib.suppress(Exception):
                container.remove(force=True)

    def remove_coder_probes(self) -> int:
        """Force-remove every probe container, however it was left (a supervisor
        restart mid-probe leaves its container running with nobody to read it).
        Only the probe kind: a Coder session's containers are never touched here."""
        removed = 0
        for stale in self._client.containers.list(
            all=True, filters={"label": f"{CODER_KIND_LABEL}={CODER_PROBE_KIND}"}
        ):
            with contextlib.suppress(Exception):
                stale.remove(force=True)
                removed += 1
        return removed

    def _run_oneshot(self, prefix: str, labels: dict[str, str], command: str) -> str:
        if self._oneshot_running():
            raise UpdateInProgressError
        # No one-shot is running, so a held-box model container still here is an
        # orphan of a killed run - tens of GiB nobody is tracking. Clear it before
        # anything else (an update) starts engines beside it.
        self._remove_perplexity_orphan()
        name = f"{prefix}-{int(time.time())}"
        self._client.containers.run(
            UPDATER_IMAGE,
            command=["sh", "-lc", command],
            name=name,
            detach=True,
            labels=labels,
            working_dir=self._project_dir,
            volumes={
                "/var/run/docker.sock": {"bind": "/var/run/docker.sock", "mode": "rw"},
                self._project_dir: {"bind": self._project_dir, "mode": "rw"},
            },
        )
        return name

    def _oneshot_running(self) -> bool:
        return self._oneshot_running_kind() is not None

    def _oneshot_running_kind(self) -> str | None:
        for label in (f"{UPDATER_LABEL}=1", ONESHOT_LABEL):
            latest = self._latest(label)
            if latest is None:
                continue
            if not (latest.attrs or {}).get("State", {}).get("Running"):
                continue
            # A one-shot past the max runtime is hung, not in progress: reap it so it
            # can never wedge updates/provisions forever, then keep scanning (its slot
            # is now free). Only a genuinely in-flight one-shot blocks a new one.
            if self._oneshot_age_seconds(latest) > _ONESHOT_MAX_RUNTIME_S:
                self._reap(latest)
                continue
            if label == ONESHOT_LABEL:
                return (latest.labels or {}).get(ONESHOT_LABEL) or "oneshot"
            return "update"
        return None

    def _oneshot_age_seconds(self, container: Container) -> float:
        """Seconds since a one-shot started, read from the epoch suffix baked into its
        name by _run_oneshot (`{prefix}-{int(time.time())}`) — robust and free of
        docker's RFC3339/nanosecond StartedAt parsing. An unparseable name reads as age
        0 (never reaped), so an unexpected name can only ever be over-cautious."""
        _, _, suffix = (container.name or "").rpartition("-")
        if not suffix.isdigit():
            return 0.0
        return max(0.0, time.time() - int(suffix))

    def _reap(self, container: Container) -> None:
        """Force-remove a hung one-shot so a fresh one can take its slot. Best-effort:
        a daemon hiccup or a container that just exited on its own must never raise
        into the start path - the worst case is the guard blocks one more time.

        A killed perplexity or gufo-probe one-shot never runs its EXIT trap, so its
        model container would keep running and the engine it stopped would stay down.
        The reaper does the trap's work: remove the run, then restart the engine named
        on the label - only once the run is gone and no engine is up, so it never makes
        two."""
        labels = container.labels or {}
        with contextlib.suppress(Exception):
            container.remove(force=True)
        if labels.get(ONESHOT_LABEL) not in ENGINE_HOLD_KINDS:
            return
        if not self._remove_perplexity_orphan():
            return
        restore = labels.get(PERPLEXITY_RESTORE_LABEL, "")
        if restore not in ENGINE_SERVICES:
            return
        with contextlib.suppress(Exception):
            if not any(
                c.service in ENGINE_SERVICES and engine_up(c.state)
                for c in self.list_containers()
            ):
                self._find(restore).start()

    def _remove_perplexity_orphan(self) -> bool:
        """Force-remove every held-box model container (the perplexity run, the Gufo
        probe's) that exists. True when all are gone (or never existed), False if the
        daemon would not remove one."""
        gone = True
        for name in HOLD_MODEL_CONTAINERS:
            try:
                self._client.containers.get(name).remove(force=True)
            except Exception as exc:
                gone = gone and type(exc).__name__ == "NotFound"
        return gone

    def _status_of(self, container: Container | None, tail: int) -> UpdateStatus:
        if container is None:
            return UpdateStatus(state="none", exit_code=None, log_tail="")
        state = (container.attrs or {}).get("State", {})
        running = bool(state.get("Running"))
        raw: bytes = container.logs(tail=tail)
        labels = (container.attrs or {}).get("Config", {}).get("Labels") or {}
        return UpdateStatus(
            state="running" if running else "exited",
            exit_code=None if running else state.get("ExitCode"),
            log_tail=raw.decode("utf-8", errors="replace"),
            target=labels.get(TARGET_LABEL),
            started_at=_docker_time(state.get("StartedAt")),
            finished_at=None if running else _docker_time(state.get("FinishedAt")),
        )

    def _latest(self, label: str) -> Container | None:
        matches = self._client.containers.list(all=True, filters={"label": label})
        if not matches:
            return None
        return max(matches, key=lambda c: (c.attrs or {}).get("Created", ""))

    def _find(self, service: str) -> Container:
        matches = self._client.containers.list(
            all=True,
            filters={
                "label": [
                    f"{COMPOSE_PROJECT_LABEL}={self._project}",
                    f"{COMPOSE_SERVICE_LABEL}={service}",
                ]
            },
        )
        # A one-off alone is not the service: starting or stopping it would act on a
        # transient `compose run` container while the real one was never created.
        services = [
            c for c in matches if (c.labels or {}).get(COMPOSE_ONEOFF_LABEL) != "True"
        ]
        if not services:
            raise UnknownServiceError(service)
        return services[0]


def _readonly_bind(host: str, inside: str) -> Mount:
    """A read-only bind that does NOT carry submounts along. Bound recursively, the
    docker data root would bring every running container's merged rootfs into the
    helper; non-recursive, the helper sees the one filesystem it is there to size.
    docker-py's Mount has no field for it, but it is the API's own dict, so the
    BindOptions key (API 1.40+) is set directly. A Mount, not a legacy `volumes`
    bind, because the legacy form creates a missing host path (as root) and a probe
    must never write to the host, not even a mkdir."""
    mount = Mount(target=inside, source=host, type="bind", read_only=True)
    mount["BindOptions"] = {"NonRecursive": True}
    return mount


def _read_capped(
    chunks: Iterable[bytes], cap: int = CODER_PROBE_LOG_CAP
) -> tuple[bytes, bool]:
    """At most `cap` bytes of a log stream, and whether it held more. Stops reading
    (and closes the stream) at the cap, so a probe that floods its output costs the
    supervisor no more than the cap in memory."""
    buffer = b""
    truncated = False
    for chunk in chunks:
        buffer += chunk
        if len(buffer) > cap:
            buffer, truncated = buffer[:cap], True
            break
    close = getattr(chunks, "close", None)
    if callable(close):
        with contextlib.suppress(Exception):
            close()
    return buffer, truncated


def _to_info(service: str, container: Container) -> ContainerInfo:
    attrs = container.attrs or {}
    state = attrs.get("State", {})
    started_at = state.get("StartedAt")
    health = state.get("Health") or {}
    return ContainerInfo(
        service=service,
        state=state.get("Status", "unknown"),
        health=health.get("Status"),
        started_at=None if started_at == _NEVER_STARTED else started_at,
        image=attrs.get("Config", {}).get("Image", ""),
        health_log=_failed_probe(health),
    )


def _failed_probe(health: dict) -> str | None:
    """The newest failed healthcheck's output, trimmed; None when the last passed."""
    runs = [r for r in health.get("Log") or [] if isinstance(r, dict)]
    if not runs or runs[-1].get("ExitCode") == 0:
        return None
    said = str(runs[-1].get("Output") or "").strip()
    return said[-HEALTH_LOG_CAP:] or f"exit code {runs[-1].get('ExitCode')}, no output"


def _decode_lines(chunks: Iterator[bytes]) -> Iterator[str]:
    # Docker yields arbitrary byte chunks, not lines; reassemble before decoding.
    buffer = b""
    for chunk in chunks:
        buffer += chunk
        while b"\n" in buffer:
            line, buffer = buffer.split(b"\n", 1)
            yield line.decode("utf-8", errors="replace")
    if buffer:
        yield buffer.decode("utf-8", errors="replace")
