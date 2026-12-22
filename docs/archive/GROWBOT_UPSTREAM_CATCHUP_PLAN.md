# GrowBot upstream catch-up and dream pictures

> **Status:** Shipped 2026-12 · U1–U5 · migration 0345 (in `0344_growbot_dream_pic.py`) · **Superseded-by:** —

The owner asked on 2026-12-21: *"maybe it's time to look at the grow page again. Like the actual
official web page web app. Because I think they added a thing to allow dreams to have images"*,
and then *"I'm talking about the actual robot web app ... I think the website had the most
up-to-date one"*. Once the findings were in, the brief was: *"take all of this and put it through
a plan, make sure it fits our system well"*. They also set one rule above everything else:
*"The whole point of my implementation is no cloud services for this."*

This plan brings the creature app up to what growbot.dev serves today. It does that without
changing what makes ours ours: everything runs on the box, the phone is only a display, the face
is our own, and the owner's sleep model stays. The one new capability, **dream pictures**, is
painted by the box's own FLUX.2 [klein] 4B through the shared render core. No request leaves the
house.

Parent plan: [`GROWBOT_PLAN.md`](GROWBOT_PLAN.md). How the site is built:
[`growbot/README.md`](../../growbot/README.md) "Upstream and patches".

## 1. Where we stand (measured 2026-12-21)

There are three copies of upstream, each further ahead than the last:

| Copy | Date | What it is |
| --- | --- | --- |
| Our pin, `f1dd1b2` | 2026-11-12 | "app: live copy from 39eb8143 (11-12)". What `growbot/site/` is built from. |
| GitHub `main`, `642b89c` | 2026-12-02 | Last "live copy" commit `3761aba` = build `5JmzhCaJ7ask` (12-01), plus the walk kit (`AGENTS.md`, `train/`, `body/`, `sim/`), which the app doesn't load. |
| growbot.dev, live | 2026-12-21 | 11 of the 68 app files GitHub carries differ from it (`v3/next.html`, `v3/prompts.js`, `v3/dream-stage.js`, `v3/soul.js`, `v3/visual-memory*.js`, `v3/bodyvoice.js`, `v3/agent-face-track.mjs`, `gb-attr.js`, `tester/index.html`, `tester/arm.html`). The newest dated change is 12-21. |

Our `apply.py` run unchanged in a scratch tree (its count check logged rather than raised) gives
the size of the job. Out of 424 replacements, **58 no longer match** against GitHub `main`
(49 in `v3/next.html`, 6 in `v3/prompts.js`, 3 in `v3/visual-memory.js`), and **84 no longer
match** against the live files laid over that tree (62 / 18 / 4). In both cases everything else
applies as written.

The upstream-change watcher (`backend/src/jbrain/growbot/upstream.py`) reads GitHub's commit
feed. It shows how far `main` is ahead, and the changed files, on the Body tab's card, but it
notifies only for policy files. It can't see growbot.dev at all.

## 2. Dream pictures upstream (read from the live code)

- **Prompt** (`v3/prompts.js`, `DREAM-STAGE` fences). When the page sets
  `window.DREAM_PICTURE_ON === 1`, the dream schema swaps its 14 fixed storybook words for
  `"pictures": [one per dream_say sentence, ≤8 words, "me" for himself]`. The length phrases also
  change, so the dream tells 3–4 short sentences (about 45 words) instead of 1–2. A saved custom
  dream template is left alone.
- **Page** (`v3/next.html` `DREAM-STAGE`). At landing, `onDreamPrepare(lines, {PW, PH, scene,
  picture, beats, layout:"grid"})` starts one painting. The mouth waits up to `DS_WAIT_MS` (7 s)
  for it, and then the dream is told line by line over it. A dream that never asked for pictures
  is drawn by the old storybook. Upstream drops the scene field from a dream that asks for
  pictures and draws the storybook from the 14 words found in its `pictures` text. So if that
  painting fails, the storybook has few or no words to draw (U2 fixes this). A breaker (`gb_dpmiss`) stops asking for the rest of the UTC day
  after 3 dreams in a row with no picture shown, or 5 cut short. The "My thoughts" last-dream
  card shows the newest painting (`gb_dreampic`, phone-only, ≤60 KB PNG, tagged with that dream's
  `scratch.lastDream.t`; the cap is 60,000 characters of data URL). Settings has a "Dream pictures" On/Off row (`gb_dreampix`). The fleet
  switch is `/api/config` `da: 1` (`gb_dafleet`).
- **Stage** (`v3/dream-stage.js`). One `POST /api/dream-art` with `{part:"image", panorama:true,
  aspectRatio, script:{panels:[{narration}], scene}, picture | layout:"grid" + beats}`. The
  answer is `{dataUrl, model, usage:{cost}}`, or an error code. A grid dream is one 9:16 image
  split 2×2, one cell per sentence, with a 2.5 % inset per cell. It is reduced to the 96-px face
  buffer, 8 colours per beat with no dither, and panned one cell per sentence, while the eyes
  close and fade over a dithered halo. The stage's own fetch times out at 30 s.
- **Painter** (growbot.dev's `api/dream-art.js`, **not published**). It pins
  `black-forest-labs/flux.2-klein-4b` through OpenRouter, charges the user's credits or uses
  their own `sk-or-` key, and builds the grid prompt (`buildBeatsGridPrompt`). We see only its
  request and answer shapes.

The painter upstream runs is the same model the box already runs locally in ComfyUI. That's the
fit this plan is built on.

## 3. Fit rules (binding for every wave)

1. **No cloud, ever.** Nothing in the creature reaches a third party. No OpenRouter, Groq,
   fish.audio, growbot.dev `/api`, analytics, funnel or store links. The real enforcement stays
   where it is: the sidecar's egress-free `growbot_lane`, and the page's CSP
   (`connect-src 'self' blob:`). Every upstream code path that would call out is either patched
   to the box or patched off. Upstream's names stay in the code, since
   `/api/llm?target=openrouter` is a same-origin call our shim answers with the box's own model.
   Two tests check it:
   - **Static**, on the built bytes (`test_growbot_site.py`), over every built file except the
     vendored assets. Those are pinned by path and SHA-256 and can't be patched, and they carry
     their own toolchain URLs as strings. In the rest, no `https?://`, `wss?://` or `mailto:`
     literal appears outside a reviewed exact allowlist, and neither does a `window.open(`,
     `location.href=`/`assign(`/`replace(` whose literal target carries a scheme or starts
     with `//`. Same-origin paths starting with `/` (such as our `location.href =
     "/camtest.html"`) and `window.open("", …)` are allowed.
   - **Runtime**, in the Dave sim battery. Every request and navigation is logged through a
     dream, a painted dream, a sing-along and a Settings tour, and each one is asserted to be
     same-origin.

   Comment stripping must understand strings, because a naive strip reads the `//` in `https://`
   as a comment and passes vacuously. Without that, there's no strip at all and only the exact
   allowlist. A self-test plants a literal and proves it's caught. The allowlist holds only what
   the site needs: the SVG namespace
   (`http://www.w3.org/…`), the relay's `wss://` and `ws://` scheme prefixes, the robot's own
   setup address `http://192.168.4.1`. (The vendored licence files are already skipped as vendored
   entries.) The runtime check needs a request logger in the sim, which U1 adds. Its painted-dream
   leg runs from U2 on. That catches computed targets a static check can't see.
2. **The phone is only a display** (owner, 2026-11-12). New per-creature state that upstream
   keeps in `localStorage` goes into the box's prefs (`growbot-box.js` `KEYS`), and the dream
   picture is kept on the box with the persona. The live tree has 50 `gb_`/`pb_` key names that
   the pin didn't, plus `gb_music`, `gb_voicectl`, `gb_solo` and `gb_upreflex`, which a plain search for
   quoted names misses. U1 files them as follows:
   - **Creature (box prefs), 25:** `gb_bargein`, `gb_bodyvoice`, `gb_chips_done`, `gb_dreampix`,
     `gb_earpad`, `gb_eyepick`, `gb_face_style` (upstream's `gb_face`, renamed, see the ledger),
     `gb_gainctl`, `gb_gu_off`, `gb_longwalk`, `gb_mouth`, `gb_music`, `gb_nonstop`,
     `gb_ownmoves`, `gb_shortesc`, `gb_showpic`, `gb_solo`, `gb_split`, `gb_tall`,
     `gb_tapstop`, `gb_upreflex`, `gb_voicectl`, `gb_walk_steer`, `gb_walkcm`, `gb_walksteer`;
     plus the prefix `gb_ft_latch_by:` in `PREFIXES`.
   - **Ours:** `gb_explore`, upstream's per-phone explore opt-out. Our box explore pref
     (`__gbBoxExplore`) decides, and U1 fences `EXPLORE_ON` to it. Also `gb_resttall`
     (upstream's rest-tall switch, see the ledger), which our `gb_rest_stand` replaces.
   - **Phone, on purpose:** `gb_mic_raw` (this phone's USB mic), `gb_bld_to` (a reload-loop
     guard), `gb_crash_mark`,
     `gb_bodyvoice_boot`, `gb_bodyvoice_hist`, `gb_dafleet`, `gb_gufleet`, `gb_dpmiss`,
     `gb_dpok`, `gb_dreamtest`. Any key U1 can't place from the code (such as `gb_picmove_in`,
     `gb_fwcode`) is read, filed and listed in `growbot/README.md`.
   - **Never used here (neutralized or replaced):** `gb_attr_*`, `gb_buy_t`, `gb_free_*`,
     `gb_freewarn`, `gb_dream_orkey` (also added to `growbot-box.js`'s drop list beside
     `pb_byok`, so the stage's own-key path, which skips the breaker, can't be taken),
     `pb_lb_wall`, `gb_vm_gen` (live `vmNs` appends `"~"+gb_vm_gen`; our repaired `vmNs` patch returns
     `__gbBoxVmNs` with no generation suffix, and `gb_vm_gen` joins `growbot-box.js`'s drop
     list; reset is the box's, see the ledger), `gb_custom_body_v1` and
     `gb_custom_policy_v1:` (my walk), `gb_dreampic` (the box keeps it), and `gb_brain_bak` /
     `gb_brain_drop`, whose reset undo becomes a box soul checkpoint.
   That takes `KEYS` from 23 to 48. The box caps prefs at 64 keys
   (`backend/src/jbrain/growbot/prefs.py` `MAX_KEYS`), with prefixes counted per key, so U1 raises
   the cap to 128 in the same PR. A test pins `KEYS` at ≤ 64, which leaves the prefixes room.
3. **A render never evicts the LLM.** Pictures go through `ImageRenderService.render_generate`
   and its admission, watchdog and keep-warm (`image_gen/render.py`). If the box can't fit a
   render, the dream gets the storybook, never a smaller LLM.
4. **The owner's decisions stand where upstream decided differently.** Where an upstream change
   collides with one of ours, ours wins and the ledger (§5) says so. Examples: dreams on leave to
   sleep rather than the 12-02 play clock; our face (`growbot-face.js`); our explore
   (`GROWBOT_EXPLORE_PLAN.md`); calibration and policies on the box; flashing from the PWA rather
   than travel cards.
5. **No terminal.** Every switch is a box pref the owner can set from the PWA, or a debug-API
   call. Nothing needs a shell.
6. **The usual gates.** Patches are exact replacements with counts. The sim battery
   (`growbot/sim/`) passes on the rebuilt site. Each new route uses the auth of its tier (internal token for the sidecar's, debug
   token for U4's and U5's debug routes, the owner session for U5's on/off),
   with their security paths tested to 100 %. The fakes follow the repo rules: a `FakeImageGen`
   stands in for ComfyUI, and dream LLM output is faked.

## 4. Waves

### U1 — Re-pin to growbot.dev as of 2026-12-21

GitHub is three weeks behind the site, and the owner asked for the site. The pin moves to
GitHub `642b89c`. The files the site serves newer, minus the ones `apply.py` excludes
(`tester/arm.html` already, `gb-attr.js` from U1), so 9 today, are committed beside the patches
in `growbot/patches/live/`, and `upstream.json` gains a `live` block: `{base:
"https://growbot.dev", taken: "2026-12-21", files: [{path, sha256}]}`.

- `sync.sh` fetches the pinned GitHub commit as today (firmware, policies, and every app file
  the site hasn't changed). It then lays the committed `live/` files over it, refusing any
  whose SHA-256 differs from the pin.
- Every later wave re-runs the sync from those committed bytes, so growbot.dev moving on can
  never block a rebuild.
- Only `sync.sh --refresh-live`, run in a catch-up PR, fetches from growbot.dev. It fetches
  every app path in the pinned GitHub tree, plus every same-origin script, `import` and `src`
  that the served `next.html` and its modules reference. It then pins every file whose bytes
  differ from GitHub's, so a new module (as `welcome-cue.js` and `dream-stage.js` once were)
  can't be missed, and a changed sibling can't stay stale. It fails on a pinned file that is no
  longer served. Both `sync.sh` and `--refresh-live` also write the SHA-256 of every app path at
  the GitHub pin into `upstream.json` (`github_files`), so U5 has a baseline on the box. The build
  itself checks that list against the pinned tree and fails on a mismatch, since CI has no
  pinned tree to test against.

Then the 84 broken replacements are repaired one by one, and the ledger's dispositions (§5) are
applied:

- **Take.** Comes in with the re-pin. It needs only its patch neighbours fixed, and for a
  per-creature key, an entry in `KEYS`.
- **Neutralize.** Patched off at the source, so nothing is drawn and nothing is called.
- **Ours.** Our patch is kept, and upstream's change is fenced out where it collides.

U1 also fixes the watcher's policy filter. Between the two pins, upstream moved `policy/` to a
root `policies/` with an `index.json`, and `upstream.py` matches only `app/policies/`,
`app/policy*.json` and `policy/`. After the re-pin it would miss new policies.

Exit: `sync.sh` is green; `test_growbot_site.py` passes with the §3.1 no-cloud assertions; the sim
battery passes; `growbot/README.md` describes the `live` source; and the Dave sim is driven
through a dream and a sing-along by hand.

**As built (2026-12-22).** The live layer is `growbot/patches/live.py` (`lay`, and `refresh`,
the only op that writes the pin); growbot.dev served 9 files newer than `642b89c`, taken on 2026-12-22 UTC.
Where the build departs from the text above, and why:

- **Fences stripped, not re-pointed.** Upstream's `EXPLORE`, `RESTTALL` and `STT-OR` families
  are cut out with their fences before any patch runs (`STRIPPED_FENCES`), which upstream
  defines as the switch off, byte for byte. Re-pointing `EXPLORE_ON` at our pref would still
  have run X1–X8 beside our own explore patches (they duplicate them, and X7/X8's ear lines
  go with them), and `RESTTALL`'s glide would have fought the owner's rest. Upstream's stand
  tall moved to 40/140, which is the owner's upright rest itself, so the default rest is now
  `STAND_TALL` and `gb_rest_stand = tall` keeps the old 50/130 stance. `gb_explore` and
  `gb_resttall` go with their fences.
- **Brain reset through the box, its undo kept by the sidecar.** Upstream's reset forgets
  pictures by moving `gb_vm_gen`, which our namespace never does, so `gb_vm_gen` is dropped at
  load and the re-pin hid the row; its own PR brought it back as the ledger's box call. One
  change from the ledger: the sidecar, not the page, keeps the reset's checkpoint id, for that
  phone alone, so the page can name no checkpoint at all, and the pull's `undo_s` keeps the Undo
  across a reload for the rest of its ten minutes. The undo has no `checkpoint` field from the
  page, and the phone's reset checkpoints are pruned in their own bucket (`PHONE_KEEP`), not
  against the owner's `AUTO_KEEP`. The dream picture's part waits for U2.
- **Two state lines out of the system text.** Upstream's eye-pick line and learned-facts recall
  joined the cached system message; both move into the turn's own message.
- **Upstream removed `looksLikeMeta`**, so our tightening of it is gone with it; the barge-in
  stays opt-in per phone (`gbOptIn("gb_bargein")`), and Cut 2 (words no longer set his goal) is
  taken: our seek and explore paths set goals from the reply, not the ear.

### U2 — Dream pictures, painted on the box

- **Painter state.** A new internal route, `POST /internal/growbot/dream-art/state` (POST like
  `soul/state`, through the sidecar's `_api_post`), returns
  `{on}`. `on` is true when `app.state.image_render` is set, `installed(GEN_MODEL)` is true
  (`flux2-klein-4b`, `image_gen/render.py`). (Image models can't be switched off one by one
  today, so "image generation off" means the klein weights aren't installed or ComfyUI isn't
  wired: an On-box models uninstall in the PWA. Per creature, the `gb_dreampix` row turns
  pictures off.) At paint time a `ModelNotInstalledError` maps to 503 `off`, never a 500 that would count
  against the breaker. The sidecar caches the answer for 60 s.
- **Switch.** `/api/config` gains `da`, `gu` and `updatedAt`, all in this one change.
  `config_route` now takes the request.
  - `updatedAt` is needed because upstream's `_dsCfgSee` and `_guCfgSee` ignore any answer
    without it.
  - Once `updatedAt` is present, upstream turns its automatic get-up off (`_guOff`) on a
    fleet-armed load unless `gu` is `1`, and on a URL-armed load when `gu` is `0`. `gu: 0` turns it off even for a phone armed by the `?getupauto=1`
    URL switch. `gu` is sent as `0`, on purpose. Our patches keep upstream's
    automatic get-ups off, and only the Body tab's Get up runs (`gbBoxGetupOn`), while `gu: 1`
    would arm the fleet get-up on every phone. A sidecar test asserts that `gu` is present whenever
    `updatedAt` is.
  - `da` is the painter state, and `0` for a session with no persona (a G2 phone), so those
    phones never load the stage. It's never the persona's pref. The stage has to load
    for the Settings row to show, so a `da` that followed `gb_dreampix` would hide the row the
    moment the owner turned it Off, and it could never be turned back on.
  - The stage loads at boot only when `gb_dafleet` is already `"1"`. So the sidecar adds `da`,
    from its 60 s cache, to its answer for `/api/box/persona/state`. The api's own state answer,
    which every hold check reads, is left alone. That answer carries `da` and nothing else new,
    because the route is also the page's regular poll, so it stays lean. `growbot-box.js`, whose pull is a
    synchronous XHR that runs before the stage loader, writes `gb_dafleet` from it. A new phone's first load then
    has the stage too.
- **The page has no money in it.** `_dsDev` returns a constant marker when the stage loaded,
  `_dsDa !== 0`, and `gb_dreampix` isn't `"0"`. The free-brain, energy-wall and own-key tests are
  removed. `_dsPixShow` is true when the stage loaded and `_dsDa !== 0`, and the row is worded
  *"He paints his dreams on the box."* `_dsPic` becomes `!!_dsL && !!_dsDev()`. There's nothing
  to charge here, so `gb_dpok` no longer gates whether a dream says what to paint, and a phone's
  first dream asks for pictures like every later one.
- **The storybook stays.** Upstream's `_dreamPic` swaps the scene field out for `pictures`, and
  the landing then builds the storybook words only from the `pictures` text, filtered through
  the 14 words. So a failed painting often has few or no storybook words. Two patches fix it:
  - `_dreamPic` keeps `DREAM_SCENE_FIELD` and its ask, `DREAM_SCENE_ASK`, beside the pictures
    field, a few tokens more. Without the ask, the model often leaves the field out.
  - The landing line that sets `_sc` joins `o.scene` with the words found in the `pictures`
    text, instead of overwriting it.
- **The breaker.** Upstream's breaker protects a paid account. Ours only protects the dream from
  waiting on a painter that keeps failing. A 503 (`busy`, `no_room`, `off`) is an honest "not
  now", so a patch in `dream-stage.js` `_settle` skips the `gb_dpmiss` count when
  `rec.hs === 503`. (`gb_dpok` needs no patch, because `_dsPic` was its only reader.) Real
  failures (500, a timeout, a picture never shown) count as upstream does, with the same
  3-and-5 daily limits. A sim test covers the patch.
- **Sidecar** (`growbot/server/serve.py`). `POST /api/dream-art` drops any `x-openrouter-key`
  or `x-pb-device` header unread, and caps the body at 16 KB. It truncates beats to 4, each beat and
  `picture` to 120 characters (the stage's own limit) and each narration line to 400, rather
  than refusing,
  because a refusal is a counted failure. Like `POST /api/box/dream`, it first asks
  `/internal/growbot/soul/state` whether this phone still holds the persona, and passes on 409
  `moved` or 404 `gone`. A G2 session (no persona) gets 503 `off`, so its dreams stay
  storybook. It then forwards `{persona, beats | picture | narration+scene, aspect, op}` to
  `POST /internal/growbot/dream-art` with `growbot.token`, on two dream-art executors of one worker each: one for phone paints and
  one for the box's own paints (U3), so a 90 s box paint never queues a phone's paint past the
  stage's 30 s. A warm (`op: "warm"`) is fire-and-forget at the api: it starts the warm task and
  answers 202 at once (or 503 `busy` or `off`), so it never holds a sidecar worker. A `no_room`
  refusal is only known once the task is admitted, so it's logged from inside the task.
  The sidecar's own call failures are remapped: `http_call` reports them as 503, which the
  breaker would skip, so the sidecar sends 503 only when the api's body says `busy`, `no_room`
  or `off`. A timeout becomes 504 `slow`, and `down` or `broken` becomes 500.
  The sidecar computes a paint's remaining budget when it dispatches the call, not when the
  request arrived, and each call's timeout is that budget plus 5 s. `_api_post`'s 10 s default is too short, and the
  2-worker soul pool would stall every phone's persona poll and hold check behind a paint. It
  answers `{dataUrl,
  model: "flux2-klein-4b", usage: {cost: 0}}` or a 503 code.
- **Api** (`backend/src/jbrain/growbot/dream_art.py` plus the internal route). The api builds
  our own prompt, since upstream's isn't public. Every prompt carries a pixel-art storybook style
  line and "no text or letters". The api renders through `render_generate(model=GEN_MODEL,
  resolution=…)`, never the 9B HD model. The resolution starts at `small` (9:16 is 448×768,
  so a grid cell is about 210×360), because a grid cell at tiny (about 150×243) is far below
  the 512 px the render core treats as its smallest useful size, and upstream probed the grid at
  1024×1824. U4 decides between tiny and small by
  measuring how well each keeps to the grid. There are three request shapes, the three the stage really sends:
  - **Grid** (3–4 `beats`, `layout: "grid"`): `aspect="tall"` (9:16), four cells in reading
    order with a 2.5 % gutter. With 3 beats the fourth cell is asked for as a quiet background,
    and the stage's `gridGeometry`, which crops only `n` cells, never shows it. The cell marked `me` carries a description of the creature's look
    (a short line per face, from the persona's face pick).
  - **Picture** (one `picture`, when fewer than 3 beats came back): one scene at
    `pickArtAspect`'s aspect.
  - **Scene and narration** (no `picture`, from a saved custom dream template that `_dreamPic`
    leaves alone): the 2–4 scene words and the told sentences, at `pickArtAspect`'s aspect.
  The aspect maps to the nearest one the render core has: 21:9 and 16:9 to `wide`, 3:2 and 4:3
  to `landscape`, 1:1 to `square`, 3:4 and 2:3 to `portrait`, and 9:16 to `tall`. The stage's
  `stripGeometry` crops rather than stretching, so a near aspect is fine. In kid talk (the api reads
  the persona's `gb_talk` pref, already a box pref) the prompt adds a gentle line: soft colours,
  nothing frightening.
- **Busy, and the warm-up.** The render core has one lock shared with songs, RPG art and the
  Images screen. A dream must never queue behind a track and then time out at the stage's
  30 s.
  - The render core gains `warm(model)`: one throwaway 1-step tiny render (`render_generate`
    gains a `steps` override for it, since `GenSpec` takes the catalog's steps today) through the same
    admission, so it refuses when there's no room and never evicts the LLM. It then leaves the
    model on the owner's keep-warm timer. A warm never waits for the lock: it calls
    `render_generate(lock_wait_s=0)` and answers 503 `busy` at once if anything holds it. It
    counts as "a warm of ours in flight" only once it holds the lock. A test covers a warm
    posted while a song holds the lock.
  - `dream_art.py` keeps a handle on its own warm while it's in flight. A paint that arrives
    then awaits that warm for up to 20 s (inside the stage's 30 s) and paints right after it.
  - A paint with the lock held by anything else (`ImageRenderService.busy()` and no warm of ours
    in flight) answers 503 `busy` at once, as song covers do. That check is best-effort, so the
    render core also gains a bounded lock wait: `render_generate(…, lock_wait_s=…)` gives up
    with `busy` when the paint's remaining budget (≤ 20 s from the request) runs out.
  - Each paint carries a hard deadline: the request states its remaining budget, at most 28 s,
    just under the stage's 30 s. The api runs the paint, lock wait included, under
    `asyncio.timeout(budget)`. Cancellation is the interrupt: `_budgeted`'s `finally` already
    settles a failed render, which interrupts ComfyUI. So no picture keeps painting long after
    the stage has given up, and no render identity is needed. (The sidecar's outbound calls are
    blocking, so the api can't learn that the phone went away; the deadline stands in for it.)
    The side effect: a failed or cancelled render frees the model at once, so the next dream
    starts cold. U4 measures how often that happens.
  - A refused admission answers 503 `no_room`.
  - A missed deadline is not an honest "not now". When the api's deadline expires, or the
    sidecar's call to it times out, the answer is 504 `slow`, which the breaker counts, so a
    painter that is always too slow still trips it. Only `busy`, `no_room` and `off` are 503.
    Tests cover each status.
  - When the owner's keep-warm is 0, `warm` does nothing: the model would be freed right after
    it, and the dream would pay two cold loads.
  - Tests cover each of these.
  - The trigger is a page patch in `dream()`: post `/api/dream-art {op: "warm"}` as the dream
    call goes out, when `_dsL && _dsDev()` is true and `gb_dpmiss` doesn't show today's
    breaker limit reached, and never when `_gbPackGo` or `_gbCannedGo`
    is set (the hand-over and the canned landing make no live painting).
  - `gbDreamCall` clears `_gbCannedGo` as soon as it hands back the canned answer, which is
    before the landing runs. So `dream()` captures it first, in a per-dream variable
    (`var _gbBoxLand = _gbCannedGo`, kept in the landing's closure as `_dgen` is). `_dsStart` is
    skipped when `_gbBoxLand` is true, with the sleep screen up or down, because a canned
    dream's picture comes from the box (U3). The U3 landing patch is gated on the same variable.
    Both cases are tested, including a canned landing with the screen down. The sidecar can't tell
    a dream from other `/api/llm` traffic, so the page has to say. The dream call itself (1,000
    tokens, a 90 s timeout; about 50 s measured once on the box) then covers the model load.
- **The kept picture.**
  - `_dsKeep` posts its quantized PNG (already under 60,000 characters, with its half-size
    retry) to `POST /api/box/dreampic {persona, ld, png}`. That route has the same soul-state
    check and its own 64 KB cap.
  - The box stores it inline: a migration adds a nullable `dream_pic` text column (the data URL)
    and `dream_pic_ld` bigint to `app.growbot_personas`, under the table's existing owner-only
    RLS. Storing it inline means there's no blob lifecycle: a replace overwrites it, deleting the
    persona deletes it, a reset brain nulls it, and a duplicate doesn't copy it.
  - `dreamPicHTML` builds its HTML synchronously, so it can't wait on the box. The boot's soul
    pull (`GET /api/box/persona`) also returns `{ld, png}` into `window.__gbDreamPic`. `_dsKeep`
    updates the same variable, and `dreamPicHTML` reads only that variable. On a boot that skips
    the soul GET because a write is pending (`keep`), a one-off `GET /api/box/dreampic` fills
    the variable instead.
  - A G2 session never has a picture, because its paints get 503 `off`.
- **Our face during a painted dream.** `growbot-face.js` draws over the pixel buffer at full
  resolution. So the call to `_gbF.draw` (apply.py's face patch) is skipped on any frame where
  `_dsFrame(t)` said the stage painted it, and
  the stage's own closing eyes show. When the dream ends, the face comes back as it does from
  the sleep screen.

The Dave sim answers every `/api` call from its own in-memory box (`growbot/sim/dave_sim/box.py`),
so U2 gives it the same answers: `da`, `gu` and `updatedAt` in its config, `da` in its persona
state, the picture on its soul pull, `/api/box/dreampic`, and a fake painter for `/api/dream-art` that returns
a fixed PNG, a 503 or a delay on cue.

Exit, checked in the Dave sim:
- A dream is painted, told over its picture, and shown on My thoughts after a reload.
- With the klein uninstalled, the same dream tells as a storybook and the Settings row is
  hidden.
  With the row turned Off and back On, pictures come back.
- A song render in progress gives the dream a storybook, and the next dream is painted.

Unit tests cover the route's auth (100 %), the caps and truncation, the header drop, the soul
check, the three request shapes, the aspect map, the prompt builder (kid and grown-up), `warm`
and waiting on it, the busy and no-room answers against `FakeImageGen`, and the `dream_pic`
columns' delete, reset and duplicate behaviour.

**As built, the box's half (U2a, 2026-12-22).**
- The render core gained `warm(model)` and `render_generate(steps=…, lock_wait_s=…)`. Past the
  wait it raises `RenderBusyError`. At 0 it never waits, and it counts a queued waiter as busy
  too.
- A paint's lock wait ends `PAINT_MIN_S` before its budget does, so a core that never frees
  answers `busy` (not counted) rather than `slow` (counted). After waiting on its warm, a paint
  checks again whether something else took the core.
- The api limits each creature, whatever its page does: a paint every `PAINT_EVERY_S`, at most
  `PAINTS_PER_DAY`, and a warm every `WARM_EVERY_S`. Past a limit it answers 503 `busy`.
- A kept picture must be a whole PNG data URL (the route and the column's CHECK both match it
  end to end), because the page builds its `<img>` as HTML. Its dream time may be at most a day
  ahead.
- The painter is `growbot/dream_art.py` (`DreamArt`, `build_prompt`, `core_aspect`). The routes are
  `api/growbot_dream_art.py`: `dream-art/state`, `dream-art` (paint or `op: warm`), `dreampic`
  and `dreampic/get`.
- The `growbot_dream_pic` migration adds `dream_pic` / `dream_pic_ld`, with a CHECK that holds the column to a PNG
  data URL of at most 64 KB that names its dream.
- The soul pull carries the picture as `picture: {ld, png}`.
- Like the soul routes, the api checks again on every paint and picture that the phone holds the
  persona, and doesn't rely on the sidecar's check alone.
- Every reset that clears memories (the owner's, the phone's) clears the picture. An undo or
  restore brings back no old one.
- A picture for an older dream than the kept one is answered `kept: false` and changes nothing.
- Kid talk is every creature whose `gb_talk` isn't `grownup`, as upstream's own `gbTalkGrown`
  reads it.

**As built, the page's half (U2b, 2026-12-22).**
- The page patches are `apply.py` `DREAM_ART_PATCHES`; `growbot-box.js` writes `gb_dafleet`
  from the persona state's `da`, fills `window.__gbDreamPic`, and adds `gbBoxKeepDreamPic` and
  `gbBoxDreamWarm` (which reads `gb_dpmiss` for today's limits itself).
- The sidecar forwards only the stage's words (beats, picture, narration, scene, aspect), so no
  header or other field of the stage's request reaches the api. It doesn't ask `soul/state` first:
  the api checks the holder on every paint (U2a), and the sidecar passes its 409 `moved` and 404
  `gone` on.
- One paint executor so far, of one worker. U3 adds the box's own beside it. The budget is taken
  when that worker picks the call up. A paint left with too little to paint in, or arriving with
  one paint running and another queued, is 503 `busy` (another dream's wait, not a slow painter).
- The painter state the sidecar asks names the asking phone, as every internal growbot route
  wants, though its answer is the box's and is kept a minute for every phone.
- A 503 counts toward neither of the breaker's limits, cut or missed.
- The Dave sim's box paints only when a run sets `paints`, since a staged dream changes how the
  landing plays and the stock runs are timed on the plain one. `paint_refusal` and
  `paint_delay_s` give a refusal or a slow painter on cue.
- Checked in headless Chromium against the sim's box (no body): the page loaded the stage from the
  box's `da`, warmed the painter as the dream call went out, asked for the told dream's pictures
  and kept the picture on the box. The exit's sim scenarios, which need the sim body, are run with
  U4 on the box.

### U3 — Pictures for the dreams the box dreams

Since 2026-11-14 a visit the page left undreamed is dreamed by the box an hour later
(`POST /api/box/dream` `op: "later"`). The next open lands that answer at once with no model
call, behind the sleep screen. The stage never runs there, because `_dsStart` returns early
while `_wakeGateUp` is set. So the box paints these dreams itself, and the page finishes them the
way the stage would:

- **The hand-over.** The handed-over call is the one `dream()` would have made, so with U2 it
  asks for `pictures` whenever the painter was on at hand-over. The hand-over body also carries
  the page's `PW`/`PH`. The box can't run the page's sentence splitter (`_dsLines`), so it
  decides the shape from the `pictures` count (3–4 make a grid; fewer, one picture at
  `pickArtAspect`'s aspect) and returns that shape, `{grid, n, aspect}`, with the picture. The
  landing uses the box's shape, not its own count.
- **The paint.** When the box's call finishes and its answer carries `pictures`, the sidecar
  asks the api for the painting right away, with the same busy and no-room rules, and keeps the
  raw PNG in memory beside the answer. This paint is always cold: it runs about an hour after
  the visit, long past keep-warm, and no warm-up ran. Nobody is watching a stage, so it doesn't
  take U2's 28 s deadline. It has its own, 90 s, enough for a cold klein load (U4 measures this
  case). So the internal route accepts a budget up to 90 s from this caller, and up to 28 s from
  a phone's paint. The dream is marked ready as soon as its words are in. An
  open during the paint waits for it for min(what's left of `DREAM_WAIT_S`, a new
  `DREAM_PIC_WAIT_S` = 15 s), then takes the words without the picture, and that dream stays unpainted. The words are never
  lost to a slow paint.
- **The landing.** `op: "open"` hands back `{raw, print, pic, shape}`. `gbBoxDreamOpen` keeps
  `pic` and `shape` in `_gbCanned` beside `raw`, and `dream()` captures them with `_gbBoxLand`
  before `gbDreamCall` clears `_gbCanned`. A landing patch imports
  the same module URL the loader uses (`/v3/dream-stage.js?v=…`, so the browser doesn't load a
  second copy) and runs the same steps as the stage's `_paint`: `rasterizeGridStrip` or
  `rasterizeStrip` (by the box's `grid`), then `quantizeDreamStrip`, at this page's
  `PW`/`PH`. It encodes
  the result the way `_dsKeep` does (with its half-size fallback) and posts it to
  `/api/box/dreampic` with the `scratch.lastDream.t` the landing just wrote. My thoughts then
  shows that dream's picture in the stage's own 8-colour look. The persona's kept picture is the
  newest dream's, as it is for a dream told on the stage.
- **Unpainted.** If image generation was turned off, or the box had no room, the dream lands
  unpainted, and My thoughts shows the dream with no picture.

The Dave sim's box answers every `box/dream` call with `{ok: true}` today, so U3 makes it emulate
the hand-over: `op: "later"` stores the call, and `op: "open"` returns `{raw, print, pic, shape}`,
with a picture, none or a delay on cue. The sidecar's own paint after the box's call, an open
during a paint and a failed paint are covered by `serve.py` unit tests, not the sim.

Exit: a dream handed over by a closed sim page opens on the next visit with its picture on My
thoughts, with the sleep screen up and with it down, and no second, live painting is asked
for. Unit tests cover the paint after the box's call, an open during the paint (the words land
in time, without the picture), a failed paint (the answer still lands), and a persona moved
since the hand-over (nothing is kept).

**As built (2026-12-22).**
- The hand-over carries `pw`/`ph`; without them, as from a page before this, the box paints
  nothing. The box paints only an answer that names `pictures`, so a dream handed over while the
  painter was off, or from a saved custom template, lands unpainted.
- The shape follows the stage's rule from the pictures alone: 3 or 4 make a grid with a cell
  each, and fewer make one picture of the first at `pickArtAspect(n)` (ported to `serve.py`),
  with n the number of pictures, since the dream asks for one per sentence.
- The box's paint is `{later: true}`: the api takes a budget up to `BUDGET_LATER_MAX_S` (90 s)
  and a lock wait up to 30 s only with it, and refuses a phone's paint past 28 s. It runs on its
  own executor and counts against the creature's paint limits like any other.
- A new hand-over, or an open that lands the dream, drops the paint: one still queued never
  starts, but one already painting runs on to its end (the sidecar's calls are blocking), and
  its picture is thrown away. Meanwhile a phone's paint is answered `busy`. U4 measures how
  often an open outwaits the 15 s.
- The landing (`gbBoxLandPic`, apply.py) imports the stage by the URL its loader recorded
  (`window._dsMod`), so a page whose stage never loaded keeps no picture. The Dave sim's box
  emulates the hand-over only when a run sets `hands_over`, so stock runs make no dream call
  they didn't plan.
- Checked in headless Chromium against the sim's box (no body): a hidden page handed its dream
  over with its buffer size, the next open landed it with the box's picture and kept the
  quantized picture on the box, and no live painting was asked for. The sleep-screen-up case
  and the sim-body exit runs are U4's, on the box.

### U4 — Measure and tune on the box

The debug API gets `POST /api/debug/growbot/dream-art` (debug token), which paints a fixed
four-beat dream and returns its timings. Measure klein 4B at 9:16, tiny and small, cold and warm, beside
each engine the owner runs (standard, Flash-Next/Qwen4, Gufo). `DS_WAIT_MS` (7 s) is upstream's
cloud figure. If our warm render misses it, a patch raises the wait to the measured p90 plus a
margin, capped at 20 s. U4 also settles the resolution: four-beat grids are painted at tiny and
at small, and the one that keeps to the 2×2 grid (cells apart, one subject each) is chosen,
taking time into account. If neither keeps to the grid reliably, grid dreams fall back to one
picture. That takes a `_dsStart` patch that sends `picture` instead of `beats`, because the stage
picks the grid whenever there are 3 or more beats. If the warm-up at the dream call can't hide the cold start, it moves
earlier, to the first reply of a visit. That's only while the painter is on, and the
keep-warm timer still unloads it. The owner then tries one dream per talk mode with a real robot,
and the results go into `growbot/README.md`.

Exit: the measured numbers are recorded in `growbot/README.md`, and `DS_WAIT_MS` and the resolution are set from them.

**As built (2026-12-22).** The probe route is in: `POST /api/debug/growbot/dream-art`
(`DEBUG_ACCESS.md`) paints the fixed dream at `tiny` or `small` and answers a cold and a warm
paint's seconds and the picture. The owner judged the pictures on the box good as they are
("this is a thing that works very well on the box"), so the measuring and the tuning it would
decide were not run; the route stays for the day they start coming back slow. The owner did
name the one gap, the painter not loaded yet, and it is closed without numbers:
- A paint that finds the painter cold starts the load as a warm (shielded) and paints after it,
  so a paint that runs out of time leaves the painter loading instead of cancelling the load
  with it, and the next dream's paint is warm (`render.is_warm`).
- Such a paint answers `cold`, a 503 like `busy`, which the stage's breaker does not count:
  three `slow` in a day turn pictures off, and a load is not a failing painter.
- With keep-warm 0 in Settings the warm does nothing, so every paint is cold, as before.

### U5 — Watch growbot.dev, not just GitHub

`upstream.py` gains a second check, run on the same 12-hour cadence through the shared
SSRF-guarded fetcher's `WebFetcher.fetch_bytes`: raw bytes with no reader fallback. Never
`fetch()`, whose fallback reaches Tavily, a cloud service. It hashes the same set `--refresh-live`
covers (every app path of the GitHub pin plus the modules the served `next.html` references,
a few MB twice a day) and compares each one with its `live` hash if it has one, and with
`upstream.json`'s `github_files` hash otherwise. Nothing is fetched from GitHub for it. When a file moves, the owner
gets one notification per new set of hashes, and the Body tab's upstream card lists the files
that moved. `GET`/`POST /api/debug/growbot/upstream[/check]` report it too. The box still never
pulls code. Bringing it in stays a sync PR, as today.

This is a plain file read of growbot.dev's public pages, not a service the creature uses, and
nothing the box runs depends on it. It's still an outward request, so it's **off by default**, and the
owner turns it on from the Body tab's upstream card if they want it.

Exit: a stubbed changed `next.html` raises exactly one notification, and an unchanged one raises
none. The tests use recorded bytes and no network.

**As built (2026-12-22).**
- The read is `jbrain/growbot/upstream_site.py`, run by the same `UpstreamWatch` on the same
  cadence, apart from the GitHub check: a failure of either leaves the other's answer standing,
  and a failed read keeps the last good list with its error.
- What the box never takes rides in the pin as `live.not_taken` (written by `live.py refresh`,
  checked against `apply.py` `EXCLUDED` and `NOT_TAKEN` by a test), so the api never loads
  `apply.py`. A test also holds the api's reference patterns to `live.py`'s.
- A GitHub file the site doesn't serve (the repo's README) is not news. Only a live-pinned file
  can be `gone`.
- The notification names the set by a digest of each file's path, change and served hash, so
  a file that moves again is told again.
- Turning it off forgets the list, so the card never shows a stale one.
- Site text is untrusted, so the read is bounded: reference patterns are linear (a static import
  is matched at its `from "x"`, here and in `live.py`), only hashes are kept, a file is capped at
  6 MB and 30 s and a cut one is refused, the whole read gives up after 180 s, and a redirect off
  `https://growbot.dev/` makes the read unreadable rather than hashing another host's bytes.
- The debug probe refuses blank beats (422) instead of painting nothing.

### Sequencing

U1 lands as a single PR. The in-progress growbot plans (explore, vision, policy drive) add
`apply.py` patches against today's pin, so any of their PRs still open then rebases onto U1's
repaired anchors. U2–U5 follow in order. U5 is independent and can land any time after U1.

## 5. Ledger: what's new upstream since our pin

Dates are upstream's own. **Take** = comes with U1. **Switch** = comes with U1, off until its
`?flag` or pref is set, and the flag is a box pref. **Neutralize** = patched off (cloud, money or
growbot.dev's accounts). **Ours** = our existing design wins, and upstream's change is fenced out
where it collides.

| Upstream change | Disposition | Note |
| --- | --- | --- |
| 11-30 dream stage, 12-01/02 painted grid, My thoughts picture | **Take → U2/U3** | Painted on the box, never by growbot.dev or OpenRouter. |
| 12-02 dream play clock (dream after ~15 min of active play) | **Ours** | The owner's 2026-11-12 sleep model: dreams come on leave to sleep, the long-visit nudge and the box's hour-later dream. |
| 12-16 words first (a child's evenly pitched voice no longer read as humming) | **Take** | High value for the kids' creatures. |
| 12-14 non-stop talk is sampled (radio or TV no longer sends a clip every 12 s) | **Take** | Spares the box's whisper and LLM. |
| 12-14 ear off means no sound sense; 12-15 ear back | **Take** | |
| 12-16 second-chance clips, split hold, talk frees the minute; 11-29 hold ceiling; 1113 the you line stays; 11-29 listening and thinking cues | **Take** | Ear and turn-taking fixes, display only or local. |
| 12-14 barge-in; 12-01 barge (log only) | **Take** | |
| 1117 music he hears, speech that sounds sung; 12-16 songs over live music, ask then sing, sung note names | **Take** | The words go through our Kokoro shim (`/api/fish-tts`), which takes the speed the page sends. The sung notes are the page's own local audio (`singNote`). |
| 1117 voice control (emotion sets pitch and speed) | **Take** | Same shim. The page sends Fish speed and volume, not pitch, so U1 checks what reaches Kokoro and whether emotion is audible. |
| 12-20 blurry (a soft frame is labelled `blurry`) | **Take** | |
| 12-16 event eye; 11-17 let GrowBot pick his camera (eye pick) | **Take** | `gb_eyepick` joins `KEYS`. |
| 12-20 hold to pause | **Take** | |
| 1117 reset his brain (two taps, undo) | **Take, through the box** | Upstream's reset bumps `gb_vm_gen` to clear the pictures, which our `vmNs` patch makes a no-op. So U1 patches the reset to one explicit box call, `POST /api/box/persona {op: "reset"}`. That call takes a box checkpoint (checkpoints already hold the soul and memories), then writes the fresh soul and clears the persona's visual memories, and, from U2, its `dream_pic`. Undo brings back the soul and memories but not the old dream picture; the next dream paints a new one. The reset answers with that checkpoint's id. Undo is `{op: "undo", checkpoint}`, and it restores only the checkpoint this phone's own reset just returned, only while this phone still holds the persona, and only within 10 minutes. The checkpoint id is held in page memory only, so the undo is gone after a reload, and upstream's "you can undo this for 7 days" copy is patched to match. Owner and debug restore stay as they are. Nothing is kept on the phone. This is a new phone-side authority over the soul, so its tests are security paths, at 100 %. |
| 12-14 his pictures go in the soul file | **Take** | The soul file download carries the persona's box-kept memories. |
| 1125 owner guard (a name correction isn't a new person) | **Take** | |
| 1129 body help, fault-only pill, motion denied; 1130 stability 1 and 3; 11-25 crash marker | **Take** | Robot and relay robustness. U1 checks that our relay (`serve.py`) passes on the hello and boot fields these read, or patches them to what it does. |
| 1113 always try, G5 fresh check, reflex, reflex bound; 1114 F1–F4, get-up for the fleet | **Take** | `gu` in `/api/config` is ours to answer. U2 sends `gu: 0` with `updatedAt`, which keeps upstream's automatic get-up off (`?getupauto=1` included), as our patches already do. The Body tab's Get up is unaffected. |
| 1116 rest tall (on by default: a finished walk or face-follow glides to the tall stance and lets go) | **Ours** | The owner's 2026-11-18 "more upright" rest (`REST_STAND_PATCHES`) and its PWA setting `gb_rest_stand` decide how he rests. U1 fences upstream's `RESTTALL` to that pref, so the rest glide runs only when `gb_rest_stand` asks for it. |
| 1116 long walk, stand tall default (N = 40); 1129 tap during a walk; 12-01 reflex hoist, cut 2 (words no longer set his goal) | **Take, check against ours** | The tall stance reads the box's calibration. Cut 2 is checked against our seek and explore patches in U1. |
| 1113 explore X1–X6, 1114 goals | **Ours** | `GROWBOT_EXPLORE_PLAN.md` owns exploring. Only changes that don't touch the explore quiet branch come in. |
| 1121 gain control, 1129 spin gain, 1122 short escape, 1129 tap stop, 1130 his own moves, 1114 body voice, 12-16 walk steer, 1113 ear pad, mic raw | **Switch** | Off, as upstream ships them. Each flag is a box pref, except `gb_mic_raw`, which is about this phone's USB mic and stays on the phone (§3.2). |
| 11-29 my walk (a builder's custom walk from `tester/mywalk.html`) | **Ours** | Policies come from GrowBot_Training through the Body tab. `mywalk.html` isn't served. |
| 12-02 wheels reverse, round 2, 12-06 wheels open | **Take** | Inert on our legs robots, and kept so a wheels body would work. |
| 12-14 face (his style), mouth | **Ours for the face; take for `pixel`** | `growbot-face.js` draws our faces. Upstream's style settings apply only when the persona wears `pixel`. Upstream stores the style JSON in `gb_face`, which `growbot-face.js` already reads as the face name, so U1 renames upstream's key to `gb_face_style`. Only that key joins `KEYS`. |
| 1116 phone only; 1117 full screen on Android; 1117 Android Firefox shrink; 1209 one way back (a held tab) | **Take** | |
| 11-30 local brain backoff and full-size check | **Take** | Harmless: our page's brain is the box. |
| 1121 simple paywall, free heads-up; 12-01 the wall door; 1114 free brain park, Groq park; 12-21 paid first; 1201 Fish in Settings, the key saves as it lands; 12-14 members; 12-14 UX keep's "paid tap" | **Neutralize** | Credits, accounts, OpenRouter, Groq and fish.audio. Our shim never answers a paid lane, so these rows stay hidden and their calls are patched out. UX keep's tap rule itself is taken. |
| 12-15 new place without a card; 12-09 boomer (the adopted box's line) | **Neutralize** | growbot.dev's travel cards and adoption flow. Our robots are flashed from the PWA. |
| `gb-attr.js`, analytics, Vercel insights, funnel `t.js`, feedback widget | **Neutralize** | `gb-attr.js` is new since our pin, so U1 adds it to `EXCLUDED` and patches out its script tag (its one caller, `gbAdTag`, is already behind a `typeof` check). The rest are already excluded or blocked by the CSP. U1's test makes all of it explicit. |
| 12-15 front door help row (growbot.dev/help, Discord, email); the kit sheet's "See the kit" store link and the `artoftheproblem.com/cart/` buy flow; the growbot.dev `/start` brand link, `/watch` and `/move` links; the own-key row's `openrouter.ai/keys` link; the local-brain URL row (`your-tunnel.example`) and its readers `_lbRead0` / `_lbRead`, which build `"https://"+u` | **Neutralize** | The CSP doesn't stop a link. These rows and links are patched out, and U1's anchor test holds them out. |

## 6. Risks

- **Licence (settled).** The site's newer bytes carry no licence file of their own. The owner
  confirmed with upstream's author (2026-12-21) that the website is under the same licence as
  the GitHub repo, PolyForm Noncommercial 1.0.0. They're used on those terms, pinned by hash
  and kept in this private repo (`growbot/patches/live/` and the built `growbot/site/`).
- **Patch churn.** The site moves every few days. U1 pins one snapshot, and U5 only notifies.
  Each later catch-up is its own reviewed sync PR, so the box never runs unreviewed upstream
  code.
- **Painting time.** Upstream's 7 s wait assumes a warm cloud GPU. U2's warm-up and U4's
  measurement exist because a cold klein load on the box can take longer. The storybook fallback
  means a slow picture costs nothing but the picture.
- **Sharing the painter.** Songs, RPG art and the Images screen use the same render core. A dream
  never waits behind them (U2's busy check), so on a busy evening a dream tells as a storybook.
- **Content.** Pictures are drawn from the creature's own dream words, in kid talk too. The
  prompt's kid line and our existing dream prompt are the guard, and U4's owner test checks it.
