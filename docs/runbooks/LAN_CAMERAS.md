# LAN cameras — letting jerv look through the house's pan/tilt cameras

> **Status:** Living · **Last verified:** 2026-12-22

jerv can take a still from, and turn, a pan/tilt camera on the house network: a Wyze Cam Pan
v3 flashed with Thingino, which talks to nothing outside the house. Plan:
`../plans/LAN_CAMERAS_PLAN.md`.

## Adding a camera (in the PWA)

1. Flash the camera with Thingino and join it to the house Wi-Fi (the camera's own setup).
   Give it a fixed address in the router, so it keeps the same IP.
2. In the PWA, open **Settings → Devices → Cameras** and tap **Add a camera**.
3. Fill in a **name** jerv will call it by ("Porch"), its **address** (the IP, like
   `192.168.1.40`; a hostname is refused), and the **user** and **password** of its web page.
4. Tap **Test**. A still and *Got a still and the position* means it works; otherwise the
   card says what the camera answered (a wrong password, no answer, no motors).
5. Tap **Save**. jerv can use it in the next message; no restart.

To change a camera, tap **Edit**; leave the password blank to keep the saved one. **Remove**
asks once more before it deletes the camera.

## Using it

Ask jerv: "what does the porch camera see?", "pan the garage camera left a bit", "point it
at the gate and show me". jerv moves a camera without asking first: a move only changes
where it looks. A scheduled task gets the cameras only while its **Cameras** tool group is on.

**Saved views.** A camera can keep named positions ("Gate", "Driveway"). Point it where you
want and tell jerv "save this as the gate" (or "…as the watch view"); after that "look at the
gate" sends it there. One view per camera can be its *watch view*, the one motion alerts will
be drawn against. The PWA's camera screens, which will save and edit views too, wait for the
owner's pick of the mocks.

**The camera log.** Every look and move is kept: which camera, who (jerv in a chat, a
scheduled task, or you), where it pointed before and after, and the still it took. A still
you only look at in the PWA is not logged; a move you make there is.

**On a TV, live.** In **Cameras**, tap a camera's Cast button: it opens on **Live**. Pick
the TVs and how long (1 min to *Until I stop*, which ends after 2 hours) and Cast. The TV
runs a few seconds behind the door, so talk through your phone, not the TV. While it plays,
the camera's card says **LIVE ON TV** with **+5 min** and **Stop**, and the Cast screen's Sent
list has it. Or ask jerv: "someone's at the front door, put the porch camera on the big TV";
it asks on the usual cast card unless that TV is already allowed for the chat. A TV already
playing something is never covered: it is skipped and the reply says so.

## When it doesn't work

- **"No cameras are set up yet"**: add one as above.
- **"refused the user name or password"** or **"keeps asking to log in"**: re-enter the
  password under **Edit** and Test.
- **"did not answer"**: the camera is off, off the Wi-Fi, or at another address now. Check
  its address in the router.
- **Moves go the wrong way, or the position reads oddly**: the driver was written before a
  real Pan v3 was tried (plan wave W2). Tell jerv's builder what happened; the fix is one
  file, `backend/src/jbrain/cameras/thingino.py`.

- **A live cast says it went up but the TV shows a spinner or an error**: the TV fetches the
  stream from the box's `cast` sidecar, which relays it from the camera restream (`camaudio`).
  If that isn't running yet, or hasn't put the camera's stream up, the TV gets nothing to
  play. Try a Look first; then ask a session with the debug console to read the `cast` and
  `camaudio` logs.

The password is kept on the box and never shown again, not even to the debug console.
