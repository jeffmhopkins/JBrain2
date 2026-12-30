"""Builds the widget-helpers mock (docs/plans/WIDGET_HELPERS_PLAN.md W2): three layouts each for
the helper's line on a widget card, the helper block on the approval card, and the helper's
place in the Controls sheet. Over the real tokens (tokens.css); `render.js` screenshots each
phone. Every detail is made up."""

from pathlib import Path

HERE = Path(__file__).parent

CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; }
body { background: #05070a; color: var(--text); font: 15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding: 24px; width: 1300px; }
.dir { color: #c9ccd1; font-size: 20px; font-weight: 600; margin: 8px 0 4px 4px; }
.dirsub { color: #8a8e96; font-size: 14px; margin: 0 0 18px 4px; max-width: 1220px; }
.row { display: flex; gap: 24px; align-items: flex-start; margin-bottom: 34px; }
.cap { color: #8a8e96; font-size: 13px; margin: 0 0 8px 4px; width: 390px; min-height: 72px; }
.cap b { color: #c9ccd1; }
.phone { position: relative; width: 390px; height: 844px; background: var(--bg); color: var(--text); border: 1px solid #23262b; border-radius: 28px; overflow: hidden; display: flex; flex-direction: column; }
.top { flex: none; height: 52px; display: flex; align-items: center; gap: 10px; padding: 0 14px; border-bottom: 1px solid var(--border); }
.top .back { color: var(--text-2); font-size: 20px; }
.top .t { font-size: 17px; font-weight: 600; flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.top .tab { color: var(--text-3); font-size: 13px; }
.feed { flex: 1; overflow: hidden; padding: 12px 14px; display: flex; flex-direction: column; gap: 12px; }
.say { font-size: 15px; line-height: 1.45; color: var(--text); }
.omni { margin: 0 12px 14px; border: 1px solid var(--border); border-radius: 16px; background: var(--surface-composer); flex: none; padding: 14px 16px; color: var(--text-3); font-size: 15px; }
/* the widget card, card B */
.wc { border: 1px solid var(--border); border-radius: 16px; overflow: hidden; background: var(--surface); }
.pic { display: block; width: 100%; }
.pic.gray { filter: grayscale(.8) brightness(.7); }
.wrow { display: flex; align-items: center; gap: 8px; padding: 8px 10px; border-top: 1px solid var(--border); font-size: 12.5px; color: var(--text-2); }
.wrow .grow { flex: 1; }
.chip { display: inline-flex; align-items: center; gap: 5px; padding: 4px 10px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); white-space: nowrap; font-size: 12.5px; color: var(--text-2); }
.chip.res { color: var(--violet-text); background: var(--violet-tint); border-color: color-mix(in srgb, var(--violet) 40%, transparent); }
.chip.amber { color: var(--warn-text); background: var(--amber-tint); border-color: color-mix(in srgb, var(--amber) 40%, transparent); }
.chip.ctl { color: var(--text-2); }
.dot { width: 7px; height: 7px; border-radius: 99px; background: var(--violet); display: inline-block; }
.dot.pulse { box-shadow: 0 0 0 3px var(--violet-tint); }
.err { padding: 7px 10px 9px; font-size: 12.5px; color: var(--warn-text); border-top: 1px solid var(--border); }
.strip { display: flex; align-items: center; gap: 8px; white-space: nowrap; overflow: hidden; padding: 7px 10px; font-size: 12.5px; color: var(--text-2); border-bottom: 1px solid var(--border); background: var(--surface-2); }
.strip b { color: var(--violet-text); font-weight: 600; }
.live { padding: 8px 10px 9px; font-size: 13px; color: var(--text-2); border-top: 1px solid var(--border); line-height: 1.4; }
.live .cur { display: inline-block; width: 7px; height: 13px; background: var(--violet); vertical-align: -2px; margin-left: 2px; }
.lane { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-top: 1px solid var(--border); }
.glyph { width: 28px; height: 28px; border-radius: 9px; background: var(--violet-tint); color: var(--violet-text); display: grid; place-items: center; font-size: 14px; flex: none; }
.lmain { flex: 1; min-width: 0; }
.lmain > span { display: block; }
.ll { font-size: 13px; font-weight: 600; }
.ln { font-size: 12.5px; color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.bar { height: 4px; border-radius: 99px; background: var(--surface-2); margin-top: 5px; overflow: hidden; }
.bar i { display: block; height: 100%; background: var(--violet); border-radius: 99px; }
.lc { color: var(--text-3); font-size: 16px; }
/* approval card */
.ask { border: 1px solid color-mix(in srgb, var(--amber) 55%, var(--border)); border-radius: 16px; background: var(--surface); padding: 14px 14px 12px; }
.askh { display: flex; align-items: center; gap: 8px; }
.askh .t { font-size: 16px; font-weight: 600; flex: 1; }
.need { font-size: 12px; color: var(--warn-text); background: var(--amber-tint); border-radius: 999px; padding: 3px 10px; }
.askp { font-size: 14px; margin: 8px 0; line-height: 1.45; }
.mono { font-family: var(--font-mono); font-size: 12.5px; }
.urls { background: var(--surface-2); border: 1px solid var(--border); border-radius: 12px; padding: 9px 11px; font-family: var(--font-mono); font-size: 12px; color: var(--text-2); line-height: 1.6; }
.urls .tried { display: block; font-family: system-ui, sans-serif; color: var(--text-3); font-size: 11.5px; margin-bottom: 3px; }
.hblock { margin-top: 10px; border: 1px solid color-mix(in srgb, var(--violet) 35%, var(--border)); border-radius: 12px; padding: 10px 11px; background: color-mix(in srgb, var(--violet-tint) 50%, var(--surface)); }
.hblock .hh { display: flex; align-items: center; gap: 7px; font-size: 13.5px; font-weight: 600; color: var(--violet-text); }
.hl { font-size: 13px; color: var(--text-2); margin-top: 6px; line-height: 1.45; }
.hl b { color: var(--text); font-weight: 600; }
.can { list-style: none; padding: 0; margin: 8px 0 0; font-size: 13px; color: var(--text-2); }
.can li { display: flex; gap: 8px; padding: 3px 0; }
.can .y { color: var(--ok-text); width: 14px; flex: none; }
.can .n { color: var(--danger-text); width: 14px; flex: none; }
.fine { font-size: 12.5px; color: var(--text-3); margin: 10px 2px 10px; line-height: 1.4; }
.btn { display: flex; align-items: center; justify-content: space-between; border-radius: 14px; padding: 12px 15px; font-size: 15px; font-weight: 600; margin-top: 8px; }
.btn.allow { background: var(--green); color: #10140f; }
.btn.allow small { font-weight: 500; font-size: 13px; color: #24301f; }
.btn.dont { border: 1px solid var(--border); color: var(--danger-text); font-weight: 500; }
.big { font-size: 17px; line-height: 1.45; margin: 6px 0 4px; }
.big b { color: var(--violet-text); font-weight: 600; }
.q { display: inline-block; background: var(--surface-2); border: 1px solid var(--border); border-radius: 8px; padding: 1px 7px; font-size: 13.5px; margin: 2px 0; }
.more { font-size: 13px; color: var(--steel-text); margin-top: 6px; }
/* sheet */
.scrim { position: absolute; inset: 52px 0 0 0; background: rgba(5,6,8,.55); }
.sheet { position: absolute; left: 0; right: 0; bottom: 0; background: var(--surface); border-top: 1px solid var(--border); border-radius: 22px 22px 0 0; padding: 10px 16px 18px; }
.grab { width: 40px; height: 4px; border-radius: 99px; background: var(--border); margin: 0 auto 10px; }
.sht { font-size: 17px; font-weight: 600; margin: 2px 2px 10px; }
.tabs { display: flex; gap: 6px; margin: 0 0 12px; background: var(--surface-2); border-radius: 12px; padding: 3px; }
.tabs span { flex: 1; text-align: center; padding: 7px 0; border-radius: 10px; font-size: 14px; color: var(--text-2); }
.tabs span.on { background: var(--surface); color: var(--text); font-weight: 600; }
.kv { display: flex; align-items: center; gap: 10px; padding: 9px 2px; border-top: 1px solid var(--border); font-size: 14px; }
.kv .k { color: var(--text-2); width: 92px; flex: none; }
.kv .v { flex: 1; }
.kv .v small { display: block; color: var(--text-3); font-size: 12.5px; }
.sw { flex: none; width: 42px; height: 25px; border-radius: 999px; background: var(--green-tint); border: 1px solid color-mix(in srgb, var(--green) 45%, transparent); position: relative; }
.sw::after { content: ""; position: absolute; top: 2px; left: 19px; width: 19px; height: 19px; border-radius: 999px; background: var(--green); }
.brief { background: var(--surface-2); border-radius: 12px; padding: 9px 11px; font-size: 13px; color: var(--text-2); line-height: 1.45; margin-bottom: 4px; }
.btns { display: flex; gap: 10px; margin-top: 12px; }
.b2 { flex: 1; text-align: center; padding: 11px 0; border-radius: 14px; font-size: 14.5px; font-weight: 600; border: 1px solid var(--border); }
.b2.steel { border-color: var(--steel); color: var(--steel-text); background: var(--steel-tint); }
.b2.violet { border-color: color-mix(in srgb, var(--violet) 55%, transparent); color: var(--violet-text); background: var(--violet-tint); }
.b2.ghost { color: var(--danger-text); }
.seg { display: flex; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
.seg span { padding: 7px 12px; font-size: 13.5px; color: var(--text-2); border-left: 1px solid var(--border); }
.seg span:first-child { border-left: 0; }
.seg span.on { background: var(--steel-tint); color: var(--steel-text); font-weight: 600; }
.runs { list-style: none; margin: 4px 0 0; padding: 0; }
.runs li { display: flex; gap: 10px; align-items: baseline; padding: 7px 2px; border-top: 1px solid var(--border); font-size: 13.5px; }
.runs .tm { width: 92px; white-space: nowrap; flex: none; color: var(--text-2); font-variant-numeric: tabular-nums; }
.runs .ok { color: var(--ok-text); }
.runs .bad { color: var(--warn-text); }
.runs .src { color: var(--text-3); font-size: 12.5px; margin-left: auto; }
.hrow { display: flex; align-items: center; gap: 10px; padding: 11px 2px; border-top: 1px solid var(--border); }
.hrow .lmain .ll { font-size: 14.5px; }
.sec { font-size: 11.5px; letter-spacing: .08em; text-transform: uppercase; color: var(--text-3); font-weight: 600; margin: 14px 2px 6px; }
"""


def stock_svg(gray: bool = False) -> str:
    """The card's picture: a made-up quote with its research headlines drawn under it."""
    rows = [
        ("up", "Analysts lift targets after data-center orders"),
        ("mixed", "Chip export rules: a draft, not a decision"),
        ("down", "Supplier warns of tight packaging capacity"),
    ]
    color = {"up": "#8fbc9a", "down": "#cf8a8f", "mixed": "#c9a36a"}
    lines = "".join(
        f'<circle cx="18" cy="{178 + i * 26}" r="4" fill="{color[s]}"/>'
        f'<text x="30" y="{183 + i * 26}" fill="#c9ccd1" font-size="13">{t}</text>'
        for i, (s, t) in enumerate(rows)
    )
    spark = "M14 120 L60 112 L100 116 L140 98 L180 104 L220 88 L260 92 L300 76 L340 70"
    return (
        f'<svg class="pic{" gray" if gray else ""}" viewBox="0 0 360 262" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="360" height="262" fill="#101418"/>'
        '<text x="14" y="28" fill="#9a9da3" font-size="13">NVDA · premarket</text>'
        '<text x="14" y="62" fill="#e6e7e9" font-size="30" font-weight="600">$154.50</text>'
        '<text x="160" y="62" fill="#8fbc9a" font-size="16">+2.31 (1.5%)</text>'
        f'<path d="{spark}" stroke="#7fa7c9" stroke-width="2.2" fill="none"/>'
        '<line x1="14" y1="146" x2="346" y2="146" stroke="#26282c"/>'
        '<text x="14" y="164" fill="#a493c9" font-size="11" letter-spacing="1">RESEARCH · 3 OF 5</text>'
        f"{lines}"
        "</svg>"
    )


def top(title: str = "Morning market check") -> str:
    return (
        f'<div class="top"><span class="back">‹</span><span class="t">{title}</span>'
        '<span class="tab">Research</span></div>'
    )


def phone(pid: str, inner: str, extra: str = "") -> str:
    return (
        f'<div class="phone" id="{pid}">{top()}<div class="feed">{inner}</div>'
        f'<div class="omni">Ask the web, or work a problem…</div>{extra}</div>'
    )


# --- 1. the helper on the card ---------------------------------------------------------------


def chip_a() -> str:
    running = (
        f'<div class="wc">{stock_svg()}<div class="wrow">'
        '<span class="chip res"><span class="dot pulse"></span>Researching · reuters.com</span>'
        '<span class="grow"></span><span class="chip ctl">⚙</span><span class="chip">↻ 9:31 AM</span>'
        "</div></div>"
    )
    failed = (
        f'<div class="wc">{stock_svg(gray=True)}<div class="wrow">'
        '<span class="chip amber">research · stale</span><span class="grow"></span>'
        '<span class="chip">↻ 9:31 AM</span></div>'
        '<div class="err">Research didn’t finish (no pages found). Showing yesterday’s, 7:02 AM.</div></div>'
    )
    return phone("chip-a-row", running + failed)


def chip_b() -> str:
    running = (
        '<div class="wc"><div class="strip"><span class="dot pulse"></span><b>Dave’s helper</b>'
        '<span>· researching, step 4 of 12</span></div>'
        f"{stock_svg()}"
        '<div class="live">Checking whether the export-rule story is a draft or a'
        ' decision<span class="cur"></span></div>'
        '<div class="wrow"><span class="grow"></span><span class="chip ctl">⚙</span>'
        '<span class="chip">↻ 9:31 AM</span></div></div>'
    )
    idle = (
        '<div class="wc"><div class="strip"><span class="dot"></span><b>Dave’s helper</b>'
        "<span>· 7:02 AM · next 7:00 tomorrow</span></div>"
        f"{stock_svg()}</div>"
    )
    return phone("chip-b-strip", running + idle)


def chip_c() -> str:
    running = (
        f'<div class="wc">{stock_svg()}'
        '<div class="lane"><span class="glyph">✦</span><span class="lmain">'
        '<span class="ll">Helper · researching</span>'
        '<span class="ln">Read reuters.com, now searching “chip export rule draft”</span>'
        '<span class="bar"><i style="width:34%"></i></span></span><span class="lc">›</span></div>'
        '<div class="wrow"><span class="grow"></span><span class="chip ctl">⚙</span>'
        '<span class="chip">↻ 9:31 AM</span></div></div>'
    )
    idle = (
        f'<div class="wc">{stock_svg()}'
        '<div class="lane"><span class="glyph">✦</span><span class="lmain">'
        '<span class="ll">Helper · 7:02 AM</span>'
        '<span class="ln">5 headlines from reuters.com, cnbc.com, ft.com · next 7:00</span>'
        '</span><span class="lc">›</span></div></div>'
    )
    return phone("chip-c-lane", running + idle)


# --- 2. the approval card ---------------------------------------------------------------------

ASK_TOP = (
    '<div class="say">I saved the morning card. It reads the quote feed, and a helper adds the'
    " news every weekday morning.</div>"
)


def urls() -> str:
    return (
        '<div class="urls"><span class="tried">Tried: answered 200, JSON, 3 kB</span>'
        "query1.finance.example.com/v8/chart/NVDA</div>"
    )


def ask_a() -> str:
    card = (
        '<div class="ask"><div class="askh"><span class="t">Let this widget run?</span>'
        '<span class="need">Needs you</span></div>'
        '<div class="askp">Dave wants to save <span class="mono">nvda-morning</span>. This exact'
        " address is all it fetches:</div>"
        f"{urls()}"
        '<div class="hblock"><div class="hh">✦ With a helper</div>'
        '<div class="hl"><b>Every weekday at 7:00 AM</b> it searches the web and picks its own'
        " pages (up to 12 steps), starting from “NVDA premarket news”.</div>"
        '<div class="hl">Brings back <b>5 × headline, up/down/mixed</b>, each with its source.</div>'
        '<div class="hl">It can’t see your notes, files, pad or location.</div></div>'
        '<div class="btn allow">Allow<small>address and helper</small></div>'
        '<div class="btn dont">Don’t</div></div>'
    )
    return phone("ask-a-block", ASK_TOP + card)


def ask_b() -> str:
    card = (
        '<div class="ask"><div class="askh"><span class="t">Let this widget run?</span>'
        '<span class="need">Needs you</span></div>'
        f'<div class="askp">Fetches:</div>{urls()}'
        '<div class="askp" style="margin-top:12px">Its helper, every weekday at 7:00 AM:</div>'
        '<ul class="can">'
        "<li><span class=\"y\">✓</span>Searches the web and reads pages it picks (12 steps)</li>"
        "<li><span class=\"y\">✓</span>Returns 5 headlines, each up, down or mixed</li>"
        "<li><span class=\"n\">✕</span>Your notes, files, pad, location</li>"
        "<li><span class=\"n\">✕</span>Changing the widget, or anything else</li></ul>"
        '<div class="more">See the brief ›</div>'
        '<div class="btn allow">Allow<small>4 runs a day at most</small></div>'
        '<div class="btn dont">Don’t</div></div>'
    )
    return phone("ask-b-list", ASK_TOP + card)


def ask_c() -> str:
    card = (
        '<div class="ask"><div class="askh"><span class="t">Add a research helper?</span>'
        '<span class="need">Needs you</span></div>'
        '<div class="big">Every weekday at <b>7:00 AM</b>, a helper searches the web about'
        ' <span class="q">NVDA premarket news</span> and brings back <b>5 headlines</b>, each'
        " marked up, down or mixed.</div>"
        '<div class="fine">It picks its own pages, up to 12 steps a run. It never sees your notes,'
        " files or location. The card’s price comes from one address:</div>"
        f"{urls()}"
        '<div class="btn allow">Allow</div><div class="btn dont">Don’t</div></div>'
    )
    return phone("ask-c-sentence", ASK_TOP + card)


# --- 3. the helper in the Controls sheet ------------------------------------------------------


def sheet(pid: str, body: str) -> str:
    card = f'<div class="wc">{stock_svg()}</div>'
    return phone(pid, card, f'<div class="scrim"></div><div class="sheet"><div class="grab"></div>{body}</div>')


def sheet_a() -> str:
    body = (
        '<div class="sht">NVDA morning</div>'
        '<div class="tabs"><span>Controls</span><span class="on">✦ Helper</span></div>'
        '<div class="brief">Per story: a headline under 100 characters, and whether it reads up,'
        " down or mixed. Starts from “NVDA premarket news”.</div>"
        '<div class="kv"><span class="k">Runs</span><span class="v">Weekdays 7:00 AM</span><span class="sw"></span></div>'
        '<div class="kv"><span class="k">Last</span><span class="v">Today 7:02 AM<small>5 headlines ·'
        " reuters.com, cnbc.com, ft.com</small></span></div>"
        '<div class="kv"><span class="k">Next</span><span class="v">Tomorrow 7:00 AM</span></div>'
        '<div class="btns"><span class="b2 steel">Update now</span><span class="b2 violet">Watch it work</span></div>'
        '<div class="btns"><span class="b2 ghost">Remove helper</span></div>'
    )
    return sheet("sheet-a-tabs", body)


def sheet_b() -> str:
    body = (
        '<div class="sht">NVDA morning</div>'
        '<div class="kv"><span class="k">Ticker</span><span class="v"><span class="seg"><span class="on">NVDA</span><span>AMD</span><span>TSM</span></span></span></div>'
        '<div class="sec">Helper · weekdays 7:00 AM</div>'
        '<ul class="runs">'
        '<li><span class="tm">Today 7:02</span><span class="ok">5 headlines</span><span class="src">reuters.com +2</span></li>'
        '<li><span class="tm">Mon 7:01</span><span class="ok">5 headlines</span><span class="src">cnbc.com +3</span></li>'
        '<li><span class="tm">Fri 7:03</span><span class="bad">no pages found</span><span class="src">kept Thu’s</span></li>'
        "</ul>"
        '<div class="btns"><span class="b2 steel">↻ Refresh</span><span class="b2 violet">Research now</span></div>'
        '<div class="btns"><span class="b2">Pause helper</span><span class="b2">Ask Dave</span></div>'
    )
    return sheet("sheet-b-section", body)


def sheet_c() -> str:
    body = (
        '<div class="sht">NVDA morning</div>'
        '<div class="kv"><span class="k">Ticker</span><span class="v"><span class="seg"><span class="on">NVDA</span><span>AMD</span><span>TSM</span></span></span></div>'
        '<div class="hrow"><span class="glyph">✦</span><span class="lmain"><span class="ll">Helper</span>'
        '<span class="ln">Weekdays 7:00 · last 7:02 AM, 5 headlines</span></span><span class="lc">›</span></div>'
        '<div class="hrow"><span class="glyph" style="background:var(--steel-tint);color:var(--steel-text)">⏱</span>'
        '<span class="lmain"><span class="ll">Watch</span><span class="ln">Not watching</span></span><span class="lc">›</span></div>'
        '<div class="btns"><span class="b2 steel">↻ Refresh</span><span class="b2 violet">Ask Dave</span></div>'
    )
    return sheet("sheet-c-row", body)


GROUPS = [
    (
        "1 · The helper on the card",
        "Card B as built (picture, time chip, ⚙ Controls). How the helper shows while it researches"
        " and after. Left phone of each: running, then failed or idle below it. Model text only ever"
        " shows as live deltas (rule 14); a status line is box words.",
        [
            ("chip-a-row", "<b>A · a chip in the bottom row.</b> One violet chip beside the time chip: <i>Researching · reuters.com</i>, then <i>research 7:02 AM</i>, amber when stale. Tap: Update now / Watch it work.", chip_a),
            ("chip-b-strip", "<b>B · a strip above the picture, with live text.</b> The helper's own words stream under the picture while it runs (real deltas); idle, the strip says when it last and next runs.", chip_b),
            ("chip-c-lane", "<b>C · a helper lane.</b> The same lane a chat helper gets (glyph, newest step, step bar); tap opens its session. Idle, it names the sources it used.", chip_c),
        ],
    ),
    (
        "2 · Asking to add a helper",
        "The approval card when Dave saves a widget with a helper (from any turn but your own clean one). The address shows what it answered on the save's try.",
        [
            ("ask-a-block", "<b>A · today's card plus a helper block.</b> The addresses first, then a violet block: when, what it searches, what it returns, what it can't see.", ask_a),
            ("ask-b-list", "<b>B · can and can't.</b> A ✓/✕ list of what the helper does and never touches; the brief behind a link.", ask_b),
            ("ask-c-sentence", "<b>C · one plain sentence.</b> Leads with the helper in words; the address is the fine print.", ask_c),
        ],
    ),
    (
        "3 · The helper in the Controls sheet",
        "The ⚙ sheet (Controls C as built) gains the helper's settings: its brief, schedule, last and next run, Update now, Pause and Remove.",
        [
            ("sheet-a-tabs", "<b>A · a Helper tab.</b> Controls and Helper as two tabs; the Helper tab holds the brief, the schedule switch, last and next run.", sheet_a),
            ("sheet-b-section", "<b>B · a section with recent runs.</b> Under the controls, the last three runs with what they found or why they failed.", sheet_b),
            ("sheet-c-row", "<b>C · a row that opens its own sheet.</b> One line for the helper (and one for a watch), each opening its details.", sheet_c),
        ],
    ),
]


def main() -> None:
    tokens = (HERE / "tokens.css").read_text()
    parts = []
    for title, sub, phones in GROUPS:
        parts.append(f'<div class="dir">{title}</div><div class="dirsub">{sub}</div><div class="row">')
        for pid, cap, fn in phones:
            html = fn()
            assert f'id="{pid}"' in html
            parts.append(f'<div><div class="cap">{cap}</div>{html}</div>')
        parts.append("</div>")
    page = (
        "<!doctype html><html><head><meta charset='utf-8'><title>Widget helpers mock</title>"
        f"<style>{tokens}{CSS}</style></head><body>{''.join(parts)}</body></html>"
    )
    (HERE / "mock.html").write_text(page)


if __name__ == "__main__":
    main()
