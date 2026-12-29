# EVO-X2 fans and power mode — build plan

> **Status:** Scheduled · **Last verified:** 2026-12-29 · **Waves:** F0◻️ F1◻️ F2◻️ F3◻️ F4⏸️

The box is a GMKtec EVO-X2, a Sixunited **AXB35-02** board. The board's embedded controller
(EC) runs the three fans and the APU power mode, and Linux has no driver for it: Ops vitals'
`fan_rpm` has read `null` since the day it shipped, and the box health check has no fan
reading to judge. This plan builds **cmetz/ec-su_axb35-linux** (GPL-2.0) for the box's
kernel during Ops → Update and loads it, read-only first. Picked by the owner on
2026-12-29 from the awesome-strix-halo review ("All three, fan driver included").

Nothing here runs on the box without the owner's yes: loading a kernel module, any EC write
and any power-mode change each wait for it (§6).

## 1. What the driver is (read from its source, commit `f62c2c2`, 2026-08-20)

- One file, `src/ec_su_axb35.c` (660 lines). It uses the kernel's own ACPI EC
  `ec_read`/`ec_write`, which are built into the kernel and exported. So it does **not**
  need `ec_sys` or its `write_support` trap. It binds to no device and depends on no other
  module, so a plain `insmod` loads it.
- It makes `/sys/class/ec_su_axb35/`:
  - `fan1`-`fan3`: `rpm` (read), plus `mode` (`auto`/`fixed`/`curve`), `level` (0-5) and
    the ramp curves (all writable);
  - `temp1`: `temp`, `min`, `max` (read);
  - `apu`: `power_mode` (`quiet`/`balanced`/`performance`, writable).
- **Loading it writes nothing, as long as every fan's mode register reads `auto`.** Init
  reads each fan's mode (`update_fan_mode`) and starts a 1 s worker that reads the EC
  temperature.
  - If a fan's register reads a manual value (0x11, 0x21 or 0x31), the driver marks that
    fan as `curve`, because it never starts in `fixed`. From then on the worker drives that
    fan with the driver's built-in curve, which for fans 1 and 2 reaches 100% only at 97 °C.
  - Every read of `fanN/mode` re-runs the same check.
  - If `ec_read` fails, the value it compares is uninitialized.
  - So F1 checks the modes right after loading and unloads on any `curve` (§3). Our readers
    never read `mode`.
- **Unloading writes `auto` to all three fans** (0x10/0x20/0x30 to registers
  0x21/0x23/0x25), which is the firmware default. That reset is the `f62c2c2` fix for a fan
  left on a dead curve (strix-halo-guide THERMAL_STABILITY).
- **It has no board check.** It loads on any machine. It writes registers 0x21-0x26 and
  0x31, and reads 0x28/0x29, 0x35-0x38 and 0x70. Our loader must check the board itself
  (§3, F0/F1).
- **Its sysfs files can be written by root.** `rpm`, `temp`, `min` and `max` are 0444;
  `mode`, `level`, the two ramp curves and `power_mode` are 0644. The supervisor's `/sys`
  is read-only, but it holds the Docker socket, so the only guard is that no code path
  writes them. F1 adds a test that the supervisor never opens `/sys/class/ec_su_axb35/*`
  for writing.
- **Loading it taints the kernel** (out-of-tree, unsigned). That is harmless, but it shows
  in `dmesg`.

## 2. Evidence worth carrying, and what it does not prove

- The EVO-X2 shares the AXB35-02 with the Bosgame M5 and Corsair AI Workstation 300. The
  driver's README lists the EVO-X2 by name. KyaniteLabs/evo-x2-ec confirmed the
  fan-register map on an EVO-X2 (August 2026). That repo also says the EC chip itself was
  only identified on the M5.
- **Failure mode on record:** a Corsair fleet booted a new kernel without the module
  (`modprobe: FATAL: Module ec_su_axb35 not found`), and its fan-curve services failed. In
  read-only use that costs only the readings. Once a curve is in use (F4), it means fans
  with no controller. So the rebuild-per-kernel and its health check land **before** any
  write (F1, F2).
- The userspace fan daemon (nathanmarlor/strix-halo-fan-control) was considered and passed
  over. It drives raw EC registers through `ec_sys` every 2 s and needs `write_support=1`.
  Its own author calls this driver "the better fix", and the driver gives read-only telemetry
  with no writer running.

## 3. Waves

**F0 — probe (read-only, no module).**
- Add to the supervisor's `/host/metrics`, or to a new `/host/ec` row, what the loader will
  gate on:
  - the DMI `board_name` / `board_vendor` / `product_name` (`/sys/class/dmi/id`);
  - the kernel release;
  - the lockdown state (`/sys/kernel/security/lockdown`) and
    `/sys/module/module/parameters/sig_enforce`. This box boots the unsigned mainline 7.3.9,
    which needs Secure Boot off (STRIX_HALO_SETUP Phase 2), so an unsigned module should
    load; these rows prove it;
  - whether `ec_su_axb35` is loaded (`/sys/module/ec_su_axb35`).
- Read it through the debug API. If the board name is not the AXB35-02 family, the plan
  stops here.

**F1 — build in Ops → Update, load from the supervisor, read-only.**
- **Build** (an updater stage, only when the cache has no `.ko` for this kernel and commit):
  - Fetch the driver source at a pinned commit, `f62c2c2` or later, by checksum.
  - Fetch the headers for `uname -r`:
    - for a mainline kernel (`-0703xx-generic`), the `linux-headers-<ver>_all` and
      `linux-headers-<ver>-generic_amd64` `.deb`s from kernel.ubuntu.com, checked against
      that version's `CHECKSUMS` file (they cannot be pinned ahead of time);
    - for a stock Ubuntu kernel (a fallback boot into 7.0, say), the archive's
      `linux-headers` packages.
  - *Extract* both debs into one root (`dpkg-deb -x`) instead of installing them. The
    generic deb's symlinks point into the `_all` one, and `/lib/modules/*/build` is an
    absolute link, so the build runs with `-C <root>/usr/src/linux-headers-<ver>-generic`.
  - **Build on the Ubuntu release the headers came from**, not the box's 26.04. The headers
    ship prebuilt `fixdep`, `modpost` and `objtool`, which need that release's glibc and
    libssl. That is the real libssl problem in STRIX_HALO_SETUP Phase 2, and extracting the
    debs alone does not avoid it. The image is chosen from the headers' `Depends:` or the
    gcc in `CONFIG_CC_VERSION_TEXT`, so the compiler matches too.
  - Run `make modules` in that throwaway container, `--network none` once the inputs are in.
    If the kernel sets `CONFIG_WERROR`, build with `KCFLAGS=-Wno-error`: the driver
    declares variables after statements and has a maybe-uninitialized `val`.
  - Cache the `.ko` under the data dir on the host (`/opt/jbrain2/...`), keyed by kernel
    release plus driver commit. A failed build is reported and never blocks the rest of
    Update.
- **Load and unload are a supervisor route, not an Update step.** An `insmod` does not
  survive a reboot, so an Update-only load would lose the readings at every boot.
  - The supervisor runs the same privileged one-shot `host_exec` does, through its Docker
    socket, with the cache's **host** path, since `nsenter` enters the host's mount
    namespace.
  - It runs on supervisor start, which is every boot, on every switch change, and at the end
    of Update.
  - It loads only when *all* of these hold:
    - the owner's switch is on: Settings → Host → "EVO-X2 fan readings", off by default;
    - the DMI board check from F0 passes;
    - a `.ko` is cached for the running kernel, and its `modinfo -F vermagic` matches
      `uname -r`.
  - If the loaded module came from an older driver commit, it is unloaded and the new one
    loaded. The driver has no `MODULE_VERSION`, so each load writes the `.ko`'s sha256 to a
    stamp under the host's `/run`, which clears at every boot, and that stamp is what gets
    compared.
  - **Right after `insmod` returns, in the same one-shot, it reads `fan1`-`fan3/mode`
    once.** That beats the driver's first worker run 1 s later. Any `curve` means the EC was
    in manual mode and the driver took the fan over, so it unloads at once (the unload
    resets that fan to `auto`) and reports it. If the timing ever slips, at most one fan
    level write can land before the unload.
  - **Where the parts live.** The supervisor container mounts no data dir, so the cache
    check, `modinfo`, `insmod`, the mode read and the stamp all run inside that one
    privileged one-shot. The switch is a Settings value in the backend. The backend pushes
    it to the supervisor on change, and the supervisor keeps the last value in a state file
    of its own, so a boot loads before the backend is up.
- **Unload** is `rmmod ec_su_axb35`, with its exit status checked and
  `/sys/module/ec_su_axb35` confirmed gone. It is not `host_module_unload`: that helper's
  `modprobe -r` only finds modules in the `depmod` index, and it discards errors.
- **Readings.**
  - The three EC fans merge into the existing `fan_rpm` dict as `EC fan1` to `EC fan3`.
    That dict is keyed by label, and `ops_metrics.fan_rpm_max_of` already reads it. Today's
    `read_fan_rpm` reads only `/sys/class/hwmon`, and this driver doesn't register there,
    which is why the field reads `null`.
  - `temps_c` gains `EC` from `temp1/temp`.
  - `power_mode` is read and shown in Ops vitals. An EINVAL, the EC holding a value the
    driver doesn't know, reads as `None`.
- **Tests.**
  - The build script runs against a fake headers tree, including a wrong-toolchain case.
  - The loader's gate is tested: wrong board, switch off, no cached `.ko`, vermagic
    mismatch, already loaded, stale commit, and a fan found in `curve`, which unloads.
  - The readers are tested against a fake `/sys/class/ec_su_axb35` and never read `mode`.
  - The never-written test from §1.
  - A route test shows the fan figures.

**F2 — the health check watches the driver.**
- Box health gains these findings:
  - `thermal.fan_driver_missing` (warning): the switch is on, the board matches, and
    `/sys/module/ec_su_axb35` is absent after the supervisor's load attempt. It names the
    reason (no `.ko` for this kernel, a vermagic mismatch, an EC in manual mode). For a
    missing build, the advice is to run Ops → Update, which builds it. A fresh boot on the
    same kernel loads from the cache with no Update.
  - `thermal.fan_stopped` (critical): any fan reads 0 rpm while the EC temperature or Tctl
    is above 70 °C.
  - The heat findings carry the fan speeds as evidence.
- Update's summary names a failed build in plain words. A failed build never blocks the
  rest of the update.

**F3 — power mode from the PWA (needs the owner's yes to build).**
- Ops → Host gets quiet / balanced / performance, written to `apu/power_mode` through a new
  authed supervisor route.
- The setting persists.
- The supervisor reapplies the setting after each load, which includes each boot.
- Measure first, on the box, whether the firmware keeps the mode or reverts it.
  KyaniteLabs re-asserts every 30 s on an EVO-X2, but that may be its own setup.
- Debug API: `GET`/`POST /host/power-mode`.

**F4 — fan curves (parked).**
- Kept parked until F1-F3 have run for weeks. The firmware's own curve stays in charge
  until then.
- If the owner wants it, it needs these, all owned by the supervisor, never the kernel
  worker alone:
  - curve settings with a floor;
  - a watchdog that sets every fan to `auto` when readings stop;
  - F2's missing-driver finding promoted to critical.

## 4. Doesn't do

- No GPU clock cap. The owner ruled it out on 2026-12-29.
- No `ec_sys`, and no second EC writer of any kind: one writer is the rule both field
  repos give.
- No DKMS. This box has no DKMS stack, and Update owns the rebuild.

## 5. Risks

- **A kernel update breaks the build.** F2 makes that visible, and in F1-F3 the cost is
  only the readings or the power-mode setting. A new kernel is a host step today
  (STRIX_HALO_SETUP Phase 2), so a build always follows a moment the owner chose.
- **The EC is in manual mode when the driver loads.** The post-load mode check unloads, and
  the unload hands the fan back to `auto` (§1).
- **A different board revision with other registers.** The DMI gate stops the load. The
  driver's README points to a board list.
- **The kernel worker's EC reads once a second.** This is in-tree EC traffic the firmware
  already serves. Measure EC-related latency in `dmesg` during F1.

## 6. Owner decisions

1. Before F1 loads anything: a yes to turning on "EVO-X2 fan readings" on the live box.
2. Before F3 is built: whether to have power-mode switching at all.
3. F4 stays parked unless asked for.
