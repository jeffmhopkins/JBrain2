"""Per-session network modes (coder_netmode.py; CODER_SESSIONS_PLAN C2b): a security
path.

What is pinned: the hosts that reach Squid config are plain names or leading-dot
suffixes and nothing else, reduced to a set Squid 6 accepts; the lines are rebuilt from
the gateways docker has now, so an address a stale line named is never remembered; a
session with no mode pushed, and an address two gateways claim, get nothing; every
gateway start is listed before it can dial out; and the HTTP route takes only the api's
whole table.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from supervisor.app import create_app
from supervisor.coder import CoderProbes
from supervisor.coder_docker import ExecResult
from supervisor.coder_netmode import (
    EGRESS_MODES_ARGV,
    MAX_ENTRIES,
    MAX_HOST_CHARS,
    MAX_HOSTS,
    CoreGateway,
    EgressModes,
    ModeEntry,
    ModesError,
    canonical_hosts,
    parse_entry,
    render,
    valid_host,
)
from supervisor.coder_smoke import CoderSmokes
from supervisor.config import Settings
from tests.conftest import AUTH, TOKEN, FakeGateway
from tests.test_coder_smoke import FakeOps

if TYPE_CHECKING:
    from collections.abc import Sequence

SID = "abc123def45"
SID2 = "zyx987wvu65"
SID3 = "qqq111rrr22"
CODE = ModeEntry("code", ("github.com", "pypi.org"))


# --- hosts -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    ["github.com", ".githubusercontent.com", "a-b.c-d.example.co.uk", "x1.io"],
)
def test_plain_names_and_suffixes_are_hosts(host: str) -> None:
    assert valid_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "",
        "com",
        ".com",
        "1.2.3.4",
        "10.230.0.2",
        "[::1]",
        "::1",
        "*.github.com",
        "github.*",
        "GitHub.com",
        "-bad.com",
        "bad-.com",
        "a..com",
        "github.com.",
        "..github.com",
        "github.com/x",
        "github.com:443",
        "git hub.com",
        "github.com\nhttp_access allow all",
        'github.com"',
        "a" * 64 + ".com",
        ".".join(["a" * 60] * 5) + ".com",
        5,
        None,
    ],
)
def test_everything_else_is_refused(host: object) -> None:
    assert not valid_host(host)
    with pytest.raises(ValueError, match="not a plain name"):
        canonical_hosts([host])  # type: ignore[list-item]


def test_canonical_hosts_drop_repeats_and_what_a_suffix_covers() -> None:
    # Squid 6 refuses a list naming a host and a suffix that covers it.
    assert canonical_hosts(
        [
            "pypi.org",
            "github.com",
            ".github.com",
            "api.github.com",
            "pypi.org",
            "notgithub.com",
            ".githubusercontent.com",
            ".objects.githubusercontent.com",
        ]
    ) == (".github.com", ".githubusercontent.com", "notgithub.com", "pypi.org")


def test_canonical_hosts_are_bounded() -> None:
    hosts = [f"h{i}.example.com" for i in range(MAX_HOSTS)]
    assert len(canonical_hosts(hosts)) == MAX_HOSTS
    with pytest.raises(ValueError, match="more than"):
        canonical_hosts([*hosts, "one.more.com"])


def test_parse_entry() -> None:
    assert parse_entry("web", ["ignored.com"]) == ModeEntry("web")
    assert parse_entry("off", []) == ModeEntry("off")
    assert parse_entry("code", ["pypi.org", "github.com"]) == CODE
    with pytest.raises(ValueError, match="unknown"):
        parse_entry("open", [])
    with pytest.raises(ValueError):
        parse_entry("code", ["1.1.1.1"])


# --- render ------------------------------------------------------------------------


def _gw(sid: str, ip: str, kind: str = "session") -> CoreGateway:
    return CoreGateway(sid, kind, ip)


def test_each_gateway_gets_its_own_session_s_mode() -> None:
    gateways = [
        _gw(SID, "10.230.0.40"),
        _gw(SID2, "10.230.0.33"),
        _gw(SID3, "10.230.0.35"),
        _gw("smokesmoke1", "10.230.0.34", "smoke"),
    ]
    table = {SID: CODE, SID2: ModeEntry("web"), SID3: ModeEntry("off")}
    assert render(gateways, table).decode().splitlines() == [
        "10.230.0.33 web",
        "10.230.0.34 smoke",
        "10.230.0.35 off",
        "10.230.0.40 code github.com pypi.org",
    ]


def test_a_gateway_without_a_pushed_mode_gets_nothing() -> None:
    gateways = [
        _gw(SID, "10.230.0.33"),
        _gw(SID2, "10.230.0.34", "probe"),
        _gw(SID3, "10.230.0.35"),
    ]
    out = render(gateways, {SID3: ModeEntry("code", ())})
    assert out == b"10.230.0.33 off\n10.230.0.34 off\n10.230.0.35 off\n"


def test_an_address_two_gateways_claim_is_listed_for_neither() -> None:
    gateways = [
        _gw(SID, "10.230.0.33"),
        _gw(SID2, "10.230.0.33"),
        _gw(SID3, "10.230.0.34"),
        # The same gateway twice (docker's view and the one starting) is one claim.
        _gw(SID3, "10.230.0.34"),
    ]
    table = {SID: ModeEntry("web"), SID2: ModeEntry("web"), SID3: ModeEntry("web")}
    assert render(gateways, table) == b"10.230.0.34 web\n"


@pytest.mark.parametrize(
    "gateway",
    [
        _gw(SID, "10.230.0.3"),
        _gw(SID, "10.230.0.2"),
        _gw(SID, "10.230.0.64"),
        _gw(SID, "10.230.0.031"),
        _gw(SID, "10.230.0.40 web\n10.230.0.41"),
        _gw(SID, "::1"),
        _gw("not a sid", "10.230.0.40"),
    ],
)
def test_only_a_gateway_address_and_a_sid_are_rendered(gateway: CoreGateway) -> None:
    assert render([gateway], {SID: ModeEntry("web")}) == b""


def test_nothing_renders_empty() -> None:
    assert render([], {SID: ModeEntry("web")}) == b""


# --- the pushes --------------------------------------------------------------------


class ModesOps(FakeOps):
    def __init__(self) -> None:
        super().__init__()
        self.gateways: list[CoreGateway] = []

    def core_gateways(self) -> list[CoreGateway]:
        self._maybe_fail("core_gateways")
        return list(self.gateways)

    def pushed(self) -> list[str]:
        return [
            (stdin or b"").decode()
            for argv, stdin in self.exec_calls
            if argv == EGRESS_MODES_ARGV
        ]


@pytest.fixture
def ops() -> ModesOps:
    return ModesOps()


def test_a_table_replaces_the_last_and_is_pushed_whole(ops: ModesOps) -> None:
    modes = EgressModes(ops)
    ops.gateways = [_gw(SID, "10.230.0.33"), _gw(SID2, "10.230.0.34")]
    assert modes.set_table({SID: ModeEntry("web"), SID2: CODE}) == 2
    assert modes.set_table({SID2: ModeEntry("off")}) == 2
    assert ops.pushed() == [
        "10.230.0.33 web\n10.230.0.34 code github.com pypi.org\n",
        "10.230.0.33 off\n10.230.0.34 off\n",
    ]
    # A later push reads docker again: a removed gateway's line is gone.
    ops.gateways = [_gw(SID2, "10.230.0.34")]
    assert modes.push() == 1
    assert ops.pushed()[-1] == "10.230.0.34 off\n"


def test_a_bad_table_is_refused_before_anything_is_pushed(ops: ModesOps) -> None:
    modes = EgressModes(ops)
    with pytest.raises(ValueError, match="bad sid"):
        modes.set_table({"x": ModeEntry("web")})
    many = {f"{i:011d}": ModeEntry("web") for i in range(MAX_ENTRIES + 1)}
    with pytest.raises(ValueError, match="more than"):
        modes.set_table(many)
    assert ops.pushed() == []


@pytest.mark.parametrize(
    "failure",
    [
        ("exec", ExecResult(1, b"squid rejected", False)),
        ("exec", RuntimeError("coder-egress was never created")),
        ("docker", RuntimeError("socket")),
    ],
)
def test_a_failed_push_is_a_modes_error(
    ops: ModesOps, failure: tuple[str, ExecResult | Exception]
) -> None:
    where, what = failure
    if where == "exec":
        ops.execs[EGRESS_MODES_ARGV] = [what]
    else:
        assert isinstance(what, Exception)
        ops.fail["core_gateways"] = what
    with pytest.raises(ModesError):
        EgressModes(ops).set_table({SID: ModeEntry("web")})


def test_a_refused_table_is_not_kept(ops: ModesOps) -> None:
    modes = EgressModes(ops)
    ops.gateways = [_gw(SID, "10.230.0.33")]
    modes.set_table({SID: ModeEntry("off")})
    ops.execs[EGRESS_MODES_ARGV] = [
        ExecResult(1, b"squid rejected", False),
        ExecResult(0, b"", False),
    ]
    with pytest.raises(ModesError):
        modes.set_table({SID: ModeEntry("web")})
    # The next push (a gateway start's, or a retry) renders from the table coder-egress
    # last took, never the refused one.
    modes.push()
    assert ops.pushed()[-1] == "10.230.0.33 off\n"


def test_a_starting_gateway_is_listed_before_it_starts_and_until_docker_has_it(
    ops: ModesOps,
) -> None:
    modes = EgressModes(ops)
    modes.set_table({SID: ModeEntry("web"), SID2: ModeEntry("off")})
    # A stale line for .33 (a session gone) must not survive the push for the new one.
    with modes.starting(SID2, "session", "10.230.0.33"):
        assert ops.pushed()[-1] == "10.230.0.33 off\n"
        # A push from the api while it starts still lists it.
        modes.set_table({SID2: ModeEntry("web")})
        assert ops.pushed()[-1] == "10.230.0.33 web\n"
    modes.push()
    assert ops.pushed()[-1] == ""


def test_a_starting_push_that_fails_lists_nothing_and_starts_nothing(
    ops: ModesOps,
) -> None:
    modes = EgressModes(ops)
    ops.execs[EGRESS_MODES_ARGV] = [
        ExecResult(2, b"", False),
        ExecResult(0, b"", False),
    ]
    entered = False
    with pytest.raises(ModesError), modes.starting(SID, "smoke", "10.230.0.33"):
        entered = True
    assert not entered
    modes.push()
    assert ops.pushed()[-1] == ""


@pytest.mark.parametrize(
    ("sid", "ip"), [("bad", "10.230.0.33"), (SID, "10.230.0.3"), (SID, "x")]
)
def test_starting_refuses_a_bad_gateway(ops: ModesOps, sid: str, ip: str) -> None:
    with (
        pytest.raises(ValueError, match="bad gateway"),
        EgressModes(ops).starting(sid, "session", ip),
    ):
        pass  # pragma: no cover - never entered


# --- the route ---------------------------------------------------------------------


def _client(ops: ModesOps, configured: bool = True) -> TestClient:
    smokes = CoderSmokes(ops) if configured else None
    app = create_app(
        Settings(supervisor_token=TOKEN),
        FakeGateway([]),
        watch_api=False,
        coder=CoderProbes(ops),  # type: ignore[arg-type]
        smokes=smokes,
    )
    return TestClient(app)


def _post(client: TestClient, sessions: Sequence[object]) -> tuple[int, object]:
    resp = client.post("/coder/egress_modes", headers=AUTH, json={"sessions": sessions})
    return resp.status_code, resp.json()


def test_the_route_pushes_the_api_s_table(ops: ModesOps) -> None:
    ops.gateways = [_gw(SID, "10.230.0.33"), _gw(SID2, "10.230.0.34")]
    status, body = _post(
        _client(ops),
        [
            {"sid": SID, "mode": "code", "hosts": ["github.com", ".github.com"]},
            {"sid": SID2, "mode": "web"},
        ],
    )
    assert (status, body) == (200, {"listed": 2})
    assert ops.pushed() == ["10.230.0.33 code .github.com\n10.230.0.34 web\n"]


@pytest.mark.parametrize(
    "sessions",
    [
        [{"sid": SID, "mode": "open"}],
        [{"sid": "BAD", "mode": "web"}],
        [{"sid": SID, "mode": "web", "extra": 1}],
        [{"sid": SID, "mode": "code", "hosts": ["x" * 254]}],
        [{"sid": SID, "mode": "code", "hosts": ["*.github.com"]}],
        [{"sid": SID, "mode": "code", "hosts": [f"h{i}.io" for i in range(97)]}],
        [{"sid": SID, "mode": "web"}, {"sid": SID, "mode": "off"}],
        [{"sid": f"{i:011d}", "mode": "web"} for i in range(MAX_ENTRIES + 1)],
    ],
)
def test_the_route_refuses_a_bad_table(ops: ModesOps, sessions: list[object]) -> None:
    status, _ = _post(_client(ops), sessions)
    assert status == 422
    assert ops.pushed() == []


def test_the_route_answers_503_when_egress_fails_or_is_not_configured(
    ops: ModesOps,
) -> None:
    ops.execs[EGRESS_MODES_ARGV] = [ExecResult(1, b"", False)]
    status, body = _post(_client(ops), [{"sid": SID, "mode": "web"}])
    assert status == 503 and "refused the modes" in str(body)
    assert _post(_client(ops, configured=False), [])[0] == 503


# --- coder-acl's bounds ------------------------------------------------------------


def _script_int(name: str) -> int:
    script = Path(__file__).resolve().parents[2] / "deploy/coder-egress/coder-acl.sh"
    (value,) = re.findall(rf"^{name}=(\d+)$", script.read_text(), re.MULTILINE)
    return int(value)


def test_the_longest_line_the_supervisor_renders_fits_coder_acl_s_cap() -> None:
    # MAX_HOSTS distinct hosts of the longest length, none covering another.
    label = "a" * 63
    tail = "b" * (MAX_HOST_CHARS - 3 * 64)
    hosts = [f"{i:03d}{label[3:]}.{label}.{label}.{tail}" for i in range(MAX_HOSTS)]
    assert all(len(h) == MAX_HOST_CHARS and valid_host(h) for h in hosts)
    entry = parse_entry("code", hosts)
    assert len(entry.hosts) == MAX_HOSTS
    body = render([_gw(SID, "10.230.0.63")], {SID: entry})
    longest = max(len(line) for line in body.decode().splitlines())
    assert longest <= _script_int("MAX_LINE_CHARS")
    assert _script_int("MAX_HOSTS") >= MAX_HOSTS
