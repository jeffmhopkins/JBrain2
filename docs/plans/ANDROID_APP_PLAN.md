# New Android app: the PWA in a phone shell, paired by a scanned code, direct at home (scheduled)

> **Status:** Scheduled · **Last verified:** 2026-12-23 · **Waves:** H◻️ T◻️ N◻️ L◻️

The owner, 2026-12-22: delete the current Android app and build a new one that embeds the PWA;
show a pairing code and scan it; a direct connection on the home network, a
tunnel through the internet away from it; notifications and better location control. This plan
replaces waves B, C and D of `OWNER_TUNNEL_PLAN.md`, whose wave A (keys, owner site, devices,
enrollment) it builds on. Waves E and F stay there. Direction boards: `../mocks/android-app/`.

## Waves

- **H (home) ◻️** The new app with the PWA embedded, pairing by code, the direct connection at home,
  signed installs and updates from the box. The old app's code and the family map are deleted.
  Built: pairing, :8443, and the app itself (`android/README.md`); the old app's code is gone. Also built: the box's own
  owner CA in the build, signed installs and updates. Left: a run on a real phone, the family map.
- **T (tunnel) ◻️** The gateway of `OWNER_TUNNEL_PLAN.md` §3.3, automatic switching between paths,
  and a throughput check on large uploads.
- **N (notifications) ◻️** In detail in `OWNER_NOTIFICATIONS_PLAN.md`: the stored outbox with
  per-phone acks (built), channels and replies (built), the phone's own alarm system, and the
  app's side. Battery and delay measured for a week.
- **L (location) ◻️** Modes, pause, on-demand precise fixes, history switch, place reminders. Then
  the last box support for the old app goes.

## Owner decisions (2026-12-22)

- Start wave H.
- Pairing starts from **Settings → Devices in the PWA, not from jerv**: a control shows the code for 5 minutes, on a
  TV he picks or on that screen, and he scans it with the app.
- Pairing screens: **A, camera first** (`../mocks/android-pairing/`).
- Notifications use the app's own connection. No Google wake-up; raise it again only if a week of
  real use shows a battery or delay problem.
- The family map and family apps are retired. The new app is for the owner's phones only.
- Stored family location history is kept unless the owner asks to erase it.

## What already exists on the box
Wave A of the tunnel plan, with both CAs in the box backup and restore since wave H (2026-12-22): losing them makes
every phone re-enroll and makes a build that carries the old CA useless. The downloadable export leaves them out, since
any owner session can fetch it.

- Owner CA, enrollment CA, P-384 keys (`owner_tunnel/keys.py`); the mTLS owner site on Caddy :8443
  (`deploy/proxy-owner-conf.sh`), private origin `owner.jbrain.home.arpa`.
- `app.owner_devices`, device-bound owner sessions, `OwnerDeviceGuard` (revoke ends live streams at once).
- Enrollment window, QR payload v1, MACs both ways, fingerprint words, owner confirm (`owner_tunnel/enrollment.py`,
  `api/owner_devices.py`); the box-monitor QR screen (`deploy/wall/enroll.html`); Settings -> Devices.
- Not built: the tunnel gateway (B).
- S0 (Pixel 10 Pro, 2026-10-17) passed on WebView: trust anchor + pin, proxy override with reverse bypass, service
  worker, fetch, SSE, WebSocket, client cert. It used a P-256 StrongBox key, and the design is now P-384 in the TEE.
  Re-check with the P-384 key and targetSdk 37.

## Design changes from OWNER_TUNNEL_PLAN
1. **New app, not a flavor.** New module and application id `com.jbrain.app`. Move over, with their tests, only
   `SamplingPolicy`, `FixGate`, `FixQueue` (with the `LocationReport` it stores), `NavigationPolicy`.
2. **Pairing code from Settings. Built.** Settings → Devices → Add a phone: pick a TV or this screen, then *Show the code for 5
   minutes*. No agent tool is involved, so no model sees any of it. For a TV the api renders the QR frame in memory and
   casts it through `cast.screens`, the api's one way onto a TV, never through the notice path (`cast.service` stores
   its frame as a blob and a record). The code goes down
   when it is spent, the window closes or the owner taps Stop. Never write the frame or payload to blobs, notices or
   logs. Keep the TV gate (never over a show). The box monitor's QR stays as it is.
   - **Threat model.** Section 3.5 of the tunnel plan shows the QR only on the box's loopback, so seeing it takes the
     monitor. Now any owner session can read it, and on the
     public address Cloudflare could too. A TV frame crosses the LAN over plain HTTP, its address can be read from the
     TV's media status by other LAN devices, and the cast sidecar holds the code, which `wall-enroll` was kept apart to avoid. Treat the code
     as no secret: enrolling still takes the home network, and getting in takes the confirm below. The owner chose this
     on 2026-12-22.
   - **Confirm takes the owner's session, and no owner key** (owner, 2026-12-22). It used to ask for the key typed
     again, unless it came from a paired phone. The key is shown once and not kept, so the first phone could never be
     confirmed. What is left against a stolen session: the phone has to enroll from the home network, and the owner sees
     every phone in the list and can revoke it. A code shown in the PWA rather than on a TV is
     good only from an address that is certainly home (`_from_home_network`), so a stolen session away from home cannot
     use one by itself. Accepted: a stolen session plus a device on the home network (a PC paired with JControl counts) can add a
     phone, which outlives the session until it is revoked.
   - **More words, and waiting phones lapse.** Five words were 40 bits, sized for a two-minute race at the monitor. With
     the code easier to read, an attacker could swap in a phone whose key was ground to show the same words. So: six
     words, made from the key and the box's random id for that enrollment (`enrollment.fingerprint`), so no key can be
     prepared to match. The app makes its words the same way and never shows any the box sent. A phone not confirmed in 15 minutes never gets in.
   - **The phone checks the box.** A LAN attacker can cast a fake QR. The app refuses a QR whose owner-CA hash is not
     the one baked into the build, before it makes a key or sends anything. That hash is public, so a fake QR can copy it
     and point the phone at a fake box, which would then search for a device id that makes the phone show the words of a
     phone the attacker enrolled. So the enroll reply carries `sig`, the owner CA key's signature over
     `enrollment.box_statement` (the QR's text, the phone's own MAC, the id, the certificates). **The app must verify it
     with the baked-in CA before it shows words or keeps anything**, putting in the text it scanned and the MAC it made
     itself, and stop if it fails. That also vouches for the QR's addresses. It makes a new key for every scan.
     The enroll request's TLS certificate is deliberately **not** checked: the LAN root can't be fetched before pairing,
     nothing secret is sent, and the signature is the proof. The QR's `lanRoot` is unused by the app.
   - **Take-down withdraws the code.** Stopping the frame also closes the enrollment window (unless a phone was just
     added, as today), and the cast sidecar drops the frame, whose URL used to outlive a stop.
   - **Clock.** The window goes from 2 minutes to 5, from the tap; a TV can take several seconds to wake.
3. **Direct at home. Box side built.** :8443 is published on the LAN, as :8444 is, so the app's CONNECT proxy opens plain TCP to it and
   the WebView's TLS ends at Caddy with no gateway hop. mTLS remains the gate. The PROXY-protocol wrapper must accept
   that header from the api only, and nothing enforces that yet: the `edge` network has no fixed addresses, and allowing
   its whole range would let LAN clients that appear as the docker gateway forge an address. So 8443 is published
   **without** PROXY protocol, and wave T gives the gateway its own unpublished listener.
4. **Path choice** in the app's proxy, per connection: on Wi-Fi or Ethernet try home first (`HomePath`: IPv4 by
   name or as the box last gave it, then IPv6, then the last address that worked) with a short head start, then the tunnel. The owner-CA pin rejects any other host at that
   address. Re-decide on every network change. Same origin on both paths, so cookies and storage carry over.
   Chat runs already resume (`/api/chat/runs/{id}/stream?after=`); check every other stream reconnects.
5. **Native bridge.** Today no JS interface exists. Use `addWebMessageListener`, owner origin and main frame only,
   with a small fixed command list. "This phone" is a native screen; the page can only open it.
6. **Notifications.** `NotifyBus` is memory-only and drops events when no phone is connected. Add a stored outbox
   (RLS, isolation test) with per-device acks and catch-up. `NotificationRelayService` is a `dataSync` foreground
   service in an app targeting 35, which Android 15+ caps at 6 hours in 24: use `specialUse`. Longer keepalive than
   the current 25 s SSE comment, under Cloudflare's ~100 s idle limit. Ask for the battery exemption, which keeps
   network in Doze. Existing kinds come from tasks, reminders, renders, radio, jmolt; add "jerv needs you".
7. **Location.** Link an owner device to a location subject and accept fixes over the owner site, into
   `location_fixes` through the existing ingest (geofences and dedup come with it). Modes, pause and switches are
   enforced on the phone. The on-demand fix in the maps plan (not in the repo yet) gains a native
   responder that works with the app closed. Location reads stay full-owner only.
8. **Install and update. Built.** The box signs the app, not GitHub, so there is no signing secret for the owner to keep
   or for GitHub to leak. CI builds main unsigned and puts it on the `android-latest` release with its SHA-256, the
   version being the workflow's run number. Every update's `owner-keys ensure` (`owner_tunnel/app_release.py`)
   signs a new build with the box's own P-384 key (`app-signer.key`, made by the same command, in the box
   backup) under APK Signature Scheme v3 (`owner_tunnel/apk.py`; CI has Google's `apksigner` judge it). Settings → Devices
   offers it: a browser downloads it, and the app hands it to Android's installer (`Updater.kt`), which asks the owner and
   refuses any other signer or an older version. The **first** install comes through the owner's signed-in PWA, over
   whichever site it is open on; on the public one Cloudflare could swap it, so installing at home is the safer way.
   GitHub is trusted for the app's code, as it is for the box's.
   **A new web app needs none of this** (owner, 2026-12-22: no reinstall for every PWA update). The app shows the box's
   own web app, which looks for a new version whenever it comes back on screen and hourly, and reloads itself
   (`frontend/src/swUpdate.ts`), as the PWA does. The Android app is published only when its own code changes.
9. **No lock on the key yet.** The tunnel plan wanted a fingerprint or screen lock before the key can be used. The app
   does not ask: whoever holds the unlocked phone has the box until it is removed in Settings. A key that needs the
   owner's finger can't keep wave N's background connection alive, so an app lock over the screen is the likelier
   answer. The owner decides.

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
the `JBrainOwner` user-agent marker exist), jcode and jlaunch terminals, GrowBot's creature (a frame here gets no
camera, so the page hands its away link to `window.__jbrainCreature` and the app opens it as its own page; Back
returns to the app).

## Removing the old app and the family map
Owner, 2026-12-22: "The whole family map and family apps are being deprecated."

**Wave H, app.** `android/app`, `android/spike`, the old jobs in `.github/workflows/android.yml`, the `android-latest`
assets, `android/README.md`.

**Wave H, family map.**
- Frontend: `dash.html`, `dash.tsx`, `MemberDashboard`, `liveSocket.ts` (only the dashboard uses it), the
  `/api/member/*` client and mock code, the Caddy `/dash` rewrite.
- API: `api/member.py`, `api/family.py`, `api/session_bridge.py` with `mint_dashboard_session` and `MemberDep`,
  all of `api/live.py` and `locations/live.py` (their last client goes with the dashboard), `PUT /locations/places/{id}/share`
  and `set_place_shared`, `DASHBOARD_FEEDS` in `api/same_site.py`.
- Packages: `jbrain/family`, `locations/viewscope.py`, and `member_roster`, `member_places`, `member_timeline`.
- `jbrain/push`: `locations/geofence.py` calls it, and `main.py`, `locations/ingest.py`, `mqtt/consumer.py` and
  `api/owntracks.py` pass its notifier. Take those out first; the crossing detector itself stays.
- Live feed: the kept `api/owntracks.py` imports `locations/live.py` and publishes each fix to it, and `main.py` starts
  the broadcaster and `live_feeder`. Take those out before deleting the module.
- Tables: `view_scope`, `family_group`, `place_share`, `fcm_token`, `view_audit`, and the functions
  `app.visible_subjects()` and `app.viewer_may_see()`. The owner's own
  `GET /locations/fixes` writes `view_audit` through `record_view`: remove the call in the same PR.

`LocationScreen` stays whole: it has no family controls, only phone pair, rename, revoke and delete, which the owner's
phone may need until wave L.

The MQTT broker is an opt-in profile: check over the debug API whether the box runs it, and whether the owner's own phone
reports through it, before removing it. While it stays, `api/mqtt.py` needs `ViewScopeRepo.may_view` replaced by an
owner-only rule before `view_scope` is dropped.

**Family phones keep reporting until they are revoked.** Deleting the map does not stop them. Revoking is the owner's
call: ask in wave H, before the map goes.

**Not in wave H.** The HTTP OwnTracks ingest, device keys and pairing codes. If the owner's own phone reports through the
old app, these feed his presence line, trail, timeline and place crossings. Remove the phone part in the location
step, after the new app's fixes are confirmed arriving.

**Keep.** `location_fixes`, `place_geofence`, `geofence_state`, crossings, presence, digest, trail and the owner
location tools; `current_location` (jerv and Dave), which reads the position the PWA sends with the message and never
touches the family tables; device keys for room panels (`api/endpoint.py`, `api/jpanel.py`).
`api.live.origin_allowed` is imported by the jcode, jlaunch and coder terminals: move it before deleting that module.
`view_scope`/`viewer_may_see` sit inside RLS policies (0067, 0243, 0247) and `visible_subjects()` (0072): replace the policies in the same
migration that drops the tables, and keep the isolation tests.

**History.** Dropping family code erases nothing in `location_fixes`. Deleting a phone does: `subjects` cascades to
its fixes and geofence state. No migration or cleanup may delete a family subject. Erasing family history is a
separate step that needs the owner's explicit yes. Dropping `view_audit` erases the who-looked-at-whom log; tell the owner.
Revoking (not deleting) a phone makes the old app clear its key and stop tracking at its next upload.

## Gates
Each GUI wave still needs its three interactive mocks (PROCESS.md); the two boards here only set the direction.
Security paths at 100% coverage; a separate security review for pairing, port 8443, the gateway and the bridge.
