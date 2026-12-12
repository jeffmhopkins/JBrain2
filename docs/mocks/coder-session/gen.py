"""Builds the three Coder-session mock directions as static HTML pages (four phones each)."""
import pathlib

OUT = pathlib.Path(__file__).parent

IC = {
    "code": '<svg class="i" viewBox="0 0 24 24"><path d="M8 7l-5 5 5 5M16 7l5 5-5 5"/></svg>',
    "file": '<svg class="i" viewBox="0 0 24 24"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/></svg>',
    "run": '<svg class="i" viewBox="0 0 24 24"><path d="M4 17l6-6-6-6"/><path d="M12 19h8"/></svg>',
    "edit": '<svg class="i" viewBox="0 0 24 24"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>',
    "chat": '<svg class="i" viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>',
    "eye": '<svg class="i" viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg>',
    "plus": '<svg class="i" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    "search": '<svg class="i" viewBox="0 0 24 24"><circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/></svg>',
    "flask": '<svg class="i" viewBox="0 0 24 24"><path d="M9 3h6M10 3v6L4 19a1.5 1.5 0 0 0 1.3 2h13.4A1.5 1.5 0 0 0 20 19l-6-10V3"/></svg>',
    "back": '<svg class="i" viewBox="0 0 24 24"><path d="M15 5l-7 7 7 7"/></svg>',
    "chats": '<svg class="i" viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
}

MODES = [
    ("off", "Off", "Model only. Nothing the sandbox asks for leaves the box."),
    ("code", "Code", "Git hosts and package registries (GitHub, PyPI, npm, crates.io, Go). The default."),
    ("web", "Web", "Any public site."),
]
MODE_NAME = {k: n for k, n, _ in MODES}

SESSIONS = [  # owner/repo, host, branch, state, mode, line, when
    ("acme/widgets", "github.com", "main", "run", "code", "Edited 2 files", "now"),
    ("orbit-labs/tidepool", "github.com", "fix/flaky-retry", "start", "off", "Cloning…", "0:18"),
    ("fernhollow/gardenlog", "gitlab.com", "main", "stop", "web", "14 turns", "Yesterday"),
    ("lumen-press/static-site", "codeberg.org", "dev", "lost", "code", "The sandbox stopped answering", "Mon"),
]
STATE = {"run": "running", "start": "starting", "stop": "stopped", "lost": "lost"}
STATE_T = {"run": "ok-t", "start": "warn-t", "stop": "dim3", "lost": "bad-t"}

HELD = {
    "busy": "Waiting for the model",
    "update": "Waiting for the box update to finish",
    "reattach": "Reconnecting",
}


def mbadge(m):
    return f'<span class="badge m-{m}">{MODE_NAME[m]}</span>'


def sdot(s):
    return f'<span class="dot {s}"></span>'


def page(name, title, sub, screens, script=""):
    cols = "".join(f'<div><p class="cap">{cap}</p>{html}</div>' for cap, html in screens)
    (OUT / f"{name}.html").write_text(f'''<!doctype html><html data-theme="dark"><head><meta charset="utf-8">
<title>{title}</title><link rel="stylesheet" href="shared.css"><link rel="stylesheet" href="coder.css"></head>
<body><p class="dir">{title}</p><p class="dirsub">{sub}</p><div class="row4">{cols}</div>
<script>{JS}{script}</script></body></html>''')


def top(title, right="", back="‹ Back"):
    return f'<div class="topbar"><button class="back">{back}</button><span class="ttl">{title}</span>{right}</div>'


def demo(pairs):
    return '<div class="demo"><span>Try:</span>' + "".join(
        f'<button onclick="{js}">{label}</button>' for label, js in pairs) + "</div>"


# ---------------- shared pieces ----------------
def new_form(model_html, mode_html, start_label="Start session"):
    return f'''<div class="field"><span class="k">Repository</span>
<div class="in focus"><span class="dim3">https://</span>github.com/acme/widgets</div>
<span class="hint">Public https repos only: nothing private, no token.</span></div>
<div class="field"><span class="k">Branch</span><div class="in">main</div></div>
{model_html}
{mode_html}
<div class="residual">⚠ Don’t paste secrets here — the sandbox is untrusted.</div>
<button class="btn pri block">{start_label}</button>'''


MODEL_RO = '''<div class="field"><span class="k">Model</span>
<div class="in ro">Flash-Next <span class="dim3">· on box · pooled engine</span><span style="flex:1"></span><span class="micro dim3">read-only</span></div>
<span class="hint">Every live Coder session shares one model. orbit-labs/tidepool already holds Flash-Next.</span></div>'''


def mode_segs(cls="", on="code"):
    btns = "".join(f'<button class="{"on" if k == on else ""}" data-m="{k}">{n}</button>' for k, n, _ in MODES)
    return f'<div class="segs {cls}" data-mode>{btns}</div>'


def mode_seg_field(on="code"):
    return f'''<div class="field"><span class="k">Network</span>{mode_segs("", on)}
<span class="modeline" data-modeline>{dict((k, d) for k, _, d in MODES)[on]}</span></div>'''


def mode_opts(on="code", note=True):
    rows = "".join(
        f'<div class="opt {"on" if k == on else ""}" data-opt="{k}"><span class="rd"></span><span class="tx"><b>{n}</b><span>{d}</span></span></div>'
        for k, n, d in MODES)
    extra = '<p class="micro dim3">Narrowing cuts open downloads at once. Only Off keeps data in.</p>' if note else ""
    return f'<div class="field" data-opts><span class="k">Network</span>{rows}</div>{extra}'


PLAN = [
    ("done", "Find where fetch_batch swallows timeouts", "completed"),
    ("done", "Replace the bare retry with capped backoff", "completed"),
    ("doing", "Add a test for the timeout path", "in progress"),
    ("todo", "Run the whole suite", "pending"),
]


def plan_card():
    rows = "".join(
        f'<div class="pi {s}"><span class="bx">{"✓" if s == "done" else ""}</span><span>{t}</span><span class="st">{st}</span></div>'
        for s, t, st in PLAN)
    return f'<div class="plan"><div class="ph"><b>Plan</b><span>2 of 4 done</span></div>{rows}</div>'


DIFF = [
    ("h", "@@ -41,9 +41,13 @@ def fetch_batch(urls, session):"),
    ("-", 42, "    while True:"),
    ("+", 42, "    for attempt in range(MAX_ATTEMPTS):"),
    (" ", 44, "            return session.get_many(urls, timeout=5)"),
    (" ", 45, "        except Timeout:"),
    ("-", 46, "            continue"),
    ("+", 46, "            if attempt == MAX_ATTEMPTS - 1:"),
    ("+", 47, "                raise"),
    ("+", 48, "            time.sleep(min(delay, 8.0))"),
    ("+", 49, "            delay *= 2"),
]


def diff_view():
    lines = []
    for d in DIFF:
        if d[0] == "h":
            lines.append(f'<div class="hunk">{d[1]}</div>')
            continue
        k, n, t = d
        cls = {"+": "a", "-": "d", " ": ""}[k]
        lines.append(f'<div class="ln {cls}"><i>{n}</i><b>{k.strip()}</b>{t.replace("<", "&lt;")}</div>')
    return f'<div class="diff">{"".join(lines)}</div>'


def step(ic, lab, arg, cnt, kids="", open_=False, mk=True):
    car = '<span class="car">›</span>'
    head = (f'<div class="srw" onclick="this.parentNode.classList.toggle(\'open\')"><span class="ic">{IC[ic]}</span>'
            f'<span class="lab">{lab}</span><span class="arg">{arg}</span>{"<span class=mk></span>" if mk else ""}<span class="cnt">{cnt}</span>{car}</div>')
    if not kids:
        return f'<div class="grp">{head}</div>'
    return f'<div class="grp{" open" if open_ else ""}">{head}<div class="kids">{kids}</div></div>'


def kid(path, counts, body="", open_=False):
    return (f'<div class="kid grp{" open" if open_ else ""}"><div class="srw" onclick="this.parentNode.classList.toggle(\'open\')">'
            f'<span class="lab">{path}</span><span class="arg"></span><span class="cnt">{counts}</span><span class="car">›</span></div>{body}</div>')


def worked():
    reads = "".join(kid(p, "") for p in ["src/widgets/fetch.py", "src/widgets/retry.py", "tests/test_fetch.py", "pyproject.toml"])
    runs = "".join(kid(c, r) for c, r in [("rg -n \"except Timeout\" src", "2 hits"), ("pytest -q tests/test_fetch.py", "6 passed"), ("python -m mypy src/widgets", "ok")])
    edits = (kid("src/widgets/fetch.py", '<span class="add">+5</span> <span class="del">−2</span>', diff_view(), True)
             + kid("tests/test_fetch.py", '<span class="add">+24</span> <span class="del">−0</span>'))
    return f'''<div class="steps">
{step("file", "Read 4 files", "fetch.py, retry.py, …", "ok", reads)}
{step("run", "Ran 3 commands", "rg, pytest, mypy", "ok", runs)}
{step("edit", "Edited 2 files", "fetch.py, test_fetch.py", "+29 −2", edits, True)}
</div>'''


def chat_stream():
    return f'''<div class="umsg"><code>fetch_batch</code> swallows timeouts and retries forever. Give it a capped exponential backoff and a test for the timeout path.</div>
{plan_card()}
<div class="ai">
<div class="astrip"><span class="chip think">✦ Thought 31s</span><span class="chip work on">⚙ Worked <span class="n">· 9 steps</span></span></div>
{worked()}
<p><code>fetch_batch</code> now gives up after five tries, doubling the wait from 0.5 s to at most 8 s, and re-raises the last <code>Timeout</code> so callers see it. Next, a test that forces three timeouts and then a success<span class="cur">▍</span></p>
</div>'''


def held(reason="busy", t="0:42"):
    return f'<div class="held" data-held><span class="hr"></span><span class="why"><b style="font-weight:500" data-why>{HELD[reason]}</b> · <span data-t>{t}</span></span><span class="sub">turn held, not hung</span></div>'


def composer(extra_left="", disabled=False):
    if disabled:
        return '<div class="comp"><div class="in">Start the session to send…</div></div>'
    return f'''<div class="comp"><div class="in">Tell the coder…</div>
<div class="ft"><span class="meter"><span class="bar"><i></i></span>36k / 128k</span>{extra_left}<button class="stopb">Stop</button></div></div>'''


TERM = '''<span class="d">sandbox · gVisor · acme/widgets @ main · network: Code</span>
<span class="pr">coder@widgets</span>:<span class="d">~/widgets</span>$ git status --short
 M src/widgets/fetch.py
 M tests/test_fetch.py
<span class="pr">coder@widgets</span>:<span class="d">~/widgets</span>$ pytest -q tests/
........<span class="r">F</span>...
<span class="r">FAILED</span> tests/test_fetch.py::test_gives_up_after_five
  assert calls == 5   (got 4)
<span class="r">1 failed</span>, <span class="g">11 passed</span> in 2.31s
<span class="pr">coder@widgets</span>:<span class="d">~/widgets</span>$ git diff --stat
 src/widgets/fetch.py | 7 <span class="g">+++++</span><span class="r">--</span>
 tests/test_fetch.py  | 24 <span class="g">++++++++++++++++++++++++</span>
 2 files changed, 29 insertions(+), 2 deletions(-)
<span class="pr">coder@widgets</span>:<span class="d">~/widgets</span>$ <span class="cu"> </span>'''


def terminal():
    keys = "".join(f'<button class="key{" on" if k == "ctrl" else ""}">{k}</button>' for k in ["esc", "tab", "ctrl", "alt", "←", "↑", "↓", "→"])
    return f'<div class="term">{TERM}</div><div class="keys">{keys}</div>'


def menu_items(stopped=False):
    first = ('<button onclick="setSt(this,\'\')"><span>Start again</span><small>Same disk, same branch</small></button>' if stopped
             else '<button onclick="setSt(this,\'stopped\')"><span>Stop</span><small>Ends the sandbox; the disk is kept</small></button>')
    return f'''<button><span>Download changes</span><small>git bundle + patch against the clone</small></button>
{first}<hr><button class="danger" onclick="setSt(this,\'confirm\')"><span>Delete…</span><small>Erases the session’s disk</small></button>'''


CONFIRM_BODY = '''<h4>Delete acme/widgets · main?</h4>
<p class="sm dim">This erases the session’s disk: the clone and every change you haven’t downloaded. It can’t be undone.</p>
<button class="btn block">Download changes first</button>
<div class="row2"><button class="btn" onclick="setSt(this,'')">Cancel</button><button class="btn danger">Delete</button></div>'''


def stopped_block():
    return '''<div class="stopped"><span class="sm"><span class="dot stop"></span> Stopped · the disk is kept</span>
<p class="micro dim3">The clone and its changes are still here. Starting again boots a fresh sandbox on the same disk.</p>
<button class="btn pri" onclick="setSt(this,'')">Start again</button></div>'''


JS = r'''
function ph(el){return el.closest('.phone');}
function setSt(el,st){const p=ph(el);p.dataset.st=st;applySt(p);}
function toggleSt(el,k){const p=ph(el);const s=(p.dataset.st||'').split(' ').filter(Boolean);const i=s.indexOf(k);if(i<0)s.push(k);else s.splice(i,1);p.dataset.st=s.join(' ');applySt(p);}
function applySt(p){const s=(p.dataset.st||'').split(' ');p.querySelectorAll('.layer').forEach(l=>{l.style.display=l.dataset.l.split(' ').some(k=>s.includes(k))?'block':'none';});
 p.querySelectorAll('[data-hide]').forEach(l=>{if(l.dataset.o===undefined)l.dataset.o=l.style.display;l.style.display=l.dataset.hide.split(' ').some(k=>s.includes(k))?'none':l.dataset.o;});}
function setTab(el,t){const p=ph(el);p.querySelectorAll('[data-tab]').forEach(b=>b.classList.toggle('on',b.dataset.tab===t));p.querySelectorAll('.pane').forEach(x=>x.classList.toggle('on',x.dataset.pane===t));}
const MODES={off:['Off','m-off','Model only. Nothing the sandbox asks for leaves the box.'],code:['Code','m-code','Git hosts and package registries (GitHub, PyPI, npm, crates.io, Go). The default.'],web:['Web','m-web','Any public site.']};
function setMode(p,m){p.querySelectorAll('[data-mode] button').forEach(b=>b.classList.toggle('on',b.dataset.m===m));
 p.querySelectorAll('[data-opt]').forEach(o=>o.classList.toggle('on',o.dataset.opt===m));
 p.querySelectorAll('[data-modeline]').forEach(x=>x.textContent=MODES[m][2]);
 p.querySelectorAll('[data-mchip]').forEach(c=>{c.className='mchip '+MODES[m][1];c.querySelector('b').textContent=MODES[m][0];});}
document.addEventListener('click',e=>{const b=e.target.closest('[data-mode] button');if(b){setMode(ph(b),b.dataset.m);return;}
 const o=e.target.closest('[data-opt]');if(o){setMode(ph(o),o.dataset.opt);return;}
 const s=e.target.closest('.segs:not([data-mode]) button');if(s&&!s.dataset.tab){s.parentNode.querySelectorAll('button').forEach(x=>x.classList.toggle('on',x===s));}});
function setHeld(el,r){const p=ph(el);const w={busy:'Waiting for the model',update:'Waiting for the box update to finish',reattach:'Reconnecting'};p.querySelector('[data-why]').textContent=w[r];}
let secs=42;setInterval(()=>{secs++;document.querySelectorAll('[data-t]').forEach(x=>x.textContent=Math.floor(secs/60)+':'+String(secs%60).padStart(2,'0'));},1000);
document.querySelectorAll('.phone').forEach(applySt);
'''

HELD_DEMO = [("Held: model", "setHeld(document.getElementById(ID),'busy')"),
             ("Held: box update", "setHeld(document.getElementById(ID),'update')"),
             ("Held: reconnecting", "setHeld(document.getElementById(ID),'reattach')")]


def held_demo(pid):
    return demo([(lab, js.replace("ID", f"'{pid}'").replace("'", "&#39;")) for lab, js in HELD_DEMO])


def state_demo(pid, pairs):
    return demo([(lab, f"setSt(document.getElementById(&#39;{pid}&#39;).firstChild,&#39;{st}&#39;)") for lab, st in pairs])


# ---------------- A: own screen, two tabs ----------------
def a_list(dim=False):
    rows = ""
    for i, (r, h, b, s, m, line, when) in enumerate(SESSIONS):
        right = (f'<span class="micro dim3">{when}</span>' + ('<span class="livedots"><i></i><i></i><i></i></span>' if s == "run" else "")
                 if s in ("run", "start") else '<button class="sbtn">Start again</button>')
        rows += f'''<div class="srow{" on" if i == 0 and not dim else ""}"><span class="glyph sm">{IC["code"]}</span>
<div class="tx"><span class="t1">{r} <span class="br">@ {b}</span></span>
<span class="t2">{sdot(s)}<span class="{STATE_T[s]}">{STATE[s]}</span>·{mbadge(m)}<span style="overflow:hidden;text-overflow:ellipsis">{line}</span></span></div>
<div class="right">{right}</div></div>'''
    return f'''{top("Coder")}
<div style="padding:12px 14px 0"><div class="segs"><button class="on">Today</button><button>Older</button><button>Archived</button></div></div>
<div class="body"><div class="card" style="padding:0;overflow:hidden">{rows}</div>
<p class="micro dim3">Each session is its own gVisor sandbox with its own disk. Up to 3 run at once.</p></div>
<div style="padding:12px 14px 18px;border-top:1px solid var(--border);background:var(--surface)"><button class="btn pri block">+ New session</button></div>'''


def a_session(pid, tab, st="", layers=""):
    hdr = f'''<div class="hdr"><button class="ib">{IC["back"]}</button>
<span class="ttl2">{sdot("run")}<span>acme/widgets</span><span class="br">· main</span></span>
<span class="mchip m-code" data-mchip onclick="toggleSt(this,'net')">{IC["code"].replace('class="i"', 'class="i" style="width:12px;height:12px"')}<b>Code</b> ▾</span>
<button class="ib" onclick="toggleSt(this,'menu')">⋯</button></div>
<div class="tabs"><button data-tab="chat" class="{"on" if tab == "chat" else ""}" onclick="setTab(this,'chat')">{IC["chat"]}Chat</button>
<button data-tab="term" class="{"on" if tab == "term" else ""}" onclick="setTab(this,'term')">{IC["run"]}Terminal</button>
<button class="ghost">{IC["eye"]}Preview</button></div>'''
    net = f'''<div class="layer" data-l="net"><div class="scrim" onclick="toggleSt(this,'net')"></div>
<div class="sheet" style="top:auto"><span class="grab"></span><h4>Network for this session</h4>{mode_opts()}<button class="btn block" onclick="toggleSt(this,'net')">Done</button></div></div>'''
    menu = f'<div class="layer" data-l="menu"><div class="menu" style="top:46px;right:8px">{menu_items()}</div></div>'
    conf = f'<div class="layer" data-l="confirm"><div class="scrim"></div><div class="sheet confirm"><span class="grab"></span>{CONFIRM_BODY}</div></div>'
    chat = f'''<div class="pane{" on" if tab == "chat" else ""}" data-pane="chat"><div class="chat" data-hide="stopped">{chat_stream()}</div>
<div class="layer" data-l="stopped" style="flex:1">{stopped_block()}</div>
<span data-hide="stopped">{held()}</span><span data-hide="stopped">{composer()}</span><span class="layer" data-l="stopped">{composer(disabled=True)}</span></div>'''
    term = f'''<div class="pane{" on" if tab == "term" else ""}" data-pane="term"><div data-hide="stopped" style="display:flex;flex-direction:column;flex:1;min-height:0">{terminal()}</div>
<div class="layer" data-l="stopped">{stopped_block()}</div></div>'''
    return f'<div class="phone" id="{pid}" data-st="{st}">{hdr}{chat}{term}{net}{menu}{conf}</div>'


def dir_a():
    lst = f'<div class="phone">{a_list()}</div>'
    new = f'''<div class="phone">{a_list(True)}<div class="scrim"></div>
<div class="sheet"><span class="grab"></span><h4>New Coder session</h4>
{new_form(MODEL_RO, mode_seg_field())}</div></div>'''
    live = a_session("a3", "chat") + held_demo("a3") + demo([("Open the Code chip", "toggleSt(document.getElementById(&#39;a3&#39;).firstChild,&#39;net&#39;)")])
    term = a_session("a4", "term", "menu") + state_demo("a4", [("⋯ menu", "menu"), ("Delete confirm", "confirm"), ("Stopped", "stopped"), ("Close", "")])
    page("a-own-screen", "A · Own screen, two tabs",
         "The launcher’s Code tile opens a Coder list (it replaces jcode’s launcher, keeping its Today / Older / Archived buckets). A session is a full-screen overlay: one slim header (repo · branch, state dot, the network chip, ⋯), then compact tabs Chat | Terminal (| Preview). The network mode is a header chip that opens a small sheet; the chat is jerv’s surface and composer.",
         [("Coder list, from the launcher’s Code tile", lst),
          ("New session: a bottom sheet over the list", new),
          ("Session · Chat: plan, Worked rows, the diff, a held turn", live),
          ("Session · Terminal with the ⋯ menu open", term)])


# ---------------- B: cockpit strip ----------------
def b_list(dim=False):
    cards = ""
    for i, (r, h, b, s, m, line, when) in enumerate(SESSIONS):
        act = ('<button class="sbtn">Start again</button>' if s in ("stop", "lost") else
               '<span class="livedots"><i></i><i></i><i></i></span>' if s == "run" else '<span class="micro warn-t">cloning…</span>')
        cards += f'''<div class="card" style="padding:11px 12px;display:flex;flex-direction:column;gap:7px;{"border-color:var(--steel)" if i == 0 and not dim else ""}">
<div style="display:flex;gap:10px;align-items:center"><span class="glyph sm">{IC["code"]}</span><div style="flex:1;min-width:0"><p class="bd" style="font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{r}</p><p class="micro dim3">{h} · {b}</p></div>{act}</div>
<div style="display:flex;gap:8px;align-items:center" class="micro">{sdot(s)}<span class="{STATE_T[s]}">{STATE[s]}</span>{mbadge(m)}<span class="dim3" style="flex:1;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{line}</span><span class="dim3">{when}</span></div></div>'''
    return f'''{top("Coder", '<button class="btn pri" style="min-height:36px;padding:0 12px">+ New</button>')}
<div class="body">
<div style="display:flex;gap:8px" class="micro"><span class="badge n">Live 2 of 3</span><span class="badge n">Model · Flash-Next</span><span class="badge n">Disk 9 / 60 GB</span></div>
{cards}</div>'''


def b_session(pid, tab, st=""):
    hdr = f'''<div class="hdr"><button class="ib">{IC["back"]}</button><span class="ttl2"><span>acme/widgets</span><span class="br">· main</span></span><button class="ib" onclick="toggleSt(this,'menu')">⋯</button></div>
<div class="strip2"><div class="l1"><span data-hide="stopped" style="display:contents">{sdot("run")}<span class="ok-t">Running</span></span><span class="layer" data-l="stopped">{sdot("stop")} <span class="dim3">Stopped</span></span><span class="dim3">·</span><span>Flash-Next</span><span style="flex:1"></span>{mode_segs("mini")}</div>
<span class="modeline" data-modeline>{MODES[1][2]}</span></div>'''
    sw = f'''<div style="padding:6px 10px 0;background:var(--surface-composer);border-top:1px solid var(--border)"><div class="segs">
<button data-tab="chat" class="{"on" if tab == "chat" else ""}" onclick="setTab(this,'chat')">Chat</button>
<button data-tab="term" class="{"on" if tab == "term" else ""}" onclick="setTab(this,'term')">Terminal</button><button style="color:var(--text-3)">Preview</button></div></div>'''
    chat = f'''<div class="pane{" on" if tab == "chat" else ""}" data-pane="chat"><div class="chat" data-hide="stopped">{chat_stream()}</div><div class="layer" data-l="stopped" style="flex:1">{stopped_block()}</div><span data-hide="stopped">{held()}</span>{sw}<span data-hide="stopped">{composer()}</span><span class="layer" data-l="stopped">{composer(disabled=True)}</span></div>'''
    term = f'''<div class="pane{" on" if tab == "term" else ""}" data-pane="term"><div data-hide="stopped" style="display:flex;flex-direction:column;flex:1;min-height:0"><div class="term">{TERM}</div></div><div class="layer" data-l="stopped" style="flex:1">{stopped_block()}</div>{sw}
<div class="keys">{"".join(f'<button class="key">{k}</button>' for k in ["esc", "tab", "ctrl", "alt", "←", "↑", "↓", "→"])}</div></div>'''
    sheet_menu = f'''<div class="layer" data-l="menu"><div class="scrim" onclick="setSt(this,'')"></div><div class="sheet" style="gap:4px"><span class="grab"></span>
<p class="micro dim3" style="padding:2px 10px 4px">acme/widgets · main · sandbox 2.1 GB of 20 GB</p><div class="menu" style="position:static;box-shadow:none;background:transparent;border:0;padding:0">{menu_items()}</div></div></div>'''
    conf = f'<div class="layer" data-l="confirm"><div class="scrim" onclick="setSt(this,\'\')"></div><div class="sheet confirm"><span class="grab"></span>{CONFIRM_BODY}</div></div>'
    return f'<div class="phone" id="{pid}" data-st="{st}">{hdr}{chat}{term}{sheet_menu}{conf}</div>'


B_MODEL = '''<div class="field"><span class="k">Model · what the pooled engine serves</span>
<div class="opt on"><span class="rd"></span><span class="tx"><b>Flash-Next</b><span>Held by orbit-labs/tidepool, which is running.</span></span></div>
<div class="opt off"><span class="rd"></span><span class="tx"><b>Qwen4 35B-A3B</b><span>Unavailable: live sessions share one model. Stop tidepool to switch.</span></span></div></div>'''


def dir_b():
    lst = f'<div class="phone">{b_list()}</div>'
    new = f'''<div class="phone">{top("New session", back="‹ Coder")}<div class="body" style="gap:11px">
{new_form(B_MODEL, mode_opts(note=False), "Start · clones, then boots")}</div></div>'''
    live = b_session("b3", "chat") + held_demo("b3")
    term = b_session("b4", "term", "confirm") + state_demo("b4", [("⋯ action sheet", "menu"), ("Delete confirm", "confirm"), ("Stopped", "stopped"), ("Close", "")])
    page("b-cockpit", "B · Cockpit strip",
         "The same own-screen list, as cards with the box’s budget on top; New session is a full page whose model list says why the others are disabled. In a session a status strip under the header always shows state, model and an inline Off / Code / Web switch with its one-line meaning. Chat | Terminal is a segmented switch just above the composer, in the thumb zone; the ⋯ menu is a bottom action sheet.",
         [("Coder list: cards, the box’s live / model / disk budget on top", lst),
          ("New session: a full page; the held model says why", new),
          ("Session · Chat: the strip’s network switch, Chat | Terminal low", live),
          ("Session · Terminal, Delete confirming from the ⋯ sheet", term)])


# ---------------- C: inside jerv's Chats ----------------
JERV_CHATS = [("Saturday dinner for six", "Full Brain · 12 turns", "2:14 PM"), ("Truck registration renewal", "Full Brain · 4 turns", "11:02 AM")]


def c_panel(dim=False):
    rows = ""
    items = [("coder", SESSIONS[0]), ("jerv", JERV_CHATS[0]), ("coder", SESSIONS[1]), ("jerv", JERV_CHATS[1]), ("coder", SESSIONS[2]), ("coder", SESSIONS[3])]
    for i, (kind, it) in enumerate(items):
        if kind == "jerv":
            t, sub, when = it
            rows += f'''<div class="srow"><span class="glyph sm jerv">{IC["chat"]}</span><div class="tx"><span class="t1">{t}</span><span class="t2">{sub}</span></div><span class="micro dim3">{when}</span></div>'''
        else:
            r, h, b, s, m, line, when = it
            right = ('<button class="sbtn">Start again</button>' if s in ("stop", "lost") else
                     '<span class="livedots"><i></i><i></i><i></i></span>' if s == "run" else f'<span class="micro dim3">{when}</span>')
            rows += f'''<div class="srow{" on" if i == 0 and not dim else ""}"><span class="glyph sm">{IC["code"]}</span><div class="tx"><span class="t1">{r} <span class="br">@ {b}</span></span>
<span class="t2"><span class="steel-t">Coder</span>·{sdot(s)}<span class="{STATE_T[s]}">{STATE[s]}</span>·{mbadge(m)}</span></div>{right}</div>'''
    return f'''<div class="topbar"><span class="ttl">Chats</span><button class="btn pri" style="min-height:36px;padding:0 12px">+ New chat</button></div>
<div style="padding:12px 14px 0;display:flex;flex-direction:column;gap:10px"><div class="segs"><button class="on">Today</button><button>Older</button><button>Archived</button></div>
<div class="chiprow"><span class="badge steel">All</span><span class="badge n">Coder · 4</span><span class="badge n">Research</span></div></div>
<div class="body"><div class="card" style="padding:0;overflow:hidden">{rows}</div>
<p class="micro dim3">Coder sessions are chats: they search, share and archive like any other, and carry the code glyph and their sandbox’s state.</p></div>'''


def c_surface(pid, st="", tsheet=False):
    hdr = f'''<div class="hdr"><button class="ib">{IC["chats"]}</button><span class="ttl2"><span>Timeout backoff</span><span class="br">▾</span></span><span class="badge n">Full Brain</span></div>'''
    sbar = f'''<div class="sbar"><span class="glyph sm" style="width:22px;height:22px;border-radius:7px">{IC["code"].replace('class="i"', 'class="i" style="width:13px;height:13px"')}</span>
<span data-hide="stopped" style="display:contents">{sdot("run")}<span class="ok-t">Running</span></span><span class="layer" data-l="stopped">{sdot("stop")} Stopped</span>
<span class="dim3" style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis">acme/widgets · main</span><span style="flex:1"></span>
<span class="mchip m-code" data-mchip onclick="toggleSt(this,'net')"><b>Code</b> ▾</span>
<button class="tbtn" onclick="toggleSt(this,'term')" data-hide="stopped">{IC["run"].replace('class="i"', 'class="i" style="width:12px;height:12px"')}Terminal</button>
<button class="ib" style="min-width:28px;min-height:28px" onclick="toggleSt(this,'menu')">⋯</button></div>'''
    net = f'''<div class="layer" data-l="net"><div class="menu" style="top:96px;right:8px;width:270px;padding:8px;gap:6px">{mode_opts()}</div></div>'''
    menu = f'<div class="layer" data-l="menu"><div class="menu" style="top:96px;right:8px">{menu_items()}</div></div>'
    menu_s = f'<div class="layer" data-l="stopped-menu"><div class="menu" style="top:96px;right:8px">{menu_items(True)}</div></div>'
    conf = f'<div class="layer" data-l="confirm"><div class="scrim" onclick="setSt(this,\'\')"></div><div class="sheet confirm" style="z-index:9"><span class="grab"></span>{CONFIRM_BODY}</div></div>'
    keys = "".join(f'<button class="key">{k}</button>' for k in ["esc", "tab", "ctrl", "alt", "←", "↑", "↓", "→"])
    term = f'''<div class="layer" data-l="term"><div class="tsheet"><span class="grab" style="width:32px;height:4px;border-radius:999px;background:var(--border);align-self:center;margin-top:7px"></span>
<div class="th">{IC["run"]}<span style="flex:1">Terminal <span class="micro dim3" style="font-weight:400">· the sandbox’s shell</span></span><button class="ib" onclick="toggleSt(this,'term')">⌄</button></div>
<div class="term">{TERM}</div><div class="keys">{keys}</div></div></div>'''
    pill = '<span class="ppill">◌ plan 2/4</span>'
    body = f'''<div class="chatbg"><div class="chat" data-hide="stopped">{chat_stream()}</div><div class="layer" data-l="stopped" style="flex:1">{stopped_block()}</div>
<span data-hide="stopped">{held()}</span><span data-hide="stopped">{composer(pill)}</span><span class="layer" data-l="stopped">{composer(disabled=True)}</span>{term}</div>'''
    return f'<div class="phone" id="{pid}" data-st="{st}">{hdr}{sbar}{body}{net}{menu}{menu_s}{conf}</div>'


C_NEW = '''<div class="segs"><button>{chat} Chat</button><button>{flask} Research</button><button class="on">{code} Coder</button></div>'''.format(
    chat=IC["chat"].replace('class="i"', 'class="i" style="width:13px;height:13px;vertical-align:-2px"'),
    flask=IC["flask"].replace('class="i"', 'class="i" style="width:13px;height:13px;vertical-align:-2px"'),
    code=IC["code"].replace('class="i"', 'class="i" style="width:13px;height:13px;vertical-align:-2px"'))


def dir_c():
    lst = f'<div class="phone">{c_panel()}</div>'
    new = f'''<div class="phone">{c_panel(True)}<div class="scrim"></div>
<div class="sheet"><span class="grab"></span><h4>New chat</h4>{C_NEW}
<p class="micro dim">A Coder chat runs OpenCode in its own sandbox on the box, on a clone of a public repo.</p>
{new_form(MODEL_RO, mode_seg_field(), "Start Coder chat")}</div></div>'''
    live = c_surface("c3") + held_demo("c3") + demo([("Open the Code chip", "toggleSt(document.getElementById(&#39;c3&#39;).firstChild,&#39;net&#39;)"), ("Slide up the terminal", "toggleSt(document.getElementById(&#39;c3&#39;).firstChild,&#39;term&#39;)")])
    term = c_surface("c4", "term menu") + state_demo("c4", [("Terminal + ⋯", "term menu"), ("Delete confirm", "term confirm"), ("Stopped + ⋯", "stopped stopped-menu"), ("Close", "")])
    page("c-in-chats", "C · Inside jerv’s Chats",
         "What the plan says literally. Coder sessions sit in jerv’s Chats list beside ordinary chats, marked with the code glyph, the sandbox state and the network mode; the new-chat sheet gains a Coder choice that opens the create form. An open Coder chat is the normal home conversation surface plus one thin sandbox bar (state, repo, the network chip, Terminal, ⋯); the terminal slides up as a sheet over the chat, and the plan also rides the composer’s plan pill as in jerv.",
         [("Chats: Coder sessions in the list with jerv’s chats", lst),
          ("New chat → Coder: the create form inside the new-chat sheet", new),
          ("A Coder chat: the home surface plus a sandbox bar", live),
          ("Terminal slid up as a sheet, the bar’s ⋯ menu open", term)])


dir_a()
dir_b()
dir_c()
