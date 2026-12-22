"""Builds the future-tasks mock (Tasks page rework, detail sheet, in-chat cards, chat Settings
section, limits) over the real tokens (tokens.css). `render.js` screenshots each phone."""

from pathlib import Path

HERE = Path(__file__).parent

CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; }
body { background: #05070a; color: var(--text); font: 15px/1.4 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; padding: 24px; width: 1760px; }
.dir { color: #c9ccd1; font-size: 20px; font-weight: 600; margin: 8px 0 4px 4px; }
.dirsub { color: #8a8e96; font-size: 14px; margin: 0 0 18px 4px; max-width: 1680px; }
.row { display: flex; gap: 24px; align-items: flex-start; margin-bottom: 30px; flex-wrap: wrap; }
.cap { color: #8a8e96; font-size: 13px; margin: 0 0 8px 4px; width: 390px; min-height: 54px; }
.cap b { color: #c9ccd1; }
.phone { position: relative; width: 390px; height: 844px; background: var(--bg); color: var(--text); border: 1px solid #23262b; border-radius: 28px; overflow: hidden; display: flex; flex-direction: column; }
/* top bar, as .runs-bar */
.rbar { flex: none; height: 56px; display: flex; align-items: center; gap: 8px; padding: 0 8px; border-bottom: 1px solid var(--border); }
.ib { width: 40px; height: 40px; display: grid; place-items: center; color: var(--text-2); font-size: 19px; border-radius: 12px; }
.rtitle { font-size: 18px; font-weight: 600; margin: 0 auto 0 2px; }
.chips { display: flex; gap: 8px; padding: 10px 14px 9px; border-bottom: 1px solid var(--border); overflow: hidden; flex: none; }
.tchip { flex: none; display: inline-flex; align-items: center; gap: 6px; white-space: nowrap; font-size: 14px; font-weight: 500; padding: 7px 14px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); color: var(--text-2); }
.tchip .n { font-size: 12px; color: var(--text-3); }
.tchip.on { background: var(--steel-tint); border-color: var(--steel); color: var(--steel-text); }
.tchip.on .n { color: var(--steel-text); }
.tchip.up { color: var(--warn-text); }
.tchip.up.on { background: var(--amber-tint); border-color: var(--amber); }
.tchip.up.on .n { color: var(--warn-text); }
.body { flex: 1; overflow: hidden; padding: 4px 14px 14px; }
.ghdr { display: flex; align-items: center; gap: 8px; margin: 16px 2px 9px; }
.gname { margin: 0; font-size: 12px; letter-spacing: .08em; text-transform: uppercase; color: var(--text-3); font-weight: 600; }
.gcount { font-size: 12px; color: var(--text-3); background: var(--surface-2); border-radius: 999px; padding: 2px 8px; }
.gright { margin-left: auto; font-size: 12px; color: var(--text-3); }
.gright.warn { color: var(--warn-text); }
/* standing task card, as .task-card */
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; margin-bottom: 11px; overflow: hidden; box-shadow: var(--shadow-card); }
.thead { display: flex; align-items: flex-start; gap: 8px; padding: 13px 14px; }
.tdot { width: 9px; height: 9px; border-radius: 999px; flex: none; margin-top: 5px; background: var(--green); }
.tmain { flex: 1; min-width: 0; }
.tname { display: block; font-size: 15px; font-weight: 600; line-height: 1.3; }
.twhen { display: flex; align-items: center; gap: 7px; margin-top: 4px; font-size: 13.5px; color: var(--text-2); }
.ag { font-size: 11.5px; font-weight: 600; padding: 2px 8px; border-radius: 999px; }
.ag.jerv { background: var(--violet-tint); color: var(--violet-text); }
.ag.curator { background: var(--steel-tint); color: var(--steel-text); }
.ag.health { background: var(--rose-tint); color: var(--danger-text); }
.tmeta { display: block; margin-top: 5px; font-size: 12px; color: var(--text-3); }
.chev { color: var(--text-3); font-size: 16px; margin-top: 2px; }
.sw { flex: none; width: 42px; height: 25px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); position: relative; margin-top: 2px; }
.sw::after { content: ""; position: absolute; top: 2px; left: 2px; width: 19px; height: 19px; border-radius: 999px; background: var(--text-3); }
.sw.on { background: var(--green-tint); border-color: color-mix(in srgb, var(--green) 45%, transparent); }
.sw.on::after { left: 19px; background: var(--green); }
.keb { color: var(--text-3); font-size: 18px; width: 22px; text-align: center; }
.band { display: flex; align-items: center; gap: 11px; min-height: 56px; padding: 11px 12px 11px 15px; background: var(--surface-2); border-top: 1px solid var(--border); position: relative; }
.band.new::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; background: var(--steel); }
.bd { width: 9px; height: 9px; border-radius: 99px; background: var(--green); flex: none; }
.bt { flex: 1; font-size: 13.5px; color: var(--text-2); line-height: 1.35; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.band.new .bt { color: var(--text); }
.bm { font-size: 12px; color: var(--text-3); white-space: nowrap; }
.newp { font-size: 10px; font-weight: 700; letter-spacing: .05em; color: var(--steel-text); background: var(--steel-tint); padding: 1px 6px; border-radius: 999px; margin-right: 6px; }
/* upcoming: one card per chat */
.uhead { display: flex; align-items: center; gap: 8px; padding: 11px 14px 9px; }
.ucal { width: 26px; height: 26px; border-radius: 8px; background: var(--amber-tint); color: var(--amber); display: grid; place-items: center; flex: none; }
.uchat { flex: 1; min-width: 0; font-size: 14.5px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.urow { display: flex; align-items: center; gap: 11px; padding: 9px 6px 9px 14px; border-top: 1px solid var(--border); min-height: 58px; }
.date { width: 56px; flex: none; text-align: center; border-radius: 10px; background: var(--surface-2); padding: 4px 0 5px; }
.date .d1 { display: block; font-size: 10.5px; letter-spacing: .06em; text-transform: uppercase; color: var(--text-3); font-weight: 600; }
.date .d2 { display: block; white-space: nowrap; font-size: 14px; font-weight: 600; font-variant-numeric: tabular-nums; }
.date.soon { background: var(--amber-tint); }
.date.soon .d1, .date.soon .d2 { color: var(--warn-text); }
.date.bad { background: var(--rose-tint); }
.date.bad .d1, .date.bad .d2 { color: var(--danger-text); }
.um { flex: 1; min-width: 0; }
.ut { display: block; font-size: 14px; font-weight: 600; line-height: 1.3; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.us { display: block; font-size: 12.5px; color: var(--text-3); margin-top: 2px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.us.mono { font-family: var(--font-mono); font-size: 12px; }
.ust { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; margin-top: 4px; padding: 1px 8px; border-radius: 999px; }
.ust.amb { background: var(--amber-tint); color: var(--warn-text); }
.ust.rose { background: var(--rose-tint); color: var(--danger-text); }
.ust.ok { background: var(--green-tint); color: var(--ok-text); }
.ust.mute { background: var(--surface-2); color: var(--text-2); }
.pulse { width: 7px; height: 7px; border-radius: 99px; background: currentColor; }
.x { width: 44px; height: 44px; display: grid; place-items: center; color: var(--text-3); font-size: 16px; flex: none; }
.ulink { font-size: 12.5px; color: var(--text-3); padding: 2px 4px 0; display: flex; gap: 6px; align-items: center; }
.ulink b { color: var(--steel-text); font-weight: 600; }
.mini { height: 32px; padding: 0 12px; border-radius: 10px; border: 1px solid var(--border); background: var(--surface-2); color: var(--text); font-size: 13px; display: inline-flex; align-items: center; white-space: nowrap; }
.mini.amb { background: var(--amber-tint); color: var(--warn-text); border-color: color-mix(in srgb, var(--amber) 35%, transparent); }
.mini.rose { color: var(--danger-text); border-color: color-mix(in srgb, var(--rose) 35%, transparent); background: transparent; }
.mini.ok { background: var(--green); border-color: var(--green); color: #0e0f11; font-weight: 600; }
.acts2 { display: flex; gap: 6px; padding: 0 14px 12px 71px; margin-top: -4px; }
.budget { display: flex; align-items: center; gap: 10px; margin: 12px 2px 0; padding: 10px 12px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border); font-size: 12.5px; color: var(--text-2); }
.budget .bar { flex: 1; height: 5px; border-radius: 5px; background: var(--surface-2); overflow: hidden; }
.budget .bar i { display: block; height: 100%; background: var(--amber); }
.budget b { color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }
.budget.warn { border-color: color-mix(in srgb, var(--amber) 45%, var(--border)); }
/* segmented (variant B) */
.seg { display: flex; margin: 10px 14px 4px; border: 1px solid var(--border); border-radius: 14px; overflow: hidden; flex: none; }
.seg span { flex: 1; height: 40px; display: flex; align-items: center; justify-content: center; gap: 6px; font-size: 14px; color: var(--text-2); font-weight: 500; }
.seg span + span { border-left: 1px solid var(--border); }
.seg span.on { background: var(--amber-tint); color: var(--text); font-weight: 600; }
.seg .n { font-size: 11.5px; color: var(--text-3); }
/* agenda (variant C) */
.day { font-size: 12px; letter-spacing: .07em; text-transform: uppercase; color: var(--text-3); font-weight: 600; margin: 16px 4px 7px; }
.arow { display: flex; align-items: center; gap: 10px; padding: 10px 12px; min-height: 52px; }
.arow + .arow { border-top: 1px solid var(--border); }
.atime { width: 58px; flex: none; font-family: var(--font-mono); font-size: 12.5px; color: var(--text-2); }
.akind { width: 22px; height: 22px; border-radius: 7px; display: grid; place-items: center; flex: none; }
.akind.st { background: var(--green-tint); color: var(--green); }
.akind.fu { background: var(--amber-tint); color: var(--amber); }
/* sheet */
.scrim { position: absolute; inset: 0; background: rgba(0,0,0,.5); }
.sheet { position: absolute; left: 0; right: 0; bottom: 0; background: var(--surface); border-top: 1px solid var(--border); border-radius: 22px 22px 0 0; padding: 8px 16px 18px; }
.grab { width: 40px; height: 5px; border-radius: 9px; background: var(--border); margin: 0 auto 10px; }
.sh { display: flex; align-items: center; gap: 10px; margin-bottom: 4px; }
.sht { flex: 1; font-size: 17px; font-weight: 600; }
.shs { font-size: 12.5px; color: var(--text-3); margin: 0 0 12px; }
.lab { font-size: 12px; color: var(--text-2); margin: 12px 0 6px; }
.inp { min-height: 44px; border-radius: 12px; border: 1px solid var(--border); background: var(--bg); padding: 11px 12px; font-size: 14.5px; color: var(--text); }
.inp.ta { min-height: 88px; line-height: 1.45; font-size: 13.5px; color: var(--text-2); }
.nudges { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
.nudge { min-height: 38px; padding: 0 14px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface-2); font-size: 13px; display: inline-flex; align-items: center; }
.opts { display: flex; flex-wrap: wrap; gap: 6px; }
.opt { height: 32px; padding: 0 12px; border-radius: 999px; border: 1px solid var(--border); color: var(--text-2); font-size: 13px; display: inline-flex; align-items: center; }
.opt.on { background: var(--steel-tint); color: var(--steel-text); border-color: color-mix(in srgb, var(--steel) 45%, transparent); font-weight: 600; }
.lrow { display: flex; align-items: center; gap: 10px; padding: 10px 0; border-top: 1px solid var(--border); margin-top: 12px; }
.lrow .meta { flex: 1; font-size: 14px; }
.lrow small { display: block; color: var(--text-3); font-size: 12px; margin-top: 2px; }
.sfoot { display: flex; gap: 8px; margin-top: 14px; }
.sbtn { flex: 1; min-height: 44px; border-radius: 999px; border: 1px solid var(--border); background: var(--surface-2); display: grid; place-items: center; font-size: 14px; }
.sbtn.save { background: var(--amber-tint); color: var(--warn-text); border-color: color-mix(in srgb, var(--amber) 35%, transparent); font-weight: 600; }
.sbtn.del { color: var(--danger-text); background: transparent; border-color: color-mix(in srgb, var(--rose) 35%, transparent); }
/* chat */
.cbar { display: flex; align-items: center; gap: 10px; padding: 14px 14px 10px; border-bottom: 1px solid var(--border); flex: none; }
.back { font-size: 26px; color: var(--text-2); line-height: 1; width: 22px; }
.ttl { font-size: 17px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; }
.sub { color: var(--text-3); font-size: 13px; white-space: nowrap; }
.chat { flex: 1; min-height: 0; overflow: hidden; padding: 16px 14px; display: flex; flex-direction: column; gap: 12px; justify-content: flex-end; }
.msg { align-self: flex-end; max-width: 82%; background: var(--surface-2); border-radius: 16px 16px 4px 16px; padding: 9px 13px; font-size: 14px; }
.reply { font-size: 14px; line-height: 1.5; }
.div { display: flex; align-items: center; gap: 10px; color: var(--warn-text); font-size: 11.5px; margin: 2px 4px; }
.div::before, .div::after { content: ""; flex: 1; height: 1px; background: color-mix(in srgb, var(--amber) 40%, transparent); }
.div span { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 300px; }
.fcard { border: 1px solid var(--border); background: var(--surface); border-radius: 16px; overflow: hidden; }
.fcard.ask { border-color: color-mix(in srgb, var(--amber) 45%, var(--border)); }
.fh { display: flex; align-items: center; gap: 8px; padding: 12px 14px 4px; }
.fht { flex: 1; font-weight: 600; font-size: 14.5px; }
.flag { font-size: 11.5px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; }
.flag.amb { background: var(--amber-tint); color: var(--warn-text); }
.flag.ok { background: var(--green-tint); color: var(--ok-text); }
.flag.rose { background: var(--rose-tint); color: var(--danger-text); }
.fb { padding: 4px 14px 0; font-size: 14px; }
.fb q { font-weight: 600; quotes: "\\201C" "\\201D"; }
.fwhen { display: flex; gap: 10px; align-items: center; padding: 8px 14px 0; }
.fwhen .um .ut { white-space: normal; }
.fn { font-size: 12px; color: var(--text-3); padding: 8px 14px 12px; line-height: 1.4; }
.facts { display: flex; gap: 6px; padding: 0 14px 12px; }
.acts { display: flex; flex-direction: column; gap: 6px; padding: 0 12px 12px; }
.act { min-height: 44px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-2); font-size: 14px; display: flex; align-items: center; justify-content: space-between; padding: 0 14px; }
.act small { color: var(--text-3); font-size: 12px; }
.act.yes { background: var(--green); border-color: var(--green); color: #0e0f11; font-weight: 600; }
.act.yes small { color: rgba(14,15,17,.7); }
.act.no { color: var(--danger-text); background: transparent; }
.omni { margin: 0 12px 16px; border: 1px solid var(--border); border-radius: 16px; background: var(--surface-composer); flex: none; }
.omni .ph { color: var(--text-3); font-size: 15px; padding: 14px 16px 12px; }
.omni .foot { display: flex; align-items: center; gap: 10px; padding: 0 14px 12px; }
.meter { flex: 1; height: 4px; border-radius: 4px; background: var(--surface-2); }
.mtxt { font-size: 12px; color: var(--text-3); }
/* chat panel tabs, as the Settings tab */
.tabs { display: flex; margin: 0 12px 12px; border: 1px solid var(--border); border-radius: 14px; overflow: hidden; flex: none; }
.tab { flex: 1; height: 42px; display: flex; align-items: center; justify-content: center; gap: 6px; font-size: 14px; color: var(--text-2); font-weight: 500; }
.tab + .tab { border-left: 1px solid var(--border); }
.tab.on { color: var(--text); font-weight: 600; background: var(--steel-tint); }
.tab .n { font-size: 11px; color: var(--text-3); }
.pbar { display: flex; align-items: center; gap: 10px; padding: 16px 14px 10px; flex: none; }
.pbody { padding: 0 12px 12px; flex: 1; overflow: hidden; }
.sec { font-size: 11.5px; letter-spacing: .07em; text-transform: uppercase; color: var(--text-3); margin: 16px 4px 6px; }
.grp { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
.it { display: flex; align-items: center; gap: 10px; padding: 11px 14px; min-height: 50px; }
.it + .it, .urow + .it { border-top: 1px solid var(--border); }
.it .meta { flex: 1; min-width: 0; font-size: 14px; }
.it .meta b { font-weight: 600; }
.it .meta small { display: block; color: var(--text-3); font-size: 12px; margin-top: 2px; line-height: 1.35; }
.it.nb { border-top: none; padding-top: 0; }
.itopts { padding: 0 14px 12px; }
.hero { display: flex; gap: 12px; align-items: center; padding: 14px; }
.ht { font-size: 16px; font-weight: 600; }
.hs { font-size: 12px; color: var(--text-3); margin-top: 2px; }
.newt { font-size: 10px; letter-spacing: .05em; text-transform: uppercase; color: var(--violet-text); margin-left: 6px; font-weight: 600; }
.note { font-size: 12px; color: var(--text-3); margin: 8px 6px 0; line-height: 1.4; }
.toast { position: absolute; left: 14px; right: 14px; bottom: 18px; background: var(--surface-2); border: 1px solid var(--border); border-radius: 14px; padding: 11px 14px; font-size: 13px; display: flex; gap: 10px; align-items: center; }
.toast span { flex: 1; }
.rg { color: var(--warn-text); font-weight: 700; margin-right: 3px; }
"""

CAL = (
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor"'
    ' stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18"'
    ' height="16" rx="3"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="M12 13v3l2 1"/></svg>'
)


def sw(on: bool) -> str:
    return f'<span class="sw{" on" if on else ""}"></span>'


def rbar() -> str:
    return (
        '<div class="rbar"><span class="ib">‹</span><span class="rtitle">Tasks</span>'
        '<span class="ib">⇅</span><span class="ib">＋</span><span class="ib">↻</span></div>'
    )


def chips(active: str, upcoming: int = 5) -> str:
    items = [("All", "4", ""), ("Upcoming", str(upcoming), "up"), ("Mornings", "2", ""), ("Ungrouped", "2", "")]
    return '<div class="chips">' + "".join(
        f'<span class="tchip {cls}{" on" if name == active else ""}">{name} <span class="n">{n}</span></span>'
        for name, n, cls in items
    ) + "</div>"


def date(d1: str, d2: str, cls: str = "") -> str:
    return f'<span class="date {cls}"><span class="d1">{d1}</span><span class="d2">{d2}</span></span>'


def urow(d1: str, d2: str, title: str, sub: str, *, cls: str = "", status: str = "", x: bool = True) -> str:
    return (
        f'<div class="urow">{date(d1, d2, cls)}<span class="um"><span class="ut">{title}</span>'
        f'<span class="us">{sub}</span>{status}</span>'
        + ('<span class="x">✕</span>' if x else "")
        + "</div>"
    )


def ucard(chat: str, agent: str, rows: str, agcls: str = "jerv") -> str:
    return (
        f'<div class="card"><div class="uhead"><span class="ucal">{CAL}</span>'
        f'<span class="uchat">{chat}</span><span class="ag {agcls}">{agent}</span>'
        f'<span class="chev">›</span></div>{rows}</div>'
    )


def tcard(name: str, agent: str, agcls: str, when: str, meta: str, band: str, new: bool = False, on: bool = True) -> str:
    return (
        f'<div class="card"><div class="thead"><span class="tdot"></span><span class="tmain">'
        f'<span class="tname">{name}</span><span class="twhen"><span class="ag {agcls}">{agent}</span>'
        f'<span>{when}</span></span><span class="tmeta">{meta}</span></span><span class="chev">›</span>'
        f'{sw(on)}<span class="keb">⋯</span></div>'
        f'<div class="band{" new" if new else ""}"><span class="bd"></span><span class="bt">'
        + ('<span class="newp">NEW</span>' if new else "")
        + f'{band}</span><span class="bm">3 turns · 2h ago ›</span></div></div>'
    )


UP_REFUND = urow("Wed", "Dec 23", "Check whether the blender refund posted",
                 "9:00 AM tomorrow · look at the order page", cls="soon")
RG = '<span class="rg">↻</span>'
UP_SWIM = urow("Mon", "Jan 5", "Check if spring swim sign-ups opened",
               RG + "Every 2 weeks · 3 of 6 left")
UP_FAIR1 = urow("Mon", "Jan 12", "Poster checklist for the science fair", "4:00 PM · use what we listed today")
UP_FAIR2 = urow("Fri", "Jan 23", "What to bring to judging", "7:30 AM · Quorra’s table is B-14")
UP_GARDEN = urow("Sun", "Feb 15", "Which seeds to start indoors", "8:00 AM · check the last frost date first")


def standing() -> str:
    return (
        '<div class="ghdr"><h3 class="gname">Mornings</h3><span class="gcount">2</span></div>'
        + tcard("Morning brief", "Jerv", "jerv", "Weekdays · 6:45 AM", "scheduled · next in 15h",
                "Cold and dry today. Two packages arrive. School pickup moved to 2:40.", new=True)
        + tcard("Daily news", "Jerv", "jerv", "Daily · 7:00 AM", "scheduled · next in 16h",
                "Twelve stories in four beats. The storm off the coast is weakening.")
    )


def tasks_a() -> str:
    return rbar() + chips("All") + (
        '<div class="body">'
        '<div class="ghdr"><h3 class="gname">Upcoming</h3><span class="gcount">5</span>'
        '<span class="gright">next in 15h</span></div>'
        + ucard("Refund for the blender", "Jerv", UP_REFUND)
        + ucard("Quorra’s science fair", "Jerv", UP_FAIR1 + UP_FAIR2)
        + ucard("Tamsin’s swim lessons", "Jerv", UP_SWIM)
        + '<div class="ulink">＋1 in a chat you hid from Tasks · <b>Show</b></div>'
        + standing()
        + "</div>"
    )


def tasks_b() -> str:
    return rbar() + (
        '<div class="seg"><span>Standing <span class="n">4</span></span>'
        '<span class="on">Upcoming <span class="n">5</span></span></div>'
        '<div class="body">'
        '<div class="ghdr"><h3 class="gname">By chat</h3><span class="gright">5 of 50 · next in 15h</span></div>'
        + ucard("Refund for the blender", "Jerv", UP_REFUND)
        + ucard("Quorra’s science fair", "Jerv", UP_FAIR1 + UP_FAIR2)
        + ucard("Tamsin’s swim lessons", "Jerv", UP_SWIM)
        + ucard("Garden plan", "Jerv", UP_GARDEN)
        + '<div class="ghdr"><h3 class="gname">Ran this week</h3><span class="gcount">2</span></div>'
        '<div class="card">'
        + urow("Sat", "Dec 19", "Price check on the heater", "Ran 10:00 AM · it dropped to $89",
               status='<span class="ust ok">Done</span>', x=False)
        + "</div></div>"
    )


def arow(t: str, kind: str, title: str, sub: str) -> str:
    glyph = "↻" if kind == "st" else CAL
    return (
        f'<div class="arow"><span class="atime">{t}</span><span class="akind {kind}">{glyph}</span>'
        f'<span class="um"><span class="ut">{title}</span><span class="us">{sub}</span></span>'
        '<span class="chev">›</span></div>'
    )


def tasks_c() -> str:
    return rbar() + chips("All") + (
        '<div class="body">'
        '<p class="day">Tomorrow · Wed Dec 23</p><div class="card">'
        + arow("6:45 AM", "st", "Morning brief", "Standing · weekdays")
        + arow("7:00 AM", "st", "Daily news", "Standing · daily")
        + arow("9:00 AM", "fu", "Check whether the blender refund posted", "Refund for the blender")
        + '</div><p class="day">Thu Dec 24</p><div class="card">'
        + arow("6:45 AM", "st", "Morning brief", "Standing · weekdays")
        + arow("7:00 AM", "st", "Daily news", "Standing · daily")
        + '</div><p class="day">Mon Jan 5</p><div class="card">'
        + arow("6:45 AM", "st", "Morning brief", "Standing · weekdays")
        + arow("6:00 PM", "fu", "Check if spring swim sign-ups opened", "Tamsin’s swim lessons")
        + '</div><p class="day">Later</p><div class="card">'
        + arow("Jan 12", "fu", "Poster checklist for the science fair", "Quorra’s science fair")
        + "</div></div>"
    )


def detail() -> str:
    return tasks_a() + (
        '<div class="scrim"></div><div class="sheet"><div class="grab"></div>'
        '<div class="sh"><span class="ucal">' + CAL + '</span><span class="sht">Future task</span>'
        '<span class="flag amb">in 14 days</span></div>'
        '<p class="shs">From <b style="color:var(--steel-text)">Tamsin’s swim lessons ›</b> · set by jerv when you asked, Dec 15</p>'
        '<div class="lab">Title</div><div class="inp">Check if spring swim sign-ups opened</div>'
        '<div class="lab">Next run</div><div class="inp">Mon, Jan 5 · 6:00 PM</div>'
        '<div class="nudges"><span class="nudge">+1 hour</span><span class="nudge">+1 day</span>'
        '<span class="nudge">+1 week</span><span class="nudge">Pick…</span></div>'
        '<div class="lrow"><span class="meta">Repeat<small>' + RG + 'Every 2 weeks · 3 of 6 left · last run Feb 2</small></span>'
        '<span class="chev">›</span></div>'
        '<div class="lab" style="margin-top:4px">What jerv will do</div><div class="inp ta">Look at the rec'
        ' center’s swim page for spring Saturday sessions for Tamsin. If sign-up is open, lead with'
        ' that, then the dates and price. If not, say when it opens if the page says.</div>'
        '<div class="lab">If it can’t start on time</div><div class="opts">'
        '<span class="opt on">Run up to 6 h late</span><span class="opt">Skip it</span></div>'
        '<div class="lrow"><span class="meta">Tell my phone when it’s done<small>After each run.</small></span>'
        + sw(True) + "</div>"
        '<div class="sfoot"><span class="sbtn del">Cancel series</span><span class="sbtn">Run now</span>'
        '<span class="sbtn save">Save</span></div></div>'
    )


def chat_head(title: str) -> str:
    return f'<div class="cbar"><span class="back">‹</span><span class="ttl">{title}</span><span class="sub">jerv</span></div>'


def omni() -> str:
    return (
        '<div class="omni"><div class="ph">Message jerv…</div>'
        '<div class="foot"><span class="meter"></span><span class="mtxt">38K/1M · 4%</span>'
        '<span class="mtxt">📎</span><span class="mtxt">➤</span></div></div>'
    )


def receipt() -> str:
    return chat_head("Refund for the blender") + (
        '<div class="chat">'
        '<div class="msg">The store said the refund takes up to five days. Can you check on it Wednesday morning?</div>'
        '<div class="reply">Sure. I’ll look at the order page Wednesday at 9 and tell you what I find.</div>'
        '<div class="fcard"><div class="fh"><span class="ucal">' + CAL + '</span>'
        '<span class="fht">Future task set</span><span class="flag ok">Scheduled</span></div>'
        '<div class="fwhen">' + date("Wed", "Dec 23", "soon") + '<span class="um">'
        '<span class="ut">Check whether the blender refund posted</span>'
        '<span class="us">9:00 AM · runs in this chat · one turn</span></span></div>'
        '<div class="fn">Shows on Tasks under Upcoming. 5 of 50 set across your chats.</div>'
        '<div class="facts"><span class="mini">Edit</span><span class="mini rose">Cancel</span></div></div>'
        "</div>" + omni()
    )


def asks() -> str:
    return chat_head("Refund for the blender") + (
        '<div class="chat">'
        '<div class="div"><span>Future task ran · 9:00 AM · Check whether the blender refund posted</span></div>'
        '<div class="reply">It hasn’t posted yet. The order page says “refund issued Dec 21” and the bank'
        ' can take three to five business days.</div>'
        '<div class="fcard ask"><div class="fh"><span class="ucal">' + CAL + '</span>'
        '<span class="fht">Check again later?</span><span class="flag amb">Needs your OK</span></div>'
        '<div class="fwhen">' + date("Tue", "Dec 29") + '<span class="um">'
        '<span class="ut">Check the blender refund again</span>'
        '<span class="us">9:00 AM · in this chat · one turn</span></span></div>'
        '<div class="fn">Jerv asked this from a turn you didn’t start, so it waits for you. If you'
        ' don’t answer by then, it’s dropped.</div>'
        '<div class="acts"><span class="act yes">Schedule it<small>Tue 9:00 AM</small></span>'
        '<span class="act">Pick another time</span><span class="act no">Don’t</span></div></div>'
        "</div>" + omni()
    )


def ptabs(active: str) -> str:
    tabs = [("Artifacts", "3"), ("Settings", ""), ("Sub agents", "")]
    return '<div class="tabs">' + "".join(
        f'<span class="tab{" on" if n == active else ""}">{n}' + (f'<span class="n">{c}</span>' if c else "") + "</span>"
        for n, c in tabs
    ) + "</div>"


def settings_tab(listed: bool = True, policy: str = "Yes") -> str:
    opts = "".join(
        f'<span class="opt{" on" if o == policy else ""}">{o}</span>' for o in ("Ask first", "Yes", "Never")
    )
    hint_list = (
        "On: its future tasks show under Upcoming on Tasks."
        if listed
        else "Off: they still run. Tasks says one is hidden, with Show."
    )
    return (
        '<div class="pbar"><span class="back">‹</span><span class="ttl">Quorra’s science fair</span><span class="sub">· jerv</span></div>'
        + ptabs("Settings")
        + '<div class="pbody"><div class="grp"><div class="hero"><div class="it meta" style="padding:0;flex:1;min-height:0">'
        '<div class="meta"><div class="ht">Quorra’s science fair</div><div class="hs">Jerv · started Dec 14 · 31 turns</div></div></div>'
        '<span class="mini">Rename</span></div>'
        '<div class="it"><div class="meta"><b>Public link</b><small>Off.</small></div><span class="mini">Create</span></div></div>'
        '<div class="sec">Future tasks<span class="newt">new</span></div><div class="grp">'
        + urow("Mon", "Jan 12", "Poster checklist for the science fair", "4:00 PM")
        + urow("Fri", "Jan 23", "What to bring to judging", "7:30 AM")
        + '<div class="it"><div class="meta"><b>Jerv can schedule work here</b>'
        '<small>Yes: when you ask in this chat. A turn you didn’t start always asks first.</small></div></div>'
        f'<div class="itopts"><div class="opts">{opts}</div></div>'
        f'<div class="it"><div class="meta"><b>Show on the Tasks page</b><small>{hint_list}</small></div>{sw(listed)}</div>'
        '</div><p class="note">2 of 3 this chat can hold. Each run is one turn, in this chat. A repeat counts as one.</p>'
        '<div class="sec">Search</div><div class="grp">'
        '<div class="it"><div class="meta"><b>Future chats can search this one</b><small>Only when you ask, and only after you allow it.</small></div>'
        + sw(True) + "</div></div></div>"
    )


def limit_chat() -> str:
    return chat_head("Quorra’s science fair") + (
        '<div class="chat">'
        '<div class="msg">Also check every Monday until the fair if the rules changed.</div>'
        '<div class="reply">Set. I’ll read the fair’s rules page each Monday morning and tell you'
        ' only what changed.</div>'
        '<div class="fcard"><div class="fh"><span class="ucal">' + CAL + '</span>'
        '<span class="fht">Repeating task set</span><span class="flag ok">Scheduled</span></div>'
        '<div class="fwhen">' + date("Mon", "Jan 5") + '<span class="um">'
        '<span class="ut">Check the fair rules for changes</span>'
        '<span class="us">' + RG + 'Every week · 9:00 AM · 3 runs, last Jan 19</span></span></div>'
        '<div class="fn">Each run is one turn in this chat. The series counts as one: 3 of 3 here,'
        ' 6 of 50 across your chats.</div>'
        '<div class="facts"><span class="mini">Edit</span><span class="mini rose">Cancel series</span></div></div>'
        '<div class="msg">Ok, and check the venue parking on Thursday Jan 8.</div>'
        '<div class="fcard"><div class="fh"><span class="ucal" style="background:var(--surface-2);color:var(--text-3)">' + CAL + '</span>'
        '<span class="fht">Not scheduled</span><span class="flag amb">3 of 3 in this chat</span></div>'
        '<div class="fb" style="color:var(--text-2);font-size:13px">A chat holds three future tasks, and a'
        ' repeat counts as one. Cancel one to make room, or get a plain reminder.</div>'
        '<div class="facts" style="padding-top:10px"><span class="mini">See this chat’s 3</span>'
        '<span class="mini amb">Just remind me Thu</span></div></div>'
        "</div>" + omni()
    )


def limit_tasks() -> str:
    return rbar() + chips("Upcoming", 46) + (
        '<div class="body">'
        '<div class="budget warn"><span><b>46</b> of 50 set</span><span class="bar"><i style="width:92%"></i></span>'
        '<span style="color:var(--warn-text)">4 left</span></div>'
        '<div class="ghdr"><h3 class="gname">Now</h3><span class="gcount">3</span></div>'
        + ucard("Refund for the blender", "Jerv",
                urow("Today", "9:00", "Check whether the blender refund posted", "Due 4 min ago", cls="soon",
                     status='<span class="ust amb"><span class="pulse"></span>Waiting · you’re in this chat</span>'))
        + ucard("Garden plan", "Jerv",
                urow("Today", "9:00", "Which seeds to start indoors", "Due 4 min ago", cls="soon",
                     status='<span class="ust mute">Queued · 2nd in line</span>'))
        + ucard("Health check-ins", "Health",
                urow("Mon", "Dec 21", "Ask how the new shoes feel", "3:00 PM · couldn’t start by 9:00 PM", cls="bad",
                     status='<span class="ust rose">Missed · box was busy</span>', x=False)
                + '<div class="acts2"><span class="mini amb">Run now</span><span class="mini">Reschedule</span>'
                '<span class="mini rose">Drop</span></div>', agcls="health")
        + '<div class="ghdr"><h3 class="gname">Ran this morning</h3><span class="gcount">1</span></div>'
        '<div class="card">'
        + urow("Today", "7:00", "Price check on the heater", RG + "Weekly · next Tue Dec 29 · 2 of 4 left",
               status='<span class="ust ok">Done · told you at 7:02</span>', x=False)
        + "</div></div>"
    )


SCREENS = [
    ("a-tasks-upcoming", "dark", "<b>A · Tasks page (chosen).</b> Upcoming sits above the standing tasks, one card per chat, soonest first. ✕ cancels. ↻ marks a repeat. A hidden chat is counted, never silent.", tasks_a),
    ("a-tasks-upcoming-light", "light", "<b>A · light theme.</b> Same screen.", tasks_a),
    ("b-tasks-segmented", "dark", "<b>B · not chosen.</b> Standing and Upcoming as two tabs. Cleaner, but Upcoming is out of sight on open.", tasks_b),
    ("c-tasks-agenda", "dark", "<b>C · not chosen.</b> One agenda by day, standing runs and future tasks mixed. Best for ‘what happens Monday’, noisy with daily tasks.", tasks_c),
    ("d-detail-sheet", "dark", "<b>Detail sheet.</b> Tap an Upcoming row, here a repeat. Change the time, see the repeat, edit the note, late rule, done ping, Run now, Cancel series.", detail),
    ("e-chat-scheduled", "dark", "<b>In chat, the owner asked.</b> Jerv schedules it directly. The card is a receipt with Edit and Cancel.", receipt),
    ("e-chat-scheduled-light", "light", "<b>In chat, light theme.</b>", receipt),
    ("f-chat-asks-first", "dark", "<b>In chat, asks first.</b> A turn the owner didn’t start (here the future task’s own run) wants a follow-up. It waits for a yes.", asks),
    ("f-chat-asks-first-light", "light", "<b>Asks first, light theme.</b>", asks),
    ("g-settings-tab", "dark", "<b>Chat Settings tab.</b> A new Future tasks section: this chat’s list, who may schedule, and Show on the Tasks page.", settings_tab),
    ("g-settings-tab-light", "light", "<b>Settings tab, light, hidden from Tasks.</b>", lambda: settings_tab(listed=False)),
    ("h-limit-in-chat", "dark", "<b>Repeats and limits, in chat.</b> A repeat's receipt shows its series. A fourth in the chat is refused, with a plain reminder offered.", limit_chat),
    ("i-tasks-busy-missed", "dark", "<b>Limits, on Tasks.</b> Budget bar out of 50, waiting for the owner’s turn, queued behind another, missed with Run now, and a repeat’s run with its next one.", limit_tasks),
]


def page() -> str:
    cols = "".join(
        f'<div><p class="cap">{cap}</p><div class="phone" id="{sid}" data-theme="{theme}">{fn()}</div></div>'
        for sid, theme, cap, fn in SCREENS
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Future tasks</title>'
        f'<link rel="stylesheet" href="tokens.css"><style>{CSS}</style></head><body>'
        '<p class="dir">Future tasks: a chat schedules work for later</p>'
        '<p class="dirsub">docs/proposed/FUTURE_TASKS_PLAN.md. Drawn to the owner’s rulings of 2026-12-22: jerv'
        ' schedules freely only in the owner’s own turn, 3 per chat, 50 in all with no daily cap, 15 min to 1 year'
        ' ahead, repeats of at most 10 runs, one at a time, in the chat that set it, no quiet hours. Layout A.'
        ' Made-up details throughout.</p>'
        f'<div class="row">{cols}</div></body></html>'
    )


(HERE / "mock.html").write_text(page())
