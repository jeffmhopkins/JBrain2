# JBrain Android app

The box's web app in a phone shell (`com.jbrain.app`), for the owner's own phones. Plan, threat model and
what comes next: `docs/plans/ANDROID_APP_PLAN.md`.

## How it works

- **Pairing.** The app opens on the camera. It reads the code that Settings → Devices shows, makes a key in the Android
  Keystore, and enrolls over the home network (`Enrollment`, `BoxClient`). It then shows six words to compare in Settings.
  The code and the reply are both checked against the owner CA built into the app, so a fake box can't pair with it.
- **The page.** A WebView loads `https://owner.jbrain.home.arpa`, a name that resolves nowhere. Its traffic goes through a
  CONNECT proxy inside the app (`BoxProxy`) that dials the box's `:8443` at home (`HomePath`). TLS ends at the box, which
  asks for the phone's certificate; the app trusts only the owner CA for that name. Other links open in the browser.
- **Sign-in.** `StartPage` is served by the app itself on the box's origin and trades the certificate for a session.
- **The bridge.** `PageBridge` gives the page two things WebView lacks: sharing, and saving a file to Downloads.

`SamplingPolicy`, `FixGate`, `FixQueue` and `LocationReport` come from the old app and wait for the location wave.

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

## The owner CA

`app/src/main/res/raw/owner_ca.pem` is the box's public owner certificate, read with `GET /api/debug/owner-ca`
(`docs/runbooks/DEBUG_ACCESS.md`, last on 2026-12-22). A box whose owner CA is made anew needs a new build, and every
phone paired again; a release build refuses a placeholder.
