# JBrain Android app

The box's web app in a phone shell (`com.jbrain.app`), for the owner's own phones. Plan, threat model and
what comes next: `docs/plans/ANDROID_APP_PLAN.md`.

## How it works

- **Pairing.** The app opens on the camera. It reads the code that Settings → Devices shows, makes a key in the Android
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
- **Sign-in.** `StartPage` is served by the app itself on the box's origin and trades the certificate for a session.
- **The bridge.** `PageBridge` gives the page what WebView lacks: sharing, saving a file to Downloads (with a progress notification
  that, once done, opens the file on a tap: `DownloadNote`), a held picture's
  Copy, Download and Share image menu (`Pictures`; only the box's own pictures, and only where the page has no hold menu
  of its own), and `window.__jbrainTrackLocation()`, which asks for location leave (then "all the time") and starts the
  tracker.
- **Location.** `LocationService` is the owner's location source: a foreground service with a notification that says so
  and pauses it for an hour. It records only while the owner's switch on the box is on, and stops listening otherwise
  (`SamplingPolicy` sets the cadence: dense while moving, and a fix every 15 minutes while still, with no distance
  floor, so the box always knows where a parked phone is; `FixGate` drops poor fixes). Fixes wait in `FixQueue` and go in batches to
  `/api/locations/app/fixes` over the app's own TLS socket to `:8443` (`OwnerSite`, `Http`, `Uplink`), with the same key and
  the same one CA as the page. Each answer carries the switch. Opening the app, a restart and an update all start it
  again; with the switch off it stops and waits for the app to be opened. Fixes made with the box out of reach
  wait in the queue.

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

`EnrollmentTest` runs against an exchange the box's own code made; `backend/tests/unit/test_android_vector.py` fails when the
box's side changes, so the two can't drift apart. Not covered by any test: a real camera, Keystore, WebView TLS and network.

## Installing and updating

CI leaves the build unsigned on the `android-latest` release. The box signs it on every Ops → Update and offers it in
Settings → Devices; `Updater` passes a newer one to Android's installer. To sign one by hand the way the box does, with a
throwaway key: `scripts/check-apk-signer.py`.

## Watch test

`watch-spike/` is a throwaway Wear OS app for `docs/plans/WATCH_APP_PLAN.md` wave 0, in two builds: build 1 carries
build 2 and tries to install it on itself. The phone app carries build 1, and its **Watch test** screen (Settings → Devices → Watch test → Open,
or the JBrain icon's long-press menu where the launcher shows it) finds the watch on the Wi-Fi, pairs with it over wireless debugging with the code the watch shows (Kadb),
installs build 1, grants it the right to install its own updates and opens it. On the watch: update myself, time Wi-Fi,
mic and speaker; then **Read the results** on the phone puts them in the trail the box reads (`GET /api/debug/phone-logs`).
The phone keeps its debugging key in `noBackupFilesDir`, so the watch's Wireless debugging list shows one paired phone.

Kadb pairs with SPAKE2 from `spake2-java` (GPL-3.0), which is only on JitPack; `settings.gradle.kts` lets that one
module, and nothing else, come from there. Kadb also brings BouncyCastle, which puts about 3 MB on the phone app; the
whole screen goes when the Add a watch walkthrough (wave 3) replaces it.

The debugging key is a lasting shell on the watch. When the test is done, revoke it on the watch (Developer options →
Revoke debugging authorizations) and turn Wireless debugging off.

## The owner CA

`app/src/main/res/raw/owner_ca.pem` is the box's public owner certificate, read with `GET /api/debug/owner-ca`
(`docs/runbooks/DEBUG_ACCESS.md`, last on 2026-12-22). A box whose owner CA is made anew needs a new build, and every
phone paired again; a release build refuses a placeholder.
