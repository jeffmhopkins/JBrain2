---
name: end_space_combat
version: 1
permission: read
params:
  type: object
  properties:
    summary:
      type: string
      description: How the fight ended, in one sentence.
  required:
  - summary
---
End the space fight. The crew's ship keeps its hull damage and critical hits on the ship sheet
until they are repaired.
