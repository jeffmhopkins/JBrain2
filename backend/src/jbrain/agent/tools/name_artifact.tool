---
name: name_artifact
version: 2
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
    keeper:
      type: boolean
      description: >-
        true marks it as a keeper (the owner wants to keep or come back to it), false unmarks
        it. Omit to leave it as it is.
  required: [artifact]
---
Name, note or mark as a keeper one of the things this chat made or was given: an image, a
canvas or rendered page, a music track, a video, a research report, or a file the owner
attached. The label shows on the owner's Artifacts panel and in the named-artifacts note you
are shown each turn, so you can find the thing again by name in a long chat instead of
hunting for its id. Use it when the owner says one is a keeper or gives it a name ("that's
the one", "call this the logo"), and name a result yourself when it is one you will need to
come back to. A picture, track or video you made earlier in this turn can be named by its id
(a video's key is `genvideo:<id>`). Fields you
leave out keep their value; clearing every field removes the label.
