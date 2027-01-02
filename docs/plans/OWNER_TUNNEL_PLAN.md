# Owner tunnel — the Android app reaches the box end to end, Cloudflare carries only ciphertext (proposed)

> **Status:** In progress · **Last verified:** 2027-01-02 · **Waves:** S0✅ A✅ E◻️ F✅

**2026-12-22: waves B, C and D moved to `ANDROID_APP_PLAN.md`.** The app is a new one rather than a
flavor of the old, pairing codes may be shown on a TV, and `:8443` is published on the LAN for
a direct connection at home. Where §2, §3.2, §3.5, §3.6, §4 or §5 say otherwise, that plan wins.

**Scheduled 2026-10-17 (owner: "Go").** Revised after a four-lens review (§9). S0 passed on the
owner's phone (§5): the `network_security_config` trust anchor is the trust mechanism. The owner's ask, 2026-10-17:

> *"I basically want to avoid cloudfare man in the middle risks and have a way of sending the
> pwa update from my server that can be verified not man in the middle."*
>
> *"Could we use a android app that gets a key during lan enrollment, and generate our own
> tunnel from that?"*
>
> *"Phone is the primary use case. We still have share links, but that is low risk as they
> don't carry privileges. … we need to have the Android app path side loadable at first
> before retiring the pwa."*
>
> *"a lan only accessed web page that shows a scannable [code] the Android app scans? Then I
> never even have to transfer the stuff."* · *"The screen is right off the server."* ·
> *"No laptop, server only."*

## 1. The problem

The public path is `browser → HTTPS → Cloudflare edge → tunnel → cloudflared → http://proxy:80
→ api` (`../runbooks/CLOUDFLARE_TUNNEL.md`). TLS ends at Cloudflare's edge, so whoever controls
that edge (Cloudflare, anyone in the Cloudflare account, anyone holding
`CLOUDFLARE_TUNNEL_TOKEN`) sees the owner key at login and every session cookie and response.
Worse, they serve the PWA's JavaScript. Edge-injected script runs on the genuine origin, so it
can ride the owner session and would even pass a passkey check. **No key held inside a page
that Cloudflare serves can defend that page from Cloudflare.**

Signing the PWA bundle and verifying it in the service worker does not close it either: the
browser re-fetches the service-worker script itself from the network on every update check,
and an installed worker cannot veto its replacement.

What is *not* at risk: the box's own code. Ops → Update fetches `main` from GitHub directly
(`deploy/update-inner.sh`), not through Cloudflare. Only the hop from the box to the owner's
browser is exposed.

## 2. The design in one paragraph

The owner app becomes the existing Android host (`android/`, `OwnerActivity`) talking to the
box over **its own end-to-end TLS tunneled inside the Cloudflare tunnel**. Enrollment happens
**at the box**: the box's own monitor shows a one-time QR code, the app scans it, makes a key
in the phone's secure hardware, and gets a client certificate. Afterwards the app's WebView
loads the owner SPA from a private origin; each connection is a TLS session **from the WebView
straight to Caddy on the box**, trusting only the box's own CA and client-authenticated with
the phone's key, carried as bytes over a WebSocket through Cloudflare. Cloudflare sees
ciphertext: it can drop the connection but cannot read or change the app, its updates or its
data. Because every SPA asset arrives over that channel, **a PWA update the box builds is
verified by construction**. The public PWA keeps working throughout; debug access moves into
the tunnel (Wave E) before public owner access is retired (Wave F).

```
WebView ─(proxy override, owner host only)─> tunnel service (in app) ─wss─> Cloudflare ─> cloudflared ─> proxy:80
   │                                                                                                       │
   │  inner TLS 1.3: box CA only + device client cert                         /api/owner-tunnel (api gateway)
   └────────────────────────────────────── end to end ───────────────────────> proxy:8443 owner site ─> api
```

On the home network the app opens the same WebSocket at `https://jbrain.local` instead, so LAN
and remote are one code path, and owner access keeps working when the internet is down.

## 3. Components

### 3.1 Owner origin and its keys (box)

- **Private origin** `https://owner.jbrain.home.arpa` (`home.arpa` is reserved for home
  networks, RFC 8375). Never in public DNS: through an HTTP proxy Chromium sends `CONNECT
  owner.jbrain.home.arpa:443` without resolving the name. Its own origin means its own
  cookies, storage and service worker, separate from `hopkinsbrain.com`.
- **Owner CA** (box-generated): signs the owner site's TLS leaf. It is the *only* trust anchor
  the app accepts for the owner origin (§3.6). The leaf is long-lived (a year) and re-issued by
  the update one-shot below, which recreates the proxy anyway, so no Caddy reload path is
  needed.
- **Enrollment CA** (box-generated): signs device client certificates. Caddy trusts only it on
  the owner site.
- **Generated before Caddy needs them.** A one-shot `python -m jbrain.cli owner-keys ensure`
  runs from `update-inner.sh` before `up -d`, the way the update already runs its other
  one-shots, so Ops → Update delivers and renews it with no terminal (#10). The owner site is
  rendered only when its files exist (like `deploy/proxy-lan-conf.sh`), so a missing key can
  never take the public site down with it.
- **Two volumes, never one.** The enrollment CA *key* lives in an api-only volume (the api signs
  CSRs). The owner-site key and both CA *certificates* live in an api-writable volume the proxy
  mounts read-only. The internet-facing Caddy never sees a CA private key. Precedent:
  `internal_secrets` (api writes through the storage abstraction, consumers mount read-only).
- **Backups and restore:** both CAs are in the box backup (`owner-keys-<stamp>.tar`), and not in the
  downloadable export, which any owner session can fetch. A box restored without them has new
  CAs: every phone re-enrolls at the screen and the app build carrying the old owner CA is
  replaced (§3.6).
- **Curves: P-384 and SHA-384 throughout** (owner decision, 2026-12-06, after the NSA's
  December 2026 PQC advisory left 256-bit curves off its approved list). Both CAs, the site
  leaf and every phone key are ECDSA P-384; `ensure` treats a key on any other curve as
  unusable, so the first update after the change replaces the P-256 set A1 made and any
  enrolled phone re-enrolls once (its old row in Device settings → Phones & watch can no longer pass mTLS;
  revoke it there). The owner site accepts only the hybrid post-quantum key
  exchange `x25519mlkem768` (§3.2), so recorded owner traffic does not rest on a 256-bit curve.
  ML-DSA replaces P-384 once Go, Caddy and Android Keystore support it.
- New backend dependency `cryptography` (CSR signing, ECDSA), added to `pyproject.toml`
  and `scripts/dev-setup.sh` (#8).

### 3.2 The owner site (Caddy)

A new site on `:8443` with `tls` from the owner-site files and `client_auth`
`require_and_verify` against the enrollment CA. The `:8443` listener sets `strict_sni_host on`
(so a cert-less handshake under another name cannot ask for the owner host) and HTTP/1.1 and 2
only; the proxy entrypoint drops the site if its files do not load, and an update that makes
new owner keys restarts the proxy so Caddy reads them. The site speaks TLS 1.3 with `curves
x25519mlkem768` alone, so a client without hybrid post-quantum key exchange is refused, not
downgraded (WebView has offered it since Chromium 131; Python on OpenSSL 3.5 does too).

- **mTLS is the gate, not the network.** `:8443` is published on the LAN (2026-12-22);
  cloudflared, the api and the proxy share the `edge` network, and a stolen tunnel token's remote config
  could point at `https://proxy:8443`. Without a client cert from the enrollment CA nothing gets
  past the handshake.
- **Ingress marker set on every site, never stripped.** `header_up` only lives inside
  `reverse_proxy`, which is inside the shared `(app)` snippet, so the snippet takes the ingress
  as an argument (`import app public` / `lan` / `owner-tunnel`) and always *sets*
  `X-JBrain-Ingress {args[0]}`. Setting overwrites anything a client sent, so no site can
  forget to strip. The generated LAN site and the jcode preview site's own `reverse_proxy`
  (`deploy/proxy-preview-conf.sh`) get the same treatment.
- **Device identity** = `X-JBrain-Device {http.request.tls.client.public_key_sha256}`, the
  hash of the client's public key, which survives cert re-issue (the cert fingerprint does
  not). For an EC key Caddy hashes the raw uncompressed point, not the DER SPKI;
  `keys.public_key_sha256` matches it, which the real-Caddy test pins. Set to empty on every
  other site.
- The api trusts both headers only when the TCP peer is the `proxy` container (the rule
  `api/client_ip.py` applies to `X-Real-IP`).
- **Client address:** every tunneled request reaches Caddy from the api's gateway, so
  `X-Real-IP` is the api for all of them (§3.3). `:8443` never accepts a PROXY header: it is on
  the LAN, where any device could forge one.
- CI renders the full Caddyfile from each entrypoint script and runs `caddy validate`, and a
  test against real Caddy (a testcontainer beside Postgres) proves a client-sent
  `X-JBrain-Ingress`/`X-JBrain-Device` never reaches the api on any site.

### 3.3 The tunnel gateway (api). Built.

`GET /api/owner-tunnel` (WebSocket, `api/owner_tunnel.py`), on the public site only.
Caddy, not the api, terminates the inner TLS: the SPA is served by Caddy's `file_server`, and
ending TLS in the api would mean in-process TLS, re-dispatch and static serving on one loop.

- **Outer auth, anti-relay only.** The app asks `/api/owner-tunnel/nonce`, then sends the nonce, its public
  key and its signature over a label and the nonce in the upgrade's headers; the api checks the key against
  `owner_devices`. An unknown, pending or removed phone gets a 403 and no WebSocket, so the internet can neither
  use the box as a relay nor make it buffer anything. A nonce is good for a minute and once, and the box keeps
  only those a real phone has used. This is not a confidentiality boundary: after a genuine
  device authenticates, Cloudflare could inject bytes into the stream, which only reach
  `:8443`'s TLS handshake, or send the WebSocket layer unfinished messages that cost the api up to 16 MB of memory a
  pipe. That is a way to disturb the box, not to read it, and Cloudflare can already cut the box off.
- **Byte pump** to the proxy's `:8443`, one WebSocket per proxied connection (HTTP/2 keeps them few),
  awaiting drain in both directions, 96 at once per phone, new ones limited per client address.
  uvicorn's pings keep it under Cloudflare's ~100 s idle cutoff, and the app pings after 45 s of silence.
- **No PROXY header, so no listener of its own.** An earlier draft passed the phone's outer address on
  that way. Without it Caddy sees the api's address, which is on a container network: `from_home`
  refuses it, and there is nothing to forge. The cost is that phones away from home share one
  per-address limit bucket on the owner site, where every caller is a phone the owner let in.
- **Revocation kicks live tunnels at once** through the device guard's registry (`guard.watching`),
  plus a periodic re-check.
- **Load:** the api runs one uvicorn worker, and each owner request now crosses its loop twice
  (gateway, then api). In the test the pump carries 24 MB each way whole; on a development machine 50 MB
  each way took under half a second, far past a phone's uplink, so it stays in the api.
- Each pipe's bytes and length, and a site that would not answer, are in the api's log (`owner_tunnel.*`).

### 3.4 Device identity and sessions (api)

- New table `owner_devices` (id, label, SPKI hash, public key, enrolled_at, last_seen_at,
  revoked_at). RLS copies `device_sessions`' policies (`is_owner() OR auth_ctx()='login'`),
  because the gateway challenge and the per-request device check run before a principal exists;
  the isolation test covers the `login` context (#3).
- **The device certificate is the owner's credential in the app**; no owner key is typed there.
  On the first tunneled request the api mints an owner session bound to the device: a nullable
  `device_id` on `device_sessions`, enforced **in the repo lookup** so all eight
  `service.authenticate` call sites (terminals, live, intake, ws_reauth, jcode share…) get it,
  not just `deps.current_principal`. A bound session authenticates only when `X-JBrain-Device`
  matches; a copied cookie is worthless elsewhere.
- **User-bound too.** A bound session lives 30 days, sliding. The Keystore key requires user
  authentication (biometric or screen lock) on app unlock, so a stolen unlocked phone does not
  hold a year-long owner session. **Not built:** see `ANDROID_APP_PLAN.md` change 9.
- **Every owner-site `/api/*` request checks the device**, authenticated or not. Caddy accepts
  any CA-signed cert and serves the static SPA to it, which is harmless; the api refuses a
  revoked device everywhere.
- Device settings → Phones & watch lists enrolled phones (label, last seen, ingress) with rename and revoke.

### 3.5 Enrollment by QR code on the box's own screen

As first built, the box's own monitor, driven by the wall kiosk (`deploy/wall/`), was the only
place a QR was shown. Since 2026-12-22 it is also shown on a TV or in the PWA (below).

1. The owner taps **Show the code** (Device settings → Phones & watch in the PWA or app), which *arms*
   enrollment for five minutes. Nothing
   at the box arms it (owner decision, 2026-10-18): the box's loopback screen is also reachable
   from the host-network containers (cast, minecraft), so arming stays behind the owner's
   session, and the box's keys only close the window or reject a phone.
2. The wall kiosk shows a full-screen QR holding: the owner CA's SPKI hash, a **single-use
   enrollment code** (256-bit, held only in the api's memory, never on disk or in the
   database, and gone when the window closes or the api restarts), the LAN and public gateway
   addresses, the LAN site's root (`/data/lan-root.crt`) hash so the app can validate
   `jbrain.local` without a warning, and a format version. The wall fetches it from the api's
   internal-only routes with its own `wall-enroll` token, and serves the QR view **only on a
   port bound to the box's loopback** (`127.0.0.1`). Never on the wall's existing `:8800`,
   which is published to the whole LAN over plain HTTP.
3. The app scans it, makes its Keystore key, and posts its CSR to `POST
   /api/owner-devices/enroll` over the LAN site, which it validates against the QR's LAN-root
   hash. The request carries `HMAC(code, "app→box" ‖ CSR)`. The box consumes the code (a
   synchronous check-and-mark in the api's one process, so two requests cannot both spend
   it), signs the CSR, and answers with the cert and `HMAC(code, "box→app" ‖ app's MAC ‖
   device id ‖ issued cert ‖ CA certs)`, and with `sig`, the owner CA key's signature over
   `enrollment.box_statement`: the QR's text, the app's MAC, and everything the box's MAC covers.
   **The MAC proves nothing about the box**, since anyone who read or drew the QR can make it. The
   app rebuilds the statement from the QR it scanned and the MAC it sent, checks `sig` with the
   owner CA baked into the build (never the one in the reply), and shows, pins or keeps nothing
   until that verifies. Direction labels stop a reflected MAC. A failure after the code is spent closes the window, so the
   screen asks for a new one. The route is rate limited per client address.
4. The monitor and the app both show the new device's fingerprint as a short word string; the
   owner checks they match. A mismatch revokes the device on the spot. The app derives its
   words from its own key and its device id, which `sig` covers, never from words in the reply. The words stay up for a full window after the
   phone enrolls, and an owner session cannot re-arm over them, so a stolen one cannot wipe
   them before they are compared, and the box refuses to close them either (only R, which
   rejects the phone, or the window lapsing clears them).

**The window is opened from Device settings → Phones & watch** (`POST /api/owner-devices/enroll/show`, owner,
2026-12-22): five minutes, the QR on a chosen TV (`owner_tunnel/pairing_tv.py`) or in the PWA, and
on the monitor as before. In the PWA the response carries the QR's contents too (`qr_text`, beside
`qr_svg`, 2026-12-23), so the phone app can hand them to a watch, which has no camera
(`WATCH_APP_PLAN.md`); with a TV picked it carries neither. The words are six, and a phone not confirmed within 15 minutes never
gets in. Why the code need not be secret: `ANDROID_APP_PLAN.md` item 2.

**A new phone works only once the owner confirms it** (A5a): the device row starts pending
(`confirmed_at` null), the device guard refuses it with "waiting for the owner to confirm this
phone", the session mint refuses it, and a session bound to it does not authenticate. The
owner confirms with `POST /api/owner-devices/{id}/confirm` after the list's `words` match the
phone. The owner's session is enough (owner, 2026-12-22; `ANDROID_APP_PLAN.md`).
The `login` context enrollment runs under may write the table, so a trigger (migration
0253) holds it to the seen-stamp columns, lets only an owner session set `confirmed_at`, once
and never at insert, and lets no one un-revoke a phone.
Device settings → Phones & watch (A5b) shows the words beside a Confirm button. The box's screen is reachable by everything
in the host network namespace (cast, minecraft, any host process), which can read a QR while a
window is open and win the race to it, so the screen alone is not proof of presence; an owner
confirmation is. The box also refuses to close over a phone just
added, so its words cannot be hidden.

The `wall-enroll` token lives alone in the `enroll_secrets` volume, which only the api and the
wall mount: the `internal_secrets` tokens are also readable by the cast sidecar and mosquitto,
and the screen hands out the code.

The proof is the owner's confirm, not the code. The enrollment secret is never derived from stored
data (an early draft keyed it on `hash_key(owner_key)`, which debug `/sql` can read), and the
owner key is never typed into the app.

**The enroll route is also LAN-only**: the `lan` ingress marker, a private address that is not the
`cloudflared` container's, nothing carrying Cloudflare's header, and inside the owner's home subnet
where that setting is set (changed only from home). Since a session alone confirms, this is what
keeps a phone away from home out. The one address that proves nothing is docker's gateway, which
Caddy sees when docker relayed the connection (over IPv6, or from the box itself). It enrolls only
with a code read off a TV or the box's screen, never one handed to a browser, whose holder may be
anywhere (`_from_home_network`). Left open until then: a stolen session, a way in through the
gateway and a house camera that can see the TV would together do. What the live box sees for a phone at home is logged at each
enrollment (`owner_enroll.from`). The first real phone (2026-12-22) showed as the gateway, so refusing it outright would
have left the owner unable to pair; that waits until the app pairs over IPv4. Once paired, the app asks the box for its
IPv4 address (`GET /api/owner-devices/home-address`) and dials that first (`HomePath`), so its own address shows. In
direct mode (no tunnel), set the home subnet: a router may put its own address on what it forwards.

Importing a backup and changing the home subnet or public address refuse the gateway already
(`client_ip.from_home`), and Data → Restore shows the address the box saw. The tunnel must keep that
true: a phone away from home never reaches Caddy with a private address of its own choosing.

### 3.6 The Android app

A separate **owner flavor** of the existing module (`applicationId` `com.jbrain.owner`), so it
installs beside the current APK: pairing and location engine on a phone
are not wiped by the signing switch below. Built on `OwnerActivity`, `OwnerWebViewClient`,
`NavigationPolicy`.

- **Trust: the box's CA, positively.** The owner flavor's `network_security_config` gives
  `owner.jbrain.home.arpa` a `domain-config` whose only trust anchor is the owner CA certificate
  and a `pin-set` on its SPKI. The cert chain is then *valid*, not an error the app clicks
  through: service workers register, the HTTP cache works, and no system or MDM CA can stand in
  for the box. The owner CA's public certificate is baked into the owner build from a repository
  file the box's CA is copied into once after Wave A (public data; an agent can do it through
  the debug API). The QR's CA hash is checked against the baked one. S0 confirmed WebView honors
  both the anchor and the `pin-set`. A pin failure surfaces in `onReceivedSslError`, so that
  callback always cancels for the owner host: proceeding there would bypass the pin. (The
  `onReceivedSslError` SPKI-pin fallback is dropped: S0 showed Chromium refuses the service
  worker on that origin, as expected.)
- **Client cert:** `onReceivedClientCertRequest` answers with the Keystore key: EC P-384 with
  `DIGEST_SHA384` (TLS 1.3 pairs a P-384 key with `ecdsa_secp384r1_sha384`), in the **TEE, not
  StrongBox**, because StrongBox makes only P-256 keys and the box refuses those (§3.1). The key
  stays non-exportable. `clearClientCertPreferences()` on revoke.
- **Tunnel service.** A foreground-capable `Service`, not the activity, runs the loopback
  CONNECT proxy and the gateway client. Two consumers:
  - the WebView, through androidx.webkit `ProxyController` with a **reverse-bypass** rule so
    only `owner.jbrain.home.arpa` is proxied (`setProxyOverride` is process-wide). New dependency `androidx.webkit`, gated on
    `WebViewFeature.isFeatureSupported`, set before the first `loadUrl`;
  - native HTTP (OkHttp) for the **notification relay**, downloads and anything else outside
    the WebView, with the same CA trust and Keystore key. `NotificationRelayService` moves onto
    it; today it reads the WebView cookie and opens the notify SSE against the public host.
- **Loopback is not private.** Any app on the phone can reach `127.0.0.1`. The proxy listens on
  a random port and demands a per-launch credential, answered in `onReceivedHttpAuthRequest`
  (it is called for a 407), and refuses every host but the owner origin.
- **Reconnect** on network change (a stale h2 socket shows as a main-frame error), and a plain
  "can't reach your box" screen when both routes fail.
- **Parity work** the WebView needs that the PWA got from the browser: an `ACTION_SEND` intent
  filter for the share target, a `WebChromeClient` with `onShowFileChooser` for uploads and
  camera, `DownloadManager` replaced by the tunnel service, native notifications from the relay.
- **Links that leave the app** must not carry the private origin. Share links, chat shares,
  jcode shares, map shares, the pairing payload (`u: window.location.origin`) and external-LLM
  URLs are built from `window.location.origin` today; they switch to a **public base URL**
  setting.
- **Signing and updates.** *Superseded: the box signs the app (`ANDROID_APP_PLAN.md` change 8).* Today every CI run generates a new debug key, so no update is
  checked against a stable signer. The owner flavor gets a **stable release key** held as a
  GitHub Actions secret, backed up offline by the owner, APK Signature Scheme v3 so the key can
  later rotate, `versionCode` from `github.run_number`, and its own release asset. The app
  checks the GitHub release for updates (not through Cloudflare) and installs through
  `PackageInstaller` with the owner confirming; Android refuses an update signed by any other
  key. GitHub is trusted for the app exactly as it already is for the box's code.

## 4. What it protects, and what it doesn't

| Threat | Today | After Wave F |
|---|---|---|
| Cloudflare or a Cloudflare-account attacker reads or alters owner traffic | Yes | No: ciphertext only |
| Edge-injected JS in the owner app / a tampered PWA update | Yes | No: assets arrive over the box-CA channel |
| Stolen `CLOUDFLARE_TUNNEL_TOKEN` or repointed tunnel ingress (to `proxy:8443`, `proxy:443` by SNI, or `api:8000`) | Owner phishing and traffic | Ciphertext; mTLS and the LAN rules hold. Pointing at `api:8000` skips Caddy's `/api/coder/llm*` and `/api/coder/mcp*` 404s and body caps, as it would today |
| Leaked owner key used from outside | Full access | Nothing from outside: login is LAN-browser only and enrollment needs the home network, plus a code (the box's screen, a TV or the PWA) |
| Stolen owner session cookie | Full access for up to a year | Useless off the enrolled device |
| Debug grant seen in transit | Owner-grade bearer until expiry | After Wave E, the agent's own key never leaves it; nothing replayable crosses Cloudflare |
| Stolen unlocked phone | n/a | No gate in the app yet (`ANDROID_APP_PLAN.md` change 9); 30-day sessions; revoke from a second device or at the box |
| Cloudflare blocks or drops the connection | Outage | Still an outage (LAN path keeps working) |
| GitHub compromise (box code, APK signing secret) | Trusted | Still trusted |

Share links, intake links, OwnTracks and panels keep using the public
host as today; share links carry no owner privilege. jcode previews open in the external
browser on the public host as today; they carry no owner session (the preview proxy reads no
cookie).

## 5. Waves

- **S0 — spike, go/no-go. ✅** The spike was a separate test APK (`com.jbrain.tunnelspike`, deleted with the old app
  in wave H of `ANDROID_APP_PLAN.md`; its code is in git history) that
  carried its own stand-in box: a loopback TLS server that demands a client cert, behind an
  in-app CONNECT proxy, with a test CA as the owner host's only anchor. It runs the checks below
  in two stages (the design, then the fallback) and produces a report to paste back. The
  Cloudflare and on-box checks are not in the APK; they fold into B. On a real phone: WebView honors the owner flavor's
  `network_security_config` trust anchor and `pin-set` for the owner origin (else the §3.6
  fallback, and confirm Chromium refuses the service worker there); reverse-bypass
  `ProxyController` carries HTTPS, WebSockets, SSE and service-worker fetches, including a cold
  start where the first wss/SSE races the main frame; `onReceivedClientCertRequest` with a
  StrongBox key, and its handshake latency; HTTP/2 over CONNECT and reconnect on network
  change; a WebSocket byte pump through the Cloudflare tunnel stays up for real use and real
  upload sizes; the phone validates `jbrain.local` by the LAN-root hash. On the box, through the
  debug API: whether Caddy sees real LAN client addresses (§3.5 says what happens if not).

  **Result, 2026-10-17 (Pixel 10 Pro, Android SDK 37, WebView 155): go.** On the design stage
  every check passed: secure context, service worker registered and controlling the page with
  fetches through it, fetch, SSE and a WebSocket echo (also when racing the main frame on cold
  start), the server saw the Keystore key's SPKI, the wrong-pin host was blocked, and internet
  traffic bypassed the proxy (reverse bypass). The key is **StrongBox**; a signature averages
  37 ms and the client-cert callback proceeds in 67 ms. The proxy's 407 challenge was answered
  once through `onReceivedHttpAuthRequest`. The fallback stage confirmed the service worker
  fails on a cert-error origin, so it is dropped. Not covered by the APK, and moved into B: the
  Cloudflare WebSocket pump, HTTP/2 over CONNECT, reconnect on network change, `jbrain.local`
  validation by the LAN-root hash, and whether Caddy sees real LAN addresses.
- **A — box: keys, owner site, devices, enrollment. ✅** §3.1 one-shot key generation and the
  two volumes; §3.2 snippet argument on every site, the `:8443` site rendered only when its
  files exist, `caddy validate` in CI and the real-Caddy header test;
  `owner_devices` + RLS isolation test; the §3.5 arm route, the wall's loopback QR view, the
  enroll route and the home-subnet setting; device- and user-bound sessions in the repo lookup;
  Settings → Devices; the public-base-URL setting and the link builders that use it. Security
  paths at 100% coverage. Built in five PRs: **A1 keys ✅** (`jbrain/owner_tunnel/keys.py`,
  the `owner_keys` and `owner_site` volumes, the `owner-keys ensure` one-shot in update and
  install; the owner CA carries a name constraint to the owner host), **A2 owner site ✅** (`deploy/proxy-owner-conf.sh`;
  `X-JBrain-Ingress`/`X-JBrain-Device` on every site, read by `client_ip.ingress` and
  `device_key`; `test_owner_site.py` runs the real Caddyfile in a pinned Caddy, in CI too;
  PROXY protocol waits for the gateway in B), **A3 devices and bound sessions ✅**
  (`app.owner_devices`, `device_sessions.device_id`; `OwnerDeviceGuard` refuses any
  owner-site `/api` request or socket not from an enrolled, unrevoked phone, and holds that
  check for the request's life, so a revoke ends the phone's open streams and sockets at once;
  `POST /api/owner-devices/session` mints an owner session bound to that phone (one live per
  phone), which authenticates only with its key and idles out after 30 days, while an unbound
  session never works over the owner site; list, rename and revoke, with revoke ending the
  phone's sessions), **A4 enrollment, box side ✅**
  (`jbrain/owner_tunnel/enrollment.py`: the arm routes, the screen routes
  `/internal/owner-enroll*` behind their own `wall-enroll` token that render the QR as SVG,
  `POST /api/owner-devices/enroll` with both MACs, the LAN and subnet rules and a rate limit,
  and a reject that revokes a mismatched phone), **A4b the wall's QR screen ✅**
  (`deploy/wall/enroll.html` on `:8802`, published to the box's loopback only; the box's
  browser opens `http://localhost:8802/`, which frames the wall and covers it with the QR
  while a window is open; Esc closes, R rejects; arming is Settings only),
  **A5a the owner's confirm ✅** (a new phone stays pending until the owner confirms it, §3.5;
  and the owner site signs in only through `/api/owner-devices/session`: the guard refuses any
  other response there that sets a session cookie, the owner-key login and the redeem routes
  included), **A5b Settings → Devices ✅** (`frontend/src/screens/DevicesSettings.tsx`, the
  page in `docs/mocks/owner-devices/b-devices-page.html`, chosen 2026-10-19 over an Access card
  and a guided sheet; arm, confirm, rename, revoke, the home subnet) and **A5c the public base
  URL ✅** (`jbrain/public_base.py`: the owner's setting at `/api/owner-devices/public-url`,
  changed from home only and checked to be an https origin, with `JBRAIN_PUBLIC_BASE_URL` the
  fallback, then the installer's domain (`JBRAIN_DOMAIN`, `public_base.setup_value`, since
  2027-01-02: without it the PWA's links named the owner site's home-only host); the Gmail redirect, debug-token payload, external-LLM URL, JShare links and the
  QR use it, and the PWA's share builders use `publicOrigin()`). The box backup and restore
  carry both CAs (§3.1), which closes the wave.
- **B — box: the tunnel gateway ✅ (as wave T of `ANDROID_APP_PLAN.md`).** §3.3, tested with a device key
  against real Caddy.
- **C — Android: owner flavor, tunnel service, trust, release signing (moved to `ANDROID_APP_PLAN.md`).** Everything in §3.6.
  JVM tests for the reverse-bypass rule, the proxy's host gate and credential, the QR payload,
  both MACs, and the relay's OkHttp trust. Sideloadable from its GitHub release asset, beside
  the existing APK.
- **D — side by side (moved to `ANDROID_APP_PLAN.md`).** The owner uses the app daily while the public PWA stays as it is. Ops
  shows tunnel health per device. A second device is enrolled. Checklist to sign off:
  notifications, share target, uploads and camera, downloads, the jcode and jlaunch terminals,
  link sharing, Gmail connect (its OAuth callback lands on the public host, so the app needs a
  hand-off), back gesture, and the update path from a GitHub release. Also, from the first real
  enrollment: the client address the enroll route saw (the debug API reads it), which settles
  whether the docker gateway can be refused (§3.5).
- **E — debug access through the tunnel. ◻️** Remote agents cannot run the app. The agent
  generates its own key and sends a CSR; the owner approves it in the app, which shows the
  fingerprint, and the box issues a short-lived client cert (Caddy enforces `notAfter`, and so
  does the api). Debug certs live in their own table and kind, map to the existing
  `capability_token` scope through `current_debug_principal`, keep today's suspend and revoke,
  and are refused by the enroll, login and retirement-toggle routes. The agent's client opens
  the §3.3 gateway and the inner TLS, trusting the owner CA. First step: confirm the cloud
  environment's egress proxy carries a long-lived WebSocket upgrade to the public host. When it
  works, the bearer form of the debug token is turned off. (F landed first by the owner's choice, 2026-12-28; the bearer stays public until this lands.) Planned to land before F so nothing
  owner-grade is left on the public host at retirement.
- **F — retire public owner access. ✅ (2026-12-28, ahead of E by the owner's choice:** *"Totally
  okay to lose browser access outside the home. Let's standardize the Android as the only way
  that we're using it remotely."*) As built: `POST /api/auth/session` takes the key only when
  `home_only.owner_key_allowed` (from home through Caddy and never on the app's own site, or a
  caller inside the api's own container; any other peer is refused), and `auth.service.authenticate` refuses an owner session bound to
  no phone wherever `client_ip.from_internet` holds (the public site, anything the connector
  carried to any site or straight to the api, anything with Cloudflare's client header), on
  every HTTP route and socket. The sign-in page asks `GET /api/auth/sign-in-here` and points
  away-from-home browsers at the app. Gmail's OAuth callback lands on the public host with no
  owner session, so it is credentialed by its single-use, 15-minute state alone, and bound by
  PKCE (S256) so the edge, which carries the callback and sees the state, cannot finish the
  flow with a code from its own consent. "Is this the internet?" fails closed: it is decided by
  where a request entered (through Caddy, which site, no Cloudflare header, on the LAN site an
  address that is none of the box's container networks), never by recognizing the connector,
  whose address is learned by a lookup that can lag a recreated container. Migration 0418 signs
  out every owner session bound to no phone, since the edge carried all of them. The LAN ports
  (443, 8443, 8444) are published on IPv4 alone: docker relays an IPv6 connection itself, so
  Caddy saw its gateway for a phone at home (the first enrollment, 2026-12-22), which home-only
  sign-in must refuse; with no IPv6 listener a browser falls back to IPv4 and shows as itself. Share links,
  intake and seat links, the feed, panels, the external-LLM endpoint and the debug bearer token
  are untouched; the bearer stays until E. Not built: a retirement toggle (the owner wanted it
  gone, and home sign-in is the way back) and the proxy-config rollback (no Caddy change).
  The original text: on `hopkinsbrain.com`, owner-key login and unbound owner
  sessions are refused, decided by the ingress marker, never by `Host`; the owner screens say
  "open the JBrain app". Owner login stays on `jbrain.local` from a browser at home. The
  toggle and debug-grant minting accept only the owner principal on a bound device session or a
  `lan`-ingress request, never a debug principal and never `owner-tunnel` ingress alone. Ops →
  Update keeps the last known-good proxy config so a bad Caddy render rolls back. Precondition:
  two enrolled devices. On-box sign-off.

## 6. Owner decisions

- **Phone key: P-384 in the TEE, not P-256 in StrongBox (owner decision, 2026-12-06).** Taken
  after the NSA's December 2026 PQC advisory: P-256 is the curve it points away from, and a TEE
  key is still non-exportable. See §3.1 and §3.6.
- **Break-glass when away from home: none (owner decision, 2026-10-17: *"No remote recovery
  needed"*).** If every enrolled device is lost or the app breaks while away, owner access waits
  until the owner is home: re-enroll at the box's screen, or sign in at `jbrain.local`. No
  recovery code reopens public owner login, so Cloudflare never re-enters the trust path.
- **Laptop after retirement.** Default: browser at `jbrain.local` on the home network only.
- **iPhone.** Out of scope; the design is Android-specific (proxy override, Keystore).

## 7. Non-negotiables touched

RLS + isolation test for `owner_devices` and the debug-cert table (#3); key files via the
storage abstraction (#2); tests in the same PRs with security paths at 100% (#5);
`cryptography`, `androidx.webkit` and the Caddy testcontainer in `scripts/dev-setup.sh` (#8);
every operator step PWA-, app- or box-screen-operable, including key generation and renewal, the
home subnet and the retirement toggle (#10).

## 8. Open questions

- ~~Does WebView honor `pin-set` as well as the trust anchor for the domain?~~ Yes (S0).
- ~~StrongBox handshake latency on the owner's phone.~~ StrongBox present; 67 ms per client-cert
  handshake (S0). Superseded by the move to P-384 (§3.1): the key now lives in the TEE, whose
  handshake latency Wave C measures.
- ~~Is the single uvicorn worker enough for the doubled hop?~~ Yes (§3.3).

## 9. Review record

Four reviews (security, Android feasibility, box fit, rollout and recovery) ran on the first
draft. What changed because of them:

- **Enrollment MAC reflection** and a **secret derived from stored data** (readable by debug
  `/sql`): replaced by the QR's one-time code with direction-labeled MACs (§3.5).
- **Pinning through `onReceivedSslError`** left the origin in a cert-error state, which blocks
  service workers and only checks when a cert is *untrusted*: replaced by a positive
  `network_security_config` trust anchor, with the old path as the fallback (§3.6).
- **`ProxyController` is process-wide**: reverse-bypass for the owner host only (§3.6).
- **The notification relay and downloads bypassed the tunnel**: a shared tunnel service (§3.6).
- **Loopback proxy reachable by other apps**: random port plus a per-launch credential (§3.6).
- **Caddy mechanics** (`header_up` placement, the fingerprint changing on re-issue, key
  generation order, the CA key reachable by Caddy, client IP collapsing to the api):
  §3.1–§3.3.
- **RLS policy and session binding at every `authenticate` call site**: §3.4.
- **Links built from `window.location.origin`**, the release-signing uninstall, and the Wave D
  parity list: §3.6 and Wave D.
- **No remote way back after retirement**, the toggle reachable by a debug principal, and debug
  access still public at retirement: Waves E and F swapped; the owner chose no remote
  break-glass (§6), and a second enrolled device is a precondition of F.
- **Debug private key shipped inside the payload**: the agent makes its own key and CSR (Wave E).
