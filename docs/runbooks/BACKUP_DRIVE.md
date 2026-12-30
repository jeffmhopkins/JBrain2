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
- **A missing drive fails loudly.** With the drive gone the bind fails too, leaving the main
  drive's empty `backups` folder underneath. `backup.sh` refuses to write there: the flag file
  `/opt/jbrain2/backups.drive` says the backups belong on the drive, and the drive's copy of the
  folder holds `.jbrain-backup-drive`; flag without marker is an error ("the drive is not
  mounted"), not a backup. The update's backup logs that and carries on; the nightly fails in
  its log.

## Steps (on the box)

1. Mount the drive (its UUID from `lsblk -f`):

   ```sh
   sudo mkdir -p /mnt/storage && sudo chattr +i /mnt/storage
   echo 'UUID=<uuid> /mnt/storage ext4 defaults,nofail,x-systemd.device-timeout=10s,x-systemd.before=docker.service 0 2' | sudo tee -a /etc/fstab
   sudo systemctl daemon-reload && sudo mount /mnt/storage && sudo mkdir -p /mnt/storage/jbrain-backups
   ```

2. Copy, then verify the copy (the second line prints nothing when every file matches):

   ```sh
   sudo rsync -aHX --info=progress2 /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/
   sudo rsync -aHXn --checksum --itemize-changes /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/
   ```

3. Switch over: a last copy for anything written since, the marker and flag, the bind, and a
   reboot so every container starts on the new folder. The originals move aside to
   `backups.old` and stay until the owner removes them.

   ```sh
   sudo rsync -aHX /opt/jbrain2/backups/ /mnt/storage/jbrain-backups/
   sudo touch /mnt/storage/jbrain-backups/.jbrain-backup-drive /opt/jbrain2/backups.drive
   sudo mv /opt/jbrain2/backups /opt/jbrain2/backups.old && sudo mkdir /opt/jbrain2/backups
   echo '/mnt/storage/jbrain-backups /opt/jbrain2/backups none bind,nofail,x-systemd.requires-mounts-for=/mnt/storage,x-systemd.before=docker.service 0 0' | sudo tee -a /etc/fstab
   sudo reboot
   ```

4. Once a backup has run on the drive and the PWA's backup list looks right, free the main
   drive: `sudo rm -rf /opt/jbrain2/backups.old`.

The debug console's `drives` shows the drive mounted at both places; `disk` stops counting the
backups under the project dir, since its `du` stays on one filesystem.

## Encryption

`OPERATIONS.md` asks for backups on encrypted storage. A plain ext4 drive is not; on a box
whose main drive is not encrypted either, this changes nothing, but it is the gap to close.
