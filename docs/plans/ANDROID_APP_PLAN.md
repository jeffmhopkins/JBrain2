# New Android app: the PWA in a phone shell, paired by a scanned code, direct at home (scheduled)

> **Status:** Scheduled · **Last verified:** 2026-12-30 · **Waves:** H◻️ T✅ N✅ L◻️

The owner, 2026-12-22: delete the current Android app and build a new one that embeds the PWA;
show a pairing code and scan it; a direct connection on the home network, a
tunnel through the internet away from it; notifications and better location control. This plan
replaces waves B, C and D of `OWNER_TUNNEL_PLAN.md`, whose wave A (keys, owner site, devices,
enrollment) it builds on. Waves E and F stay there. Direction boards: `../mocks/android-app/`.

## Waves

- **H (home) ◻️** The new app with the PWA embedded, pairing by code, the direct connection at home,
  signed installs and updates from the box. The old app's code and the family map are deleted.
  Built: pairing, :8443, and the app itself (`android/README.md`); the old app's code is gone. Also built: the box's own
  owner CA in the build, signed installs and updates. The family map's code, pages and tables are gone too.
- **T (tunnel) ✅** Away from home the app reaches the box through Cloudflare: the gateway of
  `OWNER_TUNNEL_PLAN.md` §3.3 and, in the app, `Tunnel` and `BoxPath` (item 4). It needs nothing set at
  Cloudflare. A phone paired before this learns the box's public address the first time the new app opens at
  home, or from the owner typing it once when the app can't find the box. Still to see on the real phone: moving between Wi-Fi and mobile data, and the battery.
- **N (notifications) ✅** In detail in `archive/OWNER_NOTIFICATIONS_PLAN.md`: the stored outbox with
  per-phone acks, channels and replies, and the app's side, all built. The phone's own alarm
  system was built too, then removed (owner, 2026-12-23): a timer or a wake-up is a reminder. Battery and delay are still to be measured for a week.
- **L (location) ◻️** Modes, pause, on-demand precise fixes, history switch, place reminders. Then
  the last box support for the old app goes. Built on the box (owner 2026-12-23: "have this Android app as the location
  source", "quickly set my location settings as available or not"): one switch, `app.location_sharing` (on, paused
  until a time of at most 7 days, or off), read and set at `/api/locations/sharing` and by the phone at
  `/api/locations/app/sharing`. The phone posts batches to `/api/locations/app/fixes`, which the owner-site guard's
  confirmed key authenticates with no session. The answer carries the switch, and a fix captured while it was not on is
  dropped, including one queued before a pause and sent after it. A paused or off switch also empties jerv's present: no
  position or presence line reaches the turn, and the "now" tools (`current_location`, `nearby_places`, `where_was_i`,
  `home_status`, `nearby_now`) say it is paused; past windows still answer. A phone links to the owner's existing location
  subject, so its history continues the old phone's (`PUT /api/locations/app/phones/{id}/history` moves it).
  `/api/locations/visits` turns fixes into stays and trips (`locations/visits.py`). Built in the app: the tracker service
  (`android/README.md` "Location"), which follows the switch and pauses from its notification.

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
   the WebView's TLS ends at Caddy with no gateway hop. mTLS remains the gate. It takes no
   PROXY-protocol header, which any LAN device could forge, and the gateway sends none.
4. **Path choice. Built** (`BoxPath`), per connection, for the page, notifications and location alike. Home is the default
   whenever the box is there (owner, 2026-12-23). On Wi-Fi or a cable, even one whose internet is down, the app
   looks for the box once per network (`HomePath`: the IPv4 address the box gave beside its name, then IPv6, then the
   last address that worked) and gives that 1.2 s before using the tunnel; on mobile data alone it goes straight to the tunnel. An
   address counts as home only if a certificate from the owner CA answers there, so a stranger's machine on another
   Wi-Fi does not cut the app off. When the box turns up late or the phone comes home,
   every connection in the tunnel, the notification stream included, is ended once it has been quiet for six seconds (or, after half a minute, for one) and is dialed again at home. Same origin on both paths, so cookies and storage carry over.
   The box takes only the post-quantum key exchange, which the WebView has but the platform's TLS may not, so the app's
   own connections (notifications, location, the search at home) speak a bundled Conscrypt that offers
   X25519MLKEM768 and nothing else (`BoxTls`). Without it Caddy refused every one with a single alert (2026-12-23). A machine
   that turns a handshake down anyway is tried by the page alone, until it hangs up on that too.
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
   refuses any other signer or an older version. The watch app (`docs/plans/WATCH_APP_PLAN.md` W3) rides
   beside it as `jbrain-watch-unsigned.apk`, published only when its own source changes, and is signed with
   the same key. The **first** install comes through the owner's signed-in PWA, over
   whichever site it is open on; on the public one Cloudflare could swap it, so installing at home is the safer way.
   GitHub is trusted for the app's code, as it is for the box's.
   **A new web app needs none of this** (owner, 2026-12-22: no reinstall for every PWA update). The app shows the box's
   own web app, which looks for a new version whenever it comes back on screen and hourly, and reloads itself
   (`frontend/src/swUpdate.ts`), as the PWA does. The Android app is published only when its own code changes.
   **Updates install themselves** (owner, 2026-12-24: "I really don't want to be sitting here updating the
   Android app every single time"). An app updating itself may skip Android's question
   (`UPDATE_PACKAGES_WITHOUT_USER_ACTION`, `setRequireUserAction(USER_ACTION_NOT_REQUIRED)`, API 31+), so after
   an Ops → Update the phone app asks the box (`AutoUpdate.kt`) at the notification stream's first answer, the box
   being back with its new build signed, and 30 s after it leaves the screen, and installs a newer build with
   nobody there. Never while it is on screen, nor after the screen went off over it (the owner is mid-task):
   the install ends the process, and `BootReceiver` starts listening
   and location again on `MY_PACKAGE_REPLACED`. The watch does the same on its charger, every six hours and never
   mid-talk (`UpdateJob.kt`). Where Android still asks, the build is let go and that version is left to the tap on
   Update, which no longer needs a second say either. **Ops → Updates** (owner, 2026-12-24: "I just want things to
   update when I say update ... things can be automatic at the same time"; mock `../mocks/update-controls/` A) has a
   row each for the box, the phone app and the watch, each with an *Include* switch, and one **Update now**
   (`backend/src/jbrain/box_updates.py`, `/api/ops/updates`). The switches only pick what Update now does, and
   nothing updates by itself (owner, same day: "if it's off it's off", then "Only when I tap Update now"): Update now
   starts the box's update if its switch is on, and marks the apps wanted for a day, so each app switched on installs
   quietly in that day (the phone when it leaves the screen, the watch on its charger). A switch off leaves its target
   out of everything. The apps learn it as `held` on `GET /app` and `/app/watch` (off, or no Update now in the day). All
   three start on. `ON_MEANS_BY_ITSELF` keeps the other reading one flip away: on would also let each go by itself, the
   box at 5 AM owner time when GitHub says `main` has moved, after jmolt's night. Each row shows its versions too
   (owner, same day): the box's running build, and for each app what it runs beside what the box offers. The apps
   say what they run with their update check (`?have=` on `GET /app` and `/app/watch`, kept as `app_version_seen_phone` / `_watch`);
   a build from before that shows as not reported until its next update. Closed, the card is one line saying what has
   an update waiting (owner, same day: "a collapsed one-liner unless I open it"); open, the phone's row offers
   *Install it now* (the tap for a build it didn't install by itself) and the watch's *Update the watch*, both moved
   from Settings → Devices, which now only offers the app to a browser. Update now asks GitHub afresh at the tap and
   leaves a box already on the latest main alone (owner, same day: "they shouldn't update if they are up to date"),
   unless `android-latest` has an app build it hasn't signed (only its update signs one); the apps install only a
   newer build anyway. A held build is still served to a
   tap. The build that brings this in is the last one installed by hand. The trust this changes: a build on
   `android-latest` that the box signs now reaches both devices with no person in the loop, where before the owner
   tapped Update and Android's question. That question showed nothing the owner could check, so the gate was thin,
   and the hold is served by the box itself, so it is no defense against a box or `main` gone bad; a real gate would
   be an approval on CI's publish job. Next, so that fewer builds are needed at
   all: the box sends the values that keep being tuned (location cadence, notification wording, the watch's
   timings), and the native app shrinks to a versioned bridge of phone abilities that the web app drives, with
   Add a watch's screens moving to the web app (owner, same day: "Yeah that's fine"): design changes 10 and 11.
9. **No lock on the key yet.** The tunnel plan wanted a fingerprint or screen lock before the key can be used. The app
   does not ask: whoever holds the unlocked phone has the box until it is removed in Settings. A key that needs the
   owner's finger can't keep wave N's background connection alive, so an app lock over the screen is the likelier
   answer. The owner decides.

10. **The box tunes the apps. Built.** The numbers that keep being tuned are sent by the box
   (`backend/src/jbrain/device_tuning.py`): `GET /api/owner-devices/tuning/phone` on the phone's owner session and
   `/tuning/watch` to an enrolled device over the owner site, each `{"values": {name: number or words}}`. The phone
   asks on its notification stream's first answer, the watch when its screen opens, at most hourly, and each keeps
   the last answer (boxlink `Tuning`/`TuningStore`). The phone's location service reads its cadence, stillness
   rules, accuracy gate and upload timings from it (`LocationTuning`, fixed for one run of the service); a talk on the
   watch reads the quiet that ends it, the words that end it, the pause hold and each Mic setting's speech bars
   (`TalkTuning`). Every name is read with the app's own value built in and bounds of the app's own, so the box can
   only tune an app within limits the app accepts, and an old box (or none) leaves it as built. A backend test keeps
   the names the box sends and the names the apps read the same. Not tuned: notification wording already comes from
   the box with each notification, and a channel's name and importance are fixed by Android once it exists.

11. **The web app walks the watch; the app has a versioned bridge. Built.** The phone app offers
   `window.__jbrainNative` (`NativeBridge.kt`) to the box's own origin and main frame only, never to a guest page or
   the power button's sheet: a `version`, `capabilities()` naming what this build can do, each with its own version,
   and `call(name, args, onProgress)`. Its first capability, `watch.v1` (`watch/WatchBridge.kt`), does only the raw
   watch steps: find the watch on the Wi-Fi, check it can be reached, pair with the six digits, install the box's
   watch build (fetched over the phone's own key, never a file the page names), and hand over a pairing code the
   page got from the box. Add a watch (Device settings → Phones & watch) and Update the watch (Ops → Updates) walk
   it on the page (`frontend/src/watchWalk.ts`, `components/AddWatchSheet.tsx`), which also asks the box for the
   code, watches for the watch to join, shows the words, confirms it and waits for its hello. So the walkthrough's
   words, order and fixes now change with an Ops → Update. An app without the bridge still opens its native
   screen, which shares the same steps (`watch/WatchWork.kt`). Which device is the watch stays the phone's: the host
   the pairing proved, kept in the app; a typed address only supplies its port, and a device must say it is a watch
   before it is wiped or has an app removed. A new ability is a new capability, so an older page never misreads it.
   The second, `health.v1` (`health/HealthBridge.kt`, FOOD_TRACKER_PLAN.md F3), reads Health Connect's total
   calories burned per local day for the Food page: `health.status`, `health.request` (Health Connect's own
   permission screen) and `health.daily` (`from`/`to`, at most
   400 days, `AggregateGroupByPeriodRequest` over the local days before today and an `AggregateRequest` for today
   from local midnight to now (`HealthBridge.spans`), since the aggregate fills every uncovered stretch with Health
   Connect's derived resting energy and a range to midnight counted the evening's by afternoon; kept only on days
   with at least one record an app wrote, found by one paged read bucketed by each record's local start day; if
   either read fails the call answers `UNVERIFIED` or `UNREADABLE` and nothing is sent; each read of today leaves a
   `health.burned` Trail line). It runs on its own thread,
   so the permission screen never holds up the watch's calls. Since 2026-12-27 (owner: "ask for all the data so we can
   integrate it") the app declares and asks for every Health Connect read connect-client 1.1.0 has, 51 permissions
   (`HealthBridge.ALL_READS`, held to the manifest by a test): the 35 record-type reads, the four Health Connect
   offers only with a feature of its own (skin temperature, planned exercise, mindfulness, `READ_HEALTH_DATA_HISTORY`)
   and the 12 health-records (`READ_MEDICAL_DATA_*`) reads, each feature-gated one asked only where the phone's Health
   Connect has it. No `WRITE_*` and no `READ_HEALTH_DATA_IN_BACKGROUND`. Exercise routes have no read permission in
   this library (they are a per-session consent), so none is declared. `health.status` and `health.request` answer
   `granted` (calories, all the Food page needs) and `scope` (`all`, `partial` when calories is held but some offered
   type is not, `none`); calories alone keeps the sync working. It reads nothing but calories and writes nothing; the page
   sends the days to the box. Health Connect lists the app only because it has a privacy screen
   (`health/HealthPrivacy.kt`, the Android 13 rationale filter and Android 14's `VIEW_PERMISSION_USAGE` alias).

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

**Done.** The old app and its CI jobs; the family map's pages, API, live feed and Google push; its tables, functions
and the two policies that used them (migration 0370).

`LocationScreen` stays whole: it has no family controls, only phone pair, rename, revoke and delete, which the owner's
phone may need until wave L. The map options and styles only the dashboard used (`leafletMap.ts` pins and selection,
`trailMetric.ts` legends, `.loc-pin*`) wait for the location redesign, which decides what it reuses.

The MQTT broker is an opt-in profile the box does not run; its ACL now allows a device only its own topics.

**Family phones keep reporting until they are revoked.** Deleting the map did not stop them. Revoking is the owner's
call, still open.

**Not in wave H.** The HTTP OwnTracks ingest, device keys and pairing codes. If the owner's own phone reports through the
old app, these feed his presence line, trail, timeline and place crossings. Remove the phone part in the location
step, after the new app's fixes are confirmed arriving.

**Keep.** `location_fixes`, `place_geofence`, `geofence_state`, crossings, presence, digest, trail and the owner
location tools; `current_location` (jerv and Dave), which reads the position the PWA sends with the message and never
touches the family tables; device keys for room panels (`api/endpoint.py`, `api/jpanel.py`).

**History.** Dropping family code erases nothing in `location_fixes`. Deleting a phone does: `subjects` cascades to
its fixes and geofence state. No migration or cleanup may delete a family subject. Erasing family history is a
separate step that needs the owner's explicit yes. Dropping `view_audit` erased the who-looked-at-whom log; the owner was told first.
Revoking (not deleting) a phone makes the old app clear its key and stop tracking at its next upload.

## Gates
Each GUI wave still needs its three interactive mocks (PROCESS.md); the two boards here only set the direction.
Security paths at 100% coverage; a separate security review for pairing, port 8443, the gateway and the bridge.
