# JControl — Jerv using the owner's PCs

> **Status:** Living · **Last verified:** 2026-12-24

JControl (the owner's separate project, `jeffmhopkins/JControl`) lets an AI agent use his
PCs over MCP. Since its ADR-0024 that agent may run on another machine on the LAN, which is
how the box reaches it. Jerv reaches it with one tool, `jcontrol`, on request only. It
**looks** (lists the PCs, their monitors and windows, takes screenshots) and, when the owner
sets **Read and write**, **acts**: moves, clicks, drags and scrolls the mouse, presses keys,
types, and puts text on the clipboard. It never sends files. Pairing, **Jerv's access** (an
On/Off switch: Off keeps every pairing, but Jerv is neither offered the tool nor able to run
it until it is back On) and **What Jerv may do** (Read only, the default, or Read and write)
live in **Server settings → Connections → JControl** (access) and **Device settings → PCs**
(pairing). Only
the owner pairs or forgets a PC: Jerv can't, so nothing it reads can talk it into pairing
the box with someone else's machine. The build plan is `../plans/JCONTROL_PLAN.md`.

## Turning it on (once per PC, in JControl)

1. On the PC, open JControl's **MCP** page and turn on **Allow agents to control this PC**,
   **Screenshots**, and under "Where agents may connect from", **Agents from other machines
   on my network**. Then turn on **Agent pairing** (it turns itself off after two minutes or
   once an agent pairs).
2. In the PWA, open **Device settings → PCs → Pair a PC** and press **Find PCs**. It lists
   the PCs offering to pair, each with its short fingerprint and color squares. Press
   **Pair** on yours.
3. The PC shows the prompt with the box's name and address ("Another machine on your
   network, not one of your PCs"). Check that its fingerprint and squares match the ones
   the card showed, and press **Approve**. The card reads "Paired" within a few seconds.

JBrain is then listed as a paired agent on that PC's MCP page, "on <box name>". While Jerv
takes a screenshot the PC shows its agent banner; moving the real mouse, any key, **Stop**
or `Ctrl+Alt+Esc` ends it, as with any agent. Removing JBrain there revokes it; the next
pairing then makes a new key and asks again. **Forget** on the card stops the box serving
it, but JControl keeps JBrain approved until the owner removes it there.

Other PCs JControl pairs with are reached through the paired one only if their own
"Agents from other machines on my network" switch is on.

## How it works

- **The `jcontrol` sidecar** (`deploy/jcontrol/`). Host-networked, because JControl's agent
  finds PCs by mDNS multicast; its control port (19191) listens on the docker bridge gateway,
  answers only peers on a docker bridge's subnet (read from the host's routing table, since
  Linux answers for a local address on any interface), and checks `jcontrol.token`, which
  the api mints into the `jcontrol_secrets` volume, before reading a body. That volume holds
  that token alone, and the container is read-only with no capabilities, because it runs a
  binary fetched from GitHub. It serves at most 8 PCs.
- **The binary.** At start, every 6 hours, and on `POST /update`, the sidecar looks for the
  newest non-draft JControl release that carries `jcontrol-headless-<version>-x86_64-linux`
  and its `.sha256`, downloads it, and keeps it only if the checksum matches
  (`deploy/jcontrol/release.py`). A new version restarts the agent processes. It follows the
  newest release because a PC refuses an agent on another protocol version before JControl
  1.0, and the PCs update themselves.
- **One agent process per PC** (`deploy/jcontrol/agents.py`):
  `jcontrol mcp --remote "<PC name>" --name JBrain`, MCP on stdio. The sidecar is its MCP
  client; its `initialized` notification is what makes the process ask the PC to pair, so
  pairing again means a fresh process. The process's stderr (each step, both fingerprints,
  how the PC answered) is kept, and the newest status line about pairing says where it stands, even once it scrolls out. Its
  keys (the box's machine identity, JBrain's agent key, the pinned PC with its tag secret)
  are `0600` files in the `jcontrol_data` volume. The PCs served are in `targets.json`
  there, and are served again after a restart.
- **Looking.** The tool offers `list_pcs`, `list_monitors`, `list_windows`, `screenshot`
  and (JControl 0.1.6) `screenshot_window`, a window's own pixels even where others cover
  it; the sidecar refuses any tool outside its look and act lists (403). A window shot is a
  frame an act can name points on, placed from JControl's "its corner at (x, y) of monitor
  N" line. A pointer act on it runs, or its card is approved, only while `list_windows`
  says that window has the focus (a click lands on whatever covers it), and returns that
  window again. A focus card runs out after 30 minutes, like a click card, since a closed
  window's id can be reused.
- **Settings** (`backend/src/jbrain/api/jcontrol.py`, `frontend/src/components/JControlSettings.tsx`).
  The owner's routes `GET /api/jcontrol` and `POST /api/jcontrol/{discover,pair,forget,update}`
  pass straight to the sidecar; none of them looks at a screen. `GET`/`PUT /api/jcontrol/access`
  is the switch, kept in the api's settings (`jcontrol_enabled`) so it flips with the sidecar
  down. Off is enforced twice: the chat doesn't reveal the tool, and the tool refuses if
  called anyway. A debug token reads
  `GET /api/debug/jcontrol` (the same state, with each agent's log) but cannot pair.
- **Acting** (Read and write only). Jerv acts on a screenshot it took in the last 30
  minutes of the same chat (`shot`), naming points on that screenshot's 0-1000 scale; the
  tool maps them to the monitor's pixels, so Jerv never converts the scaled picture it was
  shown. Every act returns the screen just after it. Clicks and drags (owner, 2026-12-09;
  the card shows the screenshot with the point ringed), text Jerv types or puts on the
  clipboard that isn't in the owner's own messages in that chat, and Windows-key
  combinations (Win+R and the like, Ctrl+Esc), wait on an **approval card** in the chat
  (Proposal kind `jcontrol`; moving the pointer and scrolling never ask). `focus_window`
  (bring a window to the front, by its `list_windows` id, no shot needed) waits on the same
  card, which names the window by its program and title: **Just once**, **5 min**, **30 min** or **This chat**, the last
  three also letting that chat skip the card for that long (`POST /api/jcontrol/grant`,
  kept in `jcontrol_text_grants`; "This chat" runs out after a week). Settings' **Ask me
  first / Always allow** switch (`jcontrol_text`) turns the card off everywhere; with it
  on, or a grant live, a screen Jerv reads can get it to open Run and type a command, which
  the Settings and card copy say. A card shows newlines and tabs as the keys they press and
  refuses text with invisible or control characters; a declined card settles as rejected.
  An approved card is checked again when it runs (access on, Read and write, the PC still
  paired, a click, focus, text or key act; a click or drag card older than 30 minutes is refused,
  since the screen it ringed may have changed). A card from a chat with no domain scopes (jerv's
  ordinary chat) is filed under `general`; a narrowed chat files it in its own domain. Ctrl+Alt+Del and Ctrl+Shift+Esc
  are refused by the tool and again by the sidecar, which also never passes `send_file` or
  a clipboard image. Jerv is told to ask before anything
  that sends, deletes or can't be undone; that one is the model's judgment, so the hard
  limits are the switch, the PC's own banner, and moving the real mouse, which takes
  control back.
- **Mistakes the tool corrects** (`jcontrol` v7, from the Dec 7-13 tool-use review). An act
  left without `tool` is told which one its other arguments look like (x and y read as
  `mouse_click`, `keys` as `key_press`, `text` as `type_text`). `key_press`, `type_text` and
  `set_clipboard` left without `shot` use the chat's newest screenshot, since they carry no
  point; a pointer act still names its own, and a missing or stale one is told the newest
  id (a default older than five minutes, or of another PC, is not assumed). Words or an address sent to `key_press` (`"gmail.com"`) are refused with a pointer to
  `type_text`. A look or act tool that fails twice in one turn (JControl refuses it, or it
  errors inside JBrain) is refused a third time without asking the PC, so a failing route
  isn't retried with new spelling; the next turn may try again. An error inside the tool
  comes back as "failed inside JBrain, don't retry" rather than the loop's generic one.
- **On request only** (`backend/src/jbrain/agent/jcontroltools.py`). `jcontrol` is in
  `toolregistry.ON_REQUEST`: a chat turn reveals it only when the owner's own messages in
  that chat name JControl. Background runs and sub-agents never see it.
- **Screenshots** go straight to Jerv's model, attached to the call's result, when its route
  can see pictures (Qwen4 on the box, or a cloud vision model): no separate `analyze_image`
  call, which took over a minute. A text-only route gets the image id and uses
  `analyze_image`. They are also kept as chat images (provenance `jcontrol`), shown in the
  expanded step, not the chat, unless Jerv passes `show=true`; `action="show"` with a
  screenshot's `shot` puts one this chat took in the last 30 minutes in the chat, so Jerv never takes a second
  screenshot just to show it. A later turn's replay carries
  the result's text, not the picture, so Jerv looks again for a fresh one.
  Everything from a PC, window titles and screen text included, is framed as data.

## When it doesn't work

- **"JControl isn't installed on the box"** with "no release has the headless build yet":
  JControl hasn't published a release with the headless asset. The box picks it up within
  6 hours of its release, or at once with **Check for a new JControl** on the card.
- **"No PC is offering to pair"**: on the PC, "Agents from other machines on my network" or
  Agent pairing is off (Agent pairing turns itself off after two minutes).
- **Stuck at "waiting for the owner to press Approve"**: the prompt is on the PC. If it timed
  out, turn Agent pairing on again and press Pair again in Device settings → PCs.
- **A protocol mismatch**: the agent's log names both versions and which side to update.
  Update JControl on the PC with its own updater; the box follows the newest release.
- **Jerv says JControl is turned off**: Jerv's access is Off on the card.
- **"The PC refused this machine"**: on the PC, "Agents from other machines on my network"
  or "Allow agents to control this PC" is off, or JBrain was removed there.
- **"couldn't reach <PC> at <address>: the connection failed"** on a paired PC: the headless
  agent tried the PC's last address, then listened on the LAN for the PC's own mDNS adverts
  (hourly rotating tags only the paired agent can read, never its name or a DNS lookup) and
  tried what they carried, and no connection opened. The address it names is only the last
  one tried, so this alone doesn't say the adverts went unheard. On the PC, check JControl
  is running and **Agents from other machines on my network** is still on; then turn on
  Agent pairing and press **Find PCs** here. Not listed: the box doesn't hear the PC's
  adverts at all (a network that drops multicast between them, or the firewall). Listed:
  the box hears it but can't connect, which is Windows Firewall blocking JControl's own
  port, or the PC's identity changed (a reinstall), whose certificate no longer matches the
  pinned one and also reads "the connection failed": **Forget**, then pair afresh. Forget
  deletes JControl's own record of the PC (its pin file in `jcontrol_data/keys`) as well
  as the box's; until it did, a stale pin made every new pairing look only at the PC's old
  address and tags, never at its offer, so **Pair again** could never succeed.
- **Ops → Services shows jcontrol "unhealthy"**: open its row. The **health check** line
  shows what the container's probe (`deploy/jcontrol/health.py`) printed on its last failed
  run, because the container's own log says nothing about the probe. Its first two lines
  are `starting; resuming N paired PC(s)` and `serving on <address>:<port>`; if the second
  is missing, the server never started listening. The probe ignores proxy variables and
  the server starts listening before it resumes the paired PCs, and `/healthz` answers
  ahead of the docker-bridge filter (on the box the probe's source was refused with a
  403, so the filter no longer decides health). A refusal of any other route names the
  source address the filter saw; whatever is left, that line names.
