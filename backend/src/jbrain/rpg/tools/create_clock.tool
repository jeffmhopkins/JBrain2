---
name: create_clock
version: 1
permission: read
params:
  type: object
  properties:
    name:
      type: string
      description: What fills it, such as 'Corvex patrol arrives'.
    segments:
      type: integer
      description: 4, 6 or 8 (12 for a long plot thread).
  required:
  - name
  - segments
---
Make a new clock. Every threat or deadline you name must be a clock, or it is not real.
