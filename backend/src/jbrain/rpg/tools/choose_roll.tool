---
name: choose_roll
version: 1
permission: read
params:
  type: object
  properties:
    push:
      type: boolean
      description: Pay 2 stress for +1 die.
    bargain:
      type: boolean
      description: Accept the GM's offered bargain for +1 die (not with a push).
    trade:
      type: string
      description: 'Optional: effect (a worse position for more effect) or position (less effect for a
        safer position).'
    help:
      type: string
      description: 'Optional: the seat of a crewmate who helps, for +1 die; it costs them 1 stress.'
  required: []
---
Make your choices before the dice are rolled. Then the engine rolls.
