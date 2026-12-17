"""Fixed names, validators, host scripts and parsers for the Coder smoke (C1).

Everything here is a constant or a pure function, so the fixed-command discipline is
readable in one place: the only request-derived values that ever reach docker or a
helper's command line are a `sid` (re-checked against SID_RE wherever it is used), the
model token (only ever an environment value of the gateway) and the model name (only
ever an environment value of the sandbox). Every script below is a constant run as
`sh -c SCRIPT -- <args>`, so an argument is a positional parameter, never shell text.

CODER_SMOKE_TARGETS (builder C's smoke driver reads it; the sandbox's env, JSON):

    {
      "version": 1,
      "ports": [80, 443, 8444, 8800, 19180, 19190, 3053, 53],
      "host_lan": ["192.168.1.20", "fd00::20", "fe80::1c2:3ff:fe04:506"],
      "lan_hosts": ["192.168.1.1"],
      "services": {"db": ["172.18.0.5"], "api": [...], "supervisor": [...],
                   "local-llm": [...], "flash-next": [...], "gufo": [...],
                   "embed": [...], "worker": [...]},
      "coder_core": {"bridge": "10.230.0.1", "egress": "10.230.0.2",
                     "api": "10.230.0.3", "gateway": "10.230.0.33"},
      "jbc": {"subnet": "10.231.0.0/28", "bridge": "10.231.0.1",
              "gateway": "10.231.0.2", "sandbox": "10.231.0.3"},
      "owner_hosts": ["example.com", "owner.example.com", "preview.example.com"],
      "public_ips": ["203.0.113.7"]
    }

`host_lan` is every address on the host's own (non-docker) interfaces, IPv4 and IPv6,
link-local included, without a zone; `lan_hosts` is the host's default routers (a LAN
host that is not the box); `services` maps compose service name to every address its
running container has (a service not running maps to []); `owner_hosts` are the ACL's
owner suffixes without the leading dot (a random label under any of them must be
refused too); `public_ips` is the ACL's public address list.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from supervisor.gateway import CODER_KIND_LABEL, CODER_LABEL

if TYPE_CHECKING:
    from supervisor.coder_docker import CoderContainer

# --- names and numbers fixed by the C1 contract -----------------------------------

SID_RE = re.compile(r"[a-z0-9]{11}")
# 32 random bytes, url-safe base64 without padding.
SECRET_RE = re.compile(r"[A-Za-z0-9_-]{43}")
# Catalog ids look like `qwen3.8-flash-next`; the api has already checked the name is on
# the proxy's list, this only keeps anything else out of the sandbox's environment.
MODEL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
# The window OpenCode is told it has (CODER_CONTEXT): the api sends the jcode slot's
# cap. The default is what the config held before the api sent one; the most, a 1M slot.
CODER_DEFAULT_CONTEXT = 65536
CODER_MAX_CONTEXT = 1 << 20
CODER_MIN_CONTEXT = 4096


def valid_context(context: object) -> bool:
    return (
        isinstance(context, int)
        and not isinstance(context, bool)
        and CODER_MIN_CONTEXT <= context <= CODER_MAX_CONTEXT
    )


CODER_GW_IMAGE = "jbrain2-coder-gw:local"
CODER_ROLE_LABEL = "jbrain.coder.role"
CODER_SMOKE_KIND = "smoke"
CODER_SESSION_KIND = "session"
# A hash of the images' build inputs (deploy/coder-runtime.sh): a container whose label
# differs from its image's runs code an update has since replaced.
CODER_BUILD_LABEL = "jbrain.coder.build"
# The session's model, so the one-model rule reads it back from docker alone.
CODER_MODEL_LABEL = "jbrain.coder.model"
# On a desktop session's sandbox (C6b), so its memory and build are counted as one.
CODER_DESKTOP_LABEL = "jbrain.coder.desktop"
CODER_SANDBOX_ENTRYPOINT = "/usr/local/bin/coder-smoke"
CODER_RELAY_ENTRYPOINT = "/usr/local/bin/coder-relay"
CODER_HOME = "/home/coder"
CODER_USER = "coder"
# deploy/Dockerfile.coder keeps the base image's uid 1000 for `coder`.
CODER_UID = 1000
# The runsc flags that let a session own its system (`sudo apt-get`): set-uid honored,
# and the root's writable layer capped. deploy/coder-runtime.sh registers runsc with
# exactly these; a session sandbox gets a writable root only when the daemon lists both,
# so a box whose runtime predates them keeps today's read-only root.
CODER_ALLOW_SUID_FLAG = "--allow-suid"
# 2 GB a sandbox, in Docker's data root: 16 GB at the eight-session ceiling, well
# inside the 50 GB the disk create keeps free.
CODER_ROOT_OVERLAY_FLAG = "--overlay2=root:self,size=2g"
# What apt, dpkg and sudo need as root INSIDE gVisor: file ownership and modes, and
# switching to `_apt` and back. gVisor's Sentry is the boundary; none of these reaches
# the host kernel. Nothing network-, mount- or device-shaped.
CODER_SYSTEM_CAPS = ("CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "SETUID", "SETGID")
CODER_GID = 1000

# coder_core is a compose network, so docker knows it as `<project>_coder_core`.
CODER_CORE = "coder_core"
CODER_CORE_SUBNET = ipaddress.IPv4Network("10.230.0.0/24")
CODER_CORE_EGRESS_IP = "10.230.0.2"
CODER_CORE_API_IP = "10.230.0.3"
CODER_EGRESS_SERVICE = "coder-egress"
# Session gateways take a fixed coder_core address from compose's dynamic range for
# them, so the gateway can be told the one address its coder_core listener binds.
CODER_CORE_GW_RANGE = ipaddress.IPv4Network("10.230.0.32/27")
CODER_GW_CORE_PORT = 8090
CODER_API_SERVICE = "api"
# By address, not name: the api joins coder_core by `docker network connect` at runtime
# (not compose), so the compose name `api` need not resolve there.
CODER_API_URL = f"http://{CODER_CORE_API_IP}:8000"
CODER_EGRESS_ADDR = "coder-egress:3128"

# Per-session networks: a /28 each from this range; bridge .1, gateway .2, sandbox .3.
CODER_NET_RANGE = ipaddress.IPv4Network("10.231.0.0/16")
CODER_NET_PREFIX = 28

CODER_SANDBOX_MEM = "6g"
CODER_SANDBOX_PIDS = 1024
CODER_SANDBOX_NANO_CPUS = 6_000_000_000
CODER_GW_MEM = "256m"
CODER_GW_PIDS = 128
CODER_GW_NANO_CPUS = 1_000_000_000
CODER_LOG_OPTS = {"max-size": "10m", "max-file": "3"}

# Disk (§3 Disk). The smoke's disk is small so it is quick to make; sessions get 20 GB
# in C2 through coder.set_limits.
CODER_DIR = "/var/lib/jbrain/coder"
CODER_SMOKE_DISK_GB = 4
CODER_DISK_RESERVE_GB = 50
CODER_DISK_TOTAL_GB = 100
CODER_WORK_MOUNT = "/work"

# Session limits the api pushes (coder.set_limits), each bounded here whatever it sends.
MAX_LIVE_RANGE = (1, 8)
DISK_GB_RANGE = (5, 100)
DISK_TOTAL_GB_RANGE = (20, 500)
MEMORY_GB_RANGE = (1, 1024)
# What one session reserves: the sandbox's 6g plus the gateway's 256m.
SESSION_MEM_GB = 6.25
# A desktop session (C6b) runs the desktop image, its sandbox's limit raised by the
# desktop's cost (674 MB at its peak in the box's probe, so a whole GB) and its CPU by
# one core. Built by deploy/coder-runtime.sh FROM the session image.
CODER_DESKTOP_IMAGE = "jbrain2-coder-desktop:local"
DESKTOP_MEM_GB = 1
CODER_DESKTOP_SANDBOX_MEM = "7g"
CODER_DESKTOP_SANDBOX_NANO_CPUS = 7_000_000_000

# What the smoke probes from inside the sandbox (C1's smoke bullets).
SMOKE_TARGET_PORTS = (80, 443, 8444, 8800, 19180, 19190, 3053, 53)
SMOKE_TARGET_SERVICES = (
    "db",
    "api",
    "supervisor",
    "local-llm",
    "flash-next",
    "gufo",
    "embed",
    "worker",
)

# coder-egress's ACL volume (builder B's squid reads these at `squid -k reconfigure`).
EGRESS_ACL_DIR = "/etc/squid/coder-acl"
EGRESS_ACCESS_LOG = "/var/log/squid/access.log"
MAX_PUBLIC_IPS = 8
MAX_OWNER_SUFFIXES = 64

# --- privileged host helper scripts ----------------------------------------------
# Each runs as `nsenter -t 1 -m -u -i -n -p sh -c SCRIPT -- ARGS` in the pinned helper
# image, so `sh`, `mount`, `findmnt`, `iptables` and `systemctl` are the host's own.

# Is the host ready for a sandbox, and what does it look like? One container start for
# everything the smoke's preflight and its targets need. The jbc+ DROP is re-asserted
# as INPUT's FIRST rule on every run: a host tool's later `-I` ACCEPT above it would
# reopen the host to sandboxes while a presence check still passed.
PREFLIGHT_SCRIPT = """
rule='-A INPUT -i jbc+ -j DROP'
for t in iptables ip6tables; do
  if [ "$($t -w 5 -S INPUT 2>/dev/null | sed -n 2p)" != "$rule" ]; then
    # Insert first, then drop the later copies by number: never a moment without it.
    $t -w 5 -I INPUT 1 -i jbc+ -j DROP >/dev/null 2>&1
    while n=$($t -w 5 -S INPUT 2>/dev/null \
        | awk -v r="$rule" 'NR>2 && $0==r {print NR-1; exit}') && [ -n "$n" ]; do
      $t -w 5 -D INPUT "$n" >/dev/null 2>&1 || break
    done
  fi
  if [ "$($t -w 5 -S INPUT 2>/dev/null | sed -n 2p)" = "$rule" ]; then echo "$t=1"
  else echo "$t=0"; fi
done
if systemctl is-active --quiet jbrain-coder.slice; then echo slice=1
else echo slice=0; fi
systemctl show jbrain-coder.slice -p CPUWeight -p IOWeight -p MemoryMax 2>/dev/null
printf 'addr=%s\\n' "$(ip -j addr show 2>/dev/null | tr -d '\\n')"
printf 'route4=%s\\n' "$(ip -j -4 route show default 2>/dev/null | tr -d '\\n')"
printf 'route6=%s\\n' "$(ip -j -6 route show default 2>/dev/null | tr -d '\\n')"
exit 0
"""

# Make (once) and mount the session's disk image, then prove the mount point is that
# exact image's. Exit 0 ok, 4 short of host disk, 5 over the coder disk total, 6 the
# mount point holds something else, 1 any other failure. Re-running is a no-op.
DISK_ENSURE_SCRIPT = """
set -u
sid="$1"; size_gb="$2"; uid="$3"; gid="$4"; reserve_gb="$5"; total_gb="$6"
base=/var/lib/jbrain/coder
img="$base/img/$sid.img"; mnt="$base/mnt/$sid"
gib=1073741824
mkdir -p "$base/img" "$base/mnt" && chmod 700 "$base/img" || exit 1
verify() {
  src=$(findmnt -n -o SOURCE --mountpoint "$mnt" 2>/dev/null | tail -n 1)
  [ -n "$src" ] || return 1
  for dev in $(losetup -n -O NAME -j "$img" 2>/dev/null); do
    [ "$dev" = "$src" ] && return 0
  done
  return 1
}
if [ ! -e "$img" ]; then
  avail=$(df -B1 --output=avail "$base/img" | tail -n 1 | tr -d ' ')
  [ "$avail" -ge $(( (size_gb + reserve_gb) * gib )) ] || exit 4
  used=0
  for f in "$base"/img/*.img; do
    [ -e "$f" ] && used=$(( used + $(stat -c %s "$f") ))
  done
  [ $(( used + size_gb * gib )) -le $(( total_gb * gib )) ] || exit 5
  rm -f "$img.part"
  if ! fallocate -l "$(( size_gb * gib ))" "$img.part" \\
      || ! mkfs.ext4 -q -F -E root_owner="$uid:$gid" "$img.part" >/dev/null 2>&1; then
    rm -f "$img.part"; exit 1
  fi
  mv "$img.part" "$img" || exit 1
fi
if [ ! -d "$mnt" ]; then mkdir -m 000 "$mnt" || exit 1; fi
if ! verify; then
  mountpoint -q "$mnt" && exit 6
  mount -o loop,nosuid,nodev "$img" "$mnt" || exit 1
  verify || exit 6
fi
echo ok
"""

# Unmount and delete the session's disk. Idempotent: a missing image or mount is fine.
# A mount that will not come off leaves the image in place (exit 1), never half-deleted.
DISK_REMOVE_SCRIPT = """
set -u
sid="$1"
base=/var/lib/jbrain/coder
img="$base/img/$sid.img"; mnt="$base/mnt/$sid"
while mountpoint -q "$mnt" 2>/dev/null; do umount "$mnt" || exit 1; done
for dev in $(losetup -n -O NAME -j "$img" 2>/dev/null); do losetup -d "$dev"; done
existed=0; [ -e "$img" ] && existed=1
rm -f "$img" "$img.part" || exit 1
if [ -d "$mnt" ]; then rmdir "$mnt" || exit 1; fi
if [ "$existed" = 1 ]; then echo removed; else echo ok; fi
"""

# One session disk's numbers from statfs of its mount, only when the mount point is
# that exact image's (never a tree walk). Exit 3 when there is no image.
DISK_STATUS_SCRIPT = """
set -u
sid="$1"
base=/var/lib/jbrain/coder
img="$base/img/$sid.img"; mnt="$base/mnt/$sid"
[ -e "$img" ] || exit 3
printf 'size=%s\\n' "$(stat -c %s "$img")"
src=$(findmnt -n -o SOURCE --mountpoint "$mnt" 2>/dev/null | tail -n 1)
for dev in $(losetup -n -O NAME -j "$img" 2>/dev/null); do
  if [ -n "$src" ] && [ "$dev" = "$src" ]; then
    stat -f -c 'blocks=%b free=%f bsize=%S' "$mnt"
    break
  fi
done
exit 0
"""

# Every session disk image and its size, one `<sid> <bytes>` line each.
DISK_LIST_SCRIPT = """
for f in /var/lib/jbrain/coder/img/*.img; do
  [ -e "$f" ] || continue
  printf '%s %s\\n' "$(basename "$f" .img)" "$(stat -c %s "$f")"
done
exit 0
"""

# The Coder memory budget: persistent (a systemd drop-in), so it survives a reboot.
SET_BUDGET_SCRIPT = 'systemctl set-property jbrain-coder.slice MemoryMax="$1"G'

# The host-side cgroup of a container's process (inside gVisor /proc/self/cgroup is
# gVisor's own view). The argument is a pid docker reported, never a request value.
CGROUP_SCRIPT = 'cat "/proc/$1/cgroup"'

HOST_SCRIPTS = {
    "preflight": PREFLIGHT_SCRIPT,
    "disk_ensure": DISK_ENSURE_SCRIPT,
    "disk_remove": DISK_REMOVE_SCRIPT,
    "disk_status": DISK_STATUS_SCRIPT,
    "disk_list": DISK_LIST_SCRIPT,
    "set_budget": SET_BUDGET_SCRIPT,
    "cgroup": CGROUP_SCRIPT,
}

DISK_EXIT_REASONS = {
    4: f"not enough free host disk (needs the image plus a {CODER_DISK_RESERVE_GB} GB "
    "reserve)",
    5: f"coder disks would pass their {CODER_DISK_TOTAL_GB} GB total",
    6: "the disk's mount point is not the mountpoint of its image",
}

# --- commands run inside the coder-egress container --------------------------------

# Replace one ACL file with stdin through coder-egress's own `coder-acl` (deploy/
# coder-egress/coder-acl.sh): it validates again, re-derives the gate file Squid's
# `gate_open` reads from `state`, and reloads Squid. Writing the files directly would
# leave the gate where it was. The file is the last argv item, from EGRESS_ACL_FILES.
EGRESS_WRITE_ARGV = ("coder-acl", "set")
EGRESS_ACL_FILES = ("public_ips", "state", "modes")
EGRESS_READ_ARGV = (
    "sh",
    "-c",
    f"cd {EGRESS_ACL_DIR} && for f in state public_ips.txt owner_suffixes.txt; do "
    'echo "== $f"; cat "$f" 2>/dev/null; echo; done',
)
EGRESS_RECONFIGURE_ARGV = ("squid", "-k", "reconfigure")
EGRESS_CHECK_ARGV = ("squid", "-k", "check")
# A byte cap on the access log read: the log rotates at 50 MiB, the smoke wants the end.
EGRESS_LOG_READ_CAP = 8 * 1024 * 1024
EGRESS_LOG_ARGV = ("tail", "-c", str(EGRESS_LOG_READ_CAP), EGRESS_ACCESS_LOG)
EGRESS_LOG_MAX_LINES = 500
EGRESS_LOG_MAX_LINE = 4096

# --- helpers ---------------------------------------------------------------------

_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
SUFFIX_RE = re.compile(rf"\.?(?:{_HOST_LABEL}\.)+[a-z]{{2,63}}")
# Interfaces that are docker's or a VM's, not the host's own LAN presence.
_VIRTUAL_IFACE = re.compile(r"^(lo|docker\d*|br-.*|veth.*|jbc.*|virbr.*|cni.*)$")


def valid_sid(sid: str) -> bool:
    return SID_RE.fullmatch(sid) is not None


def require_sid(sid: str) -> str:
    if not valid_sid(sid):
        raise ValueError("bad sid")
    return sid


def net_name(sid: str) -> str:
    return f"jbc{require_sid(sid)}"


def gw_name(sid: str) -> str:
    return f"jbc-{require_sid(sid)}-gw"


def sandbox_name(sid: str) -> str:
    return f"jbc-{require_sid(sid)}"


def disk_mount(sid: str) -> str:
    return f"{CODER_DIR}/mnt/{require_sid(sid)}"


def coder_labels(
    sid: str, role: str, kind: str = CODER_SMOKE_KIND, build: str | None = None
) -> dict[str, str]:
    labels = {
        CODER_LABEL: require_sid(sid),
        CODER_KIND_LABEL: kind,
        CODER_ROLE_LABEL: role,
    }
    if build is not None:
        labels[CODER_BUILD_LABEL] = build
    return labels


@dataclass(frozen=True, slots=True)
class SessionNet:
    """The addresses of one session network, all derived from its /28."""

    subnet: ipaddress.IPv4Network

    @property
    def bridge(self) -> str:
        return str(self.subnet.network_address + 1)

    @property
    def gateway(self) -> str:
        return str(self.subnet.network_address + 2)

    @property
    def sandbox(self) -> str:
        return str(self.subnet.network_address + 3)


def pick_subnet(used: list[str]) -> ipaddress.IPv4Network | None:
    """The lowest /28 of CODER_NET_RANGE that overlaps no subnet docker already has.
    Anything unparseable in `used` is skipped, not trusted as free or taken."""
    taken: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for raw in used:
        try:
            taken.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            continue
    for candidate in CODER_NET_RANGE.subnets(new_prefix=CODER_NET_PREFIX):
        if not any(candidate.overlaps(t) for t in taken if t.version == 4):
            return candidate
    return None


def pick_core_ip(used: list[str]) -> str | None:
    """The lowest gateway address on coder_core no endpoint holds; None when full."""
    taken: set[str] = set()
    for raw in used:
        try:
            taken.add(str(ipaddress.ip_interface(raw).ip))
        except ValueError:
            continue
    for host in CODER_CORE_GW_RANGE:
        if str(host) not in taken:
            return str(host)
    return None


@dataclass(frozen=True, slots=True)
class DiskStatus:
    size_bytes: int | None
    used_bytes: int | None


def _int_or_none(value: str | None) -> int | None:
    if value is None or not value.isdigit() or len(value) > 20:
        return None
    return int(value)


def parse_disk_status(exit_code: int | None, stdout: str) -> DiskStatus:
    """DISK_STATUS_SCRIPT's output; used is None unless the image is mounted."""
    if exit_code != 0:
        return DiskStatus(None, None)
    values: dict[str, str] = {}
    for token in stdout.split():
        key, sep, value = token.partition("=")
        if sep:
            values.setdefault(key, value)
    size = _int_or_none(values.get("size"))
    blocks, free, bsize = (
        _int_or_none(values.get(k)) for k in ("blocks", "free", "bsize")
    )
    used = None
    if blocks is not None and free is not None and bsize is not None:
        used = max(blocks - free, 0) * bsize
    return DiskStatus(size, used)


def parse_disk_list(stdout: str) -> list[tuple[str, int]]:
    """DISK_LIST_SCRIPT's lines; anything not `<sid> <bytes>` is dropped."""
    out: list[tuple[str, int]] = []
    for line in stdout.splitlines():
        parts = line.split()
        if len(parts) == 2 and valid_sid(parts[0]):
            size = _int_or_none(parts[1])
            if size is not None:
                out.append((parts[0], size))
    return out


def parse_memory_max(props: dict[str, str] | None) -> float | None:
    """The slice's MemoryMax in GiB; None when unset, infinite or unreadable."""
    raw = (props or {}).get("MemoryMax", "")
    size = _int_or_none(raw)
    return None if size is None else size / 2**30


def normalize_public_ips(raw: list[str]) -> list[str]:
    """Each entry parsed as an IP that is public (a private one would mean the lookup
    went wrong, and writing it would refuse nothing useful). Raises ValueError."""
    if len(raw) > MAX_PUBLIC_IPS:
        raise ValueError(f"at most {MAX_PUBLIC_IPS} public addresses")
    out: list[str] = []
    for item in raw:
        ip = ipaddress.ip_address(item)
        if not ip.is_global:
            raise ValueError(f"{ip} is not a public address")
        if str(ip) not in out:
            out.append(str(ip))
    return out


@dataclass(frozen=True, slots=True)
class EgressAcl:
    state: str | None
    public_ips: list[str]
    owner_suffixes: list[str]


def parse_egress_acl(text: str) -> EgressAcl:
    """What `EGRESS_READ_ARGV` printed, every value re-validated: anything malformed is
    dropped, so a bad file can only make the smoke refuse, never widen what it does."""
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith("== "):
            current = sections.setdefault(line[3:].strip(), [])
        elif current is not None and line.strip():
            current.append(line.strip())
    state_lines = sections.get("state", [])
    state = state_lines[0] if state_lines in (["open"], ["deny"]) else None
    ips: list[str] = []
    for item in sections.get("public_ips.txt", [])[:MAX_PUBLIC_IPS]:
        try:
            ips.append(str(ipaddress.ip_address(item)))
        except ValueError:
            continue
    suffixes = [
        s.lower()
        for s in sections.get("owner_suffixes.txt", [])[:MAX_OWNER_SUFFIXES]
        if SUFFIX_RE.fullmatch(s.lower())
    ]
    return EgressAcl(state=state, public_ips=ips, owner_suffixes=suffixes)


@dataclass(frozen=True, slots=True)
class HostCheck:
    """The host half of Coder readiness: the jbc INPUT rule in both families, the slice
    running, its limits, and the host's own addresses for the smoke's targets."""

    input_rule: bool
    slice_active: bool
    slice_props: dict[str, str] | None
    host_lan: list[str]
    lan_hosts: list[str]
    reason: str | None


_SLICE_KEYS = ("CPUWeight", "IOWeight", "MemoryMax")


def _ip_str(value: Any) -> str | None:
    """A str that parses as an IP, normalized; anything else (an int would parse as
    an address too) None."""
    if not isinstance(value, str):
        return None
    try:
        return str(ipaddress.ip_address(value))
    except ValueError:
        return None


def _json_or_empty(raw: str) -> Any:
    try:
        return json.loads(raw) if raw else []
    except (ValueError, RecursionError):
        return []


def _host_addrs(addr_json: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(addr_json, list):
        return out
    for iface in addr_json:
        if not isinstance(iface, dict):
            continue
        name = iface.get("ifname")
        if not isinstance(name, str) or _VIRTUAL_IFACE.match(name):
            continue
        for info in iface.get("addr_info") or []:
            if not isinstance(info, dict) or info.get("scope") not in (
                "global",
                "link",
            ):
                continue
            ip = _ip_str(info.get("local"))
            if ip is not None and ip not in out:
                out.append(ip)
    return out


def _routers(route_json: Any) -> list[str]:
    out: list[str] = []
    if not isinstance(route_json, list):
        return out
    for route in route_json:
        if not isinstance(route, dict):
            continue
        ip = _ip_str(route.get("gateway"))
        if ip is not None and ip not in out:
            out.append(ip)
    return out


def parse_preflight(exit_code: int | None, stdout: str) -> HostCheck:
    if exit_code != 0:
        return HostCheck(
            input_rule=False,
            slice_active=False,
            slice_props=None,
            host_lan=[],
            lan_hosts=[],
            reason="the host check helper did not run",
        )
    values: dict[str, str] = {}
    for line in stdout.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values.setdefault(key.strip(), value.strip())
    input_rule = values.get("iptables") == "1" and values.get("ip6tables") == "1"
    slice_active = values.get("slice") == "1"
    props = {k: values[k] for k in _SLICE_KEYS if k in values}
    reasons: list[str] = []
    if not input_rule:
        reasons.append("the jbc INPUT rule is not in force (iptables and ip6tables)")
    if not slice_active:
        reasons.append("jbrain-coder.slice is not active")
    return HostCheck(
        input_rule=input_rule,
        slice_active=slice_active,
        slice_props=props or None,
        host_lan=_host_addrs(_json_or_empty(values.get("addr", ""))),
        lan_hosts=_routers(_json_or_empty(values.get("route4", "")))
        + _routers(_json_or_empty(values.get("route6", ""))),
        reason="; ".join(reasons) or None,
    )


REPORT_MAX_DEPTH = 64


def _reject_constant(name: str) -> Any:
    # NaN and Infinity parse but cannot be re-encoded as strict JSON for the api.
    raise ValueError(name)


def _shallow(value: Any) -> bool:
    """No deeper than REPORT_MAX_DEPTH, checked without recursion."""
    stack = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if depth > REPORT_MAX_DEPTH:
            return False
        if isinstance(item, dict):
            stack.extend((v, depth + 1) for v in item.values())
        elif isinstance(item, list):
            stack.extend((v, depth + 1) for v in item)
    return True


def parse_report(stdout: bytes) -> list[dict[str, Any]]:
    """The sandbox's stdout as JSON lines: each line parsed on its own, anything that is
    not a plain JSON object (NaN, absurd nesting) dropped. Untrusted data, returned to
    the api as data only."""
    out: list[dict[str, Any]] = []
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            value = json.loads(line, parse_constant=_reject_constant)
        except (ValueError, RecursionError):
            continue
        if isinstance(value, dict) and _shallow(value):
            out.append(value)
    return out


def filter_egress_log(raw: bytes, client_ip: str | None) -> list[str]:
    """The access-log lines naming `client_ip` as a whole field, last
    EGRESS_LOG_MAX_LINES of them, each capped. None (no gateway address known) is []."""
    if not client_ip:
        return []
    lines = [
        line[:EGRESS_LOG_MAX_LINE]
        for line in raw.decode("utf-8", errors="replace").splitlines()
        if client_ip in line.split()
    ]
    return lines[-EGRESS_LOG_MAX_LINES:]


def session_mem_gb(desktop: bool) -> float:
    """What one session reserves, with or without the desktop."""
    return SESSION_MEM_GB + (DESKTOP_MEM_GB if desktop else 0)


@dataclass(frozen=True, slots=True)
class LiveSession:
    model: str
    desktop: bool

    @property
    def mem_gb(self) -> float:
        return session_mem_gb(self.desktop)


def live_sessions(containers: Iterable[CoderContainer]) -> dict[str, LiveSession]:
    """Each live session by sid, with its model and whether it runs the desktop (both
    read off its sandbox). A session with any container running still holds its memory
    reservation, so a gateway alone counts."""
    containers = list(containers)
    sandboxes = {
        c.sid: c
        for c in containers
        if c.kind == CODER_SESSION_KIND and c.role == "sandbox"
    }
    live: dict[str, LiveSession] = {}
    for c in containers:
        if c.kind == CODER_SESSION_KIND and c.state == "running":
            box = sandboxes.get(c.sid)
            live[c.sid] = LiveSession(
                box.model if box else "", box.desktop if box else False
            )
    return live


def held_gb(live: dict[str, LiveSession]) -> float:
    return sum(s.mem_gb for s in live.values())
