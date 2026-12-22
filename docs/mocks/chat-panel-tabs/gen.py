"""Builds the tabbed chat-panel mock (Artifacts · Settings · Sub agents) over the real tokens (tokens.css)."""

from pathlib import Path

HERE = Path(__file__).parent

CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; }
body { background: #05070a; color: var(--text); font: 15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding: 24px; width: 1780px; }
.dir { color: #c9ccd1; font-size: 20px; font-weight: 600; margin: 0 0 4px 4px; }
.dirsub { color: #8a8e96; font-size: 14px; margin: 0 0 18px 4px; max-width: 1700px; }
.row { display: flex; gap: 26px; align-items: flex-start; margin-bottom: 30px; }
.cap { color: #8a8e96; font-size: 13px; margin: 0 0 8px 4px; width: 400px; min-height: 36px; }
.phone { position: relative; width: 400px; height: 820px; background: var(--bg); border: 1px solid #23262b; border-radius: 28px; overflow: hidden; display: flex; flex-direction: column; }
.bar { display: flex; align-items: center; gap: 10px; padding: 16px 14px 10px; }
.back { font-size: 26px; color: var(--text-2); line-height: 1; width: 22px; }
.ttl { font-size: 18px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sub { color: var(--text-3); font-size: 13px; white-space: nowrap; }
.tabs { display: flex; margin: 0 12px 12px; border: 1px solid var(--border); border-radius: 14px; overflow: hidden; flex: none; }
.tab { flex: 1; height: 42px; display: flex; align-items: center; justify-content: center; gap: 6px; font-size: 14px; color: var(--text-2); font-weight: 500; }
.tab + .tab { border-left: 1px solid var(--border); }
.tab.on { color: var(--text); font-weight: 600; background: var(--steel-tint); }
.tab .n { font-size: 11px; color: var(--text-3); font-weight: 500; }
.tab.on .n { color: var(--steel); }
.body { padding: 0 12px 12px; flex: 1; overflow: hidden; }
.search { display: flex; gap: 6px; align-items: center; margin: 0 0 10px; }
.field { flex: 1; height: 34px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border); color: var(--text-3); display: flex; align-items: center; padding: 0 10px; font-size: 13px; }
.chip { height: 30px; padding: 0 10px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface); color: var(--text-2); display: inline-flex; align-items: center; gap: 5px; font-size: 12px; white-space: nowrap; }
.grid { display: flex; flex-wrap: wrap; gap: 6px; --h: 118px; }
.grid .end { flex-grow: 10; }
.tile { position: relative; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; background: var(--surface-2); }
.pic { width: 100%; display: block; }
.card { aspect-ratio: 1/1; display: flex; flex-direction: column; gap: 6px; padding: 10px; }
.gl { width: 32px; height: 32px; border-radius: 9px; display: grid; place-items: center; font-size: 15px; }
.gl.audio { background: var(--violet-tint); color: var(--violet); }
.gl.doc { background: var(--green-tint); color: var(--green); }
.ct { flex: 1; font-size: 12px; line-height: 1.35; overflow: hidden; }
.ck { font-size: 10px; letter-spacing: .06em; text-transform: uppercase; color: var(--text-3); }
.star { position: absolute; right: 5px; top: 5px; width: 22px; height: 22px; border-radius: 999px; display: grid; place-items: center; font-size: 13px; background: var(--amber); color: #0e0f11; }
.name { position: absolute; left: 0; right: 0; bottom: 0; padding: 14px 8px 6px; background: linear-gradient(transparent, color-mix(in srgb, var(--bg) 86%, transparent)); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; font-weight: 600; }
.sec { font-size: 11px; letter-spacing: .07em; text-transform: uppercase; color: var(--text-3); margin: 16px 4px 6px; }
.sec:first-child { margin-top: 2px; }
.grp { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
.it { display: flex; align-items: center; gap: 10px; padding: 11px 14px; min-height: 50px; }
.it + .it { border-top: 1px solid var(--border); }
.meta { flex: 1; min-width: 0; font-size: 14px; }
.meta b { font-weight: 600; }
.meta small { display: block; color: var(--text-3); font-size: 12px; margin-top: 2px; line-height: 1.35; }
.val { color: var(--text-2); font-size: 13px; white-space: nowrap; }
.chev { color: var(--text-3); font-size: 16px; }
.sw { width: 40px; height: 24px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); position: relative; flex: none; }
.sw::after { content: ""; position: absolute; left: 3px; top: 3px; width: 16px; height: 16px; border-radius: 999px; background: var(--text-3); }
.sw.on { background: var(--green); border-color: var(--green); }
.sw.on::after { left: auto; right: 3px; background: #0e0f11; }
.opts { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 14px 12px; }
.opt { height: 30px; padding: 0 11px; border-radius: 999px; border: 1px solid var(--border); color: var(--text-2); font-size: 12.5px; display: inline-flex; align-items: center; }
.opt.on { background: var(--steel-tint); color: var(--steel); border-color: color-mix(in srgb, var(--steel) 45%, transparent); font-weight: 600; }
.opt.warn.on { background: var(--rose-tint); color: var(--rose); border-color: color-mix(in srgb, var(--rose) 45%, transparent); }
.flag { font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; }
.flag.ok { background: var(--green-tint); color: var(--green); }
.flag.amb { background: var(--amber-tint); color: var(--amber); }
.flag.mute { background: var(--surface-2); color: var(--text-2); }
.mini { height: 30px; padding: 0 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--surface-2); color: var(--text); font-size: 12.5px; display: inline-flex; align-items: center; }
.scope { font-size: 12px; padding: 2px 9px; border-radius: 999px; background: var(--steel-tint); color: var(--steel); }
.hero { display: flex; gap: 12px; align-items: center; padding: 14px; }
.av { width: 40px; height: 40px; border-radius: 12px; background: var(--steel-tint); color: var(--steel); display: grid; place-items: center; font-weight: 700; flex: none; }
.ht { font-size: 16px; font-weight: 600; }
.hs { font-size: 12px; color: var(--text-3); margin-top: 2px; }
.note { font-size: 12px; color: var(--text-3); margin: 8px 6px 0; line-height: 1.4; }
.dz { display: flex; gap: 8px; margin-top: 14px; }
.dbtn { flex: 1; height: 42px; border-radius: 12px; display: grid; place-items: center; font-size: 14px; border: 1px solid var(--border); background: var(--surface); color: var(--text-2); }
.dbtn.del { color: var(--rose); border-color: color-mix(in srgb, var(--rose) 35%, transparent); }
.when { color: var(--amber); }
.dot { width: 8px; height: 8px; border-radius: 99px; flex: none; }
.crewav { width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center; font-size: 14px; flex: none; }
.bar2 { height: 4px; border-radius: 4px; background: var(--surface-2); margin-top: 6px; overflow: hidden; }
.bar2 i { display: block; height: 100%; background: var(--steel); }
/* composer strip */
.wide { width: 560px; height: 470px; }
.chat { flex: 1; min-height: 0; overflow: hidden; padding: 18px 16px; display: flex; flex-direction: column; gap: 12px; justify-content: flex-end; }
.msg { align-self: flex-end; max-width: 80%; background: var(--surface-2); border-radius: 16px 16px 4px 16px; padding: 9px 13px; font-size: 14px; }
.reply { font-size: 14px; color: var(--text); line-height: 1.5; }
.omni { margin: 0 12px 16px; border: 1px solid var(--border); border-radius: 16px; background: var(--surface-composer); overflow: hidden; }
.omni .segs { display: flex; border-bottom: 1px solid var(--border); }
.omni .seg { flex: 1; height: 44px; display: flex; align-items: center; justify-content: center; gap: 6px; color: var(--text-2); font-size: 14px; }
.omni .seg + .seg { border-left: 1px solid var(--border); }
.omni .seg.on { background: var(--amber-tint); color: var(--text); font-weight: 600; }
.omni .ph { color: var(--text-3); font-size: 15px; padding: 14px 16px 22px; }
.foot { display: flex; align-items: center; gap: 10px; padding: 0 14px 14px; }
.meter { flex: 1; height: 4px; border-radius: 4px; background: var(--surface-2); }
.mtxt { font-size: 12px; color: var(--text-3); white-space: nowrap; }
.pp { height: 30px; padding: 0 11px; border-radius: 999px; display: inline-flex; align-items: center; gap: 5px; font-size: 12px; background: var(--surface-2); color: var(--text-2); }
.pp.amb { background: var(--amber-tint); color: var(--amber); }
.pp.gone { outline: 2px dashed var(--rose); outline-offset: 2px; }
.ic { font-size: 18px; color: var(--text-2); }
.tagx { position: absolute; top: 14px; right: 14px; font-size: 11px; padding: 3px 9px; border-radius: 999px; background: var(--rose-tint); color: var(--rose); }
.tagok { background: var(--green-tint); color: var(--green); }
.new { font-size: 10px; letter-spacing: .05em; text-transform: uppercase; color: var(--violet); margin-left: 6px; font-weight: 600; }
.ask { border: 1px solid color-mix(in srgb, var(--amber) 40%, var(--border)); background: var(--surface); border-radius: 16px; overflow: hidden; }
.askh { display: flex; align-items: center; gap: 8px; padding: 12px 14px 4px; }
.askk { width: 26px; height: 26px; border-radius: 8px; background: var(--amber-tint); color: var(--amber); display: grid; place-items: center; font-size: 13px; }
.askt { flex: 1; font-weight: 600; font-size: 14.5px; }
.askb { padding: 4px 14px 0; font-size: 14px; }
.askb q { color: var(--text); font-weight: 600; quotes: "“" "”"; }
.askn { font-size: 12px; color: var(--text-3); padding: 4px 14px 12px; line-height: 1.4; }
.acts { display: flex; flex-direction: column; gap: 6px; padding: 0 12px 12px; }
.act { min-height: 44px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-2); color: var(--text); font-size: 14px; display: flex; align-items: center; justify-content: space-between; padding: 0 14px; }
.act small { color: var(--text-3); font-size: 12px; }
.act.yes { background: var(--green); border-color: var(--green); color: #0e0f11; font-weight: 600; }
.act.yes small { color: rgba(14,15,17,.7); }
.act.no { color: var(--rose); background: transparent; }
.rcpt { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface); font-size: 13px; color: var(--text-2); }
.rcpt b { color: var(--text); font-weight: 600; }
.rcpt .grow { flex: 1; }
.found { border: 1px solid var(--border); border-radius: 14px; background: var(--surface); overflow: hidden; }
.foundh { font-size: 11px; letter-spacing: .07em; text-transform: uppercase; color: var(--text-3); padding: 10px 12px 4px; }
.fr { padding: 8px 12px; border-top: 1px solid var(--border); font-size: 13px; }
.fr b { font-weight: 600; }
.fr small { display: block; color: var(--text-3); font-size: 12px; }
.tall { height: 820px; }
.chat.top { justify-content: flex-start; }
"""

PICS = [
    ("linear-gradient(135deg,#d96f3b,#6b2c1d 60%,#1b1d2a)", 1.0),
    ("linear-gradient(160deg,#284a73,#89b4d9 55%,#e9d9b0)", 1.5),
    ("linear-gradient(200deg,#2f5d3a,#9cc28a 60%,#e8edd0)", 0.75),
    ("linear-gradient(140deg,#e0a64a,#a1402a 55%,#24151a)", 1.0),
    ("linear-gradient(170deg,#4b3b73,#c79ad9 60%,#f3e3f0)", 1.5),
]
NAMES = {0: ("Storm map", True), 2: ("Supply poster", True), 4: ("Logo B", False)}


def tile(i: int) -> str:
    bg, r = PICS[i]
    name, final = NAMES.get(i, ("", False))
    return (
        f'<div class="tile" style="flex-grow:{r};flex-basis:calc({r} * var(--h) + 2px)">'
        f'<div class="pic" style="aspect-ratio:{r};background:{bg}"></div>'
        + ('<span class="star">★</span>' if final else "")
        + (f'<span class="name">{name}</span>' if name else "")
        + "</div>"
    )


def card(kind: str, glyph: str, text: str) -> str:
    return (
        '<div class="tile" style="flex-grow:1;flex-basis:calc(var(--h) + 2px)"><div class="card">'
        f'<span class="gl {kind}">{glyph}</span><span class="ct">{text}</span>'
        f'<span class="ck">{"audio" if kind == "audio" else "doc"}</span></div></div>'
    )


def head(active: str) -> str:
    tabs = [("Artifacts", "8"), ("Settings", ""), ("Sub agents", "2")]
    t = "".join(
        f'<span class="tab{" on" if n == active else ""}">{n}'
        + (f'<span class="n">{c}</span>' if c else "")
        + "</span>"
        for n, c in tabs
    )
    return (
        '<div class="bar"><span class="back">‹</span><span class="ttl">Hurricane prep plan</span>'
        f'<span class="sub">· jerv</span></div><div class="tabs">{t}</div>'
    )


def sw(on: bool) -> str:
    return f'<span class="sw{" on" if on else ""}"></span>'


def artifacts_tab() -> str:
    grid = (
        tile(0) + tile(1) + card("audio", "♪", "Calm piano under rain, 90 bpm") + tile(2)
        + card("doc", "¶", "Go-bag checklist, draft 3") + tile(3) + tile(4)
        + card("doc", "¶", "Evacuation routes report")
    )
    return head("Artifacts") + (
        '<div class="body"><div class="search"><div class="field">⌕ Search</div>'
        '<span class="chip">★ Finals</span><span class="chip">◆ Sources</span></div>'
        f'<div class="grid">{grid}<span class="end"></span></div></div>'
    )


def chat_tab_top() -> str:
    return head("Settings") + (
        '<div class="body">'
        '<div class="grp"><div class="hero"><span class="av">J</span><div class="meta">'
        '<div class="ht">Hurricane prep plan</div><div class="hs">Jerv · started Dec 19 · 142 messages</div>'
        '</div><span class="chev">✎</span></div>'
        '<div class="it"><div class="meta"><b>Can read</b></div><span class="scope">all domains</span><span class="chev">›</span></div>'
        '<div class="it"><div class="meta"><b>Public link</b><small>Off. Turning it on stops this chat searching past chats.</small></div>'
        '<span class="mini">Create</span></div></div>'
        '<div class="sec">Search</div><div class="grp">'
        '<div class="it"><div class="meta"><b>Future chats can search this one</b>'
        f'<small>Only when you ask, and only after you allow it.</small></div>{sw(True)}</div>'
        '<div class="it" style="padding-bottom:8px"><div class="meta"><b>Jerv searching your past chats</b>'
        '<small>Right now: allowed for the rest of this conversation.</small></div>'
        '<span class="flag ok">Allowed</span></div>'
        '<div class="opts"><span class="opt">Ask each time</span><span class="opt on">Allowed in this chat</span>'
        '<span class="opt">Never<span class="new">new</span></span></div>'
        '</div>'
        '<p class="note">This is where the composer’s magnifier went. When jerv wants to search,'
        ' it asks inline in the chat.</p>'
        '<div class="sec">Keep this chat <span class="new">new</span></div><div class="grp">'
        '<div class="it" style="padding-bottom:8px"><div class="meta"><b>Delete after</b>'
        '<small>Counted from the last message. Set the default for new chats in Settings.</small></div></div>'
        '<div class="opts"><span class="opt">Forever</span><span class="opt">1 year</span>'
        '<span class="opt on">90 days</span><span class="opt">30 days</span><span class="opt">7 days</span></div>'
        '</div></div>'
    )


def chat_tab_bottom() -> str:
    return head("Settings") + (
        '<div class="body">'
        '<div class="sec">Keep this chat <span class="new">new</span></div><div class="grp">'
        '<div class="it" style="padding-bottom:8px"><div class="meta"><b>Delete after</b>'
        '<small>Counted from the last message. Set the default for new chats in Settings.</small></div></div>'
        '<div class="opts"><span class="opt">Forever</span><span class="opt">1 year</span>'
        '<span class="opt on">90 days</span><span class="opt">30 days</span><span class="opt">7 days</span></div>'
        '<div class="it" style="padding-bottom:8px"><div class="meta"><b>When it runs out</b></div></div>'
        '<div class="opts"><span class="opt on">Archive it</span><span class="opt warn">Delete it</span></div>'
        '<div class="it"><div class="meta"><b>Keep ★ Finals</b><small>If the chat is deleted, its finals are kept.</small></div>'
        f'{sw(True)}</div>'
        '<div class="it"><div class="meta"><b>Next check</b></div><span class="val when">Archives Mar 21</span></div>'
        '</div>'
        '<div class="sec">Memory</div><div class="grp">'
        '<div class="it"><div class="meta"><b>Context</b><small>212K of 1M · compacted once</small></div>'
        '<span class="mini">Open</span></div>'
        '</div>'
        '<div class="dz"><span class="dbtn">Archive now</span><span class="dbtn del">Delete chat</span></div>'
        '</div>'
    )


def crew_row(glyph: str, tint: str, color: str, name: str, sub: str, flag: str, prog: int | None) -> str:
    bar = f'<div class="bar2"><i style="width:{prog}%"></i></div>' if prog is not None else ""
    return (
        f'<div class="it"><span class="crewav" style="background:{tint};color:{color}">{glyph}</span>'
        f'<div class="meta"><b>{name}</b><small>{sub}</small>{bar}</div>{flag}<span class="chev">›</span></div>'
    )


def crew_tab() -> str:
    return head("Sub agents") + (
        '<div class="body"><div class="sec">Working</div><div class="grp">'
        + crew_row("▣", "var(--steel-tint)", "var(--steel)", "Builder · supply poster page",
                   "Step 3 of 5 · rendering the print layout", '<span class="flag amb">Working</span>', 60)
        + '</div><div class="sec">Done</div><div class="grp">'
        + crew_row("⌕", "var(--violet-tint)", "var(--violet)", "Researcher · evacuation routes",
                   "Finished Dec 20 · made 1 report", '<span class="flag ok">Done</span>', None)
        + '</div><p class="note">Every sub agent this chat sent off, with where it is.'
        ' A tap opens its own chat. Their work still lands on the Artifacts tab.</p></div>'
    )


def composer(pill: str, tag: str) -> str:
    return (
        f'{tag}<div class="chat"><div class="msg">What should go in a go-bag for a cat?</div>'
        '<div class="reply">Food and water for three days, the carrier, a copy of her vet records…</div></div>'
        '<div class="omni"><div class="segs"><span class="seg">＋ Entry</span><span class="seg on">⌕ Research</span>'
        '<span class="seg">▣ Brain</span></div><div class="ph">Ask the web, or work a problem…</div>'
        f'<div class="foot"><span class="meter"></span><span class="mtxt">212K/1M · 21%</span>{pill}'
        '<span class="ic">📎</span><span class="ic">➤</span></div></div>'
    )


def omni() -> str:
    return (
        '<div class="omni"><div class="segs"><span class="seg">＋ Entry</span><span class="seg on">⌕ Research</span>'
        '<span class="seg">▣ Brain</span></div><div class="ph">Ask the web, or work a problem…</div>'
        '<div class="foot"><span class="meter"></span><span class="mtxt">212K/1M · 21%</span>'
        '<span class="ic">📎</span><span class="ic">➤</span></div></div>'
    )


Q = '<div class="msg">Where did I put the cat’s vet records last time?</div>'


def asking() -> str:
    return (
        f'<div class="chat">{Q}'
        '<div class="reply">That came up in an older chat. I’d need to look through your past chats to find it.</div>'
        '<div class="ask"><div class="askh"><span class="askk">⌕</span><span class="askt">Search your past chats?</span>'
        '<span class="flag amb">Needs your OK</span></div>'
        '<div class="askb">Looking for <q>cat vet records</q></div>'
        '<div class="askn">Barred chats are never searched. Jerv can keep using what it finds in this chat.</div>'
        '<div class="acts"><span class="act yes">Allow<small>this reply only</small></span>'
        '<span class="act">Allow for the rest of this chat<small>until you stop it</small></span>'
        '<span class="act no">Don’t allow</span></div></div>'
        f'</div>{omni()}'
    )


def allowed() -> str:
    return (
        f'<div class="chat">{Q}'
        '<div class="rcpt"><span class="askk" style="width:22px;height:22px;font-size:11px">⌕</span>'
        '<span class="grow"><b>Allowed</b> for the rest of this chat</span><span class="mini">Stop</span></div>'
        '<div class="found"><div class="foundh">Found in 2 past chats</div>'
        '<div class="fr"><b>Hurricane go-bag</b><small>Oct 3 · “scanned the vet records into Documents/Pets”</small></div>'
        '<div class="fr"><b>New vet in Raleigh</b><small>Aug 18 · “they emailed the records PDF”</small></div></div>'
        '<div class="reply">They’re in Documents/Pets. You scanned them on Oct 3, and the new vet also emailed you a PDF.</div>'
        f'</div>{omni()}'
    )


def declined() -> str:
    return (
        f'<div class="chat">{Q}'
        '<div class="rcpt"><span class="askk" style="width:22px;height:22px;font-size:11px;background:var(--surface-2);color:var(--text-3)">⌕</span>'
        '<span class="grow"><b>Not allowed</b> · searched nothing</span><span class="mini">Ask again</span></div>'
        '<div class="reply">No problem. Without your past chats I can’t say where they ended up. Your vet’s office can resend them, usually the same day.</div>'
        f'</div>{omni()}'
    )


def page() -> str:
    row1 = [
        ("1 · Artifacts tab. The shelf as it is today, under a tab row. The chat's title moves into the bar.", artifacts_tab()),
        ("2 · Settings tab, top. Who, what it can read, sharing, and both search settings in one place.", chat_tab_top()),
        ("3 · Settings tab, scrolled. Retention, a context shortcut, and Archive / Delete.", chat_tab_bottom()),
        ("4 · Sub agents tab. The helpers and builders this chat started.", crew_tab()),
    ]
    row2 = [
        ("5 · Jerv asks inline. The card sits in the chat under its reply. The composer has no search pill"
         " at all; you can still type instead of answering.", asking()),
        ("6 · Allowed for the chat: the card folds to a one-line receipt with Stop, and the results card"
         " follows.", allowed()),
        ("7 · Don’t allow: the receipt says nothing was searched, with Ask again. Jerv answers without"
         " past chats.", declined()),
        ("Gone: the magnifier pill in every state (plain, crossed out, amber, green).",
         composer('<span class="pp gone">⌕</span>', '<span class="tagx">removed</span>')),
    ]
    def cols(items, cls=""):
        return "".join(f'<div><p class="cap">{c}</p><div class="phone {cls}">{p}</div></div>' for c, p in items)
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Chat panel tabs</title>'
        f'<link rel="stylesheet" href="tokens.css"><style>{CSS}</style></head><body>'
        '<p class="dir">Swipe-left panel, tabbed: Artifacts · Settings · Sub agents</p>'
        '<p class="dirsub">The left-swipe panel becomes this chat’s home. Artifacts keeps the shelf. Settings holds the'
        ' settings that are scattered today (scope, share link, the past-chats switches) plus a new retention policy.'
        ' Sub agents lists the helpers and builders. Items marked NEW are not built on the server yet.</p>'
        f'<div class="row">{cols(row1)}</div>'
        '<p class="dir">Asking to search past chats: inline, no pill</p>'
        f'<div class="row">{cols(row2[:3])}<div><p class="cap">{row2[3][0]}</p><div class="phone" style="height:470px">{row2[3][1]}</div></div></div></body></html>'
    )


(HERE / "mock.html").write_text(page())
