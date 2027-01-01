---
name: video_assets
version: 8
permission: web
side_effecting: true
cost_class: standard
# NOTE: no JSON-Schema `enum` below (gpt-oss's grammar path segfaults on one; see
# canvas.tool). Allowed values live in the descriptions; the handler validates them.
params:
  type: object
  properties:
    pictures:
      type: array
      description: "The pictures for the video, in the order the owner gave them (up to 200): image ids from this chat (generated, edited, grabbed or fetched) or attachment ids of photos the owner attached. The first 8 characters of an id are enough. Never a file hash."
      items:
        type: string
    clips:
      type: array
      description: "Video clips the owner attached to this chat (MP4, MOV or WebM; up to 8, each at most 100 MB), by attachment id."
      items:
        type: string
    audio:
      type: string
      description: "The soundtrack: an audio attachment's id (MP3, WAV, M4A, OGG, FLAC; at most 100 MB) or a music_id from generate_music or make_loop. Its beats and bars are measured so cuts land on them."
    more_audio:
      type: array
      description: "More songs to play after the soundtrack, in order (up to 5), the same kinds of id as `audio`: for a video longer than one song. They are named track2…, track3…, and each join is crossfaded inside the music. Given, it replaces the chat's earlier list; [] clears it. Left out, the songs already gathered stay, after a new `audio` too."
      items:
        type: string
    narration:
      type: array
      description: "Lines to speak in the owner's read-aloud voice (or with `voice_of`, a puppet's own), one clip per line, in order (up to 40). Only for a story, or when the owner asks for narration. Over about a minute of speech in all, they are spoken in the background. For a waist-up puppet (the puppets list names its gestures), script its arms into the lines with a tag just before the word a gesture lands on: [wave], [explain], [point], [shrug] or [together], as in \"[wave] Hello there! This is [point] our garden.\" The tags are not spoken; each pose holds until the next one or about two seconds. Use a few per line at most, on the words that matter."
      items:
        type: string
    voice_of:
      type: string
      description: "The puppet that speaks or presents these narration lines, by the id make_video's `presenter` or the puppet recipe takes (tom, scout, or a saved puppet's id): they are spoken in that puppet's own voice. Give it whenever a puppet will talk in the video; a puppet never speaks lines in another voice."
    stop_narration:
      type: boolean
      description: "true: stop the narration this chat is speaking in the background and save nothing from that call, to gather again with a different script."
    keep:
      type: boolean
      description: "true (default): add to this chat's current assets, keeping their names. false: start a fresh set."
examples:
  - {pictures: ["3f2a9c1e", "b71d0e44", "0c9e5a12", "e4f81b07"], audio: "9a0c3d5e"}
  - {pictures: ["5d1e9f30"], narration: ["This is where it all began.", "Three summers later, the treehouse was done."]}
  - {pictures: ["5d1e9f30"], narration: ["Ahoy! Welcome aboard."], voice_of: "tom"}
  - {clips: ["7b2e4c91"], keep: true}
  - {audio: "9a0c3d5e", more_audio: ["41be7a02", "c3d9f611"]}
  - {pictures: ["a1b2c3d4", "e5f6a7b8"], keep: false}
---
Gather the material for a video into this chat's asset manifest: the owner's pictures, video
clips, a soundtrack (and the songs that follow it), and spoken narration lines. Call it once with everything the owner gave
(several photos and an MP3 in one turn is the usual ask), then make the video. Never ask the
owner which files to use when they attached them this turn: use them all, in the order given.

It answers with a `manifest_id` and a short name for each file: pictures `p1.jpg`, `p2.png`…,
clips `c1.mp4`…, the track `track.mp3` (and `track2.mp3`… after it), narration `n1.wav`…. A video page refers to them only
as `assets/<name>`. You also get each picture's size and orientation, each clip's length, the
track's length, tempo, bar count, downbeat confidence and its first bar times ("bar every X s"),
and each narration line's length with a suggested start on the music.

By default a call adds to the chat's current assets (names stay the same; a file already there
is not added twice), so a second call can add a track or a line. `keep: false` starts over.
Called with nothing, it reports the chat's current assets with each narration line's words,
and the chat's pages (their `draft_id`s) and videos (their `video_id`s,
title, status and length), newest first. When a draft or video id from an earlier turn is not in
front of you (a plan's continuation starts from the plan alone), call it this way to find it,
and check whether the render you are about to do already happened. Never ask the owner for one.

Then: `make_video` with `recipe: "slideshow"` for photos plus a track (it cuts on the bar by
itself), another recipe, or `check_video` with your own page using these names.

A long narration (over about a minute of speech) is spoken in the background, and the call
answers at once that it has started; nothing from that call is saved until the last line lands.
`wait` ends when it does. Then call this with nothing: it answers with the saved manifest and
each line's length, which you need before you time a page. While it speaks, a call that gathers
more is refused (it would build on a manifest about to be replaced), a call with nothing says
how far it has got, and `stop_narration: true` drops it.

A failure comes back as a sentence (an id that is not in this chat, a file of the wrong kind,
something too big, audio that will not decode, no speech service): tell the owner plainly, or
go on without that part.
