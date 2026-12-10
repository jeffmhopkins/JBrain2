---
name: apply_damage
version: 1
permission: read
params:
  type: object
  properties:
    target:
      type: string
      description: A crew seat, or in a fight an NPC's id.
    points:
      type: integer
      description: The damage before armour, such as a fall's or a fire's, as the rules give it.
    why:
      type: string
      description: What caused it, in a few words.
    armour:
      type: integer
      description: 'Optional: armour that stops part of it.'
    stun:
      type: boolean
      description: 'Optional: stun damage, from a stunner or a blow meant to knock out. It only
        comes off END and an hour''s rest clears it.'
  required:
  - target
  - points
  - why
---
Damage that does not come from an attack roll: a fall, fire, vacuum, a blast. The engine takes
it off END first, then STR or DEX.
