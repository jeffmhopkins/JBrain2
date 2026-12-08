---
name: worsen
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    what:
      type: string
      description: position (their next roll is one step more dangerous) or effect (their next roll achieves
        one step less).
  required:
  - seat
  - what
---
A consequence of the last roll: their next roll is worse. It costs 1 of the roll's
consequences.
