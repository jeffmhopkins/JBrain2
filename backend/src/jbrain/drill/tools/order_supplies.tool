---
name: order_supplies
version: 2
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
    cancel:
      type: string
      description: An order number to cancel instead of buying, e.g. "dr0028". Pass no items with it.
---
Buy things on the household's saved card and have them delivered to the house, or cancel an
order that has not shipped. An order is placed at once and charged when it ships.
