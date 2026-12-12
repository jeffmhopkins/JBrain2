---
name: upkeep
version: 1
permission: read
params:
  type: object
  properties:
    action:
      type: string
      description: month (pay a month's running costs), hire, or dismiss.
    name:
      type: string
      description: For hire and dismiss, the crew member's name.
    role:
      type: string
      description: For hire, their job as the book names it (Pilot, Engineer, Steward, ...).
    salary:
      type: integer
      description: For hire, the monthly pay agreed; the book's rate for the role if left out.
    why:
      type: string
      description: What happens, in a few words.
  required:
  - action
  - why
---
The ship's running costs, from its account. month pays one month: the mortgage payment,
maintenance, life support for everyone aboard and the hired crew's salaries, all as the rules
set them. Pay it each month of game time that passes. hire and dismiss change the hired crew
(not the Travellers).
