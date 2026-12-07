#!/bin/sh
# The one command that changes coder-egress's ACL (docs/plans/CODER_SESSIONS_PLAN.md §3
# Egress), run inside the container with a fixed argv:
#
#   docker exec -i <coder-egress> coder-acl set public_ips      < one IP per line
#   docker exec -i <coder-egress> coder-acl set owner_suffixes  < one .host.name per line
#   docker exec -i <coder-egress> coder-acl set state           < `open` or `deny`
#   coder-acl init          (the entrypoint: create missing files as deny, derive the gate)
#
# Its callers validate first; this validates again, because the content becomes Squid
# config: a stray token in a dst or dstdomain file is a parse error at best and a widened
# ACL at worst. A `set` replaces the file atomically, checks the whole config with
# `squid -k parse` (putting the old file back if it fails) and reloads a running Squid.
# Exits 0 on success, 2 on refused input, 1 on any other failure.
set -u

ACL_DIR="${CODER_ACL_DIR:-/etc/squid/coder-acl}"
GATE_FILE="${CODER_GATE_FILE:-/run/squid/gate_src.txt}"
SQUID="${CODER_SQUID:-squid}"
PID_FILE="${CODER_PID_FILE:-/run/squid/squid.pid}"
# The gateways' address range (compose's coder_core ip_range), admitted while `open`.
OPEN_SRC="10.230.0.32/27"
# The gate file while denied: an address no packet carries, so the ACL never matches.
DENY_SRC="255.255.255.255/32"
MAX_LINES=64

refuse() {
  echo "coder-acl: $1" >&2
  exit 2
}

# The gate Squid reads, from `state`: anything but exactly `open` denies.
derive_gate() {
  if [ "$(cat "$ACL_DIR/state" 2>/dev/null)" = open ]; then
    _src="$OPEN_SRC"
  else
    _src="$DENY_SRC"
  fi
  printf '%s\n' "$_src" > "$GATE_FILE.new" && mv "$GATE_FILE.new" "$GATE_FILE"
}

init() {
  mkdir -p "$ACL_DIR" "$(dirname "$GATE_FILE")" || exit 1
  # Always deny at start: an `open` left from before a restart must not outlive the api
  # that opened it (the api re-opens within a minute once it knows the public address).
  printf 'deny\n' > "$ACL_DIR/state"
  [ -f "$ACL_DIR/public_ips.txt" ] || : > "$ACL_DIR/public_ips.txt"
  [ -f "$ACL_DIR/owner_suffixes.txt" ] || : > "$ACL_DIR/owner_suffixes.txt"
  chmod 0644 "$ACL_DIR/state" "$ACL_DIR/public_ips.txt" "$ACL_DIR/owner_suffixes.txt"
  derive_gate || exit 1
}

# Reads stdin into $NEW (a temp file), refusing any line that is not exactly one item of
# the expected shape. Blank lines are dropped.
read_lines() {
  _pattern="$1"
  _count=0
  : > "$NEW"
  while IFS= read -r _line || [ -n "$_line" ]; do
    [ -z "$_line" ] && continue
    _count=$((_count + 1))
    [ "$_count" -le "$MAX_LINES" ] || refuse "more than $MAX_LINES lines"
    printf '%s\n' "$_line" | grep -Eqx "$_pattern" || refuse "invalid line: $_line"
    printf '%s\n' "$_line" >> "$NEW"
  done
}

set_file() {
  case "$1" in
    public_ips)
      _target="$ACL_DIR/public_ips.txt"
      # IPv4 dotted quad, or IPv6 hex-and-colons (a v4 tail allowed). The callers parse
      # with Python's ipaddress; this only keeps anything but an address out of the file.
      _pattern='([0-9]{1,3}\.){3}[0-9]{1,3}|[0-9a-f:]*:[0-9a-f:]*(:([0-9]{1,3}\.){3}[0-9]{1,3})?'
      ;;
    owner_suffixes)
      _target="$ACL_DIR/owner_suffixes.txt"
      # A leading dot and at least two lowercase DNS labels.
      _pattern='(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?){2,}'
      ;;
    state)
      _target="$ACL_DIR/state"
      _pattern='open|deny'
      ;;
    *) refuse "unknown file: $1" ;;
  esac
  NEW="$_target.new"
  trap 'rm -f "$NEW" "$_target.old"' EXIT
  read_lines "$_pattern"
  if [ "$1" = state ] && [ "$(wc -l < "$NEW")" -ne 1 ]; then
    refuse "state takes exactly one line"
  fi
  chmod 0644 "$NEW" || exit 1
  # Unchanged content: nothing to reload (a reload resets live delay pools and maxconn).
  if cmp -s "$NEW" "$_target"; then
    rm -f "$NEW"
    exit 0
  fi
  cp -p "$_target" "$_target.old" 2>/dev/null || : > "$_target.old"
  mv "$NEW" "$_target" || exit 1
  if ! "$SQUID" -k parse >/dev/null 2>&1; then
    mv "$_target.old" "$_target"
    echo "coder-acl: squid rejected the new $1; the old file is back" >&2
    exit 1
  fi
  derive_gate || exit 1
  # Not running (the container is starting) is fine: Squid reads the files when it starts.
  if [ -f "$PID_FILE" ] && ! "$SQUID" -k reconfigure >/dev/null 2>&1; then
    echo "coder-acl: squid -k reconfigure failed" >&2
    _wanted=$(cat "$_target")
    # Put the old file back, so a retry with the same content is a change and reloads.
    mv "$_target.old" "$_target" && derive_gate
    # A deny the running Squid did not take must not leave the old open gate serving:
    # stop it (the container restarts and init starts it denied).
    if [ "$1" = state ] && [ "$_wanted" != open ]; then
      "$SQUID" -k interrupt >/dev/null 2>&1 || kill -INT 1 2>/dev/null
    fi
    exit 1
  fi
}

case "${1:-}" in
  init) init ;;
  set) set_file "${2:-}" ;;
  *) refuse "usage: coder-acl init | coder-acl set public_ips|owner_suffixes|state" ;;
esac
