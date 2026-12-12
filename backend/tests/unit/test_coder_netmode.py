"""Coder network modes on the api side (jbrain.coder.netmode; CODER_SESSIONS_PLAN C2b), a
security path held at 100%: the hosts that reach coder-egress's Squid config are plain names
or leading-dot suffixes and nothing else; the supervisor's table is built from the rows and
never widens a row it cannot read; the MCP tools are refused per mode; and a narrowing is
told from a widening, so the gateway cuts tunnels only when reach was taken away."""

from __future__ import annotations

import pytest

from jbrain.coder import netmode as nm


@pytest.mark.parametrize(
    "host", ["github.com", ".githubusercontent.com", "a-b.c-d.example.co.uk", "x1.io"]
)
def test_plain_names_and_suffixes_are_hosts(host: str) -> None:
    assert nm.valid_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "",
        "com",
        ".com",
        "1.2.3.4",
        "[::1]",
        "*.github.com",
        "github.*",
        "-bad.com",
        "a..com",
        "github.com.",
        "github.com/x",
        "github.com:443",
        "git hub.com",
        "github.com\nhttp_access allow all",
        "a" * 64 + ".com",
        ".".join(["a" * 60] * 5) + ".com",
        5,
        None,
    ],
)
def test_everything_else_is_refused(host: object) -> None:
    assert not nm.valid_host(host)
    with pytest.raises(nm.HostsError):
        nm.canonical_hosts([host], limit=10)


def test_canonical_hosts_lowercase_dedupe_and_drop_what_a_suffix_covers() -> None:
    assert nm.canonical_hosts(
        [" GitHub.com ", ".github.com", "api.github.com", "pypi.org", "pypi.org", "x.io"],
        limit=3,
    ) == (".github.com", "pypi.org", "x.io")
    with pytest.raises(nm.HostsError, match="at most 2"):
        nm.canonical_hosts(["a.io", "b.io", "c.io"], limit=2)


def test_the_default_code_list_is_valid_and_canonical() -> None:
    assert nm.canonical_hosts(nm.DEFAULT_CODE_HOSTS, limit=nm.MAX_CODE_HOSTS) == tuple(
        sorted(nm.DEFAULT_CODE_HOSTS)
    )


def test_validate_mode() -> None:
    for mode in ("off", "code", "web"):
        assert nm.validate_mode(mode) == mode
    for bad in ("open", "", None, "WEB"):
        with pytest.raises(nm.HostsError):
            nm.validate_mode(bad)


@pytest.mark.parametrize(
    ("host", "ok"),
    [
        ("github.com", True),
        ("GitHub.com.", True),
        ("api.github.com", False),
        ("x.example.org", True),
        ("example.org", True),
        ("notexample.org", False),
        ("evil.com", False),
    ],
)
def test_host_allowed_matches_like_squid_s_dstdomain(host: str, ok: bool) -> None:
    assert nm.host_allowed(host, ("github.com", ".example.org")) is ok


@pytest.mark.parametrize(
    ("old", "new", "narrowing"),
    [
        (("web", ()), ("code", ("a.io",)), True),
        (("web", ()), ("off", ()), True),
        (("code", ("a.io",)), ("off", ()), True),
        (("off", ()), ("code", ("a.io",)), False),
        (("code", ("a.io",)), ("web", ()), False),
        (("web", ()), ("web", ()), False),
        (("off", ()), ("off", ()), False),
        (("code", ("a.io",)), ("code", ("a.io", "b.io")), False),
        (("code", ("a.io", "b.io")), ("code", ("a.io",)), True),
        (("code", ("x.a.io",)), ("code", (".a.io",)), False),
        (("code", (".a.io",)), ("code", ("x.a.io",)), True),
        (("code", (".x.a.io",)), ("code", (".a.io",)), False),
        (("code", (".a.io",)), ("code", (".x.a.io",)), True),
    ],
)
def test_is_narrowing(
    old: tuple[str, tuple[str, ...]], new: tuple[str, tuple[str, ...]], narrowing: bool
) -> None:
    assert nm.is_narrowing(old[0], old[1], new[0], new[1]) is narrowing


def test_the_supervisor_s_table_from_the_rows() -> None:
    gl = "gitlab.example.com"
    rows = [
        ("aaaaaaaaaaa", "web", ("ignored.io",), gl, True),
        ("bbbbbbbbbbb", "code", ("docs.example.org",), None, False),
        ("ccccccccccc", "off", (), gl, False),
        # A stored mode or host list that no longer validates never widens the row.
        ("ddddddddddd", "open", (), gl, False),
        ("eeeeeeeeeee", "code", ("*.evil.com",), None, False),
        # The repo's host: always in Code, and in Off only while the clone runs, as a Code
        # list of that one host.
        ("fffffffffff", "code", (), gl, False),
        ("ggggggggggg", "off", (), gl, True),
        ("hhhhhhhhhhh", "off", (), None, True),
        ("iiiiiiiiiii", "off", (), "1.2.3.4", True),
    ]
    assert nm.egress_table(rows, ("github.com",)) == [
        {"sid": "aaaaaaaaaaa", "mode": "web"},
        {"sid": "bbbbbbbbbbb", "mode": "code", "hosts": ["docs.example.org", "github.com"]},
        {"sid": "ccccccccccc", "mode": "off"},
        {"sid": "ddddddddddd", "mode": "off"},
        {"sid": "eeeeeeeeeee", "mode": "code", "hosts": ["github.com"]},
        {"sid": "fffffffffff", "mode": "code", "hosts": ["github.com", gl]},
        {"sid": "ggggggggggg", "mode": "code", "hosts": [gl]},
        {"sid": "hhhhhhhhhhh", "mode": "off"},
        {"sid": "iiiiiiiiiii", "mode": "off"},
    ]


def test_a_code_list_that_cannot_be_held_falls_back_to_the_repo_s_host() -> None:
    owner = tuple(f"o{i}.example.com" for i in range(90))
    assert nm.effective_reach("code", owner, (), "git.example.net") == (
        "code",
        ("git.example.net",),
    )
    assert nm.effective_reach("code", owner, (), None) == ("code", ())
    # The whole list at its bounds, the repo's host included, still fits.
    owner = tuple(f"o{i}.example.com" for i in range(nm.MAX_CODE_HOSTS))
    extra = tuple(f"h{i}.example.org" for i in range(nm.MAX_EXTRA_HOSTS))
    _, hosts = nm.effective_reach("code", owner, extra, "git.example.net")
    assert len(hosts) == nm.MAX_SESSION_HOSTS


def test_an_off_session_s_clone_is_a_narrowing_once_it_returns() -> None:
    gl = "gitlab.example.com"
    during = nm.effective_reach("off", ("github.com",), (), gl, cloning=True)
    after = nm.effective_reach("off", ("github.com",), (), gl)
    assert nm.is_narrowing(*during, *after)
    during = nm.effective_reach("code", ("github.com",), (), gl, cloning=True)
    after = nm.effective_reach("code", ("github.com",), (), gl)
    assert not nm.is_narrowing(*during, *after)


@pytest.mark.parametrize(
    ("url", "host"),
    [
        ("https://github.com/a/b.git", "github.com"),
        ("https://GitLab.Example.com:443/a", "gitlab.example.com"),
        ("https://127.0.0.1/a", None),
        ("https://localhost/a", None),
        (None, None),
        ("https://[::1/a", None),
    ],
)
def test_repo_host(url: object, host: str | None) -> None:
    assert nm.repo_host(url) == host


HOSTS = ("github.com", ".example.org")


@pytest.mark.parametrize(
    ("mode", "tool", "arguments", "refused"),
    [
        ("web", "web_search", {"query": "x"}, None),
        ("web", "web_fetch", {"url": "https://anything.com/"}, None),
        ("off", "web_search", {}, "Off"),
        ("off", "web_fetch", {"url": "https://github.com/"}, "Off"),
        ("bogus", "web_fetch", {"url": "https://github.com/"}, "Off"),
        ("code", "web_search", {"query": "x"}, "search query"),
        ("code", "web_fetch", {"url": "https://github.com/x"}, None),
        ("code", "web_fetch", {"url": "http://docs.example.org/"}, None),
        ("code", "web_fetch", {"url": "HTTPS://GITHUB.COM/"}, None),
        ("code", "web_fetch", {"url": "https://evil.com/"}, "not on its host list"),
        ("code", "web_fetch", {"url": "https://github.com.evil.com/"}, "not on its host"),
        ("code", "web_fetch", {"url": "https://1.1.1.1/"}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": "https://[::1]/"}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": "https://[::1/"}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": "ftp://github.com/"}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": "https:///x"}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": 5}, "plain http(s) URL"),
        ("code", "web_fetch", {"url": "https://github.com/" + "x" * 5000}, "plain http(s)"),
        ("code", "web_fetch", "junk", "plain http(s) URL"),
        # Parser-confusion bypasses: urlsplit reads github.com, a browser reads evil.com.
        ("code", "web_fetch", {"url": "http://evil.com\\@github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "http://evil.com\\.github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "http://evil.com\\.example.org/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://evil.com@github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://u:p@github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://@github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": " https://github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com/ x"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com/\tx"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com\x00.evil.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com/\x7f"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com:8443/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com:99999/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com:x/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://git_hub.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://localhost/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "javascript://github.com/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://github.com:443/x"}, None),
        ("code", "web_fetch", {"url": "http://github.com:80/x"}, None),
        ("code", "web_fetch", {"url": "https://github.com./x"}, None),
        ("code", "web_fetch", {"url": "https://github.com../x"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "https://.example.org/"}, "plain http(s)"),
        ("code", "web_fetch", {"url": "http://[v1.x.example.org]/"}, "plain http(s)"),
        # A suffix matches on a label boundary only.
        ("code", "web_fetch", {"url": "https://evilexample.org/"}, "not on its host list"),
        ("code", "web_fetch", {"url": "https://example.org/"}, None),
        ("code", "other_tool", {}, None),
        ("off", None, {}, None),
    ],
)
def test_mcp_refusal(mode: str, tool: object, arguments: object, refused: str | None) -> None:
    why = nm.mcp_refusal(mode, tool, arguments, HOSTS)
    if refused is None:
        assert why is None
    else:
        assert why is not None and refused in why
