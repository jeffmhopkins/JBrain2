#!/bin/sh
# Let the box get itself back after a hard hang, with nobody at it.
#
# On 2026-12-18 an image render beside the Gufo engine hung the box: the tunnel went dark and
# it stayed down until the owner, away for the day, could power-cycle it by hand. The owner
# runs this box remotely with no terminal (CLAUDE.md #10), so a hang that needs a hand on the
# power button strands it for as long as they are away. Two layers, both applied from the
# PWA's Update:
#
#  - The kernel reboots itself 10 s after a panic, and a hard lockup (a CPU that stopped
#    taking interrupts, the NMI watchdog's finding) panics. Soft lockups and oopses are left
#    as warnings on purpose: amdgpu mapping tens of GB of GTT, or reclaim on 128 GB, can hold a
#    CPU past the 20 s soft-lockup limit and the box recovers, and an amdgpu oops usually kills
#    only the faulting process. Panicking on those would turn a heavy model load into a
#    reboot.
#  - The chipset's hardware watchdog (AMD's FCH TCO timer, `sp5100_tco`) catches a hang the
#    kernel cannot report, such as the reclaim livelocks this box has had
#    (docs/runbooks/STRIX_HALO_SETUP.md): systemd pets it every half period, and when PID 1
#    stops getting CPU for three minutes the timer resets the box. Ubuntu blacklists watchdog drivers from
#    autoloading, so the module is named in modules-load.d, which loads by name. A board
#    whose firmware leaves the timer off has no /dev/watchdog0, and this says so instead.
#
# Called by update-inner.sh after the stack is up, from the freshly pulled tree, on both
# update paths. It never fails the update: each step reports and moves on. Idempotent: a
# re-run writes the same files and sets the same values. `RECOVERY_WATCHDOG=off` in .env
# takes both layers back off on the next update.
set -u

RECOVERY_SRC="${RECOVERY_SRC:-src}"
# Overridable so the tests can point every host path at a temporary tree.
RECOVERY_SYSCTL_FILE="${RECOVERY_SYSCTL_FILE:-/etc/sysctl.d/90-jbrain-recovery.conf}"
RECOVERY_MODULES_FILE="${RECOVERY_MODULES_FILE:-/etc/modules-load.d/jbrain-watchdog.conf}"
RECOVERY_SYSTEMD_DROPIN="${RECOVERY_SYSTEMD_DROPIN:-/etc/systemd/system.conf.d/90-jbrain-watchdog.conf}"
RECOVERY_WATCHDOG_DEV="${RECOVERY_WATCHDOG_DEV:-/dev/watchdog0}"
RECOVERY_ENV_FILE="${RECOVERY_ENV_FILE:-.env}"

WATCHDOG_MODULE=sp5100_tco
# How long PID 1 may go without petting the timer before the box resets, and how long a
# reboot may take before the timer forces it. Three minutes rides out PID 1 stalling while
# earlyoom recovers a thrashing box; the reboot bound covers a shutdown wedged on a hung GPU
# driver.
RUNTIME_WATCHDOG_S=180
REBOOT_WATCHDOG_S=600

RECOVERY_SYSCTLS='# Written by jbrain (deploy/recovery-watchdog.sh): reboot instead of hanging.
kernel.panic = 10
kernel.hardlockup_panic = 1'

RECOVERY_DROPIN="# Written by jbrain (deploy/recovery-watchdog.sh): the hardware watchdog.
[Manager]
RuntimeWatchdogSec=${RUNTIME_WATCHDOG_S}s
RebootWatchdogSec=${REBOOT_WATCHDOG_S}s"

recovery_main() {
  if [ ! -f "$RECOVERY_SRC/deploy/host-helpers.sh" ]; then
    echo "[recovery] host helpers missing; self-recovery not applied"
    return 0
  fi
  . "$RECOVERY_SRC/deploy/host-helpers.sh"

  if grep -q '^RECOVERY_WATCHDOG=off' "$RECOVERY_ENV_FILE" 2>/dev/null; then
    recovery_off
    return 0
  fi

  # The host branch writes with a bare redirect, and system.conf.d is absent on stock Ubuntu.
  for _f in "$RECOVERY_SYSCTL_FILE" "$RECOVERY_MODULES_FILE" "$RECOVERY_SYSTEMD_DROPIN"; do
    host_exec mkdir -p "$(dirname "$_f")" >/dev/null 2>&1
  done
  # -e: a key this kernel lacks (hardlockup_panic with no NMI watchdog) is skipped, not fatal.
  if host_file_write "$RECOVERY_SYSCTL_FILE" "$RECOVERY_SYSCTLS" \
      && host_exec sysctl -q -e -p "$RECOVERY_SYSCTL_FILE" >/dev/null 2>&1; then
    echo "[recovery] reboot on kernel panic or lockup: on"
  else
    echo "[recovery] reboot on kernel panic or lockup: NOT applied (will retry next update)"
  fi

  # The module file first: it is what makes the timer come back after the reboot it causes.
  host_file_write "$RECOVERY_MODULES_FILE" "$WATCHDOG_MODULE" \
    || echo "[recovery] could not write $RECOVERY_MODULES_FILE"
  host_exec modprobe "$WATCHDOG_MODULE" >/dev/null 2>&1
  if ! host_exec test -e "$RECOVERY_WATCHDOG_DEV" >/dev/null 2>&1; then
    echo "[recovery] hardware watchdog: none ($WATCHDOG_MODULE found no timer; it may be off in the firmware)"
    return 0
  fi
  if ! host_file_write "$RECOVERY_SYSTEMD_DROPIN" "$RECOVERY_DROPIN"; then
    echo "[recovery] hardware watchdog: NOT applied (could not write the systemd setting)"
    return 0
  fi
  # Set live on PID 1 as well: the drop-in alone waits for the next boot, and a re-exec of
  # systemd on a running box is a bigger step than this needs.
  if host_exec busctl set-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
      org.freedesktop.systemd1.Manager RuntimeWatchdogUSec t "${RUNTIME_WATCHDOG_S}000000" \
      >/dev/null 2>&1; then
    echo "[recovery] hardware watchdog: on (resets the box after ${RUNTIME_WATCHDOG_S}s frozen)"
  else
    echo "[recovery] hardware watchdog: set for the next boot (this boot's systemd refused it live)"
  fi
  return 0
}

# The owner's way back out, from the PWA's Update: the files go, the kernel knobs return to
# the kernel's defaults, and PID 1 stops arming the timer (systemd disarms it at 0).
recovery_off() {
  host_exec rm -f "$RECOVERY_SYSCTL_FILE" "$RECOVERY_MODULES_FILE" "$RECOVERY_SYSTEMD_DROPIN" \
    >/dev/null 2>&1
  host_exec sysctl -q -w kernel.panic=0 kernel.hardlockup_panic=0 >/dev/null 2>&1
  host_exec busctl set-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
    org.freedesktop.systemd1.Manager RuntimeWatchdogUSec t 0 >/dev/null 2>&1
  echo "[recovery] self-recovery off (RECOVERY_WATCHDOG=off)"
}

# Sourced by the tests to drive it against a temporary tree; run, by the update.
if [ -z "${RECOVERY_SOURCED:-}" ]; then
  recovery_main
  exit 0
fi
