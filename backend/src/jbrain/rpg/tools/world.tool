---
name: world
version: 1
permission: read
params:
  type: object
  properties:
    name:
      type: string
      description: The world's name.
    uwp:
      type: string
      description: Its UWP as the book gives it, such as B564745-8.
    note:
      type: string
      description: Optional. What the crew knows of it, in a few words.
  required:
  - name
  - uwp
---
Put a world on the crew's world card once they have seen or learned it: its UWP from the book,
which the players' screen decodes digit by digit. Only what the table has seen goes here.
