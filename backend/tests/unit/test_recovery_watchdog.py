"""The self-recovery step (deploy/recovery-watchdog.sh), run for real against a fake host.

It changes how the box behaves when it hangs, from an update the owner starts in the PWA, so a
mistake here is one nobody can undo from a terminal. These run the REAL script and the REAL
host helpers in their host branch (HOST_UPDATE), with every host path in a temporary tree and
the host commands it calls (sysctl, modprobe, test, busctl) replaced by fakes that log."""

import os
import subprocess
from pathlib import Path

_DEPLOY = Path(__file__).resolve().parents[3] / "deploy"
_SCRIPT = _DEPLOY / "recovery-watchdog.sh"
_UPDATE = _DEPLOY / "update-inner.sh"

_FAKE = """#!/bin/sh
echo "$(basename "$0") $*" >> "$FAKE_LOG"
case "$(basename "$0")" in
  sysctl) exit "${FAKE_SYSCTL_RC:-0}" ;;
  busctl) exit "${FAKE_BUSCTL_RC:-0}" ;;
esac
exit 0
"""


class _Host:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.fakes = root / "fakes"
        self.fakes.mkdir()
        for name in ("sysctl", "modprobe", "busctl", "rm"):
            (self.fakes / name).write_text(_FAKE)
            (self.fakes / name).chmod(0o755)
        self.log = root / "calls.log"
        self.sysctl = root / "sysctl.d" / "90-jbrain-recovery.conf"
        self.modules = root / "modules-load.d" / "jbrain-watchdog.conf"
        self.dropin = root / "system.conf.d" / "90-jbrain-watchdog.conf"
        self.dev = root / "dev" / "watchdog0"
        # No other parent is made here: the script must make them, as stock Ubuntu has no
        # system.conf.d.
        self.dev.parent.mkdir()
        self.env = root / "env"
        self.env.write_text("")

    def run(self, **env: str) -> subprocess.CompletedProcess[str]:
        self.log.write_text("")
        return subprocess.run(
            ["sh", str(_SCRIPT)],
            env={
                **os.environ,
                "PATH": f"{self.fakes}:{os.environ['PATH']}",
                "JBRAIN_HOST_UPDATE": "1",
                "RECOVERY_SRC": str(_DEPLOY.parent),
                "RECOVERY_SYSCTL_FILE": str(self.sysctl),
                "RECOVERY_MODULES_FILE": str(self.modules),
                "RECOVERY_SYSTEMD_DROPIN": str(self.dropin),
                "RECOVERY_WATCHDOG_DEV": str(self.dev),
                "RECOVERY_ENV_FILE": str(self.env),
                "FAKE_LOG": str(self.log),
                **env,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )

    def calls(self) -> str:
        return self.log.read_text()


def test_a_box_with_a_watchdog_gets_both_layers(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    host.dev.write_text("")
    result = host.run()
    assert result.returncode == 0, result.stderr
    knobs = host.sysctl.read_text()
    assert "kernel.panic = 10" in knobs and "kernel.hardlockup_panic = 1" in knobs
    # Soft lockups and oopses stay warnings: a heavy model load can trip either and recover.
    assert "softlockup_panic" not in knobs and "panic_on_oops" not in knobs
    assert f"sysctl -q -e -p {host.sysctl}" in host.calls()
    # The module file is what brings the timer back after the reboot it causes.
    assert host.modules.read_text().strip() == "sp5100_tco"
    assert "modprobe sp5100_tco" in host.calls()
    dropin = host.dropin.read_text()
    assert "[Manager]" in dropin and "RuntimeWatchdogSec=180s" in dropin
    assert "RebootWatchdogSec=600s" in dropin
    assert "RuntimeWatchdogUSec t 180000000" in host.calls()
    assert "reboot on kernel panic or lockup: on" in result.stdout
    assert "hardware watchdog: on" in result.stdout


def test_a_board_with_no_timer_says_so_and_arms_nothing(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    result = host.run()
    assert result.returncode == 0
    assert "hardware watchdog: none" in result.stdout
    assert not host.dropin.exists() and "busctl" not in host.calls()
    # The kernel layer does not depend on the timer.
    assert host.sysctl.exists()


def test_a_systemd_that_refuses_it_live_still_gets_it_next_boot(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    host.dev.write_text("")
    result = host.run(FAKE_BUSCTL_RC="1")
    assert result.returncode == 0
    assert host.dropin.exists()
    assert "set for the next boot" in result.stdout


def test_a_failed_sysctl_is_reported_and_never_fails_the_update(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    result = host.run(FAKE_SYSCTL_RC="1")
    assert result.returncode == 0
    assert "NOT applied" in result.stdout


def test_a_rerun_writes_the_same_files(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    host.dev.write_text("")
    host.run()
    first = (host.sysctl.read_text(), host.modules.read_text(), host.dropin.read_text())
    host.run()
    assert (host.sysctl.read_text(), host.modules.read_text(), host.dropin.read_text()) == first


def test_the_update_runs_it_by_path_and_never_fails_on_it() -> None:
    """By path from the pulled tree, so a change to it lands in the update that pulls it."""
    update = _UPDATE.read_text()
    assert "sh src/deploy/recovery-watchdog.sh || echo" in update


def test_the_owner_can_take_it_back_off_from_an_update(tmp_path: Path) -> None:
    host = _Host(tmp_path)
    host.dev.write_text("")
    host.run()
    host.env.write_text("RECOVERY_WATCHDOG=off\n")
    result = host.run()
    assert result.returncode == 0
    calls = host.calls()
    assert f"rm -f {host.sysctl} {host.modules} {host.dropin}" in calls
    assert "sysctl -q -w kernel.panic=0 kernel.hardlockup_panic=0" in calls
    assert "RuntimeWatchdogUSec t 0" in calls
    assert "modprobe" not in calls
    assert "self-recovery off" in result.stdout
