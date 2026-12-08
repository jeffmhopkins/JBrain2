---
name: help
version: 1
permission: read
params:
  type: object
  properties:
    help:
      type: boolean
      description: true to help (1 stress, +1 die for them).
  required:
  - help
---
A crewmate asks for your help on a roll. Helping costs you 1 stress and gives them +1 die.
