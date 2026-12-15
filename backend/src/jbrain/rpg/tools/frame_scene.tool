---
name: frame_scene
version: 3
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
    picture:
      type: string
      description: 'What a painter needs to paint this place, in one to three plain, literal
        sentences: first where it is (in orbit above a world, aboard a ship, on a planet''s
        surface, indoors or out), then the light and what is in view. Describe people by how
        they look, not by name. No dialogue. Every later picture in the scene is painted in
        this place.'
    place:
      type: string
      description: The id of one of the places painted for this adventure, from your setting,
        when this scene is set there. Leave it out anywhere else.
  required:
  - title
  - text
---
Open a new scene: give it a title and set it with narration. Use it at the start of the game,
after end_scene, and when the crew goes somewhere new or time jumps; never to describe again
the place they are already in.
