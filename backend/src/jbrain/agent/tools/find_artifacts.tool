---
name: find_artifacts
version: 1
permission: read
cost_class: cheap
params:
  type: object
  properties:
    query:
      type: string
      description: >-
        Words to look for in an artifact's name, note or title (an image's prompt, a track's
        prompt, an attachment's file name). Every word must match. Omit to list everything.
    kind:
      type: string
      description: >-
        Only this kind of artifact (optional): image, audio, video, report, document or
        file.
    keepers_only:
      type: boolean
      description: Only the artifacts marked as keepers (optional).
---
Search the artifacts of THIS chat (every image, canvas or rendered page, music track, video,
research report, document and attached file it holds, newest first) by name, note or title.
Each line starts with the artifact's key (img:<image id>, music:<id>, doc:<title>,
att:<attachment id>, ...), then its kind, its keeper mark, its name and title, and its note.
An image's id is the part of its key after "img:", for edit_image, analyze_image and the other
image tools. Use this when the owner refers to something made earlier ("the keeper from this
morning", "the blue logo") and its id isn't in front of you, rather than guessing an id.
