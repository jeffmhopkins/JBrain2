# Pixel Watch voice app: a spoken back-and-forth with jerv light (in progress)

> **Status:** In progress · **Last verified:** 2027-01-01 · **Waves:** W0🟡 W1✅ W2🟡 W3🟡

The owner, 2026-12-23: *"Can we start pixel watch app too? With full interactive voice? So a growbot
style conversation, but with a 'jerv light'?"* A Wear OS app for his Pixel Watch 3 (Wi-Fi and
Bluetooth, no LTE; Wear OS 7 since June 2026) beside the phone app in `android/`, installed and paired
from the phone app with an in-app walkthrough. The plan below was reviewed six times against this
repo and the Wear OS docs before the build started; the owner's choices are in "Choices for Jeff".

## Waves

- **W0 (watch test) 🟡** The plan's first unknowns, answered on the real watch before anything leans on
  them: does a watch app install its own update once the phone grants it the right, how long Wi-Fi
  takes to come up, and how its mic and speaker do. The throwaway test build (`android/watch-spike`,
  in the phone app's **Watch test** screen) was built for it and is gone since W3: Add a watch installs
  the real app, grants it the install right and records whether it took, and the real app's own update
  (W3) is the self-install test. **Open until the owner reports** from his watch.
- **W1 (box) ✅** (jerv light, `agent.voice_turn` and the hand-off built first) jerv light (`agent/agents.py`, the five tools, no notes), its voice role and router
  task, the voice route with resumable talks under the owner-device guard, the Watch chat, a watch
  reminder's tool-less turn, and the QR contents beside the picture from `/enroll/show`.
  **Built second: the voice route and the Watch chat** (`api/watch_talk.py`,
  `docs/reference/ASSISTANT.md` "Ways into a turn"). `POST /api/watch/talk?talk=<id>` per turn:
  the speech up as raw 16 kHz mono s16le (`audio/L16;rate=16000;channels=1`), the desk panel's
  JT2 stream back, the talk kept on the box under `X-Talk-Id` so a turn on a new connection
  carries it on; `DELETE /api/watch/talk/<id>` ends it, and `POST /api/watch/talk/report` logs the watch's own numbers for the talk (levels, drops, voice played). Each turn runs as jerv light on
  `agent.voice_turn` at `VOICE_TURN_EFFORT` (`chat` picks both from the persona) into one
  "Watch" chat a day, titled by the day (origin `watch`, migration 0375; each talk marked where it began), and holds the worker's background work
  (`voice_awake_until`). Limits: a minute of speech a turn, 30 s idle, 20 min a talk, two talks
  at once. **Built third: the reply fields, a watch reminder's turn and the QR contents.**
  `[[time]]`, `[[calc: …]]`, `[[days: date]]` and `[[remind: when | line]]` in jerv light's reply, filled in by the
  box when the turn ends (`agent/reply_fields.py`, ASSISTANT.md `jerv_light`): the box's clock,
  `calculate`'s grammar, and the `reminder` tool's own set with every limit, its prompt the
  owner's heard words; each reminder set comes to the watch as a JT2 `REMINDER` chip
  (`0x0B`, "6:00 PM · call Mum") before the ANSWER. Each tag is filed as a step named for the
  tool it stands in for ("Set a reminder", "Worked out a number"), marked `shown_only` so no
  replay hands the model a call it never made; a timer is a reminder tag (owner, 2026-12-24).
  A watch reminder's turn runs in the Watch
  chat with no tools. `POST /api/owner-devices/enroll/show` returns `qr_text`, the QR's
  contents, beside `qr_svg` for the phone app to pass to the watch.
- **W2 (watch app) 🟡** The phone app's connection code moved into a shared module, the `android/watch`
  app (Wi-Fi first, pairing through the phone, the talk, the widget and complication). Its screens pass
  the GUI gate first: the owner picked mock D, the JBrain logo over scrolling captions (`../mocks/watch-app/`).
  **Built; waiting on the owner's watch** (`android/README.md` "The watch app"). `android/boxlink` holds
  what both apps speak to the box with (BoxTls and Conscrypt, the owner CA, BoxPath, Tunnel, pairing, the
  Keystore key); the phone app uses it unchanged. `android/watch` (Wear OS 7, API 37) is mock D's talk
  in a while-in-use mic and playback service: speech found on the watch by loudness against the room (an
  energy endpointer, not Silero, which would bring ONNX Runtime's native code for a first version), the
  mic muted from the end of a question until jerv stops speaking, 20 s of quiet, "thanks" or a tap to
  end, Wi-Fi asked for at the tap with the Add network screen offered when it never comes, each turn's
  line bound to its network and resumed on a new one with `X-Talk-Id`, and REMINDER chips when the box
  sends them. It pairs from a code the phone app leaves through its `HandoverDrop` provider
  (`content write`, the code on standard input), deleted once joined, once refused and after the box's
  five-minute window, and shows the six words. A complication and a tile start a talk, by a per-install
  marker in their own launches; opened from the launcher (or by any other app) it shows the talk screen
  and waits for a tap. The stranger guard as built: no screen lock is required (owner, 2026-12-24: "I didn't want it
  behind a lock"), so the watch's key signs whether or not the watch is locked and anyone holding an
  unlocked watch can talk to jerv light as the owner. Where the owner does set a lock, a talk will not
  start while it is locked and stops within a second when it locks; a talk stops at once when the
  low-latency off-body sensor (where the watch has one) says it came off the wrist. A lost watch is
  cut off by **Revoke** on its row in Device settings → Phones & watch. A Wear Widget waits until a tile is not enough. The phone's half of the hand-over is one call
  (`WatchHandOver`) for W3's walkthrough to make.
  **After the first real talks (owner, 2026-12-24).** The answer shows whole as soon as it comes (the
  phone shows it at once; captions paced to the voice read as a trickle), the voice plays at media
  volume on the built-in speaker, the screen stays on through a talk, and the talks stay on the watch
  to scroll back through by touch or the crown (150 lines, kept in the app's files), each under a line
  with its time. The watch's own **Settings** (from the idle screen): spoken replies on or off
  (`voice=0`), and **Keep listening** on (listening after each reply, as before) or off (**tap to
  talk**: one question per tap, the talk left open on the box for 18 s so the next tap carries it
  on). A switch under the status line pauses auto listening for tap to talk, or back. The tile shows
  the last reply and two buttons, **Tap to talk** and **Listen**, each opening its talk at once (a tile
  cannot hold the mic). The speech detector begins at 10 dB over the room (at least 180 RMS) and stays
  in speech down to 5 dB, and the watch reports each talk's levels and playback to the box log.
  **Hearing and its stages (owner on version 181, 2026-12-24: it heard him only with the watch at his
  face, showed nothing until "Thinking" a couple of seconds on, and went on listening from the watch
  face).** The box's `watch.talk_report` showed why: the watch's mic reads about 155 RMS with nobody
  speaking and his voice at arm's length 200 to 540, while speech had to pass 3.2 times the room (500)
  to begin, and a voice under that bar was learned as the room within a second. `Endpointer.kt` now
  keeps GrowBot's door rules (the room falls at once and rises slowly; an adaptive pause, from the
  watch's own 0.8 s since he likes the speed), measures past a 100 Hz high-pass, and takes its bars
  from a **Mic** setting in Settings, Low, Medium and High (`WatchSettings.Mic`: Low is version 181,
  Medium the default; it also multiplies what is sent, and rides the report as `mic`). Over a room louder than the watch's own quiet mic (a fan, the AC; owner, 2027-01-01: it went in and out unless he cupped the watch) each bar's multiple eases, half as fast in dB as the room rises, down to 1.45 to begin and 1.3 to stay. What he adds
  after the pause, before jerv answers, is taken in: the turn is cut and asked again whole
  (`Ear.more`, `more` in the report). The face says each stage (`Face.kt`): **Listening** (steel
  disc), **Hearing you** (green, from the first frame of a voice, ahead of the decision that
  something began), **Got it** (amber, 0.3 s into a pause), **Transcribing**, then **Thinking** with
  the words the box heard in quotes, then **Speaking**. Tap to talk records by hand: from the tap
  until a second tap, or a hold on the brain until the finger lifts, with no pause ending it and no
  loudness asked of it (`Talk.byHand`); two taps in a breath cancel. A talk never goes on behind the
  watch face (`Talking.leave`): left by the crown, a swipe or another app it stops at once; on a
  dropped wrist an open mic closes and an answer on its way is heard out, the mic staying shut. The
  crown turns the answer or the page by the way it is turned (`Face.crownTurnsAnswer`), so a read
  answer scrolls back up.

  **The screens redone (owner, 2026-12-24: "rebuild the whole user interface", around "a large brain
  logo for touch to talk"; mock E in `../mocks/watch-app/`, approved the same day).** The brain is most
  of the talk screen and is the button, with the state in words under it. Each state differs in shape
  as well as color: an outline at rest, a solid disc in a ring that grows with the voice while the mic
  is open, amber sparks thinking, green and small while the answer fills the screen, gray under a pause
  badge, a broken rose ring offline, a whole rose one when the box never answered. One button along the
  bottom edge is named by what it does: **Auto listen**, **Pause** (auto listen held off for tap to
  talk for as long as the screen lives; the setting is left alone) and **Resume**. The tile's buttons
  go through the same choice (`ListenChoice.kt`), so the screen always says what the open talk is.
  The answer is on the screen whole the moment it comes, read from its top, the crown turning
  it; under auto listen it stays up
  beside the open mic until the next thing is said. A scroll down has **History** (every talk kept) and **Settings** (spoken replies, auto listen,
  volume), each left by a swipe from the left edge, and neither leaves a mic open behind it. The watch
  buzzes as the mic opens and closes. The pairing screens carry their one button on the bottom edge.
  The tile is the logo over two buttons, a mic for **Tap to talk** and a loop for **Auto listen**, and
  no longer shows the last reply. Sizes are in dp for a 192 to 228 dp face (`Face.kt` holds the rules,
  `ScreensTest` lays every screen out on Android 17). Not built: an ambient (dimmed) face.
  **The side button, in place of Gemini (owner, 2026-12-24: "we could actually have that instead of
  Gemini").** The app is offered as the watch's digital assistant (Settings → Apps → Default apps →
  Digital assistant) by an exported `ASSIST` activity, `AssistActivity`, a trampoline with no screen.
  Once JBrain is picked, holding the side button opens the talk screen listening, as the tile and
  complication do, whichever way Keep listening is set; a locked watch shows Unlock and waits for a
  tap, and the mic closes once the screen goes. It starts a talk only while JBrain holds the assistant
  role (`Assist.kt`); once it does, a foreground app could open the talk as the button would, as it
  can Gemini, which a VoiceInteractionService would close. Not yet tried on the watch: Gemini answers
  the hold as a voice-interaction service, and an activity-only assistant is known to work on a Pixel
  Watch from other apps' reports, not from a run here.
  **One app, pairing by itself (owner, 2026-12-24).** The watch app now has the phone app's id
  (`com.jbrain.app`, its code still `com.jbrain.watch`), so the two talk over the watch's Bluetooth
  link (the Wear Data Layer, `play-services-wearable`). A watch with no pairing asks the phone
  (`/jbrain/pair/ask`); the phone, if it is itself paired and confirmed, gets a code from
  `/enroll/show` and sends it with the box's home address; the watch joins exactly as with a
  handed-over code, sends its key's six words, and the phone confirms the one new device only when
  the box's words for it match. No Join tap and no words to read. Add a watch removes the old
  `com.jbrain.watch` app and, updating, opens the new one, which then pairs by itself; the walk's
  own Join still works as before. It removes the old app *before* installing: both claim the
  handover provider's authority, and the installer refused the new one while the old was there
  (`INSTALL_FAILED_CONFLICTING_PROVIDER`, which now names the fix if it is ever seen again).
  **First talks on the one app (owner, 2026-12-24).** Auto listen opens the mic whenever the talk
  screen is open, and again after a talk that ran out on quiet, resting after three in a row that
  heard nothing so the screen can sleep; the status line says **Tap to listen** when the mic rests in
  auto listen, so it never contradicts the switch. Off the wrist ends a talk only once the watch was
  seen worn in it: held in the hand, its first reading is "off", which stopped every talk 35 ms in.
  With spoken replies on, a media volume of zero is lifted half way (the box's log showed every
  reply played to the end at volume 0). The launcher icon is the phone's adaptive icon, which fills
  the Wear launcher's circle; a plain drawable is shrunk inside a white ring.
  For the redesigned screen, the talk now says how a thing said came to nothing (`TalkUi.miss`:
  **not caught** when the box heard no words, **no answer** when it was not reached, refused, or the
  line dropped), cleared when the owner speaks again; and a tap while JBrain thinks or speaks cuts
  that reply and listens at once (in tap to talk too), the answer still whole in the Watch chat.
  In the phone's Chats, a Watch chat's swipe rail is **clear** alone (tap again to confirm), not
  rename, share, scope or archive: the box names it by its day and fixes its scope. Clearing deletes the
  day's record, and the next talk starts it afresh. A day's chat begun before the day names (titled
  just "Watch") takes the day's name at its next talk; a name the owner gave is kept.
  **The watch updates with the phone (owner, 2026-12-24).** The watch looked for its own build at
  most once a day, so after Ops → Update it kept the old one until its next look, and the owner
  updated it by hand. The phone app now puts its build as a Data Layer item (`/jbrain/pair/update`),
  which Play services hands to the watch now or when it is next in reach; a newer build than the
  watch's books a one-off job that asks the box and installs by itself off the screen and out of a
  talk, or offers it on the screen.

  **A cut voice fades, not clicks (owner, 2026-12-24).** Stopping the speaker mid-wave clicked when
  the owner cut a reply short. Every cut of a voice still sounding (a tap, the talk's end, a lost
  line) now fades it out over 30 ms first, and a tap closes the line before the fade so no more
  voice starts it up again; a voice that played to its end is stopped as before.

  **A watch talk's reply stays off the watch (owner, 2026-12-25).** With the phone app in the
  background, its "jerv replied" note for a Watch chat was mirrored to the wrist that had just heard
  the answer. The box marks those notes `local`, and the phone posts them local-only, so they stay
  on the phone; reminders and every other note still reach the watch. A note replayed after the
  phone was offline is not marked and can still reach it.
- **W3 (walkthrough and updates) 🟡** **Built; waiting on the owner's phone and watch** (`android/README.md`
  "Add a watch" and "The watch app"). **CI** builds the watch app's release (unsigned, R8) and publishes
  `jbrain-watch-unsigned.apk` and its `.json` (version, sha256, its own source hash) beside the phone app's
  on `android-latest`, each published only when its own source changes. **The box** signs it on every
  Ops → Update with the phone app's key (`owner_tunnel/app_release.py` `WATCH`, kept as `watch.apk` and
  `watch.json`), and serves it only to an enrolled, confirmed device over the owner site, never to a
  session: `GET /api/owner-devices/app/watch` (version and size) and `/app/jbrain-watch.apk`. **Add a
  watch** in the phone app (Device settings → Phones & watch, and the icon's long-press menu) replaces the Watch test:
  mock D's seven steps (developer options; ADB and wireless debugging, the same Wi-Fi checked and the
  watch found by mDNS; pair with the code; install the box's signed build and grant its install right by
  appops, checked by `appops get` and the installed version; send the code, the phone asking
  `/enroll/show` as the owner and handing `qr_text` over with `WatchHandOver`, then watching Settings →
  Devices for the watch that joins; check the words and confirm it; say hello, checked by the box having
  heard from the watch after the confirm, `last_seen_at` past `confirmed_at`), each with a plain fix, kept
  and resumed with a welcome back (`AddWatch`). The phone dials only the watch it proved: the address the
  owner typed, else the host the six-digit pairing reached (`WatchLink.connectTo`), never just any
  `_adb-tls-connect` on the Wi-Fi, and fixed for each step (Kadb 2.1.1 trusts every TLS peer and does not
  expose its certificate, so the host is what is pinned). Send the code first wipes the watch app
  (`pm clear`), so a watch added again joins instead of keeping its old pairing, and the watch puts a
  handed-over code ahead of any pairing and forgets the old one when it joins. The gate is the six
  words: nothing is let in until the owner confirms that the watch shows the box's words for the device
  that joined (a four-character check of the code was tried and dropped: anyone holding the code can show
  it). Say hello keeps asking the box for about 90 s, since the box stamps a device's last word at most
  once a minute. **Update the watch** (Ops → Updates, and Done) runs over wireless debugging
  (wireless debugging, pairing only if the watch forgot the phone, install). **The watch** asks the box
  for a newer build when its screen opens, at most daily once the box has answered that nothing is new;
  with the install right it streams the build into Android's installer for the owner's tap, and without
  it says to update from the phone (Ops → Updates → Update the watch).

## Owner decisions (2026-12-23)

- Pixel Watch 3, no LTE. Wi-Fi first in version 1, the phone's Bluetooth only when there is no Wi-Fi.
- jerv light has no notes access. Its tools: the time, reminders, math, web look-up, hand-off to full jerv.
- Install and pair from the phone app, with a good in-app walkthrough of every step.

## What using it feels like

You tap the jerv widget or the complication on your watch face and just start talking. The watch shows a small listening ring, jerv answers out loud from the watch speaker (or your earbuds) within about two seconds for a plain answer (longer when it uses a tool), and the words scroll on the screen as it speaks. Then it keeps listening, so a follow-up needs no second tap.

- **A real back-and-forth.** Like Dave in GrowBot: you talk, it answers, you talk again. About 20 seconds of quiet, “thanks”, or a tap on the screen ends it.
- **Short answers.** jerv light answers in one to three spoken sentences and uses only a few quick tools: the time, a reminder, math, a web look-up. It has no access to your notes.
- **Bigger asks go to full jerv.** “Plan my trip” gets “I’ve passed that to jerv, it’ll be in the app”, and the work lands in a normal jerv chat on your phone.
- **Everything is kept.** Each talk is saved to a Watch chat you can read in the app afterward, the way the Desk panel chat works today.
- **Tap to cut it off.** A tap while it speaks stops it. Talking over it comes in a later version.

There is no “Hey jerv” wake word. Wear OS lets an app use the mic only while you have it open (or from a service it started while open), and a mic on all day would empty the battery, so a tap or a watch-face shortcut always starts a talk.

## First version: small enough to try soon

The first version is a conversation app on the watch that reaches the box on its own, by Wi-Fi when it can, plus a jerv light on the box with five tools. It reuses almost everything the box already has for the desk panel and GrowBot.

1. **The watch app** (`android/watch`, next to the phone app in the same Gradle project). One screen: listening ring, live captions, tap to stop. A Wear Widget (the next step from tiles; a tile still works as a fallback) and a complication open it in one tap. It targets Wear OS 7 (Android 17, API 37), which the Pixel Watch 3 has run since June 2026, so the watch app declares and asks for the local-network permission itself (plus the Wi-Fi-state permission for the Add network screen), and runs the talk in a microphone foreground service, from version 1.
2. **Wi-Fi first.** The watch is its own paired device with its own key, like a phone. When a talk starts it asks for Wi-Fi and keeps asking through the talk: on home Wi-Fi it goes straight to the box’s `:8443`, on any other Wi-Fi through the Cloudflare tunnel. Until Wi-Fi is up it starts on the tunnel over the phone’s Bluetooth link, holding the speech it has heard until that connection is ready, and moves to Wi-Fi at the next turn once Wi-Fi arrives. You are already talking while it connects, so the wait is mostly hidden.
3. **The phone app’s connection code, shared.** Pairing, `BoxPath`, the tunnel and the post-quantum TLS (`BoxTls`, bundled Conscrypt) move into a module both apps use, so the watch speaks exactly what the box’s owner site requires.
4. **A streaming voice route on the box.** One talk at a time, kept on the box so it survives a change of connection: audio up; back come what it heard, a line per tool, and the reply spoken a sentence at a time. It is the desk panel’s streamed turn (`panel_stream`) made to stay open for the next thing you say.
5. **jerv light**, a new agent next to jerv: a short spoken-answer prompt, its own quick model setup (below), and five tools. It hands bigger asks to full jerv.
6. **The box’s own voice, every word.** Parakeet hears (the box's only speech-to-text since 2026-12-22), Kokoro speaks in your read-aloud voice with your pronunciation list, as GrowBot and the panel do.
7. **Install and pair from the phone app** (next section). Updates come with Ops → Update like the phone app’s: CI builds the watch app too, and the box signs it with the phone app’s key.

Not in the first version: talking over jerv, a watch-face answer tile, and more tools.

### Installing it from the phone app

The watch can’t install a file you hand it the way a phone can, so the phone app does it once over Wear OS’s wireless debugging, which needs no computer:

**The phone app walks you through all of it** (Jeff, 2026-12-23). Add a watch is a step-by-step screen, one step per page: a picture of the watch screen to look for, the exact menu path, a check that turns green when the phone sees the step done (Wi-Fi shared, watch found, paired, installed, enrolled, words confirmed), and a plain fix when a step fails, such as “the watch isn’t on your Wi-Fi” or “the code expired, tap Pair new device again”. It can be left and resumed where it stopped. The watch app shows the matching step on its own screen.

1. On the watch, turn on Developer options (Settings → System → About → Versions → tap Build number seven times), then ADB debugging and Wireless debugging. Watch and phone on the same Wi-Fi.
2. In the phone app, Device settings → Phones & watch → Add a watch. On the watch tap Pair new device and type the six-digit code it shows into the phone. The phone app finds the ports itself.
3. The phone app installs the watch app it got from the box and lets it install its own updates from then on. Pairing is once; after a restart or a Wi-Fi change wireless debugging needs reconnecting, which only matters for the fallback below.
4. The watch has no camera, so the phone app pairs it. The box gives the phone app the pairing QR’s contents (returned beside the picture that Device settings → Phones & watch gets today), and the phone app passes them to the watch over the same wireless-debugging link, as a file only the watch app can read, never on a command line. The watch, with the box’s owner certificate built in like the phone app, makes its key and enrolls itself bound to home Wi-Fi, and you compare the six words on the watch with Device settings → Phones & watch, as for a phone.
5. After that, each Ops → Update makes a new watch build too. The watch fetches it from the box itself and, on its charger, installs it with nobody tapping (`UpdateJob.kt`, every six hours, never mid-talk; owner 2026-12-24: no updating the apps by hand). Opened, it still offers the tap. It does so only for a day after Ops → Updates' Update now, and not at all with its switch there off, as for the phone app (`docs/plans/ANDROID_APP_PLAN.md` design change 8).

If Wear OS refuses the watch’s own installs, step 5 falls back to turning Wireless debugging on for each update; the phone app reconnects and installs it. No Android doc promises the self-install works on Wear OS, so it is the first thing to test on your watch.

## How it works

```
Watch app ──home Wi-Fi──▶ box :8443 ─┐
    │                                 ├─▶ voice route ─▶ Parakeet ─▶ jerv light ─▶ Kokoro ─▶ back to the watch
    └─other Wi-Fi, or the phone's ────┘                                │
      Bluetooth ─▶ Cloudflare tunnel                                   └─hand-off─▶ full jerv (a new chat)
```

The watch listens, plays and holds its own connection to the box. The box does the hearing, thinking and speaking. The phone is only a pipe when the watch has no Wi-Fi.

- **Watch app.** Kotlin with Compose for Wear OS, its own module beside `android/app`. It notices speech on the watch itself (the Silero detector GrowBot runs in its page) and sends only that, which saves battery and radio. In version 1 it mutes its mic while it speaks, so it never hears itself.
- **Picking the road.** At the tap the watch asks Wear OS for Wi-Fi with the high-bandwidth request from the Wear OS network guide. Wi-Fi may be off while Bluetooth is up and is not instant to bring up, and it never comes up with no saved network in range, so the talk starts on Bluetooth and moves over when Wi-Fi arrives. The request only joins a saved network and can’t override Wi-Fi switched off, so the app offers the watch’s Add network screen when Wi-Fi never shows up. Then the phone app’s `BoxPath` rule decides: the box seen on this Wi-Fi means straight to `:8443`, otherwise the tunnel. Each connection is bound to its network, and the Wi-Fi request is released when the talk ends.
- **Its own key and TLS.** A P-384 key in the watch’s Keystore, a client certificate from the box, and Conscrypt offering only X25519MLKEM768, as in the phone app. Revoking the watch in Device settings → Phones & watch ends its stream at once, as for a phone. Wear OS 7 requires the local-network permission for the home road; the watch app asks for it on the watch.
- **Voice route.** A new owner-device route shaped like the desk panel’s `/api/endpoint/converse` with `jt=2`: what it heard, a line per tool, then speech a sentence at a time. It differs in taking speech chunks, not one recording, and in keeping each talk on the box under an id: a turn on a new socket (the move to Wi-Fi, or a dropped network) resumes the same talk. Every stream is held by the owner-device guard, so revoking the watch ends it at once.
- **jerv light.** A new entry in `agent/agents.py` next to jerv, with its own short tool list and the spoken-turn note the desk panel uses (`SPOKEN_TURN_BLOCK` in `api/agent.py`). It runs as you, so every tool keeps its normal approvals: a Proposal it stages waits for your tap in the app. Like jerv, it has no access to your notes: it can neither read nor write them (Jeff, 2026-12-23). Reminders from the watch are the one new write path, so they get their own security review.
- **Why not just full jerv**, which the desk panel already speaks? Speed. Every agent runs on `agent.turn` today. jerv light gets its own router task (say `agent.voice_turn`): low effort and a short, stable prompt, run in a new voice role with a warm slot, so the prompt stays primed. The priming and warm-keeping code knows only agent.turn today, so it learns the new task too. That copies how GrowBot is quick: a small model in a primed slot of its own, the box’s background work paused while it is awake (growbot\_awake\_until), and look-ups that skip the agent loop. jerv light pauses background work during a talk the same way, and answers the time, does math and sets reminders as fields of its reply rather than agent-loop tool calls. Math uses jerv’s existing calculate tool and its safe expression grammar, worked out by the voice route, so a sum costs no extra model call. A reminder field goes through the same reminder code as the tool, with all its limits. Its prompt is your own words as heard, never model text, and when it goes off the box runs a short turn in the Watch chat with no tools, whose reply is the reminder. A phone that was offline gets the notification when it reconnects, and the Watch chat reply leads with it. A web look-up or a hand-off still costs one more model call, so the 2 s target is for answers without one. On a model with no role pool it shares jerv’s slot and is slower.
- **Hand-off.** New behavior: “pass this to jerv” starts a separate new jerv chat with your words, and the watch says where to read it. (Today a desk panel turn runs full jerv in one rolling Desk panel chat instead.)

## Later versions

- **Talk over it.** Barge-in the way GrowBot does it since 2026-12-14: your voice has to be well above jerv’s own echo for a second before it stops. On a watch the speaker sits next to the mic, so this waits for real measurements.
- **Leave the phone at home.** Version 1 already works with the phone at home whenever the watch is on Wi-Fi. Jeff’s Pixel Watch 3 has no LTE, so away from Wi-Fi it still needs the phone; nothing more to build here unless a later watch has LTE.
- **More tools** for jerv light, picked from how you actually use it (where am I, home status, lists, calendar, a camera check).
- **Glanceable answers.** A tile that shows jerv’s last answer and any reminder it set.
- **Faster starts.** A shortcut from the watch’s side button if Wear OS allows remapping it, and starting with the screen off once the talk is open.
- **Dave on the wrist.** The same route with Dave’s persona, if you want it.

## Main risks

| Risk | Why it matters | What we do |
| --- | --- | --- |
| The watch won’t install its own updates | Wear OS often hides “install unknown apps”, and no Android doc promises a granted watch app can install its own builds | Grant the right once over wireless debugging and test it first; if refused, each update goes through the phone app’s wireless-debugging install |
| Wireless debugging is fiddly | It needs ADB debugging on too, pairing and connecting use different ports, and it needs reconnecting after a restart or a Wi-Fi change | The phone app finds the ports itself and walks you through one screen; it is needed once if self-updates work |
| A stranger with your watch | A stranger could, through jerv light or the hand-off, reach your rough location, reminders, scheduled tasks and the web | No screen lock is required (owner, 2026-12-24), so whoever holds the watch can talk as the owner; a talk stops when the off-body sensor fires, or when it locks if a lock is set; nothing is approved from the watch; revoke it in Device settings → Phones & watch, which cuts it off at once, an open talk included (`owner_tunnel/guard.py`) |
| Battery | Wi-Fi uses more power than Bluetooth, and an open mic and the speaker add to it | Wi-Fi only for the length of a talk; talks end on 20 s of quiet; the watch sends only speech; measure a week of use |
| Wi-Fi takes a moment to come up | It may be off while Bluetooth is connected, and never comes up with no saved network in range | Ask for it at the tap and keep asking; start on the tunnel over Bluetooth, hold heard speech until connected, move to Wi-Fi at the next turn |
| Delay | A web look-up or hand-off adds a full model call on top of the \~2 s target | Own voice role with a warm slot and primed prompt, background work paused, time and reminders as reply fields; stream everything; speak the first clause early as GrowBot does; log each turn’s wait by road, like GrowBot’s `voice_wait` |
| Post-quantum TLS on the watch | The box’s owner site takes only X25519MLKEM768, and the watch’s own TLS may not offer it, as on the phone | Bundle the same Conscrypt the phone app uses (PR 2717) and check the handshake on the watch first |
| Pairing without a camera | Phones pair by scanning the QR, and the box hands out only a picture of it | The box also returns the QR’s contents to the phone app, which passes them on as a private file; the six-word check and the box’s signature stay the same; the watch enrolls bound to home Wi-Fi |
| Pairing by itself over Bluetooth | A watch that asks gets a pairing code from the owner's phone with no one tapping (owner, 2026-12-24: "auto pairing and joining") | The watch app has the phone app's id (`com.jbrain.app`; the box signs both with one key), and the Wear Data Layer carries a message only between that same app on both ends, signed by the same key: only our app on a watch connected to the owner's phone can ask, and only his phone app answers (`PairTalk`, `AutoPair`, `WatchPairListener`). The code is checked against the owner CA as a handed-over one is, and the phone lets the new device in only when the box's words for its key are the ones the watch sent |
| The code exposed during the hand-over | Kadb 2.1.1 exposes no peer certificate, so only the watch’s host is pinned: an active attacker on the home Wi-Fi can relay the six-digit pairing to the real watch and then take the one-time code handed over at its own address, and join with it | The six-word check and the owner’s confirm are the gate: the phone says to confirm only if the watch shows those exact words, and anything that joined but is not confirmed is never let in. A real pin would need the paired peer’s key, which Kadb does not expose |
| The mic is cut when the app is not on screen | Wear OS 7, which the watch runs now, limits background mic and audio to services started while you use the app | The talk runs in a mic service started from the open app, so a wrist-down mid-talk keeps going |

## Choices for Jeff

| Choice | Options | Recommendation |
| --- | --- | --- |
| Which watch | Pixel Watch 3, Wi-Fi and Bluetooth, no LTE (Jeff) | Build for Wear OS 7 (Android 17, API 37), which the Pixel Watch 3 has run since June 2026. It has wireless debugging, so installing from the phone app works. With no LTE, the watch can reach the box without the phone only over Wi-Fi |
| How the watch reaches the box | Wi-Fi first, the phone’s Bluetooth when there is no Wi-Fi (Jeff chose this, 2026-12-23) | Decided. Costs about one extra wave of work in version 1: the shared connection module and pairing the watch through the phone app |
| jerv light’s tools | Any of: time, reminder or timer, web look-up, hand off to full jerv, where am I, home status, lists, calendar | Decided: five tools, time, reminder, math, web look-up and hand off to full jerv, and no notes access (Jeff, 2026-12-23). Add more after a week of use |
| jerv light’s model | Its own quick voice task (low effort, its own role with a warm slot, primed prompt), or the same setup as jerv (agent.turn) | Its own quick voice task. A spoken reply wants the first word in about 2 s; full jerv is one hand-off away |
| Where talks are saved | A Watch chat in the app, or not kept | A Watch chat, like the Desk panel chat, so you can read back what was said |
| How a talk ends | After 20 s of quiet, or only on a tap | 20 s of quiet or “thanks”, plus a tap. Kinder to the battery |

## Sources

- [Wear OS 7 on Pixel Watch 2, 3 and 4](https://9to5google.com/2026/06/16/pixel-watch-wear-os-7-june-2026-update/): rolling out from 2026-06-16, Wi-Fi models included. [Wear Widgets explained](https://9to5google.com/2026/05/22/google-explains-new-wear-os-widgets/): the next step from tiles, which are still supported.
- [Wear OS 7 behavior changes](https://developer.android.com/training/wearables/versions/7/changes): background audio needs a while-in-use foreground service; apps targeting API 37 need the local-network permission.
- [Wear OS network access](https://developer.android.com/training/wearables/data/network-access): a watch near its phone sends traffic through the phone by default; Wi-Fi only when asked for, and not instantly.
- [Debug a Wear OS app over Wi-Fi](https://developer.android.com/training/wearables/get-started/debug-wifi): ADB debugging plus Wireless debugging, pairing code and ports.
- [WearLoad](https://wearload.github.io/index_en.html): Wear OS often hides “install unknown apps”; a one-time wireless-debugging step grants it.
- [Kadb](https://klibs.io/project/flyfishxu/Kadb): a Kotlin library that pairs with wireless debugging and installs apps from a phone, the likely base for Add a watch.
- In the repo: `docs/plans/GROWBOT_PLAN.md` (voice path, barge-in, measured waits), `backend/src/jbrain/api/endpoint.py` and `panel_agent.py` (the desk panel’s spoken jerv), `api/owner_devices.py` (pairing codes), `android/README.md` and `BoxTls.kt` (pairing, home or away, post-quantum TLS).
