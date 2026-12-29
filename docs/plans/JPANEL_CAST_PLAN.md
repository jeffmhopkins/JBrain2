# jpanel Cast — notices on the house's Chromecast TVs

> **Status:** In progress · **Last verified:** 2026-12-29 · **Waves:** K0✅ K1◻️ K2◻️ K3✅ KY✅ KB✅

The owner's ask (2026-10-14): *"I don't want an app. I want the ability to just cast. We'd check
to make sure the TV wasn't in use … I'd be okay to also cast to a TV that is off if it turns it
on. But it would always have to be idle."* The binding mock is `../mocks/jpanel-cast/` (approved
2026-10-14): a **Cast** launcher tile beside jpanel, the TVs and their state, one TV's settings,
Send through the panel composer, a per-TV result sheet, and Sent.

The design that mock commits to has not moved: no app on the TVs. The box renders each notice
to a 1920×1080 frame and casts it to Google's Default Media Receiver, and the idle gate is
checked at the instant of casting. What changed is that the spike answered the questions the mock
left open, so the waves below are written against measured TVs rather than guesses.

## K0 ✅ — the spike, and what the TVs said

Built in #1752 (`deploy/cast/`, `/api/debug/cast*`), corrected in #1757, and run against the
house's TVs on 2026-10-15 with the owner changing their states by remote.

| TV | Model | Reaches the box | Wakes from off by cast |
|---|---|---|---|
| Big TV | Philips 4K (Google TV) | after a power-setting change | **yes**, card up in ~4 s |
| Parents | Philips 4K (Google TV) | after the same change | **yes**, card up in ~12 s |
| Twins Room | Philips 4K A1 | yes | not tried |
| Primary Bedroom | Vizio D24h | yes | not tried (never seen off) |

What that settles, and what it corrects:

1. **An app opened with the remote does report.** Netflix started from the Parents home screen
   read `app_id: "Netflix"`, so the gate can tell a TV is in use. The mock's fallback (a set
   that hides local apps only takes notices while off) is not needed for these TVs.
2. **`is_stand_by` is not "off" on the Philips sets.** They report it while lit, Netflix
   included. The spike's gate checked standby first and would have cast over the show; #1757
   puts an open app or active player ahead of standby. A really-off TV reads `is_stand_by: true`
   with `is_active_input: false` (all three Philips, every time), and that pair is the best
   "off" signal we have. The PWA must not label a TV "off" from `is_stand_by` alone.
3. **Off means off the network unless the TV is told otherwise.** Big TV and Parents dropped
   off the LAN when turned off (the connection failed, then mDNS stopped resolving them), so no
   cast could reach them. The owner changed each one's power setting so Cast stays available
   in standby. After that, both stayed connected while off and woke on a cast. **This is a
   per-TV setting the owner has to make once**, and the TV list has to make its absence
   visible: "not reachable while off" rather than a silent gap.
4. **A woken TV stays on.** Cast has no power-off, and neither Philips went back to standby by
   itself. Parents was still on the home screen ten minutes after its card, and Big TV went off
   only because the owner turned it off. So the mock's per-TV "back to sleep after" can't be
   built over Cast. Until another control path exists, a TV woken for a notice stays on until
   its own sleep timer or the remote turns it off, and the PWA says so.
5. **Reconnects are slow.** A TV that comes back after being unreachable can take a few minutes
   to show as connected, because pychromecast backs off between retries. A notice sent in that
   window gets refused as "unknown". K1 handles that as a hold, not a failure.
6. **Our own card reads as busy.** While a card is up, the receiver reports the Default Media
   Receiver with `PAUSED`. That's right for the gate (two notices must not stack), but the
   PWA should say "showing a notice" rather than "busy".

## K1 ◻️ — the box casts a notice

**Shipped (K1a):**

- `cast_notice` + `cast_notice_tv` (migration 0250, owner-only RLS with its isolation test): one
  row per send, a child row per TV with its outcome (`shown`, `woke`, `skipped` with the gate's
  why, `failed`) and the sidecar's `cast_id`. Kept 7 days like the panel's, swept lazily on
  every send and read, each frame freed through `blob_refs` once nothing else holds it.
- `jbrain.cast.frame` draws the notice on the box as one 1920×1080 PNG in the mock's three
  layouts: words alone, a picture split beside the words, or a picture whole with its title over
  it. The sender and time sit on top ("Dad · via jbrain · 18:30"). The sidecar serves the PNG
  under a one-time name for as long as it is up, the same way it serves the test card.
- One way onto a TV: every cast the api makes (notices, clips, YouTube, a camera's live picture,
  the pairing code) goes through `jbrain.cast.screens.Screens`, which speaks the sidecar's
  protocol and records nothing; `cast.service` keeps the notice record on top of it. Before any
  cast the sidecar asks the TV for its status and reconnects one that doesn't answer, so a first
  cast to a TV left sitting on is no longer lost into a dead connection (deploy/cast/README.md).
- Fan-out: the sidecar's `POST /tvs/<id>/cast` re-checks each TV's gate at the instant of
  casting. `idle` casts, `standby` wakes and casts, anything else comes back skipped with its
  reason. After `seconds` (5–300) the box quits the receiver, but only if its own cast is still
  showing; `POST /tvs/<id>/stop` does the same at once (Take it down).
- Owner routes `/api/cast/{tvs,send,sent,now,preview,<id>,<id>/frame,<id>/stop}`, and debug
  routes `POST /api/debug/cast/send` and `GET /api/debug/cast/sent` so it runs without a
  terminal. `<id>/stop` takes an optional `tv_ids` to quit those TVs alone. `now` is what the
  floating cast button lists (`docs/mocks/cast-float/`, owner 2026-12-22): one row per TV, the
  newest cast that went up there, neither stopped nor past its time. It reads the record, so a
  TV turned off with the remote stays listed until its time runs out; the sidecar's own check
  that the cast is still on screen is next.

**Still to do in K1:** an `unknown` TV holds the notice and retries until it expires instead of
being skipped; quiet hours (a house default of 21:00–07:00, per-TV override, "held for quiet
hours"); per-TV settings (notices on/off, allow waking) and their routes.
**Jerv's tool (shipped 2026-12-20).** The owner asked for it after Jerv said it couldn't reach
a TV: *"'cast this image to my parents TV' should be all I have to say, and the approval
process should be a one-time or for the length of the conversation approval for casting to
that specific television."* `cast_to_tv` (`agent/casttools.py`) is a thin handler over the same
`CastService.send`. It names the TV from the owner's words, refuses a TV that is in use or not
reachable before it asks anything, draws the frame at once (a picture alone fills the screen,
held by `frame.take`; with a title it uses the box's layouts above) and keeps it as a chat image.
Each cast waits on a `cast` approval card (migration 0330) showing that frame and, for an off
TV, that it will wake and stay on. The card's foot is **Just once** or **This chat**. This chat
(`POST /api/cast/grant`) lets that chat cast to that one TV without a card for a week,
per chat and per TV (`cast_tv_grants` in the settings store). Approving casts the kept frame,
and a TV that turned busy since holds the card instead of reporting it cast.

Then the owner asked for *"an option to allow it to cast to a given TV always or all TVs always
without a card notification"* (2026-12-24). A Jerv chat's Settings tab has a **Cast to TVs** row
(`agent/ChatTvs.tsx`) whose sheet holds an **All TVs** switch (sets added later included) and one
switch per TV. They have no end, unlike a card's week, and live per chat in `cast_tv_always`
(`GET /api/cast/chat/{chat}`, `PUT …/all`, `PUT …/tv/{tv}`); `cast_granted` reads them before the
timed grants. A TV a card or a task run allowed shows there too, and switching that one TV off
takes it back (All TVs off leaves those standing). A
camera's live picture still goes on a card whatever the switches say.

Then the owner asked for *"a TV cast status and ability to take it down"* and *"a way to just
update it"* (2026-12-20). `cast_to_tv` v4 takes an `action`. `status` lists the TVs and the box's
notices still up, the newest on each TV, with their time left and ids. `stop` takes one down by
notice id or off the one TV named, with no card, through `CastService.stop`, which only quits a cast still ours.
`update` casts in place of the box's notice on that TV: the card reads *Update what's on X* (a
grant still skips it), and the sidecar's `replace` (a field on `/cast`, `replace=1` on `/play`)
lets it past the busy gate only while the screen still shows the box's own cast, the outcome
reading *shown, updated in place*. With nothing of the box's up it is an ordinary cast. And since
the cast is mostly an artifact the chat already shows, its frame no longer appears in the chat
unless the call sets `show`.

## K2 ◻️ — the PWA

**Shipped (K2a):** the **Cast** launcher tile with a badge counting the TVs that would take a
notice now; the TV list with each verdict in plain words ("Showing a notice" for our own card);
Send, every TV that would take it picked to start with and an in-use one struck through; the
per-TV result sheet with Take it down; and Sent, the whole kept week in one read (`GET /cast/sent`
up to 500), by day with only the newest day open and each earlier one folded to a line, and the
same title from the same sender sent again within the hour folded to one row with its count
(2026-12-23, owner: "needs to handle a larger amount"). After the first real cast the owner
asked for Send to compose like the panel composer, the picture always under the words (2026-10-15):
the photo fills a 16:9 canvas (drag, pinch, zoom) and the words are dragged into place and sized
over it in the panel's four styles. The phone draws the 1920×1080 frame and sends it whole
(`frame_b64`); the box keeps it as drawn (letterboxed only if it is the wrong shape) and the
sidecar casts it as a JPEG, since a PNG of a photo can run past the sidecar's body cap. The box's
own renderer (title, text, picture) stays for the debug route and later senders such as Jerv.
Then the owner asked to drag and scale both the text and the image directly: a touch picks
either up, a drag moves it, a pinch-and-twist or its corner handle resizes and rotates it, and
the photo can shrink below the screen and sit anywhere on it. On the phone that still read as a
form (owner: "This is awful"), so Send became a touch editor: Add text and Add image put layers on
the canvas, each placed with drag, pinch and twist, with no tabs or sliders.

**Still to do in K2:** one TV's settings (on/off for notices, quiet hours, allow waking), once
K1's per-TV settings land.

## K3 ✅ — sound and video

The owner asked for it with Jerv's tool (2026-12-20): *"a audio component so that the agent can
announce information or music"*, then *"Is full video too hard? … if it had an artifact it
could cast that to a TV"* (no interaction needed). Shipped for Jerv's `cast_to_tv` (v2):

- **One clip shape.** Every notice with sound or motion is an MP4 with H.264 at 1920×1080 and
  one AAC track (`jbrain.cast.clip`), since that is what the Default Media Receiver plays from a
  link. A still frame is shown alone for 5 s (`LEAD_IN_S`: the receiver starts the sound
  while its screen is still black), then held under a track or a spoken announcement for as
  long as it runs, or for Jerv's `seconds` if that is longer (`cast_to_tv` v6, owner 2026-12-22: the receiver goes
  blank the moment a clip ends, so a board spoken over had dropped with its last word); a
  video is given a silent track if it has none. `+faststart` lets the TV start before it has
  the whole file.
- **A video at its own quality** (`cast_to_tv` v12, 2026-12-28: an 8-minute 1080p render of
  542 MB was refused against the old 512 MB cap, and would have been squeezed to 2 Mb/s had it
  fit). A video whose picture the oldest Chromecast decodes as it is (H.264 Constrained
  Baseline, Main or High at level 4.1 or under, 4:2:0, at most 1920×1080 and 30 fps, not stored
  on its side) keeps its picture frame for frame, rewrapped with a fresh AAC track; any other is
  re-encoded to 1080p30 at CRF 23, at most 8 Mb/s. A video is up to 2 GB
  (`casttools.VIDEO_MAX_BYTES`, the sidecar's `media.MAX_BYTES`, about half an hour of a render)
  and is never read into the api's memory: `sandbox_inputs.artifact_files` finds it as
  `run_python`'s artifacts are found, and the clip is written to a temporary folder and streamed
  to the sidecar with its length declared. A picture or track keeps the 512 MB cap
  (`MEDIA_MAX_BYTES`), since those are read. A refusal names the caller's own cap; every one
  had said run_python's "64 MB in all", which Jerv repeated as the cast's.
- **The video card's Cast button** (owner 2026-12-28: "I want a cast button on these video
  renders too"). A finished render's card has Cast beside Download and Share: the Cast screen's
  "Cast to" pick (nothing picked to start, so no bedroom TV lights up by default), then
  `POST /api/cast/video` (`{video_id, tv_ids}`, owner-only) sends the render's own file through
  the same `casttools.play_clip` Jerv's tool uses, under the owner's name, its poster as the
  record's picture. A refusal (`not_ready`, `bad_video`, `no_tvs`) keeps the pick open with
  why; a cast closes it and the card says how many TVs took it.
- **What plays.** `artifact` is a chat artifact key (`music:` a track, `genvideo:` or an uploaded
  video, `img:` a picture), read as `run_python`'s artifacts are (`sandbox_inputs`); `say` is
  spoken in the read-aloud voice (`NoticeService.voice_wav`, the whole WAV, not the panel's
  eight-second clip). A web page or canvas is not cast live; Jerv renders it to a picture or a
  video first and casts that. Interactive pages would need a registered receiver app, which the
  owner said is not wanted.
- **The sidecar.** `POST /tvs/<id>/play` takes the MP4 as its body (up to 2 GB, and 4 GB on offer
  at once; a clip is deleted as soon as its cast is stopped or replaced, not only at its end, and
  a full store reads off the upload before its 507 so the api hears why), writes it to
  disk in chunks, and serves it under a one-time `/media/<nonce>.mp4` with byte ranges, so the
  container's 128 MB is never the limit. The gate is the same; a clip may run up to 30 minutes
  (`gate.MAX_MEDIA_S`), and the box quits it a moment after its end, only while it is ours.
- **The record.** `CastService.play` keeps the poster (the still, or a video's first frame) as
  the notice's frame, and `seconds` is the clip's length (migration 0331 widens the bound to
  1800).
- **The card.** It shows the poster and says what plays and for how long. The clip is made when
  the owner approves, from the artifact read again under the owner's session, never from bytes
  kept on the card.

Not yet checked on the house's TVs: that each one plays the clip with sound (the spike only
cast stills).

## KY ✅ — YouTube in the TV's own app

The owner asked (2026-12-22), with a live launch stream up in a chat: *"Are we able to ask it to
cast that to a TV? Does our cast ability allow for sending YouTube?"* It didn't: every cast was a
frame or an MP4 the box served to the Default Media Receiver, and a live stream can't be
re-encoded into a clip. Picked: open the TV's own YouTube app on the video. Shipped for Jerv's
`cast_to_tv` (v5):

- **What goes to the TV is the id.** `youtube` takes a watch, youtu.be, /live/, /shorts/ or embed
  link, or a bare id (`casttools.youtube_id`). A channel's /live page names no video, so the
  tool asks for the stream's own link. The box never fetches the video: live and ordinary
  videos play at the TV app's own quality.
- **The sidecar.** `POST /tvs/<id>/youtube {"video_id", "seconds"}` launches the YouTube app
  through PyChromecast's `YouTubeController`, which hands it the video over YouTube's lounge
  API (so the sidecar now reaches youtube.com from the host network). The gate is the same,
  and so is the quit: only while the TV's YouTube app still plays our video id, so a video
  somebody else cast to the same app is never ours. A launch that fails leaves what was ours
  before still ours.
- **How long.** The box can't know a live stream's length, so a YouTube cast plays until it
  ends, the remote moves on, or Jerv stops it. The sidecar looks every 30 s: a video it sees
  idle twice in a row has ended and is quit then (the app's end screen would otherwise read
  busy), and one that is no longer ours is left alone for good. A launch that fails on an idle
  TV closes the app it opened. `seconds` is only the ceiling on when the box quits it, 12 hours
  by default (`gate.MAX_YOUTUBE_S`, `cast.service.YOUTUBE_SECONDS_MAX`;
  migration 0341 widens the record's bound).
- **The card.** Its still is YouTube's thumbnail with the video's title and channel, from the
  chat link cards' fetcher (`web.youtube_card`, oEmbed and the thumbnail CDN only). A video
  oEmbed won't describe still casts, under a plain title. The card reads *Play YouTube on X*
  and says it plays in the TV's YouTube app until it ends.

Not yet checked on the house's TVs: that each one's YouTube app takes a lounge-API video (the
Philips Google TVs and the Vizio all ship YouTube), and how long a wake from off takes with the
app launch on top.

**On a loop** (owner, 2026-12-28: *"My kids love watching this blippy excavator song, but it
keeps on having to be reset every two minutes"*). A YouTube video can start over each time it
ends: `cast_to_tv` v14 takes `loop` with `youtube`, and a `loop` / `unloop` action for the one
already up; the floating cast button's remote has a Loop key for a YouTube video of ours (the
sidecar's reading says `can_loop`). The sidecar keeps the loop on the TV's own watch, so it runs
with the phone locked or the app closed: it looks every 3 s instead of 30, seeks the video back
to 0:00 a second before its end (so the end screen and autoplay never show), and hands the video
to the app again if it ends anyway. It loops until it is stopped, somebody else takes the TV, a
new cast replaces it, or its ceiling (12 h by default) runs out. Not yet checked on the house's
TVs: that the YouTube app takes the seek to 0:00 that close to the end.

**A video or track on a loop** (owner, 2026-12-29: two takes of a song were to loop on the
Parents' TV; jerv set a reminder to cast it again at each end, and the TV, still reading
"playing" on its last frame, refused the recast). `cast_to_tv` v15 takes `loop` with an
`artifact` that is a video or a track too, and its tool text says the TV loops it itself, so no
reminder is needed. The sidecar's `/play` takes `loop=1`: the clip's file stays on offer for the
loop's ceiling (12 h), and after its first 12 s resend check the clip is watched the same way as a
looping YouTube video (every 3 s, seeked to 0:00 a second before its end, loaded again if it ends
anyway, quit once it ends with the loop turned off). The remote's Loop key works on it
(`loopable`); a clip not cast to loop can't be looped later, since its file goes when it ends.

## KB ✅ — a briefing read aloud on a TV

The owner asked (2026-12-28), from a spoken news briefing in the chat: *"Can we make it so that
these news reports I can just cast it to a TV?, or request the agent cast it to a TV?"* The
phone reads a report a sentence at a time; the Default Media Receiver only plays a file. So
the box reads it whole and casts one clip (`cast/briefing.py`):

- **Stories.** The report splits as the phone's drive-mode player splits it
  (`reportSections.ts`): a lead, each level-1/2 heading, nothing from Sources on. Each story
  is read in the read-aloud voice (`NoticeService.voice_wav`, sentence-bounded pieces, two in
  flight), followed by a beat of silence; the first opens with the clip's lead-in.
- **The screen.** One still per story, held for exactly its sound: C of
  `docs/mocks/briefing-tv/`, the rundown (`frame.rundown`): the story's heading and opening
  words, and every story down the right with this one marked. 5 fps with a keyframe
  every 2 s, so a seek to a story's start lands on it.
- **A job.** A 20-minute briefing takes the box minutes to read, so `POST /cast/briefing`
  answers at once and the phone follows `GET /cast/briefing/{job}` (reading story n of N,
  making, casting, cast with each story's start, or failed with why); `DELETE` calls one off
  before it goes up. Jobs and the last three clips (by the report's hash, so a re-cast starts
  at once) are kept in memory and a temp folder: after a restart a cast already up still plays
  and stops as any clip does. Longer than the 30 minutes a clip may run is refused (by an estimate up front, then exactly), as is a report of more than 60 stories; one build runs at a time box-wide, since each keeps the shared TTS busy, and a build every waiting job called off stops reading.
- **The phone.** The drive-mode player has a cast button beside Play: pick a TV (one showing
  something can't be picked), see it getting ready, then the same big controls are that TV's
  remote — Pause, Prev and Next story seek to the story starts, Stop takes it down.
- **Never over anything.** The cast goes out minutes after the TV was picked, so it never
  takes the place of what is up (`replace` off): the sidecar's gate decides then. One called
  off while on its way is taken straight back down.
- **Jerv.** `cast_to_tv` v13 takes `briefing`: `latest` (this chat's newest briefing, else the
  newest anywhere, since the daily one runs in its own session) or a report id. It waits on the usual card unless the TV is
  allowed for the chat; the card's executor reads the report again by id. `status` lists each
  story's start for a briefing up, so "next story" is a seek.

Not yet checked on the house's TVs: a 20-minute clip end to end, and how long the box's voice
takes to read one.

## Open

- **A lit TV on an HDMI input.** If it reads like off (`is_stand_by: true`,
  `is_active_input: false`), the gate can't tell them apart and would switch the TV away from
  the input. Moot in this house for now: the owner has no HDMI devices plugged into any TV
  (2026-10-15). If one is added, test it, and if it reads like off, the fix is a per-TV "never
  wake" setting rather than a guess.
- **Back to sleep.** Cast can't do it (finding 4). Whether another path can turn a Google TV off,
  such as the TV's own sleep timer or a Google Home routine, is unexplored. Until something does,
  "back to sleep after" comes out of K2, and "allow waking" says the TV will stay on.
- **Twins Room and Primary Bedroom off.** Neither has been woken by a cast yet. The Vizio has not
  been seen off at all.
