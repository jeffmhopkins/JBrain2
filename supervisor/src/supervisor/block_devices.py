"""Which drives does the box have, and what is on each? Read-only, no terminal needed.

The owner added a second SSD and had no way to ask whether the box even saw it:
`/disk` reports filesystems that are mounted, so a drive nothing mounts is invisible
there. This lists every physical block device with its partitions and, for each,
what the host knows about it: size, model, filesystem signature, where it is mounted,
whether it is swap or held by LVM/RAID.

Every source is a file the kernel or udev already publishes, so nothing here opens a
device or needs a privilege:

- `/sys/block`: sysfs is not namespaced for block devices, so the container's
  read-only copy lists the host's drives, their sizes, models and holders.
- `/host/proc/1/mountinfo`: the host's own mount table (host PID 1's namespace), so a
  mount point reads as the host path, not the container's.
- `/host/proc/swaps`: swap areas are global, not per-namespace.
- `/host/run/udev/data`: udev's probe results (filesystem type and label, partition
  table). Reading a filesystem signature directly would mean opening the device; udev
  has already done it. Without this mount the report says so rather than guessing a
  drive is blank.

No NVMe SMART health: that needs an ioctl on the device node. The kernel logs an NVMe
critical warning, which the box health check reads.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel

# Not physical storage: loopbacks (snaps, images), RAM disks, optical drives.
_SKIP_PREFIXES = ("loop", "ram", "zram", "sr", "nbd", "fd")
# Mapped layers (LVM, crypt, md RAID) sit on the drives; they are listed apart so a
# drive's holders can name them.
_MAPPED_PREFIXES = ("dm-", "md")
_SECTOR_BYTES = 512
# A box with docker has dozens of bind mounts of the same filesystem; the first few
# say where it lives.
MAX_MOUNTS = 8


class MountOut(BaseModel):
    mount_point: str
    fs_type: str
    read_only: bool


class _Usage(BaseModel):
    name: str
    size_bytes: int
    # udev's probe of the content; None when udev was not readable or found nothing.
    fs_type: str | None = None
    fs_label: str | None = None
    # udev has a record for this device. False means its content is unknown (udev
    # has not probed a freshly attached disk yet), never that it is blank.
    udev_probed: bool = False
    mounts: list[MountOut] = []
    swap: bool = False
    # Mapped devices built on this one (dm-0, md0): LVM or RAID own it even unmounted.
    holders: list[str] = []


class PartitionOut(_Usage):
    pass


class MappedOut(_Usage):
    # LVM's "vg-lv" or a crypt name, from dm/name; None for md.
    dm_name: str | None = None
    slaves: list[str] = []


class DriveOut(_Usage):
    model: str | None = None
    rotational: bool | None = None
    removable: bool | None = None
    temp_c: float | None = None
    partition_table: str | None = None
    partitions: list[PartitionOut] = []
    # Mounted, swap or held, on the disk or any partition. False with udev_probed and
    # no partitions, table or signature is the "looks blank" case.
    in_use: bool = False


class BlockDevicesReport(BaseModel):
    drives: list[DriveOut]
    mapped: list[MappedOut]
    # False means filesystem types are unknown, not absent.
    udev_read: bool
    errors: list[str]


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _flag(path: Path) -> bool | None:
    raw = _read(path)
    return None if raw is None else raw == "1"


def _size(dev_dir: Path) -> int:
    raw = _read(dev_dir / "size")
    try:
        return int(raw or 0) * _SECTOR_BYTES
    except ValueError:
        return 0


def _unescape(field: str) -> str:
    # mountinfo octal-escapes space, tab, newline and backslash in paths.
    out, i = [], 0
    while i < len(field):
        if field[i] == "\\" and i + 3 < len(field) and field[i + 1 : i + 4].isdigit():
            out.append(chr(int(field[i + 1 : i + 4], 8)))
            i += 4
        else:
            out.append(field[i])
            i += 1
    return "".join(out)


def parse_mountinfo(
    text: str,
) -> tuple[dict[str, list[MountOut]], dict[str, list[MountOut]]]:
    """Mounts keyed by "major:minor" and by source device basename.

    Both keys because btrfs reports an anonymous major:minor, so only its source
    (/dev/nvme1n1p2) ties it to a partition. Only mounts of a filesystem's root are
    kept, except on btrfs: a subvolume mount (Ubuntu's `/` is `subvol=@`) always has
    a non-root root, and dropping it would make a drive in use read as unmounted.
    Elsewhere a non-root root is a bind mount of a folder inside one already listed."""
    by_devno: dict[str, list[MountOut]] = {}
    by_source: dict[str, list[MountOut]] = {}
    for line in text.splitlines():
        left, sep, right = line.partition(" - ")
        if not sep:
            continue
        fields, tail = left.split(), right.split()
        if len(fields) < 6 or len(tail) < 2:
            continue
        if fields[3] != "/" and tail[0] != "btrfs":
            continue
        mount = MountOut(
            mount_point=_unescape(fields[4]),
            fs_type=tail[0],
            read_only="ro" in fields[5].split(","),
        )
        by_devno.setdefault(fields[2], []).append(mount)
        source = _unescape(tail[1])
        if source.startswith("/dev/"):
            by_source.setdefault(source.rsplit("/", 1)[-1], []).append(mount)
    return by_devno, by_source


def parse_swaps(text: str) -> set[str]:
    names = set()
    for line in text.splitlines()[1:]:
        parts = line.split()
        if parts and parts[0].startswith("/dev/"):
            names.add(parts[0].rsplit("/", 1)[-1])
    return names


def parse_udev(text: str) -> dict[str, str]:
    props = {}
    for line in text.splitlines():
        if line.startswith("E:"):
            key, _, value = line[2:].partition("=")
            props[key] = value
    return props


class _Context:
    def __init__(
        self,
        by_devno: dict[str, list[MountOut]],
        by_source: dict[str, list[MountOut]],
        swaps: set[str],
        udev: Path | None,
        dm_names: dict[str, str],
    ) -> None:
        self.by_devno = by_devno
        self.by_source = by_source
        self.swaps = swaps
        self.udev = udev
        self.dm_names = dm_names

    def props(self, devno: str | None) -> dict[str, str] | None:
        if self.udev is None or not devno:
            return None
        raw = _read(self.udev / f"b{devno}")
        return None if raw is None else parse_udev(raw)

    def usage(self, name: str, dev_dir: Path) -> tuple[_Usage, dict[str, str]]:
        devno = _read(dev_dir / "dev")
        probed = self.props(devno)
        props = probed or {}
        aliases = {name, self.dm_names.get(name, "")} - {""}
        mounts: list[MountOut] = list(self.by_devno.get(devno or "", []))
        for alias in aliases:
            for m in self.by_source.get(alias, []):
                if m not in mounts:
                    mounts.append(m)
        holders = _children(dev_dir / "holders")
        usage = _Usage(
            name=name,
            size_bytes=_size(dev_dir),
            fs_type=props.get("ID_FS_TYPE") or None,
            fs_label=props.get("ID_FS_LABEL") or None,
            udev_probed=probed is not None,
            mounts=mounts[:MAX_MOUNTS],
            swap=bool(aliases & self.swaps),
            holders=holders,
        )
        return usage, props


def _children(path: Path) -> list[str]:
    # A device unplugged mid-read loses its folders; that is an absent entry, not a 500.
    try:
        return sorted(p.name for p in path.iterdir())
    except OSError:
        return []


def _temp_c(dev_dir: Path) -> float | None:
    # NVMe puts hwmon on the controller class device (device/hwmonN); drivetemp puts
    # it on the classless SCSI device, which sysfs nests as device/hwmon/hwmonN.
    base = dev_dir / "device"
    for pattern in ("hwmon[0-9]*", "hwmon/hwmon[0-9]*"):
        for hw in sorted(base.glob(pattern)):
            raw = _read(hw / "temp1_input")
            if raw and raw.lstrip("-").isdigit():
                return int(raw) / 1000
    return None


def _used(u: _Usage) -> bool:
    return bool(u.mounts or u.swap or u.holders)


def read_block_devices(
    sysblock: Path = Path("/sys/block"),
    host_proc: Path | None = None,
    udev_data: Path | None = None,
) -> BlockDevicesReport:
    if host_proc is None:
        host_proc = Path(os.environ.get("HOST_PROC", "/host/proc"))
    if udev_data is None:
        udev_data = Path(os.environ.get("HOST_UDEV_DATA", "/host/run/udev/data"))
    errors: list[str] = []
    mountinfo = _read(host_proc / "1" / "mountinfo")
    if mountinfo is None:
        errors.append(f"{host_proc}/1/mountinfo unreadable: mount points unknown")
    by_devno, by_source = parse_mountinfo(mountinfo or "")
    swaps = parse_swaps(_read(host_proc / "swaps") or "")
    udev = udev_data if udev_data.is_dir() else None
    if udev is None:
        errors.append(f"{udev_data} not mounted: filesystem types unknown")
    try:
        names = sorted(p.name for p in sysblock.iterdir())
    except OSError as exc:
        return BlockDevicesReport(
            drives=[], mapped=[], udev_read=udev is not None, errors=[*errors, str(exc)]
        )
    dm_names = {
        n: dm
        for n in names
        if n.startswith("dm-") and (dm := _read(sysblock / n / "dm" / "name"))
    }
    ctx = _Context(by_devno, by_source, swaps, udev, dm_names)

    drives: list[DriveOut] = []
    mapped: list[MappedOut] = []
    for name in names:
        dev_dir = sysblock / name
        # NVMe native-multipath path nodes (nvme0c0n1) are the same namespace again.
        if name.startswith(_SKIP_PREFIXES) or _read(dev_dir / "hidden") == "1":
            continue
        usage, props = ctx.usage(name, dev_dir)
        base = usage.model_dump()
        if name.startswith(_MAPPED_PREFIXES):
            mapped.append(
                MappedOut(
                    **base,
                    dm_name=dm_names.get(name),
                    slaves=_children(dev_dir / "slaves"),
                )
            )
            continue
        partitions = []
        for child in _children(dev_dir):
            part_dir = dev_dir / child
            if not (part_dir / "partition").is_file():
                continue
            pusage, _ = ctx.usage(part_dir.name, part_dir)
            partitions.append(PartitionOut(**pusage.model_dump()))
        drive = DriveOut(
            **base,
            model=_read(dev_dir / "device" / "model") or None,
            rotational=_flag(dev_dir / "queue" / "rotational"),
            removable=_flag(dev_dir / "removable"),
            temp_c=_temp_c(dev_dir),
            partition_table=props.get("ID_PART_TABLE_TYPE") or None,
            partitions=partitions,
        )
        drive.in_use = _used(drive) or any(_used(p) for p in partitions)
        drives.append(drive)
    return BlockDevicesReport(
        drives=drives, mapped=mapped, udev_read=udev is not None, errors=errors
    )
