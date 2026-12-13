"""Coder sessions' network modes on the api side (CODER_SESSIONS_PLAN C2b): a security path.

A session's mode says what its sandbox may reach: **off** (nothing leaves the box), **code**
(the owner's Code host list plus the session's own `extra_hosts`) or **web** (any public
site). Two paths leave the box for a session, so the mode is enforced twice: in coder-egress
for the sandbox's own traffic (the supervisor renders the lists from what `egress_table`
builds here), and in `/api/coder/mcp` for the tools that leave from the api itself
(`mcp_refusal`): `web_fetch` cannot be told apart by coder-egress, and `web_search` goes
out through SearXNG.

Hosts reach a Squid config, so they are matched whole: a lowercase host name or a
leading-dot suffix of at least two labels, the last alphabetic. Never an address, never a
wildcard, bounded in number and length. `canonical_hosts` also drops what a listed suffix
covers, since Squid refuses a list naming both.

**The repo's host.** A session's clone (and its later fetches) go through coder-egress, so the
repo URL's host is part of what a session reaches: always in Code (`effective_reach`), and in
Off only while its clone runs, rendered as a Code list of that one host so the supervisor and
coder-acl need no mode of their own for it. Web reaches it anyway.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Final
from urllib.parse import urlsplit

MODES: Final = ("off", "code", "web")
DEFAULT_MODE: Final = "code"
# The owner's Code list, before they edit it (Settings): GitHub's git, codeload, release and
# object hosts, PyPI, npm, crates.io, the Go proxy, and Debian's mirror (which also serves the
# security archive) for the session's own `sudo apt-get`.
DEFAULT_CODE_HOSTS: Final = (
    "deb.debian.org",
    "github.com",
    "codeload.github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "pypi.org",
    "files.pythonhosted.org",
    "registry.npmjs.org",
    "crates.io",
    "index.crates.io",
    "static.crates.io",
    "proxy.golang.org",
    "sum.golang.org",
)
HOST_RE: Final = re.compile(r"\.?(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
MAX_HOST_CHARS: Final = 253
MAX_EXTRA_HOSTS: Final = 16
MAX_CODE_HOSTS: Final = 64
# One session's whole list (the owner's, its own and its repo's host), within the 96 the
# supervisor and coder-acl accept.
MAX_SESSION_HOSTS: Final = MAX_CODE_HOSTS + MAX_EXTRA_HOSTS + 1

_FETCH_TOOL: Final = "web_fetch"
_SEARCH_TOOL: Final = "web_search"
OFF_REFUSAL: Final = (
    "This Coder session's network is Off: nothing leaves the box, so {tool} is not available."
)
SEARCH_REFUSAL: Final = (
    "This Coder session's network is Code: a search query is data leaving the box, so"
    " web_search is not available. The owner can switch the session to Web."
)
FETCH_REFUSAL: Final = (
    "This Coder session's network is Code: {host} is not on its host list. The owner can add"
    " it to the session's hosts or switch the session to Web."
)
BAD_URL_REFUSAL: Final = (
    "web_fetch needs a plain http(s) URL with a host name: no credentials, no port but 80 or"
    " 443, no backslash, space or control character."
)
_URL_PORTS: Final = (None, 80, 443)


class HostsError(ValueError):
    """A host list that is not plain names or suffixes, or too long."""


def valid_host(host: object) -> bool:
    return (
        isinstance(host, str)
        and len(host) <= MAX_HOST_CHARS
        and HOST_RE.fullmatch(host) is not None
    )


def canonical_hosts(hosts: Iterable[object], *, limit: int) -> tuple[str, ...]:
    """The hosts lowercased, each checked whole, without repeats or any a listed suffix
    already covers (`.github.com` covers `github.com` and `api.github.com`), sorted.
    HostsError on anything else, or on more than `limit`."""
    unique: set[str] = set()
    for raw in hosts:
        host = raw.strip().lower() if isinstance(raw, str) else raw
        if not valid_host(host):
            raise HostsError(f"{str(raw)[:80]!r} is not a host name or a .suffix")
        assert isinstance(host, str)
        unique.add(host)
    suffixes = {h for h in unique if h.startswith(".")}
    out = tuple(sorted(h for h in unique if not _covered(h, suffixes)))
    if len(out) > limit:
        raise HostsError(f"at most {limit} hosts")
    return out


def _covered(host: str, suffixes: set[str]) -> bool:
    return any(s != host and (host == s[1:] or host.endswith(s)) for s in suffixes)


def validate_mode(mode: object) -> str:
    if mode not in MODES:
        raise HostsError("network_mode must be off, code or web")
    assert isinstance(mode, str)
    return mode


def host_allowed(host: str, hosts: Iterable[str]) -> bool:
    """Squid's dstdomain match: an exact name, or anything under a `.suffix` (the suffix's
    own name included), matched on a label boundary."""
    host = host.lower().rstrip(".")
    for entry in hosts:
        if entry.startswith("."):
            label = entry[1:]
            if host == label or host.endswith("." + label):
                return True
        elif host == entry:
            return True
    return False


def is_narrowing(
    old_mode: str, old_hosts: Sequence[str], new_mode: str, new_hosts: Sequence[str]
) -> bool:
    """Whether a change can take away reach a tunnel already open may be using. The host
    lists are a Code session's whole lists (the owner's and its own)."""
    rank = {"off": 0, "code": 1, "web": 2}
    if rank[new_mode] != rank[old_mode]:
        return rank[new_mode] < rank[old_mode]
    if new_mode != "code":
        return False
    return not all(_entry_covered(h, new_hosts) for h in old_hosts)


def _entry_covered(entry: str, hosts: Sequence[str]) -> bool:
    # A suffix is still covered only by the same or a wider suffix.
    if entry.startswith("."):
        return any(n.startswith(".") and (entry == n or entry.endswith(n)) for n in hosts)
    return host_allowed(entry, hosts)


def repo_host(repo_url: object) -> str | None:
    """The host of a (validated) repo URL, when it is a plain host name."""
    if not isinstance(repo_url, str):
        return None
    try:
        host = urlsplit(repo_url).hostname
    except ValueError:
        return None
    return host if valid_host(host) else None


def effective_reach(
    mode: str,
    code_hosts: Sequence[str],
    extra_hosts: Sequence[str],
    repo: str | None,
    *,
    cloning: bool = False,
) -> tuple[str, tuple[str, ...]]:
    """What coder-egress lets a session reach, as (mode, whole Code list). Code is the
    owner's list, the session's own and the repo's host; Off is Code with the repo's host
    alone while the clone runs (`cloning`), else nothing. An unknown mode is Off; a row whose
    own hosts no longer validate gets the owner's list and the repo's host, and one whose
    owner's list does not either gets the repo's host alone: never more."""
    mode = mode if mode in MODES else "off"
    repos = [repo] if repo is not None and valid_host(repo) else []
    if mode == "web":
        return "web", ()
    if mode == "code":
        for hosts in ([*code_hosts, *extra_hosts, *repos], [*code_hosts, *repos]):
            try:
                return "code", canonical_hosts(hosts, limit=MAX_SESSION_HOSTS)
            except HostsError:
                continue
        return "code", tuple(repos)
    if cloning and repos:
        return "code", tuple(repos)
    return "off", ()


def egress_table(
    rows: Iterable[tuple[str, str, Sequence[str], str | None, bool]], code_hosts: Sequence[str]
) -> list[dict[str, object]]:
    """The supervisor's `coder.egress_modes` body from (sid, mode, extra_hosts, repo host,
    cloning) rows, each rendered as its `effective_reach`."""
    out: list[dict[str, object]] = []
    for sid, mode, extra, repo, cloning in rows:
        reach, hosts = effective_reach(mode, code_hosts, extra, repo, cloning=cloning)
        entry: dict[str, object] = {"sid": sid, "mode": reach}
        if reach == "code":
            entry["hosts"] = list(hosts)
        out.append(entry)
    return out


def _plain(url: str) -> bool:
    # A backslash, space or control character is read differently by different URL parsers
    # (`http://evil.com\@github.com/` is github.com to urlsplit, evil.com to a browser).
    return not any(c == "\\" or c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url)


def url_host(url: object) -> str | None:
    if not isinstance(url, str) or len(url) > 4096 or not _plain(url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    # No userinfo, and no bracketed literal (IPv6, or urlsplit's IPvFuture pass-through).
    if "@" in parts.netloc or "[" in parts.netloc or port not in _URL_PORTS:
        return None
    host = host.removesuffix(".")
    if host.startswith("."):
        return None
    return host if valid_host(host) else None


def mcp_refusal(mode: str, tool: object, arguments: object, hosts: Sequence[str]) -> str | None:
    """Why a `tools/call` is refused for this session's mode, or None when the mode allows
    it. Unknown modes are Off; `hosts` is the session's whole Code list."""
    if tool not in (_FETCH_TOOL, _SEARCH_TOOL):
        return None
    if mode == "web":
        return None
    if mode != "code":
        return OFF_REFUSAL.format(tool=tool)
    if tool == _SEARCH_TOOL:
        return SEARCH_REFUSAL
    url = arguments.get("url") if isinstance(arguments, Mapping) else None
    host = url_host(url)
    if host is None:
        return BAD_URL_REFUSAL
    if not host_allowed(host, hosts):
        return FETCH_REFUSAL.format(host=host[:100])
    return None
