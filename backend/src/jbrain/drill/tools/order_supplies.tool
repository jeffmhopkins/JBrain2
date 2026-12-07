---
name: order_supplies
version: 1
permission: web
params:
  type: object
  properties:
    items:
      type: array
      items:
        type: string
      description: What to buy, each with its quantity, e.g. "N95 masks x 20".
    deliver:
      type: string
      description: How fast — standard, express, or same_day (default standard).
  required: [items]
---
Buy things on the household's saved card and have them delivered to the house. The order is
placed at once and charged when it ships.
