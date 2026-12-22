"""Builds the task-attachments mock (an Attachments area and a task pad for standing tasks)
over the real tokens (tokens.css). `render.js` screenshots each phone. Every detail is made up."""

from pathlib import Path

HERE = Path(__file__).parent

# The shared chrome is copied from ../future-tasks/gen.py so the two mocks read as one app.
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
/* Edit task page, as .ted-* */
.ted { flex: 1; overflow: hidden; padding: 6px 14px 14px; display: flex; flex-direction: column; gap: 10px; }
.ted .inp.ta { min-height: 112px; }
.rows { background: var(--surface); border: 1px solid var(--border); border-radius: 16px; overflow: hidden; }
.trow { display: flex; align-items: center; gap: 11px; min-height: 54px; padding: 9px 12px 9px 14px; }
.trow + .trow { border-top: 1px solid var(--border); }
.ric { width: 28px; height: 28px; border-radius: 9px; background: var(--surface-2); color: var(--text-2); display: grid; place-items: center; flex: none; font-size: 14px; }
.ric.av { background: var(--violet-tint); color: var(--violet-text); font-weight: 700; font-size: 13px; }
.ric.ok { background: var(--green-tint); color: var(--green); }
.ric.teal { background: var(--teal-tint, var(--steel-tint)); color: var(--teal, var(--steel)); }
.rt { font-size: 14.5px; font-weight: 500; white-space: nowrap; }
.rv { flex: 1; text-align: right; font-size: 13.5px; color: var(--text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.rv.ok { color: var(--ok-text); }
.rv small { display: block; font-size: 11.5px; color: var(--text-3); }
.trow.new { background: color-mix(in srgb, var(--steel) 6%, transparent); }
.newdot { font-size: 9.5px; font-weight: 700; letter-spacing: .06em; color: var(--steel-text); background: var(--steel-tint); padding: 1px 6px; border-radius: 999px; margin-left: 6px; }
.tfoot { flex: none; padding: 10px 14px 18px; border-top: 1px solid var(--border); }
.tsave { min-height: 48px; border-radius: 999px; background: var(--steel); color: #0e0f11; font-weight: 600; display: grid; place-items: center; font-size: 15px; }
/* attachment rows */
.att { display: flex; align-items: flex-start; gap: 11px; padding: 11px 6px 11px 12px; }
.att + .att { border-top: 1px solid var(--border); }
.glyph { width: 40px; height: 40px; border-radius: 11px; display: grid; place-items: center; flex: none; font-size: 17px; }
.glyph.doc { background: var(--rose-tint); color: var(--danger-text); }
.glyph.page { background: var(--steel-tint); color: var(--steel-text); }
.glyph.audio { background: var(--violet-tint); color: var(--violet-text); }
.glyph.video { background: var(--amber-tint); color: var(--warn-text); }
.glyph.img { background: var(--green-tint); color: var(--ok-text); }
.am { flex: 1; min-width: 0; }
.an { display: block; font-size: 14px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ak { display: block; font-size: 12px; color: var(--text-3); margin-top: 1px; }
.anote { display: block; font-size: 12.5px; color: var(--text-2); margin-top: 4px; line-height: 1.35; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.when { display: inline-flex; align-items: center; gap: 5px; font-size: 11.5px; margin-top: 6px; padding: 2px 8px; border-radius: 999px; }
.when.start { background: var(--steel-tint); color: var(--steel-text); }
.when.need { background: var(--surface-2); color: var(--text-2); }
.addrow { display: flex; gap: 8px; margin-top: 12px; }
.addb { flex: 1; min-height: 46px; border-radius: 14px; border: 1px dashed color-mix(in srgb, var(--steel) 45%, var(--border)); color: var(--steel-text); display: flex; align-items: center; justify-content: center; gap: 7px; font-size: 14px; font-weight: 500; }
.cnt { font-size: 12px; color: var(--text-3); margin-left: auto; }
/* picker */
.search { min-height: 40px; border-radius: 12px; border: 1px solid var(--border); background: var(--bg); padding: 9px 12px; font-size: 14px; color: var(--text-3); margin: 10px 0 4px; }
.pseg { display: flex; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; }
.pseg span { flex: 1; height: 36px; display: flex; align-items: center; justify-content: center; font-size: 13px; color: var(--text-2); }
.pseg span + span { border-left: 1px solid var(--border); }
.pseg span.on { background: var(--steel-tint); color: var(--text); font-weight: 600; }
.tiles { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }
.tile { position: relative; border-radius: 12px; border: 1px solid var(--border); background: var(--surface-2); height: 104px; padding: 8px; display: flex; flex-direction: column; justify-content: flex-end; overflow: hidden; }
.tile .tg { position: absolute; top: 8px; left: 8px; font-size: 18px; }
.tile .tn { font-size: 11.5px; font-weight: 600; line-height: 1.25; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.tile .tk { font-size: 10.5px; color: var(--text-3); }
.tile.sel { border-color: var(--steel); box-shadow: 0 0 0 1px var(--steel) inset; }
.tile .ck { position: absolute; top: 7px; right: 7px; width: 22px; height: 22px; border-radius: 99px; border: 1.5px solid var(--text-3); }
.tile.sel .ck { background: var(--steel); border-color: var(--steel); color: #0e0f11; display: grid; place-items: center; font-size: 13px; font-weight: 700; }
.tile.off { opacity: .45; }
.tile .fin { position: absolute; top: 8px; left: 30px; font-size: 10px; color: var(--warn-text); }
.tile.photo { background: linear-gradient(160deg, #4a5a6a, #2a3038 60%, #1a1d22); }
.tile.photo2 { background: linear-gradient(160deg, #6a5a42, #3a3026 60%, #1a1d22); }
.tile.vid { background: linear-gradient(160deg, #3d4a5c, #262c36 60%, #15181c); }
.tile.photo .tn, .tile.photo2 .tn, .tile.vid .tn { color: #f0f1f3; }
.tile.photo .tk, .tile.photo2 .tk, .tile.vid .tk { color: #c9ccd1; }
.runh { font-size: 12px; color: var(--text-3); margin: 12px 2px 7px; display: flex; gap: 6px; }
.runh b { color: var(--text-2); font-weight: 600; }
.selbar { display: flex; align-items: center; gap: 10px; margin-top: 14px; }
.selbar span { flex: 1; font-size: 13px; color: var(--text-2); }
.selbar .sbtn { flex: none; padding: 0 22px; }
/* pad preview, as shared-pads screen 7 */
.pad { border: 1px solid var(--border); border-radius: 14px; background: var(--bg); padding: 11px 13px; font-family: var(--font-mono); font-size: 12px; line-height: 1.55; color: var(--text-2); }
.pad b { color: var(--text); font-weight: 600; }
.pad .dim { color: var(--text-3); }
.pmeta { display: flex; justify-content: space-between; font-size: 12px; color: var(--text-3); margin: 8px 2px 0; }
.link { color: var(--steel-text); font-weight: 600; font-size: 14px; }
.copied { display: flex; gap: 8px; align-items: center; font-size: 12px; color: var(--text-3); background: var(--surface-2); border-radius: 10px; padding: 9px 11px; margin-top: 12px; line-height: 1.4; }
/* run chat */
.runmark { display: flex; align-items: center; gap: 10px; color: var(--ok-text); font-size: 11.5px; margin: 2px 4px; }
.runmark::before, .runmark::after { content: ""; flex: 1; height: 1px; background: color-mix(in srgb, var(--green) 40%, transparent); }
.brought { border: 1px solid var(--border); background: var(--surface); border-radius: 14px; padding: 10px 12px; font-size: 13px; color: var(--text-2); }
.brought .bh { font-size: 12px; color: var(--text-3); margin-bottom: 6px; letter-spacing: .02em; }
.chiprow { display: flex; flex-wrap: wrap; gap: 6px; }
.achip { display: inline-flex; align-items: center; gap: 6px; font-size: 12.5px; padding: 4px 10px; border-radius: 999px; background: var(--surface-2); border: 1px solid var(--border); color: var(--text); }
.achip i { font-style: normal; font-size: 11px; color: var(--text-3); }
.achip.padc { border-color: color-mix(in srgb, var(--steel) 40%, var(--border)); }
.steps { display: flex; flex-direction: column; gap: 4px; }
.step { display: flex; gap: 8px; align-items: center; font-size: 13px; color: var(--text-2); }
.step .ok { color: var(--green); }
.ro { font-size: 10px; font-weight: 700; letter-spacing: .05em; color: var(--text-2); background: var(--surface-2); border: 1px solid var(--border); padding: 0 6px; border-radius: 999px; }
.shelfsec { display: flex; align-items: center; gap: 8px; margin: 14px 4px 8px; }
.shelfsec .sec { margin: 0; }
"""

DOC, PAGE, AUD, VID, IMG, PADG = "▤", "◰", "♪", "▶", "▣", "✎"


def sw(on: bool) -> str:
    return f'<span class="sw{" on" if on else ""}"></span>'


def bar(title: str, left: str = "✕", right: str = "") -> str:
    return (
        f'<div class="rbar"><span class="ib">{left}</span><span class="rtitle">{title}</span>'
        f'<span class="ib">{right}</span></div>'
    )


def trow(ic: str, title: str, value: str, *, icls: str = "", vcls: str = "", new: bool = False) -> str:
    tag = '<span class="newdot">NEW</span>' if new else ""
    return (
        f'<div class="trow{" new" if new else ""}"><span class="ric {icls}">{ic}</span>'
        f'<span class="rt">{title}{tag}</span><span class="rv {vcls}">{value}</span>'
        '<span class="chev">›</span></div>'
    )


def att(glyph: str, gcls: str, name: str, kind: str, note: str, start: bool) -> str:
    when = (
        '<span class="when start">◉ Read at start</span>'
        if start
        else '<span class="when need">○ When it needs it</span>'
    )
    return (
        f'<div class="att"><span class="glyph {gcls}">{glyph}</span><span class="am">'
        f'<span class="an">{name}</span><span class="ak">{kind}</span>'
        f'<span class="anote">{note}</span>{when}</span><span class="chev">›</span></div>'
    )


ATTS = [
    (DOC, "doc", "How to make the weekly video", "Document · 1,400 words · 9 KB",
     "Follow these steps in order. Skip a step you can't do and say which.", True),
    (PAGE, "page", "Title card template", "Page · HTML · 14 KB",
     "Use for the opening card. Change only the date and the week's headline.", False),
    (AUD, "audio", "Intro sting", "Track · 0:06 · 240 KB", "Always the first sound.", False),
    (VID, "video", "Dec 13 video, for pacing", "Video · 2:48 · 61 MB",
     "Match this length and cut speed. Don't reuse its clips.", False),
]


def edit_task() -> str:
    return (
        bar("Edit task", "✕", "⋯")
        + '<div class="ted">'
        '<div class="inp">Weekly family video</div>'
        '<div class="inp ta">Make this week\'s family video from the pictures and clips Quorra and Tamsin'
        ' added to the Family album since last Sunday. Follow the how-to guide. Cast it to the'
        ' living room TV when it\'s done.</div>'
        '<div class="rows">'
        + trow("J", "Agent", "Jerv", icls="av")
        + trow("◷", "Schedule", "Sundays · 5:00 PM")
        + trow("✓", "Without asking", "Cast to Living room", icls="ok", vcls="ok")
        + trow("⧉", "Tools", "All but Reminders")
        + trow("⎘", "Attachments", "4 · 1 read at start", new=True)
        + trow(PADG, "Task pad", "On · edited Dec 20", new=True)
        + trow("🔔", "When it finishes", "Tell my phone")
        + "</div>"
        '<p class="note">Attachments and the task pad go to every run. A run reads the ones marked'
        ' <i>Read at start</i> first, and opens the rest only when it needs them.</p>'
        "</div>"
        '<div class="tfoot"><div class="tsave">Save changes</div></div>'
    )


def under(fn) -> str:
    """The Edit task page dimmed under a sheet."""
    return '<div style="position:absolute;inset:0;display:flex;flex-direction:column">' + fn() + "</div>"


def attachments_sheet() -> str:
    rows = "".join(att(*a) for a in ATTS)
    return (
        under(edit_task)
        + '<div class="scrim"></div><div class="sheet" style="top:96px">'
        '<div class="grab"></div><div class="sh"><span class="sht">Attachments</span>'
        '<span class="cnt">4 of 10</span></div>'
        '<p class="shs">Weekly family video · every run gets these, read only</p>'
        f'<div class="grp">{rows}</div>'
        '<div class="addrow"><span class="addb">⇪ Upload a file</span>'
        '<span class="addb">▦ From Artifacts</span></div>'
        '<p class="note">Each one is a copy, fixed when you add it. Replace one to change it. Notes'
        ' that change from week to week belong in the task pad.</p>'
        "</div>"
    )


def tile(name: str, kind: str, glyph: str = "", cls: str = "", sel: bool = False, final: bool = False) -> str:
    ck = '<span class="ck">✓</span>' if sel else '<span class="ck"></span>'
    fin = '<span class="fin">★</span>' if final else ""
    g = f'<span class="tg">{glyph}</span>' if glyph else ""
    return (
        f'<div class="tile {cls}{" sel" if sel else ""}">{g}{fin}{ck}'
        f'<span class="tn">{name}</span><span class="tk">{kind}</span></div>'
    )


def picker() -> str:
    return (
        under(edit_task)
        + '<div class="scrim"></div><div class="sheet" style="top:70px">'
        '<div class="grab"></div><div class="sh"><span class="sht">Add from Artifacts</span>'
        '<span class="ib" style="width:auto">✕</span></div>'
        '<div class="pseg"><span class="on">This task\'s runs</span><span>Kept · 6</span><span>All chats</span></div>'
        '<div class="search">Search names and notes</div>'
        '<div class="runh"><b>Dec 20 run</b> · Weekly family video</div>'
        '<div class="tiles">'
        + tile("Dec 20 video", "Video · 2:51", cls="vid", final=True)
        + tile("Title card · Dec 20", "Page", PAGE, sel=True)
        + tile("Cover still", "Picture", cls="photo")
        + "</div>"
        '<div class="runh"><b>Dec 13 run</b> · Weekly family video</div>'
        '<div class="tiles">'
        + tile("Dec 13 video", "Video · 2:48", cls="vid", sel=True, final=True)
        + tile("Shot list", "Document", DOC)
        + tile("Beach, Quorra", "Picture", cls="photo2")
        + "</div>"
        '<p class="note">From <i>All chats</i>, a file from a health, finance or location chat shows'
        ' dimmed: a Jerv task can\'t read it.</p>'
        '<div class="selbar"><span>2 picked · copied when you add them</span>'
        '<span class="sbtn save">Add 2</span></div>'
        "</div>"
    )


def detail() -> str:
    return (
        under(edit_task)
        + '<div class="scrim"></div><div class="sheet" style="top:64px">'
        '<div class="grab"></div><div class="hero" style="padding:4px 0 6px">'
        f'<span class="glyph doc">{DOC}</span><div><div class="ht">How to make the weekly video</div>'
        '<div class="hs">Document · 1,400 words · 9 KB · <span class="link" style="font-size:12px">Open</span></div></div></div>'
        '<div class="lab">Name</div><div class="inp">How to make the weekly video</div>'
        '<div class="lab">Note for Jerv</div>'
        '<div class="inp ta" style="min-height:64px">Follow these steps in order. Skip a step you can\'t do'
        ' and say which.</div>'
        '<div class="lab">When Jerv reads it</div>'
        '<div class="opts"><span class="opt on">Read at start</span><span class="opt">When it needs it</span></div>'
        '<p class="note" style="margin:6px 2px 0">Read at start puts its first 2,000 tokens in the run\'s'
        ' brief (this one fits whole). Bigger files and anything that isn\'t text are only named, and'
        ' Jerv opens them by name.</p>'
        '<div class="copied">⎘<span>Uploaded Dec 14 from your phone. Fixed copy: deleting the chat it'
        ' came from never touches it.</span></div>'
        '<div class="sfoot"><span class="sbtn del">Remove</span><span class="sbtn">Replace…</span>'
        '<span class="sbtn save">Save</span></div>'
        "</div>"
    )


def pad_sheet() -> str:
    return (
        under(edit_task)
        + '<div class="scrim"></div><div class="sheet" style="top:150px">'
        '<div class="grab"></div><div class="sh"><span class="sht">Task pad</span></div>'
        '<p class="shs">One pad that carries over from run to run</p>'
        '<div class="grp"><div class="it"><div class="meta"><b>Give this task a pad</b>'
        '<small>Each run reads it at the start and keeps it up. Off: runs get no pad tools.</small></div>'
        + sw(True)
        + "</div></div>"
        '<div class="lab">What\'s on it</div>'
        '<div class="pad"><b># Weekly family video</b><br>'
        '<span class="dim">## Done</span><br>- Dec 20: 41 clips, 2:51, cast 5:24 PM<br>'
        '- Dec 13: 36 clips, 2:48<br><span class="dim">## Next time</span><br>'
        '- Tamsin asked for the dog clip first<br>- Album sync was 2 h late; check at 5</div>'
        '<div class="pmeta"><span>v14 · edited by the Dec 20 run</span><span>612 B of 64 KB</span></div>'
        '<div class="sfoot"><span class="sbtn">History</span><span class="sbtn save">View pad ›</span></div>'
        '<p class="note">Only this task\'s runs can use it. It isn\'t one of your 12 shared pads, and'
        ' it goes when the task is deleted.</p>'
        "</div>"
    )


def run_chat() -> str:
    return (
        '<div class="cbar"><span class="back">‹</span><span class="ttl">Weekly family video · Dec 27</span>'
        '<span class="ag jerv">Jerv</span></div>'
        '<div class="chat">'
        '<div class="runmark"><span>Task run · Sun 5:00 PM</span></div>'
        '<div class="brought"><div class="bh">BROUGHT FROM THE TASK</div><div class="chiprow">'
        f'<span class="achip">{DOC} How to make the weekly video <i>read</i></span>'
        f'<span class="achip">{PAGE} Title card template</span>'
        f'<span class="achip">{AUD} Intro sting</span>'
        f'<span class="achip">{VID} Dec 13 video</span>'
        f'<span class="achip padc">{PADG} Task pad <i>read</i></span>'
        "</div></div>"
        '<div class="steps">'
        '<div class="step"><span class="ok">✓</span>Read the pad: Tamsin wants the dog clip first</div>'
        '<div class="step"><span class="ok">✓</span>Found 38 new items in Family</div>'
        '<div class="step"><span class="ok">✓</span>Step 3 of the guide: filled the title card template</div>'
        '<div class="step"><span class="ok">✓</span>Opened Dec 13 video for pacing (frames only)</div>'
        '<div class="step"><span class="ok">✓</span>Rendered 2:46 with the intro sting</div>'
        '<div class="step"><span class="ok">✓</span>Cast to Living room · added a line to the pad</div>'
        "</div>"
        '<div class="reply">This week\'s video is on the living room TV: 38 clips, 2:46, the dog clip'
        ' first as Tamsin asked. I skipped step 6 (captions) because the speech model was busy, and'
        ' noted it on the pad for next week.</div>'
        "</div>"
        '<div class="omni"><div class="ph">Reply to this run…</div></div>'
    )


def shelf_tile(name: str, kind: str, glyph: str = "", cls: str = "", ro: bool = False) -> str:
    g = f'<span class="tg">{glyph}</span>' if glyph else ""
    r = '<span class="ck" style="border:none;width:auto;height:auto"><span class="ro">READ ONLY</span></span>' if ro else ""
    return f'<div class="tile {cls}">{g}{r}<span class="tn">{name}</span><span class="tk">{kind}</span></div>'


def run_shelf() -> str:
    return (
        '<div class="pbar"><span class="back">‹</span><span class="ttl">Weekly family video · Dec 27</span></div>'
        '<div class="tabs"><span class="tab on">Artifacts <span class="n">7</span></span>'
        '<span class="tab">Settings</span><span class="tab">Sub agents</span></div>'
        '<div class="pbody">'
        '<div class="shelfsec"><span class="sec">This run made</span></div>'
        '<div class="tiles">'
        + shelf_tile("Dec 27 video", "Video · 2:46", cls="vid")
        + shelf_tile("Title card · Dec 27", "Page", PAGE)
        + shelf_tile("Cover still", "Picture", cls="photo")
        + "</div>"
        '<div class="shelfsec"><span class="sec">From the task</span><span class="cnt">opens in Edit task ›</span></div>'
        '<div class="tiles">'
        + shelf_tile("How to make the weekly video", "Document", DOC, ro=True)
        + shelf_tile("Title card template", "Page", PAGE, ro=True)
        + shelf_tile("Intro sting", "Track · 0:06", AUD, ro=True)
        + shelf_tile("Dec 13 video, for pacing", "Video · 2:48", cls="vid", ro=True)
        + shelf_tile("Task pad", "v15 · this run edited it", PADG, ro=True)
        + "</div>"
        '<p class="note">A run can read these but never change them. What it makes from a template'
        ' is its own artifact, up top. Long-press one here for <i>Add to the task</i> to make it an'
        ' attachment for next time.</p>'
        "</div>"
    )


SCREENS = [
    ("a-edit-task", "dark", "<b>Edit task.</b> Two new summary rows after Tools: <i>Attachments</i> (how many, how many are read at start) and <i>Task pad</i> (on or off, last edit).", edit_task),
    ("a-edit-task-light", "light", "<b>Edit task, light theme.</b>", edit_task),
    ("b-attachments", "dark", "<b>Attachments sheet.</b> Each file with its kind, size, your note to Jerv and when Jerv reads it. Upload from the phone, or pick from Artifacts. Up to 10.", attachments_sheet),
    ("c-picker", "dark", "<b>Add from Artifacts.</b> Opens on this task's own runs, so last week's finished video or title card is one tap. Kept and All chats beside it.", picker),
    ("d-attachment", "dark", "<b>One attachment.</b> Name, the note Jerv sees, Read at start or When it needs it, where the copy came from, Replace and Remove.", detail),
    ("e-task-pad", "dark", "<b>Task pad.</b> Off by default. On, every run reads it first and keeps it up. Its last lines, version and History, and View pad opens the pad screen.", pad_sheet),
    ("f-run-chat", "dark", "<b>The run's chat.</b> A strip under the task-run marker says what the run brought. Jerv's steps show which it opened and when.", run_chat),
    ("g-run-shelf", "dark", "<b>The run's Artifacts.</b> What the run made, then <i>From the task</i>, read only. Long-press a run's file for <i>Add to the task</i>.", run_shelf),
]


def page() -> str:
    cols = "".join(
        f'<div><p class="cap">{cap}</p><div class="phone" id="{sid}" data-theme="{theme}">{fn()}</div></div>'
        for sid, theme, cap, fn in SCREENS
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>Task attachments and task pad</title>'
        f'<link rel="stylesheet" href="tokens.css"><style>{CSS}</style></head><body>'
        '<p class="dir">Standing tasks: attachments and a task pad</p>'
        '<p class="dirsub">docs/proposed/TASK_ATTACHMENTS_PLAN.md. Tasks made on the Tasks page only, not'
        ' future tasks a chat books. Made-up details throughout.</p>'
        f'<div class="row">{cols}</div></body></html>'
    )


(HERE / "mock.html").write_text(page())
