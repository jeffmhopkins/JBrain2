---
name: engagement_roll
version: 1
permission: read
params:
  type: object
  properties:
    modifier:
      type: integer
      description: '-2 to +2: how good the crew''s plan and its detail are.'
    why:
      type: string
      description: One sentence on the plan and why it gets this modifier.
  required:
  - modifier
  - why
---
Roll once at the start of a job to see how it opens: controlled, risky or desperate.
