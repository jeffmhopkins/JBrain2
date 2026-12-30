# JBrain Android apps

The box's web app in a phone shell (`app`, `com.jbrain.app`), for the owner's own phones, and the watch's voice
app (`watch`, `com.jbrain.watch`, below), and the phone keyboard (`keyboard`, `com.jbrain.keyboard`, below). Plan, threat model and what comes next: `docs/plans/ANDROID_APP_PLAN.md`
and `docs/plans/WATCH_APP_PLAN.md`. What both speak to the box with lives in `boxlink`, one library both use: the
post-quantum TLS (`BoxTls`, bundled Conscrypt), the owner CA (`OwnerCaTrust`, `BoxProver`), the road (`BoxPath`,
`HomePath`, `Tunnel`), the owner site's own requests (`OwnerSite`), pairing (`Enrollment`, `Csr`, `BoxClient`, the word
list) and the Keystore key (`DeviceKey`).

## How it works

- **Pairing.** The app opens on the camera. It reads the code that Device settings → Phones & watch shows, makes a key in the Android
  Keystore, and enrolls over the home network (`Enrollment`, `BoxClient`). It then shows six words to compare in Settings.
  The code and the reply are both checked against the owner CA built into the app, so a fake box can't pair with it.
  For a watch, which has no camera, `POST /api/owner-devices/enroll/show` also returns what the QR holds (`qr_text`, the
  same one-time code, owner only, never when a TV shows it), for the phone app to pass on (`docs/plans/WATCH_APP_PLAN.md`).
- **The page.** A WebView loads `https://owner.jbrain.home.arpa`, a name that resolves nowhere. Its traffic goes through a
  CONNECT proxy inside the app (`BoxProxy`) that dials the box by whichever road `BoxPath` picks. TLS ends at the box, which
  asks for the phone's certificate; the app trusts only the owner CA for that name. Other links open in the browser.
- **Home or away.** `BoxPath` goes straight to the box's `:8443` whenever the box is on the phone's Wi-Fi (`HomePath`,
  `Networks`), and otherwise through `Tunnel`: a WebSocket through Cloudflare to `/api/owner-tunnel`, which pipes the same
  end-to-end TLS to the same `:8443`. The page, notifications and location all use it.
- **Out of autofill and content capture (`Unseen.kt`).** Every window's root, and each `BoxWebView`, is marked not
  for the phone's autofill service or content capture, so neither is handed the box's pages or the native fields; the
  app signs in by its device key, so no screen needs autofill.
- **Sign-in.** `StartPage` is served by the app itself on the box's origin and trades the certificate for a session.
- **The bridge.** `PageBridge` gives the page what WebView lacks: sharing, saving a file to Downloads (with a progress notification
  that, once done, opens the file on a tap: `DownloadNote`), a held picture's
  Copy, Download and Share image menu (`Pictures`; only the box's own pictures, and only where the page has no hold menu
  of its own), and `window.__jbrainTrackLocation()`, which asks for location leave (then "all the time") and starts the
  tracker. The home page also says which chat is on screen (`window.__jbrainViewing`, the web app's `useNativeViewing`):
  while the app shows, `notify/OnScreen` keeps every answer's notification quiet, and a question's (Needs you) only
  while its own chat is the one open.
- **Calories burned.** The versioned bridge's `health.v1` (`health/HealthBridge.kt`, `HealthConnectSource`) lets the
  box's Food page read Health Connect's total calories burned for each local day, which the owner's watch fills through
  the Google Health app, and reads nothing else. Today is read only up to now (`HealthBridge.spans`): Health
  Connect's aggregate pads every uncovered stretch with its own resting estimate, and a range to midnight counted
  the evening's by afternoon. A `health.burned` Trail line sets it beside the aggregate to midnight and each app's
  own records, and at most hourly a `health.probe` line per held type says how finely it arrives (records, samples
  and the gaps between them over the last day). It asks, on Health Connect's own screen when the page's *Connect
  Health Connect* or *Allow more health data* is tapped, for every Health Connect read type (`HealthBridge.ALL_READS`,
  for later integration; never a write or a background read), and needs only calories burned. Health Connect shows `health/HealthPrivacy` as the app's privacy screen. The page
  sends the days to the box (`PUT /api/food/burned`); the app sends nothing itself.
- **Attaching.** A page's file picker opens the phone's chooser with the camera beside the files whenever the picker
  takes pictures or names no type at all, as the omnibox's paperclip does (`PhotoPick`), asking for the camera first if
  it isn't held; `capture` goes straight to the camera.
- **Location.** `LocationService` is the owner's location source: a foreground service with a notification that says so
  and pauses it for an hour. It records only while the owner's switch on the box is on, and stops listening otherwise
  (`SamplingPolicy` sets the cadence: a fix every 5 s while moving, and a fix every 15 minutes while still, with no distance
  floor, so the box always knows where a parked phone is; a phone counts as still after five minutes in one spot, and
  while still the motion detector wakes it about five seconds after it sets off, falling back to significant motion on a
  phone without one, which in a car fired up to minutes late and left the start of the drive out; a wake that goes
  nowhere, the phone only picked up, settles again after a minute; `FixGate` drops poor fixes). Fixes wait in `FixQueue`,
  a file each fix is appended to, which holds a day of driving and survives a crash, a reboot and an update, and go in batches to
  `/api/locations/app/fixes` over the app's own TLS socket to `:8443` (`OwnerSite`, `Http`, `Uplink`), with the same key and
  the same one CA as the page. Each answer carries the switch. Opening the app, a restart and an update all start it
  again; with the switch off it stops and waits for the app to be opened. Fixes made with the box out of reach
  wait in the queue, leave it only once the box has answered for them, and go as soon as a network comes back.

- **Home-screen widgets.** The launcher's *Add widget* list shows *JBrain widget* under JBrain
  (`homewidget/HomeWidget`, an `AppWidgetProvider`). Adding one opens `HomeWidgetPick`, which lists the box's widget
  library (`POST /api/app/widgets/list`); the widget then shows that item's picture with its title and when it was
  drawn, and the long-press *Reconfigure* picks another. Android's update (every 30 minutes at most) and its refresh
  button run the item on the box (`/api/app/widgets/{id}/refresh`, no LLM turn) from `HomeWidgetJob`, over
  `OwnerSite` with the device key and no session; `HomeWidgetStore` keeps the pick and the last picture in no-backup
  storage, so a redraw paints at once. A tap on the picture opens the app.

- **The assistant.** The app can be the phone's digital assistant (Settings → Apps → Default apps → Digital
  assistant app), so holding the power button or the corner swipe opens a sheet over whatever app is showing
  (`assist/`). `AssistService` only makes the app eligible; Android also insists on a recognition service, so
  `AssistRecognizer` is a stub that refuses (the page's own dictation goes through the box). Each hold starts an
  `AssistSession`, which waits up to 1.2 s for the screenshot Android offers when its screen-sharing switch is on ("Use screen and app data" on a Pixel), keeps it in
  memory only (`AssistShot`: a JPEG at most 2560 px on its long side, gone after 5 minutes or when the sheet closes),
  and starts `AssistActivity`. A power-button hold never gets that screenshot on the owner's Pixel (Android strips
  the screen flags from every show the assistant asks for), so `AssistScreen`, an accessibility service the owner
  turns on once ("JBrain screenshot" under Settings → Accessibility; the box's *Turn on screenshots* opens it),
  takes the screen itself at the hold. It reads no events and no window content. `AskText` puts *Ask JBrain* in other apps' text-selection
  menus (`PROCESS_TEXT`) and opens the sheet with the text quoted; with focus the sheet also offers a fresh copy
  (`AssistQuote`). `AssistActivity` is `MainActivity` with `assistant` set: the same sign-in and WebView on a
  see-through window, loading the web app's `/assist`, with no updater, notification prompts or pairing screens (an
  unpaired phone is handed to the app). The page fetches the screenshot from `/__assist/shot.jpg`, which the WebView
  answers from memory (404 when there is none, with `X-Assist-Shot` saying why). The web app's service worker passes
  that fetch on from its own side, so a `ServiceWorkerClientCompat` answers it too, only while a sheet is open. The
  page calls `window.__jbrainAssist.open(chatId)` to carry on in the app (only a chat id, checked against the
  notification tap grammar), `.close()`, or `.settings()` for Android's assistant settings. Each hold leaves
  `assist.show` / `assist.shot` lines in the Trail. On the lock screen the sheet first asks
  Android to unlock and closes if that is canceled: the box's page never shows over the lock screen. It closes itself
  when it leaves the screen (except under Android's unlock or a file picker), so each hold starts fresh; a second hold
  replaces it. No wake word: Android keeps always-on listening for its
  preinstalled assistant.
- **Voice typing and the keyboard.** The app is also an input method with one voice subtype (`dictate/DictateIme`,
  `res/xml/dictate_method.xml`), so a typing keyboard's mic key (HeliBoard's, or any AOSP-based one) opens it: Android
  hands the mic key to whichever enabled input method offers a "voice" subtype, so Google voice typing is turned off.
  It listens as soon as it shows and cuts phrases at each pause with the composer's own rules (`dictate/Ear`, a port of
  `frontend/src/dictation.ts`, with the noise gate Device settings picks, handed over by the page and kept by
  `dictate/GateSetting`), and each phrase goes to `POST /api/dictate` on the app's signed-in line (`BoxSession.post`)
  and lands at the cursor the way the composer places it. Password, number, phone and date fields send it straight back
  to the typing keyboard, unheard. The box out of reach stops the mic; phrases not yet heard wait for Try again. Its
  presets (Clean up, Shorten, More formal) send the selection, or the whole field, to `POST /api/keyboard/rewrite`
  (`keyboard.rewrite` on the box's model) and replace it, with Undo while the rewrite is still behind the cursor.
  Device settings → This phone → Phone keyboard calls `window.__jbrainKeyboard.open()`, which opens
  `dictate/KeyboardActivity`: JBrain Keyboard (below) from the box (`/api/owner-devices/app/keyboard`), handed to
  Android's installer, which asks the owner the first time; after that `dictate/KeyboardUpdate` updates it unasked at
  the app's own update cues, since the app installed it and the box signs both with one key. The screen then walks
  the steps to turn both keyboards on and pick JBrain Keyboard. Google's swipe library comes from where HeliBoard's docs
  point, kept in the app only if it matches the checksum the keyboard's code expects, and handed to the keyboard by
  `dictate/SwipeLibrary`, a provider that answers only an app signed with the app's own key. The same screen's "Hear
  on this phone" lets the keyboard's words be heard on the phone itself (`dictate/PhoneEar`): the same Parakeet the box
  runs, as sherpa-onnx's int8 export (a pinned release AAR, fetched by the app's Gradle build), so nothing said
  leaves the phone. The model (660 MB) comes from the box (`/api/owner-devices/models/parakeet`, backend
  `phone_models.py`), which fetched it once from its pinned source; both ends keep a file only if it hashes to the pin.
  It slots into `Hearing` as its box, so phrases are cut, ordered and counted alike, and hands phrases to the box if
  the model won't load. Downloaded but not picked, it still stands in for the box (`dictate/Spare`): a phrase the
  box can't answer (no answer, or a 5xx, after `Hearing`'s usual second try) is heard on the phone, the box is left
  alone for a minute before it is tried again, the keyboard's strip says once a listening that the phone is hearing
  (and whether the box was unreachable or its speech-to-text failing), and the trail keeps the box's own failure
  (`keyboard.fell_over`). A box that refused the phone's sign-in is not stood in for, so that stays visible. The
  model is freed after five idle minutes. The box stays the default, and leaves the model
  out of its backups and exports, since it can fetch it again. The same choice and download are offered in JBrain Keyboard's
  own settings through `dictate/HearingChoice`, a provider that answers only an app signed with the app's key.
- **JBrain Keyboard (`keyboard`, `com.jbrain.keyboard`).** HeliBoard, built from source here under its own GPL-3.0
  license, in its own Gradle build that shares no code with the apps above (`keyboard/README.md` lists the upstream
  commit and each patch). Its mic key opens JBrain voice typing ahead of any other, it starts Gboard-like, and on its
  first start it takes the swipe library from the app. Its mic key listens in the keyboard itself,
  keys up, as Gboard's does: it records and hands the audio to `dictate/VoiceService` (`IVoice`,
  answering only the app's own signer), which cuts phrases with `Ear.Cutter` and streams each to
  `POST /api/dictate` while it is still being said (`Hearing`, `BoxLink.upload`, the watch's way),
  so a pause leaves only the box's hearing to wait for. The phone's raw mic has no automatic gain
  (the browser's has), so the gate hears it lifted (`Ear.Cutter` `lift`, +12 dB; the audio itself is sent as it came), and the keyboard keeps its own
  gate in its settings (`IVoice.listenWith`, Low by default), apart from Device settings'; spoken punctuation ("comma", "new line")
  becomes marks (`Spoken`). The AI presets go through it too, and so does the owner's own button
  (`IVoice.rewriteAs`, the `custom` preset with the instruction set in the keyboard's settings). It has no internet permission. CI builds it unsigned like the
  other two (`jbrain-keyboard-unsigned`), and the box signs it with the phone app's key.
- **The trail.** `Trail` keeps a short log of what the app's services did (listening started or stopped and why, each
  sign-in and stream answer, each location upload) in a file that survives a restart and works before the first unlock.
  It goes to `POST /api/app/logs` with the phone's key alone, so it still gets through when signing in is what fails,
  each time the box answers. Whoever is debugging reads it with `GET /api/debug/phone-logs`
  (`docs/runbooks/DEBUG_ACCESS.md`). Only event names and short scrubbed values go in.

## Build and test

JDK 21 and the Android SDK (once: `./setup-android-sdk.sh`, about 1 GB):

```sh
ANDROID_HOME=~/android-sdk ./gradlew assembleDebug testDebugUnitTest lintDebug
```

That builds, tests and lints every module (`app`, `boxlink`, `watch`). CI also builds both releases
(`assembleRelease`; the watch's is shrunk by R8).

`boxlink`'s `EnrollmentTest` runs against an exchange the box's own code made; `backend/tests/unit/test_android_vector.py` fails when the
box's side changes, so the two can't drift apart. Not covered by any test: a real camera, Keystore, WebView TLS and network.

## Installing and updating

CI leaves both builds unsigned on the `android-latest` release, `jbrain-unsigned.apk` and `jbrain-watch-unsigned.apk`,
each with a `.json` (its version, the run that built it; its SHA-256; and a hash of its own source, so a change to one app,
or to tests, docs or CI, never republishes the other). The box signs both on every Ops → Update with the one app key
(`owner_tunnel/app_release.py`), offers the phone's for download in Device settings → Phones & watch and, inside the app, under Ops → Updates, where `Updater` passes a newer one to Android's
installer, and hands the watch's only to an enrolled device over the owner site (`GET /api/owner-devices/app/watch`,
`/app/jbrain-watch.apk`). To sign one by hand the way the box does, with a throwaway key: `scripts/check-apk-signer.py`.

Neither needs a tap after that. The phone app asks the box at the notification stream's first answer (a box back
from an update) and 30 s after it leaves the screen, and installs a newer build with nobody there (`AutoUpdate`,
`UPDATE_PACKAGES_WITHOUT_USER_ACTION`); the watch does the same on its charger every six hours, never mid-talk
(`UpdateJob`), but only for a day after Ops → Updates' Update now, and only with its switch there on (`held` in the box's answer;
owner 2026-12-24: "Only when I tap Update now").
What each did is in the trail (`update.auto*`).

Many numbers need no build at all: the box tunes them (`backend/src/jbrain/device_tuning.py`, boxlink `Tuning`). The
phone's location cadence, stillness rules, accuracy gate and upload timings (`LocationTuning`) and a talk's quiet, end
words, pause hold and Mic bars on the watch (`TalkTuning`) are each read with the app's own value and bounds, asked at
most hourly and kept across restarts. To retune one, change its value in `device_tuning.py`; an app only takes a value
inside its own bounds, so widening those is still a build.

## Add a watch

An app with the versioned bridge (`NativeBridge`, capability `watch.v1`) walks it on the box's own page instead
(`frontend/src/components/AddWatchSheet.tsx`, ANDROID_APP_PLAN design change 11): the page owns the steps' words and
order, and the phone only finds, pairs, installs and hands over (`watch/WatchBridge.kt` over `watch/WatchWork.kt`,
which the native screen below uses too). The native screen stays for an app without the bridge.

The phone app's walkthrough that puts the watch app on the Pixel Watch and pairs it (`docs/plans/WATCH_APP_PLAN.md` W3,
mock D): Device settings → Phones & watch → Add a watch → Open, or the JBrain icon's long-press menu. One step a screen (`AddWatch` is
the walk, `AddWatchActivity` does it), each checked where the phone can see it, with a plain fix when it fails and kept
so it resumes where it stopped:

1. Developer options on the watch (Build number seven times).
2. ADB debugging and Wireless debugging; the phone checks it is on Wi-Fi and finds the watch there by mDNS. The watch
   this phone paired with before (or the address the owner typed), still knowing it, skips the pairing; any other
   device's answer does not.
3. Pair with the six-digit code (Kadb, the ports found by themselves; an address can be typed when they aren't). From
   then on the phone dials only that host (`WatchLink.connectTo`), or the typed address: anything on the Wi-Fi can
   advertise `_adb-tls-connect` and take any key, and Kadb 2.1.1 trusts every TLS peer without exposing its certificate.
4. Install: the box's signed watch build, fetched over the phone's own key, installed over wireless debugging, the
   right to install its own updates granted (`appops`) and read back, and the installed version checked.
5. Join: the phone asks the box for a pairing code as the owner (`/enroll/show`'s `qr_text`), wipes the watch app
   (`pm clear`, so a watch added again does not keep its old pairing), hands the code to it (`WatchHandOver`, on
   standard input into its `HandoverDrop`); the owner taps Join on the watch, and the phone waits for it in
   Device settings → Phones & watch's list.
6. Check the words: the box's six words beside the watch's own; They match confirms it, and the phone says to tap it
   only if the watch shows those exact words. This is the gate (see Pairing below).
7. Say hello: passes once the box has heard from the watch since it was confirmed (`last_seen_at` past `confirmed_at`).
   It keeps asking for about 90 s (`AddWatch.waitForHello`): the box stamps `last_seen_at` at most once a minute, so
   a watch heard just before the confirm shows only at the next stamp.

**Update the watch** (Ops → Updates, and the walk's Done screen): wireless debugging on again, then the newest
build installed over the old one. That is how a watch that will not install its own builds is updated after each Ops →
Update. Only this app opens it so: the activity is exported for the launcher's shortcut, so update mode needs a
per-process token, and touches through an overlay are dropped.

Kadb pairs with SPAKE2 from `spake2-java` (GPL-3.0), which is only on JitPack; `settings.gradle.kts` lets that one
module, and nothing else, come from there. Kadb also brings BouncyCastle, about 3 MB on the phone app. The phone keeps
its debugging key in `noBackupFilesDir`, so the watch's Wireless debugging list shows one paired phone.

The debugging key is a lasting shell on the watch. Once the watch updates itself, revoke it on the watch (Developer
options → Revoke debugging authorizations) and turn Wireless debugging off; Update the watch then pairs again.

## The watch app

`watch/` is the Pixel Watch's spoken back-and-forth with jerv light (`docs/plans/WATCH_APP_PLAN.md` W2), Kotlin and
Compose for Wear OS, Wear OS 7 (API 37) only. Its screen is mock D (`docs/mocks/watch-app/d-logo.html`): the JBrain
logo (`Logo`, the favicon's shape; `res/drawable/jbrain_logo.xml` for the icon, complication and tile) listens in
steel, thinks in amber, speaks in green and is rose offline, with the road under it and the talk as captions,
earlier talks above it under a line with their time (`TalkUi`, kept in `talks.txt`), scrolled by touch or the crown.
`WatchSettings` holds the watch's own settings screen: spoken replies, and keep listening or tap to talk.

- **A talk.** The `TalkComplication` on the watch face or one of the `TalkTile`'s two buttons (**Tap to talk**,
  **Listen**; the tile also shows the last reply) starts one at once (by a per-install marker in
  their launches, `Launch`, the button's mode beside it; the launcher, or any other app, opens the screen and waits for a tap) in `TalkService`, a while-in-use foreground service for the mic and the speaker, so a lowered wrist keeps it
  going. `Endpointer` finds speech on the watch by its loudness against the room it learns (an energy endpointer:
  Silero would bring ONNX Runtime's native code); only speech goes up. Each thing said is one
  `POST /api/watch/talk` (`TalkWire`: chunked 16 kHz PCM up, the JT2 stream back, read by `Jt2Reader`), sent as it is
  heard and held (`Utterance`) so a line that fails before the answer is dialed again and the speech re-sent; the
  talk's `X-Talk-Id` carries it on over any new line. The mic is muted from the end of a question until jerv stops
  speaking, and only that question's turn (`Ear`) unmutes it. 20 s of quiet, "thanks" on its own, or a tap ends it, with a `DELETE` to the box.
- **The road.** At the tap `WatchNet` asks for Wi-Fi and keeps asking until the talk ends; until it comes the talk goes
  through the tunnel over the phone's Bluetooth. `BoxPath` then picks home `:8443` or the tunnel, as on the phone,
  for each turn, and every line is bound to its network. Wi-Fi that hasn't come after 15 s offers the watch's own Add
  network screen. The local-network and mic permissions are asked for on the watch.
- **Pairing by itself.** The watch app has the phone app's id (`com.jbrain.app`; its code keeps the
  `com.jbrain.watch` namespace), so the two can talk over the watch's Bluetooth link: with no pairing the watch's
  `AutoPair` asks, the phone's `WatchPairListener` gets a code from the box and sends it (`PairTalk`), the watch
  joins and sends its key's words, and the phone confirms the new device when the box's words match.
- **Pairing.** The watch has no camera. The phone app's Add a watch runs `content write --uri content://com.jbrain.watch.handover/qr`
  over wireless debugging with the QR's contents on standard input (`WatchLink.HAND_OVER`, `WatchHandOver`), and `HandoverDrop`, which takes writes from the debugging shell alone,
  puts them in the app's private files (gone after the box's five-minute window). A code handed over comes before any
  pairing the watch already has, which joining forgets. The watch then checks them against the
  owner CA, makes its own P-384 key (no screen lock needed), enrolls exactly as a phone does
  over its home Wi-Fi (`Joining`, `BoxClient.pair`) and shows the six words. A talk stops when the
  watch comes off the wrist, and, where the owner has set a screen lock, will not start while it is locked.
  The one-time code can be exposed during the hand-over to an active attacker on the home Wi-Fi: Kadb 2.1.1 exposes
  no peer certificate, so only the watch's host is pinned, and such an attacker can relay the six-digit pairing to the
  real watch and then take the code at its own address. The six-word check and the owner's confirm are the gate:
  nothing that joins is let in until the owner confirms the real watch shows the box's words for it. A real pin would
  need the paired peer's key, which Kadb doesn't expose.

- **Updates.** When its screen opens the watch asks the box for a newer build (`SelfUpdate`, `WatchUpdater`), at most
  daily once the box has answered that nothing is new. With the install right Add a watch granted, the talk screen offers *Update ready*, and a
  tap streams the build into Android's installer, which asks the owner; Android takes it only signed by the same key.
  Without the right it says to update from the phone (Ops → Updates → Update the watch). A tap on a failed update
  after the app restarted asks the box again.

Not covered by any test: the real mic, speaker, Wi-Fi request, Keystore and TLS on a watch, whether Wear OS lets the
watch install its own build (plan W0), the installer's prompt on a watch, and how the endpointer's
levels suit the Pixel Watch's mic. Also to check on the watch: that a refusal the box sends before reading
the speech (403 for a revoked watch, 410 for an old talk) still reaches `TalkWire.answer` once the box closes the
line mid-upload, rather than reading as "can't reach the box". The release build is shrunk (R8); most of what is left is Conscrypt's native code.

## The owner CA

`boxlink/src/main/res/raw/owner_ca.pem` is the box's public owner certificate, built into the phone app and the watch app alike, read with `GET /api/debug/owner-ca`
(`docs/runbooks/DEBUG_ACCESS.md`, last on 2026-12-22). A box whose owner CA is made anew needs a new build, and every
phone paired again; a release build refuses a placeholder.
