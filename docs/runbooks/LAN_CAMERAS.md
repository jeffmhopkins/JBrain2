# LAN cameras — letting jerv look through the house's pan/tilt cameras

> **Status:** Living · **Last verified:** 2026-12-24

jerv can take a still from, and turn, a pan/tilt camera on the house network: a Wyze Cam Pan
v3 flashed with Thingino, which talks to nothing outside the house. Plan:
`../plans/LAN_CAMERAS_PLAN.md`.

## Adding a camera (in the PWA)

1. Flash the camera with Thingino and join it to the house Wi-Fi (the camera's own setup).
   Give it a fixed address in the router, so it keeps the same IP.
2. In the PWA, open **Device settings → Cameras** and open **Add a camera**.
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

## Motion alerts

The box can tell you, or wake jerv, when something moves on a camera's watch view. Turn it on
in **Device settings → Cameras**: a camera's line → **Alerts** holds *Detection* on or off, *How
touchy* and *Quiet hours*. Everything else is in **Cameras**: a camera's **Detection** page holds
the rest of its settings, and its zone editor draws the zones on the watch view.

- **Off until switched on.** A camera's detection starts off. It needs a *watch view* (save
  one, or ask jerv to save "the gate as the watch view") and at least one *watch zone* drawn
  on it. A scheduled task can't move the watch view: the zones are drawn on it.
- **Zones** are drawn on the watch view, in percent of the picture. A *watch zone* says what
  counts (person, vehicle, animal, package, or any motion), for how long, when, and what
  happens: wake jerv with the still, tell your phone straight away, or just log it. An
  *ignore zone* drops motion there before anything else looks at it. An object counts
  where it stands, so draw the ground.
- **While a camera points elsewhere** (you or jerv aimed it), alerts pause, and it goes back
  to its watch view after the delay in its settings (2 minutes unless changed).
- **Limits:** one alert per zone within the repeat time, at most so many jerv wakes a day
  (then only logged until midnight), and quiet hours (Device settings → Cameras → the camera →
  Alerts) that either let jerv decide, only log, or change nothing.
- **When jerv is woken** it gets a turn in the **Camera alerts** chat with the still, and
  says whether to tell you; what it says goes to your phone, with any link taken out. On
  that turn jerv can only look again and read the picture: it can't move the camera, go
  online or message anyone, so a sign held up to the camera can't talk it into anything.
  Every woken turn stays in that chat, so you can check what it chose. If jerv can't get to
  a wake within 10 minutes, or its turn breaks off, you get the plain line ("Person at
  Path & gate (14:41)") instead, unless it was in quiet hours.
- **The camera's own alarm** tells the box something moved: mint its webhook token (shown
  once), and point the camera's Thingino webhook at
  `/api/cameras/<camera id>/motion-hook` with the token in a header: `Authorization: Bearer
  <token>` or `X-Camera-Token: <token>`. A token in the URL (`?token=`) is refused, because
  URLs end up in logs. The box only accepts it from that camera's own address, and an
  address refused ten times in a minute is told to slow down for the rest of it. A still the
  camera sends along is used only if it reads as a normal-sized picture; otherwise the box
  takes its own. Exactly what Thingino sends has not been checked on a real camera yet (plan
  wave W2).
- **Kept:** motion events for a week, stills of dropped motion for a day, and the camera log
  with its stills for 30 days, each changeable per camera. A still you 📌 Keep stays.

**What watches the cameras.** The box reads each camera's small stream itself (its 640 x 360
`ch1`, through the same `camaudio` restream as the microphones), three frames a second, while
the camera's detection is on and it has a watch view with a watch zone (or *Packages at the
door* is on). A cheap frame
comparison finds what moved; only then does a small object model (YOLOX-nano, in the
`rapidocr` service) say whether it is a person, a vehicle or an animal, and only things that
moved count, so a parked car never alerts. It is all CPU: no GPU and no video memory.
Measured in a container for 2 cameras: about 1.6 % of one core per camera to decode, 6.5 %
for the comparison and the rest of the pipeline, 3.5 % for the model while someone walks
about, and 30 ms per model call; about 63 MiB per camera's reader and 47 MiB for the loaded
model. The model arrives with **Ops → Update** (it is built into the `rapidocr` image); no
download step.

The **Object model** switch on a camera's Detection page (under *What sees it*, on unless
switched off) is the model; the line under it says whether the box's model is answering.
With it off, or before the update that brings it, motion counts as plain *motion*, so a zone
has to list "motion" to hear about it. The camera's own alarm (the webhook above) still works
as an extra trigger.

**Packages at the door.** On a camera's Detection page, *Packages at the door* (off until
switched on, and it needs the Object model) watches for someone who comes to the door,
leaves something and goes without knocking. When nobody has been at the door for *Gone
after* (60 s unless changed), the box compares a still from just before they came with one
from after, over the *Door area* (the watch zones, one zone of the door view, or the whole
picture). Only someone whose feet are in or near the door area counts as at the door. Only if
something new is there does jerv look at the pair, and only if jerv sees a package do you get
one line: **"Package left at Front door"**. A tap opens the visit: the after still with the
new thing boxed, and the before still. Nothing else is sent: a visitor who leaves nothing, a
knock you answered, a car going by. Two follow-ups, each off unless picked: a second line if
it is *Still there after* 2, 4 or 8 hours, and *Tell me when it's taken*. A pan/tilt camera
compares only at its *Door view* (its watch view, or a saved view it is pointed at for the
porch). While a visit is open at a door view that is not the watch view, the camera stays
there instead of going back to its watch view. If it was turned elsewhere when the visit
ended, the box waits for it to come back, up to 30 minutes from the visit's start; past
that, the visit is not checked, and its record says why. If jerv can't get to a check for 3
hours, you get **"Something was left at Front door, not checked"**.

The still from before a visit comes only from the box's own read of the stream, so package
alerts need the `camaudio` relay (the same one the microphones and live casts use). A box that
hears only the camera's own alarm (the webhook) skips every visit as *there was no still from
before*, and the Detection page says the relay is missing.

**Following someone, then going home.** On a camera's Detection page, *Follow* (off until
switched on, and it needs the Object model) turns a pan/tilt camera to keep a person (or a
vehicle or an animal, as picked) in the picture, then sends it back to its watch view. It
starts only when the camera sits at its watch view and the model sees what it follows there,
so the Amazon driver walking up from the street is followed to the door. *How it moves* is
*Smoothly* (small turns that keep them near the middle) or *By saved views* (jumps to the
saved view nearest them, so save a view or two in Aim first). It goes back once they've been
out of sight for *Back home* (10 s unless changed) or after *Follow for at most* (90 s, and
never more than 180 s); someone still standing there isn't followed again for as long. *Turn
at most once every* (2 s) keeps it from twitching. **While it follows, the watch view's zones
are paused:** nothing there alerts until it is home (the camera's own turning is never counted
as motion, and the picture is left to settle after each turn). That includes a zone with a
*stay at least* wait: someone the camera is following is not timed by it, so on a camera
with Follow on, a zone that should alert on someone lingering alerts only once the camera is
back. A knock or the doorbell the microphone hears still alerts as usual. Aiming it yourself, or asking jerv to, stops the
follow at once; it starts again only once the camera is back at its watch view.

**A follow and the package drop-off.** What the camera sees while it follows still counts for
the package watch: a driver first seen out by the street and followed to the Door view opens
a visit there, just as if the camera had been sitting at the door, so the drop-off is caught
even though the zones were paused. With a package visit open, the follow ends at the Door
view instead of going home, so the after still is taken from the same place as the before.
Every start, turn and return is in Activity as *follow*. If a follow fails part way (the
camera stops answering, or the box hits an error), it tries to send the camera home at once,
and if that fails too the box's own way back sends it home on its next round, whatever *Back
to the watch view after* is set to. A restart of the box sends a following camera home too.

The cameras' motor speed is only known second-hand, so the turns are slow on purpose. The box
times each turn; a camera whose turns keep taking longer than 4 s follows by saved views
instead, and the Follow line says so (*Too slow to follow smoothly … following by saved
views*). That lasts until the box restarts.

**A task that reviews the motion.** Make a scheduled task with its **Cameras** tool group on,
and jerv can read the motion history with `camera_events` (every event in the window: time,
zone, what it was, what happened to it, and a few stills it picks to look at). A finished run
whose answer starts with `QUIET` (in capitals) sends you nothing (it is still in the task's
history), so a review can speak up only when it should. Only a task whose own instructions
say `QUIET` works this way, and only what jerv says after its last look counts. A `TELL:`
answer is sent without the word and without links, cut to 200 characters. For example:

> Every hour: review the last hour of motion on all cameras and tell me only if something
> needs my attention. Look at the stills of anything that isn't plainly a delivery, family or
> the wind. If nothing needs me, answer with just `QUIET`. Otherwise start with `TELL:` and
> say what you saw in one or two lines.

A camera switched off in the task's camera switches is left out of the review. The review is
a second layer: it reads the cameras' pictures, so what it reads can talk it into staying
quiet. The live motion alerts are unaffected by it. If an hour has more than 200 events on a
camera, jerv is told the counts are partial.
**On a TV, live.** In **Cameras**, tap a camera's Cast button: it opens on **Live**. Pick
the TVs and how long (1 min to *Until I stop*, which ends after 2 hours) and Cast. The TV
runs a few seconds behind the door, so talk through your phone, not the TV. While it plays,
the camera's card says **LIVE ON TV** with **+5 min** and **Stop**, and the Cast screen's Sent
list has it. Or ask jerv: "someone's at the front door, put the porch camera on the big TV";
it always asks on a cast card first. A TV already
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

- **No motion alerts:** check the camera's detection is on, that it has a watch view with a
  watch zone listing what you want, and that it sits at that view; the motion events list
  says why each one was dropped.
- **Motion is logged as plain "motion", never as a person:** the settings answer
  `detector_ready: false` when the box's object model did not answer; run **Ops → Update**
  so the `rapidocr` service is rebuilt with it, and ask a session with the debug console to
  read the `rapidocr` logs if it still says false.
- **A package alert never came:** each visit's record says what happened to it. The PWA
  has no list of visits yet (only a tapped alert opens one), so ask a session with the debug
  access to read `GET /api/cameras/motion/packages`. *Not checked: the camera pointed away from the
  door* means a pan/tilt camera was elsewhere when the visit ended: set its Door view, or
  leave it at its watch view. *there was no still from before* means the stream had no calm
  frame from just before (the box restarted, or the camera had just moved). *Nothing was left*
  means the before and after looked the same over the door area: widen the Door area.
- **The camera doesn't follow:** check Follow and the Object model are on, that the camera was
  at its watch view when the person came, and the Follow line on the Detection page: it says
  if the camera was aimed by hand or by jerv (that stops it), proved too slow (it then follows
  by views, which needs saved views), or didn't answer. A follow that just ended rests 30 s
  (a full *Follow for at most* after one that ran out of time) before another starts.
- **Too many or too few alerts:** sensitivity moves both the picture comparison (how big a
  change counts) and the model's confidence and size limits. A repeated drop from the stream
  is written once per reason every 5 minutes, so the events list stays readable.
- **A live cast says it went up but the TV shows a spinner or an error**: the TV fetches the
  stream from the box's `cast` sidecar, which relays it from the camera restream (`camaudio`).
  If that isn't running yet, or hasn't put the camera's stream up, the TV gets nothing to
  play. Try a Look first; then ask a session with the debug console to read the `cast` and
  `camaudio` logs.

The password is kept on the box and never shown again, not even to the debug console.
