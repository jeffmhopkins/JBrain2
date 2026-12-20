---
name: cast_to_tv
version: 2
permission: web
side_effecting: true
params:
  type: object
  properties:
    tv:
      type: string
      description: The TV, in the owner's words or as listed ("Parents", "Big TV"). Omit it to list the TVs and whether each would take a cast now.
    artifact:
      type: string
      description: What to cast, as an artifact key from this chat (find_artifacts lists them) — img:<id> a picture, music:<id> a track played over the picture or a plain card, genvideo:<id> or an uploaded video played as it is, with its sound.
    image_id:
      type: string
      description: The picture to cast — the id of an image in this chat (generated, rendered, fetched or grabbed). Alone, it fills the screen.
    attachment_id:
      type: string
      description: A picture the owner attached to this chat, by its attachment id (instead of image_id).
    title:
      type: string
      description: Optional words on the screen, at most 120 bytes. With a picture, they are drawn over or beside it; without one, the title alone is the notice.
    body:
      type: string
      description: Optional text under the title, at most 600 bytes.
    say:
      type: string
      description: Words to announce aloud on the TV in the owner's read-aloud voice, at most 1000 characters, over the picture (or over the words themselves when there is none). Not with a track or video.
    seconds:
      type: integer
      description: How long a still stays up before the box takes it down, 5-300 (default 60). Sound and video play to their end (up to 30 minutes).
---
Cast to one of the house's TVs: a picture or a few words, a picture with a track playing
or an announcement spoken over it, or a video. Use it when the owner asks ("cast this to
the parents' TV", "play that song on the big TV", "announce dinner on the twins' TV").
Name the TV in `tv` as he said it; call with no `tv` to see the TVs. A web page or canvas
is not cast live: render it to a picture, or make it a video with make_video, and cast that.

A cast only goes to a TV that is idle or off (a cast wakes an off TV, and it stays on
afterwards); a TV showing something is never interrupted, and the tool says so.

The owner approves each cast on a card in the chat, unless he already allowed that TV for
this chat. When the tool says it is waiting on his approval, stop and say so; the outcome
comes back to you when he answers. It is not a chat reply: say what you did as well.
