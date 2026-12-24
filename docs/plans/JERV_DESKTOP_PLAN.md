# Jerv's desktop: a real browser Jerv runs and types on, that the owner watches

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** D1🟡 D2🟡 D3◻️

The owner asked (2026-12-19) to give Jerv "a coder style desktop browser he can run and type
on". The case behind it: sites behind a login, such as x.com, which neither `web_fetch` nor
the headless `browse` sub-agent can read (`browse` runs an `--isolated` in-memory profile by
design, `BROWSER_AGENT_PLAN.md` §2), and the owner wants to watch Jerv work.

The Coder sandbox already has this desktop (`CODER_SESSIONS_PLAN.md` C6): a virtual display,
Chromium, xdotool and a loopback VNC server inside a gVisor sandbox, a profile on the
session's own disk, a network mode the owner sets (Web reaches any public site), and the
PWA's Desktop tab, view-only until Take control. Jerv gets the same desktop, not a new one.

## 1. Decisions

| Question | Decision | Why |
|---|---|---|
| Where it runs | **A Coder desktop session named for Jerv** (`jerv_desktop_sid`), one at a time. **Jerv starts it itself** (owner, 2026-12-19: "I should be able to just start it from jerv"): `start` makes a desktop session in Web mode with no repo and names it when none is named, or starts the named one again on its disk; `stop` frees it. The owner can also give Jerv an existing desktop session from its ⋯ menu. Jerv never deletes one. | Every hard part exists and has been reviewed: the gVisor sandbox, the per-session egress gate, the persistent disk, the screenshot re-encode, the noVNC viewer and its ticket. A second sandbox kind would copy all of it. A running desktop reserves the Coder session's memory, so the tool says to stop it when the owner is done. |
| Logins | **The owner signs in**, through the session's Desktop tab and Take control, or the chat's own Take control button (D2). Chromium's profile is on the session disk, so a login survives restarts. | A password never passes through Jerv, a chat or a tool call. |
| How Jerv drives it | **A `desktop` tool shaped like `jcontrol`**: `status`, `start`, `stop`, `look` (a screenshot), `open` (a URL) and `act` (click, drag, scroll, key, type) on a screenshot's 0-1000 points, each act returning a fresh screenshot. | The local model's native grounding scale, and the shape Jerv already uses on the owner's PCs (`JCONTROL_PLAN.md` J2). |
| The actions | The api asks the relay's new `POST /desktop` (desktop sessions only), through the gateway's `POST /relay/desktop` behind the relay secret. The relay runs the in-sandbox `coder-desktop-mcp` for one call, so every argument passes the same validation as the Coder agent's tools. | No second validator to drift; nothing new listens in the sandbox. |
| Screenshots | Sandbox-written PNGs, so each goes through the supervisor's `POST /coder/reencode` (a throwaway, network-less gVisor decoder) before the api or a model decodes it. | §6 of the Coder plan forbids parsing a sandbox image in the api. |
| Offered when | **On request**, like `jcontrol`: revealed when the owner's own words in the chat say "desktop" or "browser", on a box that can run a Coder sandbox. | It costs Jerv no context the rest of the time, and a web page can't summon it. |
| Approval | **None** (owner, 2026-12-19: "No approvals beyond initial allowance"). Asking Jerv to use its desktop or browser is the allowance; starting it, clicks, keys, typing and `open` then run with no card. | The desktop is a sandbox the owner gave Jerv on purpose; a card per step would make browsing crawl. |
| Untrusted pages | Screenshots and the page's words are outside text, framed as data, as `jcontrol` frames a PC's screen; the desktop's own words (a refusal) are capped at 400 characters and framed the same way. **Accepted risk:** Jerv reads the page in its own context (the Rule of Two the `browse` sub-agent keeps is not kept here), as it already does for `jcontrol`. With no approval step, nothing in the tool stops a page steering Jerv into posting under the owner's login, or into typing something it read this turn (a note, a health or finance answer) into a page; the prompt's "post, send, buy or delete only when asked" is the only guard, and it is not enforced. The reveal lasts the chat once the owner has said "desktop" or "browser". | The owner chose this (2026-12-19). |
| The sandbox holds logins | **Accepted residual, and narrowed.** The owner's site logins live in the session's Chromium profile, on a disk the Coder agent and any code run in that session can read, which breaks the Coder plan's "the sandbox holds no secrets" for that one session. Narrowed by a managed Chromium policy in the desktop image (`deploy/coder/desktop/chromium-policy.json`: no saved passwords; no `chrome://`, `file://` outside `/tmp`, `javascript:`, `data:` or `view-source:` pages, whatever is typed in the address bar), and by the PWA's menu text saying code run there can use its logins. The owner should give Jerv a session with no repo and never prompt its Coder agent; D3's desktop-only session removes the agent altogether. | Cookies can't be hidden from code running as the browser's own user; a separate session kind is D3's work. |

## 2. Waves

### D1 — the desktop tool 🟡

*Built (2026-12-19); the on-box gate is the sign-off.*

- Relay `POST /desktop` `{tool, arguments}` (`deploy/coder/relay/coder_relay.py`): starts
  `coder-desktop-mcp`, sends `initialize` and one `tools/call` and closes its stdin, so the
  server answers and exits; 30 s deadline (504), one call at a time (409), the answer read
  under a 4 MiB line limit (502 past it), and the MCP result as the answer. Desktop sessions
  only (404 otherwise).
- Gateway `POST /relay/desktop`, relayed like `/relay/cmd` behind the relay secret, its body
  under the same 64 KiB cap; a 404 on a gateway without the desktop.
- api `coder/desktop.py`: the call under one 40 s deadline with the answer read raw and
  capped, the result parsed in shape (text, `isError`, at most one screenshot), and the
  screenshot re-encoded by the supervisor before anything decodes it.
- Settings `jerv_desktop_sid`; owner `GET`/`PUT /api/coder/jerv-desktop` and the same on the
  debug console (`coder.read` / `coder.write`), refusing a session that isn't the owner's
  (404) or runs without its desktop (409). The PWA's Coder session ⋯ menu gives a desktop
  session to Jerv or takes it back.
- Jerv's `desktop` tool (`agent/desktoptools.py`, `desktop.tool` v2): `status`, `start`
  (make and name a Web-mode desktop session with no repo, or start the named one; waits up
  to 150 s for it and returns its first screen), `stop`, `look`,
  `open` (Ctrl+L, the URL, Enter: only http and https) and `act` (`click`, `double_click`,
  `right_click`, `drag`, `scroll`, `key`, `type` on the screen's 0-1000 scale), each act
  answered with a fresh screenshot, kept as a chat image (provenance `desktop`) and attached
  for a model that can see. On request (`toolregistry.ON_REQUEST`), on a box that can run
  a Coder sandbox.

Gate (on the box): "start your desktop" brings one up, the owner signs in to x.com in its
Desktop tab, and "use your browser to read my x.com notifications" answers from a
screenshot while the owner watches.

### D2 — the PWA 🟡

- ✅ **Take control from the chat** (owner, 2026-12-19: "an easy way for me to take control
  of the browser with one click from the chat"). A turn that used the `desktop` tool, and a
  desktop screenshot card, carry a Take control button (`coder/JervDesktopSheet.tsx`). One
  tap reads which session is Jerv's (`GET /api/coder/jerv-desktop`), opens that session's
  Desktop pane over the chat, and hands the owner control the moment the viewer connects
  (`DesktopPane` `startInControl`). A stopped, starting or missing desktop says so instead.
  Not offered on a shared chat.
- ◻️ Server settings → Connections → Jerv's desktop: pick the session (or "Make one": a desktop
  session in Web mode with no repo), and a Watch link to the session's Desktop tab.

### D3 — a lighter sandbox ◻️

A desktop-only session reserves the full Coder 7.25 GB because it carries OpenCode. Measure a
Jerv desktop's real peak (the C6a probe saw 310-400 MB) and give it its own smaller charge.
