---
name: call_for_roll
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: 'The crew seat: s1, s2, s3 or s4.'
    action:
      type: string
      description: One of scan, hack, patch, fix, fly, sneak, fight, wreck, sense, lead, bargain, charm.
    position:
      type: string
      description: 'controlled, risky or desperate: how bad it gets if it goes wrong.'
    effect:
      type: string
      description: 'limited, standard or great: how much it achieves if it works.'
    why:
      type: string
      description: 'One sentence the player sees: what is at risk and what makes it this position
        and effect, such as ''Risky: if you miss, the drone sees you.'''
    bargain:
      type: string
      description: 'Optional: a cost they may accept for +1 die, such as ''you leave the cargo behind''.'
  required:
  - seat
  - action
  - position
  - effect
  - why
---
Ask a crew member to roll for something risky they just said they do. The engine rolls; never
invent dice. This ends your turn: the result comes back to you.
