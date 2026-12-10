# RPG: the game Jerv runs, with the owner and personas at the table

> **Status:** Living (mock set) · **picked: C, the director's view** for play, and **D, the campaign is the hub** for everything around it (owner, 2026-12-08), with the main agent chat's composer (`Omnibox`) in place of the mock's · **Last verified:** 2026-12-10

The GUI gate for wave **R0** of [`../../plans/SCIFI_RPG_PLAN.md`](../../plans/SCIFI_RPG_PLAN.md).
Each page is four phone screens built by `gen.py` over `shared.css` (tokens copied from the
drills mocks, which lift them from `frontend/src/styles/tokens.css`) and `rpg.css`. The PNGs are
the pages rendered at 2×. Like the drills set, these are static pages, not click-through.

The owner's asks (2026-12-08): a sci-fi game the local agent runs, with real mechanics but
little maths; he is a player in it; AI personas play characters too; and it can run AI against
AI with nobody at the table. Then: a DM, and each main character either its own agent or a
human, with NPCs played by the DM.

| File | Direction |
|---|---|
| `a-table-chat.html` | **The table as a chat.** One stream: Jerv's narration, each character's lines, each roll as a card (dice, position, effect, cost). Risky moves open a roll sheet where the owner can trade position for effect, push or take the bargain. Crew, clocks and the ship are in a sheet. |
| `b-tabs.html` | **Tabs around a scene.** A game list, then Scene / Crew / Clocks / Log. The Scene tab shows where things stand and a spotlight card with one-tap suggested moves; a roll gets its own result card with the consequence and Resist. |
| **`c-director.html`** (+ `c-director-recap.html`) | **A director's view. Binding.** Every seat in a strip with its stress and the spotlight ringed; AI-only games play live with Pause and Take a seat, and the owner can take any character mid-game. Each session ends on a recap with the roll tally and any referee flags. |

`dice-picker.html` (live: tap the dice) with `dice-picker-mid.png` and `dice-picker.png`, as a bottom sheet over the game like the chat's model picker (owner, 2026-12-08):
**picking your own dice** (owner, 2026-12-08). Each die is a wheel of sections that each hide a
face, shuffled fresh per die; the owner taps one per die and that face is his roll, and his last tap is
the roll. After each tap the die shows all its faces with the pick highlighted for half a second
(owner, 2026-12-08); the last die's reveal holds a moment longer, with the outcome (Critical, Success, Success
with a cost, Bad outcome) coloured above the board, and the sheet closes straight into
the game, with no result screen and no confirm step (owner, 2026-12-08). Up to d12 a die is a wheel; bigger dice are a checkerboard of squares (a d20 is 4 × 5), and a d100 is two d10 picks, tens then ones. On the box
the shuffle stays on the server (`engine.HiddenRoll`) until the tap.

All three share the seat setup (each crew seat: Me, Persona or Empty; the GM seat Jerv by
default) and the rule that every number on screen comes from the rules engine, never from the
model's text.

## Around the table: the roster, campaigns and seat setup

The second gate (owner, 2026-12-08), for what surrounds a game. `gen_campaign.py` builds three
directions over the same CSS; each page is several phone screens.

| File | Direction |
|---|---|
| **`hub-d-campaign.html`** | **The campaign is the hub. Binding.** The RPG home lists what waits on the owner, then games, campaigns and characters; a campaign holds its stage, threads, crew, downtime and the next job, and *Set the table* opens seat setup. A character is a big portrait over the sheet; a new one is a chat with Jerv that ends on a proposal card. |
| `hub-e-tabs.html` | **Tabs.** Games, Campaigns and Characters as three tabs, each a flat list. |
| `hub-f-shelf.html` | **A shelf of characters.** Big portrait cards first, campaigns under them. Its big portrait was borrowed for D's character page. |
| `composer-turn-table-ask.html` | **The play composer, proposed (owner, 2026-12-10), awaiting his pick.** *Turn* (steel) is the character's act and words and ends the turn; *Table* (amber) is out-of-character talk that never ends it, with a *To* row (Everyone, People, AI players, the GM); *Ask* (violet) is a private rules or lore question to the GM. Hand-written, not from `gen.py`. |

The owner then asked (2026-12-08) for every list (campaigns, games, characters) to take the
swipe rail with the actions that fit it: edit or rename, archive, delete.

In `npm run dev:mock`, `/rpg/seat#t=demo` opens the guest seat page on The Lantern job's Rook
(seat links, plan §3b); a link minted from *Seats* → *Share* only works in the same tab's mock.
