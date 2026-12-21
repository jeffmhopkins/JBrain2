---
name: save_file
version: 3
permission: web
cost_class: standard
# It posts a card and keeps a file in the chat, so it counts as mutating, as write_document does.
side_effecting: true
params:
  type: object
  properties:
    url:
      type: string
      description: >-
        The file's URL: a picture, PDF, audio, video, or a text, CSV, JSON or Markdown file.
        A web page's URL lists the pictures and files on it instead, so you can pick one.
    name:
      type: string
      description: >-
        A filename for a file that isn't a picture ("cheetah-sprint.mp4"). Optional: the
        site's own name is used without it.
    show:
      type: boolean
      description: >-
        Whether the owner sees the saved item as a card in the chat (default true). Pass
        false when you are gathering material for something you are building (pictures for
        a report, a video or a page, a reference PDF): it is still kept in Artifacts with
        the same id, just without a card for each one.
  required: [url]
examples:
  - url: https://upload.wikimedia.org/wikipedia/commons/0/09/TheCheetah.jpg
  - url: https://en.wikipedia.org/wiki/Cheetah
  - url: https://upload.wikimedia.org/wikipedia/commons/3/3f/Cheetah_cub.jpg
    show: false
---
Save a picture or file from the web into this chat's Artifacts, so you and the owner can use
it: a photo for a video or a figure, a song for a soundtrack, a clip, a PDF to keep. It
returns an id the other tools take: a picture's image_id goes to video_assets `pictures`,
canvas, edit_image and view_images; an audio file's attachment_id to video_assets `audio` or
transcribe; a video's to video_assets `clips`, watch_video or grab_frame.

To find a real photo, image_search first: its `image:` addresses go straight here, from
many sites. Give it a page's URL (an article, a Wikimedia Commons file page) when you don't
have the file's own address: it lists the pictures and media files the page shows or links, with
their captions, and you call it again with the one you want. web_fetch can't do this, since
it strips a page's images.

Every saved item stays in Artifacts. By default it also shows the owner a card in the chat;
when you save several things as material for a report, a video or a page, pass show=false
so the chat isn't filled with a card per item, and show the finished work instead. Keep the
card (the default) when the saved thing is itself what the owner asked for. To only look at
a web picture without keeping it, use fetch_image with show=false. A file is at most 100 MB.
