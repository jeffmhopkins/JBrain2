---
name: cast_to_tv
version: 15
permission: web
side_effecting: true
params:
  type: object
  properties:
    action:
      type: string
      description: cast (the default) sends something; update sends it in place of what the box already has up on that `tv` (an ordinary cast when nothing is); status says what each TV is doing and what the box has up now, with the time left; stop takes one down (by `tv` or `notice`); volume reads that `tv`'s volume, or sets it with `level` or `change`; pause, resume, seek (with `to` or `by`), mute and unmute work the TV's player; loop sets the YouTube video up there (or a video or track cast with `loop`) to start over each time it ends, and unloop lets it end. Each of those only while the box's own cast is up on that `tv`.
    notice:
      type: string
      description: For stop, the notice to take down, by the id status shows (8 characters are enough). Or give `tv` for the newest one up there.
    to:
      type: string
      description: For seek, where to go, from the start of the video — seconds ("90") or a clock ("1:30", "1:02:03").
    by:
      type: string
      description: For seek, how far to jump from where it is now — seconds or a clock, negative to go back ("-30", "2:00", "-1:00").
    level:
      type: integer
      description: For volume, the TV's new volume, 0-100.
    change:
      type: integer
      description: For volume, how far to move the TV's volume from where it is now, -100 to 100 (-10 a little quieter, 10 a little louder). For "half as loud", read it first with volume alone and give `level`.
    tv:
      type: string
      description: The TV, in the owner's words or as listed ("Parents", "Big TV"). Omit it to list the TVs and whether each would take a cast now.
    artifact:
      type: string
      description: What to cast, as an artifact key from this chat (find_artifacts lists them) — img:<id> a picture, music:<id> a track played over the picture or a plain card, genvideo:<id> or an uploaded video played as it is, with its sound. A video up to 2 GB (about half an hour of a 1080p render) plays at its own quality; cast it rather than judging its size yourself, and if the tool refuses, tell the owner what it said.
    youtube:
      type: string
      description: What to play in the TV's own YouTube app. A video's link (youtube.com/watch?v=…, youtu.be/…, /live/…, /shorts/…) or 11-character id plays that video. A channel (@NASA, its link or its /live page) plays what it is streaming live now, or says nothing is live. A few words ("NASA launch") list the matching live streams with their channels, to cast one by its link. Give it alone, without a picture, artifact or `say`; `title` optionally renames it on the card.
    briefing:
      type: string
      description: A research report or news briefing to play on the TV, read aloud in the owner's voice with a screen per story — `latest` for the newest news briefing, or a report's id from list_research_reports. The box reads it through first, so it starts a few minutes after the call. Give it alone, without a picture, artifact or `say`.
    camera:
      type: string
      description: One of the house's cameras by name ("Porch"), to show live on the TV, a few seconds behind real time. Give it alone, without a picture, artifact or `say`; `seconds` is how long it stays up (default 300, at most 7200).
    image_id:
      type: string
      description: The picture to cast — the id of an image in this chat (generated, rendered, fetched or grabbed). Alone, it fills the screen, whole and never cropped.
    attachment_id:
      type: string
      description: A picture the owner attached to this chat, by its attachment id (instead of image_id).
    title:
      type: string
      description: Optional words on the screen, at most 120 bytes; about 25 characters fit beside a picture before it is cut short. With a picture and no `body`, the title runs along the bottom of the whole picture. With a `body` too, the picture is cropped to fill the left half of the screen, which cuts the sides off a wide picture, so never add words to a picture that has its own words in it (a rendered board, a screenshot) — cast it alone. Without a picture, the title alone is the notice.
    body:
      type: string
      description: Optional text under the title, at most 600 bytes.
    say:
      type: string
      description: Words to announce aloud on the TV in the owner's read-aloud voice, at most 1000 characters, over the picture (or over the words themselves when there is none). The picture is up alone for 5 seconds before the words start, so add no pause of your own. Not with a track or video.
    seconds:
      type: integer
      description: How long a still stays up before the box takes it down, 5-300 (default 60). With `say` or a track over a picture, the picture stays up for `seconds` when you give it, even after the sound ends (the TV goes blank the moment a clip ends, so give it whenever the picture should outlast the words); without it, only while the sound plays. A video plays to its end (up to 30 minutes). A YouTube video plays until it ends or is stopped; give seconds only to have the box take it down sooner (at most 43200, the default).
    loop:
      type: boolean
      description: Start it over each time it ends, until it is stopped (12 hours at most) — with `youtube` (`seconds` can end it sooner), or with an `artifact` that is a video or a track. For a song or video the owner wants on repeat ("play it on a loop", "keep playing it"). The TV loops it itself, so never set a reminder to cast it again. Not for a live stream or a still.
    show:
      type: boolean
      description: Also show the cast frame in the chat. Default false; set it only when the owner asks to see what went up.
---
Cast to one of the house's TVs: a picture or a few words, a picture with a track playing
or an announcement spoken over it, or a video. Use it when the owner asks ("cast this to
the parents' TV", "play that song on the big TV", "announce dinner on the twins' TV").
Name the TV in `tv` in the owner's words; call with no `tv` to see the TVs. A web page or canvas
is not cast live: render it to a picture, or make it a video with make_video, and cast that.
A picture you made with its own words (a plan, a board, a timetable) goes alone in
image_id, with no title or body, and fills the screen. To announce it, give `say` and
`seconds` in the same call: it is one cast, and the picture stays up after the words.

A YouTube link ("cast that stream to the big TV") goes in `youtube`: the TV's own YouTube app
plays it, live or not, at full quality. For a channel's livestream ("put NASA's livestream on")
give the channel itself, `@handle` or its link, in `youtube`: one call finds what it is live
with now and casts it, or says nothing is live. With only a name ("the NASA space flight
stream"), give the words: the tool lists what is live with each channel's name, so you can
cast the one from the channel the owner meant. Don't search the web or fetch YouTube pages
for a watch link first.

A briefing ("cast the news briefing to the big TV", "play today's briefing on the parents'
TV") goes in `briefing`: `latest`, or a report's id. It plays like a video, so pause, resume
and seek work on it; `status` lists where each story starts, so "next story" or "skip the
weather" is a seek `to` that story's start.

A camera ("someone's at the door, put it on the TV") goes in `camera`: the TV shows that
camera live until its time is up or you stop it.

A cast only goes to a TV that is idle or off (a cast wakes an off TV, and it stays on
afterwards); a TV showing something is never interrupted, and the tool says so.

To change what is already up on a TV ("show the next slide", "now put the score up"),
use `update` rather than stop and cast: a plain cast refuses a TV showing anything, the
box's own notice included. An update waits on the owner's card like any cast.

To play a YouTube video on repeat ("the kids want that song on a loop"), cast it with `loop`
true. To loop the one already up, or stop it looping, use the `loop` or `unloop` action on that
`tv`: no new cast, no card.

`status`, `stop`, `volume` and the remote (`pause`, `resume`, `seek`, `mute`, `unmute`, `loop`,
`unloop`) need
no approval: each only ever touches a TV while the box's own cast is still on its screen. They
work under a YouTube video in the TV's own app too ("turn it down", "half the volume", "skip
ahead two minutes", "go back to the start": seek `to` 0). `status` shows each TV's volume and
where what the box cast is playing; a still or a live stream can't be moved through.

The owner approves each cast on a card in the chat, unless he already allowed that TV for
this chat. When the tool says it is waiting on his approval, stop and say so; the outcome
comes back to you when he answers. It is not a chat reply: say what you did as well.
