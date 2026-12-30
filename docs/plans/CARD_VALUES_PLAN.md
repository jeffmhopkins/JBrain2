# Card values: a video of a card stack in, a valued showcase page out

> **Status:** In progress · **Last verified:** 2026-12-30 · **Waves:** W1✅ W2✅ W3✅ W3b✅ W3c✅ W3d✅ W4◻️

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
  over the frame's middle picks the sharpest frame of each. Neighboring picks that hash alike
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
  labeled an estimate. The total is in dollars: a card priced only by Cardmarket (euros) is
  listed in euros and left out of it. Text that does not look like a card name is never sent.
  Cards of another game (the UNO promos) get no catalog price.
- **Same card twice** is kept once, from its surest read, with how many times it was seen.

## 2. Waves

- **W1 ✅ the pipeline and a debug probe.** Everything in §1, plus `POST
  /api/debug/cards-async` (`debug-connect.sh cards <attachment_id>... [--crops DIR]`): one video
  or several photos already on the box, scanned as a background job, nothing stored. It exists
  so the prompts and thresholds are tuned against real clips before any screen does.
- **W2 ✅ stored stacks, the showcase page and its link.** The backend the screen stands on:
  - **Stacks** (migration 0412, `cards/repo.py`): `app.card_stacks` (title, the clip's or
    photos' digests, status scanning/ready/failed, the JShare item) and `app.card_stack_cards`
    (each read, its crop's digest, the match and candidates as JSON, the open question, and
    the owner's answers). `general` domain, RLS-forced, both registered in
    `blob_refs.BLOB_REFERENCES`; isolation test `test_card_stacks_rls.py`.
  - **The scan job** (`cards/job.py`, worker action `card_scan`, narrowed to `general`): runs
    W1's pipeline over the stack's bytes, keeps each crop as a blob, replaces any earlier
    scan's cards and frees their pictures. A clip is read by ffmpeg from its stored file, never
    into memory. Crops are stored inside the save under their blob locks. Any failure, a save
    Postgres refuses included, marks the stack failed with a reason (never left `scanning`);
    the screen's Scan again is the retry, and it takes over a stack whose job died with its
    worker. A rescan starts the owner's answers over.
  - **`/api/cards`** (owner-only): `POST /uploads` streams one clip (up to 2 GB) or photo (up
    to 50 MB) into the blob store; `POST /stacks` makes a stack (one video, or up to 30 photos) and queues its scan;
    `GET /stacks`, `GET /stacks/{id}`; `PATCH /stacks/{id}/cards/{card}` answers a question
    (one of the card's own candidates, none of these, a condition, or not a card; it never
    invents a printing); `GET /stacks/{id}/crops/{sha}` serves only that stack's own pictures;
    `POST /stacks/{id}/scan`; `PATCH /stacks/{id}` renames; `DELETE /stacks/{id}` takes the
    stack, its page and its bytes.
  - **The page** (`cards/page.py`, `cards/showcase.css`): mock 3, the showcase scroll. The six
    most valuable cards in full panels colored by type (crop, name, set and number,
    illustrator, the value, condition, near-mint price, HP and attacks), the rest as compact
    rows, the dollar total up top, an estimate disclaimer at the foot. Every string escaped,
    `noindex`, nothing loaded from anywhere: a zip of `index.html` and the crops. `POST
    /stacks/{id}/share` publishes it through JShare (`../runbooks/JSHARE.md`) as a `site`;
    publishing again rebuilds it under the same link (`jshare.store.replace_blob`), and
    `DELETE /stacks/{id}/share` takes it down at once. It holds only crops, names, numbers,
    prices and the date. One fixed template, not a model designing each render: the Dec 21
    renders took 2–8 fix rounds a card.
- **W3 ✅ the Card values screen and the Jerv tool.**
  - **The screen** (`frontend/src/screens/CardsScreen.tsx`, DESIGN.md "Card values"): the
    "Card values" launcher tile over W2's API. Record a clip with the phone's camera, take a
    photo or pick files; the upload bar; the stack polling while it scans; the box's
    questions as tap-to-answer cards; the ranked list with a sheet per card (condition, other
    printings, wrong card, not a card); make, copy, update and turn off the share page; scan
    again and delete. `npm run dev:mock` seeds a ready stack, a scanning one and a failed one
    (`src/api/mockCards.ts`, `?cards=empty` for none).
  - **`card_values`** (`backend/src/jbrain/agent/cardtools.py`, Jerv's): `list` the stacks,
    `read` one (each card's printing, condition, value, open question and candidates, and the
    share link), or `scan` a video or photos attached in this chat (this chat's own files,
    filed in `general`, in a chat that reads nothing firewalled). Data only: it renders no
    chat card, so it already meets the rule that a tool which shows a component must be able
    to only fetch; answering questions and sharing stay on the screen.
- **W3b ✅ the scan shows its work** (owner, 2026-12-28, on the first real scan: "We need to
  not hide reasoning traces and the process and status of all that's going on").
  `cards/trace.py` records each step the scan takes (pull stills from a clip, read a frame,
  zoom in on a number, look a card up, and the last word) with the cards it was about, what
  it found in words, and the model's thinking as it streams (`llm.live.watching`, a caller's
  own watch on the parts of every call it makes, beside the router's narration). The job
  writes the list onto the stack (`card_stacks.trace`, migration 0413, with a `scan_id` so a scan taken over as stuck stops writing over the new one; thinking is cleaned of control characters, a failed write never fails the scan, and past 200,000 characters in all a finished step keeps the last 1,500) about once a second
  while it runs, which also keeps a working scan from reading as stuck, and keeps it after.
  The screen shows the step it is on, the cards found so far and a timeline whose live step
  has its thinking open; after the scan it folds into **How the box read them**, and a card's
  sheet shows **How it read this card**, its own steps only. The first real scan (one photo,
  Wattrel 040/103 from Delta Reign, NM, $0.13) took 70 seconds, almost all of it the one read.
  Since REAL_STREAMING_PLAN S4 (owner, 2026-12-30: "disallow the chunked path") a running
  step's thinking reaches the screen live, not through the stored list: the job publishes
  each step's thinking through `food.live`'s NOTIFY hub under `cards:<stack>:<scan>:<step>`
  (`cards/live.py`), `GET /api/cards/stacks/{id}/live` streams it, and the screen
  (`screens/cardsLive.ts`) shows it in the open step, while the stack's poll still brings the
  steps, titles and states, and the stored thinking once a step is done.
- **W3c ✅ editing a stack** (owner, 2026-12-28: "a way to add cards to a stack, and combine
  stacks, see source pictures, replace source and rerun by card", and to delete cards he no
  longer has). Migration 0414. **Add cards** appends clips or photos to a stack and scans just
  them (the job's `add` mode), keeping the cards and answers it has; a stack can now hold
  both kinds (`source_kinds`, `source_kind` `mixed`, up to 200 sources). **Combine** moves
  another stack's cards, with the owner's answers, and its sources onto this one and deletes
  it: its share page is turned off, and this stack's page is marked out of date
  (`edited_at` after `shared_at`) until **Update page**. **Delete card** is for a card the owner
  no longer has (sold, given away), apart from **Not a card** for a misread: it leaves the
  stack and its total, and its read (`card_key`, name and number) goes on the stack's `gone`
  list so a rescan leaves it out. A card the owner answered about is `fixed`, and a rescan
  gives a card read the same way that answer back. Each card keeps the picture it was read
  from (`source_sha256`: the photo, or the still a clip was held on, stored as a blob), shown
  in its sheet; **Read it again** reads that picture again (the job's `card` mode), and **New
  picture of it** reads a new photo instead, the read of the same card winning over a surer
  read of another in the same picture. A stack with no name of the owner's takes its best
  card's ("Mega Golisopod ex and 3 more") instead of "Card photos".
- **W3d ✅ graded cards** (owner, 2026-12-28: "What about if it was graded as a 10? That isn't
  an option"). The Dec 21 chat's PSA prices came from the assistant reading PriceCharting pages
  by hand; the box asks PokemonPriceTracker (`cards/graded.py`), which tracks sold slabs on
  eBay and Fanatics Collect per company and grade. It is sent the card's TCGplayer product id
  (from TCGdex's price, the identity the catalog already settled) and nothing else, with the
  owner's own key from the **Graded prices** sheet (owner-only `card_prices_api_key`, hidden
  from the debug console by migration 0415; the free plan is 100 credits a day and a card costs
  two, so a scan asks for at most 40 cards, most valuable first, and stops when the key is
  spent or refused, saying so in its timeline). Graded prices live in the match
  (`match.graded`), since they belong to the printing. Migration 0415 adds a card's
  `grade_company` and `grade` (PSA, CGC, BGS, SGC; 10 down to 1, halves included; both or
  neither). A grade is read off a slab's label by `vision.cards` (v2) or set by the owner, and
  a rescan keeps the owner's. A graded copy is worth what that grade has sold for: the
  tracker's current estimate, its median where it flags the estimate an outlier, and **no
  price** when that grade has no sales on record, never the raw price or a neighboring grade.
  A raw card shows what PSA 9 and 10 copies sell for, on its sheet and the share page. Setting
  a grade or picking a printing asks for prices the card lacks (or has older than a week).
- **W4 polish.** The narrated reel on the page (the existing `make_video` recipe over the
  renders), a price for non-Pokémon promos by web
  lookup, telling holo from non-holo copies of one printing (W1 prices the holofoil when the
  catalog has both), and threshold tuning from W1's on-box runs. **Done:** an upload abandoned before it becomes a
  stack is freed. Migration 0416's `card_uploads` records each upload (the row holds its blob
  through `blob_refs`), and an hourly sweep in the API process (`cards/uploads.py`) drops rows
  older than a day and frees each blob nothing else holds, so a deleted stack's clip goes a day
  after its upload. **Done:** holo vs non-holo. `vision.cards` (v3) reads a copy's finish
  (holo artwork, reverse holo frame, plain, or unknown), the catalog's price is that finish's
  TCGplayer variant, and every variant's market is kept in the price (`options`) so the
  owner's **Finish** buttons on the card sheet price it again with no catalog call; a rescan
  keeps the owner's finish (migration 0416's `finish` column). **Done:** the narrated reel.
  **Make reel** on a stack (`POST /api/cards/stacks/{id}/reel`, `cards/reel.py`) counts down
  the top ten priced cards that have a picture, one card a shot (its crop, rank, name and
  price as the caption) with a spoken line each in the owner's read-aloud voice, through the
  slideshow recipe on the box's renderer at 1080×1920. The renderer keeps videos in a chat, so
  the reel gets a real one ("Card reel: …", opened with a note), where asking jerv for music or
  a longer cut works on the same assets; migration 0417's `reel_session_id` and
  `reel_video_id` keep that chat (saved as soon as it is made, so a refused render leaves none
  behind) and the newest render, and `shared_reel_video_id` the reel the share page was built
  with. One Make reel runs per stack at a time. A voice that is down makes a silent reel. The
  stack view follows the render and plays it, says when the share page lacks the finished
  reel, and **Update page** adds it as `reel.mp4`, stored uncompressed so JShare answers its
  byte ranges (`api/jshare_public.py`), which iOS Safari needs to play it. Non-Pokémon promos stay unpriced for now (the owner's
  call, 2026-12-28).
