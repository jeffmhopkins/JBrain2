# Door talk: jerv hears and speaks through the cameras, and talks to visitors at the door

> **Status:** In progress · **Last verified:** 2026-12-31 · **Waves:** A0✅ A1✅ A1b✅ A1c◻️ A2✅ A3✅ A3b✅ A4✅ A5◻️

Jeff (2026-12-22): *"We want tools for audio for both the back end and for agents. I'm
thinking motion is detected at the front door, jerv prompts the pedestrian, who responds and
has a conversation? He can then relay information to me if needed, or maybe as soon as that
conversation actually starts it would alert me and then I could take over and speak through
it as well."* And: *"a back end way for it to listen to audio and if there is actual English
being spoken … transcribe it … useful if a trigger for the front door wasn't enabled. We can
maybe even get a knock to be recognized."*

The cameras are the two Wyze Cam Pan v3 on Thingino from `LAN_CAMERAS_PLAN.md`. Each has a
microphone and a speaker. No doorbell is bought until A5 shows the camera's own speaker and
mic are good enough from where it hangs.

## 1. What the box already has

- **Speech in and out, on the box:** Kokoro TTS and Parakeet STT in `tts-stt`
  (`transcribe.py`, `video/narration.py` for the WAV fetch), and the **CED-tiny sound
  tagger** at `tts-stt`'s `POST /tag`, which scores a clip against AudioSet's 527 classes:
  *Speech*, *Knock*, *Doorbell*, *Ding-dong*, *Dog*, *Vehicle* among them. That is the
  "is someone actually talking, or knocking" sense, already on the box and cheap on the CPU.
- **The camera side:** the Thingino driver, the LAN guard, the activity log and the motion
  pipeline (`LAN_CAMERAS_PLAN.md` W1, W3a, W3b), whose events and alert path this plan feeds.
- **A voice round-trip shape:** the panels' talk (`api/endpoint.py`, `panel_stream`), which
  turns a recorded question into a spoken answer. The door is the same loop with a stranger on
  the other end and a much narrower agent.

## 2. How audio reaches the camera: a go2rtc sidecar

Thingino serves the camera's microphone as the audio track of its RTSP stream and takes sound
for the speaker on the **RTSP back channel** (the ONVIF one; PCMU or AAC, per prudynt and the
Thingino maintainers), which ffmpeg cannot send. [go2rtc](https://github.com/AlexxIT/go2rtc)
(MIT) can, and it is what Thingino's own Frigate guide uses for two-way talk. So:

- **`camaudio`**, a stock go2rtc release pinned by version and checksum, on a new `cameras`
  network that only it and the api join. It publishes no port and its API takes a token the
  api mints into `internal_secrets`. It needs a route to the LAN, so the network is not
  `internal`; the api only ever hands it sources built from a camera row whose address passed
  `jbrain.lan.lan_address`, so it is never pointed anywhere else.
- **The api owns its config.** Each camera is a go2rtc stream (`cam_<id>`), put through
  go2rtc's API when the camera list changes or the sidecar restarts. The password lives in
  go2rtc's memory, never in a file. The RTSP URL shape lives in `thingino.py`, beside the rest
  of the wire, so the first real install corrects it in one place.
- **Listening:** the api runs ffmpeg (already in its image) on go2rtc's re-served RTSP and
  reads 16 kHz mono PCM. **Speaking:** the api renders a WAV, parks it behind a one-time
  internal URL, and asks go2rtc to play it on the stream's back channel
  (`POST /api/streams?dst=cam_<id>&src=ffmpeg:<url>#audio=pcmu#input=file`).
- **Locked down (A1 review):** go2rtc loads only the modules door talk and the cast live view
  use; its `exec` (which `ffmpeg:` sources run through) may start ffmpeg alone, and the
  `exec:`/`echo:`/`expr:` sources are off, since whoever holds its API could otherwise run
  anything. Its API serves only the stream and media paths (no web UI, no `/api/config`), its
  RTSP restream asks for the same password (the host can reach a container's bridge address),
  and it logs errors only, since higher levels print sources with the cameras' passwords. The
  api's sync pass only puts a stream go2rtc lacks: a PUT replaces the stream and cuts off its
  readers. The clip route answers a 401 with a Basic challenge, which ffmpeg needs before it
  sends a URL's credentials.
- **One seam:** `jbrain/cameras/audio.py` is the only code that knows go2rtc. Tests run
  against a fake go2rtc and a fake PCM source.

## 3. The audio toolkit (backend)

`jbrain/audio/`, small pure pieces every later wave uses:

- `pcm.py`: WAV read and write, resample to 16 kHz mono, RMS and peak in dBFS, gain.
- `vad.py`: an energy endpointer with a noise floor that follows the street: *speech started*,
  *speech ended after N ms of quiet*, a hard cap. Good enough to take turns; CED decides
  whether it was speech.
- `tagger.py`: the CED client (`/tag`), and the door's label set (speech, knock, doorbell,
  dog, vehicle) with per-label floors.
- `tts.py`: Kokoro to WAV, the read-aloud voice by default.

## 4. Agent tools

Both jerv-only, in `NEVER_CREW_TOOLS` and the *Cameras* task tool group, like `camera_look`:

- **`camera_say`** (camera, text up to 400 characters): the read-aloud voice (a Qwen3 or cloned one too), then
  the camera's speaker. One saying at a time per camera.
- **`camera_listen`** (camera, 2 to 30 seconds): what was heard: the transcript if there was
  English speech (fenced as untrusted data), the top sound tags, and how loud it was. The audio
  is never kept.

**A chat holds a camera before it may use either** (owner, 2026-12-22: *"a session would be
taking over a camera, and that would be something that would need approval for me … a timed
thing … for a set amount of time or for until the session ends"*). The first call stages a
`camera-talk` card; the owner picks 15 minutes, an hour, four hours or *This chat* (a chat that
stays open never ends, so *This chat* lasts up to a week, like JControl's). One chat holds a
camera at once: approving another takes it from the first, and the owner can let go early.
The grant is one owner-only settings row (`cameras/talk_grants.py`); a tool only reads it.
Stills and moves keep their own rules. The front door's visitor mode (§6) needs no card while
it is switched on, since a visitor cannot wait for a tap.

Plus owner routes for the PWA (`POST /api/cameras/{id}/say`, a text or a recorded clip; `GET
/api/cameras/{id}/listen`) and debug routes, so a debug token can test both on the real camera
with no terminal (CLAUDE.md #10). The debug routes work only on a camera the owner has lent to
a chat right now, so a token handed to a coding session is never a standing way into the
house's microphones.

**A stranger's words are not the owner's.** While a chat holds an outdoor camera, whatever is
said at the door reaches jerv, who still has its other tools. The transcript is fenced, and
`camera_say`'s description tells jerv never to repeat what it learned from notes or tools to
whoever is at a camera. That is advice, not a wall; the door conversation (§6, wave A3) is the
wall: it runs on a persona with no tools at all.

## 5. The ear: always listening, keeping nothing

Per camera, behind a *Listen at the door* switch (off by default): the api keeps the camera's
audio flowing through a few seconds of memory. When the level rises over the floor, the window
is tagged. *Knock*, *Doorbell* or close *Speech* over their floors makes a **sound event** that
joins the motion pipeline as a trigger beside the camera's own motion, through the same rules,
quiet hours and caps. Nothing is written but the event row (the labels and scores). This is
what lets the door work when the motion zone misses someone, and what hears a knock.

## 6. The conversation at the door

**Starts on** a person in the door zone who stays a few seconds (W3b's dwell rule with a new
*talk* action), or a knock, doorbell or speech event. Never on someone walking past.

**The door agent is not jerv.** It is its own persona with no tools at all: each turn it gets
what the visitor said, fenced as untrusted data, and answers with JSON (`say`, `end`,
`tell_owner`). The code does the speaking, listening and alerting. Its rules:

- It says it is the house's assistant, and that the conversation is recorded.
- It never says whether anyone is home, when anyone will be back, names, schedules, or
  anything from the owner's notes; it knows none of them.
- It takes a message, tells a delivery where to leave a package, and ends politely.
- It cannot open, unlock or turn on anything, because it has no tools to do it with.

**The loop:** greet; listen until the visitor stops (the endpointer, at most 20 s); Parakeet;
the agent; speak. Listening is muted while the speaker plays, so the camera does not hear
itself. At most 8 exchanges or 3 minutes. Silence twice ends it.

**The owner hears about it at once:** when the conversation starts, a notification names the
camera; a tap opens it (no buttons, §7). When the agent has something for the owner
(`tell_owner`), that is the notification's new text; when it ends, a summary ("A delivery
driver left a package by the door"). One notification per conversation, on the phone's camera
channel, each word replacing the last. The transcript and the recording stay with it.

## 6b. Outside and inside cameras

Jeff (2026-12-22): *"I plan on having one of these in my house so that we can play around with
agents. So not all audio would be locked behind that. It would be a toggle for the outside
cameras."* Each camera gets an **Outside** switch. On: the visitor greeting, the recording
notice and the narrow door agent of §6. Off: the camera is a microphone and speaker for
talking with jerv in a room, in its own rolling chat per camera, the way the desk panel has one.
There it is the full jerv, like the desk panel (owner, 2026-12-22: data loss through an
indoor camera "is basically a non-issue"); approvals still wait for the owner's tap in the app. An inside camera gets its own wave once the
door works.

## 7. Taking over

Jeff (2026-12-22): *"I might get something like a movement notification at my front door, and I
pull it up and I see someone's waiting there, and I have an easy way to have jerv answer it, or
to take over the conversation myself."* That is the main flow. The alert carries no buttons (the
owner's rule for notifications); its tap opens that camera's live view, which has two actions,
**Let jerv answer** and **Talk myself**, and either can be switched to mid-conversation. A front
door setting says whether jerv greets a visitor at once, or waits for the owner to choose and
steps in after a short delay (default: waits 20 seconds).

The takeover screen (mockups first, the owner's rule for camera screens; the first round is
`../mocks/door-talk/mock.html`):
the live still, the visitor's words as they come, and a hold-to-talk button. Taking over stops
the door agent mid-turn; the owner's clip plays through the speaker. It is walkie-talkie, not
a phone call, because it has to work away from home through the tunnel, where WebRTC's UDP
does not reach. A full-duplex call at home can come later.

## 8. What is kept (owner, 2026-12-22)

Jeff chose *transcripts plus audio of door talks*. Background listening saves nothing: the
ear keeps only labels and scores, and a passer-by is never recorded. A door conversation keeps
its **text transcript and its audio** (both sides, as one clip) with its event, for the motion
retention period, and plays back from the event. Recording people's speech has legal limits in
some states, so the agent says up front that the conversation is recorded.

## 9. Waves

### A0 — the plan ✅

This doc.

### A1 — the audio toolkit, `camaudio`, and the two tools ✅

`jbrain/audio/`, the go2rtc sidecar and its seam, `camera_say` and `camera_listen`, the timed
camera card (migration: the `camera-talk` proposal kind) and its foot in the chat, the owner
and debug routes, all against a fake go2rtc. go2rtc's API is also published on the host's
loopback, behind `camaudio.token`, for the cast thread's live view of a camera on a TV (over
go2rtc's HLS); go2rtc's stream list is checked each minute and a missing `cam_<id>` is put
back, so that view can count on it. Sayings and
listens are not in the camera activity log (its `kind` CHECK is look and move); a door
conversation is its own record (A3).

### A1b — chat camera switches ✅

Jeff (2026-12-22): a chat's Settings tab gets a switch per camera, by name. With a camera on,
stills and moves need no approval in that chat; hearing and speaking always go through the
card above. Built (mock 8 in `../mocks/door-talk/mock.html`):

- `cameras/chat_switches.py`: one owner-only settings row, `{chat: {camera: until}}`. `until`
  is null for a switch the owner turned on, or a task run's window, which ends by itself.
- `agent/camerachat.py`: the gate in front of `camera_look` and `camera_move`. A camera
  switched off in the chat stages a `camera-talk` card with op `camera_chat_on` (no new
  proposal kind, so no migration), whose enact switches it on. Approving the timed audio card
  switches the camera on too. A turn with no chat (a background loop) passes.
- Owner routes: `GET /api/cameras/chat/{chat}` (each camera's switch and who holds its
  microphone) and `PUT /api/cameras/chat/{chat}/{camera}`; switching off also takes back the
  microphone and speaker if this chat holds them.
- A task whose Cameras group is on gets every camera switched on in its run's chat for the
  run (`tasks.runner`, `RunCameraOpener`): from its start, late or not, until it ends (at most
  `WINDOW_S`), so tasks behave as before. A switch the owner turns on mid-run stays. A task's
  Cameras group is on unless the owner turns it off, as it was before this wave.
- The PWA: *Cameras in this chat* and *Mic and speaker* in a jerv chat's Settings tab.

Every chat that used to look through a camera without asking now asks once, on a card.

### A1c — clips ◻️

A `camera_clip` tool takes a few seconds of the camera's stream as a chat video through
camaudio's restream. Its storage and retention are shared with the motion clips the LAN
cameras thread is building (`LAN_CAMERAS_PLAN.md`), so it lands after them.

### A2 — the ear ✅

Built (the shape agreed with the LAN cameras thread, which owns the pipeline):

- `cameras/ear.py`: a camera is listened to while detection is on, its `listen` setting is
  on (`DetectionSettings.listen`, off by default, set through the camera's detection
  settings), and a watch zone on its watch view names a sound. Its audio is read from
  camaudio as it plays (`CameraAudio.hear`), two seconds at a time; a window quieter than
  -40 dBFS is never sent anywhere, a louder one goes to CED (`/tag`) beside the read, one at
  a time, and a knock, doorbell or speech over its floor that a zone names runs the motion pipeline with `source="sound"`, at most once in 10 s
  a camera. It holds off while the camera's speaker plays and while a door talk runs on it.
  Nothing heard is kept: the event has the label and its score.
- The rules (`motion_rules`): `knock`, `doorbell` and `speech` are classes a watch zone can
  name (up to 8 classes a zone). A sound has no box: it matches only a watch zone naming
  it, no ignore zone masks it, it has no dwell and the picture's confidence floor does not
  apply (its own floor did). A camera aimed away from its watch view still drops it.
- The pipeline (`trigger(heard=…)`) runs the zones on what was heard in place of the
  detector, with the still as for motion, and records a dropped sound once a while, as the
  stream does. Migration `0367_camera_sound_events.py` lets an event's `source` be `sound`.
- jerv's wake brief says `heard: knock` (and that the microphone heard it), with the still;
  the phone's line is "Knock at Front door". The wake turn's tools are unchanged: it does
  not speak.

### A3 — the door conversation ✅

Built:

- `doortalk/persona.py` and `prompts/door_reply.prompt`: the door agent on its own router
  task, `door.reply` (the small slot, low effort, following the primary model, hidden from
  the model picker). No tools; the visitor's words fenced; JSON out, held to its caps. A bad
  answer or a failed call still gives the visitor a sentence.
- `cameras/audio.py` `listen_turn`: the camera's audio streamed through the endpointer, a
  little pre-roll so the first word is whole, the stream let go of the moment the turn ends;
  nobody speaking by the wait (8 s) is no turn.
- `doortalk/engine.py`: one conversation per camera. The fixed greeting with the recording
  notice, every time, also before the owner speaks; then listen, Parakeet, the agent, speak,
  never listening while the speaker plays. Ends on the agent's goodbye, two silences, 8
  exchanges or 3 minutes (a goodbye said for the last two). Taken over: the agent stops
  answering (an answer it was thinking about is dropped), the owner's typed words (in the
  read-aloud voice) or held-to-talk clip play through the speaker, the visitor's words keep
  coming, only End or 10 minutes stop it; handing back lets jerv answer again.
- `app.door_talks` (migration `0365_door_talks.py`): the lines as they go, then the summary
  and one WAV of both sides (a blob in `blob_refs`). Owner-only, refused to jmolt. Swept with
  its camera's motion events (`cameras/retention.py`); a live one never. A restart ends what
  was live.
- Owner routes (`api/door_talk.py`): `POST /api/cameras/{camera}/door` (`mode` jerv or owner,
  the alert's `event_id`), `GET /api/cameras/door-talks[?camera_id]`,
  `GET /api/cameras/door-talks/{id}` (live lines while it runs), `take-over`, `hand-back`,
  `end`, `say` (text), `clip` (a WAV body), `audio.wav`. Debug routes under
  `/api/debug/door-talk/` start, read and end one on a camera the owner has lent to a chat,
  so a session can try the real door with no terminal.

### A3b — answering by itself ✅

- A watch zone may ask for the door agent (`WatchRule.answer`), and a camera turns it on with
  `answer_door`, its Outside switch (§6b). An alert (wake or notify) from such a zone, on
  such a camera, has the agent answer after `answer_wait_s` (default 20 s, 0 at once), the
  owner's chance to choose first. A person who stays (the zone's dwell), a knock, a doorbell
  or speech (A2) can all be what alerted; a quick drop-off that never knocks and doesn't
  stay is never an alert, so it stays quiet. Quiet hours, the repeat limit and the cap
  apply as to any alert, and a hit only logged is never answered.
- The engine (`DoorTalks.answer_later`): one wait per camera; it answers only if no
  conversation started meanwhile (the owner's *Let jerv answer* or *Talk myself*) and the
  owner didn't say *Leave it* (`POST /api/cameras/{camera}/door/hold`), which holds for
  five minutes, so the same visitor knocking again is left alone too. The conversation
  records the event and `started_by` motion or sound.
- `GET /api/cameras/{camera}/door` says whether an answer is waiting and which
  conversation is running: what the takeover screen (A4) opens on.

### A4 — taking over ✅

The owner's pick is `docs/mocks/door-talk/mock.html` (screens 2-6). In the PWA:

- **The live view** (`frontend/src/screens/DoorPage.tsx`), a page of the Cameras screen. Before
  anyone answers: the camera's still (refreshed every 3 s), *Let jerv answer* (steel) and *Talk
  myself* (green), and when an alert is waiting on the owner, jerv's countdown with *Don't
  answer* (the hold). `GET /api/cameras/{camera}/door` now gives `answers_in_s`, the seconds
  left (`DoorTalks.answers_in`). Any start cancels a waiting answer, so a talk the owner
  started and ended inside the wait isn't followed by jerv greeting the visitor again. Someone
  else choosing first (jerv's own countdown, another phone) is a 409 that just shows what's
  running.
- **A conversation**: the transcript, read every second while the app is in front, with a
  `rec m:ss` badge. While jerv talks, *Talk myself* takes over at once; while the owner talks,
  a hold-to-talk button records the phone's microphone (`voiceMessage.startRecording`, 16 kHz,
  stopping itself at 30 s; a tap let go before the microphone opened sends nothing, and a
  microphone that opens after the page has gone is shut), packs it as a WAV (`doorTalk.wavFromPcm16`) and posts it to the clip route,
  a typed line is said in the house voice, and *Hand back to jerv* gives it back. *End* ends
  either way. An ended conversation stays up with its summary.
- **The door's settings** on the same page (hidden while someone talks): *Listen at the door*
  (`listen`) and *Wait for me, then jerv answers* / *Jerv answers at once* / *Just alert me*
  (`answer_door`, `answer_wait_s`). Which zones answer (`WatchRule.answer`) and the sound
  classes in the zone editor are the camera screens' (`LAN_CAMERAS_PLAN.md`).
- **Visitors**, a third tab of the Cameras screen (`DoorVisitors.tsx`): each conversation with
  its summary, when, how long, who talked and how it ended; *Play* fetches the recording, and
  *Transcript* opens the lines. One still running opens the live view.
- **Getting there**: a camera's menu has *Talk through it*; a motion alert whose camera has an
  answer waiting or a conversation running opens the live view over its event (back goes to
  the event); a `door_talk` notification (`?notify=door_talk&ref=<camera>:<talk>`, or the
  host's `window.__jbrainNotification`) opens its camera's live view, on that conversation's
  summary once it has ended. The phone app's own tap
  hook is `OWNER_NOTIFICATIONS_PLAN.md` N4's.

### A5 — on the real camera ◻️

With `LAN_CAMERAS_PLAN.md` W2: the RTSP URL and back channel on a flashed Pan v3, levels and
echo from the porch, the endpointer's floors, CED's floors for a real knock, and latency.
