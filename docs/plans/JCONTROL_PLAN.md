# JControl: Jerv on the owner's PCs

> **Status:** In progress · **Last verified:** 2026-12-24 · **Waves:** J0🟡 J1✅ J2✅ J3◻️

JControl (the owner's separate project, `jeffmhopkins/JControl`) shares one mouse, keyboard
and clipboard across his Windows and Ubuntu PCs, and has a built-in MCP server through which
an AI agent can take screenshots, move and click the mouse, press keys, type, set the
clipboard and send a file. The owner asked (2026-12-08) for it to reach Jerv "the same way
we did JStream" (`../runbooks/JSTREAM.md`), roadmap first. The roadmap was reviewed in the
project thread; the owner chose to let JControl accept agents from the local network, and
JControl built that (its ADR-0024).

Runbook: `../runbooks/JCONTROL.md`.

## Why it isn't wired like JStream

JStream opens an opt-in TLS listener that JBrain pairs with over HTTP. JControl's agent
channel was local only on purpose: `jcontrol mcp` ran on the PC itself, over a pipe only the
signed-in user can open, with no network port. So the box had nothing to connect to, and the
change had to start in JControl.

JControl's ADR-0024 (accepted 2026-12-08) adds **network agents**: a machine on the LAN that
runs no JControl desktop runs `jcontrol mcp --remote <pc>`, which speaks MCP on stdio and
connects to that PC's existing QUIC endpoint (mutual TLS 1.3, X25519MLKEM768, AES-256-GCM,
no new port) behind a new per-PC switch, "Agents from other machines on my network", off by
default. It pairs through the same Agent pairing prompt as a local agent, showing the
machine's name and address and the agent's fingerprint, and binds the agent to its key plus
the machine's own identity. Its keys live in `0600` files. Before 1.0 both sides must run
the same protocol version. The headless binary is published on each release with a
`.sha256`.

## Architecture

- **The `jcontrol` sidecar** (`deploy/jcontrol/`, stock stack). Host-networked, because the
  headless agent finds PCs by mDNS multicast; its control port listens on the docker bridge
  gateway, answers docker-bridge peers only, and takes `jcontrol.token` from its own
  secrets volume. Read-only, no capabilities. It fetches the newest
  JControl release's headless build at run time and keeps it only if its SHA-256 matches, so
  the box follows the release the owner's PCs update to. It runs one
  `jcontrol mcp --remote <pc> --name JBrain` process per paired PC and is their MCP client:
  its `initialized` notification is what makes a process ask its PC to pair, and each
  process's stderr lines (fingerprints, how the PC answered) are kept for the api.
- **The api's client** (`backend/src/jbrain/jcontrol/sidecar.py`), and **jerv's `jcontrol`
  tool** (`backend/src/jbrain/agent/jcontroltools.py`), on request only
  (`toolregistry.ON_REQUEST`): a /chat turn reveals it only when the owner's own words name
  JControl. Background runs and sub-agents never see it.

## Waves

### J0 — JControl groundwork (in the JControl repo) 🟡

ADR-0024, the PC side (JControl #195: protocol, transport, the switch, the prompt and banner
naming "JBrain on <machine>") merged 2026-12-08. The headless `jcontrol mcp --remote` build
and its release asset are JControl #193, open at this wave's last check. J0 is done when a
JControl release carries `jcontrol-headless-<version>-x86_64-linux` and its `.sha256`.

### J1 — Look only ✅

- The `jcontrol` sidecar, its compose service, its token volume and its CI image build.
- `jcontrol` with actions `status`, `find` (the PCs offering to pair, with fingerprint and
  color squares), `pair`, `forget` and `look`. `look` runs only `list_pcs`,
  `list_monitors`, `list_windows` and `screenshot` (whole monitor or a region). The sidecar
  holds the same list and refuses anything else, so acting is absent at two layers.
- Nothing is asked of a PC before the sidecar reports it paired.
- Pairing is the owner's alone: Jerv's tool has `status`, `find` and `look` only, so text it
  reads (a web page, a window title) can't steer it into pairing the box with a PC an
  attacker advertises on the LAN (the PR's security review).
- Pairing in **Device settings → PCs**, Jerv's access in **Server settings → Connections → JControl** (the owner asked, 2026-12-08; split 2026-12-24): Find,
  Pair, Forget and a release check, through owner-only `/api/jcontrol` routes that pass to
  the sidecar and never look at a screen. A debug token reads the state but cannot pair.
  An On/Off switch for Jerv's access (the owner: "keep it paired but disable tool access"):
  off, the chat doesn't reveal the tool and the tool refuses; pairings are kept.
- Screenshots reach jerv's model directly, as images on the tool result
  (`ToolOutput.images` → `ToolResult.images`), when its route can see; otherwise jerv reads
  them with `analyze_image`. They are kept as chat images (provenance `jcontrol`), shown in
  the expanded step (`step_images`), not the chat, unless jerv passes `show=true`.
- Everything from a PC is framed as data: window titles and screen text are outside text.

Gate (on the box, once J0's release exists): "JControl, what's on my desk PC's screen?"
pairs once and answers from a screenshot.

### J2 — Act ✅

The owner approved acting on 2026-12-08, behind a new Settings switch: **Read only** (the
default) or **Read and write** (`jcontrol_write`). `action="act"` runs `mouse_move`,
`mouse_click`, `mouse_drag`, `scroll`, `key_press`, `type_text` and `set_clipboard` (text);
`send_file` is left out (it reads files on the box). Built:

- an act names a screenshot (`shot`) and points on its 0-1000 scale (Qwen's native grounding
  base), which the tool maps to the monitor's pixels, region offset included;
- every act returns a fresh screenshot of that monitor, so jerv sees what its input did;
- Ctrl+Alt+Del and Ctrl+Shift+Esc refused, in the tool and again in the sidecar
  (`agents.refused`), which also refuses a clipboard image and never passes `send_file`;
- text typed or put on the clipboard that isn't in the owner's own messages in the chat
  (`ToolContext.owner_words`), and Windows-key combinations (owner, 2026-12-08: "it should
  be able to run commands like Windows r"), and clicks and drags (owner, 2026-12-09: "mouse
  clicks should also be through the approval card"), wait on an inline approval card (Proposal kind
  `jcontrol`, `jcontrol_executor`) with Just once / 5 min / 30 min / This chat, unless
  Settings say Always allow (`jcontrol_text`). This replaced the first cut's two-turn
  confirm, which the owner found too restrictive;
- "ask before anything that sends, buys, deletes or posts" is in the tool's prompt. It is
  not enforced: which click sends is not knowable from the coordinates.

Bringing a window to the front and capturing a covered window came with JControl 0.1.6
(its ADR-0025): `screenshot_window` is a look whose picture an act can name points on, and
`focus_window` an act on the approval card like a click. JControl 0.1.6 changed its
protocol, so the PCs must run it too once the box's sidecar picks it up.

Gate: "Open Notepad on the desk PC and paste this paragraph" works, and an instruction
planted on screen is refused in a test.

### J3 — A desktop sub-agent ◻️

A `desktop` loop like `browse`, with its own prompt, step budget and trace view, for jobs
of more than a few steps. First a grounding spike: how often the local model clicks the
right target on 30 recorded screenshots.

Gate: a 5 to 10 step job finishes on its own, and its trace reads clearly in the PWA.

## Open

- Release provenance. The `.sha256` comes from the same GitHub release as the binary, so it
  catches a broken download, not a compromised release; the box follows the newest release
  on its own because a PC refuses an agent on another protocol version. A signature checked
  against a key pinned here (minisign or cosign, published by JControl's release workflow)
  would close it, and needs JControl to sign first.
- Screenshot retention. Kept screenshots are ordinary chat images today; the roadmap
  proposed expiring them after 7 days and never ingesting them, which needs an expiry for
  `generated_images` by provenance.
- The model a screenshot reaches. On the box `agent.turn` and `analyze_image` route to the
  local engine, so screens stay on the LAN; a cloud route would send them to its provider.
