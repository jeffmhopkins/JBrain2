# wall — neural wall display

> Read-aloud TTS moved to the `tts-stt` service (`deploy/tts-stt`); this wall keeps a thin
> `/tts*` **forward** to it so the kiosk browser fetches audio same-origin. See that README
> for Kokoro, voices, and the warm model cache.


A dark, glowing neural-network animation of the JBrain2 host's live status, for
the otherwise-blank terminal/monitor on the box. The brain fires in traveling
flood-ping cascades driven by real host vitals:

| Visual | Signal | Source |
| --- | --- | --- |
| **Neural activity** (cascade rate/brightness) | GPU utilization | amdgpu `gpu_busy_percent` |
| **Density** (how full/present the web looks) | RAM in use | `/proc/meminfo` |
| **Bloom / heat** (white-hot glow, gold tint) | APU power draw | amdgpu `power1_average` |
| global mood tint (ok/warn/crit) | health | derived from GPU/RAM/temp/load |

`index.html` is fully self-contained (three.js is vendored inline — no network).
`serve.py` reads the vitals from `/proc` and `/sys` and serves both the page and
its telemetry. Stdlib only, no dependencies, no build step.

## JPet wall view (`/pet`)

A second view — the **family wall pet** (`docs/archive/JPET_PLAN.md`). The `🤖 Pet`
link (top-left of the neural wall) opens **`http://<host>.local:8800/pet`**
(`pet.html`, a self-contained WebGL Tron room). It is **display only** — the kids
drive the pet from the **phone Control screen** in the PWA; this wall just shows it.

Data path: `pet.html` polls `GET /pet/state` on this server once a second, and
`serve.py` proxies that to the on-box api's **internal-only** `GET /internal/pet`
(`BRAIN_API_URL`, default `http://api:8000`; reachable only on the docker `internal`
network — Caddy never routes `/internal` off-box). Every call to the api's
`/internal/pet*` carries the wall's own token as `Authorization: Bearer …`: the api
mints it into the `internal_secrets` volume on start-up, the wall mounts that volume
read-only and reads `wall.token` on each call, and the token opens the pet routes and
nothing else (security plan S2.2). Until it exists the api refuses the call and the
wall prints that once; nothing needs configuring. The snapshot is a content-free
pet state (name/mood/position/current-command/objects in the safe `general` domain), so
the display stays DB-free and the pet is never exposed publicly. Until the api is up (or
the ensure loop has created the pet) the wall shows *"waiting for the pet…"* and retries.
On a box without the api, the neural wall is unaffected — only `/pet` needs it.

**The wall runs the pet's brain (v3, `docs/archive/JPET_V3_PLAN.md`).** `pet.html` is a
continuous 60fps simulation: an **autonomy engine** keeps the pet fluidly doing things on
its own — strolling between the room's spots, looking around, little wiggles/spins/nods,
playing its instruments — chosen by constrained randomness so it never repeats and never
stands idle (and it heads to bed on its own at night; see the interactive room below).
Motion is **damped-spring** (eased accel/decel, speed-scaled turning) with always-on idle
micro-motion, so nothing snaps or freezes. The pet is drawn in **solid wireframe** (dark
occluding faces behind the neon edges — not X-ray). There are **no meters** — mood reads
from behavior, the way a real pet does. A server **command** (a phone button, or talking
to it) arrives via `/pet/state` as a bounded action `script` and plays as a brief
*interrupt*; when it finishes the pet resumes its own life. It renders the props (ball, bed,
toy box, food bowl, ball pit, light switch) from `objects`.

**Interactive room (wall-owned).** The wall runs a light physics layer the kids play with by
**clicking** (and, on the box's own keyboard, by pressing keys): a **ball** with real vertical
physics — a kick sends it **arcing**, and it bounces off the walls and furniture, scatters the
loose building **blocks** and knocks the pet's **statue** flying; the pet **avoids solid
furniture / the statue / the instruments** (bounding-box collisions) and shoves loose blocks it
walks into. The pet builds one of **ten+ statue shapes** in a **random spot** each time. Clicking
the **TV** changes its channel (**off → three animated cartoons**); clicking the **light switch**
cycles a **dimmer** (off → dim → bright) that changes the room's luminosity — genuinely lighting
it **at night** (daylight lights it by day; the phone `lights` command steps the same dimmer).
There's a **drum kit** and a wall-hung **guitar** to play alongside the **synth**; the synth and
guitar both plink out **kids' songs** (Twinkle, Itsy Bitsy Spider, Hot Cross Buns, Frère Jacques,
Old MacDonald…) — the guitar **plucked**, an octave down — from their fixed play spots. The pet
**puts itself to bed**: at night with the **light off and the TV off** it curls up asleep and
**stays** there, only getting up when day breaks or a **light / the TV** comes on. A
distance-phased gait keeps the walk smooth, and it lingers in each activity (durations run long). Keyboard: **hold an arrow** to walk the pet around until
you let go; the bottom row (**Z–M**) plays the **synth** and the home row (**A–L**) the **drums**
— play either and the pet ambles over to the *other* to **jam along**, holding the groove (the
kit knows several patterns and switches it up every four bars) until you stop; **space** picks up the
nearest **block** and throws it the way the pet faces (press again to let go).

**Sound.** When the pet speaks, `/pet` reads its speech bubble aloud with the same on-box
Kokoro `/tts` endpoint the neural wall uses (`/tts/voices` picks the voice — `kokoro-af_heart`
if installed), and each action fires a short, volume-capped WebAudio cue (a chirp to jump, a
wobble to wiggle, a robot beep, …). A display tab can't autoplay audio, so a one-time **🔊 tap
for sound** button (bottom-right) unlocks it and primes the OS audio sink; after that the pet
just plays. No Kokoro voices on the box → the button never appears and speech stays silent
(the WebAudio cues still play once unlocked) — unlike the neural wall's read-aloud, this is
*not* gated on the `brain_read_aloud` setting, since the pet is its own surface.

## Deployment (auto-started, auto-updated)

It runs as the `wall` service in `deploy/docker-compose.yml` — a default service on a thin
stdlib `python:3.12-slim` image (`deploy/Dockerfile.wall`; no TTS engine — read-aloud audio is
rendered by the `tts-stt` service and forwarded here), so the standard deploy flow owns its
lifecycle:

- **`jbrain update`** brings it up and keeps it current via `docker compose up
  -d`. The page still hot-reloads with no rebuild: `serve.py` re-reads `index.html`
  from the bind mount on every request, so a git reset of `src/` serves the new page
  immediately. (A change to `serve.py`, or a base-image bump, takes effect on the
  container's next rebuild + restart, which `jbrain update` does.)
- It needs **no GPU device and no extra mounts** — Docker already exposes the
  host's `/sys` (read-only) and non-namespaced `/proc` to every container, which
  is exactly where the amdgpu and meminfo vitals live.
- It is published on **its own LAN port (`8800`)**, deliberately *not* behind
  Caddy, so the unauthenticated surface never shares the authed app's origin or
  session cookie.

Open the box's monitor (or any LAN browser) full-screen / kiosk at
**`http://<host>.local:8800/`**.

### Deploy config (compose `.env`, all optional)

| Var | Default | Meaning |
| --- | --- | --- |
| `BRAIN_HOST_BIND` | `0.0.0.0` | Host bind for the published port. Set `127.0.0.1` to serve only the box's own monitor. |
| `BRAIN_POWER_MAX_W` | `90` | APU TDP ceiling, used to normalize power → heat. |
| `BRAIN_NET_MAX_BPS` | `12500000` | Network throughput ceiling (bytes/s, ~100 Mbit) for the net-in/out rim aura. |
| `BRAIN_DISK_MAX_BPS` | `500000000` | Disk-read throughput ceiling (bytes/s, ~500 MB) for the disk-read rim aura. |
| `BRAIN_EVENTS_FILE` | unset | Path to a JSONL file the agent appends web-tool events to (see below) → reach-out tendrils. |

## Adding an owner phone (the enrollment screen)

The box's own browser should open **`http://localhost:8802/`** rather than `:8800`; a kiosk
that opens `http://localhost:8800/` is moved there by the wall page itself. A kiosk pointed at
`http://<host>.local:8800/` is not, and needs its start URL changed once, at the box's own
browser (a gap: nothing in the repo owns that URL). That page
is the same neural wall (it frames `:8800` from the box's loopback), and when the owner taps
**Show the code** in Device settings → Phones & watch it covers the wall with a one-time QR for the JBrain owner app
(docs/plans/OWNER_TUNNEL_PLAN.md §3.5). Once the phone enrolls, it shows six words to compare
with the phone's: **R** removes the phone if they differ. **Esc** closes a window no phone has
used; the words of a phone just added stay until R or the window lapses, so nothing that
reaches this screen can hide a phone it enrolled. Nothing here starts enrollment; only the
owner's own session can.

`:8802` is published on the box's loopback only (`127.0.0.1:8802:8802`), never the LAN, and
`serve.py` answers it only for loopback or the docker gateway that publish arrives from,
with a loopback `Host` and, on POSTs, an `X-Wall-Enroll` header, so other containers on the
wall's network and pages the box's browser opens cannot use it. It reaches the api with its
own `wall-enroll` token from the `enroll_secrets` volume, which opens only the
show/close/reject routes. The host-network containers (cast, minecraft) share the box's
loopback and could read a QR while a window is open (and a container on the wall's network
with raw-socket access could pose as the gateway); the word check is what catches a phone
that is not yours, and wave A5 makes a new phone wait for the owner's confirmation in Settings
before it works at all.

## Security

**There is no authentication.** It exposes only non-sensitive host vitals (GPU
busy %, RAM, power, load) — no database, no user data, nothing behind the RLS
firewalls. That makes it safe to serve unauthenticated **on a trusted LAN**.
Never port-forward it to the public internet. Bind it to your LAN only
(`BRAIN_HOST`), and don't reverse-proxy it past your network edge.

The wall holds one credential, its token for the api's `/internal/pet*` routes,
so any LAN client of `:8800` can still drive the pet through `/pet/say` and
`/pet/statue` (rate-limited on the api). The token is scoped so that this is all a
LAN client gets: it opens no other api route.

## Run

```bash
# live, from the host vitals (needs amdgpu on this box):
python3 deploy/wall/serve.py
#  -> http://0.0.0.0:8800/  — reachable on the LAN at http://<host>.local:8800/

# preview without amdgpu (synthetic wandering values):
BRAIN_DEMO=1 python3 deploy/wall/serve.py
```

Then point the wall terminal's browser at `http://<host>.local:8800/` (full-screen
/ kiosk). `<host>` is the box's mDNS name; binding `0.0.0.0` makes it answer on
every interface, so `.local` resolves via avahi like any other host service.

If the page can't reach `/stats` (opened standalone, or the service is down) it
falls back to a built-in demo animation and shows a `— demo · no telemetry —`
badge, so the display is never a dead black screen.

## Config (environment)

| Var | Default | Meaning |
| --- | --- | --- |
| `BRAIN_HOST` | `0.0.0.0` | Bind interface — set a LAN IP to pin one NIC |
| `BRAIN_PORT` | `8800` | Port |
| `BRAIN_API_URL` | `http://api:8000` | On-box api base for the `/pet` view's read-only snapshot (`/internal/pet`) |
| `BRAIN_WALL_TOKEN_FILE` | `/run/jbrain-internal/wall.token` | The wall's api token, minted by the api into the `internal_secrets` volume |
| `BRAIN_ENROLL_TOKEN_FILE` | `/run/jbrain-enroll/wall-enroll.token` | The enrollment screen's api token, from the `enroll_secrets` volume |
| `BRAIN_ENROLL_PORT` | `8802` | The enrollment screen's port (published to the box's loopback only) |
| `BRAIN_ENROLL_HOST` | `0.0.0.0` | Its bind inside the container; set `127.0.0.1` when running `serve.py` on the host |
| `BRAIN_POWER_MAX_W` | `90` | APU TDP ceiling, used to normalize power → heat |
| `BRAIN_DEMO` | unset | `1` = synthetic values (no amdgpu needed) |

The `python3 serve.py` commands above are for **local dev / preview**; on the
deployed box the compose service (above) runs it for you.

## Signals wired

`serve.py`'s `snapshot()` returns the full `ServerBrain` contract (see
`CONTRACT.md`, alongside this README). Wired to real host data:

- **GPU util** (`gpu_busy_percent`) → neural activity / cascade routing
- **RAM + VRAM** (`/proc/meminfo` + amdgpu `mem_info_vram_used`) → active density
- **APU power** (`power1_average`) → bloom heat
- **Net in / out** (host PID 1's `net/dev` via `HOST_NET_DEV` rx/tx deltas) → blue / coral rim aura
- **Disk read** (`/proc/diskstats` sector deltas) → violet rim aura

Still quiet (zeros): `llm`, `api`, `db` — fill them in `snapshot()` when you want
them (tokens/sec from the inference server, qps from `pg_stat_database`), no page
changes needed.

### Web search / fetch tendrils

Wired and **active by default**: the JBrain2 agent (`jbrain.agent.brainevents`)
POSTs a tiny `{"kind": "web_search"|"web_fetch"}` to **`POST /event`** here each
time jerv runs a web tool — compose points `JBRAIN_BRAIN_EVENTS_URL` at this
service on the internal network. `serve.py` queues it and drains it into `/stats`
`events`, and the page fires a cyan (search) or amber (fetch) tendril per event.
Best-effort, on-box, no owner data; a failure never touches the agent's turn.

Alternative source: set `BRAIN_EVENTS_FILE` to a JSONL path and append one event
object per line (`{"kind": "web_search"}`); the reader tails it and re-syncs if it
is truncated/rotated.

### LLM prompt / answer tendrils (opt-in — carries owner text)

When the owner sets **Server settings → Voice & wall display → Show chats on the wall** to Show (the
`brain_llm_stream` app setting, **off by default**), each jerv chat turn POSTs its real
text to `POST /event`: `{"kind": "llm_input", "text": …}` when the turn starts and
`{"kind": "llm_output", "text": …}` when the answer settles (the whole reply, bounded at 4000 chars).
The page streams the prompt IN from off the left edge along a steel tendril that lands on
an inner neuron, and the answer OUT to the right along a green one — the characters ride the
tendril path as clean prose (markdown syntax stripped, the marquee capped for legibility) — then
blooms a popup that renders the full message as Markdown (the same markup as the jerv chat:
headings, bold/italic, code, lists, quotes, links, tables), slowly scrolling if it's too tall to
fit, and (when read-aloud is on) speaks the whole thing.
The same toggle also lets a web tool's **search query** (cyan) / **fetched URL** (amber)
stream out along its tendril; with the toggle off those stay content-free markers.

### Running-workflow / task popups

A workflow or task in flight can POST `{"kind": "task_start", "text": name}` to raise a held
teal popup naming what's running, and `{"kind": "task_stop", "text": name}` (same name) to
retire it when it finishes. Several hold at once, so a couple of concurrent workflows each get
their own card — a quiet twin of the prompt popup.

### Read aloud (optional TTS — server-side Kokoro)

The **Read aloud** panel (bottom-right) reads turns aloud. Speech is rendered **on the box** by
**Kokoro-82M** (`kokoro_onnx`), held resident by the warm `tts_server.py` so a clip renders in
~0.1 s: `serve.py` forwards to it, exposing `GET /tts?voice=<id>&text=…` (returns a WAV) and
`GET /tts/voices` (the installed Kokoro voice ids), and the page plays the clip through an
`<audio>` element — keeping the browser's flaky Web Speech engine (speech-dispatcher cold start,
silent first-word drops) out of the path entirely.

Two independent voices — **`kokoro-am_michael`** reads prompts and **`kokoro-af_heart`** reads
answers by default — each an enable checkbox + a picker over the installed voice ids (add more and
they show up automatically); both persist in `localStorage`. Markdown is stripped before speaking.

**Voice ids.** Kokoro serves many English voices from one shared model + a voice-styles bin; each is
an id `kokoro-<voice>` (e.g. `kokoro-af_heart`, `kokoro-am_michael` — the American + British v1.0
voices, since read-aloud renders `lang=en-us`). The picker lists whatever the box reports from
`GET /tts/voices`; a box without the Kokoro weights baked lists none, and read-aloud then uses the
device's native voice.

**The PWA reads aloud too.** The in-chat read-aloud (per-turn play button) renders through this
same Kokoro server, reached from the PWA over the authenticated api proxy `GET /api/brain/tts` /
`GET /api/brain/voices` (the api → this on-box service, internal network only). **Server settings → Voice &
wall display → Voice engine** picks the engine (`brain_read_aloud_engine`): **Kokoro** (the voice — any `kokoro-<voice>` id
above, chosen via `brain_answer_voice`, which is also the wall's answer voice; a *play sample* button
auditions it) with an automatic fall back to the **device's native (Web Speech) voice** when this box
is unreachable, has no Kokoro weights, **or a clip fails to render**, or **Native** to always use the
device voice. A silent fall back can look like "the wrong voice" (the native default is often male),
so a failed render is logged — `docker logs tts-stt` shows a `[tts] render failed …` line naming the
cause.

**The whole reply, not an excerpt.** The page splits a reply into sentence-sized clips and plays them
back-to-back through one queue: the first clip renders while the rest queue, so speech starts fast, the
*entire* answer is read, and no single giant render risks a per-clip timeout. Only the first clip of a
turn carries the silence pad — continuation clips request `?lead=0` so the sentences run together
instead of gapping between each.

**No clipped first word.** Linux audio suspends the output sink after a few seconds of silence, and the
cold resume on the next clip swallows its start — the one durable read-aloud gotcha. The page fights it
on three fronts: (1) while a voice is enabled it runs a **permanently-silent WebAudio keep-alive** that
holds one live stream on the sink, so the sink never goes idle (suspend keys on stream *presence*, not
level, so it's truly silent); (2) it **primes** the `<audio>`→sink path with one silent clip
(`GET /tts/silence`) the moment read-aloud activates, so the very first utterance after a fresh load
isn't clipped by the sink's cold start; (3) as a last backstop, `tts_server.py` prepends a short lead
of silence to the first clip (`BRAIN_TTS_LEAD_MS`, default 400 ms).

**Kokoro** and its weights (`kokoro-v1.0.onnx` + `voices-v1.0.bin`, ~340 MB) ship **baked into the
tts-stt image** (`deploy/Dockerfile.tts-stt`, at `/opt/kokoro`). So there is **nothing to provision on
the host and no env var to set**: the feature is driven entirely by one Settings toggle. Provisioning
is **loud but non-fatal** — a transient weight-fetch blip prints an `!!!!! [kokoro] …` banner in the
build log and the box falls back to browser-native rather than failing the build. A **new baked voice
lands on the next `jbrain update`**: `update-inner.sh` runs `docker compose build` (which re-bakes this
image) and then `up -d` (which recreates the container from the new image). A container **restart alone
does not re-bake** — restarting reuses the existing image, so use `jbrain update` (or a manual
`docker compose build tts-stt && docker compose up -d tts-stt`) for a voice bump, not the Ops
"restart all".

**One switch — the chat's.** The voice panel shows only while the chat being had has **Read answers
aloud** on (each chat's own switch in its Settings tab, migration 0441, on for a new chat; the same
switch is the play button on that chat's answers, so it speaks on the wall only while *Show chats on
the wall* is Show). The app pushes it to this service as a held flag (`{"kind": "read_aloud", "on":
…}` to `POST /event`, surfaced in `/stats.read_aloud`) when a chat's switch is flipped and again each
chat turn, so flipping it shows/hides the panel live with no redeploy; the display is
ephemeral, so it stays off until the next push after a restart. Like *Stream LLM*, it only speaks the
streamed prompt/answer text, so enable it only for a localhost-bound / box-monitor-only display.

A stock `jbrain update` rebuilds the image (which re-bakes the Kokoro weights), so read-aloud is ready
the moment you flip the toggle — no `.env` edit, no host download step.

Adding a Kokoro voice needs no host provisioning: every voice already lives in the baked
voice-styles bin, so a voice added to the curated roster (`CURATED_KOKORO_VOICES` in
`tts_server.py`) rides the next `jbrain update` and appears in the picker. Env knobs (all
optional): `BRAIN_TTS_PORT` (default 8801), `BRAIN_KOKORO_DIR` (baked weights, default
`/opt/kokoro`), `BRAIN_TTS_LEAD_MS` (first-clip silence pad), `BRAIN_KOKORO_SPEED`, and
`BRAIN_KOKORO_TRAIL_MS`. The `voice` param is validated against the installed set, so there is no
path-traversal surface.

**Verbose TTS tracing follows a debug session — no env flag.** While an owner-authorized
debug-console token is live (minted in **Server settings → Access → Debug access for Claude**), the api pushes a
`tts_debug` flag to the display each turn (latched like `read_aloud`), switching on a
per-clip trace: each render logs the voice AS RECEIVED, the resolved Kokoro voice,
byte count and elapsed ms — so you can confirm the box rendered the requested voice rather
than the PWA falling back to its native voice. It clears automatically when the token
lapses or is revoked. (Failures always log, debug session or not.) Read the trace via
`docker logs tts-stt` or the console's `GET /api/debug/logs/tts-stt`.

**Autoplay:** the enable checkbox is the user gesture Firefox needs to allow `<audio>` playback for
the session. On a gesture-free kiosk, also set `media.autoplay.default = 0` in `about:config` (or a
site permission for the localhost origin) so clips play without an interaction. On the
enrollment screen the wall is framed with `allow="autoplay; microphone"`, so it keeps its voice
and read-aloud, but the permission is asked for by `localhost:8802`, the top-level page.

**Sink suspend (guaranteed fix):** the silent WebAudio keep-alive above stops the sink suspending from
inside the browser, which is enough on a normal desktop. If a box power-manages its audio harder and
still clips the first syllable after a long idle, stop the sink suspending one level down — WirePlumber
(Ubuntu 22.04+) `session.suspend-timeout-seconds = 0`, or comment out
`load-module module-suspend-on-idle` in classic PulseAudio. That removes the cold resume entirely, so
the keep-alive and the lead pad become belt-and-suspenders.

**This is the one place the display carries owner data.** Everything else here is host
vitals + content-free markers, which is why it's safe unauthenticated on a trusted LAN.
Turning this on puts your prompt and answer text on that unauthenticated surface, so
enable it **only when the display is the box's own monitor** — bind it to the box with
`BRAIN_HOST_BIND=127.0.0.1` (compose) so nothing on the LAN can read it. The switch is
read live per turn, so flipping it off stops the text immediately (no redeploy).
