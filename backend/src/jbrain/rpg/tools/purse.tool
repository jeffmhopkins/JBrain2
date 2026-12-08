---
name: purse
version: 1
permission: read
params:
  type: object
  properties:
    change:
      type: string
      description: gain or spend (credits), or heat (attention from the authorities).
    amount:
      type: integer
      description: How much, at least 1.
  required:
  - change
  - amount
---
Change the crew's credits or heat: a payout, a bribe, a cost, or the law noticing them.
