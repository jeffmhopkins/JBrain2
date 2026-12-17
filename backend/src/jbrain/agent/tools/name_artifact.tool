---
name: name_artifact
version: 3
permission: mutate
params:
  type: object
  properties:
    artifact:
      type: string
      description: >-
        Which artifact: its key from find_artifacts or the named-artifacts note (img:…,
        music:…, att:…), or an image's id (its first 8 characters are enough).
    name:
      type: string
      description: >-
        A short name the owner will recognise, e.g. "hero shot v3" or "birthday card
        front". An empty string clears the name. Omit to keep the current one.
    note:
      type: string
      description: >-
        Why it matters or what it is for, in a sentence ("the lighting the owner liked; use as
        the base for the poster"). An empty string clears it. Omit to keep the current one.
    role:
      type: string
      enum: [final, source, none]
      description: >-
        final marks the finished piece (the video, the poster, the song the owner asked for);
        source marks an approved part a final was built from (the song and the pictures of a
        music video); none makes it a draft again. Omit to leave it as it is.
    source_for:
      type: string
      description: >-
        For a source: the final it fed, by key or id (genvideo:…, img:…). Setting it marks
        this artifact a source. An empty string drops the link. Omit to keep it.
  required: [artifact]
---
Name, note or mark one of the things this chat made or was given: an image, a canvas or
rendered page, a music track, a video, a research report, or a file the owner attached. The
label shows on the owner's Artifacts panel and in the named-artifacts note you are shown each
turn, so you can find the thing again by name in a long chat instead of hunting for its id.

Marks say where a thing stands: a **final** (★) is a finished piece, a **source** (◆) an
approved part a final was built from, linked to it with `source_for`, and anything unmarked is
a draft. When you finish a piece of work, mark the result final and each part that went into
it a source for it (one call per source): for a music video, the video is final and its song
and the pictures it cuts between are sources for it. Leave rejected tries and drafts unmarked.
Use it too when the owner says one is the one or gives it a name ("that's the one", "call
this the logo"). A picture, track or video you made earlier in this turn can be named by its
id (a video's key is `genvideo:<id>`). Fields you leave out keep their value; clearing every
field removes the label.
