---
name: credits
version: 1
permission: read
params:
  type: object
  properties:
    seat:
      type: string
      description: The Traveller whose money changes.
    change:
      type: string
      description: gain or spend.
    amount:
      type: integer
      description: How many credits (Cr).
    why:
      type: string
      description: What it is for, in a few words.
  required:
  - seat
  - change
  - amount
  - why
---
Change a Traveller's own credits: pay, a fee, a purchase, a reward. A Traveller cannot spend
what they do not have.
