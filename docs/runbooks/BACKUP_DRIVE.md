# Backups on a second drive

> **Status:** Living · **Last verified:** 2026-12-30

Moving `/opt/jbrain2/backups` onto its own drive, so a dead main drive does not take the
backups with it and the backups stop eating the main drive's space. It is a one-time host
step (it edits `/etc/fstab`), and after it nothing else changes: the nightly cron, the update's
database-only backup, the PWA's *Back up everything* and restore all keep using
`/opt/jbrain2/backups`, which is now the drive.

## The shape

- The drive is mounted **by UUID** (NVMe device names swap between boots) at `/mnt/storage`,
  with `nofail` so a missing drive never stops the box from starting, and ordered before
  `docker.service` so containers see it.
- `/mnt/storage/jbrain-backups` is **bind-mounted over** `/opt/jbrain2/backups`. Nothing that
  reads or writes backups needs to know.
- `/mnt/storage` is made immutable (`chattr +i`) while unmounted, so nothing can create files
  in it when the drive is absent.
- **A missing drive refuses rather than fills the main drive.** With the drive gone the bind
  fails too, leaving the main drive's empty `backups` folder underneath. `backup.sh`,
  `export-inner.sh` and `import-inner.sh` refuse to write there: the flag file
  `/opt/jbrain2/backups.drive` says the backups belong on the drive, and the drive's copy of the
  folder holds `.jbrain-backup-drive`; flag without marker is an error ("the drive is not
  mounted"). The update's backup logs that and carries on; a reset or import stops before it
  wipes anything; the nightly's refusal lands in `backup.log` in the folder underneath.
- **Gap to design out:** nothing in the PWA or the debug API says the drive is missing yet;
  today it shows only as no new backups in the PWA's list (and as `drives` showing the disk
  unmounted). A health flag for it belongs on Ops.

## Steps (on the box)

1. Mount the drive (its UUID from `lsblk -f`). First check that nothing (a desktop's udisks)
   has auto-mounted it (`findmnt` prints nothing) and that Docker is the `docker.service` unit,
   not the snap (`active`):

   ```sh
   findmnt /dev/disk/by-uuid/<uuid>; systemctl is-active docker.service
   sudo mkdir -p /mnt/storage && sudo chattr +i /mnt/storage
   echo 'UUID=<uuid> /mnt/storage ext4 defaults,nofail,x-systemd.device-timeout=10s,x-systemd.before=docker.service 0 2' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload && sudo mount /mnt/storage && sudo mkdir -p /mnt/storage/jbrain-backups
   ```

2. Copy, then verify the copy (the second line prints nothing when every file matches):

   ```sh
   sudo rsync -aHAX --info=progress2 /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/
   sudo rsync -aHAXn --checksum --itemize-changes /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/
   ```

3. Switch over, at a quiet moment (no update, export or import running, not near the 03:30
   nightly). The copy, marker, flag and rename happen under backup.sh's own lock so no backup
   can split across the two folders. The originals move aside to `backups.old` and stay until
   the owner removes them. The bind is checked before the reboot, so a typo shows now rather
   than as an empty folder after boot. If `findmnt --verify` complains about an fstab line
   this did not add, the box does not reboot; fix or ask about that line first.

   ```sh
   sudo flock /opt/jbrain2/backups/.backup.lock sh -c 'rsync -aHAX /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/ && touch /mnt/storage/jbrain-backups/.jbrain-backup-drive /opt/jbrain2/backups.drive && mv /opt/jbrain2/backups /opt/jbrain2/backups.old && mkdir /opt/jbrain2/backups'
   echo '/mnt/storage/jbrain-backups /opt/jbrain2/backups none bind,nofail,x-systemd.requires-mounts-for=/mnt/storage,x-systemd.before=docker.service 0 0' | sudo tee -a /etc/fstab
   sudo findmnt --verify && sudo systemctl daemon-reload && sudo mount /opt/jbrain2/backups && ls -A /opt/jbrain2/backups/.jbrain-backup-drive && sudo reboot
   ```

4. Once a backup has run on the drive and the PWA's backup list looks right, and the bind is
   really the drive, free the main drive:

   ```sh
   findmnt -no SOURCE /opt/jbrain2/backups && ls -A /opt/jbrain2/backups/.jbrain-backup-drive && sudo rm -rf /opt/jbrain2/backups.old
   ```

**Rollback** (before step 4): delete the two `/etc/fstab` lines, then
`sudo umount /opt/jbrain2/backups; sudo rm /opt/jbrain2/backups.drive; sudo rmdir /opt/jbrain2/backups; sudo mv /opt/jbrain2/backups.old /opt/jbrain2/backups; sudo reboot`. Backups taken on the
drive since the switch stay in `/mnt/storage/jbrain-backups`; copy any you want back first.

The debug console's `drives` shows the drive mounted at both places; `disk` stops counting the
backups under the project dir, since its `du` stays on one filesystem.

## Encryption

`OPERATIONS.md` asks for backups on encrypted storage. A plain ext4 drive is not; on a box
whose main drive is not encrypted either, this changes nothing, but it is the gap to close.
