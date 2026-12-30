"""backup.sh retention and the differential blob store, run for real in a tmp dir.

backup.sh keeps its pruning and store collection as POSIX functions and stops
before touching docker when sourced with BACKUP_LIB_ONLY=1, so these drive the
shipped code against fake files with a fixed "now" rather than a copy of it.
restore.sh's tarball pick is lifted out of the script by its markers for the same
reason: the rule that matters is the one the box runs.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"

pytestmark = pytest.mark.skipif(
    shutil.which("sh") is None or shutil.which("bash") is None,
    reason="needs sh and bash",
)

NOW = datetime(2026, 10, 4, 12, 0, 0, tzinfo=UTC)
# Not UTC on purpose: stamps must come out UTC whatever zone the writer runs in.
ENV = {**os.environ, "TZ": "America/New_York", "BACKUP_LIB_ONLY": "1"}


def _stamp(at: datetime) -> str:
    return at.strftime("%Y%m%d-%H%M%S")


def _lib(script: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", "-c", f'set -eu; . "{DEPLOY / "backup.sh"}"; {script}'],
        cwd=cwd,
        env=ENV,
        capture_output=True,
        text=True,
        check=False,
    )


def _prune(d: Path, keep_days: int = 14) -> subprocess.CompletedProcess[str]:
    run = _lib(f"prune_backups . {int(NOW.timestamp())} {keep_days}", d)
    assert run.returncode == 0, run.stderr
    return run


def _names(d: Path, prefix: str, suffix: str) -> set[str]:
    return {
        p.name[len(prefix) : -len(suffix)]
        for p in d.iterdir()
        if p.name.startswith(prefix) and p.name.endswith(suffix)
    }


def test_keeps_everything_recent_then_newest_per_day(tmp_path: Path) -> None:
    # Fourteen updates a day for twenty days: the load that filled the disk.
    stamps = [
        _stamp(NOW - timedelta(days=day, hours=hour))
        for day in range(20)
        for hour in range(0, 24, 2)
        if (NOW - timedelta(days=day, hours=hour)) <= NOW
    ]
    for s in stamps:
        (tmp_path / f"jbrain-{s}.dump").touch()
    (tmp_path / "backup.log").touch()

    _prune(tmp_path)

    kept = _names(tmp_path, "jbrain-", ".dump")
    recent = {s for s in stamps if NOW - _parse(s) <= timedelta(hours=48)}
    assert recent <= kept
    older = kept - recent
    # One per calendar day, the newest of it, back to the 14-day floor and no further.
    days = [s[:8] for s in older]
    assert len(days) == len(set(days))
    for s in older:
        same_day = [t for t in stamps if t[:8] == s[:8]]
        assert s == max(same_day)
    floor = (NOW - timedelta(days=14)).strftime("%Y%m%d")
    assert min(days) == floor
    assert all(s[:8] >= floor for s in kept)
    # A day whose newest backup sits inside the 48 h window keeps nothing older.
    two_days_ago = (NOW - timedelta(days=2)).strftime("%Y%m%d")
    assert {s for s in older if s[:8] == two_days_ago} == set()
    # Files that are not ours are never touched.
    assert (tmp_path / "backup.log").exists()


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)


def test_the_only_dump_of_a_day_survives(tmp_path: Path) -> None:
    lone = _stamp(NOW - timedelta(days=9, hours=3))
    (tmp_path / f"jbrain-{lone}.dump").touch()
    _prune(tmp_path)
    assert _names(tmp_path, "jbrain-", ".dump") == {lone}


def test_blob_tarballs_follow_the_same_rule_and_take_their_sha(tmp_path: Path) -> None:
    morning = _stamp(NOW - timedelta(days=5, hours=6))
    evening = _stamp(NOW - timedelta(days=5, hours=1))
    for s in (morning, evening):
        (tmp_path / f"jbrain-{s}.dump").touch()
        (tmp_path / f"blobs-{s}.tar.gz").touch()
        (tmp_path / f"blobs-{s}.sha").write_text("fp\n")

    run = _prune(tmp_path)

    assert _names(tmp_path, "blobs-", ".tar.gz") == {evening}
    assert _names(tmp_path, "blobs-", ".sha") == {evening}
    assert f"pruned blobs-{morning}.tar.gz" in run.stdout


def test_a_tarball_a_kept_dump_restores_with_is_never_pruned(tmp_path: Path) -> None:
    # Blobs unchanged for weeks: one old tarball covers every dump since. Its own day
    # is past the floor, but the oldest kept dump restores with it.
    old_blob = _stamp(NOW - timedelta(days=30))
    (tmp_path / f"blobs-{old_blob}.tar.gz").touch()
    dumps = [_stamp(NOW - timedelta(days=d)) for d in range(0, 20)]
    for s in dumps:
        (tmp_path / f"jbrain-{s}.dump").touch()
        # Each skipped run recorded the tarball it reuses.
        (tmp_path / f"jbrain-{s}.blobs").write_text(f"{old_blob}\n")
    gone_blob = _stamp(NOW - timedelta(days=31))
    (tmp_path / f"blobs-{gone_blob}.tar.gz").touch()

    _prune(tmp_path)

    assert _names(tmp_path, "blobs-", ".tar.gz") == {old_blob}


def test_older_than_keep_days_goes(tmp_path: Path) -> None:
    old = _stamp(NOW - timedelta(days=15))
    (tmp_path / f"jbrain-{old}.dump").touch()
    (tmp_path / f"blobs-{old}.tar.gz").touch()
    _prune(tmp_path)
    assert list(tmp_path.iterdir()) == []


FAKE_DOCKER = r"""#!/bin/sh
# Stands in for the docker CLI backup.sh calls; behavior set by FAKE_* env vars.
# The blob sync runs the REAL script backup.sh hands to `sh -c`, on FAKE_VOLUME.
case "$1" in
  compose)
    [ -n "${FAKE_PGDUMP_FAIL:-}" ] && { printf 'partial'; exit 1; }
    printf 'dump-bytes'
    ;;
  volume)
    [ -n "${FAKE_NO_VOLUME:-}" ] && exit 1
    exit 0
    ;;
  run)
    case "$*" in *drop_caches*)
      echo "$*" >> "$FAKE_DROP_LOG"
      exit "${FAKE_DROP_RC:-0}" ;;
    esac
    case "$*" in *jbrain_owner_keys*)
      [ -n "${FAKE_KEYS_FAIL:-}" ] && exit 1
      [ -z "${FAKE_KEYS:-}" ] && { echo none; exit 0; }
      for a in "$@"; do
        case "$a" in *:/out) out="${a%:/out}" ;; esac
      done
      while [ "$1" != "-c" ]; do shift; done
      script="$2"
      shift 6
      exec sh -c "$script" -- "$FAKE_KEYS/keys" "$FAKE_KEYS/site" "$out" "$1"
    esac
    out=""
    for a in "$@"; do
      case "$a" in *:/out) out="${a%:/out}" ;; esac
    done
    while [ "$1" != "-c" ]; do shift; done
    script="$2"
    # -c SCRIPT -- /blobs /out STAMP
    shift 5
    [ -n "${FAKE_SYNC_FAIL:-}" ] && exit 1
    sh -c "$script" -- "$FAKE_VOLUME" "$out" "$1"
    ;;
esac
"""


def _backup(root: Path, **fake: str) -> subprocess.CompletedProcess[str]:
    """Run backup.sh's main path against `root` with the fake docker first on PATH."""
    bindir = root / "bin"
    bindir.mkdir(exist_ok=True)
    docker = bindir / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(0o755)
    env = {k: v for k, v in ENV.items() if k != "BACKUP_LIB_ONLY"}
    env.update(fake)
    env["JBRAIN_DIR"] = str(root)
    # Never the real one: a test must not empty the machine's cache.
    drop = root / "drop_caches"
    drop.write_text("")
    env.setdefault("JBRAIN_DROP_CACHES", str(drop))
    env["PATH"] = f"{bindir}:{env['PATH']}"
    return subprocess.run(
        ["sh", str(DEPLOY / "backup.sh")],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _temps(backups: Path) -> list[str]:
    return [
        p.name
        for p in backups.iterdir()
        if p.name.startswith(".") and p.name != ".backup.lock"
    ]


def _finals(backups: Path) -> list[str]:
    return sorted(p.name for p in backups.iterdir() if not p.name.startswith("."))


def _volume(root: Path, files: dict[str, str]) -> Path:
    vol = root / "volume"
    for name, body in files.items():
        f = vol / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
    return vol


def _store(backups: Path) -> dict[str, str]:
    store = backups / "blobstore"
    return {
        str(p.relative_to(store)): p.read_text()
        for p in store.rglob("*")
        if p.is_file()
    }


def test_a_backup_writes_dump_manifest_and_store_with_a_utc_stamp(
    tmp_path: Path,
) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one", "ef/gh/efgh2": "two two"})
    before = datetime.now(UTC).replace(microsecond=0)
    run = _backup(tmp_path, FAKE_VOLUME=str(vol))
    assert run.returncode == 0, run.stderr
    backups = tmp_path / "backups"
    (dump,) = _names(backups, "jbrain-", ".dump")
    # The UTC clock, though the writer's TZ is New York.
    assert abs(_parse(dump) - before) < timedelta(minutes=1)
    assert _finals(backups) == [
        "blobs-" + dump + ".list",
        "blobstore",
        f"jbrain-{dump}.blobs",
        f"jbrain-{dump}.dump",
    ]
    assert (backups / f"jbrain-{dump}.blobs").read_text().strip() == f"store:{dump}"
    assert _store(backups) == {"ab/cd/abcd1": "one", "ef/gh/efgh2": "two two"}
    listed = (backups / f"blobs-{dump}.list").read_text().splitlines()
    assert [ln.split(" ", 2)[0::2] for ln in listed] == [
        ["3", "./ab/cd/abcd1"],
        ["7", "./ef/gh/efgh2"],
    ]
    assert "2 new or changed files copied" in run.stdout
    # No temp file outlives a successful run.
    assert _temps(backups) == []


def test_the_next_backup_copies_only_what_is_new(tmp_path: Path) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    assert _backup(tmp_path, FAKE_VOLUME=str(vol)).returncode == 0
    time.sleep(1.1)  # a fresh stamp for the second backup
    _volume(tmp_path, {"ef/gh/efgh2": "two"})
    run = _backup(tmp_path, FAKE_VOLUME=str(vol))
    assert run.returncode == 0, run.stderr
    assert "1 new or changed files copied" in run.stdout
    backups = tmp_path / "backups"
    assert _store(backups) == {"ab/cd/abcd1": "one", "ef/gh/efgh2": "two"}
    assert len(_names(backups, "blobs-", ".list")) == 2


def _dropped(root: Path) -> bool:
    return (root / "drop_caches").read_text() == "3\n"


def test_the_nightly_gives_back_the_cache_its_copies_left(tmp_path: Path) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    assert "page cache cleared" in _backup(tmp_path, FAKE_VOLUME=str(vol)).stdout
    assert _dropped(tmp_path)

    time.sleep(1.1)  # a fresh stamp for the second backup
    # Nothing new was copied, so there is nothing to give back.
    assert _backup(tmp_path, FAKE_VOLUME=str(vol)).returncode == 0
    assert not _dropped(tmp_path)


def test_a_failed_sync_gives_its_cache_back_too(tmp_path: Path) -> None:
    run = _backup(tmp_path, FAKE_VOLUME=str(tmp_path), FAKE_SYNC_FAIL="1")
    assert run.returncode == 1 and _dropped(tmp_path)


def test_an_updates_backup_leaves_the_cache_to_the_update(tmp_path: Path) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    run = _backup(tmp_path, FAKE_VOLUME=str(vol), BACKUP_DB_ONLY="1")
    assert run.returncode == 0 and "1 new or changed" in run.stdout
    assert not _dropped(tmp_path)


@pytest.mark.parametrize("rc", ["0", "1"])
def test_in_a_container_the_cache_is_dropped_by_a_helper(
    tmp_path: Path, rc: str
) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    log = tmp_path / "drops"
    run = _backup(
        tmp_path,
        FAKE_VOLUME=str(vol),
        JBRAIN_DROP_CACHES=str(tmp_path / "read-only" / "drop_caches"),
        FAKE_DROP_LOG=str(log),
        FAKE_DROP_RC=rc,
    )
    assert "--privileged --network none" in log.read_text()
    # A helper that cannot run costs a warning, never the backup.
    assert run.returncode == 0, run.stderr
    assert ("could not clear" in run.stderr) is (rc == "1")
    assert "backup complete" in run.stdout


def test_the_store_drops_what_no_kept_manifest_names(tmp_path: Path) -> None:
    store = tmp_path / "blobstore" / "ab"
    store.mkdir(parents=True)
    (store / "kept").write_text("k")
    (store / "gone").write_text("g")
    dump = _stamp(NOW - timedelta(days=1))
    (tmp_path / f"jbrain-{dump}.dump").touch()
    (tmp_path / f"jbrain-{dump}.blobs").write_text(f"store:{dump}\n")
    (tmp_path / f"blobs-{dump}.list").write_text("1 1 ./ab/kept\n")
    old = _stamp(NOW - timedelta(days=20))
    (tmp_path / f"jbrain-{old}.dump").touch()
    (tmp_path / f"jbrain-{old}.blobs").write_text(f"store:{old}\n")
    (tmp_path / f"blobs-{old}.list").write_text("1 1 ./ab/gone\n")

    run = _prune(tmp_path)

    assert _names(tmp_path, "blobs-", ".list") == {dump}
    assert (store / "kept").exists() and not (store / "gone").exists()
    assert "pruned 1 files from blobstore" in run.stdout


def test_a_store_with_no_manifest_is_never_emptied(tmp_path: Path) -> None:
    store = tmp_path / "blobstore" / "ab"
    store.mkdir(parents=True)
    (store / "x").write_text("x")
    _prune(tmp_path)
    assert (store / "x").exists()


def test_a_backup_with_no_blob_volume_records_none(tmp_path: Path) -> None:
    run = _backup(tmp_path, FAKE_NO_VOLUME="1")
    assert run.returncode == 0, run.stderr
    backups = tmp_path / "backups"
    (dump,) = _names(backups, "jbrain-", ".dump")
    assert (backups / f"jbrain-{dump}.blobs").read_text().strip() == "none"


def test_a_failed_dump_leaves_no_final_named_file(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    # A good backup outside the 48 h window: a 0-byte dump from a failed pg_dump used
    # to land as the newest final-named file and get it pruned.
    good = _stamp(datetime.now(UTC) - timedelta(days=3))
    (backups / f"jbrain-{good}.dump").write_text("good")
    (backups / f"jbrain-{good}.blobs").write_text("none\n")
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})

    run = _backup(tmp_path, FAKE_VOLUME=str(vol), FAKE_PGDUMP_FAIL="1")

    assert run.returncode != 0
    assert _finals(backups) == [f"jbrain-{good}.blobs", f"jbrain-{good}.dump"]
    assert _temps(backups) == []


@pytest.mark.parametrize("db_only", ["", "1"])
def test_a_failed_sync_keeps_the_dump_alone(tmp_path: Path, db_only: str) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    run = _backup(
        tmp_path, FAKE_VOLUME=str(vol), FAKE_SYNC_FAIL="1", BACKUP_DB_ONLY=db_only
    )
    # Only an update carries on: reset and import wipe the volume next.
    assert (run.returncode == 0) == (db_only == "1"), run.stderr
    backups = tmp_path / "backups"
    (dump,) = _names(backups, "jbrain-", ".dump")
    # No manifest names a failed sync, and restore leaves the volume alone for db-only.
    assert (backups / f"jbrain-{dump}.blobs").read_text().strip() == "db-only"
    assert _names(backups, "blobs-", ".list") == set()
    assert "attachment backup failed" in run.stderr
    assert _temps(backups) == []


def test_a_changed_file_is_copied_again(tmp_path: Path) -> None:
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    assert _backup(tmp_path, FAKE_VOLUME=str(vol)).returncode == 0
    time.sleep(1.1)
    _volume(tmp_path, {"ab/cd/abcd1": "one, longer"})
    run = _backup(tmp_path, FAKE_VOLUME=str(vol))
    assert "1 new or changed files copied" in run.stdout
    assert _store(tmp_path / "backups") == {"ab/cd/abcd1": "one, longer"}


def test_an_upload_still_in_its_temp_file_is_not_backed_up(tmp_path: Path) -> None:
    vol = _volume(
        tmp_path,
        {"ab/cd/abcd1": "one", "ab/cd/abcd2.tmp": "half", ".incoming-x.tmp": "h"},
    )
    assert _backup(tmp_path, FAKE_VOLUME=str(vol)).returncode == 0
    assert _store(tmp_path / "backups") == {"ab/cd/abcd1": "one"}


def test_the_store_keeps_what_an_unfinished_sync_has_copied(tmp_path: Path) -> None:
    store = tmp_path / "blobstore" / "ab"
    store.mkdir(parents=True)
    for name in ("old", "new", "next.part"):
        (store / name).write_text(name)
    dump = _stamp(NOW - timedelta(days=1))
    (tmp_path / f"jbrain-{dump}.dump").touch()
    (tmp_path / f"blobs-{dump}.list").write_text("1 1 ./ab/old\n")
    # Another backup's sync is mid-copy: its path list is whole, its manifest not yet.
    (tmp_path / ".blobs-20991231-000000.paths.tmp").write_text("./ab/new\n./ab/next\n")
    # And one that has finished copying but not yet named its manifest.
    (store / "done").write_text("done")
    (tmp_path / ".blobs-20991231-000001.list.tmp").write_text("4 1 ./ab/done\n")

    _prune(tmp_path)

    assert sorted(p.name for p in store.iterdir()) == [
        "done",
        "new",
        "next.part",
        "old",
    ]


def test_a_second_backup_waits_for_the_first(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    lock = backups / ".backup.lock"
    lock.touch()
    with subprocess.Popen(["flock", str(lock), "sleep", "5"]) as holder:
        time.sleep(0.3)
        bindir = tmp_path / "bin"
        bindir.mkdir()
        (bindir / "docker").write_text(FAKE_DOCKER)
        (bindir / "docker").chmod(0o755)
        env = {k: v for k, v in ENV.items() if k != "BACKUP_LIB_ONLY"}
        env.update(
            JBRAIN_DIR=str(tmp_path),
            PATH=f"{bindir}:{env['PATH']}",
            FAKE_NO_VOLUME="1",
        )
        with pytest.raises(subprocess.TimeoutExpired):
            subprocess.run(
                ["sh", str(DEPLOY / "backup.sh")],
                cwd=tmp_path,
                env=env,
                capture_output=True,
                timeout=1.5,
                check=False,
            )
        holder.kill()
    assert _names(backups, "jbrain-", ".dump") == set()


def test_pairing_keys_go_with_their_dump(tmp_path: Path) -> None:
    for name in (
        "jbrain-20260801-070000.dump",
        "owner-keys-20260801-070000.tar",
        "jbrain-20261003-070000.dump",
        "owner-keys-20261003-070000.tar",
    ):
        (tmp_path / name).touch()
    _prune(tmp_path)
    assert _finals(tmp_path) == [
        "jbrain-20261003-070000.dump",
        "owner-keys-20261003-070000.tar",
    ]


def test_prune_clears_day_old_temp_files_but_not_a_live_one(tmp_path: Path) -> None:
    stale = tmp_path / ".jbrain-20261001-000000.dump.tmp"
    live = tmp_path / ".blobs-20261004-115900.tar.gz.tmp"
    stale.touch()
    live.touch()
    two_days = (datetime.now(UTC) - timedelta(days=2)).timestamp()
    os.utime(stale, (two_days, two_days))
    _prune(tmp_path)
    assert not stale.exists() and live.exists()


def test_the_script_prunes_before_and_after_writing() -> None:
    code = [
        ln
        for ln in (DEPLOY / "backup.sh").read_text().splitlines()
        if not ln.lstrip().startswith("#")
    ]
    prunes = [i for i, ln in enumerate(code) if ln.startswith("prune_backups backups")]
    dump = next(i for i, ln in enumerate(code) if "pg_dump" in ln)
    # Before: a full disk gets room for the dump. After: the new one is counted.
    assert len(prunes) == 2 and prunes[0] < dump < prunes[1]
    # The food tables are public data the box downloads again: no dump carries
    # their rows.
    assert "--exclude-table-data=app.food_refs" in code[dump + 1]
    # Busybox find in the alpine helper has no -printf.
    assert "-printf" not in "\n".join(code)


def test_prune_keeps_the_tarball_a_sidecar_names_and_drops_sidecars_with_dumps(
    tmp_path: Path,
) -> None:
    # The cross-zone case: the tarball's stamp sorts AFTER the dump's (written by a
    # local-time writer ahead of UTC), so "newest at or before" would miss it.
    dump = _stamp(NOW - timedelta(days=5))
    paired = _stamp(NOW - timedelta(days=5) + timedelta(hours=4))
    (tmp_path / f"jbrain-{dump}.dump").touch()
    (tmp_path / f"jbrain-{dump}.blobs").write_text(f"{paired}\n")
    (tmp_path / f"blobs-{paired}.tar.gz").touch()
    # A newer tarball the same day would otherwise make `paired` the older one.
    later = _stamp(NOW - timedelta(days=5) + timedelta(hours=6))
    (tmp_path / f"blobs-{later}.tar.gz").touch()
    old = _stamp(NOW - timedelta(days=20))
    (tmp_path / f"jbrain-{old}.dump").touch()
    (tmp_path / f"jbrain-{old}.blobs").write_text("none\n")
    orphan = _stamp(NOW - timedelta(days=4))
    (tmp_path / f"jbrain-{orphan}.blobs").write_text("none\n")

    _prune(tmp_path)

    assert paired in _names(tmp_path, "blobs-", ".tar.gz")
    assert _names(tmp_path, "jbrain-", ".blobs") == {dump}


def _restore_pick(backups: Path, stamp: str) -> str:
    text = (DEPLOY / "restore.sh").read_text()
    match = re.search(
        r"^# --- pick the blob archive.*?^# --- end pick ---\n", text, re.S | re.M
    )
    assert match, "restore.sh lost its blob archive selection"
    run = subprocess.run(
        [
            "bash",
            "-c",
            f'set -euo pipefail\n{match.group(0)}echo "${{BLOBS:-}}${{MANIFEST:-}}"',
        ],
        cwd=backups.parent,
        env={**ENV, "STAMP": stamp},
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    return run.stdout.strip()


CA_FILES = {
    "keys": ("owner-ca.key", "enroll-ca.key"),
    "site": ("owner-ca.crt", "enroll-ca.crt"),
}


def _owner_keys(root: Path) -> Path:
    vol = root / "owner"
    for where, names in CA_FILES.items():
        (vol / where).mkdir(parents=True)
        for name in names:
            (vol / where / name).write_text(f"{root.name} {name}")
            (vol / where / name).chmod(0o600 if name.endswith(".key") else 0o644)
    (vol / "site" / "site.key").write_text("the leaf, made again by ensure")
    return vol


def test_the_pairing_keys_are_backed_up_root_only_and_restored(tmp_path: Path) -> None:
    box, other = tmp_path / "box", tmp_path / "other"
    box.mkdir()
    run = _backup(
        box, FAKE_VOLUME=str(_volume(box, {"a": "a"})), FAKE_KEYS=str(_owner_keys(box))
    )
    assert run.returncode == 0, run.stderr
    (archive,) = (box / "backups").glob("owner-keys-*.tar")
    assert archive.stat().st_mode & 0o777 == 0o600
    assert _temps(box / "backups") == []

    other.mkdir()
    vol = _owner_keys(other)
    text = (DEPLOY / "restore.sh").read_text()
    match = re.search(
        r"^# --- keys restore ---.*?^# --- end keys restore ---\n", text, re.S | re.M
    )
    assert match, "restore.sh lost its keys restore"
    restore = [
        "bash",
        "-c",
        f'{match.group(0)}sh -c "$KEYS_RESTORE" -- "$@"',
        "--",
        str(vol / "keys"),
        str(vol / "site"),
    ]
    subprocess.run([*restore, str(archive)], env=ENV, check=True)
    for where, names in CA_FILES.items():
        for name in names:
            got = vol / where / name
            assert got.read_text() == f"box {name}"
            assert got.stat().st_mode & 0o777 == (
                0o600 if name.endswith(".key") else 0o644
            )
    # The app's signing key goes along where there is one, and one that is not in the
    # archive leaves the box its own.
    signer = vol / "keys" / "app-signer.key"
    signer.write_text("other signer")
    subprocess.run([*restore, str(archive)], env=ENV, check=True)
    assert signer.read_text() == "other signer"
    (box / "owner" / "keys" / "app-signer.key").write_text("box signer")
    run = _backup(box, FAKE_VOLUME=str(box / "volume"), FAKE_KEYS=str(box / "owner"))
    assert run.returncode == 0, run.stderr
    newest = max((box / "backups").glob("owner-keys-*.tar"), key=lambda p: p.name)
    subprocess.run([*restore, str(newest)], env=ENV, check=True)
    assert signer.read_text() == "box signer"
    # A short archive replaces nothing.
    short = tmp_path / "short.tar"
    subprocess.run(
        ["tar", "cf", str(short), "-C", str(_owner_keys(tmp_path) / "keys"), "."],
        check=True,
    )
    assert subprocess.run([*restore, str(short)], env=ENV, check=False).returncode != 0
    assert (vol / "keys" / "owner-ca.key").read_text() == "box owner-ca.key"


def test_keys_that_cannot_be_backed_up_fail_the_nightly_but_not_an_update(
    tmp_path: Path,
) -> None:
    vol = str(_volume(tmp_path, {"a": "a"}))
    run = _backup(tmp_path, FAKE_VOLUME=vol, FAKE_KEYS_FAIL="1")
    assert run.returncode == 1 and "pairing keys were not backed up" in run.stderr
    # The dump is kept either way.
    assert len(list((tmp_path / "backups").glob("jbrain-*.dump"))) == 1
    run = _backup(tmp_path, FAKE_VOLUME=vol, FAKE_KEYS_FAIL="1", BACKUP_DB_ONLY="1")
    assert run.returncode == 0, run.stderr


def test_an_export_never_carries_the_pairing_keys() -> None:
    script = (DEPLOY / "export-inner.sh").read_text()
    assert "owner_keys" not in script and "owner_site" not in script


def test_a_store_restore_rebuilds_the_volume_from_its_manifest(tmp_path: Path) -> None:
    text = (DEPLOY / "restore.sh").read_text()
    match = re.search(
        r"^# --- store restore ---.*?^# --- end store restore ---\n", text, re.S | re.M
    )
    assert match, "restore.sh lost its store restore"
    store = tmp_path / "blobstore"
    for name in ("ab/cd/abcd1", "ef/gh/efgh2", "ef/gh/gone"):
        (store / name).parent.mkdir(parents=True, exist_ok=True)
        (store / name).write_text(name)
    manifest = tmp_path / "blobs-x.list"
    manifest.write_text("11 1 ./ab/cd/abcd1\n11 1 ./ef/gh/efgh2\n")
    vol = tmp_path / "volume"
    (vol / "zz").mkdir(parents=True)
    (vol / "zz" / "stale").write_text("stale")

    run = subprocess.run(
        [
            "bash",
            "-c",
            f'{match.group(0)}sh -c "$STORE_RESTORE" -- "$@"',
            "--",
            str(vol),
            str(store),
            str(manifest),
        ],
        env=ENV,
        capture_output=True,
        text=True,
        check=False,
    )

    assert run.returncode == 0, run.stderr
    assert sorted(str(p.relative_to(vol)) for p in vol.rglob("*") if p.is_file()) == [
        "ab/cd/abcd1",
        "ef/gh/efgh2",
    ]


def test_restore_uses_the_sidecar_over_stamp_order(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    # Dump stamped in UTC at 10:00; its blobs were archived by a writer whose local
    # stamps ran ahead, at "12:00". Ordering would pick the 09:00 tarball — older
    # than the dump's real blob state — and restore wipes /blobs before extracting.
    (backups / "jbrain-20261004-100000.dump").touch()
    (backups / "jbrain-20261004-100000.blobs").write_text("20261004-120000\n")
    for s in ("20261004-090000", "20261004-120000"):
        (backups / f"blobs-{s}.tar.gz").touch()
    assert _restore_pick(backups, "20261004-100000") == (
        "backups/blobs-20261004-120000.tar.gz"
    )


def test_restore_leaves_blobs_alone_when_the_pairing_is_none_or_gone(
    tmp_path: Path,
) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "blobs-20261004-090000.tar.gz").touch()
    (backups / "jbrain-20261004-100000.blobs").write_text("none\n")
    (backups / "jbrain-20261004-110000.blobs").write_text("20261004-105000\n")
    # No fallback to ordering once a sidecar has spoken: an empty pick means the
    # volume is not wiped.
    assert _restore_pick(backups, "20261004-100000") == ""
    assert _restore_pick(backups, "20261004-110000") == ""


def test_restore_without_a_sidecar_takes_only_the_same_stamp_tarball(
    tmp_path: Path,
) -> None:
    # A pre-sidecar dump always wrote its own same-stamp tarball; ordering across
    # stamps written in different zones could name an OLDER one, so nothing else counts.
    backups = tmp_path / "backups"
    backups.mkdir()
    for s in ("20260901-070000", "20261001-070000", "20261003-070000"):
        (backups / f"blobs-{s}.tar.gz").touch()
    (backups / "blobs-garbage.tar.gz").touch()

    pick = _restore_pick
    assert pick(backups, "20261003-070000") == "backups/blobs-20261003-070000.tar.gz"
    assert pick(backups, "20261002-235959") == ""
    assert pick(backups, "20260801-000000") == ""


def test_restore_takes_a_store_backup_from_its_manifest(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    (backups / "jbrain-20261004-100000.blobs").write_text("store:20261004-100000\n")
    (backups / "blobs-20261004-100000.list").write_text("1 1 ./ab/x\n")
    (backups / "jbrain-20261004-110000.blobs").write_text("store:20261004-110000\n")
    assert _restore_pick(backups, "20261004-100000") == (
        "backups/blobs-20261004-100000.list"
    )
    # A manifest that is gone leaves the volume alone rather than wiping it.
    assert _restore_pick(backups, "20261004-110000") == ""


def test_a_store_restore_checks_every_file_before_changing_anything() -> None:
    text = (DEPLOY / "restore.sh").read_text()
    check = text.index("are missing from the blobstore")
    stop = text.index("docker compose stop api worker")
    assert check < stop, "the store must be checked before the stack is touched"


def test_a_key_archive_cut_inside_its_last_file_is_refused(tmp_path: Path) -> None:
    text = (DEPLOY / "restore.sh").read_text()
    match = re.search(r"^KEYS_CHECK='.*?^'\n", text, re.S | re.M)
    assert match, "restore.sh lost its key archive check"
    assert text.index('sh -c "$KEYS_CHECK"') < text.index("docker compose stop api")
    keys = _owner_keys(tmp_path) / "keys"
    whole, cut = tmp_path / "whole.tar", tmp_path / "cut.tar"
    subprocess.run(["tar", "cf", whole, "-C", keys, "owner-ca.key"], check=True)
    cut.write_bytes(whole.read_bytes()[:515])
    check = ["bash", "-c", f'{match.group(0)}sh -c "$KEYS_CHECK" -- "$1"', "--"]
    ok = subprocess.run([*check, whole], env=ENV, capture_output=True, check=True)
    assert ok.stdout == b"owner-ca.key\n"
    bad = subprocess.run([*check, cut], env=ENV, capture_output=True, check=False)
    assert bad.returncode != 0 and bad.stdout == b""


def test_restore_reads_the_whole_archive_before_changing_anything() -> None:
    text = (DEPLOY / "restore.sh").read_text()
    verify = text.index("tar tzf")
    stop = text.index("docker compose stop api worker")
    assert verify < stop, "the archive must be verified before the stack is touched"
    assert "tar tzf '/in/${BLOBS#backups/}' >/dev/null && find /blobs" in text


def test_restore_and_backup_agree_on_the_tarball(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    for s in ("20261001-070000", "20261003-070000"):
        (backups / f"blobs-{s}.tar.gz").touch()
    (backups / "jbrain-20261002-130000.blobs").write_text("20261003-070000\n")
    (backups / "blobs-20261002-120000.tar.gz").touch()
    for stamp in ("20261002-120000", "20261002-130000", "20261002-140000"):
        run = _lib(f"blob_for_stamp backups {stamp}", tmp_path)
        picked = run.stdout.strip()
        expected = f"backups/blobs-{picked}.tar.gz" if picked else ""
        assert _restore_pick(backups, stamp) == expected
    # No sidecar and no same-stamp tarball: neither script names one.
    assert _lib("blob_for_stamp backups 20261002-140000", tmp_path).stdout == ""


def test_a_database_only_backup_archives_no_blobs_while_the_nightly_is_fresh(
    tmp_path: Path,
) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    nightly = _stamp(datetime.now(UTC) - timedelta(hours=10))
    (backups / f"blobs-{nightly}.tar.gz").write_text("tar")
    run = _backup(tmp_path, BACKUP_DB_ONLY="1")
    assert run.returncode == 0, run.stderr
    (dump,) = _names(backups, "jbrain-", ".dump")
    assert _names(backups, "blobs-", ".tar.gz") == {nightly}
    # Not a stamp, so restore leaves the live attachments as they are.
    assert (backups / f"jbrain-{dump}.blobs").read_text().strip() == "db-only"
    assert "blobs not archived" in run.stdout


def test_a_database_only_backup_archives_blobs_when_the_nightly_is_stale(
    tmp_path: Path,
) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    old = _stamp(datetime.now(UTC) - timedelta(hours=40))
    (backups / f"blobs-{old}.tar.gz").write_text("tar")
    vol = _volume(tmp_path, {"ab/cd/abcd1": "one"})
    run = _backup(tmp_path, FAKE_VOLUME=str(vol), BACKUP_DB_ONLY="1")
    assert run.returncode == 0, run.stderr
    (dump,) = _names(backups, "jbrain-", ".dump")
    assert (backups / f"jbrain-{dump}.blobs").read_text().strip() == f"store:{dump}"
    assert _names(backups, "blobs-", ".list") == {dump}


def test_a_database_only_dump_never_displaces_its_days_nightly(tmp_path: Path) -> None:
    day = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    day -= timedelta(days=4)
    nightly = _stamp(day + timedelta(hours=3, minutes=30))
    update = _stamp(day + timedelta(hours=14))
    for s in (nightly, update):
        (tmp_path / f"jbrain-{s}.dump").touch()
    (tmp_path / f"jbrain-{nightly}.blobs").write_text(f"{nightly}\n")
    (tmp_path / f"jbrain-{update}.blobs").write_text("db-only\n")
    (tmp_path / f"blobs-{nightly}.tar.gz").touch()

    run = _lib("prune_backups . $(date +%s) 14", tmp_path)

    assert run.returncode == 0, run.stderr
    assert _names(tmp_path, "jbrain-", ".dump") == {nightly}
    assert _names(tmp_path, "blobs-", ".tar.gz") == {nightly}


def test_a_recent_database_only_dump_is_kept(tmp_path: Path) -> None:
    recent = _stamp(datetime.now(UTC) - timedelta(hours=2))
    (tmp_path / f"jbrain-{recent}.dump").touch()
    (tmp_path / f"jbrain-{recent}.blobs").write_text("db-only\n")
    run = _lib("prune_backups . $(date +%s) 14", tmp_path)
    assert run.returncode == 0, run.stderr
    assert _names(tmp_path, "jbrain-", ".dump") == {recent}


def test_the_phone_speech_model_and_food_downloads_are_not_backed_up(
    tmp_path: Path,
) -> None:
    # 660 MB the box fetches again from its pin (backend phone_models.py), and a food
    # or medical table's download, held only while it is read in (backend food/refs.py,
    # medical/refs.py), and the Minecraft bot's textures and swept time-lapses (backend
    # minecraft/); other namespaces stay.
    vol = _volume(
        tmp_path,
        {
            "ab/cd/abcd1": "one",
            "ns-phone-models/92/8b/928b": "weights",
            "ns-food-refs/17/f1/17f1": "usda zip mid-import",
            "ns-medical-refs/3c/9a/3c9a": "rxnorm zip mid-import",
            "ns-minecraft-textures/5e/21/5e21": "bedrock-samples textures",
            "ns-minecraft-media/c4/0a/c40a": "time-lapse frame",
            "ns-faces/ab/cd/abcd3": "face",
        },
    )
    assert _backup(tmp_path, FAKE_VOLUME=str(vol)).returncode == 0
    kept = {"ab/cd/abcd1": "one", "ns-faces/ab/cd/abcd3": "face"}
    assert _store(tmp_path / "backups") == kept


def test_backup_drive_check_is_off_without_the_flag(tmp_path: Path) -> None:
    (tmp_path / "backups").mkdir()
    assert _lib("require_backup_drive backups", tmp_path).returncode == 0


def test_backup_drive_check_refuses_when_the_drive_is_missing(tmp_path: Path) -> None:
    # The flag is set but the folder is the main drive's empty one underneath the mount.
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups.drive").touch()
    run = _lib("require_backup_drive backups", tmp_path)
    assert run.returncode == 1
    assert "drive is not mounted" in run.stderr


def test_backup_drive_check_passes_on_the_drive(tmp_path: Path) -> None:
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups.drive").touch()
    (tmp_path / "backups" / ".jbrain-backup-drive").touch()
    assert _lib("require_backup_drive backups", tmp_path).returncode == 0


@pytest.mark.parametrize(
    ("script", "args"),
    [("export-inner.sh", []), ("import-inner.sh", ["import-x.jbrain.tar"])],
)
def test_export_and_import_stop_when_the_backup_drive_is_missing(
    tmp_path: Path, script: str, args: list[str]
) -> None:
    # Both write many GB under backups/ without going through backup.sh, so they
    # carry the same check; it must fire before any docker call or write.
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups.drive").touch()
    run = subprocess.run(
        ["sh", str(DEPLOY / script), *args],
        cwd=tmp_path,
        env={**ENV, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert "backup drive is not mounted" in run.stderr
    assert list((tmp_path / "backups").iterdir()) == []
