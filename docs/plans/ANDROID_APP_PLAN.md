# New Android app: the PWA in a phone shell, paired from a TV, direct at home (in progress)

> **Status:** In progress · **Last verified:** 2026-12-22 · **Waves:** H◻️ T◻️ N◻️ L◻️

The owner, 2026-12-22: delete the current Android app and build a new one that embeds the PWA;
ask Jerv to show a pairing code on the TV and scan it; a direct connection on the home network, a
tunnel through the internet away from it; notifications and better location control. This plan
replaces waves B, C and D of `OWNER_TUNNEL_PLAN.md`, whose wave A (keys, owner site, devices,
enrollment) it builds on. Waves E and F stay there. Direction boards: `../mocks/android-app/`.

## Waves

- **H (home) ◻️** The new app with the PWA embedded, TV pairing, the direct connection at home,
  signed installs and updates from the box. The old app's code and the family map are deleted.
- **T (tunnel) ◻️** The gateway of `OWNER_TUNNEL_PLAN.md` §3.3, automatic switching between paths,
  and a throughput check on large uploads.
- **N (notifications) ◻️** A stored outbox with per-phone acks, kinds, and the app's own
  connection. Battery and delay measured for a week.
- **L (location) ◻️** Modes, pause, on-demand precise fixes, history switch, place reminders. Then
  the last box support for the old app goes.

## Owner decisions (2026-12-22)

- Start wave H.
- Notifications use the app's own connection. No Google wake-up; raise it again only if a week of
  real use shows a battery or delay problem.
- The family map and family apps are retired. The new app is for the owner's phones only.
- Stored family location history is kept unless the owner asks to erase it.

## What already exists on the box (wave A, merged)
- Owner CA, enrollment CA, P-384 keys (`owner_tunnel/keys.py`); the mTLS owner site on Caddy :8443
  (`deploy/proxy-owner-conf.sh`), private origin `owner.jbrain.home.arpa`.
- `app.owner_devices`, device-bound owner sessions, `OwnerDeviceGuard` (revoke ends live streams at once).
- Enrollment window, QR payload v1, MACs both ways, fingerprint words, owner confirm (`owner_tunnel/enrollment.py`,
  `api/owner_devices.py`); the box-monitor QR screen (`deploy/wall/enroll.html`); Settings -> Devices.
- Not built: the tunnel gateway (B), any Android side beyond the S0 spike.
- S0 (Pixel 10 Pro, 2026-10-17) passed on WebView: trust anchor + pin, proxy override with reverse bypass, service
  worker, fetch, SSE, WebSocket, client cert. It used a P-256 StrongBox key, and the design is now P-384 in the TEE.
  Re-check with the P-384 key and targetSdk 37.

## Design changes from OWNER_TUNNEL_PLAN
1. **New app, not a flavor.** New module and application id `com.jbrain.app`. Move over, with their tests, only
   `SamplingPolicy`, `FixGate`, `FixQueue`, `NavigationPolicy`.
2. **Pairing code on a TV.** New jerv tool (not `cast_to_tv`, which stores the frame as a chat image and a notice).
   It arms the window, renders the QR frame in memory, casts it, and takes it down when the code is spent, the
   window closes or the owner taps. Never write the frame or payload to chat, blobs, notices or logs; the model sees
   only the TV name and expiry. Keep the TV gate (never over a show). Start the clock when the TV reports the frame
   up. Owner-driven live chats only: not tasks, helpers or sub-agents; rate limited. The tool cannot confirm.
   This relaxes "the box's own monitor is the only place a QR is shown" (section 3.5) at the owner's request of 2026-12-22.
   The frame crosses the LAN over plain HTTP at a random address, so the owner's confirm of the words is the proof,
   as it already is for the monitor. Security review this change.
3. **Direct at home.** Publish :8443 on the LAN, as :8444 is, so the app's CONNECT proxy opens plain TCP to it and
   the WebView's TLS ends at Caddy with no gateway hop. mTLS remains the gate. The PROXY-protocol wrapper must accept
   that header from the api only. Changes the recorded rule that 8443 is never published: security review.
4. **Path choice** in the app's proxy, per connection: on Wi-Fi or Ethernet try home first (jbrain.local, then the
   last address that worked) with a short head start, then the tunnel. The owner-CA pin rejects any other host at that
   address. Re-decide on every network change. Same origin on both paths, so cookies and storage carry over.
   Chat runs already resume (`/api/chat/runs/{id}/stream?after=`); check every other stream reconnects.
5. **Native bridge.** Today no JS interface exists. Use `addWebMessageListener`, owner origin and main frame only,
   with a small fixed command list. "This phone" is a native screen; the page can only open it.
6. **Notifications.** `NotifyBus` is memory-only and drops events when no phone is connected. Add a stored outbox
   (RLS, isolation test) with per-device acks and catch-up. `NotificationRelayService` is a `dataSync` foreground
   service in an app targeting 35, which Android 15+ caps at 6 hours in 24: use `specialUse`. Longer keepalive than
   the current 25 s SSE comment, under Cloudflare's ~100 s idle limit. Ask for the battery exemption, which keeps
   network in Doze. Existing kinds come from tasks, reminders, renders, radio, jmolt; add "jerv needs you".
   `jbrain.push` already has a content-free FCM sender if the Google wake is chosen.
7. **Location.** Link an owner device to a location subject and accept fixes over the owner site, into
   `location_fixes` through the existing ingest (geofences and dedup come with it). Modes, pause and switches are
   enforced on the phone. The on-demand fix in the maps plan (not in the repo yet) gains a native
   responder that works with the app closed. Location reads stay full-owner only.
8. **Install and update.** CI builds a release APK with a stable key, v3 signing, `versionCode` from the run number.
   Ops -> Update fetches it; the box serves it to the app over the owner site, and at home to a new phone. The app
   checks the signer before `PackageInstaller`. `UPDATE_PACKAGES_WITHOUT_USER_ACTION` may allow promptless
   self-updates; always handle `STATUS_PENDING_USER_ACTION`.

## Android facts checked 2026-12-22 (developer.android.com)
- targetSdk 37 needs the `ACCESS_LOCAL_NETWORK` runtime permission for any LAN connection, `.local` lookups included;
  a WebView inherits it. When denied, TCP usually times out.
- targetSdk 37 turns Certificate Transparency on by default: test the owner host, and opt it out in the network
  security config if needed.
- `specialUse` lists no runtime prerequisite and no time limit. `location` started from the background needs
  ACCESS_BACKGROUND_LOCATION.
- Developer verification goes global in 2027. A limited distribution account is free, needs no government ID, and
  covers 50 devices that each authorize it.

## WebView parity checklist
File chooser and camera, microphone (dictation, voice messages), geolocation, downloads, fullscreen video,
`window.open`, share out (the page falls back when `navigator.share` is missing, so the app must supply it), share in
("Send to panel"), external links and Gmail sign-in in the browser, haptics, back gesture (`window.__jbrainBack` and
the `JBrainOwner` user-agent marker exist), jcode and jlaunch terminals.

## Removing the old app and the family map
Owner, 2026-12-22: "The whole family map and family apps are being deprecated."

**Wave H.** `android/app`, `android/spike`, the old jobs in `.github/workflows/android.yml`, the `android-latest`
assets, `android/README.md`. Family map: `frontend/dash.html`, `dash.tsx`, `MemberDashboard`, the Caddy `/dash`
rewrite, `/session/mint`, `api/member.py`, the member side of `api/live.py`, `api/family.py`, `jbrain/family`,
the family controls in `LocationScreen`, and `jbrain/push` (only family pokes and task pokes use it).
The MQTT broker is an opt-in profile: check over the debug API whether the box runs it, and whether the owner's own phone
reports through it, before removing it.

**Not in wave H.** The HTTP OwnTracks ingest, device keys and pairing codes. If the owner's own phone reports through the
old app, these feed his presence line, trail, timeline and place crossings. Remove the phone part in the location
step, after the new app's fixes are confirmed arriving.

**Keep.** `location_fixes`, `place_geofence`, `geofence_state`, crossings, presence, digest, trail and the owner
location tools; `current_location` (jerv and Dave), which reads the position the PWA sends with the message and never
touches the family tables; device keys for room panels (`api/endpoint.py`, `api/jpanel.py`).
`api.live.origin_allowed` is imported by the jcode, jlaunch and coder terminals: move it before deleting that module.
`view_scope`/`viewer_may_see` sit inside RLS policies (0067, 0072, 0243, 0247): replace the policies in the same
migration that drops the tables, and keep the isolation tests.

**History.** Dropping family code erases nothing in `location_fixes`. Deleting a phone does: `subjects` cascades to
its fixes and geofence state. No migration or cleanup may delete a family subject. Erasing family history is a
separate step that needs the owner's explicit yes. Dropping `view_audit` erases the who-looked-at-whom log; tell the owner.
Revoking (not deleting) a phone makes the old app clear its key and stop tracking at its next upload.

## Gates
Each GUI wave still needs its three interactive mocks (PROCESS.md); the two boards here only set the direction.
Security paths at 100% coverage; a separate security review for pairing, port 8443, the gateway and the bridge.
