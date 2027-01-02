"""Builds the Coder Preview tab mock directions as static HTML pages (two phones each)."""

import pathlib

OUT = pathlib.Path(__file__).parent
HEAD = (
    '<!doctype html><html data-theme="dark"><head><meta charset="utf-8"><title>{t}</title>'
    '<link rel="stylesheet" href="../coder-session/shared.css">'
    '<link rel="stylesheet" href="../coder-session/coder.css">'
    '<link rel="stylesheet" href="preview.css"></head><body>'
)
EYE = '<svg class="i" viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>'
CHAT = '<svg class="i" viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>'
TERM = '<svg class="i" viewBox="0 0 24 24"><path d="M4 17l6-6-6-6"/><path d="M12 19h8"/></svg>'
MON = '<svg class="i" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/></svg>'
RELOAD = '<svg class="i" viewBox="0 0 24 24"><path d="M20 12a8 8 0 1 1-2.3-5.7M20 4v5h-5"/></svg>'
EXPAND = '<svg class="i" viewBox="0 0 24 24"><path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/></svg>'


def header() -> str:
    return (
        '<div class="hdr"><button class="ib"><svg class="i" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg></button>'
        '<span class="ttl2"><span class="dot run"></span><span>acme/widgets</span><span class="br">· main</span></span>'
        '<span class="mchip m-code"><b>Code</b> ▾</span><button class="ib">⋯</button></div>'
        f'<div class="tabs"><button>{CHAT}Chat</button><button>{TERM}Terminal</button>'
        f'<button>{MON}Desktop</button><button class="on">{EYE}Preview</button></div>'
    )


def page(scale: str = "") -> str:
    """The sandbox's dev server page: a small widgets dashboard."""
    return (
        f'<div class="site {scale}"><div class="snav"><b>Widgets</b><span>Dashboard</span><span>Orders</span></div>'
        '<div class="shero"><h3>Good evening</h3><p>3 batches fetched · 1 retried</p></div>'
        '<div class="sgrid"><div class="scard"><i>Fetched</i><b>1,284</b></div>'
        '<div class="scard"><i>Timeouts</i><b class="warn">2</b></div>'
        '<div class="scard"><i>Retries</i><b>5</b></div><div class="scard"><i>Backoff</i><b>8 s cap</b></div></div>'
        '<div class="sbtn2">Fetch again</div></div>'
    )


def banner() -> str:
    return '<div class="untrusted">⚠ Untrusted page from the sandbox</div>'


def pbar(extra: str = "") -> str:
    return (
        '<div class="pbar"><span class="port">Vite · <b>5173</b> ▾</span>'
        f'<span class="grow"></span>{extra}<button class="pib">{RELOAD}</button>'
        f'<button class="pib">{EXPAND}</button><button class="offb">Turn off</button></div>'
    )


def off_card(compact: bool) -> str:
    return (
        f'<div class="offcard{" compact" if compact else ""}"><div class="oc-ic">{EYE}</div>'
        '<b>Preview is off</b><p>Shows the page the sandbox’s dev server is serving, here in this frame only.</p>'
        '<div class="ports"><span class="found"><span class="dot live"></span>Vite on <b>5173</b></span>'
        '<span class="found dim2">Nothing on 5174–5199</span></div>'
        '<button class="btn pri">Turn on preview</button>'
        '<p class="fine">Its scripts run in your browser, walled off from JBrain. It turns off when the session stops.</p></div>'
    )


def chat(short: bool) -> str:
    more = (
        ""
        if short
        else '<div class="umsg">Start the dev server so I can see the dashboard.</div>'
    )
    return (
        f'<div class="chat">{more}<div class="ai"><div class="astrip"><span class="chip think">✦ Thought 12s</span>'
        '<span class="chip work on">⚙ Worked <span class="n">· 3 steps</span></span></div>'
        '<div>The dev server is up on <code>5173</code> <span class="host">sandbox</span>. The Timeouts card now reads from the new backoff counter.</div></div>'
        '<div class="ai"><div class="astrip"><span class="chip think">✦ Thinking<span class="cur">▍</span></span></div></div></div>'
        '<div class="comp"><div class="in">Tell the coder…</div></div>'
    )


def phone(cap: str, body: str) -> str:
    return f'<div><p class="cap">{cap}</p><div class="phone">{header()}{body}</div></div>'


def direction(fname: str, title: str, sub: str, phones: list[str]) -> None:
    html = HEAD.format(t=title) + f'<p class="dir">{title}</p><p class="dirsub">{sub}</p>'
    html += '<div class="row4">' + "".join(phones) + "</div></body></html>"
    (OUT / fname).write_text(html)


direction(
    "a-split.html",
    "A · Split, like Desktop",
    "Preview uses the same split as the Desktop tab: the page on top, the chat and its reasoning live below. "
    "The bar over the page picks the port (only ports something is listening on), reloads, goes full height, and turns it off.",
    [
        phone("Off: what’s listening, and one button", f'<div class="top half">{off_card(True)}</div><div class="bottom">{chat(True)}</div>'),
        phone("On: page on top, chat below", f'<div class="top half">{pbar()}{banner()}<div class="frame">{page()}</div></div><div class="bottom">{chat(True)}</div>'),
        phone("Full height (the expand button)", f'<div class="top full">{pbar()}{banner()}<div class="frame">{page()}</div></div><div class="peek"><span class="chip think">✦ Thinking</span><span>Tap for the chat</span></div>'),
    ],
)
direction(
    "b-full.html",
    "B · Whole tab, chat in a strip",
    "Preview fills the tab so the page gets the room. A strip at the bottom shows what the coder is doing right now; "
    "tapping it raises the chat as a sheet over the page.",
    [
        phone("Off", f'<div class="top full">{off_card(False)}</div>'),
        phone("On: page fills the tab", f'<div class="top full">{pbar()}{banner()}<div class="frame">{page()}</div></div><div class="peek"><span class="chip think">✦ Thinking</span><span>Updating the Timeouts card…</span></div>'),
        phone("Strip tapped: chat sheet over the page", f'<div class="top full dimmed">{pbar()}{banner()}<div class="frame">{page()}</div></div><div class="csheet"><div class="grab"></div>{chat(False)}</div>'),
    ],
)
direction(
    "c-sizes.html",
    "C · Split, with page sizes",
    "A’s split, plus a Phone / Tablet / Wide switch that renders the page at that width and scales it to fit, "
    "for checking a layout at sizes the phone itself isn’t.",
    [
        phone("Phone width", f'<div class="top half">{pbar(_s := "")}{banner()}<div class="sizes"><button class="on">Phone</button><button>Tablet</button><button>Wide</button></div><div class="frame">{page()}</div></div><div class="bottom">{chat(True)}</div>'),
        phone("Wide (1280 px, scaled to fit)", f'<div class="top half">{pbar()}{banner()}<div class="sizes"><button>Phone</button><button>Tablet</button><button class="on">Wide</button></div><div class="frame wide">{page("wide")}</div></div><div class="bottom">{chat(True)}</div>'),
    ],
)
