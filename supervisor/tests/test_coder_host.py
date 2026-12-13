"""The Coder smoke's fixed names, host scripts and parsers (CODER_SESSIONS_PLAN C1).

Pure functions, so pinned directly: the validators that keep request values out of
command lines, the subnet choice, and the parsers for what the host, coder-egress and
the (hostile) sandbox print back.
"""

from __future__ import annotations

import ipaddress
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from supervisor import coder_docker
from supervisor.coder_docker import CoderContainer
from supervisor.coder_host import (
    CODER_NET_RANGE,
    DESKTOP_MEM_GB,
    EGRESS_ACCESS_LOG,
    EGRESS_ACL_DIR,
    EGRESS_ACL_FILES,
    EGRESS_LOG_MAX_LINE,
    EGRESS_LOG_MAX_LINES,
    EGRESS_WRITE_ARGV,
    HOST_SCRIPTS,
    MAX_OWNER_SUFFIXES,
    MAX_PUBLIC_IPS,
    REPORT_MAX_DEPTH,
    SESSION_MEM_GB,
    LiveSession,
    SessionNet,
    coder_labels,
    disk_mount,
    filter_egress_log,
    gw_name,
    held_gb,
    live_sessions,
    net_name,
    normalize_public_ips,
    parse_disk_list,
    parse_disk_status,
    parse_egress_acl,
    parse_memory_max,
    parse_preflight,
    parse_report,
    pick_core_ip,
    pick_subnet,
    require_sid,
    sandbox_name,
    session_mem_gb,
    valid_sid,
)

SID = "abc123def45"
REPO = Path(__file__).resolve().parents[2]


# --- names -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sid",
    [
        "",
        "abc",
        "ABC123DEF45",
        "abc123def456",
        "abc123def4-",
        "abc123def4\n",
        "../etc/pas",
    ],
)
def test_bad_sids_never_make_a_name(sid: str) -> None:
    assert not valid_sid(sid)
    for make in (net_name, gw_name, sandbox_name, disk_mount, require_sid):
        with pytest.raises(ValueError):
            make(sid)
    with pytest.raises(ValueError):
        coder_labels(sid, "gw")


def test_names_follow_the_contract() -> None:
    assert net_name(SID) == f"jbc{SID}"
    # The bridge interface is named after the network: it must fit IFNAMSIZ.
    assert len(net_name(SID)) <= 15
    assert gw_name(SID) == f"jbc-{SID}-gw"
    assert sandbox_name(SID) == f"jbc-{SID}"
    assert disk_mount(SID) == f"/var/lib/jbrain/coder/mnt/{SID}"
    assert coder_labels(SID, "net") == {
        "jbrain.coder": SID,
        "jbrain.coder.kind": "smoke",
        "jbrain.coder.role": "net",
    }


def test_session_net_addresses() -> None:
    net = SessionNet(ipaddress.IPv4Network("10.231.0.16/28"))
    assert (net.bridge, net.gateway, net.sandbox) == (
        "10.231.0.17",
        "10.231.0.18",
        "10.231.0.19",
    )


# --- subnets -----------------------------------------------------------------------


def test_lowest_free_subnet_is_picked() -> None:
    assert str(pick_subnet([])) == "10.231.0.0/28"
    used = ["10.231.0.0/28", "10.231.0.32/28", "172.17.0.0/16", "fd00::/64", "junk"]
    assert str(pick_subnet(used)) == "10.231.0.16/28"


def test_a_wider_overlapping_network_blocks_its_whole_range() -> None:
    assert str(pick_subnet(["10.231.0.0/24"])) == "10.231.1.0/28"


def test_no_subnet_when_the_range_is_full() -> None:
    assert pick_subnet([str(CODER_NET_RANGE)]) is None


# --- public addresses --------------------------------------------------------------


def test_public_ips_are_parsed_normalised_and_deduplicated() -> None:
    assert normalize_public_ips(["8.8.8.8", "8.8.8.8", "2001:4860::8888"]) == [
        "8.8.8.8",
        "2001:4860::8888",
    ]


@pytest.mark.parametrize(
    "raw",
    [
        ["192.168.1.1"],
        ["10.0.0.1"],
        ["127.0.0.1"],
        ["fe80::1"],
        ["8.8.8.8\n"],
        ["8.8.8.8; rm -rf /"],
        ["example.com"],
        ["8.8.8.8"] * (MAX_PUBLIC_IPS + 1),
    ],
)
def test_non_public_or_malformed_addresses_are_refused(raw: list[str]) -> None:
    with pytest.raises(ValueError):
        normalize_public_ips(raw)


# --- the egress ACL read back ------------------------------------------------------


def test_acl_is_parsed_and_revalidated() -> None:
    text = (
        "== state\nopen\n\n== public_ips.txt\n8.8.8.8\nnot-an-ip\n\n"
        "== owner_suffixes.txt\n.Example.com\nbad suffix\n"
        ".preview.example.com\n-x.com\n"
    )
    acl = parse_egress_acl(text)
    assert acl.state == "open"
    assert acl.public_ips == ["8.8.8.8"]
    assert acl.owner_suffixes == [".example.com", ".preview.example.com"]


@pytest.mark.parametrize(
    "text",
    ["", "stray\n== state\n", "== state\nopen\nopen\n", "== state\nmaybe\n"],
)
def test_acl_state_is_unknown_unless_exactly_open_or_deny(text: str) -> None:
    assert parse_egress_acl(text).state is None


def test_acl_lists_are_capped() -> None:
    suffixes = "".join(f".s{i}.example.com\n" for i in range(MAX_OWNER_SUFFIXES + 5))
    acl = parse_egress_acl(f"== state\ndeny\n== owner_suffixes.txt\n{suffixes}")
    assert acl.state == "deny"
    assert len(acl.owner_suffixes) == MAX_OWNER_SUFFIXES


# --- the host preflight ------------------------------------------------------------

ADDR = [
    {"ifname": "lo", "addr_info": [{"local": "127.0.0.1", "scope": "host"}]},
    {
        "ifname": "enp3s0",
        "addr_info": [
            {"local": "192.168.1.20", "scope": "global"},
            {"local": "fe80::1", "scope": "link"},
            {"local": "192.168.1.20", "scope": "global"},
            {"local": 7, "scope": "global"},
            {"local": "not-an-ip", "scope": "global"},
            {"local": "::1", "scope": "host"},
            "junk",
        ],
    },
    {"ifname": "docker0", "addr_info": [{"local": "172.17.0.1", "scope": "global"}]},
    {
        "ifname": "jbcabc123def45",
        "addr_info": [{"local": "10.231.0.1", "scope": "global"}],
    },
    {"ifname": 5},
    "junk",
    {"ifname": "wlan0"},
]
ROUTE4 = [{"gateway": "192.168.1.1"}, {"gateway": "192.168.1.1"}, {"dst": "x"}, 3]
ROUTE6 = [{"gateway": "fe80::1"}]


def _preflight(**over: str) -> str:
    values = {
        "iptables": "1",
        "ip6tables": "1",
        "slice": "1",
        "CPUWeight": "20",
        "IOWeight": "20",
        "MemoryMax": "17179869184",
        "addr": json.dumps(ADDR),
        "route4": json.dumps(ROUTE4),
        "route6": json.dumps(ROUTE6),
    }
    values.update(over)
    return "".join(f"{k}={v}\n" for k, v in values.items()) + "noise line\n"


def test_preflight_ready_host() -> None:
    check = parse_preflight(0, _preflight())
    assert check.input_rule and check.slice_active and check.reason is None
    assert check.slice_props == {
        "CPUWeight": "20",
        "IOWeight": "20",
        "MemoryMax": "17179869184",
    }
    assert check.host_lan == ["192.168.1.20", "fe80::1"]
    assert check.lan_hosts == ["192.168.1.1", "fe80::1"]


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"iptables": "0"}, "INPUT rule"),
        ({"ip6tables": "0"}, "INPUT rule"),
        ({"slice": "0"}, "slice is not active"),
    ],
)
def test_preflight_names_what_is_missing(over: dict[str, str], reason: str) -> None:
    check = parse_preflight(0, _preflight(**over))
    assert check.reason is not None and reason in check.reason


def test_preflight_survives_garbage_json() -> None:
    check = parse_preflight(
        0, _preflight(addr="{not json", route4="", route6='{"a":1}')
    )
    assert check.host_lan == [] and check.lan_hosts == []
    check = parse_preflight(0, _preflight(addr='{"a":1}'))
    assert check.host_lan == []


def test_preflight_that_did_not_run_is_not_ready() -> None:
    for code in (None, 1):
        check = parse_preflight(code, _preflight())
        assert not check.input_rule and not check.slice_active
        assert check.reason == "the host check helper did not run"


def test_preflight_without_slice_properties() -> None:
    check = parse_preflight(0, "iptables=1\nip6tables=1\nslice=1\n")
    assert check.slice_props is None and check.reason is None


# --- the sandbox's report (untrusted) ----------------------------------------------


def test_report_keeps_objects_and_drops_everything_else() -> None:
    deep = "[" * (REPORT_MAX_DEPTH + 2) + "]" * (REPORT_MAX_DEPTH + 2)
    lines = [
        '{"kind":"check","name":"gw","ok":true}',
        "",
        "not json",
        "[1,2]",
        '"str"',
        '{"x": NaN}',
        '{"x": Infinity}',
        '{"deep": ' + deep + "}",
        '{"deepdict": ' + '{"a":' * (REPORT_MAX_DEPTH + 1) + "1" + "}" * 65 + "}",
        "[" * 100_000,
        '{"kind":"frame","data":{"a":[1,2,{"b":null}]}}',
        "\xff\xfe".encode("latin-1").decode("latin-1"),
    ]
    out = parse_report("\n".join(lines).encode())
    assert out == [
        {"kind": "check", "name": "gw", "ok": True},
        {"kind": "frame", "data": {"a": [1, 2, {"b": None}]}},
    ]


def test_report_tolerates_invalid_utf8() -> None:
    assert parse_report(b'{"a":"\xff"}\n') == [{"a": "�"}]


# --- the egress log ----------------------------------------------------------------


def test_egress_log_keeps_only_this_gateways_lines() -> None:
    raw = (
        b"1 2 10.230.0.33 TCP_TUNNEL/200 CONNECT github.com:443\n"
        b"1 2 10.230.0.3 TCP_TUNNEL/200 CONNECT cloudflare.com:443\n"
        b"1 2 10.230.0.34 TCP_DENIED/403 CONNECT 1.2.3.4:443\n"
        b"1 2 10.230.0.333 x\n"
    )
    assert filter_egress_log(raw, "10.230.0.33") == [
        "1 2 10.230.0.33 TCP_TUNNEL/200 CONNECT github.com:443"
    ]
    assert filter_egress_log(raw, None) == []


def test_egress_log_is_capped() -> None:
    line = "10.230.0.33 " + "x" * (EGRESS_LOG_MAX_LINE * 2)
    raw = "\n".join(f"{i} {line}" for i in range(EGRESS_LOG_MAX_LINES + 50)).encode()
    out = filter_egress_log(raw, "10.230.0.33")
    assert len(out) == EGRESS_LOG_MAX_LINES
    assert all(len(x) == EGRESS_LOG_MAX_LINE for x in out)
    assert out[-1].startswith(f"{EGRESS_LOG_MAX_LINES + 49} ")


# --- the host scripts --------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(HOST_SCRIPTS))
def test_host_scripts_parse_under_posix_sh(name: str) -> None:
    shell = shutil.which("dash") or shutil.which("sh")
    assert shell is not None
    result = subprocess.run(
        [shell, "-n", "-c", HOST_SCRIPTS[name]], capture_output=True, check=False
    )
    assert result.returncode == 0, result.stderr


def test_host_scripts_hold_the_contracts_fences() -> None:
    assert "nosuid,nodev" in HOST_SCRIPTS["disk_ensure"]
    assert "root_owner=" in HOST_SCRIPTS["disk_ensure"]
    assert "-I INPUT 1 -i jbc+ -j DROP" in HOST_SCRIPTS["preflight"]


# A fake iptables over a rules file: -S prints the policy then the rules, -D deletes the
# rule by number, -I INPUT 1 inserts at the top. `-w 5` is skipped.
_FAKE_IPTABLES = """#!/bin/sh
rules="$RULES_DIR/$(basename "$0")"
[ "$1" = -w ] && shift 2
op="$1"; shift 2
case "$op" in
  -S) echo '-P INPUT ACCEPT'; cat "$rules" ;;
  -D) awk -v n="$1" 'NR != n' "$rules" > "$rules.n"; mv "$rules.n" "$rules" ;;
  -I) shift; { echo "-A INPUT $*"; cat "$rules"; } > "$rules.n"
      mv "$rules.n" "$rules" ;;
esac
"""


def _run_preflight(tmp_path: Path, v4: str, v6: str) -> tuple[str, str, str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in ("iptables", "ip6tables"):
        tool = bin_dir / name
        tool.write_text(_FAKE_IPTABLES)
        tool.chmod(0o755)
    for name in ("systemctl", "ip"):
        tool = bin_dir / name
        tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
    (tmp_path / "iptables").write_text(v4)
    (tmp_path / "ip6tables").write_text(v6)
    result = subprocess.run(
        ["sh", "-c", HOST_SCRIPTS["preflight"]],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", "RULES_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )
    return (
        result.stdout,
        (tmp_path / "iptables").read_text(),
        (tmp_path / "ip6tables").read_text(),
    )


def test_preflight_puts_the_drop_first_and_says_so(tmp_path: Path) -> None:
    drop = "-A INPUT -i jbc+ -j DROP\n"
    accept = "-A INPUT -j ACCEPT\n"
    # v4: an ACCEPT a host tool put above the drop; v6: no drop at all.
    out, v4, v6 = _run_preflight(tmp_path, accept + drop, accept)
    assert "iptables=1" in out and "ip6tables=1" in out
    assert v4 == drop + accept and v6 == drop + accept


def test_preflight_leaves_a_first_drop_alone(tmp_path: Path) -> None:
    drop = "-A INPUT -i jbc+ -j DROP\n"
    out, v4, _ = _run_preflight(tmp_path, drop + "-A INPUT -j ACCEPT\n", drop)
    assert "iptables=1" in out and v4 == drop + "-A INPUT -j ACCEPT\n"


def test_helper_image_is_the_one_host_helpers_pins() -> None:
    text = (REPO / "deploy/host-helpers.sh").read_text()
    match = re.search(r'HELPER_IMAGE="\$\{JBRAIN_UPDATER_IMAGE:-([^}]+)\}"', text)
    assert match is not None
    assert match.group(1) == coder_docker.HELPER_IMAGE


DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def test_egress_commands_match_the_egress_image() -> None:
    """The fixed argv, the ACL dir and the access log are what coder-egress has."""
    dockerfile = (DEPLOY / "Dockerfile.coder-egress").read_text()
    assert "coder-acl.sh /usr/local/bin/coder-acl" in dockerfile
    assert EGRESS_WRITE_ARGV == ("coder-acl", "set")
    acl = (DEPLOY / "coder-egress" / "coder-acl.sh").read_text()
    for name in EGRESS_ACL_FILES:
        assert re.search(rf"^\s+{name}\)$", acl, re.MULTILINE), name
    assert f'ACL_DIR="${{CODER_ACL_DIR:-{EGRESS_ACL_DIR}}}"' in acl
    squid = (DEPLOY / "coder-egress" / "squid.conf").read_text()
    assert f"access_log stdio:{EGRESS_ACCESS_LOG} " in squid
    assert f'"{EGRESS_ACL_DIR}/owner_suffixes.txt"' in squid
    # The gate coder-acl opens is compose's gateway range.
    compose = (DEPLOY / "docker-compose.yml").read_text()
    gate = re.search(r'OPEN_SRC="([^"]+)"', acl)
    assert gate is not None
    assert f"ip_range: {gate.group(1)}" in compose


# --- C2: sessions ------------------------------------------------------------------


def test_session_labels_carry_kind_and_build() -> None:
    assert coder_labels(SID, "gw", "session", "h1") == {
        "jbrain.coder": SID,
        "jbrain.coder.kind": "session",
        "jbrain.coder.role": "gw",
        "jbrain.coder.build": "h1",
    }


def test_core_ip_is_the_lowest_free_gateway_address() -> None:
    assert pick_core_ip([]) == "10.230.0.32"
    assert pick_core_ip(["10.230.0.32/24", "junk", "10.230.0.3/24"]) == "10.230.0.33"
    assert pick_core_ip([f"10.230.0.{n}" for n in range(32, 64)]) is None


def test_disk_status_is_parsed() -> None:
    mounted = parse_disk_status(0, "size=100\nblocks=10 free=4 bsize=4096\n")
    assert (mounted.size_bytes, mounted.used_bytes) == (100, 6 * 4096)
    assert parse_disk_status(0, "size=100\n").used_bytes is None
    assert parse_disk_status(0, "size=-1 blocks=1 free=9 bsize=1 x").size_bytes is None
    assert parse_disk_status(0, "blocks=1 free=9 bsize=1").used_bytes == 0
    assert parse_disk_status(3, "") == parse_disk_status(None, "size=1")
    assert parse_disk_status(0, "size=" + "9" * 21).size_bytes is None


def test_disk_list_is_parsed_and_revalidated() -> None:
    text = f"{SID} 1024\nBAD12345678 1\n{SID} x\nnope\n{SID} 5 6\n"
    assert parse_disk_list(text) == [(SID, 1024)]


def test_memory_max_is_read_in_gib() -> None:
    assert parse_memory_max({"MemoryMax": str(16 * 2**30)}) == 16
    assert parse_memory_max({"MemoryMax": "infinity"}) is None
    assert parse_memory_max(None) is None


def test_session_host_scripts_take_only_their_positional_args() -> None:
    assert 'MemoryMax="$1"G' in HOST_SCRIPTS["set_budget"]
    assert "stat -f" in HOST_SCRIPTS["disk_status"]
    assert "echo removed" in HOST_SCRIPTS["disk_remove"]


# --- live sessions and what they hold (C6b) -------------------------------------------


def _box(
    sid: str,
    role: str = "sandbox",
    *,
    state: str = "running",
    kind: str = "session",
    model: str = "m",
    desktop: bool = False,
) -> CoderContainer:
    return CoderContainer(
        f"jbc-{sid}-{role}", sid, kind, role, state, None, "", model, None, desktop
    )


def test_live_sessions_read_model_and_desktop_off_the_sandbox() -> None:
    live = live_sessions(
        [
            _box("a", desktop=True),
            _box("a", "gw", model=""),
            # Its sandbox exited but its gateway runs: still live, still a desktop.
            _box("b", state="exited", desktop=True),
            _box("b", "gw"),
            # A gateway with no sandbox at all: live, plain, no model.
            _box("c", "gw"),
            _box("d", state="exited"),
            _box("e", kind="smoke"),
        ]
    )
    assert live == {
        "a": LiveSession("m", True),
        "b": LiveSession("m", True),
        "c": LiveSession("", False),
    }
    assert held_gb(live) == 7.25 + 7.25 + 6.25
    assert session_mem_gb(False) == SESSION_MEM_GB
    assert session_mem_gb(True) == SESSION_MEM_GB + DESKTOP_MEM_GB
