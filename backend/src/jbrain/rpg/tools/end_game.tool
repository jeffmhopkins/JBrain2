---
name: end_game
version: 1
permission: read
params:
  type: object
  properties:
    summary:
      type: string
      description: How the story ended, for the campaign's record.
  required:
  - summary
---
End the game when the job is done, failed, or the crew is out. This is final.
