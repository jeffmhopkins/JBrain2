# GrowBot on the box — a LAN-only brain for the desk robot

> **Status:** In progress · **Last verified:** 2026-12-31 · Dave reads a book aloud (`read`, `growbot-read.js`) · **Waves:** G1✅ G2✅ (built; first real flash pending) G3◻️ G4✅ (G4a✅ G4b✅ G4c✅ G4d✅) G5◻️ · personas stand apart from the robot body (owner, 2026-11-10)

The owner's ask (2026-11-10): *"I want to run it similar to my local jpanel and jwall … I
want everything in this repo under a sub dir"*, after *"I don't want to send data beyond my
local network, and want more control over the settings."* The robot is a GrowBot
(growbot.dev) kit: a Raspberry Pi Pico 2 W on a Waveshare Pico Servo Driver with two MG90S
servos, whose "creature" brain is a web app on a phone. Stock, every thought, word, leg
command and diary line leaves the house. This plan brings all of it onto the box.

**Away from home (owner, 2026-11-11).** Asked whether a persona could open from the PWA at work,
the owner chose an away-from-home address knowing Cloudflare would carry its traffic, as it does
the PWA's: `growbot.<host>` through the tunnel, behind the same ticket and session. The robot
still dials in on the LAN. See growbot/README.md "Away from home".

## 1. What upstream is, measured

Read from `github.com/britcruise9/GrowBot` (the `app/` folder is a byte-for-byte copy of the
browser code growbot.dev serves, snapshot of private commit `17e8689c`, 2026-10-13) and the
body kit zip.

- **License.** PolyForm Noncommercial 1.0.0 for code, CC BY-NC 4.0 for docs. A personal,
  noncommercial copy in this repo is permitted; the license text and any `Required Notice:`
  lines travel with it. The GrowBot name and logo are trademarks, so the copy is never
  republished as a product.
- **The creature** is `app/v3/next.html` (1.5 MB; five inline `<script>` blocks and a few
  inline `on*=` handlers) plus `app/v3/*.js` modules, the root walk/spin policy runners, and
  `relay-transport.js`. Its own memory ("soul") lives in the phone's localStorage.
- **The body link.** The Pico dials *out* over TLS to a Cloudflare Worker relay
  (`relay_chip.py` `HOST = "growbot-relay.growbot.workers.dev"`, port 443, path
  `/d/<code>`); the phone joins the same path. Envelopes are tiny JSON (`attach`, `pose`,
  `act`, `routine`, `stop` → chip; `hello`, `hb`, `ack` ← chip; the relay itself emits
  `status`, `alive`, `hb_ack`). An agent side channel `/d/<code>-agent` carries `menu`, `obs`,
  `verb`, `ack`. The relay worker is not published, but the protocol is fully specified in
  `relay_chip.py` and `relay-transport.js` ("the ONE source of truth"). MicroPython's
  `ssl.wrap_socket` there sends SNI and does not verify the certificate. Upstream's relay is
  unauthenticated: the pairing code alone drives the legs.
- **The server is not published.** The app calls `/api/config` (model lineup), `/api/device`
  (device token, credits), `/api/models`, `/api/llm?target=openrouter` and
  `/api/llm-stream?target=openrouter` (chat, SSE), `/api/llm?target=groq-audio|deepinfra-audio`
  (Whisper STT, multipart, `verbose_json`), `/api/fish-tts`, `/api/journal`, `/api/episodes`,
  `/api/gallery`, `/api/ev` + `/api/hit` (analytics), `/api/feedback`, `/api/redeem`,
  `/api/transfer`.
- **There is already a "local brain door"** (`llmCfg()` in next.html, localStorage
  `pb_llm_url`/`pb_llm_model`/`pb_llm_key`/`pb_llm_vision`): any OpenAI-style server takes the
  whole think lane, and with `pb_llm_vision=1` camera frames go to it as `image_url` parts.
  It does nothing for the relay, STT, diary or analytics. We do not lean on it: the shim (§2)
  answers `/api/llm` itself, so the stock code path runs against the box.
- **Vision uses the model.** Visual memory (`v3/visual-memory.js`) sends saved views and the
  current frame to the LLM to name, recall and compare people, objects and handwriting. Face
  follow and presence are on-phone (MediaPipe BlazeFace).
- **Third-party assets** served beside the code and not in the repo: MediaPipe tasks-vision
  0.10.18 (Apache-2.0), ONNX Runtime Web 1.19.2 (MIT), Silero VAD (MIT), meSpeak 2.0.7 (GPL).

## 2. Shape on the box — wall's pattern, jpanel's flashing

Everything GrowBot lives under one top-level directory, `growbot/`:

```
growbot/
  patches/         upstream.json (the pinned upstream commit + every vendored asset's URL and
                   SHA-256), apply.py (exact, counted replacements that fail loudly), growbot-box.js
  site/            the served app, BUILT by apply.py and committed: upstream app/ patched, plus
                   the vendored assets at their upstream URL paths
  firmware/        upstream's MicroPython, patched to dial the box with its key (also built)
  server/          serve.py: static app + /api shim + relay
  sync.sh          fetch upstream at the pin and re-run apply.py; a sync is its own PR
  LICENSE, UPSTREAM  upstream's license and the pin, carried with the copy
  README.md        the sidecar's Living doc (what it is, env, security)
```

The pieces that by nature live elsewhere stay where the repo keeps them: the compose service
in `deploy/docker-compose.yml`, its `Dockerfile.growbot`, a Caddy site in
`proxy-lan-conf.sh`, a new api router for the model lane, its own `growbot` caller in
`internal_auth.py` (deliberately not in `CALLERS`: its token lives alone in `growbot_secrets`), the board entry in the endpoint flasher, the Ops listing in
`OpsScreen.tsx`, the CI path filter, and this plan.

**The `growbot` service** follows `wall`: a bare `python:3.12-slim` image with a stdlib-only
server (HTTP/1.1 and RFC 6455 written in-house, no new dependency), `growbot/` bind-mounted
read-only, so Ops → Update ships page changes with no rebuild. Default-on (no compose profile),
since a profile would need a `.env` edit (rule 10). It joins `edge` (so Caddy can reach it) and
`internal` (for `api` and `tts-stt`), and publishes no port of its own.

**Its own token, its own volume.** The api mints `growbot.token` into a dedicated
`growbot_secrets` volume, the way `enroll_secrets` is split out (`internal_auth.py`), rather
than mounting the shared `internal_secrets` volume that holds every caller's token.

**Its own origin over the box's TLS, with no new name.** The app uses root-absolute paths
(`/api/…`, `/v3/…`), which collide with the PWA's, and the phone grants camera and mic only to
a secure page. So `proxy-lan-conf.sh` writes a second site, `https://jbrain.local:8444`, with
the same `tls internal` CA, and the `proxy` service publishes 8444 (8443 is the owner mTLS site). A different port is a
different origin for script and storage, but browsers do not scope cookies by port, so the
owner's `__Host-` session cookie would still be sent there: the Caddy site strips the incoming
`Cookie` header down to growbot's own, distinctly named cookie, so the api session never
reaches vendored code. Reusing `jbrain.local`
needs no new mDNS alias, which would otherwise only be installed by a host update
(`update-inner.sh` runs `lan-setup.sh` only under `HOST_UPDATE`) — a terminal dependency.

**Access.** The LAN is not the boundary: anyone on it could otherwise drive the servos.
- Phone: the owner opens GrowBot from the PWA, which mints a short-lived ticket through the
  api; `growbot` exchanges it for its own session cookie on the `:8444` origin. No ticket, no
  page, no relay.
- Robot: the chip side of the relay presents the device key minted at flash time (§3); the
  relay checks it against the api. Reflashing revokes the old key.

**No egress, enforced twice.**
- Browser: every response carries a CSP of `default-src 'self'; script-src 'self'
  'wasm-unsafe-eval' <hashes> 'unsafe-hashes'; style-src 'self' 'unsafe-inline'; img-src 'self'
  data: blob:; media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self' blob:;
  font-src 'self' data:; form-action 'self'; object-src 'none'; base-uri 'self';
  frame-ancestors 'self'` (plus the PWA's own origin since 2026-11-13, so the GrowBot screen can
  open the creature in place; growbot/README.md has the rule). Rather than rewriting upstream's inline code, `serve.py` hashes every
  inline script and inline handler of the pages when it starts, so `script-src` never needs
  `'unsafe-inline'`, and the build refuses a handler shape it cannot hash.
  `'wasm-unsafe-eval'` is for ONNX Runtime and MediaPipe; `blob:` in `connect-src` is for the
  page's own iOS audio path. With that header the page cannot reach a non-box host even if a
  patch misses a URL. CI has no browser, so CI scans the built site for any runtime load of an
  absolute URL or a third-party origin; the wave's own verification loads it in real Chromium
  and checks for zero off-box requests and zero CSP violations.
- Server: the shim never calls out. It talks to `api` and `tts-stt` by compose name only.

**The `/api` shim** (`growbot/server/serve.py`):

| upstream call | on the box |
|---|---|
| `/api/config`, `/api/models` | the box's settings (§2b): model per lane (`fast`/`active`/`dream`), vision, voice |
| `/api/llm[-stream]?target=openrouter` | a new api router (`api/growbot_llm.py`), residency-aware with its own slot role, authenticated by `growbot.token` — the `jcode_llm.py` shape, not its routes or token. Never the llama-swap gateway directly (compose's "freeze the host" rule) |
| `/api/llm?target=*-audio` | `tts-stt` whisper `/v1/audio/transcriptions`, its `verbose_json` normalized to the Groq shape upstream reads (`segments[].no_speech_prob`, `avg_logprob`), since whisper.cpp builds differ |
| `/api/fish-tts` | `tts-stt` `/tts` (WAV), in the persona's Kokoro or Qwen3 voice; an owner's cloned voice through the api, which holds its recording (`growbot/README.md`, migration 0441). This is the creature's only voice (§2a). Each line is respelled first by the owner's pronunciation list (Settings and the voice cards), read from `GET /internal/growbot/pronunciation` and cached 30 s, by the same whole-word rule as `/api/brain/tts` (owner, 2026-12-23: Dave kept mispronouncing a word fixed there) |
| `/api/device`, `/api/redeem`, `/api/transfer` | one owned device, no metering |
| `/api/journal`, `/api/episodes`, `/api/gallery`, `/api/ev`, `/api/hit`, `/api/feedback` | 204, stored nowhere (a `DELETE` of journal or episodes answers `{"ok":true}`, which the app's erase flow reads). The feedback widget is not served; `analytics.js` is, because the page calls it unguarded, but it only posts to `/api/ev`, which goes nowhere. The creature's memory stays on the phone until G4 |

### 2a. Speech is the box's, every word

The owner's ask (2026-11-10): *"make sure we're using our tts stt containers for everything."*

- **STT** upstream is already server-side only: every clip goes to `/api/llm?target=*-audio`,
  and the app never uses the browser's Web Speech API (no `SpeechRecognition` anywhere). The
  shim sends it to `tts-stt` whisper, so all transcription is the box's. Silero VAD runs in the
  page, but it only detects speech and never transcribes.
- **TTS** upstream has three engines (`vtEngine`): `robot` (meSpeak, in the page), `device`
  (`speechSynthesis`, the OS or browser voice, which on Chrome can be a Google network voice),
  and `fish` (`/api/fish-tts`). `patches/` makes `fish`, answered by Kokoro, the default and
  only engine, removes `device` and `robot` from the picker, and maps upstream's fish voice
  settings (`vtFish` `{key, voice, model}`) to a Kokoro voice id, so no word is spoken by
  anything but `tts-stt`. `speechSynthesis.speak` also appears in `agent-gateway.js` and
  `tester/custom.html`; the patch covers every served file, and `tester/` pages that only
  exist for upstream's cloud setup are not served. If Kokoro is down, the creature shows the words instead of speaking
  them, with no silent fallback to another voice.
- A test scans every served file and asserts there is no reachable `speechSynthesis.speak` or
  meSpeak call, and that every speak goes to `/api/fish-tts`.

### 2a′. The faces: lantern by default, the panels' ostrich among them

The owner (2026-11-10) did not like upstream's face and chose the panels' ostrich from three
mocks (`docs/mocks/growbot-face/`; binding spec in `docs/reference/DESIGN.md` "GrowBot — the
creature's face"). `patches/growbot-face.js` draws it at full resolution over upstream's pixel
sky from the same state upstream drew its own eyes from, so the brain still sets only
`emotion`; the first new brain verb is `coat`, which recolors it. Since 2026-11-11 the face is
each persona's own (migration 0259, `growbot_personas.face`), lantern by default (owner): picked
on the persona's *Manage* tab, read by the phone with the soul and changed at its next poll.
The fifth face, the ember (migration 0264), is a single glowing lens for the owner's adult
persona, Dave (owner, 2026-11-12), whose light moves with the measured loudness of its voice.

The second brain verb is `eye` (owner, 2026-11-12: switch between the front and back camera
when the phone is off the body): `front` or `back`, heeded only on a turn that answers something
the person said, since upstream retired a free `look` verb after the model flipped lenses
constantly. The lens is upstream's `gb_eye` key, which the persona's settings record (§2b) keeps
on the box; the owner picks it on the persona's *Manage* tab (*Camera*), and the change reaching
the page as `gb-box-prefs` flips the camera where it stands. A switch he makes on his person's ask is
followed by a look through the new lens (owner, 2026-12-24: asked to use his rear camera and
say what he saw, he said he was switching and went quiet): the new lens's first frame sends
one event beat once that reply is done, unless a turn already went out through it
(`EYE_LOOK_PATCHES`).

### 2b. Settings live on the box, and the PWA owns them

The owner's ask (2026-11-10): *"make sure the pwa can change the growbot settings, not just
through the … growbot phone app."* Upstream keeps every setting in the phone's localStorage
(`pb2_voice`, `gb_brain`, `gb_effort`, `gb_low_power`, `gb_walk_cal`, `pb_llm_*`, …), so a
change made on one phone is invisible everywhere else.

- **The pattern is `panel_settings.py`'s** (the desk panel's settings from the PWA: asked for
  here, taken by the device, reported back): a `growbot_settings` table, one row for the house's
  robot (there is one body; personas carry only the soul, §2c, so model and walk settings
  stay with the robot and apply to every persona, while the voice became each persona's own,
  like its face, on 2026-11-12 at the owner's ask, picked on its Manage tab; only the phone
  riding the body reports into it or takes its queue, so a persona open on a phone alone can never overwrite the leg
  calibration), holding what the phone app last reported and the queue of what the owner asked for, under RLS
  with its isolation test (rule 3).
- **The PWA** gets a GrowBot card (Settings, beside the panels) showing the settings as the app
  last reported them. A change made there is queued and reads "Waiting for GrowBot" until the
  app reports the new value, then "On GrowBot". The card covers the model per lane, vision
  on/off, the voice's speed and pitch (`tts_server.py` takes per-request `speed` and
  `pitch`), effort, low-power, the motion duty budget and the leg calibration.
- **The phone app is the reporter.** Through the shim, on a `growbot.token`-authed api route on
  an RLS-scoped session (with its auth test, security paths at 100%), it picks up the queue at
  load and every few seconds while open, applies it, and reports its full settings back. A
  change made in the app's own panels is simply its next report, so the PWA shows it. A queued
  owner ask is re-applied on the next pickup until a report matches it, so the PWA's change
  wins over an older one made on the phone.
- **Applying.** Upstream reads most settings into variables once at start-up (`vtEngine` from
  `pb2_voice`, for instance), so writing localStorage under a running page changes nothing.
  `patches/` adds a small apply hook that sets both the localStorage key and the live variable
  for each setting it can change in place (voice, speed, pitch, effort, low-power, duty budget).
  For the rest (the model lineup, leg calibration) the app reloads itself the next time the
  creature is idle, which is safe because its memory is in localStorage and IndexedDB. The card says which
  kind each setting is.
- The model list the PWA offers is the box's catalog filtered to installed models, with
  vision-capable ones marked.
- **The leg calibration landed first, and simpler** (owner, 2026-11-12: *"we also need to be
  able to trim the legs … anything they could do in the original application"*). Upstream
  reads `gb_walk_cal` at every move, so it needs no queue, report or reload: the box is the
  only writer (`app.growbot_robots.cal`, migration 0261, set from Device settings → GrowBots,
  `api/growbot_body.py`) and `growbot-box.js` copies it into each page, the box winning key by
  key. Its check moves go chip-direct (`POST /internal/robots/act`). See
  growbot/README.md "Leg calibration".
- **The rest of the creature's keys followed, per persona** (owner, 2026-11-12: *"the cell
  phone should just be a display, not a data storage device"*). Rather than the report-and-queue
  table above, every localStorage key that is the creature's (coat color, games guide, volume,
  speech speed, camera, low power, remembered `?flags`; `growbot-box.js` `KEYS`) lives in
  `growbot_personas.prefs` (migration 0263): pulled into the page before it runs, each change
  sent back as a per-key patch, and an owner's `PATCH …/prefs` taken where the creature stands
  on the next poll. Model and effort pickers are cloud-only and are being removed from the
  page rather than synced. See growbot/README.md "Settings".

### 2c. The creature lives on the box, as profiles the owner can switch

The owner's ask (2026-11-10): *"by living on the server, we can use other phones if we need
to"*, then, on moving the creature's memory too: *"Yes. Along with bot profiles we can change."*

Upstream keeps the whole creature on one phone: `v3/soul.js` (soul_format 3) holds it in **one
localStorage key, `pb2_soul`**: the memory surfaces (identity, the append-once bond line,
scratch, log), long-arc goals, and the swappable config regions (persona, dream, harness, body,
meta, expression). Visual memory (saved views of people, objects, handwriting) is in
**IndexedDB** (`v3/visual-memory.js`). Upstream already treats a soul as a portable document
(the MIND tab downloads `growbot-soul-snapshot.json`, and its soul gallery serves souls;
`/api/transfer` moves only device credits, not memories), and `prompts.js` appends its
child-safety floor after any loaded persona, so swapping a soul never removes the rails.

- **A profile is a soul, and it stands apart from the body.** The box stores profiles: each a
  `pb2_soul` document plus its visual memories and a name. A profile is not tied to a robot. The
  owner (2026-11-10): *"I plan on only having one physical robot that may be a couple different
  personas, and I want to be able to open the persona without the actual robot body."* So a
  profile is added on the GrowBot screen with no board present, and each profile has its own
  *Open* that runs it on the phone alone. The owner, next: *"assume that we'll only ever have one
  robot buddy but multiple personas that I can [load] up on a phone, and then when I hit connect to
  body it would actually connect to that body, or it can live alone on the phone app."* So there
  is one body, and *Connect to body* joins the house's one robot; whichever persona connected
  last is the one the body wears. Then: *"the primary jbrain pwa should be able to pair a robot
  creature to a body. But the creature app on a given phone should not have the ability to pair
  from that app to the body; that is reserved only for the primary jbrain application."* So
  *Connect to body* is on the JBrain PWA's persona list, never in the creature. The box enforces
  it: the PWA's ticket names the robot, the `gb_session` it buys carries that code under its
  HMAC, and the sidecar refuses any relay socket for another code, so a code typed into the
  creature's own pairing box opens nothing (built with the installable app, ahead of G4). Until then
  (or with no robot paired) the persona lives on the phone alone. The owner can keep several (a
  different persona, a fresh creature, a saved copy before an experiment).
- **Storage.** Through the api into Postgres under RLS with its isolation test (rule 3).
  Visual memories are camera-derived images of people, so their blobs go through the storage
  abstraction (rule 2) under their own namespace. It is not a new firewall domain (the domain
  set in `agent/contracts.py` stays as it is); instead the profile tables are owner-principal-only
  under RLS, a phone reads and writes only the persona it was opened as (the `gb_session` from
  that persona's ticket names it, under its own RLS context), the `growbot` sidecar's
  `growbot.token` routes read only which persona and phone ride the body (the robot itself holds
  only its device key, §3, and learns nothing of personas), and profiles are never readable by share or member sessions, agent tools, RAG
  or wiki ingest. Each of those has an isolation test.
- **Checkpoints and seeds (owner, 2026-11-10): *"from the jbrain pwa review all the saved
  files, the soul file etc. And memories. And then if I want I can create a set point and I can
  use that as a restore point. And then we can make different personas that we can flash not
  just the default."*** The PWA shows each persona's soul and its visual memories. The creature writes its memory
  surfaces and goals itself, and the owner may correct each of them too (owner, 2026-11-12:
  *"basically all these should be editable by me"*): who it is, the bond line, right now (state
  and rules), wants (its own name and up to four wants) and the diary, each capped and cleaned
  where `soul.js` caps it, checkpointed first, and the identity and bond line stamped
  `identityAt` so the phone's merge keeps them; its dreams go on from the correction. The config regions (persona, expression, meta,
  dream, harness, body) are editable (owner, 2026-11-10: *"a way to edit personas files and
  make backups"*), each save checkpointed first and passed through the same
  `sanitizeSoulCfg` and size cap as an import. A
  *checkpoint* is a named, dated copy of a persona's soul and visual memories, kept on the box;
  *Restore* puts one back as the persona (after a confirm, and after saving the current state as
  a checkpoint first, so a restore is itself undoable). A *seed* is a persona's starting
  personality (upstream's persona and expression config regions, written in the PWA or taken from
  a checkpoint); *New persona* starts from the default seed or any saved one. Seeds and
  checkpoints pass the same `sanitizeSoulCfg` and size cap as an import, and sit under the same
  owner-only RLS as profiles.
- **Imports are untrusted.** An imported soul passes upstream's `sanitizeSoulCfg` and a size cap;
  visual-memory blobs are type- and size-checked.
- **Sync.** The phone app is a cache of the persona it was opened as. The patched-in loader pulls
  it at load (so any phone opened from the PWA becomes that persona) and pushes changes back as the
  soul is written (the fast loop and dreams both write through `saveSoul`), debounced, with a
  version so a stale phone cannot overwrite a newer soul. Two things move separately. A persona
  runs on one phone at a time: opening it on a second phone hands the persona over, and the first
  phone shows that it has moved. The body has one rider at a time: *Connect to body* on a phone
  takes the robot from whichever phone held it, and that phone's persona carries on alone on the
  phone, showing that the body has gone. The box keeps the body's rider (which persona, which
  phone) and the routes that set it, each with its auth test. What a profile carries: `pb2_soul` and the visual memories (upstream namespaces those
  by `vmNs()`: `pb2_sid`, else `gb_vm_ns`; the loader pins it to the profile id). What it does not: upstream's per-device keys kept
  outside the soul on purpose (`pb_device`, `pb_or_*`) stay with the phone, and on the box
  `/api/device` answers them for any phone.
- **Settled at the G4 gate (owner picked mock B, three tabs, 2026-11-10;
  `docs/mocks/growbot-personas/README.md` "What the owner's ask changes in the plan").**
  - A PWA edit (or restore, reset, import) is a newer soul: it bumps the box's version, so the
    open phone's next push is refused and the phone reloads the box's copy when idle, never
    overwriting it with its cache.
  - *Forget history* (owner, 2026-11-17), beside Reset, drops the diary, fact book, wants, the
    day's notes and the grown identity, and keeps the name, the person, the personality, the
    body, the reflexes and the faces it knows, checkpointed first. It is the Dave simulator's
    fresh Dave (`growbot/sim/README.md`), which walked when asked where the owner's Dave, whose
    diary remembered his stock walk slipping, often only said he was walking.
  - The body's rider can be set from the PWA (B's *Who wears Fish*): for a persona open on
    another phone, the box moves the rider and that phone takes the legs at its next check,
    without anyone touching it. Only the owner's session can do this; a phone's own session
    can take the body only by being opened wearing it.
  - The soul's `harness` and `body` regions apply while the persona is alone; while it wears
    the body, the robot's own settings (§2b) win.
  - "Launch a persona from a link" is the one-time, two-minute code 2 as a link (*Copy code 2
    as a link instead*). No standing per-persona link: it would be a credential. The installed
    app's `/start` reopens the persona and body its session was opened as.
  - A phone holds one persona (upstream's single `pb2_soul`): opening another there closes the
    first, which stays on the box.
  - Delete takes the persona's checkpoints with it, and the armed tap says how many.
  - Export is the soul alone; visual memories (faces) stay on the box. A checkpoint keeps them.
- **The PWA** lists the profiles on the GrowBot screen (the launcher tile), each with *Open* (on the phone alone) and
  *Connect to body*. It can add one, duplicate, rename,
  reset to a fresh creature (upstream's own seed), export and import a soul file, and delete
  (confirmed, since it erases memories). To change persona on a phone, open another one. The G4
  GUI gate rewrites DESIGN.md's GrowBot screen for this (a persona list with *Open* on each, in
  place of today's per-robot *Open GrowBot* and *Open GrowBot without a robot*).

**Data.** Until G4, the box stores nothing but the settings row (§2b) and the robot's device key (§3). Camera frames
pass through to the model and are not kept. The creature's memory (G4, §2c) and the diary (G5) go
through the api into Postgres under RLS with an isolation test (rule 3), and are treated as
sensitive: they name people the camera saw.

**Call log.** The owner asked (2026-11-12) for every prompt and reply kept, so the creature's
slowness and its answers can be analyzed: `app.growbot_calls` (migration 0260, owner-only RLS,
kept a week). The model lane (`api/growbot_llm.py`) writes an `llm` row per turn after it
ends: the request as sent to the engine with each picture replaced by its media type and
base64 size (never the pixels), the reply rebuilt from the stream (words, thinking, tool
calls), the persona and robot the sidecar names from the phone's session, the engine's token
counts, and where the time went (`lock_ms`, `admit_ms`, `first_byte_ms`, `first_token_ms`, the
engine's own `engine_prefill_ms` / `engine_decode_ms`). The sidecar posts an `stt` row (the
transcript, the clip's length, whisper's time) and a `tts` row (the line spoken, Kokoro's time)
to `POST /internal/growbot/calls` on a one-worker pool after the phone has its answer, dropping
rows past 32 waiting rather than queueing without end. A failed write never fails a turn. Read
with the debug API: `GET /api/debug/growbot/calls` and `…/calls/summary`, which splits picture
turns from text ones (`../runbooks/DEBUG_ACCESS.md`).

**Speed work (owner, 2026-11-12: "shorten response time while keeping good results").** A warm
creature turn re-reads everything after its ~7k-token system message (~1,800 tokens text,
~3,150 with three frames, at ~310 tokens/s), and a turn whose system text changed or whose
cache was lost re-reads all of it (~21 s). The plan, reviewed by an independent agent: (0)
instruments first: each `llm` row carries its system message's length and hash, the summary
splits out cold turns with their reason, and `POST /api/debug/growbot/replay` runs an edited
logged request through the lane so a layout is tried on real turns before the page ships it;
(1) the fixed rules the page sends every turn (gait library, picture-memory contract, the
fixed self-description) move into the cached system message, every state-dependent sentence
staying live under a RIGHT NOW line (apply.py `FIXED_PATCHES`; done; upstream's Nov 12 line about a robot's armed parts, whose online state changes turn to turn, rides that live block too, `UPSTREAM_1112_PATCHES`); (2) the picture floor and frame count measured live against quality; (3) the
system prefix saved to disk and restored after a restart (`jbrain.growbot.prefix`, done: after a
cold turn, once the creature is quiet 20 s, the lane primes its slot with the system message and
a one-character turn and saves it through the jerv prompt cache's per-role store, so only the
system text reaches disk; a turn after 5 minutes' quiet asks the store to restore it into the
slot if the slot is empty; only on a model with a role pool, where the creature has a slot of
its own), and creature priority (done: each turn stamps
`growbot_awake_until`, and while it has not lapsed, 3 minutes after the last turn, the worker
pauses its background loop as it does for the code-mode hold, for at most 20 minutes at a
stretch, then stamps nothing for 10 so the worker can catch up; Settings → Devices →
*GrowBot priority* turns it off);
(4) history made reusable. Thinking stays off. Found by the replay check: the page replayed the
creature's past replies as bare words, and the model copied that, answering about half its turns
in plain text cut after a word or two; past replies now replay as `{"say":...}` (apply.py
`HISTORY_PATCHES`), and the same turns then came back whole and well-formed. Round 2, from the
owner's first live session on that layout: the automatic reply-language line, which rewrites
itself once speech settles a language, moved from the cached system message to the live block
(it cost one ~28 s full re-read per session), and a spoken turn sends 1 camera frame unless the
scene, the carried phone or the body is moving (3 then), ~2 s less prefill a turn
(`ROUND2_PATCHES`). Speech is transcribed in pieces while the person talks (`STREAM_PATCHES`): after 4 s of
audio, each short pause or a full buffer sends what is held and listening goes on, and the end
of speech sends only the last piece; the creature gets one turn with the pieces joined. This also
ends upstream's 12 s cap, which silently dropped the rest of a longer message. A piece the speech model answers with nothing usable (usually the breath after the last word: silence, or Whisper's "thank you") is silent; "didn't catch that" shows once, only when every piece came back that way, and never for pieces the model was not asked about (`PIECE_PATCHES`). An ordinary quiet beat now waits 90 s after the last activity
(upstream: 8 s), so the creature never cuts in just after the person stops talking
(`QUIET_PATCHES`). What that beat says is upstream's live 11-11 text, ported from growbot.dev
since GitHub's last snapshot (owner, 2026-11-12): "this time is yours: you may reach for one of
your wants with your own body" in place of "you are awake together", so a creature left alone
explores instead of waiting. It is a persona setting, *When it's quiet* on the Manage tab, on by
default (`growbot_personas.explore`), not upstream's `?quiet` URL switch, because the phone is
only a display. Upstream's matching "quiet settle", which thins the beats the longer nobody
acts, is left out: it saves cloud credits, and a local beat costs none (`QUIET_TEXT_PATCHES`).
The words ride the turn's own message, never the cached prefix.

**Reading the turn while the person talks (owner, 2026-11-13).** Once someone has been talking
0.6 s, the page sends the box the coming turn minus their words (the history, the live block
and the camera frames), ending in a placeholder message and asking for one token, and repeats it
at most every 5 s while they go on; the spoken turn then sends those same messages byte for byte
with the words as a message of their own, so the engine resumes after the frames instead of
re-reading them. The engine keeps a resumable checkpoint only at the start of a request's last
message, which is why the words are split off. Measured with replays of logged turns: prefill
7.8 s → 1.9 s, and the split layout's replies matched the old one's. A warm-up is used once, by
the next spoken turn, under 20 s old, and only if the history, system text, eye, state block
(scratchpad, goal and language lines, and self-stats compared without their numbers) and
picture-memory line are unchanged and its newest frame is under 20 s old (the transcript alone
can take 12 s to land after the person stops); the turn then sees and remembers the warm-up's
frames, taken while the person spoke, even when it would have sent more, and its labels and
self-stats numbers are up to 20 s stale. What it could not know (a recall, an imitation guide)
rides with the words, and a turn asked to look ("look at this"), or taken while the creature
itself moves, with fewer frames than it wants is built as before, with fresh ones. While the
person keeps talking, the warm-up is resent only once the scene moves (the page's frame
difference), the history moves, or it is 10 s old, and the status strip flashes only for a
picture the model has not been shown, not for the turn re-sending its warm-up's. A refused or failed warm-up
(an HTTP error or an error in its body) is never used. Warm-ups log as `llm_warmup` in the call
summary and the brain log, do not stamp the creature awake (a television can start one), and are
refused off a slot pool, where one could load a model, which turns them off for the visit. An
autonomous thought waits only while the utterance that started the warm-up is open, and after
three utterances in a row that never became a turn the page stops warming until someone speaks
(`WARM_PATCHES`). Nothing reaches the model while the sleep screen is up: the dream a new visit
owes used to run there, before the wake tap, and now waits for it and 30 s more, so the creature
does not greet and fall asleep (`WAKE_GATE_PATCHES`).

**Speaker and mic (owner, 2026-11-13).** The creature's bottom rail has four cells: brain,
pause, speaker (upstream's sound mute, renamed) and the mic's mode, which a tap steps through
open mic, push to talk and mic muted (only muted is shaded), kept per phone in `localStorage gb_mic_mode`. Open mic is
upstream: it hears whenever the ear is on. Push to talk hears only while a finger holds the mic
button or anywhere on the creature, which then is not a pet; the held clip is upstream's manual
clip, sent on release. Mic muted keeps the ear on, so the mic is not given up, but nothing it
hears opens an utterance, starts a warm-up, fires a reflex or makes the creature yield. Turning
the ear off is still a tap on the mic button (`MIC_PATCHES`).

**Talk style (owner, 2026-11-12).** Upstream's creature is written for small children: ~18-word
lines, its last 4 exchanges and 5 diary lines in view, and an adult could not hold a conversation
with it. A persona's talk style (its `gb_talk` setting, picked on JBrain's persona page under
Manage) is Kid, upstream's creature unchanged, or Grown-up: replies sized to the question, a
few words for a remark, one sentence for a simple question, about 40 to 70 words for one that
takes thinking, and up to ~120 for a hard one or when asked to explain or tell a story (it was
~80 for any substantial topic until the owner found him long-winded, 2026-12-22, then a flat
~35 until they found him too short for real questions, 2026-12-23; a person's grown-up turn
now has a 1,024-token reply budget so a long answer is not cut off), its last
12 exchanges replayed (the ring now keeps 16), and a standing ask to log what the person tells
about their life as they say it. Older memory stays out of the turn: the owner wants it looked
up when needed, not carried every turn. The page reads the setting every turn; the
grown-up block sits in the cached system prefix, so a switch costs one cold turn. For every
persona, the dream's "one tiny thing to try" is tried once rather than every turn, and the
person's name is no longer a tag on most lines (`TALK_PATCHES`).

**Facts and recall (owner, 2026-11-12).** Stored memory stays out of the turn; the creature looks
it up. A `fact` reply field files what the person tells about their life in a fact book
(`soul.facts`, newest 400, merged across tabs like the diary); grown-up personas are asked to use
it as they hear things. When asked about something it cannot see, the creature answers with
`recall` (a few search words) and a short thinking-back line; the page searches the fact book,
the whole diary, bright moments, standing rules and this session's conversation, and a follow-up
thought answers with what it found. This session's conversation lives in page memory only: raw
past sessions are never searched, only what was logged, filed or dreamed from them. One search a
turn, only on a turn that answers someone, never from the follow-up, at most one per 15 s; if the
person speaks meanwhile or the creature cannot think, the find
rides their turn (`RECALL_PATCHES`). While it searches, its line only says it is thinking back, never an answer or "I don't know": a reply with a search opens with `recall` (not first in the schema: a visual memory action owns that key), the streamed voice holds a say behind one, and the page swaps any say that is not purely thinking back for a stock line (field, 2026-11-13); and what it found stays in front of it for the next 90 s of its person's turns, since its answer is often talked over and a re-ask must not meet "I don't remember" (found on the box, 2026-11-12).

**He keeps his place in the conversation (owner, 2026-12-22).** On Gufo his calls reused nothing
and read about 28,000 tokens each, 11 s. His conversation now counts as one of the owner's chats
for Gufo's memory checkpoints (`docs/reference/PROMPT_CACHE.md`), so a turn resumes from the
read-ahead sent while the person was talking.

**He speaks while he is still writing (owner, 2026-12-21).** Upstream's get-up ability
(`GETUP_AUTO`) holds every word until the reply has landed and its move was admitted, so he
never says he is moving when the body refused; that also kept sentence streaming from ever running
here. On a person's turn, sentences now go to the voice as they are written, up to the first one
that says he himself is moving (`gbClaimsMove`: "I'm turning", "Backing up now"); from there the
words wait for the landing, then go to the voice a sentence at a time, and a refused move's line
follows what he already said. Until 2026-12-22 any word for a motion held them ("the truck
moving", "a stretch of road"), so on that morning's drive one reply in five came about 5 s after
the question, as one long clip. A "get up" ask and his own beats still wait
whole. Talking over him or a stop word
silences the sentences still to come. A sentence queued while another plays is synthesized at
once (`BRAIN_STREAM_PATCHES`).

**He finishes his line (owner, 2026-11-13, on truck Bluetooth).** Upstream's yield held a whole reply silent while the ear was open, and road noise kept it open, so replies went unheard; barge-in never fired. Yield is now opt-in per phone (`localStorage` `gb_yield` = `"1"`), the mic already opens nothing while he speaks, and a tap on him while his voice plays stops him, leaving the rest of that reply as a caption when it was that reply's voice (not during a tap-counting game). A phone-mic clip that was quiet and mostly silence (peak under 0.2, voiced under a quarter), or that the speech model barely believed (avg logprob under -1.5) and was voiced under 0.35, is dropped before it reaches him, judged on that clip's own stats (only the always-listening PCM lane; push-to-talk never, the recorder fallback not yet), and is not handed to the sound-naming ear, whose call on the same model slot wiped his cached prompt (30 s turns). A camera-scene sentence ("I see the dark road…") close to one he said in the last ten minutes is not said again, streamed or buffered, only on his own beats (since 2026-11-14 replies to the person too, unless they ask what he sees or to hear it again: see "His own remarks wait"), a whole buffered reply is never cut to nothing, and a line held silent does not count as said, and the system text tells him not to narrate his camera unasked (`QUIET_RIDE_PATCHES`).

**Talking over him stops him again (owner, 2026-12-22: "I guess the interruptability isn't working anymore?").** Barge-in was off from 2026-11-13, when any road noise cut him off. Upstream has since rebuilt it (12-14): a voice must be well over his own echo and the room for a second, with two loud moments, so it is on by default, and `gb_bargein` = `"0"` turns it off. On the real page with a fake mic he stopped 0.8 s after the person began, and neither steady noise nor a cough stopped him; not yet tried in the truck. On the owner's 2026-12-29 test it stopped him four times in two minutes, so the phone's echo canceller does not hide a voice over him (the silent mic through the 12-28 talk was people letting him finish). **He knows where he stopped (owner, 2026-12-29: *"Can you tell him where he was in his statement when we interrupted too?"*).** The turn record used to keep every sentence that had started playing, whole, so the line he was in the middle of read as said and the rest of the reply was gone. At a barge the page now reads how far the Fish line on its element had played (its `currentTime` over its `duration`) and keeps that share of its words; the record then ends with the last words heard and what he never said (*"I want to see… (you stopped: they talked over you after “…I want to see”; you never said: “what you both got today.”)"*), so he can pick up there or let it go. The fishwa and decoded routes keep no position, so there the line stays whole and only the unsaid rest of the reply is named (`BARGE_WHERE_PATCHES`).

**Quiet words and stray ones (the owner's drive, 2026-12-22).** The transcriber ends every piece with a full stop, so a last piece of one to three words now waits until 1.3 s of quiet before the turn is asked (0.45 s otherwise). A "Yeah." or "Uh." after a sentence is what it makes of road noise and is dropped; alone it is an answer. A quiet clip that came back with three or more words is kept, and four or more words are asked early even if the speech judge doubted the clip. He said "travel mode off" without sending the field, so when his person asked for travel mode by name, saying it is on or off switches it (`gbTravelSaid`).

**His own remarks wait, and he stops parroting (owner, 2026-11-14, a 37-minute drive).** Every cut-off that drive was one of his unprompted beats (a road bump read as a shake, the quiet beat): asked while the owner was silent, answered ~8 s later while he had started talking, and the reply's voice ended his sentence (the ear's own-voice stop sends what it held and stays deaf while he speaks). An unprompted reply that lands while an utterance is open is now held to a caption whatever `gb_yield` says; a reply to the person still speaks. His ride sense ends 3 s after the truck stops at a light, so pulling away read as "shaken deliberately" five times; a shake within two minutes of a ride ending is the road. Five replies repeated an earlier one almost word for word though the requests were clean (new words present, no duplicate, no retry): the small model copied its own history. Prompt wording was chosen on the box by replaying that drive's real turns through `POST /growbot/replay` (232 replays, 9 variants, 2-3 samples each): quoting his last two spoken lines at the end of the turn with "do not say any of this again" took near-verbatim sentence repeats from 10-15% to 0 and still let him repeat a thing when asked ("what was that comparison?" and "say again…" were answered in 8 of 8); without it, the worst turn parroted an earlier line 3 times in 3. A softer "move the talk forward from these" did worse (10%). For depth, overruling upstream's ~18-word constitution from a block 20k characters later barely moved replies (~25 words of small talk); taking the brevity out of the constitution for grown-up talk, calling him "a thoughtful mind in a small robot body", and a per-turn cue on the person's turns ("add your own thought, what you know about it, or an opinion, in two to four sentences; end with a question only if you truly want to know") took them to ~30 words with more of his own thinking. Thinking on (`reasoning_level`) changed nothing on this lane. The scene-repeat guard now covers replies to the person too, unless their words ask what he sees or to hear it again (`FLOOR_SAID_PATCHES`). The cue rides the turn only, never the stored history.

**He hears a loop once and knows where he is (owner, 2026-11-15, two drives read from the debug brain log).** Whisper looped a sentence into a dozen copies ("…pop-up trailers?" ×11, "Tucson" ×12) and every copy reached him; three or more of one sentence, or six of a short phrase, now collapse to one with the loop's cut-off tail, and anything else (a thing said twice, "yes, yes, yes", a decimal) reaches him byte for byte (`stt_unloop` logs the lengths, never words). Upstream's chatbot-refusal test dropped a real sentence on "I can't" alone; it now needs a refusal phrase and a word about audio, transcripts, uploads or being an AI, or the stock "I can't help with that". The dream a new visit owes the last one fired mid-drive 38 s after the owner's last words (50 s of dreaming, then a 29 s reply); it now waits for three quiet minutes. He thought they were in Oregon, so in grown-up talk his reply's `now` field keeps a one-line note of where things stand, which rides at the end of each turn's message with the local time (never the system text, so the box's cached prefix holds), shows its age, is flagged as maybe out of date after 30 minutes and dropped after three hours. Grown-up talk also tells him not to flatter or just agree ("That's a smart concern"), and to say plainly when he sees it differently (`HEAR_NOW_PATCHES`).

**A command gets done, not discussed (owner, 2026-11-15 night, the body test).** Told "take a couple more steps forward" while his last line (about stepping forward) was quoted back as "do not say any of this again", he went silent and did not move, and the depth cue drew talk ("I am walking forward now") with no walk field. The turn's cue now says to do what they asked in that reply with the fields that do it, and never to claim a move the reply does not make; the quote note adds that a repeated ask still gets answered, in new words ("do it" stays in the grown-up cue, so it never reaches kid talk). On those turns' replays on the box, walks went from 0 of 6 to 4 of 6 and silent replies from 2 of 8 to 1 of 8; he still sometimes claims a move without making one.

**Faster turns on the road (owner, 2026-11-13).** Three things from the same drive's call log. The sound-naming ear sent its clip as audio, which no model on the box can take; the sidecar stripped it, so the creature's model got a bare "name this sound", answered "SPEECH" every time (which sent the noise on to whisper), and took the creature's slot and cached prompt with it. The sidecar now answers any chat carrying audio without calling the model. Every turn sends at most one camera frame, the newest (three near-identical road frames cost about 1.5 s each to read). And the history ahead of the new words now reads the same from turn to turn, so the box reuses it: the window holds still while it grows (kid talk 4 to 8 exchanges, grown-up 12 until the 16-trace store drops its first) before jumping, a turn whose words ask to look skips a warm-up whose frame is over 3 s old or saw movement, and only the two newest exchanges carry an age (older ones read "[earlier]"). Before, a sliding window and changing "[96s ago]" stamps meant only the system text was reused, and every warm-up re-read the whole conversation (8-12 s, with real turns waiting behind it).

**Ears for sounds (owner, 2026-11-13: "do dedicated research on this, and tell me how we do this").** No model on the box could hear a sound: the brain (Qwen3.8-Flash-Next) takes text and images only, and whisper writes words. The speech service now carries a sound tagger, CED-tiny (6.7 MB of ONNX, AudioSet's 527 sounds, about 20 ms a clip on CPU, chosen over CED-mini/small/base, YAMNet, PANNs, AST, CLAP and Whisper-AT; on 32 ESC-50 clips it named 26 right, CED-mini 25). The sidecar answers the page's ear with it, so a refused clip is named, as a likelihood rather than a fact (owner: "a noise that might sound like laughter"; "a noise that might be knock or door", "what sounds like vehicle horn or car" when the tagger is over 0.7), or sent back to whisper as SPEECH:, and the brain's slot and cached prompt are never touched. Speech clips are tagged alongside whisper too, and a clear sound behind the words ("piano") reaches the turn they start on the ear's context line. The thresholds (0.4 speech, 0.3 a name, 0.4 behind words) start from that 32-clip run and are tuned from the field. Ambient listening (`gb_listen`) is unchanged.

**Everything since it last slept (owner, 2026-11-13).** Tested on the box through `POST /growbot/replay` with mock evenings on the creature's own lane. Over 55 turns, the last-12 window recalled 2 of 19 planted details and denied the rest outright ("you never mentioned a garage"); the whole evening replayed recalled 19 of 19, with no more repeats. With "[Ns ago]" stamps the whole evening slowed a reply from 7 s to 20 s; with stamps that never change it stayed flat at ~7 s. So grown-up talk now replays everything said since the last dream (`scratch.lastDream.t`), plus three exchanges from before it, in a store of 120 traces. Past ~16k tokens of history, or when the full store drops the start, the older half goes in one step, so the cache breaks only then and at a dream. Kid talk keeps its short window. Each exchange carries only its day and part of the day ("[friday evening, nov 13]"); the exact hour stays a clock call, and the turn's own words say how long ago the last exchange was. Fixed stamps alone did not help the real flow: the engine resumes only from the start of a request's last message, so after a turn nothing marked the end of the history, and each warm-up still re-read all of it (cached tokens stayed at the system text's 8,634 for 12 turns running). After each reply the page now sends a **seal**: the history alone, ending in a placeholder, for one token (~100 tokens read, ~1.6 s while the creature is quiet). The next warm-up then reads only the turn's state and frame, flat at ~4.9 s over 30 turns against 4.8 s rising to 8.2 s before. The grown-up block tells it to look a thing up before saying it was never told, and a dream keeps up to 8 facts (was 5). Not done, by measurement: camera frames kept in history (about 10 s a turn, and after ~12 turns the lane's size check refuses the request, since it charges each picture far more than it reads), and saved pictures pinned in every turn (cheap once cached, but each save or delete forces a full re-read; a text caption per memory is the follow-up).

**Clips on the road (owner's drive, 2026-12-26).** On a half-hour drive with the phone mounted, Dave got 33 clips (`docs/archive/GROWBOT_CLIP_PLAN.md`) and still told his person he saw one still per thought. Five fixes, all in `growbot-clip.js` and `apply.py` `DRIVE_PATCHES`. A motion clip's turn is a tick, and upstream records no tick, so what he said about a clip never reached his history or his "last words" and he repeated himself; a clip turn is now recorded, and motion clips with no turn between them share one slot of the ring, as pursue beats do. Road noise opened the ear, and an autonomous reply yields the floor whenever it is open, so 10 clip replies went unsaid; a reply held that way is now said once the ear has been quiet 2 s, unless a newer turn started (real words start one), within 20 s. A watch he asks for now says in his turn record whether it filmed and, if not, why (a clip already filming, his own clip's turn, or how many seconds until his eye can film again), and on a turn answering his person the gap is the 5 s a person's "watch this" has instead of 30 s. Motion no longer films while he rides or for 2 minutes after, since the ride flag flickers on a mounted phone and the road always moves. The date line names the date and the year: with a weekday alone he searched the web for the wrong year.

**Motion waits for the talk (owner, 2026-12-28).** *"If we're having a conversation, motion shouldn't interrupt it like that. But obviously if we are not talking and he's sitting there by himself and he detects motion, that should trigger a turn."* In twelve minutes with the owner and two kids, motion filmed every 20 s (the gap when someone is around), and 22 of his 23 remarks of his own came straight from a clip, about one every 45 s on top of 31 replies; clips that landed inside a person's turn twice made him answer one line twice. Now, while a person's turn came in the last 60 s (the page's `_humanT`, never a raw transcript, so a phantom "thank you" or his own echo cannot quiet an empty room), a motion clip still films but asks for no turn: it waits up to 30 s for the next one, most often the reply to that person, and its last frame says it was filmed while they talked, to answer them first and bring it up only if it matters, with the eye's newest frame after it so the reply still sees the present (`clip_rides` in the diary). If the talk ends while it waits, it asks as before, without that note; if the 30 s run out first, it is dropped; alone, nothing changed; and a person's "watch this" replaces a waiting motion clip (`growbot-clip.js`). The same log showed talking over him stopping him once in 38 lines, with the mic at a silent room's level through 30 of them; whether the phone's echo canceller hides voices under his own is waiting on a talk-over test.

**An unplaced voice is his person's (owner, 2026-12-26).** "By default Dave should assume that it is me unless he knows otherwise, unless he's in an environment where there's multiple people." On that day's drive the voice match placed none of 111 transcripts in the truck, though only the owner was there and his face was matched. When the match names no voice (one unknown voice, or a split into unknown ones), the heard turn now says the match often misses his person's voice, so take it to be them unless he knows someone else is here, and to hold that loosely with several people around (`gbWhoLine`, `VOICE_DEFAULT_PATCHES`). The constitution's WHO IS TALKING line says the same. It is words only: nothing on the box or the page grants anything on a voice match, so an assumed match opens nothing.

**Sooner to his first word (owner, 2026-12-23).** Measured on the box over the evening of 2026-12-22 (290 voice lines, 188 clips, 355 brain calls), the middle turn was: a 450 ms pause, 0.1 s of transcribing, 0.6 s to the brain's first token, the first sentence written, 0.6 s of voicing it, then 400 ms of silence that tts-stt puts ahead of any clip for a wall display's cold speaker. Now a reply's first line is led by 80 ms and a later one by a 320 ms pause; a long opening sentence is voiced from its first clause (a comma with four words before it and two after); "yes", "no", "stop" and a few set questions ("why not?") are answered at the first pause instead of waiting out the 1.5 s, while "yeah" and "thank you" (what a noise is often heard as) and a bare name still wait; and when the looks pile is halved the history is read again while he is quiet, since brain calls just after a halving took 4 to 8 s. The diary's `voice_wait` row gives each spoken turn's wait (`ms`, from the person's last sound to his first) and the part before the brain was asked (`ask`). Not done, by measurement: keeping speech-to-text loaded, since no clip that evening took over 412 ms.

**The clock (owner, 2026-11-13).** The turn carries only the weekday and the part of the day, so
the exact time is a tool like `recall`: a `clock: true` reply field, a short checking-the-clock
line, and a follow-up thought that tells the time read off the phone in its own zone (a phone
that reports none, or UTC, is read as America/New_York). A search and the clock asked in one
reply share one follow-up. Unlike a search it has no 15 s gap (a re-ask must be answered),
and a follow-up that asks it gets the time in its next thought. Every tool call shows a chip in the status strip while it runs
(`CLOCK_PATCHES`).

**He starts thinking at the first pause (owner, 2026-12-22, `EARLY_PATCHES`).** The silence that
ended an utterance (1.5 to 4 s, at least 2.5 s for a long one) was the longest part of a reply's
wait. About 450 ms into a pause the audio so far is now transcribed while the ear stays open, and
three or more words that read as a finished sentence are asked at once. If the person goes on before
he has said anything, that thought is dropped and its request closed: it says, moves and remembers
nothing, its words lead the next request, and what a look-up had left for it goes back in. A noise
with no words in it asks them again, as do about 2.5 s in which nothing more came (or 8 s of
clatter, or 32 s of a steady wordless sound). An open ending ("and", "because", no full stop), one
or two words, a hum, his own movement, a clip of up to three words the speech judge refuses, and anything said while he
is already thinking wait out the old silence. Only 250 ms of voice counts as going on, not a click
or his own steps, and the same words are dropped twice at most until new ones join them, so a noisy
room cannot keep him from answering. On the real page with a fake box, thinking began 0.8 s after
the voice stopped, and about 1 s on the first real drive. A dropped thought shows in the call log as a
hung-up turn, and in the page's journal as `early_drop`.

**What a long wait is (owner, 2026-12-22).** After a quiet spell or a restart the engine reads his
memory and the whole conversation afresh, about 12 s for 28,000 tokens. Every streamed turn now asks
Gufo to report how far it has got (`return_progress`), and once 4,000 or more tokens are left to
read the strip shows a **catching up** chip with a percentage and a filling bar until his first word
(`growbot-status.js`). A read-ahead is not streamed, so it shows only as thinking.

The talk log takes the page's own "Thinking…" for what it is. Counted as his line, it became the
reply's, and once replies were voiced as they were written each sentence stacked up as another copy
above the caption. Copies already saved on the phone are dropped when the log loads.

**Math and timers (owner, 2026-11-13).** A `calc` reply field hands arithmetic and unit
conversions to a small parser on the page (numbers, + - * / ^, parentheses, a few functions,
never eval), answered like the clock; a sum it cannot do is said plainly. A `timer` field
(`{minutes, about}`, or `{cancel, about}`) sets a reminder that rides the soul
(`scratch.timers`, at most 8, at most a day), so a reload keeps it; each turn lists what is
pending, the page checks every 5 s, and a due one is told in a follow-up thought, late and
saying so when the phone was locked or closed past it. Only the tab that holds the creature
ticks, and only while it is awake and on screen, so a stale tab never tells one unheard. A timer for a clock time (`{"at":"5:45 PM"}`) is
worked out on the page in the clock's zone, never by the model (field, 2026-11-13: told at 4:34
that launch was at 5:45, it set 56 minutes); the timers list shows the time now and when each is
due, and setting one again for the same thing moves it, so a corrected time leaves no old timer. Each
pending timer shows as a pill top-right with a countdown. A timer's thought starts 12 s early and
its voice is held for the timer's own second, so it is said on time, not a think-and-voice late
(owner, 2026-11-13); a person who speaks first is answered as ever and told it in that turn. Like jerv, the prompt makes arithmetic
a tool call, not a guess: any sum past single digits, and minutes between two times of day, goes
through `calc`, and the time is looked at again rather than remembered.

**Brain tools (owner, 2026-11-12, 2026-11-13).** A persona can search the owner's JBrain notes
(`brain`, a few search words, answered in a follow-up thought from a few short dated lines) and
file a new note (`jot`, filed like a PWA note: provenance `agent`, source `growbot:<persona>`,
then ingested). Only on the owner's own phone: the persona's Manage tab turns it on for the
phone holding the persona at that moment (migration 0267, `brain_phone_id`), and the api
(`api/growbot_brain.py`) refuses every call unless that phone holds the persona right now. Past
that gate the call runs as the owner across every domain (owner, 2026-11-13: "searching notes
should not be domain restricted with owner key"). The page offers the two fields only while the
box's poll says this phone may; each call is in the call log as kind `brain`. Opening the
persona on any other phone ends the access until the owner turns it on again, and turning it on
names the phone the owner saw (a persona that moved meanwhile is refused). The turn that answers
a search cannot keep a fact, a diary line or a glow, nor search or file again, so words found in
a note cannot steer the creature's memory or file more notes; a persona may file at most 6 notes
in ten minutes and 60 a day.

**Looking things up while he talks (owner, 2026-12-22).** *"add some more tools to Dave
specifically for location and internet searching … helpers or something so we can kind of
maintain a fast response time … keep the grow bot separate from jerv"*, and *"locations should
also include things like speed and direction"*. Two more fields on the same brain-access gate,
asked and answered exactly as a notes search is, so a turn that asks for neither costs nothing:
`web` (a few search words) and `gps` (true; the house keeps its own `where`). The api
(`api/growbot_brain.py` `/web` and `/where`, `jbrain.growbot.lookups`) calls the box's services
directly, never jerv's agent loop and never a model: `web` is one SearXNG search (the metered
tiers behind it as jerv's, no page fetched) answered as an instant answer, a knowledge panel and
the top three hits, a sentence each; a search for something "near me" is asked about the owner's
town instead, so only the town leaves the box. `gps` reads the owner's own phone's newest fix
(OwnTracks), and answers the saved place they are at, the town, speed in mph and an eight-point
heading when moving faster than a walk, altitude while moving, up to three saved places within
2 km, and how old the fix is; a fix over 30 minutes old is where they *were*, with no speed
and no neighbors. A phone's -1 for an unknown speed or course is said as nothing. It
answers in names and miles, never a coordinate, because a robot in a room is heard by whoever is
there, and the follow-up is told to say only the part that was asked. Both follow-ups are quiet
like a notes search's (a web page's words are anyone's; where the owner is stays out of the
soul), and since a web page can now reach it, a quiet turn also keeps no standing rule, reflex,
mood, goal or identity proposal (security review, 2026-12-22). A persona may search the web 20 times in ten minutes and 300 a day. Both are in the call
log as kind `brain`, model `web` or `where`. Opening the persona on another phone or in another browser ends
brain access (above), so with it off the schema carries one `web` field marked *OMIT always*
that tells him to say looking things up is off on this phone and where to turn it on, rather
than that he cannot; with it on, `web` says he can search even if he said earlier he could not
(owner, 2026-12-22: *"When I asked Dave to do it, he said no"*). He says a short "let me look that up" line as he asks; a find
still out after 3 s gets one more ("Hmm, still looking.", varied), said only while nothing else is
talking and nobody has spoken again (owner, 2026-12-22: *"does he say something like 'let me
look that up... hmm...' or does it just wait?"*). Not yet: drive times (the box has no router) and the
robot phone's own GPS.

**Reading a book aloud (owner, 2026-12-22).** *"A tool call that puts Dave into reading mode ... he reads all of the sentences on the page in order. And then keeps taking pictures every once in awhile without me prompting ... he reads until I say Dave stop reading."* A `read` reply field turns reading mode on (true, on a person's turn only) or off (false); `growbot-read.js` does the reading. Between his thoughts it takes a sharp picture from his open eye (up to 1600 px, the camera asked for its best while he reads, since a thought's 320 px picture cannot hold a book's print), asks the brain in a call of its own which complete sentences come next after the ones already read on this page, and says them one at a time. The box renders each line while the one before it is still playing, and a line's end is seen within 0.1 s: asked for only once the last line ended, every sentence was heard a render late, 1.7 to 2.9 s of quiet between sentences in the owner's first book (owner, 2026-12-24: *"after every sentence there was a longer pause than I was expecting"*). The camera can pan (*"he reads in order"*): the brain is shown what was read and leaves out lines before it or cut off at the edge, and the page side drops only lines at the start of an answer that repeat the last ones read (the same words, a letter off at most), or finishes a line an earlier picture cut short; from the first new line on everything is read, so a rhyme or a refrain is never skipped, and a turned page starts over. Nothing new, and it looks again 3 s later, slowing to 8 s; three minutes with nothing new, or no eye open, ends it with a word. A talk-over cuts a sentence, which is said again once the room is quiet; *"Dave, stop reading"* (or a bare *"stop"*) is caught the moment the words land, before any thought (not *"don't stop reading"*; *"stop reading and tell me what happens"* stops and still gets its turn). A voice whose end never comes counts its line said past its time. His idle beats hold while he reads, and each line he reads counts as the visit going on, so the idle dream does not come mid-book; a person's turn is answered, and while reading he is told never to tell the story from memory and to let a stray word from the room pass with an empty say (tonight's log: he recited The Giving Tree from memory, made up a Bluey book's text from a 320 px picture, and read a line a turn). What he read stays in the soul's scratch (`gbRead`, the last 12,000 characters, never in a shared template) and is put in front of him for a day after on a person's turn whose words reach for it (they name the book, the story or reading, or share two words with it), so the book can be talked about (*"he also puts into context ... if I reference it again"*). A turn that carries the book's words, and every turn while he reads, keeps nothing that lasts (no rule, reflex, goal, identity, fact, diary line or note; its lookups stand), his own line heard back is dropped, and printed `==` heads and brackets are flattened (security review, 2026-12-22). Each page joins this visit's conversation, which recall searches; the dream hears only that a book was read, never its words. In the diary as `read_on`, `read_look`, `read_cut` and `read_off`.

**Its name.** Upstream's seed says "I am Sprout" and the creature's own name (`goals.selfName`) is set only when its person confirms one, so a persona named Dave woke up as Sprout. A box creature born fresh (a new, reset or seeded persona) now starts out with its persona's name; one already awake keeps its own, which the owner edits under Soul as "Calls itself" (`NAME_PATCHES`, owner 2026-11-12).

**Sleep (owner, 2026-11-12).** Upstream dreamed every 12 replies, so a long conversation was
broken by dreams. Now a dream comes when the person lets the creature sleep (a `sleep` reply
field), after 5 quiet minutes with the page open (the visit ended), or at the first lull of a
new visit when the last one was never dreamed, since a closed page cannot dream (since 2026-11-14 the box dreams it an hour after the page goes away, and the open lands that answer at once; the open-time dream is the fallback, past a 65-minute gap; `growbot/README.md` "Dreaming after the visit"). A long visit (60
replies, or 20 and half an hour awake) makes it sleepy: its turn says so, and it asks once, at a
natural pause; its permission to sleep lasts three minutes and outranks the dream cooldown. The
conversation since it last slept (newest 80 exchanges) rides the soul, so a dream after a reload
or on the next open still sees it; that dream writes a session summary to the diary and up to 5
facts to the fact book, then clears it, so the dream is the visit's long-term memory. Leave to sleep also ends any seek or mission under way, which would otherwise hold the dream back, and "go to sleep" or "go to bed" is leave to sleep, never a place to seek (found on the box, 2026-11-12). The moon button still dreams on demand (`SLEEP_PATCHES`).

**A dream is read whole (owner, 2026-12-28).** A dream came back from the box's model with one list
left open, so the page could not read it and dropped all of it: no dream screen, no picture, no
diary summary, no facts, and only the stand-in "…I feel a little more me." The box held nothing to
JSON, since the lane drops the page's `response_format` with its other fields. Now a dream, the
page's (`x-gb-dream`, forwarded as `X-Growbot-Page-Dream`) or the sidecar's for later
(`X-Growbot-Dream`), is held to a JSON object by the engine (`growbot_llm.DREAM_FORMAT`; three of
three valid on that dream's own prompt on the box, at no cost a run could tell apart), while a turn
stays free. Under that the page mends a slip it can (a list or object closed in the wrong place, a
trailing comma; `gbJsonMend`, logged `dream_mended`), asks once more when it can't or when the
answer was cut off, since closing one would land half a `keep_rules` or `wants` list as the whole
of it (`dream_unreadable`; never once the dream has ended, and with the stuck-call watchdog's
window started over), and a dream unreadable twice fails as one that slipped away: the
conversation since he last slept is kept for the next dream and he says to ask him to dream again.

**Brain log.** The owner asked (2026-11-12) for a brain log he can hand upstream's developer:
pick 1, 3 or 6 hours and download one zip with what debugging needs. Upstream's own "brain
log" is the creature's diary (`flushLog` in next.html posts a rolling window of its inputs,
goals and actions to `/api/journal` every 8 s, human speech already hashed by `redactQ`), so
the sidecar now forwards each snapshot's rows to `POST /internal/growbot/journal` on the call
log's worker (its soul peek and join key stay behind) and answers `{"ok":true}`; a watch-id
registration is still upstream's cloud link and is kept nowhere. `app.growbot_journal`
(migration 0262, owner-only RLS, kept a week) keeps each row once, keyed by diary id, row
time and a hash of the row, since every snapshot resends rows it sent before. The PWA's
Body tab *Share a brain log…* (DESIGN.md "GrowBot — the brain log") posts to `POST
/api/growbot/brain-log` and gets `growbot-brain-log-<stamp>-<N>h.zip`: `calls.jsonl` (every
call-log row in the window, oldest first, a long system prompt written once under `prompts/`),
`summary.json` (the call log's latency summary), `diary.jsonl` and `diary-pages.json` (the
diary rows and each page load's header), `box.json` (the personas and robots in the window,
numbered, and the models that answered), `manifest.json` and a README for the developer. It
leaves the house, so it carries no ids or secrets of the box's: personas, robots and diaries
are numbered, codes and ids inside text are swapped for those numbers, and bearer-shaped
tokens are cut. Redacted (the default) applies upstream's own rule with upstream's own djb2
`h8`, so a hashed line joins to the diary's: quoted spans become `«h8·Nw»`, a transcription
and the model's reasoning are hashed whole, the creature's words stay. A `.local` LAN name
makes upstream's page count as staging and write its diary raw, so the box hashes the diary's
speech fields (`txt`, `words`, … `SPEECH_KEYS`) whole itself, whatever the page did. Names
read `[name]` everywhere, in either mode: the ones the owner lists (kept on his phone, never on
the box) plus the ones the box already holds (each soul's `goals.owner`, the people named in
visual memories, persona and robot names). The sidecar keeps at most one snapshot per phone
every 2 s, an export builds off the event loop one at a time (409 while one runs), and a zip
stops taking rows past 96 MB, with `cut` in its manifest. A debug token
reads the same zip, always redacted, at `GET /api/debug/growbot/brain-log?hours=`.

**The relay** is the same process, at `wss://jbrain.local:8444/d/<code>` and
`/d/<code>-agent`, reimplementing the envelopes above plus the key check.

**Models.** The default lineup names a vision-capable catalog model so visual memory works:
`qwen3-vl-30b` or `qwen3.8-27b` on the standard engine, `qwen3.8-flash-next` when Flash-Next
is the engine. Upstream's measured budget is ~600–900 prompt tokens and ~10–25 reply tokens
per turn, so latency is dominated by the image prefill on vision turns only. Measured on the
box (2026-11-12): the served 2048-token picture floor blew each 320 px frame up to ~2,100
tokens, three frames a picture turn, ~33 s of prefill against ~5 s for a text turn. The lane
now asks for its own floor per request (`CREATURE_IMAGE_MIN_TOKENS` = 256, read by Flash-Next's
patched engine, `deploy/apply-llama-image-floor.sh`), so note photos keep 2048. STT needs the box's
whisper model provisioned; without it the shim reports STT off and the creature's typed and
talk-button paths still work.

## 3. Flashing — jpanel's path, a Pico board

The Pico is plugged into the **box's** USB, and the owner flashes it from **PWA → Endpoints →
Flash**, as the panels are. A blank RP2350 enumerates as its USB bootloader with no button,
so the first flash needs no BOOTSEL press.

1. `picotool load` the pinned MicroPython UF2 (`RPI_PICO2_W-20260406-v1.28.0.uf2`), supplied
   by the api from the repo like panel firmware (the endpoint sidecar never fetches), and
   reboot.
2. Over the board's USB serial (`/dev/ttyACM*`, cgroup 166, already allowed), `mpremote cp`
   the firmware set with a generated `secrets.py`: the box's Wi-Fi list, the box's LAN IP and
   port 8444 to dial, `jbrain.local` as the TLS server name (so SNI matches the Caddy site;
   MicroPython has no mDNS resolver), and a fresh device key. A changed box IP means a
   re-provision over USB, so the box's DHCP lease should be reserved.
3. Read `PAIRING CODE: gb-…` from the console and show it in the PWA with the link that opens
   the creature for that code.

A reflash of a board already running MicroPython uses `mpremote` alone (or
`machine.bootloader()` then `picotool` for a new MicroPython).

**The clock.** MicroPython's mbedTLS checks a certificate's validity dates against the RTC,
which boots in the past, and Caddy's `tls internal` leaf certificates live hours, so a robot
with no internet would fail `CERT_REQUIRED` as "not yet valid". The `growbot` service answers
SNTP (RFC 4330 server mode: stateless, only a well-formed 48-byte client request, a same-size
reply) on UDP `8123`, published on the LAN; `secrets.py` carries `GROWBOT_NTP_PORT`. The
firmware sets `machine.RTC` from it before every verified dial (three tries, the watchdog
fed), falls back to `ntptime` against the Wi-Fi gateway, and refuses to dial with a clock
before 2026, printing `handshake: FAIL clock` (fail code `clock_unset`). A rekey refuses a
robot without exactly one string `GROWBOT_CA` line (`needs_reflash`), since its new key would
dial unverified.

The endpoint sidecar gains `mpremote` (pip) and `picotool` (apt or a source build; RP2350 needs
picotool 2.x), in `Dockerfile.endpoint` and `dev-setup.sh`. `picotool` talks raw USB, which needs
`c 189:* rmw` in `device_cgroup_rules`: that opens every USB device node to the container, so it
is a security-reviewed change. The sidecar stays on the `internal: true` `panel` network.

## 4. Waves

- **G1 — the box serves the creature.** No new GUI: the upstream app as it is. `growbot/` with
  `site/` + `firmware/` (built) + `patches/` + `server/` + `sync.sh`; `serve.py` (static, CSP, shim, relay with
  key check, ticket exchange); the compose service, the `:8444` Caddy site (and a test that 8443 stays unpublished, until `ANDROID_APP_PLAN.md` published it), `growbot_secrets`,
  `api/growbot_llm.py`, the ticket mint, the `growbot` caller and its `growbot_lane` network. Tests: shim and relay by path,
  the api router and its auth (security paths at 100%), the Caddy site via the existing
  real-Caddy tests, the headless no-egress test. Proven with the stock body firmware hand-edited
  to the box. ✅ Built: until G3's per-lane settings the box picks one creature model (the
  serving engine's first installed vision model, else its first) and ignores the name the page
  sends, so no lane can cold-swap the box; a turn that may swap takes jcode's swap lock.
- **Installing the creature (owner, 2026-11-10): *"can you verify that the app will be able to
  be installed as a pwa on a Android device?"*** Done between G2 and G3: a manifest, icons and a
  service worker that caches nothing, a `/start` that reopens the creature on its robot, and a
  30-day session keyed from `growbot.token` so the installed app outlasts a night and a restart,
  with *Sign out every phone* on the GrowBot screen to end them all (`growbot/README.md`
  "Installing it on a phone").
- **G2 — the PWA flashes the robot.** GUI gate first (three mocks, `PROCESS.md`), covering the
  Endpoints board, pairing code, the open-GrowBot entry and the Ops listing. Then Pico 2 W as an
  endpoint board: `picotool` + `mpremote`, the generated `secrets.py`, device key mint/revoke.
  ✅ Built: flashing lives on the PWA's GrowBot screen (`api/growbot_flash.py`, one in-process
  job with load / copy / join phases), and the Endpoints board points a Pico there. The endpoint
  sidecar's `pico.py` drives `picotool` 2.1.1 (Debian trixie's package) and `mpremote` 1.28.0,
  with `c 189:* rmw` for raw USB; picotool is handed only the bus/address of a sysfs-verified
  2e8a:000f. The UF2 is vendored by `apply.py` into `growbot/firmware/` with `SHA256SUMS`, and
  the api reads it off a read-only mount. The key is minted only after the board has said which
  robot it is; a robot is paired once the relay stamps its `last_seen_at` (migration 0255 adds
  `name`, `revoked_at`, `last_seen_at`, and a NULL `key_hash` for a revoke). Measured, not
  guessed: the box's LAN IPv4 comes from AdGuard's `dns_addresses` (else the owner types it); the
  CA is written as base64 DER because `wifi_store` reads no bytes literal; a reset comes before
  every copy because a running robot's 8 s hardware watchdog would cut a copy off. The box's
  root is now a PWA download (`GET /api/lan/root.crt`), closing §6's first question. The robot
  sets its clock from the box's SNTP before a verified dial (§3). Not yet run on hardware: the
  first real flash is pending.
- **G3 — settings from the PWA.** GUI gate first (the PWA GrowBot card). The
  `growbot_settings` table, its RLS and isolation test, the owner routes, the app's pickup and
  report route, and the apply hook with idle reload (§2b).
- **G4 — the creature on the box, and profiles.** GUI gate passed (owner, 2026-11-10: mock B, three tabs,
  `docs/mocks/growbot-personas/b-three-tabs.html`; binding spec
  in `docs/reference/DESIGN.md` "GrowBot — the desk robot's screen"). Built in four PRs:
  - **G4a — personas on the box** ✅ (#1815). The persona and checkpoint tables under owner-only RLS with
    their isolation tests; the owner and debug routes (list, add from a seed, rename,
    duplicate, edit a config region, export, import, reset, delete, checkpoint save, list and
    restore); the sidecar's `growbot.token` routes that pull and push the soul of the persona a
    phone was opened as, with the version and holder checks; tickets that name a persona and
    whether it wears the body, and the body's rider, settable from the PWA's Body tab for a
    persona already open on another phone (B's *Who wears Fish*), with its own auth test.
  - **G4b — the phone follows the box** ✅. The `gb_session` carries the persona and the
    phone's id; the shim's soul routes; the relay lets only the rider's phone drive a body (a G2
    phone only while no persona rides it) and drops one that stops riding; the loader patch
    (pull before the page loads, push as the soul is written, an owner's edit and a hand-over
    noticed within a poll, the *it has moved* and *it was deleted* pages, and the creature's own
    pairing box answering that pairing is JBrain's). See `growbot/README.md` "Personas".
  - **G4c — the screen** ✅. The Personas, Body and Phones tabs, the launch sheet, *Who wears
    Fish*, the hand-over banners, *On another phone* with a persona and the body, and the
    persona page with its tabs (soul and editor, checkpoints, manage). "This phone" is learned
    from a launch here that lands (the creature's phone id is another origin's), and the
    launcher tile says who wears the body. Since 2026-11-12 the Body tab also moves the robot
    (owner: *"if the body is turned on … call the policies directly to have it try and do
    movements from my pwa commands"*): a remote laid out like upstream's Policy Remote
    (`tester/policy.html`) sends each move to the creature on the rider's phone over the
    side channel, since the policies run on that phone's motion sensors (README "Moves from
    JBrain"). Its *Get up* trick (2026-11-14) runs upstream's tested get-up from lying on its
    back as the person's own explicit ask, since whoever presses it is watching. Since
    2026-11-16 upstream's spoken and model-chosen get-ups are on by default (owner chose *"On,
    and automatic"*; `?getupnamed=0` still turns them off), a fall the creature didn't make
    itself wakes one turn of the model so it notices, and *"follow me"* (`follow:"me"`) runs
    the Body tab's trained follower, with every turn while it runs told it is following, for
    how long, and where the person is. The Dave simulator (`growbot/sim/README.md`) is where
    those were proven before they reached the robot.
  - **G4d — visual memories.** ✅ Migration 0258 (`growbot_memories`, owner-only under RLS
    with its isolation test); the pictures in the blob store's own `growbot-memories`
    namespace, deleted only once no memory or checkpoint names them. The phone syncs record by
    record against what both sides last agreed on (`growbot-box.js`), with apply.py pinning
    `vmNs()` to the persona and holding the creature's store until the box's records are in. A
    checkpoint keeps them and a restore brings them back; reset and import clear them (their
    checkpoint keeps them); duplicate copies them; export leaves them out. The persona page's
    *Memories* tab is the grid with an armed delete and a viewer.
- **Upstream policy watch (owner, 2026-11-12): *"occasionally the grow bot official repo will
  post up new policies … a way for the jbrain pwa to check"*.** ✅ The api checks upstream's
  commits feed every 12 hours and, once `main` has moved off the pin, lists the changed policy
  files with one GitHub compare call. It notifies the owner once per new upstream head that brings
  any, and shows them on the Body tab's *Walks and spins* card (GUI gate passed: mock A,
  `docs/mocks/growbot-policies/a-body-card.html`). Bringing them in is still a sync PR, and the
  card says so. See `growbot/README.md` "Upstream and patches".
- **Training our own walks (owner, 2026-11-13): *"the training repo is where we set up the
  actual environment … and then in my jbrain2 repo, we make a task that can run from there
  like I was doing my math stuff"*.** ✅ for the training side. The environment, reward, config
  and kept weights live in `github.com/jeffmhopkins/GrowBot_Training` (MuJoCo + PPO on the CPU;
  a slow walk steered by one heading-error input, exported in the runner's `segments` format
  with the error on `cmd_yaw`). The Launcher's `growbot_heading_walk` job
  (listed in the training repo's `jobs.toml`) trains it on the box and hands back the run as a
  tarball with the policy JSON and a browser 3D `replay.html`. ✅ Driving it (owner,
  2026-11-14: *"modify this GUI to be able to handle loading these policies … pull it directly
  from the tasks that train them"*): the Body tab's *Trained walks* sheet copies a finished
  job's `policy_final.json` into the box's policy library (migration 0268,
  `app.growbot_policies`, owner-only under RLS), and the Move pane's *Walk with* row picks one.
  A walk move then carries the policy's id; the sidecar hands the creature its JSON
  (`/api/box/policy`, read from the api's internal route), and `gbTrainedWalk` in
  `growbot-box.js` runs it on the phone: the training's neutral settle, gravity leveled to
  +z, the heading integrated from the leveled gyro, and each pad key a target heading (ahead,
  ±90°, behind or backing away when the walk takes speed), with the stock walks' tip, grab,
  pause and hide stops. No sync PR is needed per walk. ◻️ Bench check: the turn sign on the
  real robot. ✅ Watching it from the phone (owner, 2026-11-14: *"viewed on my phone in real time as
  it's training … the result needs to be able to be downloaded or at least in a location that a
  debug token can be handed to Claude"*): the spec's `live_dir` is the run's `live/` folder,
  which the job screen's Live card shows while it trains (progress, time left, the walk's
  numbers, a 3D replay of the latest checkpoint, its weights), and the finished tarball
  downloads from the Result tab; a debug token reads the same through `/debug/jlaunch`.
  ✅ The second walk (owner, 2026-11-14: *"stand up with the phone more upright and have him
  waddle backwards which would be towards where the camera is looking … This way he would be
  able to like follow faces"*): `configs/camera_walk.toml` in the training repo, run by the
  Launcher's `growbot_camera_walk` job. It measures the heading error from the tail (the
  camera's side), pays for standing a few degrees taller (the sim body tops out about 8°
  above its resting pitch, so a phone wedge is the bigger lever), and starts 3 in 10
  episodes folded flat so getting up is part of the walk rather than a separate policy.
  It then became the one face-following policy (owner, 2026-11-14: *"the one policy with a
  speed and direction kind of fits all the bills"*): besides the heading it takes a speed
  (`cmd_forward`: walk up, stop and keep facing, back away) and a camera height (`cmd_pitch`:
  stand tall, or lower so the camera looks further up), which `growbot_runner.js` now passes
  through from `cmd.pitch` (+1, standing tall, when the app sends none). The optional `growbot_look` job trains a stand-in-place
  specialist on `configs/look.toml`, for if the walk wobbles when stopped.
  ✅ New training jobs without a box update (owner, 2026-11-14: *"have those tasks sent over to
  the training repo and then my server pulls them automatically from there … with a refresh
  button"*): the GrowBot jobs are no longer in `specs.py`. They are read from the training
  repo's `jobs.toml` (`jlaunch/src/jlaunch_ctl/catalog.py`): each entry names a config under
  `configs/`, and the launcher runs it through the one fixed pipeline (install, smoke,
  `./run.sh --config`, package), so the file can't put a command on the box. The Jobs screen's
  refresh button (and a debug token's `POST /jlaunch/specs/refresh`) re-reads it; the box
  also re-reads it when it starts and before each Start, and a run clones the exact commit it
  was read at and records it.
  ✅ Kept walks from the training repo (owner, 2026-11-14: *"finished policies should get saved
  to our training repo, and the growbot GUI in our pwa should pull from that on a refresh"*;
  only *"the ones we pick"*): a kept run lives in the training repo's `policies/<slug>/`, and
  `policies/index.toml` lists the ones the Body tab offers. The launcher reads the index and the
  files with the jobs refresh (`jlaunch_ctl/policy_index.py`, checked against their git blob
  ids). The *Trained walks* sheet's Refresh (`POST /growbot/policies/refresh`, with a debug
  twin) makes the library match: it adds new entries, swaps changed weights in place, and
  removes dropped entries. Walks added from a job are left alone. A mistake in the index
  keeps the last good walks and never holds up the Jobs list.
- **G5 — the diary.** GUI gate first. The diary via the api into Postgres under RLS, readable in
  the PWA; optionally offered to JBrain as a note, owner-confirmed, never automatic. Its store
  landed early with the brain log (§2 "Brain log", migration 0262); reading it in the PWA and
  the note remain.

## 5. What only the owner can do

Build the body and put lithium AAs in; plug the Pico into the box's USB once; open GrowBot from
the PWA on the phone and accept the box's certificate (or have the root installed — the open gap
named in `../runbooks/LOCAL_ACCESS.md`). Everything else is PWA-operable.

## 6. Open questions

- Whether the owner's phone browser already trusts the box's root, or G1 also needs the
  root-download page that `LOCAL_ACCESS.md` names as a gap.
- Which local engine is usually up, which fixes the default vision model.
- Upstream moves fast (dated build tags in every comment). `sync.sh` keeps the patch set
  small enough to re-apply; a sync is its own PR. The box now says when one is due (the
  upstream policy watch, §4).
