# growbot — the desk robot's brain on the box

> **Status:** Living · **Last verified:** 2026-12-31

The GrowBot (growbot.dev) is a Raspberry Pi Pico 2 W robot whose "creature" is a web app on a
phone. Stock, it thinks, hears, speaks and relays its leg commands through upstream's cloud.
Here all of it runs on the box: this directory holds the app, the server that serves it, and
(later waves) the firmware we flash. The plan, and why each piece is shaped as it is, is
[`docs/plans/GROWBOT_PLAN.md`](../docs/plans/GROWBOT_PLAN.md).

## Layout

| Path | What |
| --- | --- |
| `server/serve.py` | The sidecar: static app, `/api` shim, robot relay, ticket exchange. Stdlib only. |
| `site/` | The web root it serves (built from upstream + patches; committed, so the box needs no build). |
| `firmware/` | What PWA flashing writes to a robot: the pinned MicroPython UF2, the patched robot firmware, and `SHA256SUMS` over both (built). |
| `sim/` | The Dave simulator: the real page against GrowBot_Training's MuJoCo sim body, no robot or phone ([sim/README.md](sim/README.md)). |

## Upstream and patches

`site/` and `firmware/` are built, never hand-edited. `patches/upstream.json` pins the
britcruise9/GrowBot commit and every third-party asset (ONNX Runtime Web, Silero VAD,
MediaPipe tasks-vision, its BlazeFace models and the pose model) by canonical URL and SHA-256; each matched the
copy growbot.dev serves byte for byte when pinned. MediaPipe's non-SIMD wasm fallback is left
out (every phone browser the creature supports has SIMD), and so is meSpeak.
`patches/apply.py` copies upstream's `app/` (minus the Custom-agent tab, the superseded face
page and the feedback widget), applies exact replacements that each must match a stated number
of times, adds `growbot-box.js`, refuses an inline handler the CSP can't hash, and patches the firmware to dial the box
with its key, pinning the box CA when `secrets.py` carries one (`GROWBOT_CA`, DER as a
base64 string, since `wifi_store`'s restricted parser reads no bytes literal). A verified
dial first sets the clock, because mbedTLS checks the certificate's dates against an RTC that
boots in the past and the box's leaf certificates live hours: SNTP from `serve.py` on
`GROWBOT_NTP_PORT` (UDP 8123, published on the LAN), three tries feeding the watchdog, then
the Wi-Fi gateway's NTP; a clock still before 2026 refuses to dial and prints
`handshake: FAIL clock`, which the flasher reports as `clock_unset`. rp2's `time` epoch is
1970 (most ports' is 2000), so the patch reads it from `time.gmtime(0)`. It also
vendors MicroPython (`upstream.json` `micropython`: `RPI_PICO2_W-20260406-v1.28.0.uf2`,
MIT, pinned by SHA-256 like every asset) into `firmware/` and writes `firmware/SHA256SUMS`
over the UF2 and the five files a flash copies. It builds in a staging
directory, so a patch that stops matching fails with its name and leaves the committed tree
alone.

### The live layer

growbot.dev runs ahead of GitHub, and the site is what the owner asked for, so the pin has two
parts (`GROWBOT_UPSTREAM_CATCHUP_PLAN.md` U1). `commit` is the GitHub commit, which brings the
firmware, the policies and every app file the site hasn't changed. `live` names the files
growbot.dev serves newer than that commit, `{base, taken, files: [{path, sha256}]}`, and their
bytes are committed in `patches/live/`: `sync.sh` lays them over the GitHub checkout after
checking each one's SHA-256, so a rebuild never depends on what growbot.dev serves today. A
changed commit fails the lay until `--refresh-live` re-takes the live files against it.
`github_files` is the SHA-256 of every app path at the GitHub commit, which the lay checks the
checkout against and the box's watcher can compare with later.

Only `./sync.sh --refresh-live`, run in a catch-up PR, fetches from growbot.dev
(`patches/live.py refresh`). It fetches every app path in the pinned tree plus every
same-origin script, `import`, worker and injected `.src` the served `v3/next.html` and its
modules reference (a path answered with an HTML page instead of the file counts as not served),
pins each file whose bytes differ from GitHub's, and fails on a pinned file no longer served.
Files the build excludes, and two the site serves that we never take (meSpeak, Vercel's
insights), are skipped. The site's bytes are under the same license as the GitHub repo
(PolyForm Noncommercial 1.0.0, confirmed with upstream's author on 2026-12-21).

Three of upstream's switch families are cut out with their `/*NAME{*/ … /*}NAME*/` fences
before any patch runs (`STRIPPED_FENCES` in `apply.py`), which upstream itself defines as the
page with the switch off, byte for byte:

| Family | Why |
| --- | --- |
| `EXPLORE` | Upstream's explore X1–X8 duplicate ours (`GROWBOT_EXPLORE_PLAN.md`), which the box's explore pref decides. |
| `RESTTALL` | His rest is the owner's (`gb_rest_stand`, `REST_STAND_PATCHES`). Upstream's stand tall is now 40/140, the owner's upright rest itself, and `tall` keeps the 50/130 stance he rested in before. |
| `STT-OR` | OpenRouter's paid transcribers and the Groq park reroute. The box transcribes. |

No cloud, ever: the CSP stops a fetch but not a link, so every way off the box upstream's pages
offer (the store's checkout and kit sheet, the help sheet's growbot.dev, Discord and email rows,
the brand's growbot.dev link, the cloud watch link, the own-key row's OpenRouter link, the
local-brain row's `https://` builder, the ad-attribution tag) is patched out at its source
(`NO_CLOUD_PATCHES`). `test_growbot_site.py` reads every built text file but the vendored
bundles for a scheme or `mailto:` literal and for a navigation to one, against an exact
allowlist (the SVG namespace, the relay's `wss://`/`ws://`, the robot's setup address), and the
Dave sim's run fails on any request, socket, navigation or popup that leaves the box.

Upstream's brain reset (Settings, soul) keeps its undo copy on the phone and forgets his
pictures by moving their namespace, which the box's own namespace never does. On the box it is
one call, `POST /api/box/persona {op: "reset"}` (`BRAIN_BOX_PATCHES`, growbot-box.js
`gbBoxBrain`). The api checkpoints the soul and his pictures, then writes a newborn
(`souls.reborn`: what he came with, his person's languages, a new `brainAt`) and clears the
pictures. The sidecar keeps that checkpoint's id for this phone alone, and `{op: "undo"}`
restores it once, within ten minutes, while the phone still holds the persona. The page never
names a checkpoint, and the api refuses any but a phone reset of that persona from the last ten
minutes. The pull's `undo_s` keeps the panel's Undo across a reload. The page sends the version
it holds, so an owner's edit it has not pulled wins (409 `newer`), and the phone's own
checkpoints are pruned in a bucket of their own (`PHONE_KEEP`), so a page that resets over and
over never pushes out the owner's history. The reset answers with the new brain, which the page
writes where its other tabs read it, so upstream's `brainAt` check reloads any still on the old
one. Nothing of the old brain stays on the phone, and the
owner's checkpoints and restore are unchanged.

To move to a new upstream: change the pin in `upstream.json` (and run `./sync.sh
--refresh-live` to take the site's newer files), run `./sync.sh`, and review the diff in its own
PR.

The box watches for that moment itself (`backend/src/jbrain/growbot/upstream.py`). Every 12
hours the api reads upstream's commits Atom feed through the shared SSRF-guarded fetcher. When
`main` has moved off the pin, one unauthenticated GitHub `compare` call lists the changed files;
a compare already answered for that pin and head is never asked again. The policy files (JSON
under `app/policies/`, `app/policy*.json`, the root `policies/` but its `index.json`, and
`policy/`) are kept in the `growbot_upstream`
setting. The owner gets one notification per new upstream head that brings any, and the PWA's
Body tab shows them on its *Walks and spins* card with *Check now* (at most once a minute).
`GET`/`POST /api/debug/growbot/upstream[/check]` read and run the same check with a debug
token.

GitHub trails growbot.dev by weeks, so the same check can also read growbot.dev itself
(`upstream_site.py`, plan U5): the app's files and every module the served pages load, as
`./sync.sh --refresh-live` takes them, through `fetch_bytes` only (never `fetch`, whose fallback
is a cloud service), each compared with the hash the box was built from (`upstream.json`'s
`live` files, else `github_files`, skipping `live.not_taken`). It is an outward request, so it
is **off until the owner turns it on** with *Watch growbot.dev* on the same card
(`POST /api/growbot/upstream/site {on}`; the debug token's twin is under `/api/debug/growbot`).
Then each check lists the files that moved (`changed`, `new`, or a live file `gone`), and the
owner gets one notification per new set of them. The box never pulls code from it: a catch-up
is still a PR. The api reads the pin off a read-only mount of `patches/` (`growbot_patches_dir`). `backend/tests/unit/test_growbot_site.py` holds the promises on the built
bytes. Upstream's license (PolyForm Noncommercial 1.0.0) is `LICENSE`; the vendored projects'
license texts ship beside their files. The GrowBot name and logo are upstream's trademarks.

## How it runs

The compose service `growbot` (`deploy/docker-compose.yml`, `deploy/Dockerfile.growbot`) is a
bare `python:3.12-slim` running `python3 /app/server/serve.py`, with this directory bind-mounted
read-only at `/app`, so **Ops → Update** ships a page or server change with no rebuild. It is
default-on (no compose profile), publishes no port, and sits on `edge` (Caddy reaches it) and
`growbot_lane`, an egress-free network only `api` and `tts-stt` share, so it has no route to the
database, the supervisor or the model gateway.

Caddy's LAN site `https://jbrain.local:8444` (rendered by `deploy/proxy-lan-conf.sh` from
`JBRAIN_LAN_ADDR`, same `tls internal` CA as the LAN app) is the way in at home. It is its own
origin because upstream's root-absolute paths (`/api/…`, `/v3/…`) collide with the PWA's.

### Away from home

So the PWA opens a persona from anywhere (owner, 2026-11-11), the creature is also served on
`https://growbot.<host>` through the Cloudflare tunnel, where `<host>` is
`JBRAIN_JCODE_PREVIEW_BASE_HOST`: `deploy/proxy-preview-conf.sh` renders it beside the
previews' `http://*.<host>` site, so it rides their wildcard tunnel route and DNS record and
needs no Cloudflare change (and exists exactly when they do: tunnel mode, base host set). Its
certificate is Cloudflare's, so a phone installs nothing. It is the `:8444` block with three
doors shut: `/setup.html`, `/setup.js` and `/box-root.crt` are for a phone at home, and a
cookieless `/d/` (a robot dialing the relay, never a phone) 404s, since a robot dials in on the
LAN. Caddy only sniffs for a cookie named `gb_session`, so the sidecar is the real gate: the away
site stamps `X-Growbot-Away` on every request (`:8444` strips it), and a relay socket wearing it
without a valid session is 403, keeping the robots' unauthenticated budget and their key guesses
on the LAN. `/open` spends one ticket per client at a time and 16 in all, since its backoff
counts a failure only once the api answers; away clients are keyed by address, an IPv6 one by
its /64. A signed-in phone's `/d/` passes, so a
persona opened away still wears its body at home through the relay. Cloudflare sees this site's
traffic (chat, voice, camera frames), as it does the PWA's. One thing the LAN origin never had:
the jcode previews (`<slug>-preview.<host>`, the owner's own sandboxed dev apps) are same-site
with it, so a hostile preview the phone opened could toss a `Domain=<host>` `gb_session` that
signs the phone out there, or spend `/open`'s backoff. Neither reaches a session, the relay or a
response (exact-Origin checks, `frame-ancestors` naming the PWA alone, no CORS); a `__Host-` cookie name would
close the first, at the cost of signing every phone out once.

The api picks the link: a ticket minted from the PWA on the LAN site opens on `:8444`, one
minted from anywhere else on the away name (`growbot.opens_away`; `GET /api/growbot/status`
says which as `away`, and the PWA skips the box-certificate sheet when it is true). The robot's
own phone asks for `where: "lan"`, because its setup page follows only `:8444`'s links. A
phone's session is per origin, so the first open away is a fresh sign-in on that phone. Behind
the tunnel Caddy's peer is the connector, so the sidecar takes the client from Cloudflare's
`Cf-Connecting-IP` when, and only when, Caddy's `X-Real-IP` is `cloudflared` (as the api's
`client_ip.py` does): otherwise every away client would share one backoff bucket.

Cloudflare's Browser Cache TTL rewrites the sidecar's `no-cache` on a `.js` to `max-age=14400`,
so away, a phone reused the old script for hours after an update had landed (owner,
2026-11-13). `apply.py` therefore writes each of our own scripts' tags with a hash of the file
(`/growbot-talklog.js?v=…`): a changed file is a new URL that no cache on the way has seen.

| Env | Default | Meaning |
| --- | --- | --- |
| `GROWBOT_PORT` | `8810` | Listen port (plain HTTP, behind Caddy). |
| `GROWBOT_SITE` | `/app/site` | Web root. |
| `GROWBOT_API_URL` | `http://api:8000` | The api: ticket redeem, robot verify, the model lane. |
| `GROWBOT_TTS_URL` | `http://tts-stt:8801` | Kokoro `/tts`, Parakeet `/v1/audio/transcriptions` and the sound tagger `/tag`. |
| `GROWBOT_TOKEN_FILE` | `/run/jbrain-growbot/growbot.token` | Bearer for the api's `/internal/growbot/*`; re-read per call. |
| `GROWBOT_DEFAULT_MODEL` | `qwen4-35b-a3b-q8e` | Lineup fallback while the api lists no models. |
| `GROWBOT_TRUSTED_PROXY` | `proxy` | The one peer whose `X-Real-IP` is believed (Caddy's compose name, re-resolved every minute). |
| `GROWBOT_TRUSTED_TUNNEL` | `cloudflared` | The connector: when Caddy's `X-Real-IP` is it, `Cf-Connecting-IP` names the client. Unresolvable (no tunnel) trusts nothing. |

## Flashing a robot (wave G2)

The owner plugs the robot's Pico 2 W into the box's USB and adds it from the PWA's GrowBot
screen (`backend/src/jbrain/api/growbot_flash.py`). The endpoint sidecar
(`deploy/endpoint/pico.py`) does the device work: `picotool` writes the UF2 to a board in
its RP2350 bootloader (2e8a:000f, no button needed on a blank one; `mpremote bootloader`
first if it is running), `mpremote` reads its pairing code, then copies `relay_chip.py` as
`main.py` with `act_engine.py`, `PicoRobotics.py`, `wifi_store.py`, `wifi_recovery.py` and a
generated `secrets.py` (`backend/src/jbrain/growbot/provision.py`: the box's LAN IPv4 from
AdGuard, port 8444, the LAN name as SNI, the minted key, the box root, and the Wi-Fi list in
the managed `# BEGIN GROWBOT WIFI V1` block). The key is minted only after the board says
which robot it is. A robot counts as paired once the relay verifies its hello, which stamps
its `last_seen_at`. A rekey swaps the one `GROWBOT_KEY` line in place; a revoke nulls the key
and drops the robot off the relay.

## Installing it on a phone

Chrome on Android offers *Install app* for the creature: `v3/next.html` links
`/manifest.webmanifest` (full screen, start page `/start`, icons under `/icons/`), and
`growbot-box.js` registers `/sw.js`, which caches nothing and only shows a "can't reach the box"
page when the phone is off the Wi-Fi. These four files are the only ones served without a
session, because Chrome fetches the manifest and icons with no cookie. `/start` sends a
signed-in phone back into the creature on its session's robot, and a phone whose session
has lapsed to `/setup.html`. Chrome
installs only from a site it trusts, so the phone needs the box's root certificate installed
(the GrowBot screen's *Download the box's certificate*), not a warning clicked through. On an
iPhone a home-screen app keeps its own storage and cookies apart from Safari's, so it is
another phone to the box: open the persona there (a fresh code) and Safari's copy shows that it
has moved.

## Setting up the robot's phone

That phone is signed in to nothing, so JBrain's GrowBot screen shows two codes under *Set up
another phone*. The first, scanned with the camera app, opens `/setup.html` on this site: a
*Download the box's certificate* button (`/box-root.crt`, the public half of Caddy's internal
CA, read from the api's `/internal/growbot/lan-root` and served only here on the LAN) and a
scanner (`setup.js`, Chrome's built-in `BarcodeDetector`). The second is a one-time ticket for
the robot chosen there (or none); the scanner follows only this origin's `/open?ticket=` link,
so a code from anywhere else opens nothing. A lapsed installed app's `/start` lands on the same
page, so getting it back is one scan.

## Security

- **Opening it.** The owner mints a one-time ticket through the api (`POST /api/growbot/ticket`;
  until G2 adds the PWA entry, through the owner debug API's copy). `GET /open?ticket=…[&id=<code>]` redeems it and sets `gb_session` (HttpOnly, Secure,
  SameSite=Strict, 30 days, renewed at most daily by any page load or call), then answers a page that moves on to
  the creature by itself. Not a 302: the PWA's link may be a cross-site navigation (the PWA reached by its public name), and Chrome
  withholds a Strict cookie for the rest of a cross-site redirect chain, so a redirect landed
  the phone on the creature signed out. The cookie carries, under its HMAC, the robot code the api says the ticket was minted for (the
  PWA names it at mint, migration 0256; the link's `id` is never trusted), and the relay
  lets that phone join that robot alone: pairing is JBrain's, and a code typed into the
  creature's own pairing box is refused (`403 pair from JBrain`). The key is derived from
  `growbot.token` and `growbot-session.token`: nothing is stored, a restart keeps phones signed
  in, and *Sign out every phone* (the GrowBot screen, or the debug API's
  `POST /growbot/sessions/reset`) re-mints the second file, which signs every phone out at once. Every other route answers 401 without it, decided from
  the request head: without a session nothing but a body-less `/open`, `/start` or one of the
  installed app's own files (`PUBLIC_PATHS`: manifest, worker, icons, setup page, voice shim) is read, and the 401 closes the connection, so an anonymous client never
  costs the process an upload. Requests that act must also come from this origin, since the PWA
  on `:443` is the same *site* and SameSite alone would let its requests carry the cookie: a
  non-GET `/api` call with a foreign `Origin` is 403 (one with no `Origin` is allowed, as a
  same-origin fetch may omit it and a cross-origin one cannot), and the phone side of the relay
  must send this origin's `Origin` or is 403.
- **The owner's session never arrives.** Browsers send cookies regardless of port, so the PWA's
  `__Host-jbrain_session` would reach `:8444`. Caddy rebuilds the `Cookie` header to hold
  `gb_session` alone, or drops it, and never routes `/internal*`.
- **No egress.** Every response carries a CSP of `'self'` for every fetch directive (`blob:` and
  `data:` where the app needs them, `'wasm-unsafe-eval'` for ONNX Runtime and MediaPipe, and
  the hashes of the pages' inline scripts, which `serve.py` works out at start, never `'unsafe-inline'` for scripts), with
  `frame-ancestors 'self'` plus the PWA's own origin (`GROWBOT_PWA_HOST`, the box's `JBRAIN_DOMAIN`, away; the
  site's name less `:8444` at home; never a wildcard, so a jcode preview cannot frame it: the GrowBot screen
  opens the creature in place, in a sandboxed frame with no top navigation), `base-uri 'self'`, `form-action 'self'` and `object-src 'none'`,
  plus `nosniff`, `no-referrer` and a Permissions-Policy granting camera, microphone and the
  motion sensors to this origin. The server calls only the three URLs above, with environment
  proxies and redirects disabled. A chat message keeps only `text` parts and inline
  `data:image/…;base64,` images (no image by URL, video, audio or any other part type), so no
  message can have the model's engine fetch anything.
- **The api's routes.** `GET /internal/robots` (`{robots: [{code, since, creature}]}`, the
  robots on the relay now, and whether a creature page listens on each one's side channel),
  `POST /internal/robots/drop` (`{code}`: close a revoked robot's socket, 1008) and
  `POST /internal/robots/move` (below) take `Authorization: Bearer <growbot.token>`, compared in constant time; without it
  the request is 401 before any body is read. Caddy's site 404s `/internal*`, so they are
  reachable only from a container on `edge` or `growbot_lane` that holds the token.
- **The robot.** The relay's chip side has no browser and no cookie: its first frame must be a
  `hello` whose `key` the api verifies for that pairing code, or the socket is closed (1008). The
  key is stripped from the hello before phones see it and is never logged. A robot flashed
  without `BOX_CA` in `secrets.py` dials TLS unverified, so anyone who can impersonate the box on
  the LAN could take its key and pose as that robot (never anything more); PWA flashing
  always writes the CA, and refuses to flash at all when the box's root cannot be read.
- **Limits.** 16 KiB of request head, 16 MiB of body (`Content-Length` up to 10 digits, chunk
  sizes up to 8 hex digits, checked before any `100 Continue`), 512 connections, 256 KiB per
  WebSocket message, 256 sockets, 8 phones (or agents) per code. Cookieless sockets (robots
  until their hello is verified) have their own budget of 16, and a verified robot leaves it.
  Failed `/open` tickets and failed robot hellos are counted per client (Caddy's `X-Real-IP`,
  believed only from the proxy, whose last good address is kept if a lookup fails): 8 in 5
  minutes and that client gets 429 until the window passes. Tickets and hellos keep separate
  counts, and so do cross-site `/open` navigations, so a page the owner visits cannot lock out
  the PWA's own link; an `/open` that is not a top-level navigation (`Sec-Fetch-Dest` other than
  `document`, except `empty` with `Sec-Fetch-Mode: navigate`, the installed app's service worker
  passing the link on; a frame is refused unless it is same-site and its `Referer` is the PWA's
  origin, the GrowBot screen opening it in place) is 403 and never counted, and a cookieless socket that sends an `Origin` (a
  browser, never the chip) is 403. The counts are only per client while Docker hands Caddy the
  real source address; behind a userland proxy every client shares one count. Socket slots are taken at the
  admission check, so a burst cannot overshoot them. Outbound calls run on pools apart from
  static serving: 8 threads for brain, Kokoro and speech-to-text calls, 2 for the model list, and 2
  for ticket redeem and robot verify, so slow brain calls never queue the doors. A pairing code's channel exists only while an admitted socket
  is on it. Static paths are percent-decoded once; dot segments, dotfiles, backslashes, NULs
  and anything resolving outside the root are 404, and there is no directory listing.

## The `/api` shim

What the upstream app calls, and what answers on the box:

| Route | Answer |
| --- | --- |
| `/api/config` | `{fast, active, dream, fallback}`: one installed model, vision-capable first. |
| `/api/models` | `{simple, all}`: the box's installed models from the api, all free to run. |
| `/api/llm?target=openrouter`, `/api/llm-stream?target=openrouter` | The api's `/internal/growbot/llm/v1/chat/completions`, body reduced to the engine fields; an unknown model becomes the default. The stream is passed through as SSE as it arrives. A chat carrying audio (the page's sound-naming ear) never reaches the brain, which cannot hear: its `input_audio` WAV goes to the speech service's sound tagger (`/tag`) and the answer is the ear's name for it, in the same chat shape. `SPEECH: someone is talking` when speech is the clip's clearest sound at 0.4 or more (the page then sends the clip to whisper), else up to two sounds at 0.3 or more, said as a likelihood ("a noise that might be bark or dog", or "what sounds like …" at 0.7 or more; place and family labels such as Inside or Animal dropped, a label inside one already said folded in), else empty, which the ear reads as silence. An `audio_url` is never fetched. A turn whose last user message carries a picture has the faces in its newest one named by the lane against the Voices tab's profile photos (`docs/plans/FACE_ID_PLAN.md`): one added line, and a maybe's photo after it to compare. |
| `/api/llm?target=groq-audio\|deepinfra-audio` | Parakeet on `GROWBOT_TTS_URL`, the box's only speech-to-text, whatever language the page names (a phone set to another language is heard as English; the call log keeps the language it named). The request is rebuilt as `model=parakeet`, `response_format=verbose_json`, dropping upstream's whisper fields, and the answer normalized so `text` and every segment's `no_speech_prob` and `avg_logprob` exist (Parakeet gives no `no_speech_prob`, and a missing one reads as speech). 503 when it fails, never 429, with `error` saying which: not running, over 60 s, or the HTTP status it answered. A WAV clip is tagged alongside the transcription, and when the words are not empty, a sound other than the person's voice at 0.4 or more rides back as `gb_sounds` ("a noise that might be piano"); the page makes it the ear's newest hearing (`EAR_TAG_PATCHES`). Beside them the sidecar asks `tts-stt` for the clip's voiceprint and the api's `/internal/growbot/voices/match` for the family voice it matches (`docs/plans/VOICE_ID_PLAN.md`), and returns who spoke as `gb_voice` ("Quorra's voice, one you know", "a voice you don't know yet, maybe a woman's", or only the tagger's guess when no match could be had). A clip of 4 to 30 s is split where the voice changes (`tts-stt`'s `/voiceturns`), each voice matched (two prints of one named person are one voice), and Parakeet's word times say who said what ("2 voices took turns: Quorra's voice, one you know: \"hi Dave\"; then voice A, one you don't know, maybe a child's: \"can we play\""); the page puts it on the turn's sense lines for a minute (`VOICE_ID_PATCHES`), and the call log keeps it as `detail.voice`. |
| `/api/fish-tts` | `tts-stt` `GET /tts` with the text, a `kokoro-*` or `qwen3-*` voice (else Kokoro's default), speed and pitch; WAV back. An owner's cloned voice (`qwen3-clone-*`) goes to the api's `POST /internal/growbot/tts/clone` instead, and is the default voice when the api won't speak it. A reply's first line gets 80 ms of silence ahead of it and a line that follows another (`cont`) 320 ms, not tts-stt's own 400 on every line. 503 when down, never 401/402, which upstream latches as a dead voice. |
| `/api/device` | One owned device, nothing metered. |
| `/api/redeem`, `/api/transfer` | 410: no credits on the box. |
| `DELETE /api/journal`, `DELETE /api/episodes` | 200 `{"ok":true}` (the app's erase flow reads JSON); nothing is stored to erase. |
| `/api/gallery?…&download=1` | 404: no soul or policy gallery on the box. |
| `POST /api/journal` (a diary snapshot: `sid` and `log`) | its rows to the api's `POST /internal/growbot/journal` off the page's path (soul peek and join key left behind), kept a week for the brain log (`../docs/plans/GROWBOT_PLAN.md` §2 "Brain log"); 200 `{"ok":true}`. A watch-id registration (`op`) or anything else is 204, stored nowhere. |
| `/api/journal`, `episodes`, `gallery`, `ev`, `hit`, `feedback` | otherwise 204, stored nowhere. |
| `/api/box/cal?id=<code>` | The box's own route: `{cal}`, the robot's leg calibration as the PWA saved it (the api's `/internal/growbot/robots/<code>/cal`, cached 2 s), or `{cal: null}` when never saved, the api cannot say, or the robot is not the one this phone drives (its ticket's, or the one its persona wears), since `gb_walk_cal` is one key per phone. |

When the box fails the creature, it says why. `growbot-box.js` keeps the reason a speech call
failed (the sidecar's `error`, or how long the page waited before it gave up), and the page's
"my ears are down" and "brain error" lines read it (`gbBoxEars`, `gbBoxBrainWhy`), with the box
model's own words from an error frame in the stream. A clip the creature's checks drop names the
check ("…didn't catch that: the speech model heard no words"). A spoken turn waits 90 s instead
of upstream's 30: the box reads a creature's ~8k-token prompt at a few hundred tokens a second.

## The relay

`wss://jbrain.local:8444/d/<code>` reimplements upstream's relay (`relay_chip.py` and
`relay-transport.js` define the envelopes). A socket with a valid session is a phone; one
without must be the chip (above). Phone frames go to the chip, chip frames go to that code's
phones. The relay sends phones `{"t":"status","awake":0|1}` when they attach and when the chip
comes or goes, and `{"t":"alive","quiet_ms":N}` every 30 s while a heartbeating chip is attached
(`quiet_ms` is the time since its last message, heartbeats included and pongs not). It answers the chip's `{"t":"hb"}` with
`{"t":"hb_ack"}`, pings every socket every 20 s, and drops any socket silent for 45 s (a robot
that loses power never closes its socket). A second chip on a code replaces the first.

The api's `POST /internal/robots/act` `{code, frame}` puts one PWA move on a code's chip, past
any phone riding it, as upstream's tester does: an `act` of at most 12 whole-degree keyframes
(0–180°, 50–2000 ms each), the `wiggle` routine, or a `stop`, rebuilt from the checked fields
with a rid above any a phone counts to. `{sent: false}` when no chip is on the code.

`/d/<code>-agent` is upstream's side channel for an external agent: the creature page joins with
`hello` and agents with `attach`, both behind the session cookie, and frames are bridged both
ways. It never meets the robot's channel.

**Moves from JBrain.** The PWA's Body tab drives the robot through this side channel. The walk
and spin policies read the rider phone's motion sensors, so only the creature page can run
them: `growbot-box.js` joins `/d/<code>-agent` with `hello` while the page wears a robot and is
visible (the rider check keeps it to the rider), and leaves when hidden, since a hidden page
stops every move. `POST /internal/robots/move` `{code, move, secs, name?}` (`move` one of
`forward`, `back`, `spin_left`, `spin_right`, the escape spins `spin_escape_left` and
`spin_escape_right`, `stand_tall`, `get_up` (upstream's tested get-up from lying on its back), `look`, `wiggle`, `bow`, `sway`, `gesture`, `stop`; `secs` 0 or
1-15; `name`, for `gesture` only, a gesture name in upstream's `_gestName` shape) sends
`{"t":"box_move", rid, move, secs, name?}` to that page, which runs it through its own
`runGait` or `moveLegs` with this phone's walk calibration and answers `{"t":"box_ack", rid, ok,
state, why}` at once: what it started, or its own words for why not. The route answers `{ok,
state, why}`, 409 `no_creature` when no page listens and 504 `no_answer` after 3 s; a `box_ack`
that arrives while no move waits is bridged to the agents like any other frame. The page also
sends `{"t":"box_info", gestures}`, its body's gesture names (a soul's saved ones included),
whenever they change; `GET /internal/robots` passes them on as each robot's `gestures`, for the
Body tab's trick buttons, and they go when the page does. A trained walk's move may carry `drive`, an id the Body tab's
Drive gives it; `POST /internal/robots/steer` `{code, drive, heading, speed, pitch}` (degrees
left positive from where the walk began, -1..1, -1..1) sends `{"t":"box_steer", rid, drive,
heading, speed, pitch}` to that page, which steers only the walk that id started and answers
`box_ack` with `ok` whether that walk still runs (200 `{ok}`; 409 `no_creature`, 504
`no_answer`). Drive sends one twice a second, and each keeps the walk going 1.5 s past it (up to
two minutes, paid from the duty budget), so the walk ends soon after the steering does.

**Trained walks.** A walk move may also carry `policy`, the id of a walk in the box's policy
library (`app.growbot_policies`, added on the Body tab from a finished GrowBot training job).
The sidecar passes it in the `box_move` frame and serves the JSON at `GET /api/box/policy?id=`
(a page session, read from the api's `/internal/growbot/policies/{id}` and cached a minute).
The page's `gbTrainedWalk` then loads the runner (`/growbot_runner.js`) and drives it the way
GrowBot_Training trained it: legs glided to neutral from wherever they are held and a 1 s settle, the measured gravity rotated to +z,
heading integrated from the leveled gyro, and `cmd_yaw` the wrapped heading error over 180
each tick (forward and the `look` trick hold heading; the spins aim ±90°; back backs away when the walk takes
`cmd_forward`, else turns left until it faces behind). It spends the legs' duty budget as a
stock walk does, and keeps the stock walks' stops: a tip or a grab, a pause, a hidden page, a
dream, or the relay dropping. The library refuses a policy with an input the runner can't feed.

**Leg glides.** Legs move between stances no faster than 60 degrees a second, eased
(`growbot-box.js` `GLIDE_DEG_S`; owner's body test, 2026-11-19: from his 40/140 rest the
policy's 90/90 went out as one command and threw him back on every walk start). A walk's stance
glides from the pose its hold had (`_legStart`'s anchor; legs not known to be held still go
straight to neutral), a skill set's file swap glides from the stride it was in before its
settle, and a finished walk glides from its last stride into the idle hold (`GLIDE_PATCHES`:
`carryLegMotion` calls `gbGlideLegs`). The hold lets go on a tip only once the tilt lasts three
beats (600 ms), so a wobble right after a walk no longer drops him; a grab still lets go at once.

**Sim match** (the Body tab's trick; `gbSimMatch`; owner, 2026-11-19: tonight's walks fell
where the same leg commands, replayed in the training sim, never tip it). From the walk's stance
it plays a fixed series of leg moves (`SIM_MATCH`, version `sm1`) in the policy's action space at
25 Hz, mapped to the legs exactly as the walker maps them: slow sweeps and steps of both legs and
of one, small oscillations at 1 and 2.5 Hz, then a ladder of full-stroke lifts (0 to 0.9) over 3 s
down to 0.15 s that is meant to end in a tip, where the walk's own tip check ends it and holds
him. The flight recorder keeps each tick's action (`act`) and series time (`st`) beside the tilt,
between `simmatch_start` and `simmatch_end` rows; GrowBot_Training replays the same series to fit
its sim body to his. It starts from his own phone too (owner, 2026-11-20: "I can only run this from
my phone"), since the phone on his body is the only one in hand while he is up: the bar's
**Brain → Settings** row (`gbkSimMatch`), the full brain panel's Mind tab (`bpmSimMatch`, under
"he is standing now"), the wake screen's **sim match** under the body and camera tests, and "sim
match" said out loud, all on a robot's phone only. Each closes the panel (which paused him) or
wakes him, lifts a kept pause, and waits up to 20 s for the body and the motion sensors before the
move's own refusals apply (`gbSimMatchFromPhone`). It leaves a body test its legs: an ask during
one is refused in words, and a body test begun, a pause or sleep while it waits calls it off.

**Flight recorder.** Whenever the legs move, and around the diary rows that matter to them
(walks, skills, holds, rests, jolts, falls, recoveries), the page keeps what the body test
samples, 20 a second, with the legs' commanded pose (`lc`) and the face tracker's face across
and down the frame (`ftx`, `fty`, `fto` while it holds the legs), from 3 s before to 6 s after,
and posts it to the box as one body-test run per page load (summary `kind: "recorder"`, `moves`;
the PWA lists it as the flight recorder, never as a test under way). Not while a body test runs;
`?legrec=0` turns it off. Legs let go with nothing taking them (no hold, no move, no face
tracking 300 ms after a `holdStop` that was not a hand-off) write a `legs_slack` diary row
with the leg event before it (`after`), so every slump says why. Its diary rows keep only
numbers, flags and short codes (the page's redactor runs after its copy). The page leaving
closes the run with its newest 200 rows under `keepalive`, so a page back from the bfcache
opens a fresh one. The box keeps a robot's newest 10 recorder runs (`run` prefix `bt-rec-`)
apart from its newest 50 body tests, so a phone that reloads often never evicts a body test.
A walk asked mid-glide starts from the pose the glide last sent (`_gbGlideAt`), which is also
the recorder's `lc` while it glides.

**Nose walks backing.** A single nose-walk policy that takes a speed backs away on its own +1,
nose first (as a skill set's does, `growbot-drive.js` `inputs`), live steering included; the -1
it was sent before is outside its training and barely moved him in the sim.

**Skill sets.** A walk move may carry `skills` in place of `policy`: a library policy for each of
`look`, `forward` and `back` (the box reads which skills a file serves from the file itself,
`Contract.modes`). The page then loads each file once and `growbot-drive.js` picks the skill every
tick from one command in the front camera's frame: speed 0 stands and face-tracks with the look,
ahead walks tall camera first, and back backs away nose first, still facing ahead and never turning
round. A sharp turn is stop, spin, then walk, and a new file starts from 400 ms of neutral legs. The
Body tab's Drive offers the set once the library covers two skills. The design, and the waves still
to come (voice commands, walk for X), is
[`docs/plans/GROWBOT_POLICY_DRIVE_PLAN.md`](../docs/plans/GROWBOT_POLICY_DRIVE_PLAN.md).

**Emergency stop.** "Stop stop" (the word twice, so a passing one doesn't count) halts whatever the
legs are doing the moment its transcript lands: `apply.py` makes `heardText` call `gbEStop` first,
before any model turn, so a slow model never stands between it and the legs.

**Following a face.** A skill set's `look` move may carry `follow`: `walk` follows the nearest
face the front camera sees and keeps the distance it was at, `dry` does the same with the legs
left alone and shows the command as an arrow on the creature's screen, and `calibrate` (the person
stands 1 m away) and `flip` (which way the frames run) set that phone's camera. The Body tab's
Follow box sends all four. `growbot-follow.js` (copied in by `apply.py`, imported by
`growbot-box.js`) turns `growbot-eyes.js`'s face boxes into a bearing and a distance, keeps one
person through a crossing, and steers the skill set; it stands when it loses them (turning 15°
past where they were last seen when that was near the frame's edge) and ends after 8 s. While
any move runs the leg tracker stops detecting, so the eyes run their own detector then. Every
trained walk swaps the policy's legs: the sim names them from the nose, the robot's ports from
the other end. "Stop stop", Stop and any other move end it.

**The body test.** `follow: "test"` starts a guided trial on the creature's phone
(`growbot-bodytest.js`, imported by `growbot-box.js`'s `gbBodyTest`): it asks the person to place
the phone, power the body, say "stand up" and then "1 meter", runs eight checks on the skill set
(steered through `gbSteer`, a walk per check), shows the camera and live numbers, and posts its
log in order to `/api/box/bodytest` (`MAX_BODYTEST_BODY`, only for a robot the phone drives),
which the sidecar hands to the api's `/internal/growbot/bodytests` and answers only once kept.
While it runs `heardText` gives it every line after `gbEStop`, so no model turn moves the legs.
On a robot's phone the wake screen has its own **body test** button, for an owner with one
phone: it reads the skill set from `/api/box/skills` (only for a robot the phone drives).
Saying "body test" (alone, or after start, run, do or begin, as in "can you start the body
test" or "let's do a body test") starts it the same way (`gbBodyTest.heard`). A persona, or any
page on a robot's phone, always opens on the wake screen (`apply.py` `WAKE_GATE_PATCHES`):
upstream skips it for a diary of two lines or fewer, which a persona whose history was
forgotten also has.
Leaving the app puts him back behind that screen (`growbot-box.js` `wakeOnReturn`): once the
wake screen was tapped through, a hide pauses him and stops a body test, and coming back reloads
the page onto the wake screen. A pause the person chose survives the reload as before; a file
chooser's or share sheet's round trip (a hide within 3 s of the tap) is not a leave.
`docs/plans/GROWBOT_POLICY_DRIVE_PLAN.md` "Body test" has the checks.

**The camera test.** `camtest.html` (`growbot-camtest.js`), opened from the wake screen's
**camera test** button, checks whether the phone can see a face far and fast enough to follow:
the phone is propped up on its own, the page talks the person through stations (0.7 to 3 m,
sitting, out past each edge, fast, walking back, the light off) and runs four detectors on the
same frames: `now` (the creature's BlazeFace short-range, frame at 320 on its long side),
`full` (BlazeFace full-range on the whole frame), `zoom` (full-range on a crop about five
face-widths around the last face, searching the whole frame and overlapping tiles in turn
when it has none) and `body` (Pose Landmarker lite). Full-range and pose need tasks-vision
0.10.35, vendored beside the creature's 0.10.18 (which can't run full-range); `.task` is served
as octet-stream for the pose model. Every frame (box, score, face count, eye spacing and roll,
the zoom crop, nose and shoulders, brightness, detect ms) goes to the body test log as run
`bt-cam-…`, with per-station numbers and a verdict per detector in its summary (`kind:
"camera"`). On synthetic portrait frames (720x960, 60° wide) `now` lost the face past 0.7 m,
`full` held to 2 m and `zoom` held 98% out to 4 m. `zoom` is the creature's own tracker
(`growbot-face-zoom.js`), imported here, so the test measures what ships.

**The face finder.** On the robot's phone (run #223, 2026-11-16) `now` saw a face 0% of the
time at 1 m and locked onto something else past 2 m, `full` fell to 5% at 2.5 m, and `zoom`
held 100% at every distance to 3 m and with the light off, at about 27 ms a frame. Its weak
spot was quick side steps (81%, where `full` held 99%). So the creature's detector is now the
zoom tracker. `growbot-face-zoom.js` plans one model call a frame. With a face in hand, the
crop is about five face-widths, widened by how fast the face is moving. A crop that misses is
followed by a wider look, which takes the one face it sees wherever it went (of several, only
one near the last): the whole frame for a near face, and a crop three times as wide for a far
one, which the whole frame shrinks past seeing. Four misses in a row let it go, and it searches the whole frame and
the tiles in turn. `apply.py` points upstream's detector (`agent-face-track.mjs`) at
tasks-vision 0.10.35 and the full-range model, and has its worker (`face-detector-worker.js`)
run each frame through `find`. So the leg tracker, the eyes and the follower all get its boxes,
in whole-frame fractions with scores. The main-thread fallbacks (no worker, or one that missed its
deadline) run the same tracker through `growbot-eyes.js` (`gbEyes.zoomed`). The crop needs pixels, so the creature's camera asks for 960x720: a face 3 m away is
about 26 px across, where at 320x240 it was 9. Low power keeps 240x180, and the frame the brain
sees is still drawn at 320.

## Leg calibration (the Body tab's Legs pane)

Upstream keeps a robot's calibration (`gb_walk_cal`: the by-eye trims `L_OFF`/`R_OFF`, the
left/right `SWAP`, the leg signs `L_SIGN`/`R_SIGN`, the phone's `IMU_SIGN` and the walk
`gain`) in the localStorage of whichever phone set it in its tester. Here it belongs to the
body: the PWA's Body tab saves it on the robot's row (`app.growbot_robots.cal`, migration 0261,
`api/growbot_body.py`), and `growbot-box.js` copies it into `gb_walk_cal` on every page that
loads the shim, synchronously at load (a tester page reads it once) and every 5 s while
visible. The box holds only the keys set from the PWA, and those win one by one; every other
key (and everything, for a robot never calibrated there) stays the phone's own. So once a key
is set from the PWA, that is where it is changed: upstream's tester still edits the phone's
copy, and the next poll puts the box's value back. Upstream reads the calibration at each move (`calNow()`, and
relay-transport reads `SWAP` per frame), so a change lands on the next move with no reload. The
PWA's check moves (which leg, a trim, a sweep) go chip-direct through the relay, the box
applying a saved swap on the wire.

## Personas (wave G4b)

A persona's soul lives on the box (plan §2c; the api's `jbrain.growbot.personas`). A ticket
minted for a persona redeems to the persona and the phone that now holds it, and the session
becomes `<expiry>.<nonce>.<robot>.<persona>.<phone>.<hmac>` (G2's four-part form is still read,
and opens the creature with its soul on the phone, as before). The phone id is the api's
`growbot_phones` id: `/open` sends the one this browser's session already has, so a phone stays
the same phone across tickets, with a kind-of-phone label from its User-Agent (never the string).
A cross-site `/open` (the PWA reached by its public name) arrives without the Strict cookie, so it
spends nothing and only bounces: its page refreshes to the same link plus `hop=1`, which comes
back same-site with the cookie and counts its tries in the cross-site bucket. So a link from
another site that carries a live ticket opens with the phone's own session; only the owner
mints tickets, and each opens once.

| Route | Answer |
| --- | --- |
| `GET /api/box/persona` | The api's `/internal/growbot/soul/pull` for this session's persona and phone: `{version, soul, wearing, persona}`. |
| `GET /api/box/persona/state` | `/soul/state`, the poll: `{version, wearing, persona}`. |
| `POST /api/box/persona` | `{persona, base, soul}` to `/soul/push`: `{version}`. A `persona` that is not the session's is 409 `other` (a write from the persona the phone held before). The body is capped at 1.1 MB before it is read. |

All three answer 204 for a G2 session; 409 `moved` (another phone holds it), 409 `newer` (the
owner changed it), 404 `gone`, 413 and 400 are the api's; anything else is a 503 the page
retries. They run on their own two threads, and the relay's rider checks on two more, apart
from the doors and the brain.

`growbot-box.js` does the rest on `/v3/next.html`, before any page code: a synchronous pull
writes `pb2_soul` (the one key soul.js keeps the whole creature in), and the page moves to
`?id=<robot>&mode=legs` for the robot the persona wears, or drops `id` (and `gb_walk_id`) when it
wears none. Every write of `pb2_soul` is pushed 1.5 s after the last, against the version it came
from, and when the page is hidden; `gb_box_soul` keeps `{persona, version, dirty}`, so a write
the box never got is sent on the next load, before the pull, and only into the persona it came
from; a box that does not answer keeps it (the page runs on it) until the box takes it or says
it never will. While a persona has the key, the phone's own creature (a G2 session's) waits in
`gb_phone_soul` and comes back when a G2 session opens. A poll every 10 s notices an owner's edit (the page restarts on it once nobody has
touched it for 20 s; a write racing it is refused as `newer` and the owner's wins), a hand-over
(the page moves on or off the robot) and a move or deletion, which stop the page and say so.
The creature's own pairing box (a `prompt` behind Pair and Reconnect) answers that robots are
paired from JBrain.

A persona also wears its own face (`growbot_personas.face`, lantern by default): the pull and
the poll carry it, `growbot-box.js` hands it to `growbot-face.js` before the face loads, and a
`gb-box-state` event with a new one changes the face where the creature stands.
Every face's mouth moves while its voice is actually sounding, whatever the mood: the face asks
the players (the Kokoro line on Web Audio or `fishAud`, a song, the device synth) rather than
upstream's `speakingUntil`, which is the ear's queue-time estimate and both outlived and fell
short of real lines. The face also measures the line's loudness in 20 ms steps so the mouth
keeps time with the words: on Web Audio (the iPhone's Kokoro route) from the line's decoded
buffer at the context's clock, and on `fishAud` or the box voice's own element
(`window.__gbBoxAudio`) by fetching the `blob:` back and decoding it offline; it never routes
the element through Web Audio, which a suspended iOS context would mute. The ember face
(Dave's lens) shows that loudness as its light.

It speaks in its own voice the same way (`growbot_personas.voice`, migrations 0265, 0442 and 0443;
`""` is the box's default): `growbot-box.js` keeps it in `__gbBoxVoice` from the state read and
every poll, and both speech paths (the page's fish lane and the `speechSynthesis` stand-in) send
it, ahead of any voice the phone kept, so a new pick is the next line's voice. The voice may be
Kokoro's, a Qwen3 speaker (`qwen3-ryan`; a `qwen3-npu-…` saved while the NPU was offered speaks on the GPU), one of the owner's cloned
or designed voices (`qwen3-clone-<uuid>`), or `read-aloud` (migration 0443): the api answers the
phone's poll with read-aloud's voice (`brain_answer_voice`) and its effects (`voice_fx`: speed,
pitch, chorus, robot), read each time, so a change in Settings → Voice is the next line. The
sidecar puts read-aloud's pitch and effects on each line and scales the page's own speed by
read-aloud's; a cloned line gets them from the api, all but speed, which Qwen3 doesn't take. The page is unchanged: it still asks for one line at
a time while the model is writing and fetches the next while one plays, so only a reply's first
line waits on a render. A Qwen3 speaker goes to `tts-stt`'s `/tts` like Kokoro; an owner's voice
goes to the api (`POST /internal/growbot/tts/clone`), which holds the recording and speaks only
the voice that persona is set to, for the phone holding it. What it says is what that phone
sends, so the trust is the phone's signed session, which only the owner's ticket mints; past
`CLONE_LINES_PER_MIN` lines a minute (well above a reply's or a read-aloud book's pace) a line
is the default voice, so a copied session can't mass-produce the owner's voice. Anything the
api won't speak is the box's default voice, so the creature still talks. A Qwen3 model loads on
its first line (about 3 s, again on a swap between the speakers' model and Base, and after 10
idle minutes), so a turn's start (its brain asked) warms the persona's Qwen3 voice with a word
nobody hears, unless that model spoke in the last 4 minutes. Read-aloud and puppets share the
models, so one of them swapping it out inside that window still leaves the next line cold.

A reply's first line in a Qwen3 voice can play as the box renders it (`growbot-box.js`
`__gbStreamLine`, while the persona's box-kept `gb_vstream` pref is `"1"`; `PATCH
/api/debug/growbot/personas/{id}/prefs` turns it on or off with no phone). The page sends that
line with `stream: 1`; the sidecar relays tts-stt's chunked WAV (`/tts?stream=1`, or the api's
`/internal/growbot/tts/clone` with `stream` for an owner's voice) as it arrives, and the player
turns each frame into an `AudioBuffer` on the page's own `actx` and route (arm 1's element on an
iPhone), scheduled back to back: a 0.12 s first frame, 0.3 s after, and whatever has come when less
than 80 ms is left queued. One stand-in for the whole line is the page's Web Audio line
(`_fishWaLn`), carrying its start (`when`) and a level per 20 ms that grows as frames come
(`env`), so the mouth follows it and `fishStop` silences it. The render runs at most about 10 s
ahead of the phone reading it; the log row's time is to tts-stt's answer (`head_ms`). Only
that first line streams; every later one is fetched whole while the one before plays, as
before. Anything that fails before a sound (a 503, no frame in 4 s, a context not running) gives
the line back to the whole-clip path. Measured on the box (2026-12-31): a warm Qwen3 voice's
first frame in 0.03-0.06 s, against 0.8 s for the whole 3 s line. For the whole line (2026-12-31,
a 3 s line): Kokoro 0.5-0.8 s, Qwen3 warm 0.8 s and 1.2 s with the chat model writing, a cloned
voice 0.8 s and 1.2-1.6 s, either one cold 3.2-5.1 s.

Whether it explores when it's quiet is the persona's too (`growbot_personas.explore`, migration
0266, on by default): `growbot-box.js` keeps it in `__gbBoxExplore`, and the page's ordinary
quiet beat reads it each time (`apply.py` `QUIET_TEXT_PATCHES`), so only an explicit `false`
brings back upstream's old "quiet company" words. No URL switch or phone storage holds it.

On a body, exploring is more than the words (`apply.py` `EXPLORE_PATCHES`, after upstream's
EXPLORE and LONG WALK of 2026-11-13 to 11-16, rebuilt for the trained walks and the box's
slower model). Quiet time comes round every 90 s rather than four minutes, thinning by
half-life only while he leaves it unused (a quiet turn that moves him or starts a goal resets
it, within 30 minutes of his person). A goal sticks until he finds it, finishes it, swaps it or
is stopped, never upstream's 24-beat give-up; alone, its turns wait (time since his person) / 60
after the last, except while he walks. His own walk keeps looking: with no goal or activity
turn to do it, a look turn goes out 3 s after each answer lands; sending the same walk again
carries it on without a new stance (`gbOwnWalk`), and a walk with no look for 30 s stops
itself. The Dave simulator's house (`sim/README.md`) is where this is tried.

### Settings (migration 0263)

The phone is only a display (owner, 2026-11-12). What upstream keeps outside the soul, each in a
localStorage key of its own, is the persona's too when it is the creature's: its coat color,
its games guide, volume and speech speed, which camera it looks through (`gb_eye`), how it
talks (`gb_talk`: kid, or grown-up), low power,
visual memory on or off, *keep tracking me* per robot, whether it keeps a brain log and its
diary id, and every remembered `?flag` (`getup`, `ftdial`, `fishwa`, `asfix`,
`judge0`, `bodysnd`, `listen`, `stt`, `rest`, `legslew`), and since the 2026-12-21 re-pin
upstream's newer switches (barge-in, body voice, dream pictures, eye pick, his pixel face's
style in `gb_face_style`, which upstream calls `gb_face` but `growbot-face.js` reads as the face's
name, music, non-stop talk, his own moves, solo, voice control, the walk steer, and others). The
list is `KEYS` (a test holds it to 64) and `PREFIXES` in `growbot-box.js`; the box keeps
them in `growbot_personas.prefs` and bounds only their shape (128 keys, prefixes counted per key,
16 KB each, 64 KB in all). What stays on the phone is about the phone, or a secret: its tilt
calibration (`gb_up_vec`), its USB mic choice (`gb_mic_raw`), crash and reload-loop marks, the consent it gave, upstream's tokens and keys (a fish.audio key in
`pb2_voicetest` among them), robots' Wi-Fi passwords (`gb_travel_cards_v1`), the open tab, the
sync's own bookkeeping, and the diary's rolling window (its rows are on the box already). A
duplicate copies the settings but not the diary id, so the two keep separate diaries.

| Route | Answer |
| --- | --- |
| `GET /api/box/prefs` | `/internal/growbot/prefs/pull`: `{version, prefs, adopt, persona}`, `prefs` null until a phone first sent its own or the owner set one; `adopt` true while only the owner has. |
| `POST /api/box/prefs` | `{persona, set, drop}` to `/prefs/push`: `{version}`. Capped at 320 KB before it is read; 409 `other` as the soul's. |

At load, after the soul, a synchronous pull replaces this phone's copy of those keys with the
box's (the phone's own wait in `gb_phone_prefs` for a G2 session, as the soul's do). A persona
with none yet takes the first phone's own, never another persona's (an owner edit made before
any phone sent its own is marked, and the pull's `adopt` tells the first phone to lay its own
under the owner's rather than drop them; the box holds to that even for a phone that pulled before the owner's edit landed, keeping only its keys the owner had not set, and that phone pulls again when its write shows the version moved). A change (a `setItem`, a
`removeItem`, or upstream's `localStorage.key = v`, which a 2 s check catches) goes back 1.5 s
later, and when the page hides, as a patch of only the keys that changed, so the owner's edit
of another key stands. `gb_box_prefs` keeps `{persona, dirty, base, version}`: a change the box
never got is sent on the next load, before the pull. The poll's `prefs` version tells a running
page the owner changed them (`PATCH /api/growbot/personas/{id}/prefs {set, drop}`, also on the
debug API): the page writes them where it stands and fires `gb-box-prefs` `{changed}`, which the
camera listens for.

### Dreaming after the visit

A creature dreams in its page (`dream()` in `next.html`), so a page closed with conversation
still undreamed left the dream to the next open, which then waited on it (owner, 2026-11-14:
*"a task … that tries to run 1hr after creature session close"*). Now, as the page goes away
(hidden or closed) with something said since the last dream, it builds the very call `dream()`
would make and hands it to the box; the box makes it an hour later through the creature's own
lane, as its persona, and keeps the answer in memory. A visit opening first calls it off, so a
quick return is the same visit. The next open collects the answer and lands it through
`dream()`'s own landing with no model call, at once, behind the sleep screen if it is still up.
An answer lands only on the soul it was dreamed from (the visit and the identity stamp
unchanged, `gbDreamPrint`). The dream a new visit owes on open is now the fallback, for a gap
of more than 65 minutes: a box that restarted, a page killed before it could hand its dream
over, or a failed call. A creature on a local brain lane, which the box cannot reach, or with
its soul on the phone hands nothing over and still dreams on open after 10 minutes
(`gbOpenGap`, `DREAM_LATER_PATCHES`). A hand-over gives back the leave to sleep and any dream
the visit owed, so a quick return still has them.

A pause is a nap, not a dream: the screen says *napping* and nothing runs. The moon button and
My thoughts' **dream now** used to refuse a paused creature as *"…already drifting"* (owner,
2026-12-22, with no dream under way); now the press wakes him the way ▶ does and dreams (unless he is out of energy or dreamed in the last 30 s, when the nap stays and he says why), and
*"…already drifting"* is said only while a dream really is under way.

After goodnight the ear is off until the dream starts (owner, 2026-12-22: room noise woke him
about 30 s after he said goodnight, and he never dreamed). While the leave to sleep stands
(3 minutes), what the open mic hears is dropped (`heard_drop` `why: "asleep"`) instead of
becoming a turn, a sound he hears is not one he answers, and an open clip or a transcript on its
way no longer holds the dream back; the first 30 s of the dream are covered too, for a clip
already at the transcriber. Typing, the talk button, a tap and ▶ still reach him, and the stop
word still stops his body (`SLEEP_EAR_PATCHES`).

A dream is told to the end (owner, 2026-12-25: his first painted dream stopped a third of a
second into its second line). Upstream's talk-over check judged a dream line as a reply, and
room sound just over its floor silenced him; while a staged dream is told no sound stops it now.
Upstream waits at most 7 s for the picture before line 0, which
fits growbot.dev's warm painter; the box loads its painter from cold as the dream starts, so on
the box line 0 waits until the paint settles, capped by the stage's own 30 s timeout
(`DREAM_PATIENCE_PATCHES`).

A dream is also started and ended by a press (owner, 2026-12-25: "a button to start and end the
dream", with "his senses and responses paused" in between). It lands behind a **watch my dream**
button while the picture paints; from the press the button reads **wake me up**, and after the
last line he holds the last picture until it is pressed, then says his wake line. A press mid-dream
ends it there. From landing to that press the ear is shut, no thought or reflex runs, a tap on his
face is not a touch, and what is typed waits and is answered once he wakes. Pause and the talk
button still end it, and a timer coming due ends it so the timer is told on time. Until he starts
telling it the button reads **dreaming…** and a second tap does nothing. Ten minutes with no press gives his senses back: an unstarted dream is let go
unsaid (My thoughts keeps it), a finished one wakes him (`DREAM_SHOW_PATCHES`).

Asleep or paused, the ear is shut, not just deaf to what it hears (owner, 2026-12-24: "while
it's sleeping ... it's not listening ... that goes for when it's paused"). While he dreams, holds
the leave to sleep, is paused or sits behind the wake screen (`gbEarShut`), the open mic opens no
clip, one already open is dropped rather than sent, and `transcribe()` refuses every lane that
reaches it anyway (`stt_skip` `why: "asleep"|"paused"`), so no audio goes to the transcriber
and nothing he hears wakes him; words already on their way are dropped where they land, after
the stop word has had them. While his body is still moving inside the leave to sleep (a walk, a
follow) the ear stays open so a spoken stop still stops it. The talk button is a deliberate press and still reaches him;
waking or ▶ opens the ear again by itself. The face shows it too: asleep (`gbAsleep`: dreaming, or
let go to sleep), a dark wash eases over the whole face and his z's are drawn bright on top, and
it eases back out as he wakes (`EAR_SHUT_PATCHES`, `growbot-face.js`).

| Route | Answer |
| --- | --- |
| `POST /api/box/dream` `{op: "later", persona, print, body}` | `{ok}`. The dream call to make in an hour, replacing one already waiting; capped at 256 KB, 400 for a body that is not a chat request, 409 `other` as the soul's, 503 past 64 waiting personas. |
| `POST /api/box/dream` `{op: "open", persona}` | `{ok}`, or `{ok, raw, print}` once for a dream the box finished. A waiting dream is called off; one under way is waited for (up to 120 s). |

Both are 204 for a G2 session, whose creature keeps its soul on the phone and dreams there. Each first asks the api whether this phone still holds the persona (`/internal/growbot/soul/state`), and passes on its 409 `moved` or 404 `gone`, since a session outlives a hand-over; a dream planted by another phone is dropped, never handed over.

### Dream pictures

Upstream's dream stage paints each told dream (a 2×2 grid of its beats, or one picture) by
asking growbot.dev, which paints with FLUX.2 [klein] 4B on the user's credits. On the box the
api paints it with the same model through the render core, never a cloud service
(`docs/archive/GROWBOT_UPSTREAM_CATCHUP_PLAN.md` U2). The stage loads when the box says it paints
(`da`, on `/api/config` and the persona state; 0 for a G2 session), and a creature's "Dream
pictures" row turns it off. The painter starts loading as the dream call goes out, and a "not
now" from the box (503 `busy`, `no_room`, `off`, or `cold`: the painter was still loading, and
it keeps loading for the next dream) leaves the dream a storybook without counting
against upstream's breaker (`DREAM_ART_PATCHES`). The newest picture is kept with the persona,
for My thoughts on any phone. A dream the box dreams after a visit is painted by the box as soon
as its words are in (one paint at a time, apart from the phones', up to 90 s for a cold load).
The next open hands back `{raw, print, pic, shape}`, waiting up to 15 s for a paint still
running before it lands the words alone, and the landing keeps the picture and shows it as he
tells the dream: the stage runs as for a live dream, and its one paint request is answered with
the box's painting (`gbBoxArtFetch`) when it is the shape the box painted, so nothing is painted
twice. Such a dream mostly lands on a fresh open, behind the wake screen, where a dream is not
told; it is kept and told with its picture once the greeting is out (`gbBoxPendStage`, for ten
minutes and while it is still his last dream). A picture paints beside Gufo when the box has
17.5 GB above its floor (klein 4B's new-picture figure; edits keep 22): with one figure of 22
for both, every dream picture was refused "no room" (2026-12-24).

| Route | Answer |
| --- | --- |
| `POST /api/dream-art` | The stage's request, reduced to its words (beats, picture, narration, scene, aspect), clipped, to `/internal/growbot/dream-art` with the persona and phone: `{dataUrl, model, usage: {cost: 0}}`. 16 KB cap; one paint at a time, within 28 s of arrival. Refusals are `{error}`: 503 `busy`, `no_room`, `off` (also a G2 session) or `cold`, 504 `slow`, 409 `moved`, 404 `gone`, 500 `broken`. |
| `POST /api/dream-art` `{op: "warm"}` | 202 `{warm: true}` once the box starts loading the painter, else 503 `{warm: false}`. |
| `GET /api/box/dreampic` | `{ld, png}` (nulls for none): the newest dream's picture, also on the soul pull as `picture`. |
| `POST /api/box/dreampic` `{persona, ld, png}` | `{kept}`, false for an older dream than the kept one. 72 KB cap, 400 for a picture over 64K characters, 409 `other` as the soul's. |

Both picture routes are 204 for a G2 session.

### Fast turns

The box's model is a hybrid: llama.cpp reuses a cached prompt only from a context checkpoint,
and it leaves one at each message boundary. Upstream built the creature's system message with
its state, clock, diary, move status and self-stats about 2k tokens in, so every turn diverged
before any checkpoint and re-read all ~8k tokens (~20 s on the box). `apply.py`'s
`SPEED_PATCHES` keep the system message to what stays put (constitution, identity, output
schema, the movement guide's fixed contracts) and move the moving parts (wants, state, clock,
diary, latest move, seek and stance status, gait list, self-stats) to the head of the turn's
own message (`gbBoxLive` in `growbot-box.js`), so a turn resumes at the system's end and reads
only its history and its moment. The creature's slot (`slot_roles`, GrowBot) never spills to
another slot, where that checkpoint does not exist, and is freed only after every background
slot. The cost: a second phone (or persona) open at once waits behind the first and replaces
its cached prompt, so two creatures talking together are each slow.

While the person is still talking, the page sends that turn minus their words, a one-token
warm-up the sidecar passes on as `X-Growbot-Warm`, so the engine has read the history and the
camera frames by the time the transcript lands; the turn then carries the words as its own last
message and only those are left to read (`WARM_PATCHES`, `docs/plans/GROWBOT_PLAN.md` §2).

Speech is the same lesson as the panels': whisper encoded a fixed 30 s window, so a 3 s clip
cost 10-30 s on the box and outran upstream's 8 s / 12 s transcriber leashes every time (the
mic never produced text). Parakeet, which replaced it, costs in proportion to the clip, and
`STT_PATCHES` drop the cloud leashes and the hand-off to a backstop lane, which only re-sent
the same clip to the same engine.

### What it is doing (the status strip)

So the owner can see from the screen alone what the creature is doing, and above all when it
takes a picture (owner, 2026-11-12), `growbot-status.js` keeps a strip of chips at the top-left
of `/v3/next.html`: photo, looking (a model call carrying a picture), thinking, hearing (an
utterance being recorded), transcribing, voicing (Kokoro), speaking, moving (relay leg frames),
and, with nothing under way, listening or idle. Each tool call the creature makes gets its own
chip too (memory search, time, math, timer, notes search, note, web search, where you are), named the moment the streamed reply shows the call and held
until what it found is handed to the follow-up thought (`gbStatus.tool`, called from the page). Each chip runs a clock; a finished one shrinks to
its icon and final time and lingers 5 s. Whatever is under way always sits at the left edge,
newest first, with finished chips after it, most recent first; on the wake gate the strip drops
below the GrowBot logo bar instead of covering it. Each pending timer the creature set is a pill of its own at the
top right (`#gbTimers`), with what it is for, a live countdown and the clock time it is due, read
each frame from the page's own timers, so it goes the moment the timer is told, moved or
canceled; the strip stops short of them. A photo also flashes the
screen's edge. It watches from outside rather than patching each call site: it wraps `fetch`
(the box's `/api/llm`, `/api/llm-stream` and `/api/fish-tts`, timed until the body is read, so a
streamed reply counts as thinking until its last token) and the relay socket's `send` (a frame
repeating the last one, as a held pose does every 200 ms, is not movement), and polls upstream's
`vadOn`, `recording`, `listenMode` and `speakingUntil`. The photo is the moment a model call
carries a picture: the camera itself encodes a frame into its ring every 2.5 s whether or not
anything looks, so an encode would flash constantly. It loads right after the face and before any page script
so every call goes through it; `?status=off` leaves the page untouched.

### The eyes follow a face

The pupils follow the person in front of the phone, with no model call (owner, 2026-11-12).
`growbot-eyes.js` turns a face box into a point on the screen and hands it to the face
(`gbFace.see`), which eases the pupils and the whole eye toward it. When the box is more than
1.3 s old, the eyes settle back. A touch's glance outranks it, and so do thinking, looking,
resting and sleep. The box comes from the face finder that the leg tracker runs (the zoom
tracker, "The face finder" above). While the tracker is on, it passes every box it keeps (`apply.py` hooks both of its
result paths). While it is off (no robot paired, a person said stop, or the camera or detector
failed it), `growbot-eyes.js` runs its own copy of the detector in a worker on the creature's
open front camera. The two never run at once, because a second GPU worker could make the
tracker miss its 350 ms frame deadline, and that drops leg tracking to the main thread for
good. So when the tracker isn't following, it now looks 4 times a second, not once, while a
face was seen in the last 5 s. While the body moves, the tracker sends no frames, so the eyes
hold their last look for 1.3 s and then settle. The eyes' own copy runs 8 times a second (4 in
low power, or twice a second after 5 s with no face), and it closes after 30 s without a
camera. It uses the main-thread detector only where no worker can run at all. A failed worker
retries after 30 s and then 120 s, then gives up, logging an `eyes_detector` journal row each
time. Frames stay in the browser, and nothing runs while the camera is off or facing the back.

### What was said stays on screen

Talking over the creature used to lose what it was saying: a new reply overwrote the one
caption (owner, 2026-11-13). `growbot-talklog.js` keeps both sides of the conversation and
shows them two ways. A fading trail above the caption holds the last three lines from the
past 4 minutes, older ones dimmer, the person's on the right and always whole (Dave's clamp
to two lines). Tapping a line opens it in
place. A log drawer, opened from the LOG cell in the bottom row or a swipe up on the trail, holds the
whole week with a search box. In both, the part of a reply the person never heard is dimmed
behind a *✂ you cut in* marker, with *hear the rest* to have it spoken.

What was heard comes from upstream's own sentence queue (`TALKLOG_PATCHES` in `apply.py`).
Each streamed sentence is queued with the caption offset it ends at. `_chainNext` starting it
marks it playing, and the next `_chainNext` marks it finished. Every path that drops the
queue reports first, and what was playing or still queued is marked cut: `silence()` (barge-in,
a new reply over an old one, pause), `_ctxHush`, and `speakNow` when a whole line takes the
voice over a stream. A settled caption that turned a dash into a comma stays the same line. A sentence cut mid-play counts as unheard. So does caption text the page
held back while the person talked (`_yieldNow`). A muted creature is caption-only by choice,
so nothing is dimmed. The person's lines come from the one input funnel (`sendTxtFrom`), typed
or spoken. Body sounds are left out. The lines stay on the phone, in localStorage per persona
(`gb_talk_log:<persona>`, 300 lines, a week), and are never sent anywhere. The drawer's
*clear* removes them. A tab keeps writing to the persona it loaded, even after another tab
moves the phone to a new one. Taps on the trail and the drawer are never a pet or a
push-to-talk hold. `?talklog=off` leaves the page as upstream drew it.

### The bottom bar and the wake gate

`CHROME_PATCHES` fit upstream's chrome to a box-run creature (owner, 2026-11-12). The bottom bar
(brain, pause, mute and the type box) never fades: upstream hid it 9 s after the last touch.
When the keyboard opens, Android Chrome shrinks the page to the space above it
(`interactive-widget=resizes-content`) instead of panning it up, so the face redraws smaller and
the status strip stays on screen; iOS ignores that key and still pans.
The wake gate drops upstream's store card under the wake button ("adopted, i'm yours", the
members area and a soul download, or *adopt me · $20*): the box answers `/api/device` with a
pass, there is no store, and the soul lives on the box.

### The brain panel and text size

The creature's Settings tab is scrubbed of what a box-run creature has no use for (owner,
2026-11-11): the brain dial (the box picks the model), credits, *move me*, *your own key*, the
soul backup row (the box holds the soul; personas and their checkpoints are the backup), the
cloud logs link, the old full panel and *Advanced*'s placeholders. `SCRUB_PATCHES` hide them
behind `window.__gbBox`, which `growbot-box.js` sets, so the page without the shim keeps
upstream's panel. What stays: the body, *follow my face*, the eye, the voice, low power and travel mode. The money-code badge, a
saved credits tab and the full panel's key and credits tabs are closed off the same way, and
*My thoughts* loses its cloud logs link. Upstream's two "this browser may forget him" lines (the
*save a backup* nudge, first after 5 turns inside an app's WebView and every 20 after, and the one-time storage
line) are off on the box too, since the phone's storage is never the soul's only copy there.

The rest went the same way (owner, 2026-11-12: *"remove all the stuff that doesn't apply to our
implementation"*): *My thoughts* loses its soul download (the box keeps the soul; JBrain exports
it), and its *Visual memories* no longer say "on this device"; the full panel's MIND tab loses
the soul download, *move him to a new phone*, the cloud watch link and the cloud notes card
(whose delete erased nothing here). What those rooms left on a phone (`gb_brain`,
`gb_free_pick`, `gb_effort`, `pb_byok`, `pb_llm_*`, `pb_energy_out`, `pb2_erase`,
`gb_nx_watch`) is dropped by `growbot-box.js` before the page reads it, so no model pick, key or
custom endpoint steers a box creature. The cloud notes card was also the brain log's only
switch, so an old opt-out (`gb_next_log` / `pb2_journal` "0") is lifted too: the brain log goes
to the box and is always kept.

Upstream sets the spoken line at 11px and the brain panel at 11-12.5px; `growbot-box.js` raises
them to phone sizes. A phone in desktop-site mode (Safari's *Request Desktop Website*, Chrome's
*Desktop site*) ignores the viewport tag and lays the page out ~980px wide; the shim detects that
(a touch screen whose window is over 1.25x its screen) and zooms the controls back, leaving the
face's canvas, which sizes itself to the window.

### Travel mode

A phone talking to the creature with no body under it, mounted in a car window, overheated
(owner, 2026-11-16). Upstream's *Low power mode* only shrinks the camera and caps the face at
15 fps; what heats the phone is the open camera (frames decoded, sampled four times a second, and
BlazeFace run on them by `growbot-eyes.js` or the leg tracker) and a face redrawn at the screen's
refresh rate on a canvas up to 2.5x the CSS size. *Travel mode* (Settings, under low power;
`TRAVEL_PATCHES`) closes the eye and keeps it shut: `ensureCam` is the one door every opener
comes through (the button, a kept wish, a heal, a lens retry, the body test), and a tap on the
eye button says why instead. The eye's kept wish survives, so turning travel off reopens it. The
face draws at 12 fps on a 1x canvas, and the motion reflexes (shake, fall, upright) are muted,
along with the shake wake's think, since a car's bumps and a window mount read as both; a
body test asked for under travel says why its camera stays shut. Turning travel on also bumps
the camera's generation, so an acquire still in flight is discarded when it lands. The ear, the voice and the brain are
untouched. It is per phone (`gb_travel_mode`), deliberately not in the persona's synced prefs, so
the robot's own phone never inherits it.

*Mirror face tracking* (Settings, under travel mode; `FACE_MIRROR_PATCHES`; owner, 2026-11-19:
*"a camera direction mirror toggle ... if it is backwards we can just flip it real fast and
verify"*) flips left and right in the boxes the leg tracker takes and in those the follower and
the body test read (`followBoxes`, on top of the follow camera's own calibrated `flipX`), so the
head, the lean and any turn toward a face flip together, while the screen's eyes keep the
camera's own boxes. Recorder samples carry `fm: 1` while it is on. Off by
default, per phone (`gb_face_mirror`), kept across a reload; each switch logs `face_mirror`.

It switches by voice too (owner, 2026-11-16: *"hey Dave go to travel mode"*): a `travel` verb
(`on` / `off`) beside `eye`, heeded only on a turn that answers something the person said, so
the creature never turns it on or off by itself.

### His map of the house

Dave keeps a rough sketch map of the house (owner, 2026-11-17: rooms "defaulting to square",
doorways, "extrapolating it out", and tools "not only to log it but also query it", and to
change it when he changes his mind). It is `growbot-map.js`, loaded by the creature page and
wired in by `apply.py`'s `MAP_PATCHES`. It is a sketch, not a survey. The phone knows which way
it faces (the gyro) but not where it is, so his position is dead reckoning from his own walks
(the trained forward at about 0.04 m/s, as the sim measured), and it drifts.

- **What it holds.** `soul.map`: rooms as rectangles in meters (a new one is a 4 m square, or
  pushed against the room it would overlap), doorways on their walls joining two rooms, things
  as points with the room they are in, and `here` (where he thinks he is, his heading and room).
  It lives in the soul, so the box keeps it with his memory. A merge keeps the newer map, a soul
  file carries it, and *Forget history* and a template both drop it, since it is learned.
- **Adding and correcting** (`map` reply field, up to four ops a turn): `room` (he is in it now),
  `saw` (a thing he sees: `x` where it sits across his picture, 0 left to 1 right, turned into a
  bearing with the camera's 60 degrees across, and `m` his distance guess, or `dir`, or `h` and
  `size` from how much of the picture it fills), `door` and `wall` (a doorway or wall seen at a
  distance moves that wall there, and a doorway into a room he has not been in sketches that room
  beyond it), `at` (he is beside a thing he knows, which puts him back where the map has it and
  is what bounds the drift), `fix` (a thing is in another room, or somewhere else), `forget` and
  `rename`. Seeing a thing again near where it was refines it; more than 1.5 m away moves it.
- **Asking it** (`where`, a tool like `recall`): a thing, a room, `me` or `map`. The answer comes
  back next thought: where it is from him, in meters and degrees, and the way there through the
  doorways ("turn 67 degrees right (walk:{turn:-67}) and walk about 0.8 m to the doorway into the
  living room"). His own beats may ask once every 20 s; a follow-up never asks again.
- **Every turn** carries a few lines: his room, the doorways and the nearest things from him,
  the other rooms, what he just changed, and, when his goal names something on the map, the way
  to it.
- **Turning by an angle** (`walk:{turn:degrees}`, `walk:{toward:x}` for a spot in his picture, or
  `walk:{toward:"piano"}`): the page sends the spin and stops it by the gyro once he has turned
  that far, so he no longer guesses spin seconds for an angle.

### Every look, until he dreams

`growbot-looks.js` (`apply.py` `LOOKS_PATCHES`; owner, 2026-11-19: "keep it in context for all of
his looks until he dreamed") keeps a small copy (160 px on its long side) of each picture a thought
sends, tagged with the time and where his map had him standing and facing, and replays it inside
the turn it was taken in. The history ahead of a new turn therefore reads the same as before, so
the box resumes from it and a thought reads only its own newest look, not the pile. Looks taken
since the last turn he kept ride one message at the end of the history; looks whose turn the
history window has dropped ride one message ahead of the talk that only grows at its end. A look
that shows what the last one did (same spot, same heading, near-identical picture) is not kept.

A look rides in the turn whose thought sent it, never in a turn the box has already read. A tick
(no person in the thought) keeps its look only after 30 s or a move, so watch ticks while he is
carried or walking don't fill the pile in minutes. A dream clears them. Past 60 looks the older
half goes in one step (one cache break, not one a turn). The pile is kept in the phone's
IndexedDB too, so a reload keeps the day. Like the faces, the pictures leave the phone with the
creature: a page whose creature has gone (moved, deleted, a G2 session) deletes the store, a page
not running a box persona keeps its looks in memory only, and another persona's looks are deleted
on sight.

At the creature's picture floor (`CREATURE_IMAGE_MIN_TOKENS`, 256) a small look still costs ~270
tokens, the same as a full frame, so the box charges each picture at its real size against that
floor (`openai_slot_fit.image_tokens`) rather than a flat 4096. The cap of 60 keeps a cold read of
the whole pile (after a halving or an engine restart) inside the turn's 90 s fuse until that read
is measured on the box; a bigger pile needs that number first. Fine detail still needs a fresh
full-size look.

His whole conversation, talk and looks, is kept on the box disk too (owner, 2026-11-19: "disk
cache that KV, and just hard load it from the hard drive next time it looks"). After 10 quiet
minutes the lane saves his slot; his next thought after more than 5 quiet minutes loads that
save back if his slot is empty (an engine restart the api saw, an eviction), so he resumes without
a cold read of the pile. Only when no save fits does the prefix alone come back. It is a
conversation file under Ops' *Keep chats on disk* toggle (`docs/reference/PROMPT_CACHE.md`).
Brain access does not stop the save (owner, 2026-11-19, "Save it anyway"): a lookup's hits,
from any domain, can then be in the file.

### His view all around, and choosing where to go

`growbot-pano.js` (`apply.py` `PANO_PATCHES`; owner, 2026-11-17: "project his view onto a
cylinder") keeps the pictures he takes from one spot and paints them, at the headings they faced,
into one 360-degree strip. It rides his next thought beside his camera's picture once he has seen
most of a half turn from there: ahead in the middle, behind at both ends, marks every 45 degrees,
gray where he has not looked, and eight numbered ways. Walking on starts a new strip.

Exploring follows "code moves, Dave picks" (the owner's choice from the research of 2026-11-17):
`explore:{survey:true}` turns him all the way round in two half turns so the strip fills;
`explore:{go:N}` faces way N and walks him about a meter along it; `explore:{stop:true}` ends
it. The survey and the trip move him between his thoughts, not one step per thought, and a move
of his own ends them. A walk that gets him nowhere ends the trip as blocked. While he explores,
each turn's explore line says which step he is on, the room he is in and whether he has left it,
the doorways found from it, and the next thing in the room to go up to (to about 30 cm, to name
it). While the explore goal stands, a wait for his person becomes a minute's rest instead, and
his person's stop ends a trip or survey. A room called just "room", "room a" or a bare letter
goes back to him for a real name.

`explore:{walls:true}` follows the room's walls round, keeping them on one side, which is how he
finds its doorways (owner, 2026-11-17: "go around the perimeter of walls"). Each step probes 15
degrees toward the wall from where the last walk set out (a walk drifts up to 20 degrees either
way, and probing on from its end added that up) and walks 12 s. Clear walk after clear walk
means the wall has fallen away, as at a doorway he would otherwise walk straight past, so the
probe grows to 30 and then 45 degrees until something stops him; a step that is blocked, or whose
drift has swung him 25 degrees in toward the wall (pushing along it turns him into it), turns
him 90 degrees away from it. Each round takes the other side (`"left"`/`"right"` picks one),
since one side alone circled the flat's couch for good. It ends when his map says he is in
another room, after twenty minutes, or when something blocks him 16 times (once his map has him
in another room, two more walks carry him clear of the doorway). A second wall within two walks
that would turn him back the way he came means he took the corner on the wrong hand, so he
changes hands and turns the other way from the first wall. While it runs his own walks are
ignored, so a thought cannot cut it short; his person's stop, his pause and a fall still end it.
A round or way that ends by itself wakes him for one turn if he was waiting, since its end is
his news. Turns are asked long enough for the gyro, not the clock, to end them: at the 25
degrees a second first assumed, only 131 of 684 turns on 2026-11-18 reached their angle.

Blocked is read from his camera, since the map's dead reckoning is by time and cannot feel a
wall: while he walks forward a 16x20 gray thumbnail is compared every second, and three
seconds in a row that barely change (mean difference under 2.5) stop the walk. In the sim's
walks that never fired in the open and caught about a third of the walls he met; the rest the
swing rule catches.

### His depth sense

`growbot-vision.js` (`apply.py` `VISION_PATCHES`; owner, 2026-11-18, plan
`docs/plans/GROWBOT_VISION_PLAN.md`) is a layer between his camera and his thoughts. A source
hands it a depth map and a label map of one camera frame (labels from a small fixed vocabulary:
wall, door, sofa, person and so on), with the camera's pitch and height. It places each pixel in
the room and keeps what is under half a meter, which is what his legs would walk into, and
reduces the frame to nine directions across his view. Each direction gets how far the nearest
thing is, or how far the picture can tell it is clear, plus the open ways among them and the
labeled things in view with bearing and distance. His camera sits about 10 cm up and looks 31
degrees up in his tall stance (47 on neutral legs), so the floor shows only from about 0.9 m out,
and depth per direction is what works.

While a source feeds it, five things change. Each turn on legs carries a one-line summary. A
forward walk that keeps something under 0.7 m ahead for six seconds with no closer reading is
pushing, and stops as the grey-thumbnail check does. A way or a round of the walls does not
start a walk into something seen within 0.3 m ahead. The strip's text says how far each way is
clear. `map:{saw}` with no distance takes the depth sense's. With no source, which is the phone
today, it says and does nothing. The Dave simulator's `--vision truth|noisy` is the first
source (below); the phone's own models are the plan's next wave.

He rests a little more upright for it (`apply.py` `REST_STAND_PATCHES`; owner, 2026-11-18). The
glide every move ends with, the hold after it and an asked stand go to 40/140 (0.87 rad) instead
of STAND_TALL's 50/130 (0.7 rad), which in the sim lowers his camera from 31 to 28 degrees up
and shows the floor from about 0.6 m instead of 0.9. STAND_TALL, the fall get-up's push-up, is
unchanged. The persona's Manage tab (Standing pose: Tall), `?reststand=tall` or the synced pref
`gb_rest_stand=tall` puts the rest back on it. A trained walk still ends holding its own neutral
90/90.

Wedged is read from the gyro: a spin of 2.5 s or more that turned him under 8 degrees means
something presses on his side (mf8 spun 127 times between the lamp and the wall, each spin
"done"). Following the walls then backs him out 6 s before trying the turn again, and his
explore line tells him to walk back out rather than spin.

The PWA draws it on the persona's **Map** tab (`GrowbotHouseMap.tsx`): rooms, doorways, things,
and an arrow for where he thinks he is. It is read-only there; he changes it when told.

### His grid

`growbot-grid.js` (`gbGrid`; `apply.py` loads it after the depth sense; plan
`docs/plans/GROWBOT_EXPLORE_PLAN.md` wave E2) is the map exploring runs on. The depth sense
hands it a finer scan of each frame as well as the nine directions: 24 columns, each with the
nearest thing's distance, or when nothing is hit how far floor was seen (`open`), or `blind`
when a fifth of the column is too close to read. Each scan marks 5 cm cells free along its rays
and the cell it ends on as hit, adding up evidence so one stray frame can't open a wall. Things
the depth sense labels are kept on it too, the same thing seen again within 0.75 m joined into
one. It only listens while the pose is fed (the sim's `--pose truth`); on the phone's reckoned
pose it does nothing yet, since a grid built on a drifting pose smears (wave E4).

`gbGrid.explore(true)` looks round once, then goes to the nearest edge of what he has seen that
he can reach: a shortest path over seen floor, costed to keep off walls, pulled straight where
he can see along it, and walked as one route (`gbMap.go`). At each edge he turns only toward
the headings that still hide unseen floor. A route that ends stuck backs him out six seconds,
and a goal he failed to reach, or arrived at twice without clearing it, is not tried again. He is
done when no edge is left he can reach, or after ten seconds with no fed pose (`no_pose`). A
depth source with no floor label frees a clear column as far as the picture reaches instead.
It keeps the grid in page memory; the persona's map is unchanged.

A move the page refuses (legs cooling after a jolt, the duty budget) is waited out, not held
against the edge he was going to; 40 refusals in a row end the run (`no_legs`), and no route
skills at all end it at once (`no_skills`). Tipped onto his nose (lying screen up), he gets
himself up with the Body tab's get-up and looks round again, up to three tries without a walk
between them before the run ends `down`; `?exploreup=0` leaves him lying. Turning in place to a
point nearly behind him, he keeps to the side he started turning, so a wobble across 180
degrees can't swing him left and right.

### Visual memories (wave G4d)

The saved views upstream keeps in IndexedDB (`v3/visual-memory.js`) live on the box with the
persona (the api's `growbot_memories`, pictures in the blob store's `growbot-memories`
namespace). apply.py makes three small changes to that file: `vmNs()` reads the tab's
`window.__gbBoxVmNs` first, `vmOpen()` waits on `window.gbBoxMemReady`, and every read-write transaction calls
`window.gbBoxMemChanged()`.

| Route | Answer |
| --- | --- |
| `GET /api/box/memories` | `/internal/growbot/memories/list`: `{version, memories}`, each record's fields and its views' times, never a picture. |
| `GET /api/box/memories/view?id=&i=` | `/memories/view`: `{j}`, one view's JPEG as base64 (as IndexedDB keeps it). |
| `POST /api/box/memories` | `{persona, memory}` to `/memories/keep`: the record whole, capped at 2.5 MB before it is read. 400 is a record the box will never keep, 413 a persona at its 500. |
| `POST /api/box/memories/forget` | `{persona, ids}` to `/memories/forget`. |

They answer like the soul's routes (204 for a G2 session, 409 `other` for another persona's
write, the api's 400/404/409/413, else 503). `growbot-box.js` pins the tab's namespace to
`gb-<persona>` (never shared through localStorage, so a tab left on the persona the phone held
before cannot save into the new one), merges the box's records in before the creature opens
its store (each record lands as soon as its pictures are in; one it cannot fetch waits for the
next load and never causes a reload), and sends the creature's writes 2 s after the last,
backing off to 5 minutes while the box will not answer. Each side's change wins against
`known` (what both last agreed on, in `gb_box_vm/<persona>`); a record the phone lacks is
forgotten on the box only when the phone has unsent writes (`dirty`, a count shared by its
tabs), otherwise the box's copy comes back. An owner's change (the poll's `memories` moved)
reloads the page when idle, unless this load already merged that version (what it could not
fetch waits for the next load). Moved, deleted or a G2 session: every persona's faces leave the
phone, except, for a G2 answer (which may be a lapsed session), while some are unsent. Other
personas' records leave the phone at load.

The body has one rider. A phone's relay socket asks the api's `/internal/growbot/body/<code>`
who wears that robot: a persona session joins only if its persona wears it from this phone, a
G2 session only its ticket's robot while no persona wears it, and an api that cannot say is a
503 the transport retries; a session refused eight times in five minutes gets 429. Every 10 s
each phone's socket, and its agent side channel, is asked again, and one that no longer rides
(a hand-over, a *Who wears* pick) is closed with 1008; a failed lookup keeps it on, so an api
blip never stops a walking robot.

## Tests

The backend suite loads `server/serve.py` by path (`backend/tests/unit/test_growbot_server.py`:
static, CSP, cookie gate, `/open`, persona sessions, each shim route against fake api/tts/stt
servers, the relay, its rider check and WebSocket framing) and runs the Caddy site in a real Caddy
(`backend/tests/unit/test_growbot_caddy.py`, `test_lan_proxy.py`). The Dave simulator's pure halves are
loaded the same way (`backend/tests/unit/test_growbot_sim.py`), and the house map runs in node
(`backend/tests/unit/test_growbot_map.py`). CI's backend path filter
includes `growbot/**`.
