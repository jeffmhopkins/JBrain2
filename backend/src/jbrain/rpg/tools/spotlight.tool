---
name: spotlight
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    ask:
      type: string
      description: 'Optional, one short sentence that hands the moment to them, ending on
        what they face.'
  required:
  - seat
---
Put the spotlight on one crew member and wait for them to say what they do. This ends your
turn. Give every seat the spotlight at least once a round.
