"""The Coder sandbox runtime check and its build-speed probe (CODER_SESSIONS_PLAN C0).

Two fixed commands and nothing else. `runtime()` reads `docker info` to say whether
gVisor is installed and Docker drives cgroups through systemd (without which the
`jbrain-coder.slice` memory cap would never apply). `start()` runs the coder image's
fixed probe twice, under `runsc` and then `runc`, in a background thread, and
`status()` reports both results. No request field reaches docker: the probe id is
minted here, the runtime comes from a constant tuple, and every other value is a
constant in gateway.py.

The probe's output is untrusted (it ran a build of third-party packages): only its
last stdout line is parsed, as JSON with a fixed schema, its strings are capped, and
nothing here ever acts on what it says.
"""

from __future__ import annotations

import json
import math
import threading
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol

from supervisor.gateway import (
    CODER_IMAGE,
    CODER_PROBE_ID_RE,
    CODER_PROBE_RUNTIMES,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from supervisor.gateway import ProbeRun

# Per container, gVisor's or runc's. A fixture build that has not finished in this
# long is the go/no-go answer on its own, and a kill is cheaper than a wedge.
PROBE_TIMEOUT_S = 20 * 60
# Probes are kept in memory only so a poller can read the last few back; a restart
# forgets them, which is fine because the startup sweep removes their containers.
MAX_KEPT_PROBES = 16
# Caps on the strings copied out of the probe's result line.
MAX_DMESG_CHARS = 2048
MAX_CGROUP_CHARS = 1024
MAX_ERROR_CHARS = 1024

ProbeState = Literal["running", "done", "failed"]


class CoderDocker(Protocol):
    """The docker operations the probe needs; ComposeDockerGateway provides them."""

    def docker_info(self) -> dict[str, Any]: ...

    def image_present(self, ref: str) -> bool: ...

    def run_coder_probe(
        self, probe_id: str, runtime: str, timeout_s: float
    ) -> ProbeRun: ...

    def remove_coder_probes(self) -> int: ...


class ProbeBusyError(RuntimeError):
    """A probe is already running; two at once would time each other."""


class ProbeUnavailableError(RuntimeError):
    """The runtime or the image is missing, so a probe cannot run."""


@dataclass(frozen=True, slots=True)
class RuntimeCheck:
    runsc: bool
    systemd_cgroup: bool
    reason: str | None


@dataclass(slots=True)
class ProbeStatus:
    state: ProbeState = "running"
    runsc: dict[str, Any] | None = None
    runc: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "runsc": self.runsc,
            "runc": self.runc,
            "error": "; ".join(self.errors) or None,
        }


def check_runtime(info: dict[str, Any]) -> RuntimeCheck:
    """gVisor is usable only when the daemon lists `runsc` AND drives cgroups through
    systemd on cgroup v2: under the cgroupfs driver `--cgroup-parent` names a path
    systemd never sees, so the slice's MemoryMax would cap nothing (§4 step 5)."""
    runtimes = info.get("Runtimes")
    runsc = isinstance(runtimes, dict) and "runsc" in runtimes
    systemd = info.get("CgroupDriver") == "systemd"
    reasons: list[str] = []
    if not runsc:
        reasons.append("the runsc runtime is not installed")
    if not systemd:
        reasons.append(
            f"docker's cgroup driver is {info.get('CgroupDriver')!r}, not systemd"
        )
    if str(info.get("CgroupVersion", "")) != "2":
        reasons.append("the host is not on cgroup v2")
    return RuntimeCheck(
        runsc=runsc, systemd_cgroup=systemd, reason="; ".join(reasons) or None
    )


def _seconds(value: Any) -> float | None:
    if value is None:
        return None
    # bool is an int subclass; a `true` where a time belongs is a malformed line.
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise ValueError
    return number


def _optional(value: Any, kind: type, cap: int | None = None) -> Any:
    if value is None:
        return None
    if not isinstance(value, kind):
        raise ValueError
    return value[:cap] if cap is not None else value


def parse_probe_output(
    stdout: bytes, truncated: bool
) -> tuple[dict[str, Any] | None, str | None]:
    """The probe's result line, re-built field by field from the fixed schema, or
    None and why not. Never raises: anything malformed is a reason, not a crash."""
    if truncated:
        return None, "probe output was over the 64 KiB cap"
    lines = [
        ln for ln in stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()
    ]
    if not lines:
        return None, "probe printed no result line"
    try:
        raw = json.loads(lines[-1])
    except (ValueError, RecursionError):
        return None, "the probe's last line is not JSON"
    if not isinstance(raw, dict) or not isinstance(raw.get("ok"), bool):
        return None, "the probe's result line does not match its schema"
    try:
        return {
            "ok": raw["ok"],
            "npm_ci_s": _seconds(raw.get("npm_ci_s")),
            "build_s": _seconds(raw.get("build_s")),
            "dmesg_head": _optional(raw.get("dmesg_head"), str, MAX_DMESG_CHARS),
            "cgroup": _optional(raw.get("cgroup"), str, MAX_CGROUP_CHARS),
            "pids_limit_held": _optional(raw.get("pids_limit_held"), bool),
            "error": _optional(raw.get("error"), str, MAX_ERROR_CHARS),
        }, None
    except ValueError:
        return None, "the probe's result line does not match its schema"


def _spawn(work: Callable[[], None]) -> None:
    threading.Thread(target=work, name="coder-probe", daemon=True).start()


class CoderProbes:
    """Holds the one probe that may run at a time and the last few results."""

    def __init__(
        self,
        docker: CoderDocker,
        *,
        timeout_s: float = PROBE_TIMEOUT_S,
        spawn: Callable[[Callable[[], None]], None] = _spawn,
    ) -> None:
        self._docker = docker
        self._timeout_s = timeout_s
        self._spawn = spawn
        self._lock = threading.Lock()
        self._probes: dict[str, ProbeStatus] = {}

    def runtime(self) -> RuntimeCheck:
        try:
            info = self._docker.docker_info()
        except Exception as exc:
            return RuntimeCheck(
                runsc=False,
                systemd_cgroup=False,
                reason=f"docker info failed ({type(exc).__name__})",
            )
        return check_runtime(info)

    def cleanup_leftovers(self) -> int:
        """Best-effort: a failed sweep must never stop the supervisor starting."""
        try:
            return self._docker.remove_coder_probes()
        except Exception:
            return 0

    def start(self) -> str:
        """Start a probe and return its id. ProbeBusyError while one runs;
        ProbeUnavailableError (with the reason) when gVisor or the image is missing."""
        with self._lock:
            if any(p.state == "running" for p in self._probes.values()):
                raise ProbeBusyError
            check = self.runtime()
            if check.reason is not None:
                raise ProbeUnavailableError(f"sandbox runtime missing: {check.reason}")
            try:
                present = self._docker.image_present(CODER_IMAGE)
            except Exception as exc:
                raise ProbeUnavailableError(
                    f"could not look up {CODER_IMAGE} ({type(exc).__name__})"
                ) from None
            if not present:
                raise ProbeUnavailableError(
                    f"{CODER_IMAGE} is not built; run Ops → Update"
                )
            probe_id = uuid.uuid4().hex
            self._probes[probe_id] = ProbeStatus()
            while len(self._probes) > MAX_KEPT_PROBES:
                oldest = next(iter(self._probes))
                self._probes.pop(oldest)
        self._spawn(lambda: self._run(probe_id))
        return probe_id

    def status(self, probe_id: str) -> dict[str, Any] | None:
        if not CODER_PROBE_ID_RE.fullmatch(probe_id):
            return None
        with self._lock:
            probe = self._probes.get(probe_id)
            return None if probe is None else probe.as_dict()

    def _run(self, probe_id: str) -> None:
        results: dict[str, dict[str, Any] | None] = {}
        errors: list[str] = []
        for runtime in CODER_PROBE_RUNTIMES:
            result, error = self._one(probe_id, runtime)
            results[runtime] = result
            if error is not None:
                errors.append(f"{runtime}: {error}")
        with self._lock:
            probe = self._probes.get(probe_id)
            if probe is None:
                return
            probe.runsc, probe.runc = results.get("runsc"), results.get("runc")
            probe.errors = errors
            done = all(results.get(r) is not None for r in CODER_PROBE_RUNTIMES)
            probe.state = "done" if done and not errors else "failed"

    def _one(
        self, probe_id: str, runtime: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        try:
            run = self._docker.run_coder_probe(probe_id, runtime, self._timeout_s)
        except Exception as exc:
            return None, f"could not run ({type(exc).__name__}: {str(exc)[:200]})"
        if run.exit_code is None:
            # A killed probe never printed its result line; whatever it did print
            # is not one.
            result = None
            detail = f"did not finish within {self._timeout_s / 60:g} min; killed"
        else:
            result, why = parse_probe_output(run.stdout, run.stdout_truncated)
            if why is None:
                return result, None
            detail = why if run.exit_code == 0 else f"{why} (exit {run.exit_code})"
        tail = run.stderr_tail.strip()
        if tail:
            detail += f"; stderr tail: {tail[-400:]}"
        return result, detail
