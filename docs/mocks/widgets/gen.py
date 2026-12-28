"""Builds the widgets mock (docs/plans/WIDGETS_PLAN.md): three layouts for a card a widget drew,
three for the Watching section of the Tasks page, and the watch receipt, the approval card, the
push and the woken turn. Over the real tokens (tokens.css). `render.js` screenshots each phone.
Every detail is made up."""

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

EXTRA = """
.rcard { border: 1px solid var(--border); background: var(--surface); border-radius: 16px; overflow: hidden; }
.rimg { position: relative; display: block; line-height: 0; }
.rimg svg { width: 100%; height: auto; display: block; }
.rimg.stale svg { filter: grayscale(.85) brightness(.75); }
.rfoot { display: flex; align-items: center; gap: 10px; padding: 9px 8px 9px 14px; border-top: 1px solid var(--border); }
.rfoot .um .ut { font-size: 13.5px; }
.ldot { width: 8px; height: 8px; border-radius: 99px; background: var(--green); flex: none; box-shadow: 0 0 0 3px color-mix(in srgb, var(--green) 22%, transparent); }
.ldot.grey { background: var(--text-3); box-shadow: none; }
.ldot.amb { background: var(--amber); box-shadow: 0 0 0 3px color-mix(in srgb, var(--amber) 22%, transparent); }
.ldot.rose { background: var(--rose); box-shadow: 0 0 0 3px color-mix(in srgb, var(--rose) 22%, transparent); }
.rbtn { flex: none; min-width: 44px; height: 44px; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-2); display: inline-flex; align-items: center; justify-content: center; gap: 6px; padding: 0 12px; font-size: 14px; color: var(--text); font-weight: 500; }
.rbtn.go { background: var(--steel-tint); border-color: var(--steel); color: var(--steel-text); }
.rbtn.sm { height: 36px; min-width: 36px; padding: 0 10px; font-size: 13px; border-radius: 10px; }
.rbtn.ghost { background: transparent; }
.rbtn.danger { color: var(--danger-text); border-color: color-mix(in srgb, var(--rose) 35%, transparent); background: transparent; }
.chipov { position: absolute; bottom: 10px; right: 10px; display: inline-flex; align-items: center; gap: 7px; height: 36px; padding: 0 12px; border-radius: 999px; background: rgba(10,12,16,.78); border: 1px solid rgba(255,255,255,.14); color: #e6e8eb; font-size: 13px; line-height: 1; backdrop-filter: blur(6px); }
.chipov.stale { color: #f0c37a; }
.rhead { display: flex; align-items: center; gap: 9px; padding: 10px 6px 10px 14px; border-bottom: 1px solid var(--border); }
.rname { font-family: var(--font-mono); font-size: 13px; color: var(--text-2); }
.rhead .um .ut { font-size: 13.5px; }
.vals { display: flex; gap: 6px; padding: 9px 12px 11px; border-top: 1px solid var(--border); flex-wrap: wrap; }
.val { font-size: 12.5px; padding: 4px 9px; border-radius: 999px; background: var(--surface-2); color: var(--text-2); }
.val b { color: var(--text); font-weight: 600; }
.val.hot { background: var(--rose-tint); color: var(--danger-text); }
.val.hot b { color: var(--danger-text); }
.wline { font-size: 12.5px; color: var(--text-3); padding: 0 14px 11px; }
.wline b { color: var(--text-2); font-weight: 500; }
.err { margin: 0 12px 11px; padding: 8px 11px; border-radius: 10px; background: var(--rose-tint); color: var(--danger-text); font-size: 12.5px; line-height: 1.4; }
.err.amb { background: var(--amber-tint); color: var(--warn-text); }
.kv { display: grid; grid-template-columns: 92px 1fr; gap: 6px 10px; padding: 6px 14px 4px; font-size: 13.5px; }
.kv dt { color: var(--text-3); }
.kv dd { margin: 0; }
.urls { margin: 6px 14px 4px; border: 1px solid var(--border); border-radius: 10px; background: var(--surface-2); padding: 8px 10px; font-family: var(--font-mono); font-size: 11.5px; line-height: 1.6; color: var(--text-2); word-break: break-all; }
.btnrow { display: flex; gap: 8px; padding: 8px 12px 12px; }
.btnrow .rbtn { flex: 1; }
.lock { flex: 1; background: radial-gradient(120% 80% at 50% 0%, #1d2a3a 0%, #0b0f14 60%); display: flex; flex-direction: column; align-items: center; padding-top: 70px; color: #e8eaee; }
.lock .clock { font-size: 74px; font-weight: 300; letter-spacing: -1px; line-height: 1; }
.lock .ldate { font-size: 16px; color: #b6bcc6; margin-top: 8px; }
.notif { width: 360px; margin-top: 30px; border-radius: 20px; background: rgba(40,44,52,.82); backdrop-filter: blur(10px); padding: 12px 14px; }
.notif + .notif { margin-top: 10px; }
.notif .nh { display: flex; align-items: center; gap: 8px; font-size: 12.5px; color: #b6bcc6; }
.notif .nh .app { width: 20px; height: 20px; border-radius: 6px; background: #c8a24a; }
.notif .nh span:last-child { margin-left: auto; }
.notif .nt { font-weight: 600; font-size: 14.5px; margin-top: 6px; }
.notif .nb { font-size: 14px; color: #d4d8de; margin-top: 2px; line-height: 1.35; }
.wrow { padding: 11px 8px 11px 14px; border-top: 1px solid var(--border); display: flex; gap: 11px; align-items: center; }
.wrow:first-of-type { border-top: 0; }
.wmain { flex: 1; min-width: 0; }
.wt { display: flex; align-items: center; gap: 8px; font-size: 14.5px; font-weight: 600; }
.ws { font-size: 12.5px; color: var(--text-3); margin-top: 3px; }
.ws.mono { font-family: var(--font-mono); font-size: 12px; }
.stats { display: flex; gap: 6px; margin-top: 7px; flex-wrap: wrap; }
.wbar { height: 4px; border-radius: 4px; background: var(--surface-2); margin: 8px 0 2px; overflow: hidden; }
.wbar i { display: block; height: 100%; background: var(--steel); }
.seg { display: flex; margin: 10px 14px 4px; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; flex: none; }
.seg div { flex: 1; height: 38px; display: grid; place-items: center; font-size: 14px; color: var(--text-2); }
.seg div + div { border-left: 1px solid var(--border); }
.seg .on { background: var(--steel-tint); color: var(--steel-text); font-weight: 600; }

.ctl { padding: 10px 12px 12px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 9px; }
.crow { display: flex; align-items: center; gap: 8px; }
.clab { font-size: 13px; color: var(--text-3); width: 58px; flex: none; }
.step { display: inline-flex; align-items: center; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; height: 36px; }
.step span { min-width: 36px; height: 36px; display: grid; place-items: center; font-size: 14px; }
.step span + span { border-left: 1px solid var(--border); }
.step .v { min-width: 64px; font-weight: 600; font-variant-numeric: tabular-nums; }
.segs { display: inline-flex; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; height: 36px; }
.segs span { padding: 0 11px; display: grid; place-items: center; font-size: 13px; color: var(--text-2); }
.segs span + span { border-left: 1px solid var(--border); }
.segs .on { background: var(--steel-tint); color: var(--steel-text); font-weight: 600; }
.cbtns { display: flex; gap: 8px; }
.cbtns .rbtn { flex: 1; }
.rbtn.ask { background: var(--violet-tint); color: var(--violet-text); border-color: color-mix(in srgb, var(--violet) 40%, transparent); }
.drawer { display: flex; align-items: center; justify-content: space-between; padding: 0 14px; min-height: 44px; border-top: 1px solid var(--border); font-size: 13.5px; color: var(--text-2); }
.sheet { position: absolute; left: 0; right: 0; bottom: 0; background: var(--surface); border-top: 1px solid var(--border); border-radius: 22px 22px 0 0; padding: 8px 14px 22px; box-shadow: 0 -12px 40px rgba(0,0,0,.5); }
.grab { width: 40px; height: 4px; border-radius: 4px; background: var(--border); margin: 0 auto 12px; }
.scrim { position: absolute; inset: 0; background: rgba(0,0,0,.5); }
.wdiv { color: var(--steel-text); }
.wdiv::before, .wdiv::after { background: color-mix(in srgb, var(--steel) 45%, transparent); }
"""

PLANE = "M0,-9 L1.6,-3 L8,1 L8,3 L1.6,1 L1.2,6 L3.5,8 L3.5,9.2 L0,8.2 L-3.5,9.2 L-3.5,8 L-1.2,6 L-1.6,1 L-8,3 L-8,1 L-1.6,-3 Z"


def plane(x: float, y: float, hdg: float, color: str, label: str, s: float = 1.0) -> str:
    return (
        f'<g transform="translate({x},{y}) rotate({hdg}) scale({s})"><path d="{PLANE}" fill="{color}"/></g>'
        f'<text x="{x + 12}" y="{y + 4}" fill="{color}" font-size="11" font-family="system-ui" font-weight="600">{label}</text>'
    )


def map_svg(t: str = "3:23 PM", close_nm: str = "12.0") -> str:
    coast = "M120,0 C128,40 112,70 122,100 C134,130 150,150 144,180 C138,205 160,222 196,232 C240,244 300,238 362,250"
    rings = "".join(
        f'<circle cx="150" cy="150" r="{r}" fill="none" stroke="#3a4a5c" stroke-dasharray="3 4"/>'
        f'<text x="{150 + r * 0.71 + 3}" y="{150 - r * 0.71}" fill="#5d6f84" font-size="9" font-family="system-ui">{n} nm</text>'
        for r, n in ((40, 10), (80, 20), (120, 30))
    )
    return (
        '<svg viewBox="0 0 362 250" xmlns="http://www.w3.org/2000/svg">'
        '<rect width="362" height="250" fill="#0d1620"/>'
        f'<path d="{coast} L362,0 Z" fill="#16202a"/><path d="{coast}" fill="none" stroke="#6f8aa6" stroke-width="1.4"/>'
        '<path d="M150,150 L104,170 L96,206 L132,214 Z" fill="rgba(220,80,80,.22)" stroke="#d65a5a" stroke-width="1"/>'
        f'{rings}<circle cx="150" cy="150" r="4" fill="#f0c040"/>'
        '<text x="158" y="146" fill="#f0c040" font-size="10" font-family="system-ui" font-weight="600">SLC-4E</text>'
        '<text x="20" y="232" fill="#3f5a75" font-size="10" letter-spacing="2" font-family="system-ui">PACIFIC</text>'
        + plane(192, 112, 249, "#ff6b6b", f"N100DZ {close_nm}", 1.15)
        + plane(232, 52, 341, "#7fb2ff", "XSN82")
        + plane(282, 92, 142, "#7fb2ff", "N615AJ")
        + plane(300, 64, 313, "#7fb2ff", "UAL39", 0.9)
        + plane(296, 196, 99, "#e3b05a", "N4637G", 0.85)
        + '<rect x="0" y="0" width="362" height="20" fill="rgba(0,0,0,.45)"/>'
        f'<text x="8" y="14" fill="#dfe3e8" font-size="10.5" font-family="system-ui" font-weight="600">Vandenberg airspace · T-0 5:13 PM EST · {t}</text>'
        "</svg>"
    )


def chat_top(title: str = "N100dz Flight Tracking SpaceX Launch") -> str:
    return f'<div class="cbar"><span class="back">‹</span><span class="ttl">{title}</span><span class="sub">Research</span></div>'


def omni() -> str:
    return (
        '<div class="omni"><div class="ph">Ask the web, or work a problem…</div>'
        '<div class="foot"><div class="meter"></div><span class="mtxt">212k/1M</span></div></div>'
    )


def phone_chat(inner: str, ask: str = "Keep the card up to date every time") -> str:
    return f'{chat_top()}<div class="chat"><div class="msg">{ask}</div>{inner}</div>{omni()}'


def card_a(stale: bool = False) -> str:
    img = f'<div class="rimg{" stale" if stale else ""}">{map_svg("3:01 PM" if stale else "3:23 PM")}</div>'
    if stale:
        foot = (
            '<div class="rfoot"><span class="ldot rose"></span><div class="um"><span class="ut">Stale · data as of 3:01 PM</span>'
            '<span class="us">Watch failing since 3:07 PM</span></div><span class="rbtn go">↻ Refresh</span></div>'
            '<div class="err">adsb.lol answered 503 three times. The watch keeps trying every 5 min until 6:15 PM.</div>'
        )
    else:
        foot = (
            '<div class="rfoot"><span class="ldot"></span><div class="um"><span class="ut">Data as of 3:23 PM</span>'
            '<span class="us">Watching every 2 min until 6:15 PM</span></div><span class="rbtn go">↻ Refresh</span></div>'
        )
    return phone_chat(
        '<div class="reply">Done. The card refreshes itself every run now, so you won’t have to ask.</div>'
        f'<div class="rcard">{img}{foot}</div>'
    )


def card_b() -> str:
    img = f'<div class="rimg">{map_svg()}<span class="chipov">↻ 3:23 PM</span></div>'
    return phone_chat(
        '<div class="reply">Done. The card refreshes itself every run now, so you won’t have to ask.</div>'
        f'<div class="rcard">{img}</div>'
        '<div class="wline" style="padding:0 4px">Tap the time to refresh · <b>watching every 2 min until 6:15 PM</b></div>'
    )


def card_c() -> str:
    head = (
        '<div class="rhead"><span class="ldot"></span><div class="um"><span class="ut">Data as of 3:23 PM</span>'
        '<span class="us"><span class="rname">airspace-sweep</span> · every 2 min</span></div>'
        '<span class="rbtn sm ghost">Pause</span><span class="rbtn sm go">↻</span></div>'
    )
    vals = (
        '<div class="vals"><span class="val hot">Closest <b>N100DZ 12.0 nm</b></span><span class="val">In 30 nm <b>5</b></span>'
        '<span class="val">Pushes today <b>1</b></span></div>'
    )
    return phone_chat(
        '<div class="reply">Done. The card refreshes itself every run now, so you won’t have to ask.</div>'
        f'<div class="rcard">{head}<div class="rimg">{map_svg()}</div>{vals}</div>'
    )


def receipt() -> str:
    card = (
        '<div class="fcard"><div class="fh"><span class="ldot"></span><span class="fht">Watching airspace-sweep</span>'
        '<span class="flag ok">Every 2 min</span></div>'
        '<dl class="kv"><dt>Until</dt><dd>6:15 PM (launch + 1 hour)</dd>'
        '<dt>Push</dt><dd>a plane inside 10 nm of SLC-4E</dd>'
        '<dt>Wake Dave</dt><dd>a plane inside 5 nm, under 8,000 ft</dd>'
        '<dt>Fires</dt><dd>once per plane, again only after it clears</dd></dl>'
        '<div class="btnrow"><span class="rbtn">Pause</span><span class="rbtn danger">Stop</span></div></div>'
    )
    return phone_chat(
        '<div class="reply">Set. It checks every 2 minutes without me. You’ll get a push if anything comes inside 10 nm, '
        'and I’ll look myself if something gets inside 5 nm low.</div>' + card,
        ask="Wake yourself if a plane gets too close",
    )


def approve() -> str:
    card = (
        '<div class="fcard ask"><div class="fh"><span class="fht">Let this widget fetch?</span><span class="flag amb">Needs you</span></div>'
        '<div class="fb">Dave wants to add a source to <span class="rname">airspace-sweep</span>. These exact addresses are '
        'all it will ever fetch:</div>'
        '<div class="urls">api.adsb.lol/v2/lat/34.63306/lon/-120.61306/dist/55<br>api.adsb.lol/v2/hex/a00517<br>'
        '<span style="color:var(--warn-text)">+ spaceflightnow.com/launch-schedule/</span></div>'
        '<div class="fn">Asked from a run you didn’t start, so it waits for you. Nothing it computes can change these.</div>'
        '<div class="acts"><div class="act yes">Allow <small>adds the new address</small></div>'
        '<div class="act no">Don’t</div></div></div>'
    )
    return (
        f'{chat_top()}<div class="chat"><div class="div wdiv"><span>Watch woke Dave · 3:41 PM</span></div>'
        '<div class="reply">The T-0 moved again, so I’d like the watch to read the launch page too.</div>'
        f"{card}</div>{omni()}"
    )


def push() -> str:
    return (
        '<div class="lock"><div class="clock">3:47</div><div class="ldate">Saturday, December 26</div>'
        '<div class="notif"><div class="nh"><span class="app"></span><span>JBrain · Airspace watch</span><span>now</span></div>'
        '<div class="nt">N100DZ 4.1 nm from the pad</div><div class="nb">3,500 ft, track 249°, closing. Dave is looking.</div></div>'
        '<div class="notif"><div class="nh"><span class="app"></span><span>JBrain · Airspace watch</span><span>12 min ago</span></div>'
        '<div class="nt">N100DZ 9.6 nm from the pad</div><div class="nb">7,200 ft, track 249°.</div></div></div>'
    )


def woken() -> str:
    return (
        f'{chat_top()}<div class="chat"><div class="div wdiv"><span>Watch woke Dave · N100DZ inside 5 nm</span></div>'
        '<div class="reply"><b>N100DZ is 4.1 nm from the pad at 3,500 ft</b>, on track 249° straight at it, and it was '
        '9.6 nm twelve minutes ago. Its vertical rate disagrees again (baro −640, geometric +420), so I can’t say '
        'whether it’s climbing for a jump run or descending into Lompoc. T-0 is 26 minutes out. I’ve put it first on the card.</div>'
        f'<div class="rcard"><div class="rimg">{map_svg("3:47 PM", "4.1")}</div>'
        '<div class="rfoot"><span class="ldot amb"></span><div class="um"><span class="ut">Data as of 3:47 PM</span>'
        '<span class="us">1 push, 1 wake today</span></div><span class="rbtn go">↻ Refresh</span></div></div></div>'
        f"{omni()}"
    )


def controls_inner(drawer: bool = False) -> str:
    rows = (
        '<div class="crow"><span class="clab">Radius</span><span class="step"><span>−</span><span class="v">30 nm</span><span>＋</span></span></div>'
        '<div class="crow"><span class="clab">Show</span><span class="segs"><span class="on">All</span><span>Low only</span><span>In zone</span></span></div>'
        '<div class="cbtns"><span class="rbtn go">↻ Refresh</span><span class="rbtn ask">Ask Dave</span></div>'
    )
    return f'<div class="ctl">{rows}</div>'


def card_controls_a() -> str:
    foot = ('<div class="rfoot"><span class="ldot"></span><div class="um"><span class="ut">Data as of 3:23 PM</span>'
            '<span class="us">Watching every 2 min until 6:15 PM</span></div></div>')
    return phone_chat(
        f'<div class="rcard"><div class="rimg">{map_svg()}</div>{foot}{controls_inner()}</div>',
        ask="Add a radius control and a button to ask you about the closest one",
    )


def card_controls_b() -> str:
    foot = ('<div class="rfoot"><span class="ldot"></span><div class="um"><span class="ut">Data as of 3:23 PM</span>'
            '<span class="us">Radius 30 nm · All</span></div><span class="rbtn go">↻ Refresh</span></div>')
    return phone_chat(
        f'<div class="rcard"><div class="rimg">{map_svg()}</div>{foot}'
        '<div class="drawer"><span>Controls · 2 inputs, 1 button</span><span>⌄</span></div></div>',
        ask="Add a radius control and a button to ask you about the closest one",
    )


def card_controls_c() -> str:
    return (
        f'{chat_top()}<div class="chat"><div class="rcard"><div class="rimg">{map_svg()}<span class="chipov">⚙ Controls</span></div></div></div>{omni()}'
        '<div class="scrim"></div><div class="sheet"><div class="grab"></div>'
        '<div class="fht" style="margin:0 2px 6px">Airspace sweep</div>'
        f'{controls_inner()}</div>'
    )


def tasks_top(chips: str) -> str:
    return (
        '<div class="rbar"><span class="ib">‹</span><span class="rtitle">Tasks</span><span class="ib">＋</span></div>'
        f'<div class="chips">{chips}</div>'
    )


def watch_rows(compact: bool = False) -> str:
    rows = [
        ("ldot", "Airspace sweep", "N100dz Flight Tracking SpaceX…", "Every 2 min · until 6:15 PM · ran 3:47 PM",
         '<span class="ust amb">1 push · 1 wake today</span>', 62),
        ("ldot rose", "Creek gauge", "Storm prep", "Every 15 min · until Mon 9 AM · failing since 2:10 PM",
         '<span class="ust rose">waterdata.usgs.gov answered 404</span>', 20),
    ]
    out = ""
    for dot, name, chat, line, stat, pct in rows:
        extra = "" if compact else f'<div class="stats">{stat}</div><div class="wbar"><i style="width:{pct}%"></i></div>'
        out += (
            f'<div class="wrow"><div class="wmain"><div class="wt"><span class="{dot}"></span>{name}</div>'
            f'<div class="ws">{chat}</div><div class="ws">{line}</div>{extra}</div>'
            '<span class="sw on"></span></div>'
        )
    return out


def tasks_a() -> str:
    return (
        tasks_top('<span class="tchip on">All</span><span class="tchip">Watching <span class="n">2</span></span>'
                  '<span class="tchip up">Upcoming <span class="n">3</span></span><span class="tchip">Daily</span>')
        + '<div class="body"><div class="ghdr"><p class="gname">Watching</p><span class="gcount">2 of 10</span></div>'
        f'<div class="card">{watch_rows()}</div>'
        '<div class="ghdr"><p class="gname">Upcoming</p><span class="gcount">3</span></div>'
        '<div class="card"><div class="urow"><div class="date soon"><span class="d1">Today</span><span class="d2">6:00</span></div>'
        '<div class="um"><span class="ut">Check the launch result</span><span class="us">N100dz Flight Tracking SpaceX…</span></div></div>'
        '<div class="urow"><div class="date"><span class="d1">Sun</span><span class="d2">9:00</span></div>'
        '<div class="um"><span class="ut">Swim sign-ups open</span><span class="us">Tamsin swim</span></div></div></div></div>'
    )


def tasks_b() -> str:
    return (
        tasks_top('<span class="tchip on">All</span><span class="tchip up">Upcoming <span class="n">3</span></span><span class="tchip">Daily</span>')
        + '<div class="seg"><div>Standing</div><div>Upcoming</div><div class="on">Watching 2</div></div>'
        f'<div class="body"><div class="card" style="margin-top:12px">{watch_rows()}</div>'
        '<div class="fn" style="padding:4px 4px">Paused and finished watches stay here for a day.</div>'
        '<div class="card"><div class="wrow"><div class="wmain"><div class="wt"><span class="ldot grey"></span>Tide card refresh</div>'
        '<div class="ws">Beach Sunday · ended 11:00 AM · 0 pushes</div></div><span class="rbtn sm ghost">Again</span></div></div></div>'
    )


def tasks_c() -> str:
    return (
        tasks_top('<span class="tchip on">All</span><span class="tchip up">Upcoming <span class="n">3</span></span><span class="tchip">Daily</span>')
        + '<div class="body"><div class="card" style="margin-top:14px;border-color:color-mix(in srgb,var(--steel) 45%,var(--border))">'
        '<div class="uhead"><span class="ldot"></span><span class="uchat">Running now · 2 watches</span>'
        '<span class="gright">1 push today</span></div>'
        f'{watch_rows(compact=True)}</div>'
        '<div class="ghdr"><p class="gname">Upcoming</p><span class="gcount">3</span></div>'
        '<div class="card"><div class="urow"><div class="date soon"><span class="d1">Today</span><span class="d2">6:00</span></div>'
        '<div class="um"><span class="ut">Check the launch result</span><span class="us">N100dz Flight Tracking SpaceX…</span></div></div></div>'
        '<div class="ghdr"><p class="gname">Daily</p></div>'
        '<div class="card"><div class="thead"><span class="tdot"></span><div class="tmain"><span class="tname">Morning brief</span>'
        '<span class="twhen">7:00 AM <span class="ag jerv">jerv</span></span></div><span class="sw on"></span></div></div></div>'
    )


SCREENS = [
    ("card-a-footer", "<b>Card A · footer bar.</b> The time the data is from, the watch line, and a 44px Refresh, under the picture.", card_a),
    ("card-b-corner", "<b>Card B · corner chip.</b> Only the picture; tap the time chip to refresh. Least chrome, smallest target.", card_b),
    ("card-c-header", "<b>Card C · header and values.</b> Widget name, pause and refresh up top; the script’s values as chips below.", card_c),
    ("controls-a-inline", "<b>Controls A · inline.</b> Inputs and buttons always shown under the card. Ask Dave posts a message as you.", card_controls_a),
    ("controls-b-drawer", "<b>Controls B · folded.</b> A Controls row that opens; the footer says the current values.", card_controls_b),
    ("controls-c-sheet", "<b>Controls C · sheet.</b> A Controls chip on the picture opens a bottom sheet.", card_controls_c),
    ("card-stale", "<b>Stale and failing</b> (drawn on A). The picture grays, the line says stale, the error says why.", lambda: card_a(stale=True)),
    ("watch-receipt", "<b>Watch receipt.</b> What Dave set, in plain words: cadence, expiry, what pushes, what wakes him, fire-once rule.", receipt),
    ("approve-sources", "<b>Asks first.</b> A turn the owner didn’t start wants a new source. The card lists the exact addresses.", approve),
    ("push", "<b>The push.</b> Box-written words from the template, no model in the loop. A wake says Dave is looking.", push),
    ("woken-turn", "<b>The woken turn.</b> Dave gets what changed since the last run and updates the card.", woken),
    ("tasks-a-section", "<b>Tasks A · a Watching section.</b> Above Upcoming, with a Watching chip. Each row: chat, cadence, expiry, today’s pushes, time left, pause.", tasks_a),
    ("tasks-b-tab", "<b>Tasks B · its own tab.</b> Standing · Upcoming · Watching. Ended watches linger a day with Again.", tasks_b),
    ("tasks-c-running", "<b>Tasks C · one Running now card.</b> Compact rows in a single card at the top. Quietest, least detail.", tasks_c),
]


def page() -> str:
    cols = "".join(
        f'<div><p class="cap">{cap}</p><div class="phone" id="{sid}" data-theme="dark">{fn()}</div></div>'
        for sid, cap, fn in SCREENS
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Widgets</title>'
        f'<link rel="stylesheet" href="tokens.css"><style>{CSS}{EXTRA}</style></head><body>'
        '<p class="dir">Widgets: refresh with one tap, watches that wake only on change</p>'
        '<p class="dirsub">docs/plans/WIDGETS_PLAN.md. Pick one card layout, one controls layout and one Tasks layout (A, B or C each).'
        ' The stale card, receipt, approval, push and woken turn are drawn once. Made-up details throughout.</p>'
        f'<div class="row">{cols}</div></body></html>'
    )


(HERE / "mock.html").write_text(page())
