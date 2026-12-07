#!/bin/sh
# coder-egress's entrypoint (docs/plans/CODER_SESSIONS_PLAN.md §3 Egress, C1). Compose's
# `up -d` starts this before anything has written the ACL, so any missing ACL file is
# created as deny first: Squid always starts, every gateway is refused until the real ACL
# lands, and the api's public-address lookup still goes out.
set -eu

coder-acl init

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
