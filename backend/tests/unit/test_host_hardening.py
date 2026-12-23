"""The OS-level memory backstop, and the fact that the PWA can apply it.

Two claims in the deploy scripts said "a test pins the two together" and no such test
existed, so the host script and the containerized fallback were free to drift — which is
exactly how a safety setting ends up applied on one path and not the other.

The delivery question matters as much as the values. The owner runs this box remotely with
no terminal (CLAUDE.md #10), so a hardening step reachable only from `oom-hardening.sh` is a
step that does not happen on their machine. `update-inner.sh` must apply the same thresholds
from its containerized branch, which is the one the PWA's Update button runs.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_UPDATE = _DEPLOY / "update-inner.sh"
_HARDENING = _DEPLOY / "oom-hardening.sh"
_HARDENING_SETUP = _DEPLOY.parent / "scripts" / "strix-halo-host-setup.sh"


def _earlyoom_args(text: str) -> str:
    """The single-quoted EARLYOOM_ARGS="..." line, however the script emits it."""
    match = re.search(r"'(EARLYOOM_ARGS=\"[^\"]+\")'", text)
    assert match, "no EARLYOOM_ARGS line found"
    return match.group(1)


def test_the_two_paths_write_the_same_earlyoom_arguments() -> None:
    """Character-identical. A drift here means the box is hardened differently depending on
    which path last ran, and nothing would say so."""
    assert _earlyoom_args(_UPDATE.read_text()) == _earlyoom_args(_HARDENING.read_text())


def test_the_thresholds_can_actually_be_reached() -> None:
    """earlyoom kills only when memory AND swap are both under their limits, and its `-m`
    reads MemAvailable — which counts page cache as free.

    On 2026-08-19 this box livelocked for seven hours with swap 100% consumed (so `-s` was
    satisfied throughout) while MemAvailable held at 29%. The then-current `-m 10` was never
    approached, the AND never closed, and the backstop the residency design leans on did not
    fire once. The memory limit has to sit ABOVE the level a livelocking box reports, and the
    swap limit is what keeps that safe — a healthy box has ~100% swap free, so the AND never
    closes there regardless of the memory figure."""
    args = _earlyoom_args(_HARDENING.read_text())
    mem = [int(v) for v in re.findall(r"-m (\d+)", args)]
    swap = [int(v) for v in re.findall(r"-s (\d+)", args)]
    assert len(mem) == 2 and len(swap) == 2, args
    # earlyoom takes the FIRST -m as the SIGTERM threshold and the second as SIGKILL, so the
    # one that has to be reachable is the higher of the two; SIGKILL sits below it as the
    # escalation when a polite kill did not free anything.
    term, kill = mem
    assert term > kill, f"SIGTERM must trigger before SIGKILL, got {term}/{kill}"
    assert term > 29, (
        f"SIGTERM memory threshold {term}% is at or below the 29% a livelocking box "
        "reported on 2026-08-19 — it could not fire"
    )
    assert max(swap) <= 10, (
        f"swap threshold {max(swap)}% is too loose to gate a memory limit this high — a "
        "healthy box must not trip it"
    )
    # The victim and the protected set are the other half of it being safe to fire at all.
    # `gufo serve` runs behind a Nix wrapper, so the process may be `.gufo-wrapped`.
    assert "--prefer ^[.]?gufo" in args
    assert "postgres" in args and "dockerd" in args


def test_the_pwa_path_applies_earlyoom_not_just_the_sysctls() -> None:
    """The gap this closes. `oom-hardening.sh` is gated on HOST_UPDATE because it needs apt
    and /etc/sysctl.d; the containerized branch used to apply only the vm.* knobs, so an
    Update from the PWA left earlyoom at whatever a past host install wrote."""
    text = _UPDATE.read_text()
    assert "host_file_write /etc/default/earlyoom" in text, (
        "the containerized branch no longer applies earlyoom's thresholds — the PWA is the "
        "only update path the owner can run (CLAUDE.md #10)"
    )
    # And it must be in the branch that runs WITHOUT HOST_UPDATE, i.e. after the else.
    containerized = text.split("applying reclaim headroom for this boot", 1)[1]
    assert "host_file_write /etc/default/earlyoom" in containerized


def test_the_reclaim_knobs_agree_across_both_paths() -> None:
    """Same drift risk as the earlyoom line: these are applied by both paths and were only
    ever kept in step by a comment."""
    update, hardening = _UPDATE.read_text(), _HARDENING.read_text()
    for knob, value in (
        ("min_free_kbytes", "2097152"),
        ("watermark_scale_factor", "200"),
        ("swappiness", "10"),
    ):
        for name, text in (("update-inner.sh", update), ("oom-hardening.sh", hardening)):
            found = re.search(rf"{knob}\D{{0,4}}(\d+)", text)
            assert found, f"{knob} is not set at all in {name}"
            assert found.group(1) == value, f"{knob} is {found.group(1)} in {name}, want {value}"


def _merge(grub_text: str, params: str, tmp_path: Path) -> tuple[str, str]:
    """Run the host script's grub-merge block verbatim, so the test cannot drift from it."""
    import os
    import re as _re
    import subprocess
    import sys

    marker = (
        'ADDED="$(GRUB_FILE="$GRUB_FILE" GRUB_TMP="$GRUB_TMP" PARAMS="$PARAMS" python3 - <<\'PY\'\n'
    )
    body = _HARDENING_SETUP.read_text().split(marker, 1)[1].split("\nPY\n", 1)[0]
    src, out = tmp_path / "grub", tmp_path / "out"
    src.write_text(grub_text)
    result = subprocess.run(
        [sys.executable, "-c", body],
        env={**os.environ, "GRUB_FILE": str(src), "GRUB_TMP": str(out), "PARAMS": params},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    line = _re.search(r'^GRUB_CMDLINE_LINUX_DEFAULT="(.*)"$', out.read_text(), _re.M)
    assert line
    return result.stdout.strip(), line.group(1)


def test_an_existing_pages_limit_is_replaced_not_skipped(tmp_path: Path) -> None:
    """The bug this closes made the script a no-op on the one box that needed it.

    Merging by key-ABSENCE meant a host already carrying `ttm.pages_limit=32505856`
    (124 GiB — above MemTotal, therefore binding nothing) printed "already present —
    nothing to do" and changed nothing, forever. The value is load-bearing, so it has to
    be replaced."""
    before = 'GRUB_CMDLINE_LINUX_DEFAULT="quiet amd_iommu=off ttm.pages_limit=32505856"\n'
    changed, after = _merge(before, "amd_iommu=off ttm.pages_limit=27262976", tmp_path)
    assert "ttm.pages_limit=27262976" in after
    assert "32505856" not in after, "the stale, non-binding value survived"
    assert "quiet" in after and "amd_iommu=off" in after, "unrelated params were dropped"
    assert changed, "a real change reported nothing, so the operator sees no diff to confirm"


def test_the_deprecated_gttsize_is_removed(tmp_path: Path) -> None:
    """The kernel itself prints a deprecation warning pointing at ttm.pages_limit, and
    carrying both invites the two disagreeing."""
    before = 'GRUB_CMDLINE_LINUX_DEFAULT="amdgpu.gttsize=126976 ttm.pages_limit=32505856"\n'
    _changed, after = _merge(before, "ttm.pages_limit=27262976", tmp_path)
    assert "gttsize" not in after


def test_the_merge_is_idempotent(tmp_path: Path) -> None:
    """A second run must report nothing, or the operator is asked to confirm a no-op
    reboot every time."""
    before = 'GRUB_CMDLINE_LINUX_DEFAULT="quiet ttm.pages_limit=27262976"\n'
    changed, after = _merge(before, "ttm.pages_limit=27262976", tmp_path)
    assert changed == "", f"reported a change against an already-correct file: {changed}"
    assert "ttm.pages_limit=27262976" in after


def test_no_runtime_write_of_pages_limit_returns() -> None:
    """`man->size` is snapshotted at probe from ttm_tt_pages_limit(), so a write to
    /sys/module/ttm/parameters/pages_limit succeeds, reads back the new value, and moves
    no cap. The update used to do exactly that and report it as a fix."""
    text = _UPDATE.read_text()
    live = "\n".join(ln for ln in text.splitlines() if not ln.strip().startswith("#"))
    assert "ttm/parameters/pages_limit" not in live, (
        "the update is writing ttm.pages_limit at runtime again — it cannot work, and it "
        "reports success while changing nothing"
    )


def test_the_model_release_ceiling_accommodates_the_client_unload_timeout() -> None:
    """`release_models` must not be killed mid-release.

    `local-llm-unload` walks the resident models SEQUENTIALLY, and each unload waits up to
    `max(client_timeout, 30s)` — widened from 3 s because llama-swap grants its child a 10 s
    graceful stop, so the old ceiling abandoned stops that were still working. That multiplies:
    under the 120 s toggle ceiling this ran on, four resident models reach it exactly. Being
    killed there is the worst outcome available — `release_models` swallows the failure with
    `|| echo`, and the update then force-recreates the gateway with tens of GB still pinned,
    which is the reclaim storm the release exists to prevent (it once hard-locked this host).

    So the release gets its own ceiling, and it has to stay ahead of the per-model wait. This
    fails if either number moves without the other."""
    update = _UPDATE.read_text()
    gateway = (
        Path(__file__).resolve().parents[2] / "src" / "jbrain" / "llm" / "local_gateway.py"
    ).read_text()

    per_model = re.search(r"max\(self\._timeout,\s*([\d.]+)\)", gateway)
    assert per_model, "no per-model unload floor found in local_gateway.unload"

    ceiling = re.search(r"^UNLOAD_TIMEOUT_S=(\d+)", update, re.MULTILINE)
    assert ceiling, "release_models has no dedicated ceiling — it is back on the toggle's"
    # The release runs in the shared engine helpers, which the update hands this ceiling.
    assert 'LOCAL_ENGINE_UNLOAD_RUNNER="run_bounded $UNLOAD_TIMEOUT_S"' in update, (
        "the release is not using it"
    )
    helpers = (_DEPLOY / "local-engine.sh").read_text()
    assert re.search(
        r"\$LOCAL_ENGINE_UNLOAD_RUNNER docker compose run [^\n]*\\\n\s*python -m jbrain\.cli "
        r"local-llm-unload",
        helpers,
    ), "local-llm-unload is not run under the release's ceiling"

    models_covered = int(ceiling.group(1)) / float(per_model.group(1))
    assert models_covered >= 8, (
        f"the release ceiling covers only {models_covered:.0f} sequential unloads at "
        f"{per_model.group(1)}s each — a fuller box gets killed mid-release"
    )


# --- the Coder runtime step (deploy/coder-runtime.sh, CODER_SESSIONS_PLAN.md §4) ----------
#
# The step installs gVisor onto the host from an update the owner starts from the PWA, so a
# mistake in it is a host change nobody can undo from a terminal. These run the REAL script
# and the REAL host helpers in their host branch (HOST_UPDATE), with every host path pointed
# at a temporary tree and the commands that would touch a real host (docker, systemctl, the
# download) replaced by fakes that record what they were asked to do.

_CODER_RUNTIME = _DEPLOY / "coder-runtime.sh"
_HOST_HELPERS = _DEPLOY / "host-helpers.sh"

_FAKE_RUNSC = """#!/bin/sh
# Stands in for `runsc install`: merges itself into the config the way runsc does, keeping
# every other key, and leaves runsc's own `~` backup beside it.
[ "$1" = install ] || exit 1
shift
conf=""
while [ $# -gt 0 ]; do
  case "$1" in --config_file=*) conf="${1#*=}" ;; --) shift; break ;; esac
  shift
done
cp "$conf" "$conf~"
python3 - "$conf" "$0" "$@" <<'PY'
import json, sys
conf, path, *args = sys.argv[1:]
data = json.load(open(conf))
runtime = {"path": path}
if args:
    runtime["runtimeArgs"] = args
data.setdefault("runtimes", {})["runsc"] = runtime
open(conf, "w").write(json.dumps(data, indent=4))
PY
"""

_FAKE_DOCKER = """#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
case "$1" in
  info)
    case "$*" in
      *CgroupDriver*) echo "${FAKE_DRIVER:-systemd}" ;;
      *CgroupVersion*) echo "${FAKE_CGV:-2}" ;;
      *Runtimes*)
        if grep -q '"runsc"' "$FAKE_DIR/live.json" 2>/dev/null; then
          echo '{"runc":{},"runsc":{}}'
        else
          echo '{"runc":{}}'
        fi ;;
    esac ;;
  run) echo cid123 ;;
  build)
    case "$*" in *"${FAKE_BUILD_FAIL:-no build fails}"*) exit 1 ;; esac ;;
  ps)
    case "$*" in
      *com.docker.compose.service=coder-egress*) echo "${FAKE_EGRESS_CID:-}" ;;
    esac ;;
  exec)
    case "$*" in
      *coder-acl*) cat > "$FAKE_DIR/owner_suffixes"; exit "${FAKE_ACL_RC:-0}" ;;
      *) echo "[    0.000000] Starting ${FAKE_KERNEL:-gVisor}..." ;;
    esac ;;
  inspect) echo 4242 ;;
esac
exit 0
"""

# `reload docker` is the moment the daemon takes the config, so the fake snapshots it then:
# `docker info` lists runsc only once a reload has happened after it was written.
_FAKE_SYSTEMCTL = """#!/bin/sh
echo "systemctl $*" >> "$FAKE_LOG"
case "$*" in
  --version) echo "systemd ${FAKE_SYSTEMD:-255} (255.4-1ubuntu8)" ;;
  "reload docker")
    [ -n "${FAKE_RELOAD_FAIL:-}" ] && exit 1
    [ -n "${FAKE_RELOAD_REJECT:-}" ] && exit 0
    cp "$CODER_DAEMON_JSON" "$FAKE_DIR/live.json" ;;
esac
exit 0
"""

_FAKE_CURL = """#!/bin/sh
echo "curl $*" >> "$FAKE_LOG"
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; esac
  shift
done
cp "$FAKE_TARBALL" "$out"
"""


class _Box:
    """A fake host: temp paths for everything coder-runtime.sh touches, plus the fakes."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "usr-local-bin"
        self.units = root / "units"
        self.state = root / "state"
        self.daemon_json = root / "etc-docker" / "daemon.json"
        self.log = root / "calls.log"
        fakes = root / "fakes"
        for d in (self.bin, self.units, fakes, root / "proc" / "4242"):
            d.mkdir(parents=True)
        self.cgroup = root / "proc" / "4242" / "cgroup"
        self.cgroup.write_text("0::/jbrain.slice/jbrain-coder.slice/docker-cid123.scope\n")
        for name, text in (
            ("docker", _FAKE_DOCKER),
            ("systemctl", _FAKE_SYSTEMCTL),
            ("curl", _FAKE_CURL),
            ("uname", "#!/bin/sh\necho x86_64\n"),
        ):
            (fakes / name).write_text(text)
            (fakes / name).chmod(0o755)
        self.fakes = fakes

        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
            for member, body, mode in (
                ("runsc", _FAKE_RUNSC.encode(), 0o755),
                ("containerd-shim-runsc-v1", b"shim", 0o755),
                ("gvisor-bin/gvisor_sentry", b"sentry", 0o755),
            ):
                info = tarfile.TarInfo(member)
                info.size, info.mode = len(body), mode
                tar.addfile(info, io.BytesIO(body))
        self.tarball = root / "gvisor.tar.bz2"
        self.tarball.write_bytes(buf.getvalue())
        self.sha512 = hashlib.sha512(buf.getvalue()).hexdigest()

    def run(self, sha512: str | None = None, **env: str) -> subprocess.CompletedProcess[str]:
        script = (
            f"CODER_RUNTIME_SOURCED=1; . {_CODER_RUNTIME}; "
            f"RUNSC_SHA512={sha512 or self.sha512}; coder_runtime_main"
        )
        full_env = {
            **os.environ,
            "PATH": f"{self.fakes}:{os.environ['PATH']}",
            "JBRAIN_HOST_UPDATE": "1",
            "CODER_SRC": str(_DEPLOY.parent),
            "CODER_STATE_DIR": str(self.state),
            "CODER_BIN_DIR": str(self.bin),
            "CODER_DAEMON_JSON": str(self.daemon_json),
            "CODER_UNIT_DIR": str(self.units),
            "CODER_PROC_DIR": str(self.root / "proc"),
            "FAKE_DIR": str(self.root),
            "FAKE_LOG": str(self.log),
            "FAKE_TARBALL": str(self.tarball),
            "FAKE_EGRESS_CID": "egress123",
            "CODER_ENV_FILE": str(self.root / "env"),
            **env,
        }
        self.log.write_text("")
        return subprocess.run(
            ["sh", "-c", script], env=full_env, capture_output=True, text=True, timeout=60
        )

    def calls(self) -> str:
        return self.log.read_text()


# What a session's own system needs from runsc (deploy/coder-runtime.sh), in both drivers.
_SESSION_FLAGS = ["--allow-suid", "--overlay2=root:self,size=2g"]


def _runtime(box: _Box) -> dict[str, object]:
    return json.loads(box.daemon_json.read_text())["runtimes"]["runsc"]


def test_coder_runtime_fresh_install(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    result = box.run()

    assert result.returncode == 0, result.stderr
    assert "[coder] runtime ok" in result.stdout, result.stdout + result.stderr
    # The whole archive's runtime half lands next to runsc: it will not start without the
    # Sentry in gvisor-bin/.
    assert (box.bin / "runsc").exists()
    assert (box.bin / "gvisor-bin" / "gvisor_sentry").read_bytes() == b"sentry"
    assert not list(box.bin.glob(".jbrain-stage*")), "the staging dir was left behind"
    assert _runtime(box) == {
        "path": str(box.bin / "runsc"),
        "runtimeArgs": ["--systemd-cgroup", *_SESSION_FLAGS],
    }
    calls = box.calls()
    assert "systemctl reload docker" in calls
    assert "restart jbrain-coder.slice" not in calls, "a slice restart stops what runs in it"
    assert "systemctl daemon-reload" in calls
    assert "systemctl enable jbrain-coder-input.service" in calls
    assert "systemctl start jbrain-coder.slice" in calls
    assert "--runtime=runsc" in calls and "--cgroup-parent jbrain-coder.slice" in calls
    assert "docker build -q -t jbrain2-coder:local" in calls


def test_coder_runtime_rerun_is_a_no_op(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    assert "[coder] runtime ok" in box.run().stdout
    config = box.daemon_json.read_text()
    units = {p.name: p.read_text() for p in box.units.iterdir()}
    stamp_mtime = next(box.bin.glob(".jbrain-*.sha512")).stat().st_mtime_ns

    result = box.run()

    assert "[coder] runtime ok" in result.stdout, result.stdout
    calls = box.calls()
    assert "curl" not in calls, "the pinned archive was downloaded twice"
    assert "reload docker" not in calls and "daemon-reload" not in calls
    assert "restart" not in calls
    assert box.daemon_json.read_text() == config
    assert not list(box.daemon_json.parent.glob("daemon.json.jbrain-*")), "a no-op backed up"
    assert {p.name: p.read_text() for p in box.units.iterdir()} == units
    assert next(box.bin.glob(".jbrain-*.sha512")).stat().st_mtime_ns == stamp_mtime
    assert "installed runsc" not in result.stdout and "registered" not in result.stdout


def test_coder_runtime_keeps_the_other_daemon_keys(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    box.daemon_json.parent.mkdir()
    before = {"log-opts": {"max-size": "10m"}, "runtimes": {"nvidia": {"path": "/x"}}}
    box.daemon_json.write_text(json.dumps(before))

    assert "[coder] runtime ok" in box.run().stdout
    after = json.loads(box.daemon_json.read_text())
    assert after["log-opts"] == before["log-opts"]
    assert after["runtimes"]["nvidia"] == {"path": "/x"}
    backups = list(box.daemon_json.parent.glob("daemon.json.jbrain-*"))
    assert len(backups) == 1 and json.loads(backups[0].read_text()) == before
    assert not list(box.daemon_json.parent.glob("*jbrain-new*")), "the work copy leaked"


def test_coder_runtime_restores_a_config_dockerd_rejects(tmp_path: Path) -> None:
    # A reload is only a HUP and "succeeds" even when dockerd rejects the file; left in
    # place, that file would stop dockerd at the next boot, with no terminal to fix it.
    box = _Box(tmp_path)
    box.daemon_json.parent.mkdir()
    before = {"log-opts": {"max-size": "10m"}}
    box.daemon_json.write_text(json.dumps(before))

    result = box.run(FAKE_RELOAD_REJECT="1", CODER_RELOAD_WAIT_S="0")
    assert result.returncode == 0
    assert "previous daemon.json was restored" in result.stdout
    assert json.loads(box.daemon_json.read_text()) == before


def test_coder_runtime_removes_a_rejected_config_it_created(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    result = box.run(FAKE_RELOAD_REJECT="1", CODER_RELOAD_WAIT_S="0")
    assert "previous daemon.json was restored" in result.stdout
    assert not box.daemon_json.exists()


def test_coder_runtime_bad_download_checksum_changes_nothing(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    result = box.run(sha512="0" * 128)

    assert result.returncode == 0
    assert "[coder] runtime missing (runsc checksum mismatch in the download)" in result.stdout
    assert list(box.bin.iterdir()) == []
    assert not box.daemon_json.exists()
    assert list(box.units.iterdir()) == []
    assert not list(box.state.glob("*")), "a failed download was kept"
    assert "systemctl" not in box.calls().replace("systemctl --version", "")


def test_host_binary_install_rechecks_the_checksum(tmp_path: Path) -> None:
    """The archive waits in a host folder between the updater's check and the install, so
    the helper checks again, and a mismatch there changes nothing either."""
    box = _Box(tmp_path)
    box.state.mkdir()
    (box.state / "g.tar.bz2").write_bytes(box.tarball.read_bytes())

    def install(sha: str) -> int:
        script = (
            f". {_HOST_HELPERS}; host_binary_install {box.state} g.tar.bz2 {sha} "
            f"{box.bin} gvisor-bin runsc"
        )
        env = {**os.environ, "JBRAIN_HOST_UPDATE": "1"}
        return subprocess.run(["sh", "-c", script], env=env, check=False).returncode

    assert install("f" * 128) == 2
    assert list(box.bin.iterdir()) == []
    assert install(box.sha512) == 0
    assert install(box.sha512) == 3, "a re-install of the same archive touched the host"


def test_coder_runtime_flag_follows_the_cgroup_driver(tmp_path: Path) -> None:
    """runsc needs --systemd-cgroup to honor --cgroup-parent under the systemd driver, and
    must not get it under cgroupfs. With cgroupfs the slice's MemoryMax would never bind,
    so runsc is installed but Coder is reported missing."""
    box = _Box(tmp_path)
    result = box.run(FAKE_DRIVER="cgroupfs")

    assert _runtime(box) == {"path": str(box.bin / "runsc"), "runtimeArgs": _SESSION_FLAGS}
    assert (
        "[coder] runtime missing (docker cgroup driver is cgroupfs, not systemd)" in result.stdout
    )
    assert "docker run" not in box.calls(), "verified a runtime it already knew was unusable"
    assert "docker build" not in box.calls()


def test_coder_runtime_reports_an_old_systemd(tmp_path: Path) -> None:
    result = _Box(tmp_path).run(FAKE_SYSTEMD="243")
    assert "[coder] runtime missing (systemd 243 is older than 244)" in result.stdout


def test_coder_runtime_reports_a_failed_reload_and_retries_it(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    result = box.run(FAKE_RELOAD_FAIL="1")
    assert result.returncode == 0
    assert "[coder] runtime missing (docker reload failed)" in result.stdout

    # The config is already right on the next run, but the daemon never took it: the
    # reload must happen anyway, or the gap outlives every later update.
    result = box.run()
    assert "systemctl reload docker" in box.calls()
    assert "[coder] runtime ok" in result.stdout


def test_coder_runtime_verifies_the_nested_cgroup_and_gvisor(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    box.cgroup.write_text("0::/system.slice/docker-cid123.scope\n")
    result = box.run()
    assert "is not under jbrain.slice/jbrain-coder.slice" in result.stdout
    assert "docker rm -f cid123" in box.calls(), "the verify container was left running"

    box.cgroup.write_text("0::/jbrain.slice/jbrain-coder.slice/docker-cid123.scope\n")
    result = box.run(FAKE_KERNEL="Linux")
    assert "dmesg does not name gVisor" in result.stdout


def test_coder_slice_and_input_rule_units(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    box.run()
    slice_unit = (box.units / "jbrain-coder.slice").read_text()
    for line in ("[Slice]", "MemoryMax=16G", "MemorySwapMax=0", "CPUWeight=20"):
        assert line in slice_unit

    rule = (box.units / "jbrain-coder-input.service").read_text()
    assert "Before=docker.service" in rule
    assert "Type=oneshot" in rule and "RemainAfterExit=yes" in rule
    assert "WantedBy=multi-user.target" in rule
    # Both families, checked before inserted so a restart never stacks a duplicate, and
    # `$$` because systemd would expand a bare `$t` to nothing.
    assert "for t in iptables ip6tables" in rule
    assert "$$t -w 5 -C INPUT -i jbc+ -j DROP" in rule
    assert "$$t -w 5 -I INPUT 1 -i jbc+ -j DROP" in rule


def test_coder_runtime_never_fails_the_update(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    result = box.run(CODER_SRC=str(tmp_path / "nowhere"))
    assert result.returncode == 0
    assert "[coder] runtime missing (host helpers not found)" in result.stdout

    plain = subprocess.run(
        ["sh", str(_CODER_RUNTIME)],
        env={
            **os.environ,
            "PATH": f"{box.fakes}:{os.environ['PATH']}",
            "CODER_SRC": str(tmp_path / "nowhere"),
            "CODER_STATE_DIR": str(box.state),
        },
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert plain.returncode == 0 and "[coder] runtime missing" in plain.stdout


def test_coder_runtime_builds_the_gateway_image_too(tmp_path: Path) -> None:
    calls = _Box(tmp_path).run()
    assert "[coder] image jbrain2-coder-gw:local built" in calls.stdout
    log = (tmp_path / "calls.log").read_text()
    assert "docker build -q -t jbrain2-coder-gw:local -f " in log
    assert "/deploy/Dockerfile.coder-gw " in log


def test_the_desktop_image_builds_from_the_sandbox_image_this_run_built(
    tmp_path: Path,
) -> None:
    calls = _Box(tmp_path).run()
    assert "[coder] image jbrain2-coder-desktop:local built" in calls.stdout
    builds = [ln for ln in (tmp_path / "calls.log").read_text().splitlines() if "build" in ln]
    desktop = next(ln for ln in builds if "Dockerfile.coder-desktop" in ln)
    assert "--build-arg CODER_BASE=jbrain2-coder:local " in desktop
    assert builds.index(desktop) > next(
        i for i, ln in enumerate(builds) if "/deploy/Dockerfile.coder " in ln
    )


def test_no_desktop_image_on_top_of_a_failed_sandbox_build(tmp_path: Path) -> None:
    calls = _Box(tmp_path).run(FAKE_BUILD_FAIL="/deploy/Dockerfile.coder ")
    assert calls.returncode == 0
    assert "[coder] image jbrain2-coder:local build failed" in calls.stdout
    assert "[coder] image jbrain2-coder-gw:local built" in calls.stdout
    assert "jbrain2-coder-desktop:local not built" in calls.stdout
    assert "Dockerfile.coder-desktop" not in (tmp_path / "calls.log").read_text()


def _build_hash(src: Path, fn: str = "coder_build_hash") -> str:
    result = subprocess.run(
        ["sh", "-c", f"CODER_RUNTIME_SOURCED=1; . {_CODER_RUNTIME}; {fn}"],
        env={**os.environ, "CODER_SRC": str(src)},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return result.stdout.strip()


def _build_tree(root: Path) -> Path:
    for rel, body in (
        ("deploy/Dockerfile.coder", "FROM a\n"),
        ("deploy/Dockerfile.coder-gw", "FROM b\n"),
        ("deploy/Dockerfile.coder-desktop", "FROM c\n"),
        ("deploy/coder/desktop/coder_desktop.py", "print(3)\n"),
        ("deploy/coder/gateway/gateway.py", "print(1)\n"),
        ("deploy/coder/relay/coder_relay.py", "print(2)\n"),
        ("backend/src/jbrain/coder/opencode_tools.json", "[]\n"),
        ("deploy/Dockerfile.api", "unrelated\n"),
    ):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(body)
    return root


def test_both_coder_images_carry_the_same_build_label(tmp_path: Path) -> None:
    """The sweep stops a session whose containers' `jbrain.coder.build` differs from the
    images', so the sandbox and gateway builds carry the hash of the tree they were built
    from; the desktop image carries its own, so a Chromium bump leaves plain sessions be."""
    box = _Box(tmp_path)
    box.run()
    builds = [ln for ln in box.calls().splitlines() if ln.startswith("docker build")]
    assert len(builds) == 3
    plain = _build_hash(_DEPLOY.parent)
    desktop = _build_hash(_DEPLOY.parent, "coder_desktop_build_hash")
    assert re.fullmatch(r"[0-9a-f]{64}", plain) and re.fullmatch(r"[0-9a-f]{64}", desktop)
    assert plain != desktop
    for line in builds:
        label = desktop if "Dockerfile.coder-desktop" in line else plain
        assert f"--build-arg CODER_BUILD={label} " in line, line


def test_the_build_label_follows_exactly_the_build_inputs(tmp_path: Path) -> None:
    a = _build_tree(tmp_path / "a")
    base = _build_hash(a)
    # The same tree elsewhere, plus the caches a test run leaves behind: the same label.
    b = _build_tree(tmp_path / "b")
    (b / "deploy/coder/gateway/__pycache__").mkdir()
    (b / "deploy/coder/gateway/__pycache__/gateway.pyc").write_bytes(b"\0")
    (b / "deploy/coder/.ruff_cache").mkdir()
    (b / "deploy/coder/.ruff_cache/x").write_text("x")
    (b / "deploy/Dockerfile.api").write_text("changed, and not an input\n")
    assert _build_hash(b) == base

    for rel in (
        "deploy/Dockerfile.coder",
        "deploy/Dockerfile.coder-gw",
        "deploy/coder/relay/coder_relay.py",
        "backend/src/jbrain/coder/opencode_tools.json",
    ):
        changed = _build_tree(tmp_path / rel.replace("/", "_"))
        (changed / rel).write_text("edited\n")
        assert _build_hash(changed) != base, rel
        # Built FROM the sandbox image: whatever changes that changes the desktop too.
        assert _build_hash(changed, "coder_desktop_build_hash") != _build_hash(
            a, "coder_desktop_build_hash"
        ), rel

    # The desktop's own inputs move only the desktop's label.
    desktop_base = _build_hash(a, "coder_desktop_build_hash")
    for rel in ("deploy/Dockerfile.coder-desktop", "deploy/coder/desktop/coder_desktop.py"):
        changed = _build_tree(tmp_path / rel.replace("/", "_"))
        (changed / rel).write_text("edited\n")
        assert _build_hash(changed) == base, rel
        assert _build_hash(changed, "coder_desktop_build_hash") != desktop_base, rel
    added_desktop = _build_tree(tmp_path / "added_desktop")
    (added_desktop / "deploy/coder/desktop/new.py").write_text("")
    assert _build_hash(added_desktop) == base
    assert _build_hash(added_desktop, "coder_desktop_build_hash") != desktop_base

    added = _build_tree(tmp_path / "added")
    (added / "deploy/coder/new.py").write_text("")
    assert _build_hash(added) != base
    removed = _build_tree(tmp_path / "removed")
    (removed / "backend/src/jbrain/coder/opencode_tools.json").unlink()
    assert _build_hash(removed) != base


def test_coder_runtime_writes_the_owner_names_into_coder_egress(tmp_path: Path) -> None:
    """The site's host, the owner tunnel's (the same public host) and the preview base host,
    as suffixes, through the egress container's own fixed command."""
    box = _Box(tmp_path)
    (tmp_path / "env").write_text(
        'JBRAIN_DOMAIN="Brain.Example.com"\n'
        "JBRAIN_SITE_ADDR=http://brain.example.com:80\n"
        "JCODE_PREVIEW_BASE_HOST='dev.example.net'\n"
        "JCODE_PREVIEW_BASE_HOST=apps.example.net\n"
    )
    result = box.run()
    assert result.returncode == 0
    assert (
        "[coder] egress owner names written: .brain.example.com .apps.example.net" in result.stdout
    )
    assert (tmp_path / "owner_suffixes").read_text() == ".brain.example.com\n.apps.example.net\n"
    calls = box.calls()
    assert "label=com.docker.compose.project=jbrain" in calls
    assert "docker exec -i egress123 coder-acl set owner_suffixes" in calls
    # Before any host step: it does not wait for (or depend on) the gVisor runtime.
    assert calls.index("coder-acl") < calls.index("docker info")


def test_coder_runtime_skips_what_is_not_a_dns_name(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    (tmp_path / "env").write_text("JBRAIN_DOMAIN=\nJBRAIN_SITE_ADDR=https://203.0.113.9:443/\n")
    result = box.run()
    assert "[coder] egress owner names written: none" in result.stdout
    # An empty list is still written, so a name dropped from .env stops being refused.
    assert (tmp_path / "owner_suffixes").read_text() == "\n"


def test_coder_runtime_owner_names_never_fail_the_update(tmp_path: Path) -> None:
    box = _Box(tmp_path)
    (tmp_path / "env").write_text("JBRAIN_DOMAIN=brain.example.com\n")
    stopped = box.run(FAKE_EGRESS_CID="")
    assert stopped.returncode == 0
    assert "owner names not written (coder-egress is not running)" in stopped.stdout
    assert "[coder] runtime ok" in stopped.stdout
    refused = box.run(FAKE_ACL_RC="2")
    assert refused.returncode == 0
    assert "owner names not written (coder-acl refused them)" in refused.stdout
    assert "[coder] runtime ok" in refused.stdout


def test_the_container_path_reaches_the_host_through_a_pinned_helper() -> None:
    """The PWA path cannot be run here, so its shape is pinned: a digest-pinned image, the
    host's own binaries through PID 1's namespaces, and the archive mounted read-only."""
    helpers = _HOST_HELPERS.read_text()
    image = re.search(r'^HELPER_IMAGE="\$\{JBRAIN_UPDATER_IMAGE:-([^}]+)\}"', helpers, re.M)
    assert image and "@sha256:" in image.group(1), "the privileged helper image is unpinned"

    start = helpers.index("host_exec() {")
    host_exec = helpers[start : helpers.index("\n}", start)]
    assert "--privileged --pid=host --network none" in host_exec
    assert "nsenter -t 1 -m -u -i -n -p" in host_exec

    start = helpers.index("host_binary_install() {")
    install = helpers[start : helpers.index("\n}", start)]
    assert ':/src:ro"' in install and "--network none" in install


def test_the_update_runs_the_coder_step_after_the_stack_is_up() -> None:
    text = _UPDATE.read_text()
    live = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
    call = live.index("sh src/deploy/coder-runtime.sh ||")
    assert live.rindex("up -d", 0, call) > live.index("[update] restarting stack")
    assert live.index("sh src/deploy/local-models-sync.sh") < call
    # The helpers come from the tree the update just pulled, not the script's own copy.
    assert live.index(". src/deploy/host-helpers.sh") > live.index("git -C src reset --hard")
    assert "host_file_write() {" not in live, "the helpers are defined in two places again"
