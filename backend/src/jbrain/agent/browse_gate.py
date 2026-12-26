"""The `browse` tool's fetch-first gate: a browser only for a site web_fetch could not read.

Owner decision 2026-10-05 (docs/plans/BROWSER_AGENT_PLAN.md B1): a browse run costs a minute
or more of the box's model and a Chromium context, and jerv reached for it on pages an
ordinary fetch reads in seconds. So `browse` is refused unless, earlier in the SAME turn,
`web_fetch` of some page of the same site came back needing a browser — a location/store
picker (`gated`), an unrendered JavaScript app (`js_shell`), a page that says outright this
browser is not supported (`unsupported`), a page too thin to be the content, or a bot wall,
challenge page or other hard block (`blocked`, including a site on the 24h skip list), which
is exactly where a real browser can get through.
The tools decide it, from the fetch result's own flags recorded on the turn's ToolContext,
never from the model's judgment or the result text: there is no "needs interaction"
override, because the agent cannot be trusted to make that call. The accepted cost: a page
that fetches fine but hides its data behind a click is refused (revisit if it bites).

"The same site" is the registrable domain (eTLD+1, from the bundled Public Suffix List), so
`www.` and other subdomains match their parent and `bbc.co.uk` is not lumped in with every
other `.co.uk` site. An address with no registrable domain (an IP, `localhost`) never passes.
A fetch that redirected to another site opens only the site it ended on: that is the page that
needed the browser. Only `start_url` is checked here; where the run navigates afterwards is the
browse policy's business (`browse_policy.check_url`), not this gate's.
"""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

from tld import get_fld

from jbrain.web.fetch import THIN_PAGE_CHARS, FetchResult

# Why a fetch said the page needs a browser, as the refusal and the trace name it.
GATED = "gated"
JS_SHELL = "js_shell"
THIN = "thin"
BLOCKED = "blocked"
UNSUPPORTED = "unsupported"

# A page that tells the visitor their browser can't run it. Flightradar24's live map
# (2026-12-26) answers a fetch with "your current browser does not support WebGL2", wrapped in
# enough menus and a login form to clear the thin-page bar and with no SPA marker the shell
# detector knows, so the gate refused browse on the one site that most needed it. The wording
# is the site saying so; checked near the top only, so an article that quotes such a notice
# further down is not mistaken for one. Only WebGL/JavaScript notices: the generic "browser
# not supported" banner ships hidden on many pages a fetch reads fine.
_UNSUPPORTED_RE = re.compile(
    r"(?:browser|device)\s+(?:does\s+not|doesn[’']t|cannot|can[’']t|is\s+unable\s+to)\s+"
    r"support\s+(?:webgl|javascript)"
    r"|webgl2?\s+is\s+(?:required|not\s+supported|not\s+available|disabled)"
    r"|(?:requires|needs)\s+(?:a\s+browser\s+with\s+)?webgl",
    re.IGNORECASE,
)
_UNSUPPORTED_SCAN_CHARS = 8_000


def registrable_domain(url: str) -> str | None:
    """`url`'s eTLD+1, lowercased; for a suffix the list does not know (`.example`, a new
    gTLD the bundled copy predates), the host itself less a leading `www.`; None for an IP,
    a dotless host or junk."""
    domain = get_fld(url.strip(), fail_silently=True)
    if isinstance(domain, str):
        return domain.lower()
    try:
        host = (urlsplit(url.strip()).hostname or "").rstrip(".")
    except ValueError:
        return None
    if "." not in host or _is_ip(host):
        return None
    bare = host.removeprefix("www.")
    return bare if "." in bare else host


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return all(label.isdigit() for label in host.split("."))
    return True


def needs_browser(result: FetchResult, *, offset: int, find: str) -> str | None:
    """Why this web_fetch result says the page needs a browser, or None. Thinness is judged
    on the WHOLE page's length, so a `find` counts too: a find that missed on an 83-char
    bot-check page is the same dead end as reading it. Not past the top, where the model has
    already read the page."""
    if result.gated:
        return GATED
    if result.js_shell:
        return JS_SHELL
    if offset == 0 and result.total_chars < THIN_PAGE_CHARS:
        return THIN
    if offset == 0 and _UNSUPPORTED_RE.search(result.text[:_UNSUPPORTED_SCAN_CHARS]):
        return UNSUPPORTED
    return None


def record_fetch(
    seen: dict[str, str], result: FetchResult, url: str, *, offset: int, find: str
) -> None:
    """Note on this turn's memo that the site the fetch ENDED on needs a browser, when the
    fetch says so (the requested URL's, when the result names no final URL)."""
    reason = needs_browser(result, offset=offset, find=find)
    if reason is not None:
        _note(seen, result.url or url, reason)


def record_blocked(seen: dict[str, str], url: str) -> None:
    """Note that `url`'s site turned web_fetch away with a hard block — a bot wall, a challenge
    page, a paywall, or the 24h skip list that remembers one."""
    _note(seen, url, BLOCKED)


def _note(seen: dict[str, str], url: str, reason: str) -> None:
    domain = registrable_domain(url)
    if domain is not None:
        seen[domain] = reason


def record_browse(browsed: dict[str, str], outcome: str, start_url: str | None) -> None:
    """Note that a browse run on `start_url`'s site came back this turn. Not an `error`: a
    browser or model that failed did not spend the site's share — it never got to use it.
    Only the start site: a run that wandered elsewhere does not close that site to jerv."""
    domain = registrable_domain(start_url) if start_url else None
    if domain is not None and outcome != "error":
        browsed[domain] = outcome


def repeat_refusal(start_url: str | None, browsed: dict[str, str]) -> str | None:
    """Why a second browse of the same site this turn is refused, or None. A run that came
    back — answered, stopped with the page's text, or timed out — already spent the site's
    share of the box; jerv answers from what it returned, or tries another source."""
    domain = registrable_domain(start_url) if start_url else None
    if domain is None or domain not in browsed:
        return None
    return (
        f"browse refused: {domain} was already browsed this turn (it came back"
        f" {browsed[domain].replace('_', ' ')}). Answer from what that run returned — its"
        " answer or the page text it handed back — or say what it could not find; another"
        " source (web_search, a different site) may have it."
    )


def refusal(start_url: str | None, seen: dict[str, str]) -> str | None:
    """Why `browse` may not start at `start_url` this turn, or None when it may."""
    if not start_url:
        return (
            "browse needs a start_url: the page web_fetch could not read. web_fetch the site"
            " first; if the result says the page needs a browser (a location or store picker,"
            " a JavaScript app, no real text, or a bot wall), call browse with that URL as"
            " start_url."
        )
    domain = registrable_domain(start_url)
    if domain is not None and domain in seen:
        return None
    # Worded for both cases, since the gate cannot tell them apart: no fetch of the site yet,
    # or a fetch that read the page fine. "web_fetch it first" alone sent jerv back to re-fetch
    # a page it had just read, believing the gate had missed it.
    return (
        f"browse refused: no web_fetch of {domain or start_url} this turn said it needs a"
        f" browser. If you have not fetched it, web_fetch {start_url} first and use what it"
        " returns. If you already did, that page was readable and fetching it again will not"
        " open browse: answer from it, or get the data from another source (a dedicated tool"
        " or API)."
        " browse is only for a site whose web_fetch result said it needs a browser (a location"
        " or store picker, a JavaScript app, an unsupported-browser notice, no real text, or a"
        " bot wall)."
    )
