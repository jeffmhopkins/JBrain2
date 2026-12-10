---
name: end_combat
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
End the fight: the tracker closes and play goes back to scenes and checks.
