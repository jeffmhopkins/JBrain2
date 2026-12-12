---
name: frame_scene
version: 1
permission: read
params:
  type: object
  properties:
    title:
      type: string
      description: A short title for the scene.
    text:
      type: string
      description: 'The opening narration, three or four short sentences: where the crew is,
        what they see, what is at stake.'
  required:
  - title
  - text
---
Open a new scene: give it a title and set it with narration. Use it at the start of the game,
after end_scene, and when the crew goes somewhere new or time jumps; never to describe again
the place they are already in.
