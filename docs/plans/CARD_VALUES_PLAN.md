# Card values: a video of a card stack in, a valued showcase page out

> **Status:** In progress · **Last verified:** 2026-12-28 · **Waves:** W1✅ W2◻️ W3◻️ W4◻️

The owner, 2026-12-28: their wife collects Pokémon cards. On Dec 21 they valued 17 cards in a
Jerv chat ("Trading Card Valuation"): a photo per card, a web search per price, a 16:9
showcase render per card drawn in `canvas`, then a narrated ranked reel. It worked and took an
evening: 2–8 render-and-fix rounds per card, one misread number (064 read as 054) caught only
by zooming in by hand, and no condition grade beyond an eyeball. The ask is to do it as a
pipeline on the box, with AI in the loop: scroll through a stack on video, the box pulls a
still of each card, reads it, prices it, and makes a page with a share link that shows the
value and the renders.

Mocks: `../mocks/card-values/`. The owner picked **3, the showcase scroll**, for the shared
page. The coordinator chose record-then-process for capture (no live lock-on while filming).

## 1. The pipeline

```
video ─6 fps─▶ frames ─motion + sharpness─▶ stills ─vision.cards─▶ reads (outline, name, number, condition)
reads ─flatten─▶ card crops ─unsure number? enlarged strip re-read─▶ TCGdex (name only) ─▶ priced cards
```

- **Frames** (`media.sample_frames_at`): every frame at 6 fps, long side 1280, no dedup.
- **Stills** (`cards/frames.py`): mean frame-to-frame change on a 160 px gray copy finds the
  moments a card is held (calm relative to the clip's own spread), and a Laplacian variance
  over the frame's middle picks the sharpest frame of each. Neighbouring picks that hash alike
  are the same card. No model call, well under a second per minute of video. The empty table
  between cards can also be a still; the read finds no card there. The "same card" check hashes
  the frame's middle, not the whole frame, since cards slid into one spot share an outline.
  This runs off the event loop: a long clip is seconds of decoding.
- **Reads** (`cards/read.py`, task `vision.cards`, `local_only`): every card in the frame with
  its four corners (0..1000, starting at the card's own top-left so a sideways card stays
  upright), printed name, number, illustrator, HP, attacks, rarity, 1st Edition stamp, an
  eyeballed condition (NM/LP/MP/HP) and confidences. A number read below 0.8 confidence is read
  again from the enlarged bottom strip of the flattened card, and the surer read wins.
- **Crops** (`cards/frames.flatten`): the card squared to 630×880 by a perspective transform.
  The card alone, never the hands, table or room: the only picture of the owner's that will
  ever reach the shared page.
- **Catalog and price** (`cards/catalog.py`): TCGdex (`api.tcgdex.net`, free, no key, daily
  TCGplayer and Cardmarket prices). It is sent the printed name and nothing else
  (`name=eq:<name>`); number, set size, illustrator and HP pick the printing on the box. A
  printing is taken only when it carries the number that was read, its name is the printed name
  exactly ("Charizard" is never taken for "Charizard ex"), its set size does not contradict the
  one after the slash, and it outscores the rest;
  otherwise the card comes back with candidates and a reason, which is the question the owner
  is asked (the 054/064 Mewtwo comes back as "no printing has that number", 30th-064 first).
  The value shown is the near-mint market price scaled by condition (LP 0.8, MP 0.6, HP 0.4),
  labelled an estimate. The total is in dollars: a card priced only by Cardmarket (euros) is
  listed in euros and left out of it. Text that does not look like a card name is never sent.
  Cards of another game (the UNO promos) get no catalog price.
- **Same card twice** is kept once, from its surest read, with how many times it was seen.

## 2. Waves

- **W1 ✅ the pipeline and a debug probe.** Everything in §1, plus `POST
  /api/debug/cards-async` (`debug-connect.sh cards <attachment_id>... [--crops DIR]`): one video
  or several photos already on the box, scanned as a background job, nothing stored. It exists
  so the prompts and thresholds are tuned against real clips before any screen does.
- **W2 the showcase page and its link.** One fixed showcase template in the Dec 21 style
  (holofoil backdrop, card framed in gold, attacks, market ribbon), filled from each card's data
  and colored by type, instead of a model designing each render. The page is mock 3: a ranked
  scroll, the top cards in full, the rest in compact rows, the total up top. Published as a
  zipped static site through JShare (`../runbooks/JSHARE.md`), so the link needs no sign-in,
  appears with the owner's other links and dies on delete. It holds only crops, renders, names,
  prices and the date.
- **W3 the Card values screen and stacks.** The launcher screen from mocks 1–2: record or pick
  a clip, or photos; the scan as a worker action; the review list with the box's questions as
  tap-to-answer cards; past stacks. This adds the stack tables (RLS-scoped, `general` domain,
  with their isolation test) and the Jerv tool with a data-only mode.
- **W4 polish.** The narrated reel on the page (the existing `make_video` recipe over the
  renders), graded comps for the cards worth grading, a price for non-Pokémon promos by web
  lookup, telling holo from non-holo copies of one printing (W1 prices the holofoil when the
  catalog has both), and threshold tuning from W1's on-box runs.
