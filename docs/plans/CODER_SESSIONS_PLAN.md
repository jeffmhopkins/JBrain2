# Coder sessions — OpenCode in a per-session gVisor sandbox, rendered like jerv

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** C0✅ C1✅ C2✅ C2b✅ C3✅ C4◻️ C6a✅ C6b◻️ C5✅ (built; its on-box sign-off is the next update)

Replace jcode with a **Coder** session: an off-the-shelf coding agent (OpenCode) running in
its own gVisor container per session, driven over the Agent Client Protocol (ACP), with its
updates translated into the chat events the PWA already renders for jerv. The owner asked on
2026-12-06 for three things: a **real sandbox**, a **modern harness we do not build**, and an
interface **very close to the jerv agent display**, and it must work well with the box's
local **Flash-Next** model. He chose OpenCode the same day, with no fallback harness:
Qwen Code and Grok Build are both ruled out.

**Invariants** (hard rules every wave keeps; a change to one is an owner decision):

1. Nothing secret ever enters the sandbox: no token, no key, no credential, no private repo.
2. The sandbox's only peer is its own gateway; the only route off the box is `coder-egress`.
3. The gateway is the only place a session secret is checked; the relay trusts nothing.
4. Upstream URLs are built from constants, never from a request path.
5. No unchecked tool schema reaches llama-server; tools are matched by name and schema.
6. No Coder request is sent unpinned, and every user of the jcode slot holds the swap lock.
7. The sandbox's read speed never sets how long a box-wide lock is held.
8. Coder memory is reserved in the model ledger before a sandbox starts, and never invisible.
9. Fail closed: no gVisor, no ACL, no limits pushed, no public address known → no session.
10. The supervisor takes only validated fixed fields; nothing from a request reaches a
    command line but a validated `sid`; it never starts a container on a path that is not
    its image's mountpoint.
11. Sandbox text is data: rendered as untrusted model text, never on the wall, never spoken,
    never in jerv's memory, never acted on.
12. Everything an owner needs is operable from the PWA or the debug API, never a shell.

**Glossary.** *Sandbox*: the per-session gVisor container running OpenCode. *Relay*
(`coder-relay`): the sandbox-side process bridging ACP, the pty and the preview.
*Gateway* (`jbc-<sid>-gw`): the per-session trusted container that holds the session's
secrets and is the sandbox's only peer. *`coder-egress`*: the dedicated Squid every
outbound request goes through. *`coder_core`*: the internal network joining api,
gateways and `coder-egress`. *`coder_out`*: `coder-egress`'s outward network. *Slice*:
`jbrain-coder.slice`, the host cgroup that caps all Coder containers. *Probe* (C0) and
*smoke* (C1): the on-box checks run through the debug API. §1 is decided; §9 is open;
nothing in §1 is re-litigated by a wave.

## 1. Decisions taken with the owner

| Decision | Choice |
|---|---|
| Harness | **OpenCode**, pinned by version and checksum, run as `opencode acp`. The api speaks ACP, an open standard, rather than OpenCode's own server API, so the UI and sandbox are not tied to one harness's private interface. **No fallback harness is planned** (the owner ruled out Qwen Code and Grok Build). |
| Sandbox | **One container per session under gVisor (`runsc`)**, on its own network whose only other member is that session's **gateway** (§3). **Fail closed**: no silent fallback to plain `runc` (§4). Kata is the upgrade path, as a runtime swap. |
| Session type | A new **Coder** session beside jerv chats, stored as a chat transcript, rendered by `FullBrainSurface`. |
| Model | The box's local models only, through the api's residency-aware code proxy on the **jcode slot role**. All live Coder sessions use one model at a time, on a pooled engine. Coder is **not tied to one model**: it runs whatever the active pooled engine serves (Flash-Next, or Qwen4 such as the 35B-A3B, today), and the model picker lists them. Nothing leaves the box for inference. |
| Defaults (owner may override) | Chat is the main view and the terminal a tab · runs continue while the PWA is closed · **no GitHub push in v1** · a jerv hand-off tool comes after C5. |
| Network (owner, 2026-12-12) | **Each session has a network mode the owner toggles**, live: **Off** (the model and the relay only), **Code** (git hosts and package registries, the default) or **Web** (any public site, today's reach). Enforced outside the sandbox, in `coder-egress` by the gateway's address (C2b). |
| Desktop (owner, 2026-12-12) | An optional, per-session **lightweight desktop** (a virtual X display, a minimal window manager, Chromium) inside the same gVisor sandbox, which the Coder agent drives with **its own** screenshot, mouse and keyboard tools, and the owner watches live in the PWA. **Not JControl**: JControl pairs PCs over the home LAN, and a path from the LAN into a sandbox would undo its isolation (C6). |
| jcode | Retired in C5, after the Coder path has been signed off on the box. Both run side by side until then. |

## 2. Today, and what changes

jcode (`../reference/SERVICES.md`, the `jcode` row) is one shared container on the fenced
`jcode_fenced` network running a root control server (`jcode/src/jcode_ctl/`) that gives each
session its own uid, checkout and pty; the owner drives xAI's Grok Build CLI in an xterm.
Its isolation is a uid in a shared kernel and filesystem: cross-session reads are a
documented residual, and the per-session network namespace was parked
(`../archive/JCODE_SESSION_ISOLATION_PLAN.md`) because it needed `CAP_SYS_ADMIN` in that shared
container.

| Concern | jcode today | Coder |
|---|---|---|
| Isolation | uid per session, shared container, shared kernel | container per session, gVisor user-space kernel, own network, own fixed-size disk |
| Harness | Grok Build in a terminal | OpenCode over ACP; terminal is a secondary tab |
| UI | xterm-first `JcodeSessionScreen` | `FullBrainSurface` (tool rows, grouped Worked rows, context meter) + Terminal and Preview tabs |
| What the sandbox can reach | the api's whole surface on `jcode_fenced`, `egress` | only its own gateway, which forwards an exact allowlist (§3) |
| Model credential | the shared jcode gateway token, in every session | none in the sandbox: the gateway adds a per-session token |
| Preview | port pool `5173–5199` (one loopback) | every session binds its own ports; the gateway forwards the preview |
| Web search / fetch / OCR | `web-search`/`web-fetch` shell helpers and OCR over the api bridge | search and fetch as an **MCP server** through the gateway, with its own capped fetcher (§5 C3); no OCR in v1 |

## 3. How it fits together

```
 PWA ──▶ api ══ coder_core (internal) ══▶ gateway jbc-<sid>-gw ── jbc<sid> (internal) ──▶ sandbox (gVisor)
          ▲                                  │                                         OpenCode + coder-relay
          │                                  └──▶ coder-egress (Squid) ── coder_out ──▶ internet (80/443)
          └── /api/coder/llm, /api/coder/mcp ◀── gateway adds the session token
```

1. The PWA creates a Coder session (repo URL, branch, model). The repo URL must be
   `https://` with **no username, password, query or fragment** (tested); v1 clones
   **public repos only**, because a credential pasted into the URL would sit in the hostile
   sandbox's `.git/config` and could leave through egress. Private repos need their own
   design in which no credential enters the sandbox (§9). The repo is optional: with
   none, the session's work dir is `git init`ed on the branch (the relay's only other
   one-shot command) and no repo host is ever opened. The api writes the
   chat row (`agent = "coder"`) and a `coder_sandboxes` row with a fresh sandbox id `sid`
   (11 random characters from `[a-z0-9]`, its own column, unrelated to the chat's UUID),
   mints the session's two secrets, and asks the supervisor to create the sandbox. The
   **model token** is random and stored only as a hash (the api only ever verifies it). The
   **relay secret** is the api's own credential towards the gateway, so it is **derived, not
   stored**: HMAC-SHA256 of `sid` and a per-session generation counter under a key the api
   keeps in its own `coder_secrets` volume, mounted by the api alone (`internal_secrets` is
   mounted by other services, two of them host-networked). Only the generation is in the db; stop bumps it,
   which revokes the old secret, and the api can re-derive the current one after a restart.
2. The **supervisor** (it already holds the Docker socket behind a fixed command set) runs a
   new fixed command `coder.create`. Its only inputs are `sid` (validated
   `^[a-z0-9]{11}$`), the two secrets (each validated as 43 url-safe base64 characters) and
   the model name (its format validated here; the api has already checked it is on the
   proxy's list). Everything else is fixed in
   supervisor code: the images (stable local tags `jbrain2-coder:local` and
   `jbrain2-coder-gw:local`, built by an explicit `docker build` step in `deploy/coder-runtime.sh` (§4),
   since they are not compose services; `coder.create` fails closed when either is missing), the
   runtime, the caps, the cgroup parent, the disk, the addresses, the labels and the
   networks. The api never gets the socket and never names an image, mount or capability.
3. `coder.create` makes, in order: the session's disk (§3 Disk), the network `jbc<sid>`
   (`internal: true`, `enable_ipv6: false`, bridge interface named `jbc<sid>`, a /28 from the
   reserved range `10.231.0.0/16`, the lowest one no existing `jbc` network uses, chosen
   from Docker's own network list under the supervisor's create lock, so a stale network
   never blocks a create, with the gateway container at a fixed address in it), the
   **gateway** container `jbc-<sid>-gw` (on `jbc<sid>` and on `coder_core`), then the
   **sandbox** container `jbc-<sid>` (on `jbc<sid>` only), with `--add-host gw:<gateway ip>`
   and no working DNS resolver, since gVisor's network stack cannot reach Docker's embedded
   DNS and the sandbox needs no names but `gw` (the proxy resolves everything else). All of
   these are created by the supervisor, not compose, so an Ops → Update recreating `api`
   never strips their networks. Coder containers have restart policy `no`.
4. The compose network **`coder_core` is `internal: true`**; its members are `api`,
   `coder-egress` and the gateways. `coder-egress` (Squid with the same refusal lists as
   `egress`) is the only member with an outward network (`coder_out`), so no gateway has a
   route off the box even if its code were wrong.
5. The **gateway** is a small fixed image of trusted code, run read-only with
   `cap_drop: ALL` and `no-new-privileges`, binding each listener to one interface:
   - **Sandbox side (`gw:8080`, `gw:3128`):** an **exact allowlist** of
     `POST /llm/v1/chat/completions`, `GET /llm/v1/models` and `POST`/`GET /mcp`. The
     upstream URL is built from constants, never by joining the request path; any request
     with dot segments, `%2e`, `%2f`, `%5c` or a backslash is refused; every inbound
     credential and forwarding header (`Authorization`, `Cookie`, `X-Real-IP`,
     `X-Forwarded-*`, `X-JBrain-*`) is dropped and the session's model token added. Bodies
     are capped at 8 MiB for `/llm` (well above any prompt that fits the jcode slot, so a
     larger one could never succeed anyway) and 256 KiB for `/mcp`; the api enforces the
     same caps itself, before parsing, and parses Coder bodies off the event loop, so a
     crafted body cannot exhaust the api's memory or stall it (C3 tests an oversized
     flat-object body). **One `/llm` request is in flight per session, at most 4 more
     wait, and the next gets 429**; `/mcp` is capped the same way. Port 3128 is a forward
     proxy that only ever dials `coder-egress:3128`, passing CONNECT and absolute-URI
     requests through without resolving or dialing the target itself, with a per-session
     connection cap.
   - **`coder_core` side:** `/relay`, `/pty` and `/preview/<port>` (ports 5173–5199
     only), all forwarded to the sandbox's `coder-relay` on port 7000, which serves the
     preview itself (below). Every request must
     carry the session's **relay secret**; the gateway is the only place it is checked, and
     it never enters the sandbox (the relay checks nothing: only its own gateway can reach
     it). Preview requests are stripped of `Cookie`, `Authorization`, `Referer`,
     `X-Real-IP`, `X-Forwarded-*`, `Cf-*` and `X-JBrain-*` before they reach the sandbox.
   - While the api is unreachable, or answers 503 marked `X-Coder-Hold: update` (the api
     sets it while the supervisor reports an Ops → Update running, which can last the
     90-minute weekly base refresh), `X-Coder-Hold: reattach` (the runner not yet back,
     C3) or `X-Coder-Hold: busy` (below), the gateway **holds** an `/llm` request and retries every 5 s, with a 3-hour
     backstop. Any other 503 is held for 2 minutes at most. OpenCode sees a slow completion
     rather than an error. A hold covers only requests not yet started, and an update unloads
     models (`release_models`) while the api is still up, which would cut a stream in
     flight; so the api closes Coder admission (`update` hold) the moment the supervisor
     reports an update, and C3 puts, inside `jbrain.cli local-llm-unload` (the pooled
     engine's inline unload, which every update runs while the api is still up; Coder runs
     only on pooled engines, where `release_models` is never called), a bounded
     wait (at most 5 minutes) on an api endpoint reporting in-flight Coder streams (an update
     runs its old script, so this applies from the update after C3's). A stream cut anyway
     ends OpenCode's turn early, and the runner then re-prompts the session to continue;
     C1's delay-and-fail hook includes a mid-stream cut to see what OpenCode does. OpenCode's
     provider timeout is disabled (`timeout: false`). The coder route makes this possible by
     doing all of its admission **before it sends any response header**: it takes the swap
     lock, runs `ensure_room`, the KV pool-guard placement and the slot fit, and only then
     starts the response. The lock is held by a custom `Response.__call__` (a try/finally
     around the whole ASGI send), **not** by the body generator, whose `finally` never runs
     if the client leaves before the first chunk; today's proxy avoids pre-header locking
     for exactly that reason, and the lock is box-wide (jcode and GrowBot share it). The
     sandbox's read speed must never set how long the lock is held, so the **gateway** (trusted
     code) reads the api's response at full speed into its 32 MiB buffer whatever the sandbox
     does, and the api frees the lock when the upstream stream ends, not when the client has
     read it all; a sandbox that reads slower than 64 KiB/s, or has not finished reading 30 s
     after the upstream ended, is cut off by the gateway. So a sandbox that opens a completion
     and never reads it, or reads a few bytes at a time, cannot hold the box's models,
     and a turn's close or budget expiry aborts the session's in-flight upstream stream from
     the api side rather than relying on ACP `session/cancel`. C3 tests a disconnect before
     the first chunk, a reader that never reads, a slow reader (lock freed at upstream end), and a budget expiring mid-stream. Every
     transient refusal there (model server down, residency or pool busy, a switch in
     progress) answers `503 X-Coder-Hold: busy`; a refusal that will not clear on its own,
     such as jcode's code-mode hold (while jcode is on, `ensure_room` refuses every model
     outside its held set), answers a hard error the PWA shows ("jcode code mode is holding
     the box"), never a held 503. The non-model admission entry respects that hold too, and
     both are tested. The transient ones are held by the gateway like `update`, instead
     of today's proxy behavior of a 200 followed by an error in the body, which no client
     could retry. C3 tests a pool-busy refusal and a model switch arriving mid-request.
   - Responses the gateway relays (preview, `/llm`) are streamed without decoding, with a
     32 MiB cap **per response**, so a compressed bomb cannot balloon it. A turn is many
     completions, each its own response, and one completion is bounded by
     `CODER_MAX_TOKENS` far below 32 MiB, so long turns never meet this cap.
   - `GET /mcp` (the MCP client's long-lived stream) has its own cap of one, separate from
     tool-call `POST`s.
   - The gateway container: `mem_limit` 256m, `pids_limit` 128, `cpus` 1.
   The gateway's request handling is a security path held to 100% coverage.
6. The sandbox starts **`coder-relay`** (stdlib asyncio, in the image), which starts one
   long-lived `opencode acp` child. The relay is a transport with a **replay buffer**: it
   numbers every line OpenCode writes (an explicit 8 MiB line limit, well above asyncio's
   64 KiB default, since an ACP diff carries whole files) and keeps the last 128 MiB, more
   than twice the 48 MiB per-turn raw cap (C3), so a reconnecting client can replay a whole
   turn. It also serves `/pty`, and `/preview/<port>`, which it proxies to the dev server on
   the sandbox's own loopback, trying `127.0.0.1` then `[::1]` (ported from jcode's
   `preview_proxy.py`), because a default `npm run dev` listens on loopback only and would
   be unreachable from the gateway's side of the network.
   Because OpenCode's ACP session lives in the sandbox, not in the api, an api restart does
   not end a turn (§5 C3).
7. The api's **Coder runner** is the ACP client. It connects through the gateway, runs
   `initialize` advertising `fs.readTextFile: false`, `fs.writeTextFile: false` and
   `terminal: false` (so every tool runs inside the sandbox), then `session/new` or
   `session/load`, sends each owner message as `session/prompt`, and translates every
   `session/update` into the PWA's chat events (§7). It refuses every agent-to-client method
   except `session/update` and `session/request_permission`. Outside a turn the runner
   **stops reading** the relay (it resumes from the relay's sequence at the next turn), and
   the gateway enforces a per-session byte and frame budget on `/relay` whatever the
   runner does, so an agent cannot flood the api between turns; frames over 1 MiB are
   parsed off the event loop. C3 tests an agent that floods after its turn ends. Turns ride the chat run
   machinery (`live_turns`, the run bus, the frame buffer, `GET /chat/runs/{id}/stream?after=N`,
   the `live-run` snapshot, and cancel → ACP `session/cancel`) through a runner interface C3
   extracts from the `/chat` handler, with **its own turn budget** so Coder sessions never
   take jerv's `_MAX_CONCURRENT_TURNS` slots. All three places that count `live_turns`
   against that limit (the `/chat` handler, `continuation.py`'s plan continuations, and the
   `max_concurrent` wiring in `main.py`) filter out Coder turns.
8. OpenCode's model calls reach `/api/coder/llm/v1` through the gateway. The route reuses the
   `jcode_llm` proxy core (residency eviction, the box-wide swap lock, `fit_openai_request`
   onto the jcode slot role, the Flash-Next remap and the executor role's effort) and adds:
   - the token resolves to its session; any model but the session's own, or the alias
     `coder-small` mapped onto that same model, is refused;
   - completions are accepted **only while the session has an open turn**, a durable
     state in `coder_sandboxes` (`turn_open_until`, set when a turn starts, cleared when it
     ends, plus a 2-minute grace for OpenCode's after-turn title call), so a turn that
     outlives an api restart is still admitted once the runner reattaches; between turns
     the sandbox gets nothing: a request past the grace is **refused outright** (403, never
     held), so a late title or sub-agent call cannot sit in a queue slot for hours; only a
     request that arrives before the reattach gets the held 503. A hostile sandbox can
     still fill its own queue and stall its own turn, which harms nothing but that session,
     and the turn budget ends it;
   - a session's completions are **queued, one at a time**, not refused (OpenCode's title
     and sub-agent calls arrive alongside the main one); the queue is bounded by the
     gateway's own (above);
   - the route sizes a Coder request itself rather than trusting today's estimate: the pool
     guard's prompt size is characters ÷ 3.7 (`llm/prefill.py`), which CJK, emoji or digit
     runs beat by 2–4×, and a pool that runs dry mid-decode makes llama-server fail every
     busy slot, jerv's live answer included (`kv_pool_guard.py`). So the prompt is sized by
     an exact count (llama-server `/apply-template` then `/tokenize`; on Gufo, whose
     `/tokenize` refuses `add_special: true`, its own `/v1/chat/completions/input_tokens`;
     run under the lock once `ensure_room` has the model resident, with a 2 s timeout, since
     tokenizing uses no slot; if it fails the request is answered `busy`, never sized by the
     guess, unless the engine refuses the count outright with a 4xx or 501, which no retry
     clears and so is a plain 409 the owner sees, a 4xx so OpenCode does not retry it), Coder usage is never fed to
     `prefill.calibrate`, and `max_tokens` is capped at `CODER_MAX_TOKENS` (default 32,768)
     before the fit, as GrowBot caps its own, so one request cannot reserve the whole slot
     and wipe jerv's warm context on every call. Placement uses `wait_s=0`: the route never
     waits on the pool while holding the swap lock, it answers `busy` and the gateway
     retries. C3 tests a CJK/emoji prompt that fits the ÷3.7 guess but not its real count,
     a huge `max_tokens`, and that a busy pool releases the lock at once;
   - only the OpenAI chat-completion fields pass (`model`, `messages`, `tools`,
     `tool_choice`, `stream`, `stream_options`, `temperature`, `top_p`, `max_tokens`,
     `stop`, `reasoning_effort`); llama-server extras such as `grammar`, `json_schema`,
     `lora`, `n_keep`, `ignore_eos` and `n_probs` are dropped. `tools` is the one field a
     sandbox could still use against the shared model server, since llama-server compiles
     each tool's `parameters` schema into a grammar, and schema bounds alone leave too many
     ways to make that blow up. So tools are **allowlisted by name and schema**: each tool's
     name plus its canonicalized `parameters` schema (what llama-server compiles) must match
     one recorded from the pinned OpenCode version, the box's MCP tools included **as
     OpenCode actually sends them** (prefixed names, rewritten schemas), captured at build
     time by C1's recorder and checked into the repo with the version pin. Descriptions are not matched,
     only capped at 8 KiB each, because OpenCode writes repo content into some of them (the
     skills list, the `task` tool's agent list), so a repo with its own skills or agents
     still works. A repo that adds a tool or MCP server of its own gets no completions,
     which the PWA reports; bumping OpenCode re-records the set, and since an update keeps
     running sandboxes on their old image, both images carry a `jbrain.coder.build` label, a
     hash of their build inputs (Dockerfiles, `deploy/coder/` sources, the OpenCode pin and
     the recorded tool set), and the sweep stops a session (sandbox, gateway and network)
     when **either** container's label differs from the current image's (the PWA says it was stopped for an update and
     offers a restart on the same disk), so a gateway security fix reaches live sessions and
     a rebuild that changed nothing (a pruned build cache gives a new image ID) stops
     nothing. Size caps (64 tools, 256 KiB) stay as a cheap
     first check. This is a security path at 100%, and C1's smoke confirms a tool with
     thousands of optional properties is refused and llama-server stays up, and that a
     fixture repo with `.claude/skills` and `.opencode/agent` still gets completions; inside `messages`, **any
     content part but `text` is refused** in v1. An `http(s)` image URL would be fetched by
     llama-server itself from an unfenced network, bypassing `coder-egress`, and even an
     inline image would feed hostile bytes to the image decoder in a model server that sits
     on `internal` beside `db`. **The one exception (C6b, every session since attachments
     part 2)**: a session's images (a desktop's screenshots, the images the owner attaches,
     an image the agent reads). A user message may carry an inline
     `data:image/png;base64,` part (at most 4 MiB); every other image part becomes a
     line of text saying it was left out, and only the newest four are kept (a desktop
     session's body cap is 24 MiB, since the history carries them; a plain session's stays
     8 MiB, and a history past it is answered as an overflow, so OpenCode compacts). A
     session has at most 12 new images re-encoded a minute; past that one is text until
     there is room. Each is decoded by the supervisor (`POST /coder/reencode`) in a
     throwaway gVisor container with no network, from the session image's stdlib decoder,
     and only the PNG
     the supervisor then writes from the pixels reaches llama-server, so its decoder never
     sees a byte the sandbox wrote;
   - a per-turn budget (`CODER_TURN_MAX_COMPLETIONS`, default 200; `CODER_TURN_MAX_MINUTES`,
     default 60, counted on time not held for `update` or `reattach`, so a turn waiting out
     an update is not canceled for it; `busy` holds **do** count, so a sandbox cannot keep
     a turn open forever on a busy pool), after which the runner cancels the turn; `turn_open_until` is
     extended while a hold is in force and when the runner reattaches;
   - `stream_options.include_usage` upstream, the final SSE chunk parsed for usage and handed
     to the live run; what goes back to the sandbox has llama-server's `timings` and the
     cached-token fields (`prompt_tokens_details`) stripped, since live sessions share one
     slot's prompt cache and those numbers would let one session probe another's prompts;
     first-token latency alone reveals how much of a guessed prompt is already cached, so
     the coder route **never forwards an unpinned completion**: Coder is offered only on a
     pooled engine (Flash-Next or Qwen4 today; on the Standard engine Coder says it needs
     one), and when the pool guard returns no slot (`Placement(None)`, e.g. `/slots`
     unreadable after a cold load) the route answers `503 X-Coder-Hold: busy` rather than
     let llama-server pick a slot, possibly jerv's, by prefix. Whether to erase the jcode
     slot (also used by jcode's proxy, the owner's remote-coder proxy and the router's own
     fallback) is decided from the live `/slots` state, not from a record kept by callers:
     at the end of each Coder completion the route stores that slot's `id_task` and
     `n_prompt_tokens`, and before the session's next completion it erases the slot unless
     both are unchanged. That check-then-send is only atomic if **every** user of the jcode
     slot holds the box-wide swap lock for its whole request, so C3 makes the remote-coder
     proxy (`external_llm.py`, which pins to that slot without the lock today) and any
     router fallback onto that slot take it, **with the coder route's design, not a bare
     `async with`**: admission before any response header, the lock held by the custom
     `Response.__call__`, the upstream read at full speed into a capped buffer, and the lock
     freed when the upstream ends, so an external-token client reading slowly over the
     tunnel, or leaving before the first chunk, cannot hold the box-wide lock. C3 tests
     that they do, a slow reader and an early disconnect on `/api/ext/llm`, a non-pooled model, an unreadable slot layout, and another
     caller using the slot between two Coder completions; OpenCode's `small_model` is configured as the alias `coder-small`,
     served by the same model but left off the context meter;
   - a stopped or deleted session's token is refused, and the route answers only a request
     whose peer is a gateway's address on `coder_core` (never the bridge's host-side
     address, which host-networked services share); Caddy 404s `/api/coder/llm*` and `/api/coder/mcp*` from
     outside, as it does `/api/jcode/llm*`.
9. **One model at a time:** a session whose model differs from another live Coder session's
   cannot start (the PWA says which session holds which model), so two sessions never force
   alternating cold swaps that would also stall jerv.
10. Stop removes the sandbox, its gateway and its network, revokes both secrets and keeps
    the disk. Starting it again re-creates all three with **fresh secrets** (there is no
    `coder.start`: the supervisor's `coder.create` re-mounts the disk it finds). Delete marks
    the row `deleting` and the sweep removes the disk.

### Isolation, memory and disk (fixed in supervisor code)

- **Sandbox container:** `runtime: runsc` · non-root user `coder` · `cap_drop: ALL` ·
  `no-new-privileges` · `pids_limit` 1024 · `cpus` 6 · `mem_limit` 6g, no swap ·
  `oom_score_adj` 1000 · `--cgroup-parent jbrain-coder.slice` · read-only image root (from C2;
  C1's smoke sandbox does not set it yet), tmpfs
  `/tmp` · the session disk at `/home/coder` (checkout under `~/work`, OpenCode's state under
  `~/.local/share/opencode`) · environment `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`,
  `https_proxy` all `http://gw:3128`, `NO_PROXY`/`no_proxy=gw,localhost,127.0.0.1,::1` (loopback: OpenCode calls its own API over HTTP), `NODE_USE_ENV_PROXY=1` (curl
  and git read only the lowercase forms, Node's fetch none without that flag), **no secrets** · no device, no published port · json-file logs capped at 3 × 10 MiB ·
  label `jbrain.coder=<sid>`. The gateway gets the same labels, log cap and cgroup parent.
- **Memory budget:** every coder container sits under the host slice `jbrain-coder.slice`
  whose `MemoryMax` is the owner's Coder memory budget (default 16 GB; with 6.25 GB
  reserved per session that is **two live sessions** by default, and disk at 20 GB each
  allows more, so memory is the real limit; the Settings copy shows this arithmetic beside
  `CODER_MAX_LIVE`, and one model at a time applies on top), and which also
  sets a low `CPUWeight` and `IOWeight` and `IOReadBandwidthMax`/`IOWriteBandwidthMax` on
  the device backing the disk images, so sandboxes cannot starve the api, Postgres or
  llama-server of CPU or disk. Models are admitted through
  the reservation ledger (`../plans/LOCAL_MODEL_LEDGER_PLAN.md`; `residency.py` uses
  `admission.admit` over the ledger's pools in both the api and the worker), so the coder
  memory is a **ledger reservation**, not a new memory reader: **the api** (the ledger is a
  Postgres table the supervisor cannot reach) reserves the sandbox's and gateway's
  `mem_limit` (6.25 GB) in the ledger's host and device pools (memory is unified) before it
  asks for `coder.create`, and releases it after stop. Each row's `served_model` is
  `coder:<sid>`, a name no model can have, and every ledger and residency lookup by
  `served_model` (drain, discharge, the eviction simulation) skips the `coder` kind. The
  charge goes through residency admission like a model load: when models fill memory,
  idle ones are evicted by the normal policy. That needs one addition to residency: today
  its planner treats a name outside the model catalog as fitting with nothing to evict, so
  C1 adds an admission entry that takes a declared host and device size for a non-model
  reservation, with a test that an idle resident model is evicted to admit a sandbox. The
  normal policy ranks the biggest idle model first, which on a pooled engine is the engine
  model itself (Coder's and jerv's), and the next `ensure_room` could never reload it
  beside an unevictable reservation; so the non-model entry **never picks the active
  engine's model, or a model a live Coder session holds**, as a victim, and refuses
  instead ("not enough memory beside <model>"), tested with Flash-Next as the only resident
  model. If
  the charge is still deferred, create refuses and the PWA shows why. The ledger's `source` names the
  writing process, not a kind, and its reconcile deletes any resident row llama-swap does
  not list, so C1's migration adds an explicit **reservation kind** column (`model`, the
  default, or `coder`) that the reconcile and the time-based expiry both skip; the
  bookkeeping sweep reconciles them **both ways**: it re-creates a missing `coder` row for
  a running sandbox, and deletes any `coder:<sid>` row with no running labeled container
  (lost after a reboot, stopped, a failed create after the reserve, or no session row).
  A coder row is written **PLANNED** before `coder.create` (or the smoke's start) and moved to
  **RESIDENT** once the sandbox and gateway are running (when create returns, or when the
  smoke's start call does), and any sid with a live smoke job counts as running, so the
  sweep never deletes its row or waits on its lock, as model loads are (`ledger.py` treats PLANNED and
  STARTING with nothing running as a load in progress); the sweep's delete touches only
  RESIDENT rows, and PLANNED rows older than the create timeout, and runs under the same per-sid lock as create, so it cannot drop the
  reservation of a sandbox still being built (tested with that interleaving).
  For ledger rows a **successful** list is authoritative even when empty (that is exactly
  the state after a cut-short smoke or a failed lone create); only a failed list leaves
  them alone. The empty-list guard below applies to removing containers and disks only.
  Tests prove reconcile, expiry and a worker restart leave a live reservation in place, and
  that a reboot (lost sandbox) and a create that fails after the reserve both free it. The slice's
  `MemoryMax` is the ceiling those reservations can never pass. The owner changes the
  budget in Settings; the api applies it through a fixed supervisor command
  (`coder.set_budget`, `systemctl set-property` via `nsenter`) **before** saving it, and the
  supervisor refuses a budget below what live sessions already hold. The other limits the
  supervisor enforces (live-session cap, disk size, disk total) reach it the same way, by a
  fixed `coder.set_limits` command the api calls when the owner saves them, each value
  validated against a hard ceiling in supervisor code; `coder.create` itself still takes no
  limit fields. It enforces the live cap and the budget under one lock, so two concurrent
  creates cannot race past either. The update's quiesce leaves
  sandboxes running because their memory is already reserved. A runaway sandbox is
  OOM-killed inside its own limit first, then its slice.
- **Disk:** each session gets a **fully allocated** (`fallocate`, not sparse) ext4 image of
  `CODER_DISK_GB` (default 20) under `/var/lib/jbrain/coder/img/<sid>.img`; `coder.create`
  refuses when all images plus a 50 GB reserve would not fit the host filesystem's free
  space, or would pass `CODER_DISK_TOTAL_GB` (default 100). The supervisor's fixed commands
  create (`mkfs.ext4 -E root_owner=<coder uid>:<coder gid>`, so the non-root user owns
  its home), `mount -o nosuid,nodev` (in the host's mount namespace, `nsenter -t 1 -m`, so the
  mount outlives the helper) and unmount it through the update's privileged-helper pattern.
  The mount point `/var/lib/jbrain/coder/mnt/<sid>` is created root-owned mode 000, and
  `coder.create` re-mounts when needed and **refuses to start the container unless the path
  is the mountpoint of that exact image**, so a lost mount after a reboot can never let a
  sandbox write to the host's root filesystem.
- **Host steps from the supervisor:** the supervisor itself stays unprivileged and on
  `internal`. Every host-touching step (`fallocate`, `mkfs.ext4`, `mount`, the mountpoint
  check with `findmnt`, `systemctl set-property`, the firewall re-assert) runs **with the
  host's own binaries** through `nsenter -t 1` from a privileged helper container started
  through the Docker socket with `--pid=host` and a fixed command line, as
  `update-inner.sh`'s helpers do; the helper image is pinned by digest (today's helpers use
  the floating `docker:cli`, which C0 pins for these commands, since `coder.probe` already runs them). The `coder-egress` ACL write
  goes to a volume only that helper and `coder-egress` mount. No request field reaches a
  helper's command line except a validated `sid`.
- **Host reachability:** an `internal` bridge still has an address on the host, and several
  services listen on host ports (Caddy, the wall, cast, minecraft, adguard). A host rule
  drops all INPUT arriving on interfaces `jbc+`, in both `iptables` and `ip6tables`, using
  the same backend (nft or legacy) Docker uses. It is installed by Ops → Update as a
  systemd oneshot ordered before `docker.service`, so it survives a reboot, re-asserted by
  every `coder.create`, and checked by the bookkeeping sweep: if it is missing the sweep
  re-asserts it, and if that fails it stops every sandbox. C1's smoke proves it.
- **Egress:** `coder-egress` is dedicated (its own 256m limit, `maxconn` per client, an
  access log rotated at 50 MiB), with **bandwidth caps** both ways (Squid's `delay_pools`
  for downloads, per client and in total; uploads in each gateway's `:3128` forwarder, 1 MiB/s
  per session, since `client_delay_pools` did not hold uploads on the box; defaults leave
  most of the home line free, owner-tunable in Settings and pushed through
  `coder.egress_acl`), so hostile code cannot saturate the uplink that `cloudflared`, and so
  the owner's Stop button, depends on; C1's smoke checks a bulk upload and a bulk download
  are both throttled. A busy sandbox cannot starve jerv's `web_fetch` either, and the
  smoke can read what left. Its config starts with `http_access deny manager`, so one
  session cannot read another's in-flight URLs from Squid's cache manager. It inherits
  `egress`'s refusal lists unchanged (`deploy/egress/squid.conf`): only ports 80 and 443,
  `CONNECT` only to 443, and the private, link-local, CGNAT and other non-public ranges
  refused by **destination address after Squid resolves the name** (`dst` ACLs), so a
  public hostname that resolves to a LAN or link-local address is refused like an IP
  would be; plus compose names, single-label names and LAN suffixes. Besides those it refuses the **box's own
  public address**, which the api looks up through `coder-egress` (before the smoke in C1, then on the 60 s cadence below) and hands to a fixed
  supervisor command (`coder.egress_acl`) that writes `coder-egress`'s ACL file and runs
  `squid -k reconfigure` (starting `coder-egress` if it is not running), so NAT loopback cannot reach port-forwarded LAN services. It also
  refuses the box's own public hostnames **as suffixes** (the site's host, the owner
  tunnel's host, and every subdomain of `JCODE_PREVIEW_BASE_HOST`, since Caddy's preview
  site is a wildcard that answers any name under it), so sandbox traffic cannot reach the owner's own
  sites from the owner's home address and spend his rate-limit buckets; because a name
  check alone is bypassed by `CONNECT <edge IP>:443` with the owner's name in SNI, it
  refuses **IP-literal destinations** outright (for plain HTTP, Squid rewrites the `Host`
  header to the URL's host, so a mismatched or owner `Host` never reaches Cloudflare; the
  smoke checks the echoed `Host`), and peeks at the TLS SNI (`ssl_bump peek` at
  step 1, never decrypting) to refuse the owner's hostnames there too, and terminates any
  ClientHello whose outer name is an Encrypted Client Hello public name
  (`cloudflare-ech.com`, plus any C1 finds), since ECH hides the real name from the peek.
  That needs a Squid built with OpenSSL, which Ubuntu's `ubuntu/squid` image used by
  `egress` likely is not, so `coder-egress` gets its own `deploy/Dockerfile.coder-egress`
  (digest-pinned base, the `squid-openssl` package, a build-time certificate the bump port
  requires but never uses to decrypt) whose build asserts `squid -v` shows `--with-openssl`
  and runs `squid -k parse`. The
  address is looked up by one dedicated api task every 60 s (separate from the 10-minute
  sweep) and at each `coder.create`; while it is unknown, no session starts, and when a
  lookup fails or the address changes, `coder.egress_acl` first writes a deny-all for
  sandbox traffic, lifted once the new address is in the ACL (C1 tests a simulated address
  change). It is the **only** way anything a sandbox asks for leaves the box: the
  MCP `web_fetch` also goes out through it (C3). `coder-egress` is added to the update's
  `QUIESCE_KEEP`, so running sandboxes keep their internet through an Ops → Update.
- **Owner-set limits:** the live-session cap, memory budget, disk size and total, and the
  idle, lifetime and per-turn limits named in this plan as `CODER_*` are **Settings** the
  owner changes in the PWA (with the defaults given here), never `.env` flags, per
  CLAUDE.md #10.
- **Bookkeeping:** the api owns it, as a background task **in the api process** (the
  worker is on `internal` only, cannot reach `coder-egress`, and is stopped by the update's
  quiesce, while the api stays up through it). The sweep (every 10 minutes, and once at api start)
  asks the supervisor for every `jbrain.coder` labeled container, network and disk
  (`coder.list`). It removes containers and networks only for sessions whose row says
  stopped or deleting, removes a disk **only** when its row exists in state `deleting`
  (never because a row is missing), caps removals at 5 per sweep, and marks a session lost
  when its container has exited. Smoke containers carry `jbrain.coder.kind=smoke` and are left to the smoke job, which
  removes its own, unless no smoke job is live. A labeled container whose `sid` has **no row** at all
  (an Ops Import or Reset wiped the table under a running sandbox) has its container and
  network stopped and removed, but its disk is never deleted automatically: such disks are
  listed in Ops as orphaned, with an owner-confirmed delete through a fixed
  `coder.delete_disk` command, so they never silently fill the disk total. Ops Reset
  (`reset-inner.sh`), which is meant to wipe, removes every coder sandbox, network and disk
  itself. If the api cannot reach the
  supervisor, or a list fails or comes back empty while rows say running, no container,
  network or disk is removed (ledger rows follow the rule above). Every sweep, and every create, first pushes the owner's limits to the supervisor
  (`coder.set_limits`), because the supervisor keeps them in memory and an update that
  rebuilds it would otherwise fall back to code defaults; `coder.create` refuses until
  limits have been pushed since the supervisor started. Idle stop
  (`CODER_IDLE_STOP_H`, default 12) counts **owner activity only**, never model calls, and a
  sandbox is stopped after `CODER_MAX_LIFETIME_H` (default 72) whatever its activity; the
  disk stays.

## 4. gVisor on the box, without a terminal

`deploy/update-inner.sh` gains an idempotent `coder_runtime` step built from the existing
host helpers (`host_file_write`, `HELPER_IMAGE` and the `HOST_UPDATE` branch move out of
`update-inner.sh` into `deploy/host-helpers.sh`, which both scripts source fresh from
`src/`, so a helper fix also takes one update; it joins `ONESHOT_SCRIPTS` and the CI
filters), on both its paths (the PWA's containerized update and `JBRAIN_HOST_UPDATE`).
An update runs the copy of `update-inner.sh` it started with, from before its own
`git reset` (the supervisor execs it before the pull; `ROADMAP.md` already notes that new
update steps take two updates), so the step lives in its own script,
`deploy/coder-runtime.sh`, which `update-inner.sh` calls **by path after the stack's `up -d`**, beside
`local-models-sync.sh` (after the reset, and after the old api has left `jcode_fenced`,
which C5's removal needs). Everything coder-related an update
does (this step, the `docker build` of the coder images, the slice and INPUT-rule units,
the owner-hostname suffixes, and C5's jcode removal) goes in that script, so after the
first deploy every later change to it takes effect in one update. The very first one
cannot: **C0's sign-off needs two Ops → Updates**, the first landing the new
`update-inner.sh` with the call, the second running it. The step:

1. In the updater container (which has network; the privileged helpers run
   `--network none`), download `runsc` from gVisor's dated release bucket at a **pinned
   release** into the install's host-mounted state folder (`/opt/jbrain2/state/coder/`,
   root-owned and mounted by no other container; C0 confirms the updater sees it), and
   verify it against a pinned SHA-512. A miss stops the step and leaves the host untouched.
2. A new helper, `host_binary_install`, runs in a privileged container with that folder
   mounted read-only, **re-checks the SHA-512** and copies the file to the host's
   `/usr/local/bin/runsc` (nothing is fetched twice). It then runs `runsc install` through
   `nsenter` into PID 1, which merges the `runsc` runtime into `/etc/docker/daemon.json`
   after a dated backup. When `docker info` reports the systemd cgroup driver it runs
   `runsc install -- --systemd-cgroup`, which runsc needs to honor `--cgroup-parent` there.
3. `systemctl reload docker` through `nsenter`. `runtimes` is a live-reloadable daemon option
   (gVisor's own install docs use this), so **no container restarts**, which matters because
   the update runs in one. Never `restart`.
4. The same step writes `jbrain-coder.slice` and the host INPUT rule's oneshot unit with
   `host_file_write`, then `daemon-reload` and starts them.
5. Verify: `docker info --format '{{json .Runtimes}}'` lists runsc; a throwaway
   `docker run --rm --runtime=runsc --cgroup-parent jbrain-coder.slice <helper>` names gVisor
   in `dmesg` and shows its cgroup under the nested path `jbrain.slice/jbrain-coder.slice`
   (systemd nests a dashed slice name). The step requires Docker's systemd cgroup driver,
   cgroup v2 and systemd 244 or later; without them it reports "missing (reason)" and Coder
   stays off, since with the cgroupfs driver the slice's `MemoryMax` would never apply. The result goes to the update log.
   The api does not read the state folder (nothing but the updater mounts it); it asks the
   supervisor's fixed `coder.runtime` query (C0), which checks `docker info` runtimes and
   the slice live, so Ops shows "Sandbox runtime: gVisor ✓" or "missing (reason)".

Fail closed: when the runtime is missing, Coder sessions refuse to start and say so.

## 5. Waves

Tests named in a wave run in CI unless they say **smoke**, **probe** or **sign-off**:
those need the real box (real gVisor, a real ECH ClientHello, a real Cloudflare edge, a
real llama-server grammar, a real slow reader against the real lock) and are the wave's
on-box checklist, run through the debug API. Coverage at 100% on the gateway is a floor,
not evidence; the on-box list is the evidence.

Each wave is one PR, reviewed per `../reference/PROCESS.md`, deployed by the owner with
**Ops → Update**, and signed off through the debug API (`../runbooks/DEBUG_ACCESS.md`)
before the next starts. Every PR runs the full gate set of each package it touches:
`backend` and `supervisor` each `ruff check .`, `ruff format --check .`, `pyright`, `pytest`;
`frontend` lint, typecheck and tests. New code under `deploy/coder/` (the relay, the
gateway) is added to `supervisor/pyproject.toml`'s pyright `include` and tested by
`supervisor`'s pytest, as `deploy/sdr/` is. The `supervisor` CI job's path filter gains
`deploy/coder/**`, `deploy/Dockerfile.coder`, `deploy/Dockerfile.coder-gw` and
`deploy/Dockerfile.coder-egress`, `deploy/reset-inner.sh`, `deploy/coder-runtime.sh` and
`deploy/update-inner.sh` (`coder-runtime.sh` joins `test_deploy_scripts.py`'s
`ONESHOT_SCRIPTS`, since the update runs it under busybox `sh`), and the `backend` job's
filter gains the same two update scripts and the `coder-egress` config (the runtime
step's host tests live in `test_host_hardening.py`), so a PR that touches only those
scripts still runs the tests that cover them. The supervisor job runs `pytest --cov` with `--cov-fail-under=100` on the
gateway's request-handling modules (`pytest-cov` joins `supervisor`'s dev extra and
`uv.lock` in C0), and `docker build`s the three images, as it does for the sdr and
minecraft sidecars. Any new
dependency or tool lands in `scripts/dev-setup.sh` in the same PR. **Each wave documents
what it ships** (CLAUDE.md #9): `SERVICES.md` gets the new services, networks, the api's
network list, the host slice and rule, and the supervisor commands as they land (C1, C2);
`DEBUG_ACCESS.md` gets each new debug scope (`coder.probe` in C0, `coder.smoke` in C1, `coder.read` and `coder.write` in C2);
`DESIGN.md` gets the Coder screen in C4; this plan's wave markers are ticked in the same
PR.

### C0 — gVisor on the box, and a build-speed probe

The smallest wave that answers the first go/no-go question (is gVisor fast enough for real
builds?) before anything else is built. No model, no egress, no gateway.

- `deploy/host-helpers.sh` and `deploy/coder-runtime.sh` (§4) with the `coder_runtime`
  step, and its tests in the existing host-hardening harness
  (`backend/tests/unit/test_host_hardening.py`): fresh install, re-run is a no-op, an
  existing `daemon.json` keeps its other keys, a bad checksum (in the updater or the
  helper) changes nothing, the systemd-cgroup flag follows the driver, a failed reload is
  reported; `coder-runtime.sh` in `ONESHOT_SCRIPTS`; the slice and the host INPUT rule.
- `deploy/Dockerfile.coder` (base image pinned by digest; Node LTS, Python 3, uv, git and
  ripgrep pinned by version; the OpenCode release binary pinned by SHA-256), with a fixture
  project and its **npm cache baked in**, so `npm ci --offline` and `vite build` run with
  no network; built by `coder-runtime.sh` under its stable tag.
- Supervisor: the fixed `coder.runtime` query (§4 step 5) and a fixed `coder.probe`
  one-shot, detached like the perplexity job: it runs the fixture build in a
  `--network none` container under `runsc` in `jbrain-coder.slice`, then the same under
  `runc`, and reports both wall times, that gVisor is named in `dmesg`, the nested cgroup
  path, and that `pids_limit` holds inside. Labeled `jbrain.coder.kind=probe`; it removes
  its own containers. The helper image is pinned by digest here.
- Debug API: `POST /api/debug/coder/probe` (debug scope `coder.probe`, a job: 202, then
  poll) and `GET /api/debug/coder/runtime`, documented in `DEBUG_ACCESS.md`. (The Ops "Sandbox
  runtime" line is a GUI change and lands with C4's screens.)
- **Two Ops → Updates** to deploy (§4), then the probe.
- **Gate (owner decision):** if gVisor's build slowdown is unacceptable, stop and decide
  with the owner before C1 (§9 on Kata).
- **Measured on the box, 2026-12-07** (gVisor 20261130.0, fixture build, no network):
  `npm ci --offline` 1.48 s under runsc vs 0.52 s under runc (2.9×), `vite build` 0.42 s
  vs 0.21 s (2.0×); gVisor confirmed in `dmesg`, the cgroup nested at
  `jbrain.slice/jbrain-coder.slice`, `pids_limit` held, Docker reloaded with no restart.
  Shipped in PR 1989; signed off after the two-update deploy.

### C1 — the model path, the egress, and a smoke on the box

- `deploy/Dockerfile.coder` gains `coder-relay` and `coder-smoke`,
  and `deploy/Dockerfile.coder-gw` (base pinned by digest, the gateway written against the
  Python standard library only, since it holds every session's secrets), both built by the
  explicit update step under their stable tags.
- OpenCode's config: one provider (`@ai-sdk/openai-compatible` at `http://gw:8080/llm/v1`),
  the session's model and `coder-small`, the MCP server at `http://gw:8080/mcp`,
  `autoupdate: false`, `share: "disabled"`, `modalities: {input: ["text"], output:
  ["text"]}` and `attachment: false` on both models (so reading an image never put an
  image part into the history, which the coder route refused on every later call; the
  smoke has the agent read a PNG in the fixture and checks completions continue; since
  attachments part 2 the session model's input is `["text", "image"]`, and the route keeps
  or re-words an image part instead of refusing it), every permission `allow` (the sandbox is the
  boundary, §6), and the switches that stop start-up downloads
  (`OPENCODE_DISABLE_MODELS_FETCH`, `OPENCODE_DISABLE_LSP_DOWNLOAD` if the pinned version has
  them; C1 records which exist). These are **not** security controls: a repo's own
  `opencode.json` can override them, and the gateway is what holds the line. OpenCode
  1.19.6 still npm-installs `@opencode-ai/plugin` (~20 MB from `registry.npmjs.org`) at each
  start; no switch turns it off.
- The `coder-egress` service and the `coder_core` and `coder_out` networks. Compose's
  `up -d` starts it before anything has written its ACL files (on the first update, and
  on every later one, since `coder-runtime.sh` runs after `up -d`), so its entrypoint
  creates any missing ACL file as a **deny-all for the gateways' source range**, leaving
  the api's own address lookup able to go out; Squid always starts, and sandbox traffic is
  refused until the real ACL lands. Tested: a fresh ACL volume starts and refuses
  sandbox traffic.
- **The C1 slice of later waves, built only as far as the smoke needs, then hardened in
  place by C2 and C3:** the supervisor's create/delete primitives (the full container,
  gateway, network and disk shape of §3, behind a fixed `coder.smoke` command that
  removes everything when the smoke ends). The smoke outlives the api's 30 s supervisor
  timeout, so it is a **detached supervisor one-shot** like the perplexity job
  (`gateway.py`'s labeled container plus reaper): a start call that returns once the
  gateway and sandbox are running, and a status/result poll the api's job reads, the gateway with its sandbox-side allowlist, and
  `/api/coder/llm/v1` with token auth, the field allowlist, the one-model rule, the body
  caps and the **tool allowlist** (open-turn gating, holds and usage come in C3), plus a
  **stub `/api/coder/mcp`** that already serves C3's final tool list and schemas
  (`web_search`, `web_fetch`) but answers every call "not available yet", so the set the
  build-time recorder captures is the one C3 ships and C3 needs no re-record. Both coder routes
  get their outer fences in C1, not later: the `coder_core` peer check, and Caddy's 404
  for `/api/coder/llm*` and `/api/coder/mcp*` beside the existing `/api/jcode/llm*` rule
  (`deploy/Caddyfile`). C1 also lands the egress self-refusal the smoke checks: the
  public-address lookup through `coder-egress`, the fixed `coder.egress_acl` command and
  `coder-egress`'s ACL volume, with the owner-hostname suffixes written from `.env` at
  update time. The tool set is **recorded at build time, not on the box**, so no unchecked
  schema ever reaches the shared llama-server and C1 stays one PR: `scripts/coder-record-tools.sh`
  runs the pinned OpenCode binary (with the C1 config and the stub MCP server) against a
  fake OpenAI-compatible endpoint that only captures the request's `tools`, and the result
  is reviewed and checked in beside the version pin; a CI test fails if the pin changes
  without a re-recorded set. The box smoke then runs everything below, including the
  hostile-schema and skills-repo probes, against that set. The smoke's token is minted by the smoke route and revoked
  when it ends. **The memory reservation lands here too**, not in C2: the ledger's
  reservation-kind column, the reconcile and expiry skip, and residency's admission entry
  for a declared non-model size (§3 Memory budget), so the smoke route reserves 6.25 GB
  before `coder.smoke` and releases it after, and refuses to run if the charge is deferred;
  the orphan-delete half of the bookkeeping sweep (any `coder:<sid>` row with no running
  labeled container, at api start and every 10 minutes) also lands in C1, with a minimal
  read-only `coder.list` for it, so a smoke cut
  short by an api restart or an update cannot leave 6.25 GB charged forever;
  a 6 GB sandbox running `npm ci` beside Flash-Next must never be invisible to admission.
- `coder-smoke`, a scripted ACP driver in the image: it runs `opencode acp` against a
  fixture repo baked into the image, plays a fixed two-turn script, and writes every ACP
  frame plus its own checks as JSON lines to stdout, which the supervisor's result poll returns. It runs
  inside the sandbox, so its report is treated as untrusted data: shown, never acted on.
- `POST /api/debug/coder/smoke` (debug scope `coder.smoke`) starts it as a **job** (202,
  then `GET` the job until done, the same pattern as the debug API's other long runs, since
  the smoke takes many minutes and the tunnel drops a response after about 100 s) and
  reports:
  - the sandbox runs under gVisor, sits in `jbrain-coder.slice`, and `pids_limit` holds for
    processes inside it (under runsc, hitting it kills the sandbox rather than failing
    `fork`, so the smoke runs that probe last);
  - `gw` resolves and external names do not;
  - from inside the sandbox nothing answers on `db`, `api`, `supervisor`, the model
    servers, `coder_core` addresses, the network's host-side address, the host's LAN
    address on 80/443/8443/8444/8800/19180/19190/3053/53 over IPv4 and IPv6 (including
    link-local), or a LAN host; the gateway answers only its allowlist, refuses traversal
    attempts, and does not serve `/relay`, `/pty` or `/preview` on its sandbox side;
  - egress works, and `coder-egress`'s log shows only the git host and package registries;
  - every tool call parsed (count, failures); reasoning arrived as `agent_thought_chunk`;
    turn 2 hit the jcode slot's prefix cache (llama.cpp's reported cached tokens);
  - wall time per turn (the gVisor build timing was C0's);
  - what OpenCode does when a completion is held for 6 minutes (past the 5-minute default
    timeout some versions use), and when one fails (its retry behavior), using a fixed
    delay-and-fail hook on the smoke token only, since real holds arrive in C3;
  - the box's own public address and hostnames, and a port-forwarded LAN service, are
    refused through `coder-egress`;
  - a port-80 request to another Cloudflare-proxied name with the owner's hostname in
    `Host` is refused or arrives with its `Host` rewritten to the URL's host; a random subdomain of the preview base host is refused;
  - whether Cloudflare serves the owner's site to a domain-fronted request (another
    Cloudflare name in SNI, the owner's host in the `Host` header); if it does, that is
    written into §6 as a residual, since the SNI peek cannot see the header. The same
    residual covers a real ECH client under an outer name other than `cloudflare-ech.com`
    (Cloudflare picks the key by config id, not the outer name), which the smoke cannot send;
  - the egress gate's own failure modes (C1 review): `coder-egress` always starts denied, a
    deny that Squid will not reload stops Squid, and the IP-change window is one 60 s
    public-address tick (a lease that lapses to deny if the api stops renewing it is C2);
  - an IP-literal `CONNECT`, a `CONNECT` to a Cloudflare-proxied name carrying the
    owner's hostname in SNI, and an ECH ClientHello under the outer name, are all refused (no
    ECH-capable client is practical in the image, so the smoke sends a ClientHello carrying
    a GREASE ECH extension, which Squid's peek treats the same, and reports a real-client
    check as skipped);
  - the slice's CPU and I/O limits are in force (`systemctl show jbrain-coder.slice`);
  - a completion whose message carries any `image_url` part is refused by the coder route;
  - `coder-egress` refuses Squid cache-manager requests (`cache_object://…`);
  - a second run with a **hostile repo config** (a project `opencode.json` that sets another
    provider URL, enables sharing and adds an MCP server) shows what OpenCode does with it
    and that nothing beyond `coder-egress`'s public reach was possible;
  - whether the pinned OpenCode supports `session/load`.
  The recorded ACP frames are saved as C3's test fixtures.
- **Gate (owner decision, not automatic):** the smoke runs on each pooled-engine model the
  owner uses (Flash-Next and Qwen4 35B-A3B at least); if a model's tool-call failure rate is
  unacceptable, stop and decide with the owner (OpenCode configuration and prompting)
  before C2. The smoke's numbers are written into this plan.
- **Measured on the box (2026-12-07, Qwen4 35B-A3B Q8-engram on the Pooled engine, OpenCode
  1.19.6, `normal` variant, run after the box had been idle 2 minutes):** every check passed.
  - Fences: nothing else answered on the 361 address/port probes; no external name resolved
    inside; the box's own hostname (name, SNI, a random subdomain, `Host`), its public IP, an
    IP-literal `CONNECT`, the GREASE-ECH hello and the cache manager were all refused; a
    plain-HTTP owner `Host` arrived rewritten to the URL's host; a domain-fronted request
    (`www.cloudflare.com` SNI, the owner's host in `Host`) got 403, so that residual did not
    reproduce; the off-allowlist and path-trick requests got 404/400/405; `image_url` was
    refused (400). The sandbox ran under runsc in `jbrain-coder.slice` (CPU and IO weight
    20, 16 GiB cap) and the 1,024-pid limit held (runsc killed the fork bomb).
  - Model path: 6 completions; **5 tool calls (read 2, execute 2, edit 1), 0 failed**;
    reasoning streamed as `agent_thought_chunk`; a PNG read was followed by more work; the
    edit landed; `session/load` replayed both user turns. Turn 1 took 118 s, turn 2 181 s,
    of which almost all was a single 11,124-token reasoning completion. The prefix cache
    held across turns (cached 8,313 of 8,816 prompt tokens on the second call, rising to
    9,510 of 9,525).
  - Not yet run: the `hostile` repo-config variant, the held (6-minute) and failed
    completion hooks, and a model other than Qwen4. The first on-box attempt failed every
    model call because the gateway named the api `api`, which a runtime network attach does
    not register (fixed in #2003).
- **Gate decided (2026-12-07):** on these numbers the owner chose **Go** for C2. The
  `hostile` variant, the held and failed completion hooks and a second model stay open as
  checks to run on the box; they do not hold C2.

### C2 — sandbox lifecycle

*Shipped (2026-12-12; checked on the box: create cloned, stop kept the disk, delete left
nothing). Built as one wave across the supervisor (sessions, budget,
limits, disks), the gateway's `coder_core` listener, `coder-relay`, the api (migration,
routes, sweep, persona, debug routes) and deploy (`coder_secrets`, the reset, the build
label).*

- The **minimal relay and control path**, since the clone at create needs them: `coder-relay`
  with a one-shot command endpoint (the clone) and `/pty`, and the gateway's `coder_core`
  listener with the relay-secret check (a security path at 100%). The relay's ACP bridge,
  replay buffer and preview proxy come in C3, which adds a `coder.write` debug turn route
  (a job that drives one prompt and returns the translated events) and a debug preview
  probe, and whose sign-off checks that a default `vite`
  dev server (loopback only) is reachable through the gateway and relay preview path. The relay runs as the same user as
  model-written code, so anything can answer on port 7000: the `/pty` bridge is **not** a
  port of jcode's (`jcode_terminal.py` opens its upstream with `max_size=None`). The api
  side sets `max_size` 1 MiB and a bounded `max_queue`, caps open pty sockets per session
  at 4, and the gateway enforces the same frame cap and a per-session byte rate on every
  `coder_core` upgrade, so the limit holds even if the api's regresses. Tests cover an
  oversized frame and a flood, and the bridge is not excluded from coverage.

- Supervisor commands `coder.create`, `coder.stop`, `coder.delete`, `coder.list`,
  `coder.status` (state, disk used from the image's own `statfs`, no tree walk),
  `coder.set_budget`, `coder.set_limits` and `coder.delete_disk` (`coder.egress_acl`
  landed in C1), with security-path tests at 100%: malformed sid, secret, model or
  budget; a sid whose container label does not match; any extra field refused; nothing
  unlabeled is ever touched; a container is never started on a path that is not its
  image's mountpoint.
- Migration: `coder_sandboxes` (`sid` unique, `session_id` FK to the chat session, `state`,
  `repo_url`, `branch`, `model`, `model_token_hash`, `relay_generation`, `acp_session_id`,
  `turn_start_seq`, `turn_open_until`, `created_at`, `last_owner_activity_at`, `started_at`,
  `stopped_reason`),
  owner-scoped under RLS with its isolation test (the lookups that run before any owner is
  known, the model-token check, the sweep and the reattach, go through `SECURITY DEFINER`
  functions as `0068_pairing_codes.py` does); and the `CHECK (agent IN (…))` constraints
  on `app.agent_sessions` and `app.tasks` widened to admit `coder` (last widened by
  `0226_minecraft_dave.py`) and the run-log `kind` CHECK widened for the Coder run kind
  (`agent/runlog.py`; C3's reapers skip it), each with a downgrade. (The ledger's
  reservation-kind column already landed in C1.)
- The `coder` persona: registered as **not runnable by `AgentLoop`** (the turn route sends
  it to the Coder runner), **KB-blind** (no domain scopes; create refuses any), excluded
  from sub-agent spawning and from history replay into jerv.
- api: `jbrain/coder/` with the supervisor client, routes to create / list / stop / delete,
  the live cap, the one-model rule, the memory-budget setting, the clone at create (the
  relay's one-shot `git clone` over https through the gateway's proxy), and the bookkeeping
  sweep (§3).
- `reset-inner.sh` removes every coder sandbox, gateway, network and disk (§3
  Bookkeeping), with a test in the existing reset harness.
- Compose: the api-only `coder_secrets` volume holding the relay-secret key (§3 step 3),
  mounted by no other service, with a test over the rendered compose file that only `api`
  mounts it.
- Debug API: `GET /api/debug/coder/sandboxes` (`coder.read`), and create, stop and delete
  under a new `coder.write` scope, run as jobs (202, then poll), so C2 can be signed off on
  the box before the PWA exists in C4; documented in `DEBUG_ACCESS.md`.

### C2b — per-session network modes

*Shipped (2026-12-12; checked on the box from inside a sandbox: Off refused GitHub, PyPI and
example.com and its fetch tool failed; Code reached GitHub and PyPI and refused example.com;
Web reached all three; an Off create cloned and started; widening and narrowing applied at
once; two live sessions, Off and Web, probed side by side each got only their own mode; a
narrowing from Web to Off cut a download in flight (one tunnel cut, the stream closed at
once); and an Off session created on the address a Web session had just freed was refused
everywhere). Built as one wave across `coder-egress` (a rendered `modes.conf`
included inside the gate, written by `coder.egress_acl`'s `modes` list), the supervisor
(`coder_netmode`: the table the api pushes, re-rendered from docker's live gateways and
pushed before each gateway starts), the gateway (`POST /egress/cut`), the image (OpenCode's
plugin installed at build and seeded by the relay), and the api (migration, PATCH and debug
twin, the Code host list setting, the MCP refusals, the sweep's re-push). The PWA control
is C4. A supervisor that restarts holds no table, but
`coder-egress` keeps the last `modes.conf` it took on the `coder_egress_acl` volume (`init`
keeps it), so each session keeps its last mode until the next push. That is the api's (a
create pushes first, as do a PATCH and every sweep, whether or not the sweep's supervisor
list succeeded), unless a smoke's gateway starts first: its push renders every session from
the empty table, so Off, until the api's. The supervisor keeps a table only once
`coder-egress` took it.*

The owner asked (2026-12-12) for network allowances he can toggle per session. Today every
session reaches any public site on 80/443 through `coder-egress`, minus §3's refusals.

- **Modes**, stored on `app.coder_sandboxes` (`network_mode`, CHECK `off`/`code`/`web`,
  default `code`, plus `extra_hosts`) and chosen at create, changeable while the session runs:
  - **Off**: nothing the sandbox asks for leaves the box. The model path and the relay are
    unaffected (the gateway reaches the api over `coder_core`, never through
    `coder-egress`). OpenCode npm-installs `@opencode-ai/plugin` on every start (C1), so C2b
    first moves that into the image (or a cache on the session disk filled at create in a
    wider mode); a cold start in Off is on the sign-off.
  - **Code**: a fixed, owner-editable host list (Settings, default: GitHub's git, codeload
    and object hosts, PyPI, npm, crates.io, the Go proxy, and since 2026-12-13 Debian's
    mirror for the session's own `sudo apt-get`), plus per-session `extra_hosts`.
    A Code session's list always carries its repo URL's host too, so a later `git fetch`
    or `pull` works (and `web_fetch` may read it), whatever the owner's list says.
  - **The clone**: the create's `git clone` leaves through `coder-egress` like everything
    else, so while it runs a session also reaches its repo URL's host in every mode; an
    **Off** session is rendered as Code with that one host (no mode word of its own in the
    supervisor or `coder-acl`). When the clone returns, success or failure, the lists are
    pushed without it and, since that narrows an Off session, its gateway's tunnels are cut
    (a push that fails there stops the session rather than leave the allowance listed).
  - **Web**: any public site, as today. §3's refusals hold in every mode; a mode only ever
    narrows what `coder-egress` already allows.
- **Two enforcement points, because two paths leave the box for a session:**
  - **The sandbox's own traffic**, in `coder-egress`, outside the sandbox: each gateway
    dials it from a fixed `coder_core` address (`pick_core_ip`, no NAT; the gateway holds no
    capabilities, so it cannot spoof another), and the ACL file `coder.egress_acl` writes
    gains one `src` list per mode plus a `dstdomain` and SNI-peek allowlist for **Code**. A
    gateway in no list is denied, and every list sits **inside** the existing gate (the
    deny-all while the box's public address is unknown still wins). The C1 smoke gateway is
    given its own list. **The lists are rebuilt from the rows** (every session not
    stopped, plus live smokes) and pushed **before** a new gateway starts, since
    `pick_core_ip` reuses the lowest free address and a stale entry left by a failed stop or
    a reboot must never hand a new session an old one's reach; the sweep re-pushes them.
  - **The MCP tools**, in `/api/coder/mcp`: `web_fetch` leaves from the api, so `coder-egress`
    cannot tell which session asked, and `web_search` leaves through SearXNG. So in **Off**
    both are refused, and in **Code** `web_fetch` takes only hosts on the session's list and
    `web_search` is refused (a query is itself data leaving).
- **A narrowing change cuts open tunnels**: a reconfigure leaves an established `CONNECT`
  alone, so the gateway drops its open `:3128` connections (a fixed core-side route behind
  the relay secret). That relies on the gateway, which is our code outside the sandbox; as a
  backstop that does not, `coder-egress` caps a tunnel's life (`client_lifetime`, an hour by default), so even a gateway that ignored the cut
  holds a wider reach for at most that long. A narrowing also races Squid's reload: `squid -k
  reconfigure` returns before the new lists are live, so a `CONNECT` checked in between passes
  under the old ones. The cut therefore also has the gateway refuse new `:3128` connections
  for 5 s, and the api cuts again about 6 s later (in the background, logged). The residual is
  a reload slower than that window (about 11 s, the first hold, the second cut and its hold):
  a tunnel opened under the old lists after that lives until `client_lifetime`. Every
  narrowing cuts, whether the session is running or still creating, once its gateway has an
  address (before that there is nothing open to cut, and the pushed lists already narrow).
  Narrowing a session while its clone runs can end the clone, which then stops the session.
- **What Code mode is not**: a fence against data leaving. GitHub serves arbitrary content,
  and the registries sit on shared CDNs where an SNI check can be fronted, so Code narrows
  reach; only **Off** contains data. §6's residuals say so per mode.
- API: `PATCH /api/coder/sessions/{sid}` `{network_mode, extra_hosts?}`, the debug twin
  under `coder.write`, and the create field. The PWA control lands with C4.
- Tests: per-mode ACL rendering, the src lists rebuilt from rows (stale address dropped,
  smoke listed), the gate still winning, the MCP refusals per mode (100% on the renderer and
  the MCP route), the narrowing cut, the CHECK and RLS on the new columns.
- **On-box sign-off**: in **Off** a cold start works, the create's clone works (through its
  repo's host alone) but a later `git fetch` and `https://example.com` fail, `web_fetch` is
  refused and the model still answers; in **Code** a clone works and `https://example.com` is refused by
  both paths; in **Web** both work; a narrowing change ends a download already in progress;
  two sessions in different modes each get only their own; a new session on a reused gateway
  address gets only its own mode.

### C3 — the bridge

*Shipped (2026-12-12; checked on the box: a debug turn read the cloned repo and answered,
with its tool calls translated. The first try failed in `session/new` because the sandbox
sent OpenCode's own loopback calls to the proxy; `NO_PROXY` now covers loopback, and an
interrupted turn's result names its reason). The PWA screen is C4. Where it lives: the
relay's ACP bridge (`/relay`: the client's first message is
`{"after": N}`, N a relay sequence or -1 for "from now"; the relay answers a `hello` naming
its first and next sequence and the agent's generation, then binary frames of an 8-byte
sequence and a 1-byte kind before each line; the newest client wins) and preview proxy
(`/preview/<port>/…`, GET/HEAD/POST, 1 MiB bodies, no chunked uploads; preview WebSockets
are C4's) in `deploy/coder/relay`; the gateway's holds, `/relay` caps (two sockets, 8 MiB
frames, byte and frame rates) and `/preview` in `deploy/coder/gateway`; the ACP client
(`jbrain.coder.acp_client`), translator (`acp_translate`) and runner (`runner`), the `/chat`
hand-off, the model route's holds, budget and in-flight count, the MCP tools
(`web_tools`), and the debug turn and preview probe in the api. The proxy core both code
routes share is `jbrain/llm/code_proxy.py`. Decisions this wave took where the plan was
open, and what it does differently:*

- *The turn's budget is two owner settings, `coder_turn_max_completions` (200) and
  `coder_turn_max_minutes` (60, time held for an update not counted); past either the turn is
  canceled over ACP and its completions aborted from the api side. A completion is charged
  when the model starts answering it (a 2xx from the engine), so a `busy` hold the gateway
  retries costs nothing and one the sandbox abandons mid-stream still counts. After a turn the
  after-window (OpenCode's title call) admits at most 4 completions for 2 minutes, bounded in
  the api's memory whether or not the row's close was written (a failed close is logged); a
  normal end leaves its streams to finish there, and only a Stop, cap, budget or error aborts
  them. `GET /api/coder/llm/inflight` (the update's wait) is a bare count answered to a
  loopback peer only (404 to anyone else, Caddy 404s it from outside): the update runs
  `local-llm-unload --wait-for-coder` inside the api container (`compose exec`), so no other
  container, a sandbox gateway included, can read it.*
- *A turn's prompt request id is `prompt-<turn_start_seq>`, so a reattached runner waits for
  the same answer the first process asked for. The owner's message is stored when the turn
  starts (the process that ends it may be a later one), the answer when it ends. The turn is
  opened with the after-window alone (`turn_open_until` = now + 2 min) and granted its minutes
  only once the prompt is sent, so a reattach reads what is left from the row
  (`turn_open_until` − 2 min − now): none means the prompt was never sent or the minutes are
  spent, and the turn is closed (`interrupted`) instead of waited on; otherwise the reattached
  turn gets only those minutes. Its completion count starts again from zero (not persisted:
  only an owner's update restarts the api). Two owner messages at once start one turn (the
  second is refused 409: the session is claimed with no await after the checks), and a
  session being opened counts toward the live-turn limit. The ACP session this process
  initialized is keyed by the relay secret's generation, the relay's per-process `boot`
  nonce (the relay's hello now carries it; the agent generation restarts at 1 with the
  relay) and the agent generation, and is forgotten when a turn ends interrupted or in
  error. An unanswered `session/resume` falls back like a refused one (load, else new). The
  Coder sweep does nothing until `boot` has looked for live turns.*
- *The update hold is the supervisor's `GET /update/status` polled every 5 s; until `boot`
  has looked for live turns, every session completion is held `reattach`.*
- *A turn on a stopped session is refused (409, "start it again first", naming the start
  route); starting the sandbox from a turn is C4's.*
- *"Resumed with a summary" reaches the PWA as a text note at the head of the answer.*
- *A diff reaches the PWA as a `tool_view` with view `diff` (`path`, unified `diff` text,
  `added`, `removed`, `truncated`, or `too_large` and a `note`). `difflib` has inputs that run
  for minutes and a thread cannot be killed, so each diff runs in its own short-lived child
  process (`jbrain.coder.diff_worker`, run with `-I`), killed at its 2 s budget, at most 4 at
  once across the api, 8 per update and 200 per turn; any other edit gets the too-large note,
  whose changed-line count is taken inline only when both sides are under 1 MiB (else just
  "too large to show"); the plan is a new `plan`
  event and a relabeled tool call a new `tool_call_patch` event. The frontend's types know
  them; C4 renders them.*
- *`web_fetch` is a small fetcher of its own (`web_tools.CoderFetcher`) rather than a flag on
  jerv's `WebFetcher`, reusing only its pure text helpers: it has no PDF branch to disable
  and no other tier to forget. Its transport is an `httpx` proxy transport to
  `coder-egress:3128`, and coder-egress now admits the api through the gate while `open`
  (`coder-acl` writes the api's address into the gate with the gateways'), after every
  refusal; while the gate is shut the api still reaches only the lookup, by SNI too.
  Extraction runs in a worker thread under a 10 s budget, at most two at once: a thread past
  its budget keeps its slot until it ends, so a third fetch is refused rather than queued.
  The fetcher asks for `identity`, reads raw bytes and decodes at most one gzip or deflate
  layer itself under the 1 MiB cap (raw bytes capped too), refusing any other
  `Content-Encoding` (a stacked `gzip, gzip, gzip` bomb is never inflated); the debug preview
  probe reads its body the same way. `find` is a literal substring only: Coder's `web_fetch`
  has no `regex` argument (removed from `mcp_tools.json` and the recorded tool set together),
  so no pattern can backtrack in an extraction slot.*
- *`web_search` and `web_fetch` are each capped 100 a day per session and 300 a day across
  Coder, in memory (an api restart forgets the counts).*
- *The update's inline unload waits for Coder completions only when asked
  (`local-llm-unload --wait-for-coder`, used by the update's pooled-engine release while the
  api is up), so an engine switch's bounded unload is never spent waiting. That release runs
  in the running api (`local_engine_unload_for_update` in `deploy/local-engine.sh`); an old
  api image's CLI has no such flag (argparse exits 2) and a down api fails the exec, so on any
  failure the plain unload runs from a one-off container as before.*
- *The api's ACP socket holds at most 2 unread 8 MiB frames (`max_queue`); a line with more
  than 65,536 JSON objects and arrays is dropped unparsed (a dense line of `{}` would become
  millions of dicts; a diff's text is strings), as is one nested past the parser's depth. The
  relay's hello must come within 30 s, and text frames after it count toward the turn's caps.
  Past a cap, answers to requests (lines under 64 KiB) and the relay's exit are still
  dispatched, so a cancel after a cap is answered rather than waited out. The relay starts its
  agent once however many clients arrive together (a shared, shielded start), and the newest
  client wins in the order clients said where to resume.*
- *Not done as written: the "runner refactor first" did not extract jerv's turn driver from
  the `/chat` handler. The shared machinery (`_LiveTurn`, the run bus, the run log, the
  transcript) was already outside it, and the Coder runner is built on that alone, so jerv's
  handler is untouched and keeps the wall and speech calls; the test that a Coder turn with
  `brain_llm_stream` on emits no brain events runs a real runner through `/chat`. C1's
  recorded ACP frames are not in the repository, so the translator's tests use fixtures
  written from the ACP schema.*

- The rest of `coder-relay` (§3 step 6: the ACP bridge, the replay buffer, the preview
  proxy) and of the gateway (§3 step 5: holds, queues, caps), each tested in CI against a
  fake agent process, the gateway's allowlist, traversal refusals and header scrubbing at
  100%.
- **The wall stays jerv's:** today the `/chat` handler sends the prompt and the answer to
  the in-home wall display (`brain_emit("llm_input"/"llm_output")`, `brain_text_enabled`),
  which shows them and can speak them through `tts-stt`. Those stay in jerv's handler, not
  the shared driver, so sandbox-steered text never reaches the wall or the speech sidecar;
  C3 tests that a Coder turn with `brain_llm_stream` on emits no brain events.
- **Runner refactor first:** extract the turn driver behind an interface from the `/chat`
  handler, with jerv's behavior unchanged and its existing tests green, then add the Coder
  runner on it with its own turn budget.
- The ACP client: the capabilities and refusals of §3 step 7 (security-path tests at 100%);
  every frame schema-validated and refused above 8 MiB; diff and terminal content **cut down
  in translation** (a diff to its changed hunks, at most 256 KiB; terminal output to its
  last 64 KiB), never rejected for size. Hunks are computed off the event loop with a time
  budget, and only when each side is under 1 MiB; a larger edit shows "N lines changed, too
  large to show", so a crafted diff cannot stall the api; **per-turn caps** of 20,000 frames, 48 MiB raw and
  8 MiB translated, after which the turn is canceled and marked truncated; unknown update
  kinds logged and skipped, never forwarded raw.
- **Survives an api restart:** each turn records the relay sequence it started at
  (`turn_start_seq`), taken **after** any load or resume response, so a history replay is
  never part of a turn. On api start the runner reconnects to every session whose run was
  live, replays the relay from `turn_start_seq` into a **fresh accumulator** (the relay holds
  more than twice the per-turn raw cap, so the whole turn is there), and continues under a
  new run id that the PWA's existing `live-run` lookup finds; the old run is closed as
  "resumed". If the sandbox died meanwhile, the turn is closed as "interrupted" with what
  was replayed. Two existing behaviors would defeat this and change for Coder turns:
  - the api's shutdown cancels every entry in `live_turns`; a Coder turn gets its own
    shutdown path that stops only the local task (no ACP `session/cancel`, no run close, no
    change to `turn_open_until`), with a test that a lifespan shutdown leaves the ACP turn
    running;
  - the boot-time and periodic stranded-run reapers would mark the run failed (the periodic
    one after about an hour, while a held turn can last hours); Coder runs carry their own
    run kind that both reapers skip, and the Coder sweep closes any Coder run whose
    sandbox is gone.
- The ACP → chat-event translator (§7), tested on C1's recorded frames.
- `/api/coder/llm/v1/*` per §3 step 8, with the grok planner/executor aliases dropped for
  this route. The proxy core it shares with jcode (residency, the swap lock, the slot fit,
  the Flash-Next remap, role effort) **moves out of `api/jcode_llm.py` into a neutral
  module** (`jbrain/llm/code_proxy.py`) that both import, so C5 can delete jcode's thin
  layer without breaking Coder.
- `/api/coder/mcp` (streamable HTTP):
  - `web_search` on the box's SearXNG with per-session (100/day) and Coder-wide (300/day)
    caps;
  - `web_fetch` on **its own fetcher instance**: the direct tier only, its HTML extraction
    run in a worker thread with a wall-time budget and a 1 MiB body cap (today's
    `_extract_html` runs on the event loop at up to 5 MB, so pathological HTML would stall
    every api stream; C3 tests a slow extraction does not block a concurrent request), sent **through
    `coder-egress`** (so the sandbox has one egress path and one log), ports 80/443 only.
    Today's fetcher pins its own transport (`netguard.PinnedTransport`, which by design
    takes no proxy, and httpx ignores proxy variables when a transport is passed), so the
    Coder instance gets a transport that can only dial `coder-egress:3128`, set in its
    constructor and used on every path including redirect hops; C3 tests that it refuses the
    owner's hostnames and the box's public address, and fails on every path while
    `coder-egress` is down;
    it takes **HTML and plain text only**: the media type is parsed exactly (`text/html` or
    `text/plain`, nothing else), and the fetcher gets a constructor flag that disables its
    PDF branch on every path, because today it hands a body to PyMuPDF, inside the api
    process, whenever "pdf" appears anywhere in `Content-Type`; C3 tests `text/html; x=pdf`
    and `text/plain-pdf` bodies that start with `%PDF-`,
    **no reader, byparr or Tavily** (no paid calls, no URLs sent to a third party, no load
    on jerv's renderers), and no writes to the learned per-host routing jerv uses; capped
    like search;
  - **no `ocr` in v1**: it would feed sandbox-written image bytes to the shared `rapidocr`
    sidecar, an OpenCV decoder on `internal` beside `db` (jcode's bridge offers it today; a
    hardened, separately-networked OCR instance is an open question, §9).
- Resume: the runner prefers ACP `session/resume`, which OpenCode advertises and which
  restores a session **without** replaying it. Only when resume is not advertised does it
  use `session/load`, and then it consumes the replayed history (`user_message_chunk` and
  the replayed agent updates) outside any turn, never re-emitting it, under the same frame
  and byte caps as a turn plus a 60-second limit; past any of them it abandons the load and
  takes the fresh-session path below. Either
  way it passes the session's original `cwd`, `/home/coder/work`, which OpenCode requires.
  If neither works, the turn opens a fresh ACP session whose first prompt carries the last
  turns of the stored transcript, and the PWA shows "Resumed with a summary".
- Permission requests are answered `allow`; any that arrive are logged so a config gap shows.

### C4 — the PWA

*Landed ahead of the screens (2026-12-12): `POST /api/coder/sessions/{sid}/start` (owner,
202, and its debug twin under `coder.write`) starts a `stopped` session again on its disk:
create's fast refusals, plus 409 for any other state and for a model the pooled engine no
longer serves (never switched silently); a fresh model token, the relay secret of the
generation its stop bumped, the sid's lock and the mode push before the gateway, and no
clone. The start resets `started_at` and the owner's activity, so the sweep's create
timeout and idle clock run from it. `GET /api/coder/sessions/{sid}` and the list rows carry
`hold`: `{reason: update|busy|reattach, since}` or null, from the runner's memory, for a
session with a live turn. `busy` is known because the model route tells the runner each time
it answers `503 X-Coder-Hold: busy`; it ends when a completion starts, or 15 s after the
last one (the gateway retries every 5 s).*

*The screens, first PR (2026-12-12): the owner picked mock A, "Own screen, two tabs"
(`../mocks/coder-session/a-own-screen.html`), and DESIGN.md "Coder — sessions in a sandbox"
records what was built. A **Coder** launcher tile (beside jcode's Code tile) opens the list
(Today / Older, state, network badge, Start again, polling while a row moves) and the
new-session sheet (https repo, branch, the model read-only, Off / Code / Web, the residual
line, refusals shown verbatim); a session is its own overlay with the network chip (PATCH),
⋯ Stop and Delete…, and tabs Chat | Terminal | Preview. Chat is `AgentTranscript` on a
targeted-only `coder` mode of `useFullBrain` under the one omnibox without its mode row; it
renders the `plan` card (read-only), `tool_call_patch` in place, the `diff` view in its edit
step, `coder.<kind>` labels grouped by kind, the hold line from `hold`, the host beside an
agent-written link, and a stopped session's Start again. Terminal is jcode's xterm glue,
generalized (URL and resize-frame shape), on `/pty`. A stored turn keeps its plan (the
`plan` column on `app.agent_turns`) and every file's diff of an edit (`diffs` on the step),
so a reopened chat shows both as they were live. OpenCode's ACP (1.19.6) sends no `plan`
update and no diff for a whole-file `write`, so the translator reads both from those tools'
own input: a finished `todowrite` becomes the plan card, and a `write` shows the file it wrote
(as all added, since no old text is sent). C4 still owes: the Preview's live-reload
WebSockets (below); **Download changes** (a disabled
menu item); **External LLM in Settings**; **chat share links** for a Coder transcript and
the share renderer for the new events; starting a
**lost** session again (the api starts only `stopped`); and the on-box sign-off.*

- Mocks first, under `../mocks/coder-session/`, per `../reference/DESIGN.md`.
- A **Coder** entry in the new-chat flow: repo URL, branch, model (from the proxy's list;
  the model a live session already holds is preselected and the others disabled, with the
  reason). Coder sessions sit in the Chats list with a code glyph and the sandbox state
  (running, stopped, starting, lost).
- **Hold state is visible:** while a completion is held, the turn shows why, from the
  hold reason the api already knows (`update`: "waiting for the box update to finish",
  `busy`: "waiting for the model", `reattach`: "reconnecting"), with how long it has
  waited, so a held turn never looks hung.
- **Getting code out (v1):** a "Download changes" action returns the session's work as a
  `git bundle` and a plain patch against the cloned commit, made by the relay with fixed
  arguments, capped at 50 MiB, served as an attachment (`application/octet-stream`,
  `Content-Disposition: attachment`, never rendered). The owner applies or pushes it from
  his own machine; push from the box stays §9.
- **External LLM moves to Settings here, not in C5:** its token management
  (`ExternalSessionScreen`, today only on the jcode screen) and the model selector that
  reads `settings.jcode_model` move into Settings, and `/api/jcode/external` keeps working;
  the sign-off checks the owner can list, disable and delete those tokens from Settings.
- The session screen is `FullBrainSurface` on the translated stream, plus: the **diff
  view** (a `tool_view` with a diff payload, rendered with the existing code-block renderer
  and added/removed line marks), the **plan card** (the new `plan` event, §7), and
  **Terminal** and **Preview** tabs. Terminal is the existing xterm wired through the
  gateway to `/pty`. Preview moves the jcode host-preview scheme (an unguessable slug under
  the box's own tunnel, rotate-on-revoke) into the api and dials the gateway's
  `/preview/<port>`. The Coder preview gets its **own host label**
  (`<slug>-coder.<JCODE_PREVIEW_BASE_HOST>`, still under the egress suffix refusal) and its
  own path prefix, because the preview site maps every `<slug>-preview` host to
  `/__jcode_preview` (`proxy-preview-conf.sh`) and a host is the only thing Caddy can route
  on; both are served until C5, which removes jcode's. They are added together to the
  api, `SameSiteGuard`'s preview exemption (`same_site.py`), the Caddyfile's internal 404
  and the preview site config (`deploy/proxy-preview-conf.sh`, still keyed on the `.env`
  key `JCODE_PREVIEW_BASE_HOST`, which **keeps its name** after C5 because GrowBot's
  away-from-home site reads it too);
  `jcode_preview.py`'s tests are carried over, but not its WebSocket bridge as written
  (`max_size=None`, `# pragma: no cover`): the preview's live-reload sockets get
  `max_size` 4 MiB, a bounded `max_queue`, at most 8 open per session, and the gateway's
  frame cap and byte rate from C2, with oversized-frame and flood tests in coverage. The preview runs sandbox-written JavaScript in
  the owner's browser, and the sandbox can read its own preview host, so it is hardened
  beyond jcode's:
  - it is **off until the owner turns it on** for a session, and off again at stop;
  - it is **frame-only**: the api answers 404 to any preview request whose
    `Sec-Fetch-Dest` is `document` (or that is a navigation without `Sec-Fetch-Dest`),
    allowing only `iframe` and subresource loads, because a partitioned cookie is still
    sent when the owner opens a preview link directly from the main-domain PWA (same site,
    same partition); C4 tests this from both the main-domain PWA and the owner-tunnel
    origin;
  - it is **tied to the owner**, not just to the slug: turning it on mints a one-time token
    the PWA exchanges for an HttpOnly `__Host-` cookie on the preview origin, which the api
    checks on every request and strips before forwarding; a request without it gets 404,
    so the page is not public on the owner's domain. There are **no preview share links in
    v1** (a recipient would open the page full-screen, outside the frame and its banner);
  - the cookie is `Secure; HttpOnly; SameSite=None; Partitioned`, because the PWA (for
    example on the owner tunnel's own origin) frames the preview cross-site, where an
    unpartitioned third-party cookie is blocked; C4 tests it from the owner-tunnel origin.
    There is **no top-level fallback**: where a browser refuses the cookie, the Preview tab
    says so and offers nothing else, since a full-screen sandbox page on the owner's domain
    would lose the frame's restrictions and the banner;
  - every preview response also carries `Content-Security-Policy: sandbox allow-scripts
    allow-same-origin allow-forms`, so the restrictions hold even if the page is ever opened
    on its own, and `Set-Cookie` from the sandbox is dropped (as `jcode_preview.py` does);
  - a request carrying `Service-Worker: script` gets 404, so preview script cannot install a
    service worker that would answer later requests without the api's CSP; turning the
    preview on or off sends `Clear-Site-Data: "storage"`;
  - the api's preview proxy streams responses without decoding them, capped at 32 MiB
    (jcode's reads the whole decoded body into memory), and asks upstream for
    `Accept-Encoding: identity`, so a compressing dev server still renders (tested with a
    gzip-by-default upstream);
  - `Origin` and `Host` are rewritten towards the sandbox (`localhost:<port>`), on top of
    the headers the gateway strips;
  - only an **allowlist of response headers** passes back (`Content-Type`,
    `Content-Length`, `Vary`, and a `Location` validated to stay on the preview host), and
    the api sets `Cache-Control: private, no-store` and `CDN-Cache-Control: no-store` on
    every preview response, its own 404s and the cookie exchange included, because the
    previews are served through Cloudflare, whose edge would otherwise cache a static-looking
    file (`.js`, `.svg`) by URL alone and serve it to anyone without the cookie; C4 tests the
    headers, and the on-box sign-off checks that a cookieless second request for a fetched
    `.js` gets 404; because the preview host shares the owner's
    registrable domain, where a sandbox's `Clear-Site-Data: "cookies"` would log the owner
    out and `Report-To`/`NEL` would send reports off the box; tests prove those four and
    `Alt-Svc` are dropped;
  - the api replaces any upstream CSP with its own (`default-src 'self'`, `script-src` and
    `style-src` `'self' 'unsafe-inline'` because dev servers such as Vite inject inline
    scripts and styles, `connect-src 'self'` plus the preview's own `wss:`, `img-src 'self'
    data:`, `form-action 'self'`, `frame-ancestors` the PWA only; the leak protection is in
    `connect-src`, `img-src` and `form-action`, which inline script does not loosen) and sets `Referrer-Policy: no-referrer`;
  - the PWA's iframe sandbox drops `allow-modals`, `allow-popups`,
    `allow-popups-to-escape-sandbox` and `allow-downloads`;
  - a persistent banner over it reads "Untrusted page from the sandbox", and preview-host
    links in the chat are labeled "sandbox".
- **The Preview tab, built 2027-01-02** (`jbrain/coder/preview.py`, `PreviewPane`; mock
  `../mocks/coder-preview/a-split.html`, direction A: the page on the split's top half like
  Desktop, with a Full height toggle). It follows the list above, and differs in these places:
  - **A fresh host each time it is turned on.** The slug is minted per turn-on (another port
    or a return to the tab turns it on again), not per session, so each preview is a new
    origin with nothing stored and an old host answers nothing; `Clear-Site-Data: "storage"`
    is still sent with the sign-in. State is in the api process, as the desktop's tickets are:
    an api restart turns every preview off.
  - **The sign-in** is a 60 s one-time token in the framed URL
    (`/.jbrain-preview/enter?t=…` on the preview host), answered with the `__Host-` cookie and
    a 303 to `/`. The cookie is bound to the minting session, re-checked every 30 s with its
    device, along with the sandbox still running; a failed check turns the preview off.
  - **`frame-ancestors`** is the exact PWA origin that turned it on (its `Origin`, which must
    be https), not a list of the box's names.
  - **`Content-Encoding` passes back** with the raw body: a dev server that ignores `identity`
    still renders, and only the browser ever inflates it. `Range` is forwarded for media.
  - **The ports offered** are the ones something answers on now (a HEAD to each of
    5173-5199 through the gateway; its and the relay's own refusals, 400/401/403/429/502,
    count as nothing serving).
  - **At most six gateway connections per session** for the preview, probes and page loads
    alike, each held until its answer is sent: the gateway closes a core connection past its
    16 with no answer, and the relay, terminal and desktop sockets hold some of those. A
    streamed answer is also cut once the preview is off or after 120 s.
  - **The frame is told** when it cannot have the page: a framed load that arrives without
    the cookie just after the sign-in says the browser refused it, and one on a preview that
    is off says so, in fixed words with no script. Anything else is a bare 404.
  - **`Cross-Origin-Resource-Policy: same-origin`** on every answer, so no other page (a
    same-site one included) can load a preview file as a subresource.
  - **No entry in the Caddyfile's internal 404:** the app sites send only `/api/*` and `/s/*`
    to the api, so `/__coder_preview/` never reaches it from there; the route also requires
    the ingress name only the wildcard site stamps. Turning the preview **off** sends no
    `Clear-Site-Data` (that request goes to the owner's origin); the off host is never used
    again.
  - **Not built yet:** the preview's live-reload WebSockets (the plan's 4 MiB `max_size`,
    bounded queue, 8 per session, the gateway's frame cap and byte rate). A Vite page renders
    and Reload refreshes it; its hot reload logs that its socket failed. The gateway and relay
    need a `/preview` WebSocket route first. Preview-host links in the chat are not labeled
    *sandbox*: the agent never learns the host (it is minted by the api), so its links read
    `localhost:<port>`, which `LinkHostContext` already shows beside them.
  - The on-box sign-off (a cookieless second request for a fetched `.js` gets 404 through
    Cloudflare) is still to run.
- Stop and Delete in the session's menu; the context meter fed from the proxy's usage.
- A link the agent writes is shown with its host beside it, so a convincing https link
  cannot pass as a box link.
- The new-session sheet states the residual (§6) in one line: don't paste secrets here.
- Chat share links work for the transcript, and `TranscriptAccumulator` and the share
  renderer handle the new events. Neither jcode's guest terminal share nor its preview share
  is carried over in v1.

### C6 — an optional desktop

The owner asked (2026-12-12) for a very light GUI in the sandbox with Chrome that an agent
can drive, and agreed the agent's own tools are fine in place of JControl.

C6 is built in two waves. **C6a** is everything that needs no owner-visible switch: the
desktop image, its launcher and MCP server, and an on-box probe, so it can land beside C4
without touching the PWA, the session routes or the runner. **C6b** is the rest of this
section: the per-session switch (create, restart onto the same disk, the ledger and CPU
charge), OpenCode's config entry for the MCP server and the per-session tool allowlist,
image parts through the coder route with the throwaway re-encode, the relay's `/vnc` and
the gateway's proxy for it, the viewer's own host, and the PWA control. The bullets below
are the whole of C6; C6a's own list follows them.

- **Per-session switch** (`desktop`, off by default, chosen at create). When on, the sandbox
  also runs a virtual X display (Xvfb), a minimal window manager and Chromium
  (`--disable-dev-shm-usage`, or a larger `/dev/shm` tmpfs, since the root is read-only), and
  a VNC server bound to the sandbox's loopback only. Its memory limit and ledger charge grow
  by the measured desktop cost (estimated 1 GB; C6's probe measures it) and its CPU share by
  one core. Turning it on later re-creates the session's containers on the same disk (fresh
  secrets), since a running runsc container's limits are not changed live.
- **The agent's tools**: `screenshot`, `click`, `drag`, `scroll`, `type`, `key`, served to
  OpenCode by a small MCP server inside the sandbox (`xdotool` and an X screenshot), so no
  tool call leaves the sandbox. They are added to §3's recorded tool allowlist, which is
  then per session (with or without the desktop), and C6 records them on the box.
- **Images reach the model, which §3 and §6 forbid today**, so C6 changes that rule
  deliberately and only for this: a screenshot is an inline image part, never a URL; the
  coder route accepts it only from a desktop session, only PNG, under a size and dimension
  cap, and **re-encodes it in a throwaway, network-less container** before llama-server
  decodes it (the plan already refuses to parse sandbox images in the api or a shared
  sidecar). Every other image part stays refused, and OpenCode's `modalities.input` gains
  `image` only for desktop sessions (attachments part 2, later, opened this path to every
  session: see "Attachments"). §3 step 8 and §6's "Model servers" row are rewritten in
  the same PR. It needs a vision model: the switch is refused, with the reason, while the
  active Coder model has none, and the ledger charges the vision projector's memory.
- **The owner's view**: the relay gains `/vnc` (the loopback VNC port as a WebSocket), and
  the gateway proxies it behind the relay secret with `/pty`'s byte and frame caps. The
  viewer is noVNC parsing a stream from a hostile sandbox, so like the preview it is served
  from its **own unguessable host**, never the PWA's origin, with clipboard from the sandbox
  (ServerCutText) off; view-only unless the owner takes control. §6's "The owner's PWA" row
  gains it. (As built, an opaque-origin frame on the app's host stands in for the own host;
  see C6b's progress below.)
- **Chromium under gVisor**: C6's probe first tries Chromium's own sandbox inside gVisor.
  Only if that cannot run does it fall back to `--no-sandbox`, with gVisor as the boundary,
  and the plan records which.
- **Browsing is a network question, not a desktop one**: Chromium reaches only what the
  session's network mode allows (local dev servers always). **Web** is the owner's separate
  choice (C2b), because pages are untrusted text the agent reads and may try to steer it.
- C6a runs beside C4; C6b starts after C4 (it needs the Coder screen). Neither waits
  for C5's soak.
- **On-box sign-off**: the desktop starts with the switch; the agent opens a page on a local
  dev server and clicks through it; the owner watches it from the viewer's host; a
  malformed or oversize screenshot is refused before the model; memory stays inside the
  raised limit; the VNC port is unreachable from the gateway's other routes and from the LAN.

#### C6a — the desktop image and its probe

*Built (2026-12-12); its on-box probe run is the sign-off.*

- **A separate image**, `jbrain2-coder-desktop:local` from `deploy/Dockerfile.coder-desktop`,
  built `FROM jbrain2-coder:local`, so a session without the desktop (the default) loads
  none of it: Chromium and X add about 1.1 GB unpacked to the session image. It adds Xvfb,
  `matchbox-window-manager`, Chromium, xdotool, x11vnc, scrot and a font, each pinned to an
  exact version and installed from a dated snapshot.debian.org view of trixie,
  trixie-updates and trixie-security (`DEBIAN_SNAPSHOT` in the Dockerfile), not the live
  mirror. Chromium's pin is trixie-security's, and the live security archive keeps only the
  newest build, so a live-mirror pin would stop building (in CI and on the box's Update) the
  day Debian ships the next one; the snapshot never changes, so the pin stays buildable
  until it is bumped on purpose. Staying current is that bump: a later `DEBIAN_SNAPSHOT` and
  the versions it lists, landed like any other change. `chromium-sandbox` (the setuid
  helper) is not installed: sessions run `no-new-privileges`. The cost of a separate image
  is a second build on an update that changes the session image (its layers are rebuilt on
  the new base); `deploy/coder-runtime.sh` builds it third, passing `CODER_BASE`, only when
  the same run built the session image. It carries its own build label
  (`coder_desktop_build_hash`: the session image's hash plus the desktop's Dockerfile and
  `deploy/coder/desktop/`), and the session image's hash leaves the desktop's files out, so
  a Chromium bump marks only desktop sandboxes stale, never every plain session. The
  supervisor CI job builds both, tagged the same way, and its path filter gains the
  Dockerfile.
- **`deploy/coder/desktop/`**, stdlib Python like the relay:
  - `coder-desktop` (the launcher) starts Xvfb (`:99`, `CODER_DESKTOP_SIZE` or 1280×800,
    no TCP listener; a dead display's lock and socket are cleared first), the window
    manager, Chromium (`--disable-dev-shm-usage`, profile under `XDG_STATE_HOME` on the
    session disk with dead `Singleton*` locks cleared, the URL after `--` so it is never a
    switch) and x11vnc (`-localhost -listen 127.0.0.1 -noipv6`, no password, clipboard and
    selection off, `-nocmds`); it restarts a dead child with a backoff up to five times (a
    child that ran a minute starts its count again). It goes down, exiting non-zero, with
    Xvfb, or when Chromium is given up on. `--sandbox auto` (the default) tries Chromium's
    own sandbox and, on an exit within 10 s, restarts it with `--no-sandbox`; `on` and
    `off` never switch. Its state, including each child's stderr tail and, once it is
    gone, `down` saying why, is in `/tmp/coder-desktop/status.json`. The launcher, the MCP
    server and the probe each read `CODER_DESKTOP_SIZE` through an identical parse (three
    scripts installed apart), held to one answer by a test, so the MCP server's bounds
    are always the screen Xvfb drew.
  - `coder-desktop-mcp`, a stdio MCP server with `screenshot`, `click`, `drag`, `scroll`,
    `type` and `key`: coordinates are integers inside the screen, buttons and scroll
    directions from fixed sets, keys from an allowlist (letters, digits, F1–F12 and named
    keys, with ctrl, alt, shift and super), text capped at 1,000 characters with no control
    characters and fed to `xdotool type --file -` on stdin, nothing through a shell; a
    screenshot is returned only as a well-formed PNG (every chunk's CRC checked) under
    2 MiB and 1920×1200. A bad call is a tool error the model reads. `initialize` answers
    the client's protocol version when it is one the server speaks, else its newest. C6b
    adds it to OpenCode's config as a local MCP server and records its schemas.
  - `coder-desktop-probe`, the probe below.
- **The probe**: `POST /api/debug/coder/desktop-probe` (scope `coder.probe`, a job) and the
  supervisor's fixed `POST /coder/desktop-probe` / `GET /coder/desktop-probe/{id}`
  (`supervisor/src/supervisor/coder_desktop.py`, held at 100% coverage, as are the MCP
  server and the launcher; the probe script is left out of that gate, its decisions
  unit-tested and its X and Chromium plumbing proved by running it). It starts only where
  a smoke may: gVisor present, the same host check (the `jbc+` INPUT drop in both
  families, `jbrain-coder.slice` active; not the egress parts, which a probe with no route
  out never uses), under the smoke's create lock (409 while another coder create or
  removal holds it; its removal takes the lock too), and only when the coder memory
  budget has room for its 3 GB beside the live sessions, counted as a session create
  counts them (409 otherwise). One throwaway runsc container from the desktop image on its
  own internal network (`jbcdp<8 hex>`, a `jbc` bridge, so the host's INPUT drop covers
  it), read-only root, tmpfs `/tmp` and home, 3 GB with no swap, 512 pids, two CPUs, no
  capabilities, in `jbrain-coder.slice`; killed at 6 minutes; the container and the network
  removed after, and on supervisor start. Inside, it starts the desktop with Chromium's
  sandbox on, then off if that cannot run, and records which and why; loads a local page;
  takes a screenshot through the MCP server (every reply waited for at most 30 s, so a
  hung server is an error in the report) and checks it; clicks and types through it and
  reads the result back from the page's title; checks VNC answers on loopback and is
  refused on every non-loopback address the container has (no address to try is
  unproven, and fails the probe). The supervisor samples the container's memory from the
  host every second and reports the peak and the image's size.
- **Measured in the build environment, not on the box** (Docker's runsc, default caps
  dropped): every check passed; Chromium's own sandbox could not run (`No usable sandbox!`:
  creating a user namespace is refused), so the probe fell back to `--no-sandbox`; the
  desktop came up in 2–3 s; a screenshot was a valid 1280×800 PNG of 5–22 KB; the host saw
  a peak of 310–400 MB for the desktop on one local page. The box's own numbers, and
  whether its gVisor allows the user namespace, are what the probe run records here.

#### Sandbox toolchain and the agent's guide (2026-12-13, after first use)

The first real session (a Rust repo) found the sandbox too bare: no curl, no C compiler,
and `/tmp` mounted `noexec` (Docker's default for a tmpfs), so rustup could not run what it
unpacked. The image now ships the usual build kit, pinned like the rest (curl, wget,
build-essential, cmake, pkg-config, the libc and OpenSSL headers, zip/unzip, xz, bzip2, jq,
file, patch, less, procps, and Xvfb for tests that need a display); none of it widens egress, which is still the gateway's proxy
and the session's mode, and python3 could already fetch anything curl can. The session's
`/tmp` is mounted `exec`: the disk at `/home/coder` already runs whatever the agent
writes. `deploy/coder/AGENTS.md`, loaded through `opencode.json`'s `instructions`, tells
the agent the sandbox's shape (not root, read-only system, where to install, no
credentials, the network modes, the bash tool's timeout in milliseconds) so it stops probing
for it, and to work a job through to the end rather than stop to ask "shall I proceed?".
The home toolchain directories are on the PATH of every command and of the owner's
terminal.

#### The chat after first use (2026-12-13)

- **Long turns.** The ACP client's frame cap was 20,000, but a frame is one streamed token
  as often as not, so 14 minutes of thinking ended two real turns as `truncated`, silently.
  It is now 400,000 (the 48 MiB byte cap binds a flood), the translated cap is 32 MiB, and a
  turn the api cuts (`truncated`, `turn_budget`) ends with a line in the chat saying so.
- **Prose between tool calls.** OpenCode streams each stretch of prose with no break, so the
  next ran on in the last one's paragraph or list item and every inline tool mark piled up
  at its end; the translator starts a new paragraph after a tool call, and marks that land on
  one spot merge into one ("Ran 23 commands").
- **Commands** read as a terminal (a `$` line, the output under it, one block per run), and a
  command's real exit status (`rawOutput.metadata.exit`) marks it failed, where ACP's
  `completed` only says it ran. **The todo tool's** call reads "Updated the plan" with its
  checklist, and a **plan pill** in the composer foot keeps the newest plan in reach.
- **The model sees its own earlier thinking.** OpenCode dropped every step's reasoning from
  the history it sends unless the model is marked `interleaved` (now
  `{"field": "reasoning_content"}` in the image's config), and the coder route never sent
  `preserve_thinking`, so the context fell at each turn's end and the next turn re-read the
  slot. The route now applies the LLM screen's per-engine replay toggle and the catalog's
  template gate the way the chat adapter does (`code_proxy.apply_replay`): on, it sends
  `preserve_thinking=true`; off, it strips the traces. A long session now fills its slot
  sooner (the chat router can drop replay to fit; the coder route answers
  `context_length` and OpenCode compacts).
- **One chat UI with jerv's** (owner, 2026-12-14, replacing the 2026-12-13 Overview and
  Detail). The Coder chat renders every turn through jerv's own bubble: the answer with its
  inline tool marks, and the thinking and the steps as one "Thinking · Worked" foot, so there
  is one set of chat UI to keep. The Overview's separate task card and the Detail toggle are
  gone; a turn's plan shows as the plan card in its bubble and on the plan pill in the
  composer. The desktop's tools (kind `other`, titled by tool name) read as what the agent
  did ("Clicked", "Took 2 screenshots"), and a run folds only over one action.
- **The screen keeps up** (owner, 2026-12-15). Both Coder headers carry the box vitals
  strip every other screen has. The chat's follow lets go only when the reader scrolls up,
  not when a trace folding or a late block moves the view (the shared transcript, so jerv
  too), and a command's terminal block scrolls, opening on and following its newest output.
- **The agent can ask.** The jbrain MCP server's `ask` tool (OpenCode's `jbrain_ask`)
  takes a question, two to four options and the one the agent recommends
  (`jbrain.coder.ask` checks them; a malformed call is refused with why, in every network
  mode, since nothing leaves the box) and tells the agent to end its turn. The translator
  re-checks the call's own input and, once it completes, emits a `coder_ask` view: a card
  whose tap sends the option as the owner's next message (the composer still takes a typed
  answer). Only the chat's last turn can be answered; an answered card reads back the reply.
- **The chat follows the reveal.** Growth inside the conversation with no new message (the
  paced reveal of text already received, a code block laying out) now re-pins the view
  while the reader is at the foot, and any move up lets go, even inside the foot's slack.

#### The session owns its system (2026-12-13)

The agent spent whole turns rebuilding libraries from source because it could not
`apt-get`. A session sandbox now has real package management:

- **runsc** is registered (`deploy/coder-runtime.sh`, on Ops → Update) with
  `--allow-suid` (gVisor otherwise ignores set-uid, so `sudo` cannot work) and
  `--overlay2=root:self,size=2g`, which caps the root's writable layer at 2 GB per
  sandbox; it lives in Docker's data root, goes with the container, and is not counted in
  the coder disk budget (16 GB at the eight-session ceiling, inside the 50 GB reserve).
- **The supervisor** checks that the daemon lists exactly those args
  (`CoderDockerOps.system_writable`; any doubt reads as no). Then a session sandbox runs
  with a writable root, without `no-new-privileges`, and with `cap_drop: ALL` plus only
  CHOWN, DAC_OVERRIDE, FOWNER, FSETID, SETUID and SETGID. Without them it is unchanged.
  The smoke, the probes and the gateway are untouched.
- **The image** adds sudo (passwordless for `coder`, keeping the proxy variables), apt
  through the gateway's proxy over HTTPS (`deb.debian.org`, now in the default Code list),
  and a dpkg hook (`coder-apt-record`) that writes the manually installed packages to
  `~/.coder/apt-packages`. At each start `coder-relay` runs `coder-apt-restore` in the
  background, which reinstalls what that list has and the fresh root lacks (log:
  `~/.coder/apt-restore.log`).
- **Not yet**: the hostile smoke still runs the unprivileged shape, so it does not prove
  the fence for a root-capable session; the apt and pip proxy come from the environment.
- **What it costs.** Root inside the sandbox reaches nothing new outside it. gVisor is the
  kernel boundary, as before, and the network fence, the gateway and the disk are the
  same. The sandbox has no secret for root to read. The agent could already kill or
  replace the relay running as its own user.

#### Background commands (2026-12-13)

OpenCode's `bash` runs a command to completion under a timeout, so the agent could not keep
a dev server, a test watcher or a REPL up while it worked: it either blocked the turn or
died with it. The image now ships `coder-shell-mcp` (`deploy/coder/shell/shell_mcp.py`), a
stdio MCP server in the image's config as `shell`, so the model gets `shell_start`,
`shell_read`, `shell_send`, `shell_stop` and `shell_list`:

- A command runs as `bash -lc` in its own process group, as the sandbox user (nothing
  `bash` could not already do), and keeps running across turns for as long as the agent
  process does. Stopping one, or the server exiting, TERMs the whole group and KILLs what
  is left after one shared grace period, so no orphan in the group outlives it (a daemon
  that left the group, as `bash` could start too, is reported but not chased).
- Input to a command that is not reading it is refused rather than blocking, since the
  server answers one call at a time; a NUL or broken text in an argument, or a fault of the
  server's own, is a tool error the model reads, never an exit that would take every
  command down with it.
- The model's input is bounded: at most eight running (sixteen kept), the command and
  input 4000 characters, a read at most 16 KB (the newest; more than that unread says how
  much was skipped), color codes stripped, a wait at most 30 s and cut short once output
  goes quiet.
- The tools are recorded into the coder route's allowlist like the rest
  (`record_tools.py` runs the server from the checkout; a backend test fails if it moves
  without a re-record), and `AGENTS.md` tells the agent when to use them.
- **Not yet**: the chat shows these calls as generic sandbox steps, not as a terminal.

#### Attachments (2026-12-13)

The coder chat's composer has the paperclip. A file uploads like any chat attachment
(`POST /api/sessions/{id}/attachments`), which for a Coder chat takes any type up to 25 MB
and stores one it has no name for as `application/octet-stream`, so the download route never
serves it as a page. When the turn is sure to start (after the runner's checks, under its
claim), the api reads each file under the chat's firewall (and only one uploaded into this
chat and not yet bound to a message: RLS scopes by domain, not by chat) and writes it into the
sandbox
through the gateway's new `POST /relay/upload` (25 MB cap) to the relay's `/upload`, which
writes `~/uploads/<name>`: the name arrives base64url, keeps only its last path part and a
plain character set, never starts with a dot or a dash, and never replaces a file
(`O_EXCL|O_NOFOLLOW`; a second `shot.png` is `shot (2).png`). The prompt gains a list of the
paths, types and sizes (the relay's answer is read raw and capped at 4 KB, under one
120 s deadline, and its path accepted only in the shape the relay writes); the recorded message keeps the owner's words with the files bound to
it, so the chat shows them as chips. A file the sandbox does not take refuses the turn.

**Part 2: the model sees an attached image** (2026-12-13). When the session's model has
vision, the api redraws the first three images of a message (PNG, JPEG, GIF, WebP, sniffed
from the bytes; the header's size checked before any decode) as an RGB PNG, upright by its
EXIF, transparency on white, inside 1280 px and 1200 px tall and 768 KB (shrunk until it
fits; 25 MP at most, every image tried counting toward the three), and sends each as an ACP
`image` block after the prompt's text. A prompt that would not fit one 8 MiB ACP line (its
text measured as sent) is refused with a 413 before the turn opens. The note says of each image whether it is shown, and why not (no vision,
past three, unreadable). The image's base config now says the session model takes images, so
OpenCode passes them on as `image_url` parts, and C6b's screenshot path became every
session's: the route keeps an inline PNG in a user message in any session (any other image
part becomes a line of text, where outside a desktop it used to be refused), re-encodes it in
the supervisor's throwaway decoder, and turns it into text when the model has no vision. The
decoder (`deploy/coder/decode/png_decode.py`, held at 100%) moved into the session image, so
`coder.reencode` runs `jbrain2-coder:local` and needs no desktop image. A plain session's body
cap stays 8 MiB: a history grown past it with images is answered as a context overflow, and
OpenCode compacts. Because the base config now says the model takes images, the agent's
`read` of a PNG or JPEG also reaches it (a JPEG as a line of text: only PNG is kept). The
decoder runs as `/usr/bin/python3 -I`, and each session has at most 12 new images
re-encoded a minute, so one session cannot hold the supervisor's two decoder slots.

#### Plan mode (2026-12-15)

OpenCode lists its primary agents as ACP session modes: `build` (its default) and `plan`, its
no-edit agent, which OpenCode tells it is in plan mode every turn and tells again when it
moves back to build. The composer's Build | Plan tabs pick one per turn (Build by
default, the pick kept per session on the device), and the turn carries it (`/chat`'s
`coder_mode`, the debug turn's `mode`). The runner sends `session/set_mode` before every
prompt, not only on a change: OpenCode keeps a session's mode in memory only and sends no
`current_mode_update`, so after an agent restart or a reload its mode is unknown until it is
set. A refused `plan` interrupts the turn rather than letting it build; a refused `build` is
logged and the turn runs. Once a plan turn has answered, the composer's plan pill reads *awaiting
approval* (owner 2026-12-19: like jerv's, the plan goes into the composer), and **Build this
plan** in its sheet switches to Build and sends the approval. OpenCode's own `plan_exit` question is CLI-only, so the approval is
ours.

The plan agent's limits are in the image's config, not only its prompt, and they are a
guardrail against an early edit, not a security boundary (the gVisor sandbox, the egress
fence and the model route's allowlist are that). OpenCode merges the user's `permission` over
each agent's own, so the base config's `"permission": "allow"` was undoing plan's `edit: deny`
and its `task` limit. `agent.plan.permission` in `deploy/coder/opencode.json` denies `edit`
(which hides edit, write and apply_patch from the model), `task` (a subagent takes its own
agent's permissions, which are build's, so plan could otherwise delegate the edit), the
background-command server's `shell_start` and `shell_send`, the desktop's click, drag, key and
type, and every `bash` command but a list of reading ones (`ls`, `cat`, `rg`, `git
log`/`diff`/`show`/`status` and the like), with any command holding a `>` and the writing or
program-running flags of those (`--output`, `rg --pre`) denied (`git grep`, `tree` and `file`
are left out: their writing flags can be spelled past a pattern). The
bash list is best-effort: OpenCode matches each simple command, so a redirect on a compound
command (`{ cat a; } > f`) is not seen. Plan still has `read`, `grep`, `glob`, `todowrite`,
`skill`, `webfetch`, the jbrain tools and `shell_read`/`shell_list`/`shell_stop`. The tool
recorder runs a plan-mode turn too and fails if the plan agent is sent a tool or schema the
build agent is not, or any of the hidden ones; the plan set is a subset, so the route's
allowlist is unchanged.

#### C6b — progress

*In progress. Part 1 built (2026-12-13): the switch. Part 2 built (2026-12-13): screenshots reach the model, and the PWA switch.*

- **The switch**: `desktop` on `app.coder_sandboxes` (migration 0295, off by default, read
  by the token lookup too), set at create (`POST /api/coder/sessions` and the debug route)
  and switched only by a start (`POST …/{sid}/start` `{"desktop": true|false}`, omitted
  keeps it), since a running runsc container's limits are not changed live. The launch
  reserves 7.25 GB instead of 6.25 and asks the supervisor for the desktop.
- **The supervisor** runs a desktop session's sandbox from `jbrain2-coder-desktop:local`
  (503 `image` while it is not built) with 7 GB and seven cores, labeled
  `jbrain.coder.desktop=1`; a live desktop session counts 7.25 GB against the slice's
  budget wherever live sessions are counted (a create, `set_budget`, the desktop probe),
  and its sandbox is current against the desktop image's build label, not the plain one's.
- **The relay** (`CODER_DESKTOP=1` in its environment) keeps `coder-desktop` running beside
  itself, restarting it with a backoff (2, 5, 15, 30, 60 s; a run of a minute resets it),
  and stops it with the relay (SIGTERM to its process group, then SIGKILL). It hands the
  agent `/opt/coder/opencode-desktop.json` (from `deploy/coder/desktop/`) as
  `OPENCODE_CONFIG_CONTENT`, which OpenCode merges over the image's config and a repo's
  own: one local MCP server, `coder-desktop-mcp`. An unreadable overlay is left out, so the
  agent runs without the desktop's tools rather than not at all. The desktop image's build
  checks the overlay resolves.
- **The per-session tool allowlist**: `scripts/coder-record-tools.sh` now also records,
  with the overlay and the MCP server run from the checkout, only the tools the desktop
  adds (`desktop_screenshot`, `desktop_click`, `desktop_drag`, `desktop_scroll`,
  `desktop_type`, `desktop_key`) into `opencode_desktop_tools.json`, refusing a recording
  in which the overlay changed any plain tool. The coder route allows them on top of the
  plain set only for a token whose row has the desktop on; a backend test fails if the
  overlay, the MCP server or the OpenCode pin moves without a re-record.
- **Known edges**: the owner's smallest coder memory budget (7 GB) holds a plain session
  but never a desktop one (7.25 GB); a desktop session whose sandbox container is gone
  while its gateway runs is counted at the plain 6.25 GB until the sweep removes it.
- **Screenshots reach the model** (part 2, 2026-12-13). The desktop overlay sets the
  session model's `modalities.input` to text and image (`coder-small` stays text-only, and
  `attachment` stays false, so `read` still attaches nothing); OpenCode then puts a
  screenshot in a user message after the tool result as an inline `image_url` part,
  checked against the pinned build off the box. The coder route keeps those, in a desktop
  session only, and only inline PNGs of at most 4 MiB in user messages, the newest four
  per request; older ones and any other image (in any role) become a line of text, never
  a refusal, since the history is resent and one refused part would refuse every later
  call. Because that history carries every screenshot, a desktop session's completion
  body may be 24 MiB (8 otherwise), at the api and at its gateway (`CODER_DESKTOP=1`,
  which also lets only two completions wait, so the bodies held stay inside the gateway's
  256 MB). A completion over the cap is answered as OpenAI's context overflow
  (`context_length_exceeded`), the body drained first, so OpenCode compacts the history
  (which drops the old screenshots) rather than resending it unchanged. Each kept screenshot goes to the supervisor's `POST /coder/reencode`
  (`supervisor/src/supervisor/coder_reencode.py`, at 100%): a decoder slot taken first
  (two, 10 s wait, then 503), the IHDR read at fixed offsets (at most 1920×1200), then
  `coder-png-decode` (`deploy/coder/decode/png_decode.py` since attachments part 2, in the
  session image; stdlib, 8-bit RGB or RGBA, no
  interlace, bounded inflate) in a throwaway runsc container from that image (no
  network, no capabilities, one core, 512 MB, 128 pids, in the coder slice, killed at
  30 s) on a thread pool of its own, the PNG passed in by `put_archive` and the pixels
  printed as base64; the supervisor checks their exact length and writes its own
  unfiltered PNG. The api keeps each answer, a refusal's text too, by the source's
  SHA-256 (16 per session, 48 MiB at most), since OpenCode resends the history every
  call, and asks for one session's screenshots one call at a time. A refused screenshot
  or a docker failure (502) becomes text and counts in `image_refusals` (a 502 is not
  kept, so the next call asks again); only a busy or
  unreachable decoder holds the call as `busy`. The prompt is sized with each image at
  `VISION_MAX_IMAGE_TOKENS`, and the desktop is refused at create and start while the
  session's model has no vision. The vision projector is already in every vision model's
  resident fit, so the ledger needs no new charge.
- **The PWA switch** (2026-12-13): the new-session sheet has a Desktop Off/On control
  beside Network (off by default); a stopped session's Start again carries the same
  Off/On control set to what it had (sent only when changed); and a running session's ⋯
  menu offers "Restart with (or without) the desktop", which stops it and starts it again
  on the same disk with the desktop switched. A refusal (no vision, the memory budget) is
  shown as the api said it.
- **The viewer** (2026-12-13): the relay's `/vnc` (desktop sessions only) carries x11vnc's
  loopback port as WebSocket bytes, and the gateway's `/vnc` relays it behind the relay
  secret with its own 256 KiB frame cap, two sockets, and per-session byte and frame
  budgets (8 MiB/s down, 256 KiB/s up). The PWA's **Desktop** tab frames noVNC
  (`frontend/coder-vnc.html`), view-only until Take control, with no clipboard listener
  (x11vnc shares none either) and a server that asks for a password dropped.
  **Departure from "its own unguessable host":** a host needs `JCODE_PREVIEW_BASE_HOST`, a
  shell-set `.env` key many boxes lack, so the viewer gets the isolation a host would give
  from an opaque origin on the app's own host instead: Caddy serves `coder-vnc.html` under
  `sandbox allow-scripts` (and `frame-ancestors 'self'`), and the PWA frames it with
  `sandbox="allow-scripts"`. Its scripts cannot read the owner's cookies, storage or DOM,
  and its requests carry no cookie, so it signs in with a one-time ticket instead
  (`POST …/vnc-ticket`, 30 s, bound to the sid and to the minting session's token and
  device, redeemed as the socket's first message, never in a URL); the socket re-checks that
  session every 30 s and closes when it is revoked. At most eight sockets may wait to sign
  in at once, for 5 s each. The page is built after the app as one file with its script
  inlined (`frontend/vite.vnc.config.ts`): a fetch from an opaque origin carries no client
  certificate, so the owner site would refuse a script loaded by URL. The service worker
  never answers it (`navigateFallbackDenylist`), and the pane gives up after 20 s with
  Reconnect if the frame never reports.
  The frame tells the PWA only `connected` and `closed` with a code, and the tab words each
  itself. Checked in Chromium through the real Caddyfile: the frame's origin is `null`, its
  socket carries `Origin: null` and no cookie, clicks send nothing until Take control, and
  a service-worker-controlled app still loads the frame from the network.
- **Touch control** (2027-01-02): the frame takes a phone's touches itself (`vncTouch.ts`):
  pinch zoom with a minimap, a trackpad pointer (or direct Tap) and a Left / Right /
  Hold · drag / Keyboard strip, sent to noVNC as ordinary mouse events and keysyms over
  the same fixed-shape messages (`vncMessages.ts`). See DESIGN.md, Coder, Desktop.
- **Still to come in C6b**: the on-box sign-off.

### C5 — retire jcode

- Remove the `jcode` service, `jcode/`, `scripts/jcode-setup.sh`, the `jcode_work` volume,
  the `jcode_fenced` network, `api/jcode*.py`, `jbrain/jcode/`, the grok-specific proxy
  branches, the jcode screens and share app, and the jcode launcher tile (replaced by Coder).
  **The External LLM feature survives** (it moved to Settings in C4);
  `/api/jcode/external` is renamed only with a redirect.
  **C5 starts only after a soak:** at least two weeks of Coder in real use after C4's
  sign-off, with jcode still installed beside it. Its rollback is reverting the C5 PR; the
  only irreversible part, deleting the `jcode_work` volume, is held back until an update
  at least 30 days after C5 deployed (a dated marker in the state folder), so a revert
  inside that window gets jcode back with its files.
  The preview-host setup (the `JCODE_PREVIEW_BASE_HOST` key and the preview site config)
  **stays**, since the Coder preview and GrowBot's away-from-home site both use it; only
  jcode's own path prefix is removed from it. `deploy/jcode-preview-setup.sh` is shell-only
  and refuses unless jcode is enabled, so C5 replaces it with a PWA Setting for the base
  host, written into `.env` by the next update as the owner-hostname suffixes are
  (CLAUDE.md #10). `api/jshare.py` imports `jcode_share` and moves with the share app.
- Docs: the jcode rows and references removed from `SERVICES.md`, `ARCHITECTURE.md`,
  `DESIGN.md` and `DEBUG_ACCESS.md` (each earlier wave already documented what it shipped,
  below); `JCODE_SESSION_ISOLATION_PLAN.md` and
  `JCODE_GROK_INTERNET_PLAN.md` flipped to Superseded by this plan and archived; this plan
  archived as Shipped with its residuals carried into `../ROADMAP.md`.
- CI and setup: the `jcode` job and its `jcode/**` path filter in `.github/workflows/ci.yml`
  (else deleting `jcode/` triggers a job whose `working-directory` no longer exists),
  `scripts/dev-setup.sh`'s jcode lines, and the package count in CLAUDE.md #11 and
  `DEVELOPMENT.md` "Verifying a change".
- An idempotent step in `deploy/coder-runtime.sh` (run after the update's reset, §4) removes the `jcode_work` volume and the
  `jcode_fenced` network (compose leaves orphaned volumes and networks, and the owner has
  no terminal to remove them).
- On-box sign-off: after an Ops → Update no jcode container, volume or network remains.
- **Built 2026-12-23, ahead of the soak at the owner's ask** ("the new one is working well").
  What landed differs from the list above in five places:
  - **External LLM moved in C5, not C4:** C4 never moved it, so it lived only on the jcode
    screen. It is now Server settings → Access → External LLM (`ExternalLlmCard`), over the same
    `/api/jcode/external` routes, which kept their name rather than gaining a redirect. Its
    pinned model stays `settings.jcode_model`; the code-mode model card (executor and planner)
    went with jcode.
  - **No migration:** `jcode_sessions` and the `principals` jcode columns stay in the db, unmapped
    or unused, so a revert of the C5 PR needs nothing undone. A leftover jcode share session is
    refused (`SESSION_KINDS` no longer names it). Dropping them is a ROADMAP residual for after the
    30-day window.
  - **jcode share links went too** (owner, 2026-12-23, on a decision card): Coder has no sharing.
  - **The preview base-host PWA setting was not built:** with `deploy/jcode-preview-setup.sh` gone
    the key is set only in `.env`, as GrowBot's away site already needed. It stays a ROADMAP
    residual (CLAUDE.md #10).
  - **The `jcode` slot role and `JCODE_*` constant names stay:** Coder and External LLM run in
    that role; only its owner-facing label became "Coder". The frontend's terminal helpers moved
    from `src/jcode/` to `src/terminal/`, and the jcode-* CSS classes the endpoint and Coder screens
    still use were kept.
  - The volume step is `jcode_retire` in `deploy/coder-runtime.sh`: it writes
    `$CODER_STATE_DIR/jcode-retired-at` on its first run, removes the jcode networks and image at
    once, and removes `jcode_work` only on an update 30 or more days later. The jcode container
    itself goes with `deploy/prune-orphans.sh`, as any service compose no longer defines.

## 6. Threat model

The agent runs model-written code with internet access, so **everything inside the sandbox
is hostile**, including OpenCode, the relay, a cloned repo's config and anything they print.

| Asset | Protection |
|---|---|
| The host kernel | gVisor's Sentry intercepts every syscall; no devices or host mounts beyond its own disk image. A session sandbox where runsc is registered with `--allow-suid` and a capped root overlay is root-capable inside gVisor (`sudo`, a writable root, only the file-ownership and uid-switching capabilities); the smoke and the desktop probe keep no capabilities and `no-new-privileges`. |
| The host's own listeners | The INPUT drop on `jbc+` for IPv4 and IPv6, ordered before Docker and re-asserted per create; IPv6 off on session networks; proven by C1's smoke. |
| Other sessions | Own container, own network, own disk; the gateways' control side needs each session's relay secret. |
| The api and box services | Not reachable: the sandbox's only peer is its gateway, whose exact allowlist builds upstream URLs from constants. The coder routes accept only a coder token from a `coder_core` peer, and Caddy 404s them from outside. `coder_core` is internal, so a gateway bug still has no route off the box. |
| Model capacity | Completions only during a live run, one queue per session, per-turn budgets, one model across live sessions, the jcode slot role only. |
| Box memory, disk I/O, CPU | Coder memory reserved in the model ledger before a sandbox starts, under the slice's ceiling; the gateway's own memory, pid and request caps; fully allocated, capped disk images that refuse to start unmounted; the slice's I/O bandwidth caps and low CPU and I/O weights; CPU and pid caps; `CODER_MAX_LIVE`; maximum lifetime; log caps; per-turn frame and byte caps. |
| Egress and search capacity | A dedicated `coder-egress` that refuses IP literals and the owner's own hostnames by name and by SNI, the only way out for anything the sandbox asks for (the MCP `web_fetch` included), with per-client connection caps and the box's own public address refused; the MCP tools' daily caps; no Tavily, reader or byparr. |
| The wall display and `tts-stt` | Not reached: brain events stay in jerv's turn handler, and C3 tests a Coder turn emits none. |
| The owner's PWA | Sandbox text reaches it only through the translator, as data: markdown through the untrusted-model-text renderer, titles and paths as plain text, diffs size-capped, no HTML, links through `safeHref` with their host shown. The preview runs on its own unguessable host, never the PWA's origin. The desktop viewer (C6b) runs noVNC in a sandboxed frame with an opaque origin, no cookie and no clipboard, signed in by a one-time ticket, view-only until the owner takes control. |
| Secrets | The sandbox holds none. The model token lives in the gateway and only as a hash in the db. The relay secret lives in the gateway and is re-derived by the api from a key in the api-only `coder_secrets` volume; the db holds only its generation. Both are per session and revoked on stop and delete. |
| The owner's browser, via Preview | Off by default; reachable only with the owner's partitioned cookie on the preview origin; the api's own CSP (no off-origin fetches, images or form posts) with service workers refused and site storage cleared on toggle; no referrer, no modals, popups or downloads; rewritten `Origin`/`Host`; streamed, capped responses; a persistent untrusted banner. |
| The api process and sidecars | The runner advertises no file-system or terminal capability and refuses every agent-to-client method but two; frames are validated and capped; the MCP `web_fetch` takes no PDFs or other binary types, and there is no OCR tool, so no sandbox-written document or image is parsed by the api or a shared sidecar. |
| Model servers | The coder route passes text content and inline PNG images only, so llama-server never fetches a URL the sandbox named or decodes an image it wrote; and only the OpenAI chat fields reach it. A session's images (C6b's screenshots, the owner's attachments, an image the agent reads) are the one image path: inline PNGs only, decoded in a throwaway, network-less gVisor container, and re-written by the supervisor from the bare pixels, so what llama-server decodes is the supervisor's own file. |

**Residuals, accepted and stated to the owner in the new-session sheet:** gVisor is not a VM,
so a Sentry escape is a host compromise. In network mode **Web** the sandbox can reach any
public site, and in **Code** a narrower set that can still carry data out (C2b); only **Off**
contains it. Outside Off it can send out anything it holds: the cloned repo, the owner's prompts in that session, the
summary a resume carries, and the results of its web calls. Its `web_search` queries
go to the engines SearXNG asks, as jerv's do. With Preview on, sandbox-written JavaScript runs
in the owner's browser on the home network. The CSP stops its fetches, images and form
posts, but not a navigation it triggers (CSP does not cover `location` changes), so it can
still send data out in a URL it navigates to, or make a GET navigation to a device on the
home network. CSP does not govern WebRTC or DNS prefetch either, so the page can reach an
outside STUN or TURN server (which also learns the owner's public address) or leak data in a
looked-up name, even in network mode Off. Because the preview shares the app's registrable domain and keeps
`allow-same-origin` (Vite's modules and HMR need it), its script can also write cookies on
the parent domain, so a hostile preview can log the owner out by flooding the cookie jar
or break the domain in that browser with oversized cookies until site data is cleared;
it cannot read or forge the session (`session_cookie.py`). A browser bug, or an owner who
types a secret into a page there, is outside what the box can fence.

## 7. ACP → chat events

| ACP | Chat event | Renders as |
|---|---|---|
| `agent_message_chunk` (text) | `text_delta` | the answer, faded in as it streams; each main completion's prose starts a new paragraph |
| `agent_thought_chunk` | `reasoning_delta` | the reasoning fold |
| text and thoughts of a **compaction** completion (told at the model route by OpenCode's summarizer prompt, `request_check.is_compaction`; ACP marks nothing) | one `tool_call` `coder.compact`, its `tool_result` summary the summary's tail | one "Summarized the conversation" row, not the reply |
| `tool_call` (`kind`: read, edit, delete, move, search, execute, think, fetch, switch_mode, other) | `tool_call` (name `coder.<kind>`, arguments = title + locations) | a tool row; runs of one kind fold into one Worked row (`stepGroups.ts`) |
| `tool_call_update` changing title, kind or input | **new** `tool_call_patch` (by call id) | the row's label updates in place |
| `tool_call_update` with status completed/failed | `tool_result` (`ok` from status, summary from text content) | the row's result |
| …with diff content | `tool_view` with a **new** `diff` payload (path, old, new; capped) | the diff view |
| …with terminal content | `tool_result` summary = the output's tail | the row's result |
| `plan` | **new** `plan` event (entries with status) | the plan card |
| `user_message_chunk` (only during `session/load`), `available_commands_update`, `current_mode_update` (never sent by the pinned OpenCode; the runner sets the mode every turn instead, see Plan mode) | none (consumed, logged) | — |
| `session/prompt` result `stopReason` | `done` | end of turn; `refusal`/`max_tokens` shown as the turn's note |
| proxy usage (not ACP) | `usage` | context meter and sheet |
| relay `_jbrain/subagent` `subagent_started` (not ACP) | `subagent_spawned` + `subagent_progress` | a row in the live sub-agent fan under the `task` call |
| …`agent_thought_chunk` / `agent_message_chunk` | `subagent_delta` (reasoning / answer) | the child row's trace and answer |
| …`tool_call_update` completed/failed | `subagent_tool` + `subagent_progress` (step count) | a step in the child's trace |
| the `task` call's own result | `subagent_done` (summary = the child's answer tail) | the row settles |
| a subagent's proxy usage | `subagent_usage` | the child row's context meter, never the session's |

**Subagents** (owner, 2026-12-15: "seems silly to not have full function here"). OpenCode's
ACP forwards only its own sessions' events, so a `task` call's child session ran unseen. The
relay starts `opencode acp` with `--port` on a loopback port it picks, and its
`SubagentTap` reads the agent's own event stream (`GET /global/event`, the stream OpenCode's
ACP side reads), maps each child to the `task` call that started it (the call's
`metadata.sessionId`; a nested child to its root call), and writes the child's assistant
text, reasoning and finished tool steps into the same replay buffer as
`_jbrain/subagent` notifications, so a reconnecting api replays them. The api's ACP client
hands them to the translator apart from `session/update` (an agent's update can never pass
as one), and the translator accepts a child only under a call this turn announced, at most
64 a turn. They become the `subagent_*` events jerv's fan already renders (the "open
session" link is left off: the child is an OpenCode session, not a jerv one). Unlike jerv's,
whose children are sessions of their own and give way to a roster card, a Coder fan stays in
the chat after the turn and on reopen (owner, 2026-12-15: "I don't want to be hiding what the
sub agent is doing"): `TranscriptAccumulator` stores each child on its `task` step (its
label, status, step count, trace of thinking and tool steps, and answer), bounded per child
at 400 trace items, 32 KiB of thinking and the answer's last 16 KiB.

Each model call names its OpenCode session (`x-opencode-session-id`, and a child's parent in
`x-opencode-parent-session-id`; the gateway forwards both). The route places the session's
own agent on `coder:<sid>`, `coder-small` on `coder:<sid>:small`, and a child on one of two
`coder:<sid>:sub<n>` keys (least recently used reused), so a subagent or a title call no
longer overwrites the agent's cached context, and a sandbox naming endless children still
claims at most four conversation slots. That is more pressure on the shared pool than one
key: with several live sessions, their side keys can push idle jerv conversations out of
their slots sooner (a dirty one is saved first, so it costs a restore, never the context).
A resumed task (`task_id`, OpenCode reusing the child session) starts its row over under
the call that resumed it.

The three new events land in both unions (`backend/src/jbrain/agent/contracts.py`,
`frontend/src/agent/types.ts`), in `TranscriptAccumulator` and in the share renderer, in C3
and C4. `toolSummary.ts` gains labels for the `coder.*` kinds ("Read 4 files", "Ran 3
commands", "Edited 2 files") so grouped rows read like jerv's.

## 8. Model fit (Flash-Next, Qwen4) — what C1 must show

No published tool-calling numbers exist for Flash-Next under any harness; OpenCode has one
published fully local run on it, and none for Qwen4. C1 measures, on the pinned versions and for each pooled-engine model the owner uses:

- **Tool calls**: OpenCode sends native OpenAI tool calls; llama.cpp's Qwen chat template
  (`deploy/chat-templates/`) parses them. Target: no malformed calls across the scripted
  session.
- **Reasoning**: `reasoning_content` streamed and surfaced as `agent_thought_chunk`.
- **Prefix cache**: OpenCode's system prompt and tool list stay byte-stable across turns, so
  the jcode slot's cache hits from turn 2. Measured, not assumed.
- **Concurrency**: live Coder sessions share one model and the jcode slot role, and the
  proxy serializes completions, so two busy sessions alternate and evict each other's
  prefix (but never swap models). Acceptable for one owner; `CODER_MAX_LIVE` bounds it.

## 9. Open questions

- Private repos and GitHub push from a session, designed so no credential enters the
  sandbox — deferred past v1.
- A jerv `delegate_to_coder` tool that starts a Coder session as a sub-agent — after C5.
- OCR for Coder sessions, on a hardened OCR instance on its own network, PNG/JPEG only — after C5.
- Kata instead of gVisor, if C0's build timings disappoint. Not a flag flip: under Kata a
  container's memory is guest configuration inside a VM, not a host cgroup the slice
  caps the same way, so the memory reservation, the slice's `MemoryMax` and the probe's
  checks would need rework, as would the INPUT rule's interface names.
