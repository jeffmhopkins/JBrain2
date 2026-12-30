"""The drive list: sysfs + host mountinfo + udev, against a fake host tree."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.block_devices import (
    BlockDevicesReport,
    parse_mountinfo,
    parse_swaps,
    read_block_devices,
)
from supervisor.config import Settings
from tests.conftest import AUTH, TOKEN, FakeGateway

if TYPE_CHECKING:
    from pathlib import Path

TB2 = 2_000_398_934_016

# The main drive: EFI + a root partition holding LVM, and swap on a partition. The
# root LV is mounted at / with docker's bind mount of a folder inside it (root field
# not "/"), which must not be listed again.
MOUNTINFO = (
    "22 1 252:0 / / rw,relatime shared:1 - ext4 /dev/mapper/ubuntu--vg-ubuntu--lv rw\n"
    "23 22 259:1 / /boot/efi rw,relatime shared:2 - vfat /dev/nvme0n1p1 rw\n"
    "40 22 252:0 /var/lib/docker/volumes /mnt/v rw,relatime - ext4 /dev/mapper/x rw\n"
    "41 22 0:45 / /srv/my\\040data rw,relatime - btrfs /dev/nvme9n1p1 rw\n"
    "50 22 0:5 / /proc rw - proc proc rw\n"
    "51 22 0:46 /@data /data rw,relatime - btrfs /dev/nvme8n1p1 rw,subvol=/@data\n"
)
SWAPS = (
    "Filename\tType\tSize\tUsed\tPriority\n/dev/nvme0n1p3  partition\t8388604\t0\t-2\n"
)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _disk(sysblock: Path, name: str, devno: str, size: int, model: str | None) -> Path:
    d = sysblock / name
    _write(d / "dev", f"{devno}\n")
    _write(d / "size", f"{size // 512}\n")
    _write(d / "removable", "0\n")
    _write(d / "queue" / "rotational", "0\n")
    if model is not None:
        _write(d / "device" / "model", f"{model}   \n")
    (d / "holders").mkdir(exist_ok=True)
    return d


def _part(
    disk: Path, name: str, devno: str, size: int, holders: tuple[str, ...] = ()
) -> None:
    p = disk / name
    _write(p / "dev", f"{devno}\n")
    _write(p / "size", f"{size // 512}\n")
    _write(p / "partition", "1\n")
    (p / "holders").mkdir(parents=True, exist_ok=True)
    for h in holders:
        (p / "holders" / h).mkdir()


def _host(tmp_path: Path, *, second: str, udev: bool = True) -> tuple[Path, Path, Path]:
    sysblock, proc, udev_dir = tmp_path / "sys", tmp_path / "proc", tmp_path / "udev"
    main = _disk(sysblock, "nvme0n1", "259:0", TB2, "Samsung SSD 990 PRO 2TB")
    _write(main / "device" / "hwmon2" / "temp1_input", "41850\n")
    _part(main, "nvme0n1p1", "259:1", 1_127_219_200)
    _part(main, "nvme0n1p2", "259:2", 1_990_000_000_000, holders=("dm-0",))
    _part(main, "nvme0n1p3", "259:3", 8_589_934_592)
    dm = sysblock / "dm-0"
    _write(dm / "dev", "252:0\n")
    _write(dm / "size", f"{1_990_000_000_000 // 512}\n")
    _write(dm / "dm" / "name", "ubuntu--vg-ubuntu--lv\n")
    (dm / "slaves" / "nvme0n1p2").mkdir(parents=True)
    _write(sysblock / "loop0" / "size", "100\n")
    other = _disk(sysblock, "nvme1n1", "259:4", TB2, "WD_BLACK SN850X 2000GB")
    if second == "ntfs":
        _part(other, "nvme1n1p1", "259:5", TB2 - 1_048_576)
    _write(proc / "1" / "mountinfo", MOUNTINFO)
    _write(proc / "swaps", SWAPS)
    if udev:
        _write(udev_dir / "b259:0", "E:ID_PART_TABLE_TYPE=gpt\n")
        _write(udev_dir / "b259:1", "E:ID_FS_TYPE=vfat\nE:ID_FS_LABEL=\n")
        _write(udev_dir / "b259:2", "E:ID_FS_TYPE=LVM2_member\n")
        _write(udev_dir / "b252:0", "E:ID_FS_TYPE=ext4\n")
        if second == "ntfs":
            _write(udev_dir / "b259:4", "E:ID_PART_TABLE_TYPE=gpt\n")
            _write(udev_dir / "b259:5", "E:ID_FS_TYPE=ntfs\nE:ID_FS_LABEL=Games\n")
    return sysblock, proc, udev_dir


def _by_name(report: BlockDevicesReport) -> dict[str, object]:
    return {d.name: d for d in report.drives}


def test_main_drive_layout_lvm_swap_and_mounts(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    report = read_block_devices(sysblock, proc, udev)
    assert [d.name for d in report.drives] == ["nvme0n1", "nvme1n1"]  # loop0 skipped
    main = report.drives[0]
    assert main.model == "Samsung SSD 990 PRO 2TB"
    assert main.size_bytes == TB2 and main.temp_c == 41.85
    assert main.partition_table == "gpt" and main.in_use and main.udev_probed
    efi, lvm, swap = main.partitions
    assert efi.fs_type == "vfat" and efi.fs_label is None
    assert [m.mount_point for m in efi.mounts] == ["/boot/efi"]
    assert lvm.fs_type == "LVM2_member" and lvm.holders == ["dm-0"] and not lvm.mounts
    assert swap.swap
    (root,) = report.mapped
    assert root.dm_name == "ubuntu--vg-ubuntu--lv" and root.slaves == ["nvme0n1p2"]
    # The docker bind mount of a folder inside / is not a second home for the LV.
    assert [m.mount_point for m in root.mounts] == ["/"]
    assert report.udev_read and report.errors == []


def test_blank_second_drive_reads_as_unused(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    second = read_block_devices(sysblock, proc, udev).drives[1]
    assert second.model == "WD_BLACK SN850X 2000GB"
    assert not second.in_use
    assert second.partitions == [] and second.partition_table is None
    assert second.fs_type is None
    assert second.udev_probed is False  # no record: unknown, not blank


def test_btrfs_subvolume_mount_counts_as_in_use(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    d = _disk(sysblock, "nvme8n1", "259:8", TB2, None)
    _part(d, "nvme8n1p1", "259:11", TB2)
    (drive,) = [
        d
        for d in read_block_devices(sysblock, proc, udev).drives
        if d.name == "nvme8n1"
    ]
    assert drive.in_use
    assert [m.mount_point for m in drive.partitions[0].mounts] == ["/data"]


def test_multipath_path_nodes_and_sata_temp(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    _write(_disk(sysblock, "nvme1c1n1", "", TB2, None) / "hidden", "1\n")
    sda = _disk(sysblock, "sda", "8:0", TB2, "ST2000")
    _write(sda / "device" / "hwmon" / "hwmon5" / "temp1_input", "30000\n")
    drives = _by_name(read_block_devices(sysblock, proc, udev))
    assert "nvme1c1n1" not in drives
    assert drives["sda"].temp_c == 30.0  # type: ignore[attr-defined]


def test_second_drive_with_data_shows_its_filesystem(tmp_path: Path) -> None:
    # Unmounted but formatted: the case where formatting it would destroy data.
    sysblock, proc, udev = _host(tmp_path, second="ntfs")
    second = read_block_devices(sysblock, proc, udev).drives[1]
    (part,) = second.partitions
    assert second.partition_table == "gpt"
    assert part.fs_type == "ntfs" and part.fs_label == "Games"
    assert not second.in_use  # present, not mounted


def test_without_udev_types_are_unknown_not_absent(tmp_path: Path) -> None:
    sysblock, proc, _ = _host(tmp_path, second="ntfs", udev=False)
    report = read_block_devices(sysblock, proc, tmp_path / "missing")
    assert not report.udev_read
    assert any("filesystem types unknown" in e for e in report.errors)
    assert report.drives[1].partitions[0].fs_type is None


def test_missing_mountinfo_is_reported(tmp_path: Path) -> None:
    sysblock, _, udev = _host(tmp_path, second="blank")
    report = read_block_devices(sysblock, tmp_path / "noproc", udev)
    assert any("mount points unknown" in e for e in report.errors)
    assert len(report.drives) == 2


def test_unreadable_sysblock_is_an_error_not_a_crash(tmp_path: Path) -> None:
    report = read_block_devices(tmp_path / "nosys", tmp_path, tmp_path)
    assert report.drives == [] and report.errors


def test_mountinfo_btrfs_matches_by_source_and_unescapes() -> None:
    by_devno, by_source = parse_mountinfo(MOUNTINFO)
    assert [m.mount_point for m in by_source["nvme9n1p1"]] == ["/srv/my data"]
    assert "0:5" in by_devno  # proc is kept by devno but has no /dev source
    assert "proc" not in by_source


def test_btrfs_partition_gets_its_mount(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    d = _disk(sysblock, "nvme9n1", "259:9", TB2, None)
    _part(d, "nvme9n1p1", "259:10", TB2)
    drive = _by_name(read_block_devices(sysblock, proc, udev))["nvme9n1"]
    assert drive.model is None  # type: ignore[attr-defined]
    assert drive.in_use  # type: ignore[attr-defined]


def test_parse_swaps_skips_header_and_files() -> None:
    text = "Filename Type\n/dev/sda2 partition 1 0 -2\n/swap.img file 1 0 -3\n"
    assert parse_swaps(text) == {"sda2"}


def test_route_requires_the_token_and_serves(tmp_path: Path) -> None:
    sysblock, proc, udev = _host(tmp_path, second="blank")
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        block_devices=lambda: read_block_devices(sysblock, proc, udev),
    )
    with TestClient(app) as client:
        assert client.get("/disk/devices").status_code == 401
        body = client.get("/disk/devices", headers=AUTH).json()
    assert [d["name"] for d in body["drives"]] == ["nvme0n1", "nvme1n1"]
    assert body["drives"][1]["in_use"] is False
