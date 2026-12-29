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
  `ec_read`/`ec_write`, so it does **not** need `ec_sys` or its `write_support` trap.
- It makes `/sys/class/ec_su_axb35/`:
  - `fan1`-`fan3`: `rpm` (read), plus `mode` (`auto`/`fixed`/`curve`), `level` (0-5) and
    the ramp curves (all writable);
  - `temp1`: `temp`, `min`, `max` (read);
  - `apu`: `power_mode` (`quiet`/`balanced`/`performance`, writable).
- **Loading it writes nothing.** Init reads each fan's mode and starts a 1 s worker that
  reads the EC temperature. The worker writes only for a fan someone has put in `curve` mode.
  Unloading writes `auto` to all three fans, which is the firmware default. That reset is
  the `f62c2c2` fix for a fan left on a dead curve (strix-halo-guide THERMAL_STABILITY).
- **It has no board check.** It loads on any machine and pokes registers 0x21-0x25 and the
  power-mode register. Our loader must check the board itself (§3, F1).
- Its sysfs files are root-writable (0644), and the supervisor reads `/sys` without writing.
  So in F1 nothing in the stack can change a fan.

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
  - the lockdown state (`/sys/kernel/security/lockdown`). Secure Boot is off on this box
    (STRIX_HALO_SETUP Phase 0), so an unsigned module should load; this row proves it;
  - whether `ec_su_axb35` is loaded (`/sys/module/ec_su_axb35`).
- Read it through the debug API. If the board name is not the AXB35-02 family, the plan
  stops here.

**F1 — build and load in Ops → Update, read-only.**
- **Build.** A builder stage in the updater:
  - fetches the source at a pinned commit, `f62c2c2` or later, by checksum;
  - takes the **matching mainline `linux-headers` `.deb`s** for `uname -r` and *extracts*
    them (`dpkg-deb -x`) instead of installing them. Installing them fails on 26.04
    (mainline headers need a newer libssl, Phase 0), and an extract needs no package
    dependencies;
  - runs `make -C <headers> M=<src> modules` in a throwaway container (`--network none`
    once the inputs are fetched);
  - caches the `.ko` under the data dir, keyed by kernel release plus driver commit, so
    an update on an unchanged kernel does no build.
- **Load.** `host_exec insmod <cached .ko>` (deploy/host-helpers.sh), only when *all* of
  these hold:
  - the owner's switch is on: Settings → Host → "EVO-X2 fan readings", off by default;
  - the DMI board check from F0 passes;
  - the module is not already loaded.

  We use `insmod` from the cache rather than installing into `/lib/modules`, so nothing
  outlives the cache and a bad build is one file to delete.
- **Unload.** The same switch turned off runs `host_module_unload ec_su_axb35`. The
  unload's reset to `auto` is a write, but only to the firmware's own default.
- **Readings.**
  - `host_metrics.read_fan_rpm` reads `fanN/rpm` and fills the existing `fan_rpm`: the
    first fan, or all three as `fans_rpm`.
  - `temps_c` gains `EC` from `temp1/temp`.
  - `power_mode` is read and shown in Ops vitals.
- **Tests.**
  - The build script runs against a fake headers tree.
  - The loader's gate is tested: wrong board, switch off, already loaded.
  - The readers are tested against a fake `/sys/class/ec_su_axb35`.
  - A route test shows the fan figures.

**F2 — the health check watches the driver.**
- Box health gains these findings:
  - `fans.driver_missing` (warning): the switch is on, the board matches, and
    `/sys/module/ec_su_axb35` is absent, as after a kernel update whose build failed. The
    advice is to run Ops → Update, which rebuilds it.
  - `fans.stopped` (critical): any fan reads 0 rpm while the EC temperature or Tctl is
    above 70 °C.
  - The heat findings carry the fan speeds as evidence.
- Update's summary names a failed build in plain words. A failed build never blocks the
  rest of the update.

**F3 — power mode from the PWA (needs the owner's yes to build).**
- Ops → Host gets quiet / balanced / performance, written to `apu/power_mode` through a new
  authed supervisor route.
- The setting persists, and Update reapplies it after a load.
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
  only the readings or the power-mode setting.
- **A different board revision with other registers.** The DMI gate stops the load. The
  driver's README points to a board list.
- **The kernel worker's EC reads once a second.** This is in-tree EC traffic the firmware
  already serves. Measure EC-related latency in `dmesg` during F1.

## 6. Owner decisions

1. Before F1 loads anything: a yes to turning on "EVO-X2 fan readings" on the live box.
2. Before F3 is built: whether to have power-mode switching at all.
3. F4 stays parked unless asked for.
