---
name: inflict_harm
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    level:
      type: integer
      description: 1 (minor), 2 (serious) or 3 (severe). No more than the last roll allows.
    description:
      type: string
      description: The harm in a few words, such as 'burned hand' or 'concussed'.
    attribute:
      type: string
      description: 'What they would resist it with: insight, prowess or resolve. Default prowess.'
  required:
  - seat
  - level
  - description
---
A consequence of the last roll: harm to a crew member. They may resist it, which ends your turn
until they answer.
