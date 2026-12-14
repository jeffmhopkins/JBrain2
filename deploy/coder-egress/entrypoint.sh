#!/bin/sh
# coder-egress's entrypoint (docs/plans/CODER_SESSIONS_PLAN.md §3 Egress, C1). Compose's
# `up -d` starts this before anything has written the ACL, so any missing ACL file is
# created as deny first: Squid always starts, every gateway is refused until the real ACL
# lands, and the api's public-address lookup still goes out.
set -eu

coder-acl init

# A hard power cut leaves Squid's PID file in the container's own layer, and a restart keeps
# that layer. In the new container that PID is often this script's own rotate loop, so Squid
# decided it was "already running" and exited, and the restart policy looped it until the
# container was recreated (2026-12-14). Nothing else runs Squid here, so any file left at
# this point is stale.
rm -f /run/squid/squid.pid /run/squid.pid

# Squid rotates only when told to. Every minute, if the access log is over 50 MiB, rotate
# it (one old file kept, `logfile_rotate 1`), so a busy sandbox cannot fill the disk.
(
  while sleep 60; do
    size=$(stat -c %s /var/log/squid/access.log 2>/dev/null || echo 0)
    if [ "$size" -gt 52428800 ]; then
      squid -k rotate || true
    fi
  done
) &

exec squid -N -d 1 -f /etc/squid/squid.conf
