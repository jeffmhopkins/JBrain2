---
name: spotlight
version: 2
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    ask:
      type: string
      description: 'Optional, one short sentence that names them and puts a concrete situation
        or choice in front of them, such as "Rin, the seal''s going. Hold it or run?" Leave
        it out when your narration has just asked them: the players would read the question
        twice.'
  required:
  - seat
---
Put the spotlight on one crew member and wait for them to say what they do. This ends your
turn. Give every seat the spotlight at least once a round.
