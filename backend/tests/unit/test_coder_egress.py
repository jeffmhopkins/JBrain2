"""coder-egress, the Coder sandboxes' only route off the box (CODER_SESSIONS_PLAN.md §3 Egress).

Read from the files the box is built from, like test_browser_compose.py does for `egress`,
plus the ACL command run for real under `sh` against a temporary ACL directory. The live
half (the built image refusing a gateway on a fresh volume, the api reaching only its
lookup) is deploy/coder-egress/fence-check.sh, which CI runs against the built image.
"""

from __future__ import annotations

import ipaddress
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[3]
_DEPLOY = _ROOT / "deploy"
_DIR = _DEPLOY / "coder-egress"
_SQUID = (_DIR / "squid.conf").read_text()
_EGRESS_SQUID = (_DEPLOY / "egress" / "squid.conf").read_text()
_ACL = _DIR / "coder-acl.sh"

_CORE = ipaddress.ip_network("10.230.0.0/24")
_GATEWAYS = ipaddress.ip_network("10.230.0.32/27")
_API = ipaddress.ip_address("10.230.0.3")
_EGRESS = ipaddress.ip_address("10.230.0.2")
# The gate while open: the gateways, and the api for Coder's web_fetch (C3).
_OPEN_GATE = f"{_GATEWAYS}\n{_API}/32\n"


def _compose() -> dict[str, Any]:
    return yaml.safe_load((_DEPLOY / "docker-compose.yml").read_text())


def _members(network: str) -> set[str]:
    return {
        name
        for name, spec in _compose()["services"].items()
        if network in (spec.get("networks") or [])
    }


def _lines(prefix: str, text: str) -> list[str]:
    return [ln for ln in text.splitlines() if ln.startswith(prefix)]


# --- compose ----------------------------------------------------------------------------


def test_coder_core_is_internal_and_reserves_the_fixed_addresses() -> None:
    net = _compose()["networks"]["coder_core"]
    assert net["internal"] is True
    (pool,) = net["ipam"]["config"]
    assert ipaddress.ip_network(pool["subnet"]) == _CORE
    assert ipaddress.ip_network(pool["ip_range"]) == _GATEWAYS
    assert ipaddress.ip_address(pool["gateway"]) == ipaddress.ip_address("10.230.0.1")
    # Dynamic addresses (the gateways) can never be the bridge, the egress or the api.
    for fixed in ("10.230.0.1", _EGRESS, _API):
        assert ipaddress.ip_address(fixed) not in _GATEWAYS


def test_only_coder_egress_is_a_compose_member_of_coder_core() -> None:
    # The api joins at runtime (supervisor, coder-runtime.sh): a fixed address in compose
    # is copied into every `docker compose run api` one-off, which then cannot start.
    assert _members("coder_core") == {"coder-egress"}
    services = _compose()["services"]
    assert services["coder-egress"]["networks"]["coder_core"]["ipv4_address"] == str(_EGRESS)


def _one_off_services() -> set[str]:
    """Every service a deploy script starts with `docker compose run`."""
    found: set[str] = set()
    for script in [*_DEPLOY.glob("*.sh"), _DEPLOY / "jbrain"]:
        text = script.read_text().replace("\\\n", " ")
        for tail in re.findall(r"compose run (.*)", text):
            words = iter(tail.split())
            for word in words:
                if word in ("-e", "--entrypoint", "-u", "--user", "-w"):
                    next(words, None)
                elif not word.startswith("-"):
                    found.add(word)
                    break
    return found


def test_no_service_a_script_runs_as_a_one_off_has_a_fixed_address() -> None:
    services = _compose()["services"]
    runs = _one_off_services()
    assert "api" in runs
    for name in runs & set(services):
        nets = services[name].get("networks") or {}
        pinned = (
            [n for n, cfg in nets.items() if (cfg or {}).get("ipv4_address")]
            if isinstance(nets, dict)
            else []
        )
        assert pinned == [], f"{name} is run as a one-off but pins an address on {pinned}"


def test_only_coder_egress_has_the_way_out() -> None:
    compose = _compose()
    assert not (compose["networks"]["coder_out"] or {}).get("internal")
    assert _members("coder_out") == {"coder-egress"}
    assert set(compose["services"]["coder-egress"]["networks"]) == {"coder_core", "coder_out"}


def test_nothing_that_holds_data_or_models_is_on_coder_core() -> None:
    services = _compose()["services"]
    for name in ("db", "supervisor", "worker", "gufo", "embed", "egress"):
        assert "coder_core" not in (services[name].get("networks") or []), name


def test_coder_egress_service_shape() -> None:
    spec = _compose()["services"]["coder-egress"]
    assert spec["build"]["dockerfile"] == "deploy/Dockerfile.coder-egress"
    assert spec["image"] == "jbrain2-coder-egress:local"
    assert spec["mem_limit"] == "256m"
    assert spec["restart"] == "unless-stopped"
    assert spec["cap_drop"] == ["ALL"] and set(spec["cap_add"]) == {"SETUID", "SETGID"}
    assert "no-new-privileges:true" in spec["security_opt"]
    assert spec["volumes"] == ["coder_egress_acl:/etc/squid/coder-acl"]
    assert "coder_egress_acl" in _compose()["volumes"]
    assert not spec.get("ports")
    # Stock stack (CLAUDE.md #10): on by default, like `egress`.
    assert "profiles" not in spec


def _volume_sources(spec: dict[str, Any]) -> set[str]:
    sources = set()
    for vol in spec.get("volumes") or []:
        sources.add(vol["source"] if isinstance(vol, dict) else str(vol).split(":", 1)[0])
    return sources


def test_only_the_api_holds_the_coder_relay_key() -> None:
    """Every session's relay secret is an HMAC under this key: anything else that mounted it
    could forge a session's secret and drive its sandbox."""
    compose = _compose()
    holders = {
        name
        for name, spec in compose["services"].items()
        if "coder_secrets" in _volume_sources(spec)
    }
    assert holders == {"api"}
    assert "coder_secrets:/var/lib/jbrain/coder_secrets" in compose["services"]["api"]["volumes"]
    assert "coder_secrets" in compose["volumes"]


def test_an_update_keeps_coder_egress_up() -> None:
    text = (_DEPLOY / "update-inner.sh").read_text()
    line = next(ln for ln in text.splitlines() if ln.startswith("QUIESCE_KEEP="))
    assert "coder-egress" in line.split("=", 1)[1].strip('"').split()


# --- the Squid config -------------------------------------------------------------------


@pytest.mark.parametrize(
    "prefix",
    [
        "acl non_public dst ",
        "acl single_label ",
        "acl lan_suffix ",
        "acl web_ports ",
        "acl tls_port ",
    ],
)
def test_the_inherited_refusal_lists_are_egress_s_unchanged(prefix: str) -> None:
    assert _lines(prefix, _SQUID) == _lines(prefix, _EGRESS_SQUID)
    assert _lines(prefix, _SQUID)


def test_every_compose_service_is_refused_by_name_in_both_proxies() -> None:
    for text in (_SQUID, _EGRESS_SQUID):
        named: set[str] = set()
        for line in re.findall(r"^acl compose_services dstdomain (.+)$", text, re.MULTILINE):
            named |= set(line.split())
        assert set(_compose()["services"]) <= named
    assert _lines("acl compose_services", _SQUID) == _lines("acl compose_services", _EGRESS_SQUID)


def test_the_engine_is_refused_by_name_and_the_retired_ones_are_gone() -> None:
    # Gufo answers at the `local-llm` alias as well as its own name; the retired engines'
    # leftover containers were removed by the first update after GUFO_ONLY_ENGINE_PLAN W1.
    for text in (_SQUID, _EGRESS_SQUID):
        named = {
            name
            for line in re.findall(r"^acl compose_services dstdomain (.+)$", text, re.MULTILINE)
            for name in line.split()
        }
        assert {"local-llm", "gufo"} <= named
        assert not {"flash-next", "gufo-probe-llama"} & named


def _http_access() -> list[tuple[str, str]]:
    return re.findall(r"^http_access (\S+) (.+)$", _SQUID, re.MULTILINE)


def test_the_cache_manager_is_refused_first() -> None:
    assert _http_access()[0] == ("deny", "manager")


def test_the_rule_order_fails_closed() -> None:
    rules = _http_access()
    assert rules[-1] == ("deny", "all")
    allows = [i for i, (verb, _) in enumerate(rules) if verb == "allow"]
    # The gateways' allows are the per-session mode lists, all in modes.conf (C2b); the
    # api's are its address lookup and, through the gate, Coder's web_fetch (C3).
    assert [rules[i] for i in allows] == [
        ("allow", "coder_api CONNECT lookup_host"),
        ("allow", "coder_api"),
    ]
    first_allow = allows[0]
    denied_before = {target for verb, target in rules[:first_allow] if verb == "deny"}
    assert {
        "manager",
        "!coder_core",
        "!web_ports",
        "CONNECT !tls_port",
        "compose_services",
        "single_label",
        "lan_suffix",
        "non_public",
        "ip_literal",
        "owner_names",
        "owner_ips",
        "too_many_conns",
    } <= denied_before
    # The api's lookup is open whatever the gate; anything else, the api's or a gateway's,
    # only through the gate, and the api's web_fetch only after every refusal above.
    assert rules[first_allow + 1] == ("deny", "!gate_open")
    assert rules[first_allow + 2] == ("allow", "coder_api")


def test_the_mode_lists_sit_inside_every_refusal_and_the_gate() -> None:
    lines = _SQUID.splitlines()
    include = lines.index("include /etc/squid/coder-acl/modes.conf")
    assert lines.count("include /etc/squid/coder-acl/modes.conf") == 1
    assert not [ln for ln in lines if ln.startswith("include") and "modes.conf" not in ln]
    http = [i for i, ln in enumerate(lines) if ln.startswith("http_access ")]
    bump = [i for i, ln in enumerate(lines) if ln.startswith("ssl_bump ")]
    # After every http_access refusal and the gate, before only the final deny; after
    # every static SNI refusal, before only the final splice.
    assert [lines[i] for i in http if i > include] == ["http_access deny all"]
    before = [lines[i] for i in http if i < include]
    assert before[-2:] == ["http_access deny !gate_open", "http_access allow coder_api"]
    assert [lines[i] for i in bump if i > include] == ["ssl_bump splice all"]
    assert "ssl_bump terminate owner_sni" in [lines[i] for i in bump if i < include]


def test_a_tunnel_s_life_is_capped() -> None:
    assert "client_lifetime 1 hour" in _SQUID.splitlines()


def test_the_sources_match_compose() -> None:
    assert "acl coder_core src 10.230.0.0/24" in _SQUID
    assert f"acl coder_api src {_API}/32" in _SQUID
    assert 'acl gate_open src "/run/squid/gate_src.txt"' in _SQUID
    acl = _ACL.read_text()
    assert f'OPEN_SRC="{_GATEWAYS}"' in acl
    assert f'API_SRC="{_API}/32"' in acl


def test_the_lookup_is_the_api_s_one_destination() -> None:
    assert "acl lookup_host dstdomain cloudflare.com\n" in _SQUID
    assert "acl lookup_sni ssl::server_name cloudflare.com\n" in _SQUID
    # While the gate is shut the api's TLS is cut to the lookup's SNI; once open, web_fetch
    # reaches any public host every refusal lets through (C3).
    assert "ssl_bump terminate coder_api !lookup_sni !gate_open" in _SQUID


def test_owner_lists_come_from_the_acl_volume() -> None:
    assert 'acl owner_ips dst "/etc/squid/coder-acl/public_ips.txt"' in _SQUID
    assert 'acl owner_names dstdomain "/etc/squid/coder-acl/owner_suffixes.txt"' in _SQUID
    assert 'acl owner_sni ssl::server_name "/etc/squid/coder-acl/owner_suffixes.txt"' in _SQUID


def _ip_literal_patterns() -> list[re.Pattern[str]]:
    found = re.findall(r"^acl ip_literal dstdom_regex -i (\S+)$", _SQUID, re.MULTILINE)
    assert len(found) == 2
    return [re.compile(p, re.IGNORECASE) for p in found]


@pytest.mark.parametrize(
    "host", ["1.1.1.1", "16843009", "0x7f.0x0.0x0.0x1", "[2606:4700::1111]", "::1", "1.1"]
)
def test_ip_literals_are_matched(host: str) -> None:
    assert any(p.search(host) for p in _ip_literal_patterns())


@pytest.mark.parametrize("host", ["github.com", "bad.cafe", "registry.npmjs.org", "deadbeef.io"])
def test_hostnames_are_not_ip_literals(host: str) -> None:
    assert not any(p.search(host) for p in _ip_literal_patterns())


def test_sni_is_peeked_never_bumped() -> None:
    rules = re.findall(r"^ssl_bump (\S+) (.+)$", _SQUID, re.MULTILINE)
    assert rules[0] == ("peek", "step1")
    assert rules[-1] == ("splice", "all")
    assert {verb for verb, _ in rules} == {"peek", "terminate", "splice"}
    terminated = {target for verb, target in rules if verb == "terminate"}
    assert {"owner_sni", "ech_outer", "sni_ip_literal"} <= terminated
    assert "acl ech_outer ssl::server_name .cloudflare-ech.com" in _SQUID
    assert "generate-host-certificates=off" in _SQUID


def test_bandwidth_and_connections_are_capped_per_client_and_in_total() -> None:
    assert "acl too_many_conns maxconn 64" in _SQUID
    assert "delay_class 1 2" in _SQUID
    # Aggregate 8 MB/s, per client 4 MB/s (class 2: aggregate then individual).
    assert "delay_parameters 1 8000000/8000000 4000000/4000000" in _SQUID


def test_the_access_log_names_the_client_and_the_sni() -> None:
    fmt = re.search(r"^logformat coder (.+)$", _SQUID, re.MULTILINE)
    assert fmt is not None
    assert "%>a" in fmt[1] and "%ssl::>sni" in fmt[1] and "%<a" in fmt[1]
    assert "access_log stdio:/var/log/squid/access.log coder" in _SQUID
    assert "logfile_rotate 1" in _SQUID
    entry = (_DIR / "entrypoint.sh").read_text()
    assert "52428800" in entry and "squid -k rotate" in entry


def test_the_proxy_keeps_no_copies_and_names_no_one() -> None:
    assert "cache deny all" in _SQUID
    assert "forwarded_for delete" in _SQUID and "via off" in _SQUID


# --- the image --------------------------------------------------------------------------


def test_the_image_is_pinned_and_checks_itself() -> None:
    dockerfile = (_DEPLOY / "Dockerfile.coder-egress").read_text()
    assert re.search(r"^FROM \S+@sha256:[0-9a-f]{64}$", dockerfile, re.MULTILINE)
    assert re.search(r"squid-openssl=\S+", dockerfile)
    assert 'grep -q -- "--with-openssl"' in dockerfile
    assert "squid -k parse -f /etc/squid/squid.conf" in dockerfile
    assert "COPY deploy/coder-egress/squid.conf /etc/squid/squid.conf" in dockerfile
    assert "COPY deploy/coder-egress/coder-acl.sh /usr/local/bin/coder-acl" in dockerfile


def test_ci_runs_the_built_image_against_its_fence() -> None:
    ci = (_ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "docker build -f deploy/Dockerfile.coder-egress -t jbrain2-coder-egress:ci ." in ci
    assert "bash deploy/coder-egress/fence-check.sh jbrain2-coder-egress:ci" in ci
    assert "docker build -f deploy/Dockerfile.coder-gw ." in ci


# --- Caddy ------------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["/api/coder/llm*", "/api/coder/mcp*"])
def test_app_sites_refuse_the_coder_routes(prefix: str) -> None:
    caddyfile = (_DEPLOY / "Caddyfile").read_text()
    start = caddyfile.index("(app) {")
    app = caddyfile[start : caddyfile.index("\n}\n", start)]
    block = app[app.index(f"handle {prefix} {{") :]
    assert block.split("}", 1)[0].split("{", 1)[1].strip() == "respond 404"
    # Before the catch-all /api/* proxy, so it is never reached.
    assert app.index(f"handle {prefix} {{") < app.index("handle /api/* {")


# --- coder-acl, run for real ------------------------------------------------------------

_FAKE_SQUID = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$*" in
  "-k parse") exit "${FAKE_PARSE_RC:-0}" ;;
  "-k reconfigure") exit "${FAKE_RECONF_RC:-0}" ;;
esac
exit 0
"""


class _Acl:
    def __init__(self, root: Path) -> None:
        self.dir = root / "acl"
        self.gate = root / "run" / "gate_src.txt"
        self.pid = root / "run" / "squid.pid"
        self.log = root / "squid.log"
        self.squid = root / "squid"
        self.squid.write_text(_FAKE_SQUID)
        self.squid.chmod(0o755)
        self.log.write_text("")

    def run(self, *args: str, stdin: str = "", **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["sh", str(_ACL), *args],
            input=stdin,
            env={
                **os.environ,
                "CODER_ACL_DIR": str(self.dir),
                "CODER_GATE_FILE": str(self.gate),
                "CODER_PID_FILE": str(self.pid),
                "CODER_SQUID": str(self.squid),
                "FAKE_LOG": str(self.log),
                **env,
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def read(self, name: str) -> str:
        return (self.dir / name).read_text()


@pytest.fixture
def acl(tmp_path: Path) -> _Acl:
    box = _Acl(tmp_path)
    assert box.run("init").returncode == 0
    return box


def test_a_fresh_volume_starts_in_deny(acl: _Acl) -> None:
    assert acl.read("state") == "deny\n"
    assert acl.read("public_ips.txt") == ""
    assert acl.read("owner_suffixes.txt") == ""
    assert acl.read("modes.conf") == ""
    assert acl.gate.read_text() == "255.255.255.255/32\n"


def test_init_keeps_the_lists_but_always_starts_denied(acl: _Acl) -> None:
    # An `open` from before a restart must not outlive the api that opened it.
    assert acl.run("set", "state", stdin="open\n").returncode == 0
    assert acl.run("set", "public_ips", stdin="203.0.113.9\n").returncode == 0
    assert acl.run("init").returncode == 0
    assert acl.read("state") == "deny\n"
    assert acl.read("public_ips.txt") == "203.0.113.9\n"
    assert acl.gate.read_text() == "255.255.255.255/32\n"


def test_an_unchanged_file_is_not_reloaded(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    assert acl.run("set", "public_ips", stdin="203.0.113.9\n").returncode == 0
    assert acl.run("set", "public_ips", stdin="203.0.113.9\n").returncode == 0
    assert acl.log.read_text().splitlines() == ["-k parse", "-k reconfigure"]
    assert not list(acl.dir.glob("*.new"))


def test_a_deny_squid_will_not_reload_stops_squid(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    assert acl.run("set", "state", stdin="open\n").returncode == 0
    result = acl.run("set", "state", stdin="deny\n", FAKE_RECONF_RC="1")
    assert result.returncode == 1
    assert acl.log.read_text().splitlines()[-1] == "-k interrupt"


def test_a_failed_open_reload_leaves_squid_running(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    assert acl.run("set", "state", stdin="open\n", FAKE_RECONF_RC="1").returncode == 1
    assert "-k interrupt" not in acl.log.read_text()
    # The old file is back, so the retry is a change and reloads.
    assert acl.read("state") == "deny\n"
    assert acl.gate.read_text() == "255.255.255.255/32\n"
    assert acl.run("set", "state", stdin="open\n").returncode == 0
    assert acl.log.read_text().splitlines()[-1] == "-k reconfigure"
    assert acl.gate.read_text() == _OPEN_GATE


def test_opening_and_denying_moves_the_gate(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    assert acl.run("set", "state", stdin="open").returncode == 0
    assert acl.gate.read_text() == _OPEN_GATE
    assert acl.run("set", "state", stdin="deny\n").returncode == 0
    assert acl.gate.read_text() == "255.255.255.255/32\n"
    assert acl.log.read_text().splitlines() == ["-k parse", "-k reconfigure"] * 2


def test_a_state_squid_has_not_started_with_is_written_without_a_reload(acl: _Acl) -> None:
    assert acl.run("set", "state", stdin="open\n").returncode == 0
    assert acl.log.read_text().splitlines() == ["-k parse"]


def test_valid_lists_are_written(acl: _Acl) -> None:
    ips = "203.0.113.9\n2001:db8::1\n::ffff:203.0.113.9\n"
    assert acl.run("set", "public_ips", stdin=ips + "\n").returncode == 0
    assert acl.read("public_ips.txt") == ips
    names = ".brain.example.com\n.dev.example-1.net\n"
    assert acl.run("set", "owner_suffixes", stdin=names).returncode == 0
    assert acl.read("owner_suffixes.txt") == names
    assert acl.run("set", "owner_suffixes", stdin="").returncode == 0
    assert acl.read("owner_suffixes.txt") == ""


@pytest.mark.parametrize(
    ("name", "body"),
    [
        ("public_ips", "http_access allow all\n"),
        ("public_ips", "203.0.113.9 10.0.0.0/8\n"),
        ("public_ips", "10.0.0.0/8\n"),
        ("public_ips", '"/etc/passwd"\n'),
        ("owner_suffixes", "brain.example.com\n"),
        ("owner_suffixes", ".com\n"),
        ("owner_suffixes", ".Brain.Example.com\n"),
        ("owner_suffixes", ".a.b c.d\n"),
        ("owner_suffixes", ".-bad.example.com\n"),
        ("owner_suffixes", "".join(f".h{i}.example.com\n" for i in range(65))),
        ("state", "opened\n"),
        ("state", "open\nopen\n"),
        ("state", ""),
    ],
)
def test_bad_input_is_refused_and_changes_nothing(acl: _Acl, name: str, body: str) -> None:
    file = {"public_ips": "public_ips.txt", "owner_suffixes": "owner_suffixes.txt"}.get(name, name)
    before = acl.read(file)
    result = acl.run("set", name, stdin=body)
    assert result.returncode == 2, result.stderr
    assert acl.read(file) == before
    assert acl.gate.read_text() == "255.255.255.255/32\n"
    assert not list(acl.dir.glob("*.new")) and not list(acl.dir.glob("*.old"))
    assert acl.log.read_text() == ""


@pytest.mark.parametrize("args", [(), ("set",), ("set", "gate_src"), ("rm",)])
def test_only_the_fixed_verbs_exist(acl: _Acl, args: tuple[str, ...]) -> None:
    assert acl.run(*args).returncode == 2


def test_a_list_squid_rejects_is_rolled_back(acl: _Acl) -> None:
    assert acl.run("set", "public_ips", stdin="203.0.113.9\n").returncode == 0
    result = acl.run("set", "public_ips", stdin="999.1.1.1\n", FAKE_PARSE_RC="1")
    assert result.returncode == 1
    assert "old file is back" in result.stderr
    assert acl.read("public_ips.txt") == "203.0.113.9\n"
    assert not list(acl.dir.glob("*.old"))


def test_a_failed_reload_is_reported(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    result = acl.run("set", "state", stdin="open\n", FAKE_RECONF_RC="1")
    assert result.returncode == 1
    assert "reconfigure failed" in result.stderr


# --- coder-acl set modes (C2b) -----------------------------------------------------------

_MODES = (
    "10.230.0.33 web\n"
    "10.230.0.40 code github.com .githubusercontent.com\n"
    "10.230.0.35 off\n"
    "10.230.0.63 smoke\n"
)


def test_modes_are_rendered_into_per_mode_lists(acl: _Acl) -> None:
    acl.pid.write_text("1\n")
    assert acl.run("set", "modes", stdin=_MODES).returncode == 0
    assert acl.read("modes.conf").splitlines()[1:] == [
        "acl coder_mode_web src 10.230.0.33/32",
        "acl coder_code_40 src 10.230.0.40/32",
        "acl coder_code_40_dst dstdomain github.com",
        "acl coder_code_40_sni ssl::server_name github.com",
        "acl coder_code_40_dst dstdomain .githubusercontent.com",
        "acl coder_code_40_sni ssl::server_name .githubusercontent.com",
        "acl coder_mode_off src 10.230.0.35/32",
        "acl coder_mode_smoke src 10.230.0.63/32",
        "http_access deny coder_mode_off",
        "http_access allow coder_mode_web",
        "http_access allow coder_mode_smoke",
        "http_access allow coder_code_40 coder_code_40_dst",
        "ssl_bump terminate coder_code_40 !coder_code_40_sni",
    ]
    assert acl.log.read_text().splitlines() == ["-k parse", "-k reconfigure"]
    # The same lines again change nothing and reload nothing.
    assert acl.run("set", "modes", stdin=_MODES).returncode == 0
    assert len(acl.log.read_text().splitlines()) == 2
    # No gateways: no rules at all, so every gateway is refused.
    assert acl.run("set", "modes", stdin="").returncode == 0
    assert acl.read("modes.conf").splitlines()[1:] == []


def test_init_keeps_the_modes(acl: _Acl) -> None:
    assert acl.run("set", "modes", stdin="10.230.0.33 web\n").returncode == 0
    rendered = acl.read("modes.conf")
    assert acl.run("init").returncode == 0
    assert acl.read("modes.conf") == rendered


@pytest.mark.parametrize(
    "body",
    [
        "10.230.0.3 web\n",
        "10.230.0.2 web\n",
        "10.230.0.31 web\n",
        "10.230.0.64 web\n",
        "10.230.1.33 web\n",
        "10.230.0.033 web\n",
        "10.230.0.33 open\n",
        "10.230.0.33 WEB\n",
        "10.230.0.33 web \n",
        "10.230.0.33  web\n",
        "10.230.0.33 web github.com\n",
        "10.230.0.33 code\n",
        "10.230.0.33 code 1.2.3.4\n",
        "10.230.0.33 code *.github.com\n",
        "10.230.0.33 code GitHub.com\n",
        "10.230.0.33 code com\n",
        "10.230.0.33 code .com\n",
        "10.230.0.33 code github.com:443\n",
        '10.230.0.33 code "/etc/passwd"\n',
        "10.230.0.33 code github.com\nhttp_access allow all\n",
        "10.230.0.33 code github.com\thttp_access\n",
        "10.230.0.33 web\n10.230.0.33 off\n",
        "10.230.0.33 code " + " ".join(f"h{i}.io" for i in range(97)) + "\n",
        "10.230.0.33 code " + ".".join(["a" * 60] * 300) + ".com\n",
        "10.230.0.33 code " + ".".join(["a" * 60] * 5) + ".com\n",
        "10.230.0.33 code github.com " + "x" * 40000 + ".com\n",
        "".join(f"10.230.0.{32 + i} web\n" for i in range(32)) + "10.230.0.33 web\n",
    ],
)
def test_bad_modes_are_refused_and_change_nothing(acl: _Acl, body: str) -> None:
    before = acl.read("modes.conf")
    result = acl.run("set", "modes", stdin=body)
    assert result.returncode == 2, result.stderr
    assert acl.read("modes.conf") == before
    assert not list(acl.dir.glob("*.new")) and not list(acl.dir.glob("*.in"))
    assert acl.log.read_text() == ""


def test_modes_squid_rejects_are_rolled_back(acl: _Acl) -> None:
    assert acl.run("set", "modes", stdin="10.230.0.33 web\n").returncode == 0
    rendered = acl.read("modes.conf")
    result = acl.run("set", "modes", stdin="10.230.0.33 off\n", FAKE_PARSE_RC="1")
    assert result.returncode == 1
    assert acl.read("modes.conf") == rendered
    assert not list(acl.dir.glob("*.old")) and not list(acl.dir.glob("*.in"))


def test_the_longest_line_the_supervisor_renders_is_taken(acl: _Acl) -> None:
    # 96 hosts of 253 characters (supervisor.coder_netmode's MAX_HOSTS and MAX_HOST_CHARS).
    label, tail = "a" * 63, "b" * 61
    hosts = [f"{i:03d}{label[3:]}.{label}.{label}.{tail}" for i in range(96)]
    assert all(len(h) == 253 for h in hosts)
    line = "10.230.0.63 code " + " ".join(hosts)
    result = acl.run("set", "modes", stdin=line + "\n")
    assert result.returncode == 0, result.stderr
    assert acl.read("modes.conf").count("dstdomain") == 96
    assert acl.run("set", "modes", stdin=line + " x" + tail + ".io\n").returncode == 2


def test_a_full_set_of_gateways_is_taken(acl: _Acl) -> None:
    body = "".join(f"10.230.0.{32 + i} web\n" for i in range(32))
    assert acl.run("set", "modes", stdin=body).returncode == 0
    assert acl.read("modes.conf").count("acl coder_mode_web src") == 32
