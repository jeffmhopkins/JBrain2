# Coder sessions — the PWA's Coder screens

> **Status:** Approved by the owner (2026-12-12): A, Own screen, two tabs, is the binding spec · **Last verified:** 2026-12-14

Plan `docs/plans/CODER_SESSIONS_PLAN.md`, wave C4 (§5 "C4 — the PWA", §7 "ACP → chat events").
Each page is four phone screens side by side (the session list, the new-session sheet, a live
session's chat, its terminal and ⋯ menu), built from `gen.py` over `shared.css` (tokens lifted
from `frontend/src/styles/tokens.css`) and `coder.css`. The PNGs are the pages rendered at 2×.
The pages are lightly interactive: the *Try:* buttons under a phone switch it to a held-turn
reason, the network sheet, the Delete confirm or the stopped state, and the tabs, the network
switches and the Worked rows respond to taps.

| File | Direction | Fate |
|---|---|---|
| `a-own-screen.html` | **Own screen, two tabs.** The Code tile opens a Coder list (jcode's launcher, Today / Older / Archived); a session is a full-screen overlay with a slim header (repo · branch, state dot, a network chip that opens a small sheet, ⋯) and top tabs Chat \| Terminal (\| Preview). | **Chosen (2026-12-12), the binding spec.** Built in C4 as `CoderScreen` / `CoderSessionScreen`; `built-list.png` and `built-chat.png` are the built screens in dev:mock. |
| `b-cockpit.html` | **Cockpit strip.** The same own-screen list as cards with the box's live / model / disk budget; New session is a full page. A status strip under the header always shows state, model and an inline Off / Code / Web switch; Chat \| Terminal is a segmented switch above the composer; ⋯ is a bottom action sheet. | Not chosen; kept as the rival. |
| `c-in-chats.html` | **Inside jerv's Chats.** What the plan says literally: Coder sessions sit in jerv's Chats list with the code glyph and sandbox state, the new-chat sheet gains a Coder choice, and an open Coder chat is the home conversation surface plus a thin sandbox bar (state, network chip, Terminal, ⋯); the terminal slides up as a sheet. | Not chosen; kept as the rival. |
| `views.html` | **Overview, zoom and Detail, and the ask card** (2026-12-13, after first use; the Overview and Detail were retired on 2026-12-14 for jerv's one chat UI, and only the ask card still binds). A: the Overview, each turn as its task card (tasks and subtasks, step counts, failures, a *now* line) over short prose with no inline calls, and the Detail (today's chat). B: a task zoomed in place to its steps as a terminal. The ask card: a question with two to four options, one recommended, and a typed answer. | **Chosen: "Both: Overview + zoom + Detail"** (owner, 2026-12-13). Overview and zoom were built, then retired with the Detail toggle on 2026-12-14: the owner wants one chat UI, jerv's, so a Coder turn is jerv's bubble. The ask card is still to build. |

## What all three share

- The chat is jerv's: the violet Thought chip, the steel Worked chip, `coder.*` tool rows
  grouped as *Read 4 files* / *Ran 3 commands* / *Edited 2 files*, the diff view inside the
  edit step (path, +added / −removed, red and green line marks), the plan card (completed /
  in progress / pending), and the composer with its context meter and Stop.
- A held turn says why and for how long (*Waiting for the model* / *Waiting for the box update
  to finish* / *Reconnecting*, from the api's hold reason).
- The new-session form: a public https repo, branch (main), the model read-only (whatever the
  pooled engine serves, naming the live session that holds it), Off / Code / Web with one line
  each, and the residual *Don't paste secrets here — the sandbox is untrusted.*
- The ⋯ menu: Download changes, Stop (the disk is kept), Delete (confirms; erases the disk).
  A stopped or lost session offers *Start again*, in the list and in the session.

## Departures from `docs/reference/DESIGN.md`

- **jcode — code mode** settled a terminal-first session (Terminal · Preview, no chat). All
  three put Chat first and the terminal second, as plan §1 decided.
- **`plan_card`** in jerv is approval-gated (Approve, Edit, the auto-resume countdown). An ACP
  plan has no approval, so the Coder plan card is a read-only checklist. C alone also shows
  jerv's composer plan pill.
- **No second composer**: A and B draw the composer on their own screen; built, it must be the
  one omnibox component, without the home mode row. B also puts a Chat \| Terminal switch
  directly above it, which no other conversation surface has.
- C's terminal is a bottom sheet over the chat, not jcode's full-bleed terminal pane.
