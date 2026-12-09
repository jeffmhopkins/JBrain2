# Traveller: the sheet, the lifepath, rolls, combat, ship and world, every term explained

> **Status:** Living (mock set) · **picked: B, a coach card on every step with ⓘ on the terms** (owner, 2026-12-09) · **Last verified:** 2026-12-09

The GUI gate for wave **T4** of [`../../plans/TRAVELLER_PLAN.md`](../../plans/TRAVELLER_PLAN.md).
`gen.py` builds three directions over `../rpg/shared.css`, `../rpg/rpg.css` and
`traveller.css`; each page is eight phone screens, and the PNGs are the pages at 2×. The pages
are clickable: every term opens its explanation (one is open on each phone), C's related terms hop, its *Learn* switch hides the dots, and B's coach cards fold.

The owner's ask (2026-12-09): the game teaches itself, so every Traveller term and every step
of character creation and play is explainable where it appears. **All data here is invented**
(the character, careers, ship, world and items), and the glossary words are our own
placeholders: the real ones, each with its page, come from the private rules pack. Nothing
comes from a campaign book.

| File | Direction |
|---|---|
| `a-ibox.html` | **The ⓘ beside every term.** The RPG's own pattern (`frontend/src/rpg/RulesInfo.tsx`): a grey ⓘ, a tap floats a short box with a line worked from the owner's own numbers. The sheet is one scroll. |
| **`b-coach.html`** | **Binding. A coach card on every step, ⓘ on the terms.** As A, plus a violet card at the top of each lifepath step, check and combat round saying what happens now and next (hideable). The sheet is four tabs. |
| `c-glossary.html` | **Every term a dotted word, a glossary sheet.** No ⓘ: dotted terms open a bottom sheet with the owner's numbers, related terms to hop to and the page; a *Learn* switch hides the dots. |
| `world.html` | The world card (UWP decoded) in each of the three. |

The eight screens in each: the character sheet (top, and further down), the lifepath's
characteristics step and a term's survival roll (target, DMs and what each result means shown
before the roll), a check read part by part with its Effect, the owner's roll before he makes
it (with a bane), the combat tracker with an attack and where its damage went, and the ship.
