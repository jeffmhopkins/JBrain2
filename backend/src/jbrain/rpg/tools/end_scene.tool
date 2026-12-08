---
name: end_scene
version: 1
permission: read
params:
  type: object
  properties:
    summary:
      type: string
      description: 'Two or three sentences: what happened and where it leaves the crew.'
  required:
  - summary
---
Close the scene. Then frame the next one.
